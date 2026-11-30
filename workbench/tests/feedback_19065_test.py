"""Synthetic acceptance coverage for the 19065 feedback batch."""
from __future__ import annotations

import json
import os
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
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        body = type(self).response_body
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

    assert config.TEST_MODE and config.WORKBENCH_PROFILE == "private"
    assert config.DATA_DIR == ROOT / ".workbench-test" / str(config.PORT)
    config.PROJECTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    write_json(config.PROJECTS_JSON, {"projects": []})
    write_json(server.LOCAL_SCHEDULES_JSON, {"version": "1.0", "items": [
        {"id": "fixture-local", "kind": "event", "name": "synthetic local", "start_at": "2031-01-01"},
    ]})

    # Local deletion succeeds; a bound local source is rejected without mutation.
    handler = Mock(spec=server.WorkbenchHandler)
    handler.handle_local_schedule_upsert.side_effect = lambda body: server.WorkbenchHandler.handle_local_schedule_upsert(handler, body)

    def call_delete(payload):
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_source_delete(handler, payload)
        return handler.send_json.call_args.args

    assert call_delete({"kind": "event", "item_id": "fixture-local", "local": True})[0] == 200
    assert not any(row["id"] == "fixture-local" for row in server.load_local_schedules())
    write_json(server.LOCAL_SCHEDULES_JSON, {"items": [
        {"id": "fixture-bound-local", "kind": "event", "name": "synthetic bound"},
    ]})
    write_json(config.PROJECTS_JSON, {"projects": [{"id": "CARD-L", "status": "active", "linked_source": {
        "local": True, "kind": "event", "item_id": "fixture-bound-local",
    }}]})
    code, rejected = call_delete({"kind": "event", "item_id": "fixture-bound-local", "local": True})
    assert code == 409 and "已绑定" in rejected["error"]
    assert server.load_local_schedules()[0]["id"] == "fixture-bound-local"

    # Mocked Google CLI/API: Calendar and Tasks success, rejection, and bound card.
    write_json(config.PROJECTS_JSON, {"projects": []})
    with patch.object(server, "TEST_MODE", False), patch.object(server, "GOOGLE_CONFIG_ERROR", ""), \
            patch.object(server, "get_gcalendar_bin", return_value="synthetic-gcalendar"), \
            patch.object(server, "google_tasks_available", return_value=True), \
            patch.object(server, "save_remote_cache_to_disk"):
        with server.CACHE_LOCK:
            server.GOOGLE_CACHE["calendar_events"] = [{"id": "fixture-cal"}, {"id": "keep-cal"}]
            server.GOOGLE_CACHE["tasks_data"] = {"counts": {"today": 2}, "items": [
                {"id": "fixture-task", "bucket": "today"}, {"id": "keep-task", "bucket": "today"},
            ]}
        with patch.object(server, "run_cmd", return_value=(0, "", "")) as cli:
            assert call_delete({"kind": "event", "item_id": "fixture-cal", "container_id": "cal-1"})[0] == 200
            assert cli.call_args.args[0] == ["synthetic-gcalendar", "mutate", "delete", "fixture-cal", "--cal", "cal-1"]
            assert call_delete({"kind": "task", "item_id": "fixture-task", "container_id": "list-1"})[0] == 200
            assert cli.call_args.args[0] == [str(server.PYTHON_EXE), str(server.GTASKS_CLI),
                                             "delete", "--list", "list-1", "--task-id", "fixture-task"]
        assert [x["id"] for x in server.GOOGLE_CACHE["calendar_events"]] == ["keep-cal"]
        assert [x["id"] for x in server.GOOGLE_CACHE["tasks_data"]["items"]] == ["keep-task"]
        with patch.object(server, "run_cmd", return_value=(1, "synthetic failure", "")) as cli:
            code, failure = call_delete({"kind": "event", "item_id": "fixture-fail", "container_id": "cal-1"})
            assert code == 502 and "均已保留" in failure["error"]
            assert "fixture-fail" not in [x["id"] for x in server.GOOGLE_CACHE["calendar_events"]]
            assert cli.called
        write_json(config.PROJECTS_JSON, {"projects": [{"id": "CARD-G", "status": "active", "linked_source": {
            "kind": "task", "container_id": "list-1", "item_id": "bound-task",
        }}]})
        with patch.object(server, "run_cmd") as cli:
            code, binding = call_delete({"kind": "task", "item_id": "bound-task", "container_id": "list-1"})
            assert code == 409 and "已绑定" in binding["error"]
            cli.assert_not_called()

    # Configured builtin model is actually invoked for paste; key stays fixture-only.
    ModelFixture.seen = []
    ModelFixture.status = 200
    ModelFixture.response_body = None
    model_server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
    model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
    model_thread.start()
    try:
        endpoint = f"http://127.0.0.1:{model_server.server_port}/v1"
        with patch.object(onboarding, "TEST_MODE", False), \
                patch.object(onboarding, "settings", return_value={"builtin_provider": "OpenAI 兼容",
                    "provider": "OpenAI 兼容", "builtin_model": ModelFixture.model, "custom_api": endpoint}), \
                patch.object(onboarding, "credential_names", return_value={"OpenAI 兼容"}), \
                patch.object(onboarding, "credential", return_value="synthetic-secret-fixture"), \
                patch.object(llm_service, "TEST_MODE", False), \
                patch.object(llm_service, "fetch_google_data", return_value=([], {"items": []}, [])):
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
            assert not malformed[0] and "正文" in malformed[1]
            bad_url = llm_service.call_openai_compatible("fixture", "http://127.0.0.1:bad/v1",
                                                          ModelFixture.model, "synthetic-secret-fixture", 2)
            assert not bad_url[0] and "格式无效" in bad_url[1]
            network = llm_service.call_openai_compatible("fixture", "http://127.0.0.1:1/v1",
                                                          ModelFixture.model, "synthetic-secret-fixture", 2)
            assert not network[0] and "连接" in network[1]
    finally:
        model_server.shutdown()
        model_thread.join()
        model_server.server_close()

    # Conversation history is validated and injected into the model prompt.
    captured = []
    overview = {"projects": [], "tasks": {"items": []}, "calendar_events": [], "attachments": []}
    with patch.object(server, "build_overview", return_value=overview), \
            patch.object(server, "call_llm_with_meta", side_effect=lambda prompt, **_kw: (captured.append(prompt) or True, "ok", "fixture")):
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": "What date was that?", "history": [
            {"role": "user", "content": "Synthetic meeting is on 2031-03-04."},
            {"role": "assistant", "content": "The synthetic date is 2031-03-04."},
        ]})
        assert handler.send_json.call_args.args[0] == 200
        assert "Synthetic meeting is on 2031-03-04." in captured[-1]
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": "x", "history": [{"role": "system", "content": "no"}]})
        assert handler.send_json.call_args.args[0] == 400
        handler.send_json.reset_mock()
        server.WorkbenchHandler.handle_llm_chat(handler, {"message": "x", "history": [{"role": "user", "content": "x" * 2001}]})
        assert handler.send_json.call_args.args[0] == 400

    print("FEEDBACK_19065_SYNTHETIC_ACCEPTANCE_OK")


if __name__ == "__main__":
    main()
