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
    import assistant_chat  # noqa: E402
    import import_sources  # noqa: E402
    import local_schedules  # noqa: E402
    import overview  # noqa: E402
    import schedule_sources  # noqa: E402
    from split_patch import patch_server  # noqa: E402

    assert config.TEST_MODE and config.RUNTIME_PROFILE == "public"
    assert config.DATA_DIR == ROOT / ".workbench-test" / str(config.PORT)
    config.PROJECTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    write_json(config.PROJECTS_JSON, {"projects": []})
    write_json(local_schedules.LOCAL_SCHEDULES_JSON, {"version": "1.0", "items": [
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
    write_json(local_schedules.LOCAL_SCHEDULES_JSON, {"items": [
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
    with patch_server("TEST_MODE", False), patch_server("google_sync_config_error", return_value=""), \
            patch_server("get_gcalendar_bin", return_value="synthetic-gcalendar"), \
            patch_server("google_tasks_available", return_value=True), \
            patch_server("save_remote_cache_to_disk"):
        with schedule_sources.CACHE_LOCK:
            schedule_sources.GOOGLE_CACHE["calendar_events"] = [{"id": "fixture-cal"}, {"id": "keep-cal"}]
            schedule_sources.GOOGLE_CACHE["tasks_data"] = {"counts": {"today": 2}, "items": [
                {"id": "fixture-task", "list_id": "list-1", "bucket": "today"},
                {"id": "keep-task", "list_id": "list-1", "bucket": "today"},
            ]}
        with patch_server("run_cmd", return_value=(0, "", "")) as cli:
            assert call_delete({"kind": "event", "item_id": "fixture-cal", "container_id": "cal-1"})[0] == 200
            assert cli.call_args.args[0] == ["synthetic-gcalendar", "mutate", "delete", "fixture-cal", "--cal", "cal-1"]
            assert call_delete({"kind": "task", "item_id": "fixture-task", "container_id": "list-1"})[0] == 200
            assert cli.call_args.args[0] == [str(import_sources.PYTHON_EXE), str(import_sources.GTASKS_CLI),
                                             "delete", "--list", "list-1", "--task-id", "fixture-task"]
        assert [x["id"] for x in schedule_sources.GOOGLE_CACHE["calendar_events"]] == ["keep-cal"]
        assert [x["id"] for x in schedule_sources.GOOGLE_CACHE["tasks_data"]["items"]] == ["keep-task"]
        with patch_server("run_cmd", return_value=(1, "synthetic failure", "")) as cli:
            code, failure = call_delete({"kind": "event", "item_id": "fixture-fail", "container_id": "cal-1"})
            assert code == 502 and "均已保留" in failure["error"]
            assert "fixture-fail" not in [x["id"] for x in schedule_sources.GOOGLE_CACHE["calendar_events"]]
            assert cli.called

        # A bound Calendar event can be deleted remotely while the right-hand card stays linked.
        bound_event = {"kind": "event", "item_id": "bound-cal", "container_id": "cal-1",
                       "source_name": "Synthetic calendar", "due_at": "2031-04-05T10:00:00+08:00",
                       "local": False}
        write_json(config.PROJECTS_JSON, {"projects": [{"id": "CARD-CAL", "name": "Synthetic card",
            "status": "in_progress", "linked_source": dict(bound_event)}]})
        with schedule_sources.CACHE_LOCK:
            schedule_sources.GOOGLE_CACHE["calendar_events"] = [{"id": "bound-cal", "cal_id": "cal-1"}]
        with patch_server("sync_projects_to_drive_async"), \
                patch_server("run_cmd", return_value=(0, "", "")) as cli:
            assert call_delete({"kind": "event", "item_id": "bound-cal", "container_id": "cal-1"})[0] == 200
            cli.assert_called_once()
        saved_card = server.load_json(config.PROJECTS_JSON)["projects"][0]
        assert saved_card["status"] == "in_progress"
        assert saved_card["linked_source"]["item_id"] == "bound-cal"
        assert saved_card["linked_source"]["calendar_event_deleted"] is True
        assert not any(row["id"] == "bound-cal" for row in schedule_sources.GOOGLE_CACHE["calendar_events"])

        # A failed remote delete must preserve both the cache row and the card relation/marker.
        write_json(config.PROJECTS_JSON, {"projects": [{"id": "CARD-CAL-FAIL", "name": "Synthetic card",
            "status": "in_progress", "linked_source": dict(bound_event)}]})
        with schedule_sources.CACHE_LOCK:
            schedule_sources.GOOGLE_CACHE["calendar_events"] = [{"id": "bound-cal", "cal_id": "cal-1"}]
        with patch_server("run_cmd", return_value=(1, "synthetic permission failure", "")):
            code, failure = call_delete({"kind": "event", "item_id": "bound-cal", "container_id": "cal-1"})
        assert code == 502 and "均已保留" in failure["error"]
        failed_card = server.load_json(config.PROJECTS_JSON)["projects"][0]
        assert failed_card["linked_source"].get("calendar_event_deleted") is None
        assert any(row["id"] == "bound-cal" for row in schedule_sources.GOOGLE_CACHE["calendar_events"])
        with patch_server("run_cmd", side_effect=OSError("synthetic process start failure")):
            code, failure = call_delete({"kind": "event", "item_id": "bound-cal", "container_id": "cal-1"})
        assert code == 502 and "均已保留" in failure["error"]
        failed_card = server.load_json(config.PROJECTS_JSON)["projects"][0]
        assert failed_card["linked_source"].get("calendar_event_deleted") is None
        assert any(row["id"] == "bound-cal" for row in schedule_sources.GOOGLE_CACHE["calendar_events"])

        # Successful empty authoritative list marks the binding; read/auth failures do not.
        import google_sync
        due = (local_schedules.workbench_now().date() + dt.timedelta(days=2)).isoformat()
        tracked_card = {"id": "CARD-EXT", "status": "in_progress", "linked_source": {
            "kind": "event", "item_id": "external-delete", "container_id": "cal-1",
            "local": False, "due_at": due,
        }}
        capped_list = json.dumps([{
            "id": f"event-{index}", "start": {"dateTime": f"{due}T10:00:00+08:00"},
            "end": {"dateTime": f"{due}T11:00:00+08:00"},
        } for index in range(50)])
        with patch.object(google_sync, "GOOGLE_ENABLED", True), \
                patch.object(google_sync, "get_gcalendar_bin", return_value="synthetic-gcalendar"), \
                patch.object(google_sync, "google_tasks_available", return_value=False), \
                patch.object(google_sync, "CALENDARS", [{"id": "cal-1", "name": "Synthetic", "color": "#fff"}]), \
                patch.object(google_sync, "refresh_proxy_env_if_needed"), \
                patch.object(google_sync.time, "sleep"):
            for result in ((1, "401 unauthorized", ""), (1, "503 service unavailable", ""),
                           (1, "network timeout", ""), (0, "not-json", ""), (0, capped_list, "")):
                with schedule_sources.CACHE_LOCK:
                    schedule_sources.GOOGLE_CACHE["calendar_events"] = [{"id": "external-delete", "cal_id": "cal-1",
                                                               "sort_ts": due, "raw_start": due}]
                with patch.object(google_sync, "run_cmd", return_value=result):
                    events, _tasks, warnings = google_sync.fetch_google_data(force=True)
                assert events and warnings and schedule_sources.GOOGLE_CACHE["calendar_fetch_status"]["cal-1"] is False
                write_json(config.PROJECTS_JSON, {"projects": [tracked_card]})
                with patch_server("google_available", return_value=True):
                    overview.build_overview(local_only=True)
                failed_card = server.load_json(config.PROJECTS_JSON)["projects"][0]
                assert not failed_card["linked_source"].get("calendar_event_deleted")

        with patch.object(google_sync, "GOOGLE_ENABLED", True), \
                patch.object(google_sync, "get_gcalendar_bin", return_value="synthetic-gcalendar"), \
                patch.object(google_sync, "google_tasks_available", return_value=False), \
                patch.object(google_sync, "CALENDARS", [{"id": "cal-1", "name": "Synthetic", "color": "#fff"}]), \
                patch.object(google_sync, "refresh_proxy_env_if_needed"), \
                patch.object(google_sync.time, "sleep"), \
                patch.object(google_sync, "run_cmd", return_value=(0, json.dumps([{
                    "id": "bound-cal", "summary": "stale synthetic row",
                    "start": {"dateTime": f"{due}T10:00:00+08:00"},
                    "end": {"dateTime": f"{due}T11:00:00+08:00"},
                }]), "")):
            events, _tasks, warnings = google_sync.fetch_google_data(force=True)
            assert events == [] and not warnings
            assert schedule_sources.GOOGLE_CACHE["calendar_fetch_status"]["cal-1"] is True
            write_json(config.PROJECTS_JSON, {"projects": [tracked_card]})
            with patch_server("google_available", return_value=True):
                view = overview.build_overview(local_only=True)
                assert view["reconciliation_pending"]
                assert view["projects"][0]["linked_source"]["calendar_event_deleted"] is True
                assert not server.load_json(config.PROJECTS_JSON)["projects"][0]["linked_source"].get("calendar_event_deleted")
                overview.build_overview(local_only=True, persist_reconciliation=True)
            external_card = server.load_json(config.PROJECTS_JSON)["projects"][0]
            assert external_card["linked_source"]["calendar_event_deleted"] is True

        write_json(config.PROJECTS_JSON, {"projects": [{"id": "CARD-G", "status": "active", "linked_source": {
            "kind": "task", "container_id": "list-1", "item_id": "bound-task",
        }}]})
        with patch_server("run_cmd") as cli:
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
