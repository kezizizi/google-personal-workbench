"""Antigravity ACP v1 requests for one Built-in Runner turn."""

import json


def _rpc(**fields):
    return json.dumps({"jsonrpc": "2.0", **fields}, ensure_ascii=False) + "\n"


class AgyTurn:
    def __init__(self, cwd, spec, session_id, prompt, *, plan_mode, model):
        self.session_id = session_id
        self.prompt = prompt
        self.plan_mode = plan_mode
        self.model = model
        self.setup = {"cwd": cwd, "mcpServers": [{
            "name": "workbench", "command": spec["command"], "args": spec["args"],
            "env": [{"name": name, "value": value} for name, value in spec["env"].items()],
        }]}
        self.pending_id = 1
        self.finished = False
        self.settings = []

    @staticmethod
    def initialize():
        return _rpc(id=1, method="initialize", params={
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
            "clientInfo": {"name": "workbench", "version": "0.0.1"},
        })

    def receive(self, line, parser):
        """Return an optional reply and timeline events for one ACP envelope."""
        try:
            raw = json.loads(line)
        except ValueError:
            return "", []
        if not isinstance(raw, dict) or raw.get("jsonrpc") != "2.0":
            return "", []
        method = raw.get("method")
        if method and "id" in raw:
            if method == "session/request_permission":
                return _rpc(id=raw["id"], result={"outcome": {"outcome": "cancelled"}}), []
            return _rpc(id=raw["id"], error={"code": -32601, "message": "Method not supported"}), []
        if method == "session/update":
            params = raw.get("params")
            if self.pending_id == 3 and isinstance(params, dict) and params.get("sessionId") == self.session_id:
                return "", parser.feed(line)
            return "", []  # session/load replays historical updates
        if raw.get("id") != self.pending_id:
            return "", []
        result = raw.get("result")
        if "error" in raw or not isinstance(result, dict):
            error = raw.get("error")
            message = error.get("message") if isinstance(error, dict) else ""
            return self.fail(message or "Antigravity 返回了无效的 ACP 响应")
        if self.pending_id == 1:
            if result.get("protocolVersion") != 1:
                return self.fail("Antigravity 不支持 ACP v1")
            self.pending_id = 2
            if self.session_id:
                return _rpc(id=2, method="session/load", params={**self.setup, "sessionId": self.session_id}), []
            return _rpc(id=2, method="session/new", params=self.setup), []
        if self.pending_id == 2:
            self.session_id = self.session_id or result.get("sessionId")
            if not isinstance(self.session_id, str) or not self.session_id:
                return self.fail("Antigravity 没有返回会话编号")
            modes = result.get("modes")
            modes = modes if isinstance(modes, dict) else {}
            available = modes.get("availableModes")
            if self.plan_mode and modes.get("currentModeId") != "plan" and any(
                    isinstance(mode, dict) and mode.get("id") == "plan"
                    for mode in (available if isinstance(available, list) else [])):
                self.settings.append((4, "session/set_mode", {"modeId": "plan"}))
            models = result.get("models")
            current_model = models.get("currentModelId") if isinstance(models, dict) else None
            if self.model and self.model != current_model:
                self.settings.append((5, "session/set_model", {"modelId": self.model}))
            return self._next_request()
        if self.pending_id in (4, 5):
            return self._next_request()
        self.finished = True
        return "", parser.feed(line)

    def _next_request(self):
        if self.settings:
            self.pending_id, method, params = self.settings.pop(0)
            return _rpc(id=self.pending_id, method=method, params={"sessionId": self.session_id, **params}), []
        self.pending_id = 3
        return _rpc(id=3, method="session/prompt", params={
            "sessionId": self.session_id, "prompt": [{"type": "text", "text": self.prompt}],
        }), [{"kind": "session", "native_id": self.session_id}, {"kind": "turn_started"}]

    def fail(self, text):
        self.finished = True
        return "", [{"kind": "turn_ended", "ok": False, "text": text[:4000]}]
