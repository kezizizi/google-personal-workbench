"""助手账号、DeepSeek 端点与实时事件流（/ws/events、/api/events/stream）的 HTTP 处理。

助手会话已由内置执行器取代（run_routes.py，ADR 0022）；这里不再有 /api/sessions。
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
import urllib.parse

from config import DATA_DIR, LOGGER, TEST_MODE
from agent_catalog import canonical_agent_name
from assistant_runtime import AssistantRuntime
from store_routes import store_runtime
import ws_protocol
import workbench_runtime


_DISPATCH_RUNTIME_LOCK = threading.Lock()


_DISPATCH_HEARTBEAT = 10


def _dispatch_runtime(http_server) -> AssistantRuntime:
    with _DISPATCH_RUNTIME_LOCK:
        if not hasattr(http_server, "dispatch_runtime"):
            closing = getattr(http_server, "dispatch_closing", None)
            if closing is not None and closing.is_set():
                raise RuntimeError("Dispatch is shutting down")

            def runner():
                from run_routes import builtin_runner

                return builtin_runner(http_server)

            http_server.dispatch_runtime = AssistantRuntime(DATA_DIR, runner=runner)
        return http_server.dispatch_runtime


def _dispatch_text(body, key, default=""):
    value = body.get(key, default)
    if not isinstance(value, str) or any(
        0xD800 <= ord(char) <= 0xDFFF or char == "\x00" for char in value
    ):
        raise ValueError(f"{key} must be valid text without NUL")
    return value

def _dispatch_error(exc):
    if isinstance(exc, KeyError):
        return 404, {"error": "Dispatch resource not found", "code": "not_found"}
    if isinstance(exc, PermissionError):
        return 403, {"error": str(exc), "code": "forbidden"}
    if isinstance(exc, FileNotFoundError):
        return 404, {"error": str(exc), "code": "not_found"}
    if isinstance(exc, (ValueError, NotADirectoryError, RecursionError)):
        return 400, {"error": str(exc), "code": "invalid_request"}
    if isinstance(exc, RuntimeError):
        return 409, {"error": str(exc), "code": "conflict"}
    if isinstance(exc, subprocess.CalledProcessError):
        return 409, {"error": "Could not create an isolated Git worktree", "code": "conflict"}
    LOGGER.error("Dispatch operation failed", exc_info=exc)
    return 500, {"error": "Dispatch operation failed", "code": "internal_error"}

def _next_dispatch_events(events, stop, closing=None):
    """Yield queued events, or None on an idle connection's heartbeat interval."""
    deadline = time.monotonic() + _DISPATCH_HEARTBEAT
    while not stop.is_set() and (closing is None or not closing.is_set()):
        try:
            event = events.get_nowait()
            yield event
        except queue.Empty:
            pass
        if time.monotonic() >= deadline:
            deadline = time.monotonic() + _DISPATCH_HEARTBEAT
            yield None
        if events.empty():
            stop.wait(0.05)


class DispatchRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_endpoint_profiles(self, body=None):
        """Saved platform choices for DeepSeek: which subscription is billed."""
        try:
            sessions = _dispatch_runtime(self.server)
            endpoints = sessions.endpoints
            if body is None:
                result = endpoints.snapshot()
            else:
                if TEST_MODE:
                    raise PermissionError("隔离测试实例禁用本机端点变更")
                action = _dispatch_text(body, "action")
                if action == "save":
                    endpoints.save(_dispatch_text(body, "label"), _dispatch_text(body, "platform"),
                                   _dispatch_text(body, "base_url"), _dispatch_text(body, "model"),
                                   _dispatch_text(body, "key"))
                    result = endpoints.snapshot()
                elif action == "remove":
                    endpoints.remove(_dispatch_text(body, "profile"))
                    result = endpoints.snapshot()
                elif action == "switch":
                    result = sessions.switch_endpoint(_dispatch_text(body, "profile"), body.get("confirmation"))
                elif action == "refresh":
                    result = endpoints.snapshot(refresh=True)
                else:
                    raise KeyError(action)
            self.send_json(200, result)
        except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.send_json(*_dispatch_error(exc))

    def handle_assistant_accounts(self, body=None):
        from assistant_accounts import PROVIDERS

        try:
            sessions = _dispatch_runtime(self.server)
            accounts = sessions.accounts
            if body is None:
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                names = set(query.get("agent", [])) & PROVIDERS
                if query.get("channel") == ["orca"]:
                    result = {name: {"active": "", "accounts": [], **accounts.status(name)}
                              for name in sorted(names)}
                else:
                    result = {name: accounts.snapshot(name) for name in sorted(names)}
            else:
                if TEST_MODE:
                    raise PermissionError("隔离测试实例禁用本机账号变更")
                action = _dispatch_text(body, "action")
                # Every account mutation names its assistant: switching decides
                # which subscription is billed, so the provider is never guessed.
                # `login` is Codex-only; `save` snapshots agy's current login.
                agent = canonical_agent_name(_dispatch_text(body, "agent", "Codex")) if "agent" in body else "Codex"
                if agent not in PROVIDERS:
                    raise ValueError(f"未知助手：{agent}")
                if action == "login":
                    if agent != "Codex":
                        raise ValueError(f"{agent} 没有工作台驱动的登录流程")
                    with accounts.lock:
                        result = {"account": accounts.login(_dispatch_text(body, "label"), _dispatch_text(body, "account"))}
                    result = accounts.snapshot("Codex")
                elif action == "save":
                    if agent != "Antigravity":
                        raise ValueError(f"{agent} 的账号由登录流程管理，无需保存当前登录")
                    accounts.antigravity_save(_dispatch_text(body, "label"))
                    result = accounts.snapshot("Antigravity")
                elif action == "switch":
                    result = sessions.switch_account(agent, _dispatch_text(body, "account"), body.get("confirmation"))
                elif action == "remove":
                    if agent == "Antigravity":
                        accounts.antigravity_remove(_dispatch_text(body, "account"))
                    else:
                        with accounts.lock:
                            accounts.remove_saved("Codex", _dispatch_text(body, "account"))
                    result = accounts.snapshot(agent)
                elif action == "refresh":
                    name = _dispatch_text(body, "agent")
                    if name not in PROVIDERS:
                        raise KeyError(name)
                    result = {name: accounts.snapshot(name, refresh=True)}
                else:
                    raise KeyError(action)
            self.send_json(200, result)
        except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.send_json(*_dispatch_error(exc))

    def handle_dispatch_sse(self):
        stop = getattr(self.server, "dispatch_closing", None) or threading.Event()
        self.close_connection = True
        self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
        try:
            session_events = queue.Queue(maxsize=512)
            with store_runtime(self.server).changes.attach(session_events):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                for event in _next_dispatch_events(session_events, stop):
                    if event is None:
                        payload = b": heartbeat\n\n"
                    else:
                        payload = (
                            f"event: {event['type']}\n"
                            f"data: {json.dumps(event, ensure_ascii=True)}\n\n"
                        ).encode("ascii")
                    self.wfile.write(payload)
                    self.wfile.flush()
        except OSError:
            LOGGER.debug("Dispatch event stream disconnected")

    def read_dispatch_websocket(self, conn, stop):
        try:
            while not stop.is_set() and (frame := ws_protocol.recv_frame(conn)) is not None:
                opcode, _ = frame
                if opcode == ws_protocol.CLOSE:
                    break
                if opcode not in {ws_protocol.PING, ws_protocol.PONG}:
                    ws_protocol.send_json(conn, {"type": "error", "error": "This stream only sends events"})
        except (OSError, EOFError, ws_protocol.WebSocketError):
            LOGGER.debug("Dispatch WebSocket disconnected")
        finally:
            stop.set()

    def handle_dispatch_websocket(self, parsed):
        if parsed.path != "/ws/events":
            self.send_json(404, {"error": "WebSocket route not found", "code": "not_found"})
            return
        events = queue.Queue(maxsize=512)
        with store_runtime(self.server).changes.attach(events):
            conn = ws_protocol.accept_websocket(self)
            if conn is None:
                return
            stop = threading.Event()
            self.connection.settimeout(3 * _DISPATCH_HEARTBEAT)
            reader = None
            try:
                reader = workbench_runtime.spawn("dispatch-ws-reader", self.read_dispatch_websocket, conn, stop)
                closing = getattr(self.server, "dispatch_closing", None)
                for event in _next_dispatch_events(events, stop, closing):
                    if event is None:
                        ws_protocol.send_frame(conn, ws_protocol.PING, b"")
                    else:
                        ws_protocol.send_json(conn, event)
            except OSError:
                LOGGER.debug("Dispatch WebSocket disconnected")
            finally:
                stop.set()
                ws_protocol.close_ws(conn)
                if reader is not None:
                    reader.join(timeout=1)
