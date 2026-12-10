"""Synthetic acceptance coverage for the 19065 feedback batch."""
from __future__ import annotations

import json
import os
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ModelFixture(BaseHTTPRequestHandler):
    model = "fixture-model-19065"
    status = 200
    response_body = None
    seen = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        type(self).seen.append((self.path, data, self.headers.get("Authorization")))
        self.send_response(type(self).status)
        body = type(self).response_body
        if data.get("stream") and body is None and type(self).status == 200:
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            answer = json.dumps({"proposals": [{"summary": "synthetic paste proposal", "kind": "task",
                                                  "due_at": "2031-01-02"}]})
            for event in ({"choices": [{"delta": {"content": answer}, "finish_reason": None}]},
                          {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
                self.wfile.write(("data: " + json.dumps(event) + chr(10) + chr(10)).encode())
            self.wfile.write(("data: [DONE]" + chr(10) + chr(10)).encode())
            return
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if body is None:
            answer = json.dumps({"proposals": [{"summary": "synthetic paste proposal", "kind": "task",
                                                  "due_at": "2031-01-02"}]})
            body = {"choices": [{"message": {"content": answer}}]}
        self.wfile.write(json.dumps(body).encode())


def main():
    import config
    import llm_service
    import onboarding
    import server
    import assistant_chat  # noqa: E402
    import import_sources  # noqa: E402
    import local_schedules  # noqa: E402
    import overview  # noqa: E402
    from split_patch import patch_server  # noqa: E402
    import store_fixtures  # noqa: E402

    assert config.TEST_MODE and config.RUNTIME_PROFILE == "public"
    assert config.DATA_DIR == config.TEST_DATA_ROOT / str(config.PORT)
    store_fixtures.seed(projects={"projects": []})
    store_fixtures.seed(schedules=[
        {"id": "fixture-local", "kind": "event", "name": "synthetic local", "start_at": "2031-01-01"},
    ])

    # Local deletion succeeds; a bound local source is rejected without mutation.
    handler = Mock(spec=server.WorkbenchHandler)
    handler.handle_local_schedule_upsert.side_effect = lambda body: server.WorkbenchHandler.handle_local_schedule_upsert(handler, body)

    def call_delete(payload):
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_local_schedule_upsert(handler, {"action": "delete", "id": payload["item_id"]})
        return handler.send_json.call_args.args

    assert call_delete({"kind": "event", "item_id": "fixture-local", "local": True})[0] == 200
    assert not any(row["id"] == "fixture-local" for row in server.load_local_schedules())
    store_fixtures.seed(schedules=[
        {"id": "fixture-bound-local", "kind": "event", "name": "synthetic bound"},
    ])
    store_fixtures.seed(projects={"projects": [{"id": "CARD-L", "status": "active", "linked_source": {
        "local": True, "kind": "event", "item_id": "fixture-bound-local",
    }}]})
    code, rejected = call_delete({"kind": "event", "item_id": "fixture-bound-local", "local": True})
    assert code == 409 and "已绑定" in rejected["error"]
    assert server.load_local_schedules()[0]["id"] == "fixture-bound-local"

    # Configured builtin model is actually invoked for paste; key stays fixture-only.
    ModelFixture.seen = []
    ModelFixture.status = 200
    ModelFixture.response_body = None
    model_server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()
    try:
        endpoint = f"http://127.0.0.1:{model_server.server_port}/v1"
        fixture_settings = {
            **onboarding.settings(),
            "builtin_provider": "OpenAI 兼容",
            "provider": "OpenAI 兼容",
            "builtin_model": ModelFixture.model,
            "custom_api": endpoint,
        }
        with patch.object(onboarding, "TEST_MODE", False), \
                patch.object(onboarding, "settings", return_value=fixture_settings), \
                patch.object(onboarding, "credential_names", return_value={"OpenAI 兼容"}), \
                patch.object(onboarding, "credential", return_value="synthetic-secret-fixture"), \
                patch.object(llm_service, "TEST_MODE", False):
            result = llm_service.analyze_text_to_proposals("Synthetic request due Jan 2.", "手动粘贴文本")
            assert result["ok"] and result["proposals"][0]["summary"] == "synthetic paste proposal"
            assert result["model_used"] == ModelFixture.model
            assert ModelFixture.seen[-1][0] == "/v1/chat/completions"
            assert ModelFixture.seen[-1][1]["model"] == ModelFixture.model
            assert ModelFixture.seen[-1][2] == "Bearer synthetic-secret-fixture"
            ModelFixture.status = 401
            failure = llm_service.call_openai_compatible("fixture", endpoint, ModelFixture.model,
                                                          "synthetic-secret-fixture", 2)
            assert not failure[0] and "密钥" in failure[1]
            assert "synthetic-secret-fixture" not in failure[1]
            ModelFixture.status = 200
            ModelFixture.response_body = {"choices": []}
            malformed = llm_service.call_openai_compatible("fixture", endpoint, ModelFixture.model,
                                                            "synthetic-secret-fixture", 2)
            assert not malformed[0] and "没有返回任何内容" in malformed[1]
            bad_url = llm_service.call_openai_compatible("fixture", "http://127.0.0.1:bad/v1",
                                                          ModelFixture.model, "synthetic-secret-fixture", 2)
            assert not bad_url[0] and "格式无效" in bad_url[1]
            network = llm_service.call_openai_compatible("fixture", "http://127.0.0.1:1/v1",
                                                          ModelFixture.model, "synthetic-secret-fixture", 5)
            assert not network[0] and "连接" in network[1]
    finally:
        model_server.shutdown()
        model_thread.join()
        model_server.server_close()

    # Persisted conversation history is injected into the model prompt.
    captured = []
    overview = {"projects": [], "tasks": {"items": []}, "calendar_events": [], "attachments": []}
    write_json(assistant_chat.CHAT_HISTORY_JSON, {"messages": [
        {"role": "user", "content": "Synthetic meeting is on 2031-03-04."},
        {"role": "assistant", "content": "The synthetic date is 2031-03-04."},
    ]})

    def fake_llm(prompt_text="", *, messages=None, **_kw):
        captured.append(prompt_text if messages is None
                        else json.dumps(messages, ensure_ascii=False))
        return True, "ok", "fixture"

    with patch_server("build_overview", return_value=overview), \
            patch_server("call_llm_with_meta", side_effect=fake_llm):
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": "What date was that?"})
        assert handler.send_json.call_args.args[0] == 200
        assert "Synthetic meeting is on 2031-03-04." in captured[-1], captured
        saved = json.loads(assistant_chat.CHAT_HISTORY_JSON.read_text(encoding="utf-8"))["messages"]
        assert saved[-2:] == [{"role": "user", "content": "What date was that?"},
                              {"role": "assistant", "content": "ok"}]
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": ""})
        assert handler.send_json.call_args.args[0] == 400
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": "x" * 4001})
        assert handler.send_json.call_args.args[0] == 400

    print("FEEDBACK_19065_SYNTHETIC_ACCEPTANCE_OK")


if __name__ == "__main__":
    main()
