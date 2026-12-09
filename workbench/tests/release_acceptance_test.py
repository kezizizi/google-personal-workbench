"""Run installed applications and update fixtures in a fresh temporary directory."""
import contextlib
import hashlib
import datetime as dt
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def request(port, path, body=None, origin=None):
    headers = {"Content-Type": "application/json"}
    if body is not None:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            csrf = re.search(rb'name="workbench-csrf" content="([^"]+)"', response.read())
        assert csrf, "Missing CSRF meta tag"
        headers["X-CSRF-Token"] = csrf[1].decode("ascii")
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def wait_ready(process, port, root):
    for _ in range(120):
        if process.poll() is not None:
            break
        try:
            if request(port, "/api/health")["port"] == port:
                return
        except OSError:
            time.sleep(0.15)
    log = root / "data/logs/launcher.log"
    details = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    raise AssertionError(f"Launcher did not reach health (exit={process.poll()}):\n{details}")


def stop(process, port, root):
    if os.name == "nt":
        stopped = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if stopped.returncode and process.poll() is None:
            # A restricted Windows token can terminate a known process but
            # cannot enumerate process trees. Verify the test listener first.
            try:
                setup = request(port, "/api/setup")
            except OSError:
                process.kill()
            else:
                assert Path(setup["data"]).resolve() == (root / "data").resolve()
                listeners = subprocess.check_output(["netstat", "-ano", "-p", "tcp"], text=True,
                                                    errors="replace")
                listener = re.search(rf"^\s*TCP\s+127\.0\.0\.1:{port}\s+\S+\s+LISTENING\s+(\d+)\s*$",
                                     listeners, re.MULTILINE)
                assert listener, f"Missing test listener on port {port}"
                os.kill(int(listener[1]), signal.SIGTERM)
    else:
        os.killpg(process.pid, 15)
    process.wait(timeout=10)


def fixture(app, destination, version, crash=False):
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in app.rglob("*"):
            name = path.relative_to(app).as_posix()
            if path.is_file() and name != "VERSION" and "__pycache__" not in name:
                if crash and name == "workbench/server.py":
                    archive.writestr(name, "raise SystemExit(29)\n")
                else:
                    archive.write(path, name)
        archive.writestr("VERSION", version + "\n")
    return {"version": version, "channel": "compiled" if (app / "workbench.exe").is_file() else "source",
            "url": destination.name,
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest()}


def verify_optional_integrations(root):
    if os.name != "nt" or not (root / "app/workbench/server.py").exists():
        return
    # 这里验证的是发行包内的生产模块；调用方可能带着 WORKBENCH_MODE=test 跑验收，
    # 但测试态的 DATA_DIR/连接策略会污染安装目录断言，因此先摘掉进程级覆盖。
    for name in ("WORKBENCH_MODE", "WORKBENCH_PROFILE", "WORKBENCH_DATA_DIR"):
        os.environ.pop(name, None)
    sys.path.insert(0, str(root / "app/workbench"))
    import google_oauth as google
    import onboarding
    inventories = {
        ("calendar", "/users/me/calendarList"): {
            "items": [{"id": "batch-calendar", "summary": "Fixture Calendar", "accessRole": "owner"}],
        },
        ("tasks", "/users/@me/lists"): {"items": [{"id": "preferred-list", "title": "Fixture Tasks"}]},
    }

    def google_inventory(service, method, path, *_args, **_kwargs):
        assert method == "GET" and (service, path) in inventories, (service, method, path)
        return inventories[service, path]

    with patch.object(google, "call", side_effect=google_inventory):
        check_optional_integrations(root, google, onboarding)


def check_optional_integrations(root, google, onboarding):
    assert onboarding.CONFIG.resolve() == (root / "data/config").resolve()

    with patch.object(onboarding, "probe_provider", return_value=True):
        assert onboarding.save_step("credential", {"provider": "Gemini", "key": "fixture-only"})["saved"]
    assert onboarding.credential("Gemini") == "fixture-only"
    assert b"fixture-only" not in (root / "data/config/credentials.dpapi.json").read_bytes()
    assert "fixture-only" not in json.dumps(onboarding.status())
    from urllib.parse import parse_qs, urlsplit
    import config
    client = {"installed": {"client_id": "fixture.apps.googleusercontent.com", "client_secret": "fixture-only"}}

    config.update_google_flags(enabled=False, drive_enabled=False,
                               service_enabled={"calendar": False, "tasks": True})
    config_file = root / "data/config/google.json"
    before_consent = config_file.read_bytes()
    opened = google.begin({"enabled": True, "client": client})
    tasks_only = parse_qs(urlsplit(opened["url"]).query)
    assert config_file.read_bytes() == before_consent
    oauth_result = {"refresh_token": "batch-refresh", "access_token": "batch-access"}
    preferred_task_list = {"id": "preferred-list", "title": "Fixture Tasks"}
    with (
        patch.object(google, "form", return_value=oauth_result),
        patch.object(google, "ensure_calendar") as calendar,
        patch.object(google, "list_items", return_value=[preferred_task_list]),
        patch.object(google, "ensure_drive") as drive,
    ):
        assert google.finish({"state": tasks_only["state"], "code": ["code"]})
        calendar.assert_not_called()
        drive.assert_not_called()
    assert google.available("tasks") and not google.available("calendar")
    assert config.GOOGLE_KERNEL_CONFIG["calendar"]["enabled"] is False

    google.disable()
    onboarding.save_credential("google:bundle", "")
    config.update_google_flags(drive_enabled=True, service_enabled={"calendar": True})

    def begin_attempt():
        # A legacy caller requesting one service still receives the full bundle.
        opened = google.begin({"service": "calendar", "enabled": True, "client": client})
        params = parse_qs(urlsplit(opened["url"]).query)
        assert params["code_challenge_method"] == ["S256"]
        assert params["scope"] == [" ".join(google.SCOPES.values())], params
        return {"state": params["state"], "code": ["code"]}

    assert not google.finish({"state": ["invalid"], "code": ["code"]})
    with (
        patch.object(google, "form", return_value=oauth_result),
        patch.object(google, "ensure_calendar", return_value="batch-calendar"),
        patch.object(google, "list_items", return_value=[preferred_task_list]),
        patch.object(google, "ensure_drive", side_effect=[OSError("fixture failure"), "batch-drive"]),
    ):
        assert not google.finish(begin_attempt())
        assert not onboarding.status()["google_linked"]
        assert all(not google.available(service) for service in google.SCOPES)
        assert not onboarding.credential("google:bundle")
        assert google.finish(begin_attempt())
    assert onboarding.status()["google_linked"]
    assert onboarding.settings()["schedule_mode"] == "google"
    assert all(google.available(service) for service in google.SCOPES)
    import google_sync
    from split_patch import patch_google_sync

    remote = {"name": "Fixture event", "linked_source": {
        "kind": "event", "item_id": "fixture-event", "container_id": "batch-calendar",
        "due_at": "2030-01-02T09:00:00+08:00", "end_at": "2030-01-02T10:00:00+08:00",
        "location": "Fixture location", "sync_time_pending": True, "sync_location_pending": True,
    }}
    with (
        patch.object(google_sync.threading, "Thread") as thread,
        patch_google_sync("_run_source_cmd_with_retry", return_value=(0, "", "")) as command,
        patch_google_sync("save_remote_cache_to_disk"),
    ):
        thread.side_effect = lambda target, **kwargs: Mock(start=target)
        assert google_sync.sync_source_back_async(remote)
        args = command.call_args.args[0]
        assert args[:6] == ["workbench-calendar", "mutate", "update", "fixture-event", "--cal", "batch-calendar"]
        assert args[args.index("--location") + 1] == "Fixture location"
        assert args[args.index("--start") + 1] == remote["linked_source"]["due_at"]
        assert not google_sync.sync_source_back_async(
            dict(remote, linked_source=dict(remote["linked_source"], local=True)))
    import server
    import import_sources  # noqa: E402
    import local_schedules  # noqa: E402
    import overview as overview_module  # noqa: E402
    import wechat_archive  # noqa: E402
    from split_patch import patch_google_sync, patch_server  # noqa: E402
    from config import normalize_schedule_time

    onboarding.save_step("timezone", {"browser_time_zone": "Asia/Shanghai"})
    assert onboarding.status()["time_zone"] == "Asia/Shanghai"
    onboarding.save_step("timezone", {"time_zone": "America/New_York"})
    assert onboarding.status()["time_zone"] == "America/New_York"
    assert normalize_schedule_time("2030-01-02T09:00").endswith("-05:00")
    assert normalize_schedule_time("2030-07-02T09:00").endswith("-04:00")
    try:
        normalize_schedule_time("2030-03-10T02:30")
    except ValueError:
        pass
    else:
        raise AssertionError("A nonexistent DST time was accepted")

    handler = Mock(spec=server.WorkbenchHandler)
    import store_fixtures
    original = (store_fixtures.projects(), store_fixtures.schedules())
    common = {"name": "Calendar fixture", "background": "Context", "goal": "Result"}
    containers = {
        "calendars": [{"id": "batch-calendar", "name": "Personal Workbench", "color": "#0284C7"}],
        "tasklists": [{"id": "preferred-list", "title": "Fixture Tasks"}],
        "default_calendar_id": "batch-calendar",
        "preferred_tasklist_id": "preferred-list",
    }
    with (
        patch_server("google_containers", return_value=containers),
        # The Schedule Source write seam lives in google_sync after the
        # architecture deepening, so the fake CLI is bound there.
        patch_google_sync("get_gcalendar_bin", return_value="synthetic-gcalendar"),
        patch_server("get_gcalendar_bin", return_value="synthetic-gcalendar"),
        patch_google_sync("run_cmd", side_effect=[
            (0, '{"id": "created-event"}', ""),
            (0, '{"id": "created-task", "list_id": "preferred-list", "list_title": "Fixture Tasks"}', ""),
        ]) as run_cmd,
    ):
        server.WorkbenchHandler.handle_schedule_create(handler, dict(
            common, kind="event", start_at="2030-07-02T09:00", end_at="2030-07-02T10:15", location="Fixture room"))
        assert handler.send_json.call_args.args[0] == 200, handler.send_json.call_args
        server.WorkbenchHandler.handle_schedule_create(handler, dict(common, kind="task", deadline_at="2030-07-03"))
        assert handler.send_json.call_args.args[0] == 200, handler.send_json.call_args
        event_cmd, task_cmd = (call.args[0] for call in run_cmd.call_args_list)
        assert event_cmd[:5] == ["synthetic-gcalendar", "mutate", "create", "--cal", "batch-calendar"]
        assert event_cmd[event_cmd.index("--summary") + 1] == "Calendar fixture"
        assert event_cmd[event_cmd.index("--start") + 1] == "2030-07-02T09:00:00-04:00"
        assert event_cmd[event_cmd.index("--end") + 1] == "2030-07-02T10:15:00-04:00"
        assert event_cmd[event_cmd.index("--description") + 1] == "[背景] Context\n[目标] Result"
        assert event_cmd[event_cmd.index("--location") + 1] == "Fixture room"
        assert event_cmd[event_cmd.index("--time-zone") + 1] == "America/New_York"
        assert task_cmd[:4] == [str(import_sources.PYTHON_EXE), str(import_sources.GTASKS_CLI), "add", "--list"]
        assert task_cmd[task_cmd.index("--list") + 1] == "preferred-list"
        assert task_cmd[task_cmd.index("--title") + 1] == "Calendar fixture"
        assert task_cmd[task_cmd.index("--due") + 1] == "2030-07-03"
        assert task_cmd[task_cmd.index("--notes") + 1] == "[背景] Context\n[目标] Result"
        assert task_cmd[-1] == "--existing-list"
    assert (store_fixtures.projects(), store_fixtures.schedules()) == original
    events, tasks, _, _ = google_sync.get_cached_google_data()
    assert any(e["id"] == "created-event" and e["time_label"] == "09:00" for e in events)
    assert any(t["id"] == "created-task" and t["list_id"] == "preferred-list" for t in tasks["items"])
    assert any(t["id"] == "created-task" and t["due_date"] == "2030-07-03" for t in tasks["items"])
    source_notes = "[背景] Context\n[目标] Result\n[进展]\n- Keep progress\n[卡点]\n- Keep blocker"
    remote_sources = {
        "calendar": {"id": "created-event", "etag": '"event-v1"'},
        "tasks": {"id": "created-task", "etag": '"task-v1"', "due": "2030-07-03T00:00:00.000Z"},
    }

    def remote_source(service, method, _path, *, payload=None, if_match=None):
        remote_item = remote_sources[service]
        if method == "PATCH":
            assert if_match == remote_item["etag"]
            remote_item.update(payload)
        else:
            assert method == "GET"
        return remote_item.copy()

    with (
        patch.object(google, "list_items", return_value=[preferred_task_list]),
        patch.object(google, "call", side_effect=remote_source) as call,
        patch_server("run_cmd", return_value=(0, "", "")) as complete,
    ):
        server.WorkbenchHandler.handle_source_update(handler, {
            "kind": "event", "item_id": "created-event", "container_id": "batch-calendar",
            "title": "Updated event", "notes": source_notes, "location": "Updated room",
            "start_at": "2030-07-04", "end_at": "2030-07-06", "base": {}, "confirm_notes": True,
        })
        assert handler.send_json.call_args.args[0] == 200, handler.send_json.call_args
        assert call.call_args.args == ("calendar", "PATCH", "/calendars/batch-calendar/events/created-event")
        assert call.call_args.kwargs["payload"] == {
            "summary": "Updated event", "description": source_notes, "location": "Updated room",
            "start": {"date": "2030-07-04"}, "end": {"date": "2030-07-06"},
        }
        server.WorkbenchHandler.handle_source_update(handler, {
            "kind": "task", "item_id": "created-task", "container_id": "preferred-list",
            "title": "Updated task", "notes": source_notes, "due_at": "", "base": {"due_at": "2030-07-03"},
        })
        assert handler.send_json.call_args.args[0] == 200
        assert call.call_args.args == ("tasks", "PATCH", "/lists/preferred-list/tasks/created-task")
        assert call.call_args.kwargs["payload"] == {"title": "Updated task", "notes": source_notes, "due": None}
        events, tasks, _, _ = google_sync.get_cached_google_data()
        assert any(e["id"] == "created-event" and e["raw_end"] == "2030-07-06"
                   and e["description"] == source_notes for e in events)
        assert any(t["id"] == "created-task" and t["due_date"] is None
                   and t["notes"] == source_notes for t in tasks["items"])
        server.WorkbenchHandler.handle_task_complete(handler, {"list_id": "preferred-list", "task_id": "created-task"})
        assert handler.send_json.call_args.args[0] == 200
        assert complete.call_args.args[0][2:] == ["complete", "--list", "preferred-list", "--task-id", "created-task"]
        assert any(t["id"] == "created-task" and t["status"] == "completed"
                   for t in google_sync.get_cached_google_data()[1]["items"])
    print("PORTABLE_GOOGLE_SOURCE_UPDATE_AND_COMPLETE_OK", flush=True)
    onboarding.save_step("timezone", {"time_zone": "auto"})
    assert onboarding.status()["time_zone"] == "Asia/Shanghai"
    print("PORTABLE_GOOGLE_CREATE_AND_TIME_ZONES_OK", flush=True)

    from scripts import wechat_collector

    def collect_fixture(args):
        wechat_collector.print(json.dumps({"ok": True, "total_messages": 0}))
        return 0

    collector = Mock(side_effect=collect_fixture)
    fake_wechat_cli = root / "fixture-wechat-cli.cmd"
    fake_wechat_cli.write_text("@exit /b 1\n", encoding="ascii")
    onboarding.wechat_config_path().write_text(
        json.dumps({"enabled": True, "cli_path": str(fake_wechat_cli)}), encoding="utf-8")
    with (
        patch.object(onboarding, "settings", return_value={"wechat": True}),
        patch.object(wechat_collector, "_run_collection", collector),
    ):
        assert not wechat_archive.wechat_collection_start()
        server.WorkbenchHandler.handle_collect_wechat(handler, {})
        handler.send_json.assert_called_with(200, {"ok": True, "total_messages": 0})
        args = collector.call_args.args[0]
        assert args.hours == 72 and not args.no_advance and not args.since_last
        archive = overview_module.WECHAT_DIR / "2030-01-08_1200_wechat_raw.json"
        archive.write_text('{"window":{"end":"2030-01-08 12:00:00"},"errors":[]}', encoding="utf-8")
        assert wechat_archive.wechat_collection_start() == "2030-01-08 12:00:00"
        server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "since_last"})
        handler.send_json.assert_called_with(200, {"ok": True, "total_messages": 0})
        args = collector.call_args.args[0]
        assert args.since_last and args.hours is None and not args.no_advance
        server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 7})
        handler.send_json.assert_called_with(200, {"ok": True, "total_messages": 0})
        args = collector.call_args.args[0]
        assert args.hours == 168 and args.no_advance and not args.since_last
        for invalid in (0, True, 1.5, "7"):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": invalid})
            assert handler.send_json.call_args.args[0] == 400
        assert collector.call_count == 3

    watermark = root / "collection-window-fixture.json"
    watermark.write_text('{"last_end_time":"2030-01-08 12:00:00"}', encoding="utf-8")
    now = dt.datetime(2030, 1, 10, 12)
    start, _, _ = wechat_collector.compute_window(now, None, 1, 24, watermark, since_last=True)
    assert start == dt.datetime(2030, 1, 8, 12)
    start, _, _ = wechat_collector.compute_window(now, 168, 1, 24, watermark)
    assert start == dt.datetime(2030, 1, 3, 12)
    print("PORTABLE_WECHAT_COLLECTION_RANGE_OK", flush=True)

    onboarding.save_step("schedule", {"mode": "local"})
    assert all(not google.available(service) for service in google.SCOPES)
    assert not google_sync.sync_source_back_async(remote)
    google.disable()
    base_settings = onboarding.settings()
    with patch_server("onboarding_settings", return_value={**base_settings, "wechat": False}):
        overview = overview_module.build_overview(local_only=True)
        assert overview["messages_mode"] == "manual"
        assert overview["wechat_has_collected"] and overview["wechat_last_collected_at"] == "2030-01-08 12:00:00"
    with patch_server("onboarding_settings", return_value={
        **base_settings, "wechat": True, "wechat_automation": True, "frequency": "two_hours",
    }):
        assert overview_module.build_overview(local_only=True)["messages_mode"] == "auto"
    print("PORTABLE_DPAPI_AND_MOCK_OAUTH_OK", flush=True)

    fixture_message = "Synthetic inbox: schedule a fixture task on Jan 2."

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            authorized = self.path == "/v1/models" and self.headers.get("Authorization") == "Bearer fixture-openai-key"
            self.send_response(200 if authorized else 401)
            self.end_headers()

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions" and data["model"] == "fixture-model"
            assert self.headers.get("Authorization") == "Bearer fixture-openai-key"
            content = data["messages"][0]["content"]
            answer = (json.dumps({"proposals": [{
                "summary": "Fixture task", "kind": "task", "due_at": "2030-01-02",
                "goal": "Schedule the fixture task", "evidence": fixture_message,
            }]})
                      if "proposals" in content else "Fixture daily briefing")
            payload = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

    import server
    import import_sources  # noqa: E402
    import local_schedules  # noqa: E402
    import overview as overview_module  # noqa: E402
    import wechat_archive  # noqa: E402
    from split_patch import patch_server  # noqa: E402
    fixture_log = overview_module.WECHAT_DIR / "fixture_wechat_raw.md"
    fixture_log.write_text(fixture_message, encoding="utf-8")
    onboarding.update_settings(wechat=True, wechat_automation=True, wechat_schedule_mode="fixed_times",
                               wechat_fixed_times=["09:00", "18:00"], brief_mode="wechat")
    scope = dt.datetime(2030, 1, 1, 9)
    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as model:
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{model.server_port}/v1"
            configuration = {"provider": "OpenAI 兼容", "custom_api": url,
                             "builtin_model": "fixture-model", "key": "fixture-openai-key"}
            assert onboarding.save_step("credential", configuration)["saved"]
            assert onboarding.settings()["custom_api"] == url
            assert onboarding.settings()["builtin_model"] == "fixture-model"
            try:
                onboarding.save_step("credential", dict(configuration, key="invalid-key", builtin_model="bad-model"))
            except ValueError:
                pass
            else:
                raise AssertionError("Invalid credentials were accepted")
            assert onboarding.settings()["builtin_model"] == "fixture-model"
            assert onboarding.credential("OpenAI 兼容") == "fixture-openai-key"
            def collect_scheduled(_args):
                wechat_collector.print(json.dumps({"ok": True, "total_messages": 1, "md_path": str(fixture_log)}))
                return 0

            with (patch.object(onboarding, "TEST_MODE", False),
                  patch.object(wechat_collector, "_run_collection", side_effect=collect_scheduled) as collector):
                code = onboarding.run_scheduled_wechat(scope, server.run_wechat_follow_up)
                assert code == 0, (code, onboarding.wechat_schedule_config(),
                                   onboarding.settings().get("wechat_last_schedule"))
                assert onboarding.run_scheduled_wechat(scope, server.run_wechat_follow_up) is None
                assert collector.call_count == 1
        finally:
            model.shutdown()
            thread.join()
    candidates = json.loads(wechat_archive.wechat_proposals_path(fixture_log).read_text(encoding="utf-8"))
    assert candidates["ok"] and len(candidates["proposals"]) == 1, candidates
    assert candidates["proposals"][0]["summary"] == "Fixture task"
    assert any("Fixture daily briefing" in path.read_text(encoding="utf-8")
               for path in overview_module.BRIEFS_DIR.glob("*_human.md"))
    onboarding.update_settings(wechat=False, wechat_automation=False)
    print("PORTABLE_SCHEDULER_AND_OPENAI_PROTOCOL_OK", flush=True)


def verify_local_schedules(port):
    def post(path, **body):
        return request(port, f"/api/{path}", body)

    def overview():
        return request(port, "/api/overview?local_only=1")

    projects = "projects/upsert"
    schedules = "schedules/create"
    day = dt.date.today().isoformat()
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    with ThreadPoolExecutor(max_workers=8) as pool:
        events = list(pool.map(lambda i: post(
            schedules, kind="event", name=f"Independent event {i}",
            category="study", background="Fixture background", goal="Persist the goal",
            start_at=day + "T09:00", end_at=day + "T10:00",
        )["item"], range(12)))
        state = overview()
        assert not state["projects"], state["projects"]
        assert {e["id"] for e in events} <= {e["id"] for e in state["calendar_events"]}
        assert state["calendar_events"][0]["description"] == "[\u80cc\u666f] Fixture background\n[\u76ee\u6807] Persist the goal"

        def bind(event, kind="event"):
            return post(projects, action="create_from_source", kind=kind,
                        item_id=event["id"], local=True, summary=event["name"])["project"]

        duplicates = list(pool.map(bind, [events[0]] * 8))
        assert len({card["id"] for card in duplicates}) == 1
        other = list(pool.map(bind, events[1:]))
        assert len({card["id"] for card in [duplicates[0], *other]}) == len(events)
    card = duplicates[0]
    assert card["goal"] == "Persist the goal" and card["category"] == "study"
    saved = post(projects, id=card["id"], start_at=day + "T11:00", end_at=day + "T12:00",
                 location="Updated location", add_progress="Fixture progress")
    assert saved["drive_sync"] == "disabled" and saved["source_sync"] == "idle", saved
    try:
        post(projects, id=card["id"], start_at=day + "T13:00", end_at=day + "T12:00",
             location="Invalid change")
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
    else:
        raise AssertionError("An end time before the start was accepted")
    event = next(e for e in overview()["calendar_events"] if e["id"] == events[0]["id"])
    assert event["time_label"] == "11:00" and "T12:00" in event["end_at"] and event["location"] == "Updated location"
    post(projects, action="delete", id=card["id"])
    event = next(e for e in overview()["calendar_events"] if e["id"] == events[0]["id"])
    assert event["bound_project_id"] is None and event["location"] == "Updated location"
    task = post(schedules, kind="task", name="Independent task", deadline_at=day, background="Task context", goal="Task goal")["item"]
    assert next(t for t in overview()["tasks"]["items"] if t["id"] == task["id"])["notes"] == "[\u80cc\u666f] Task context\n[\u76ee\u6807] Task goal"
    card = bind(task, "task")
    assert card["deadline_at"] == day
    changed = post(projects, id=card["id"], due_at=tomorrow)["project"]
    assert changed["linked_source"]["due_at"] == changed["deadline_at"] == tomorrow
    assert next(t for t in overview()["tasks"]["items"] if t["id"] == task["id"])["due_date"] == tomorrow
    completed = post("tasks/complete", list_id="local", task_id=task["id"])
    assert completed["updated_projects"][0]["status"] == "done"
    assert not post("tasks/complete", list_id="local", task_id=task["id"])["updated_projects"]
    assert not any(t["id"] == task["id"] for t in overview()["tasks"]["items"])
    ongoing = post(projects, action="create", name="Ongoing")["project"]
    assert ongoing["linked_source"] is None
    icon_choices = ("book", "briefcase", "users", "flag", "grid", "heart", "layers", "calendar",
                    "clock", "target", "activity", "note", "file", "folder", "tag", "link", "pin",
                    "sparkles", "archive", "check")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda icon: post("categories/upsert", action="create", name=f"Icon {icon}", icon=icon),
                      icon_choices))
    assert set(icon_choices) == {c.get("icon") for c in overview()["categories"] if c["name"].startswith("Icon ")}
    print("PORTABLE_LOCAL_SCHEDULE_LIFECYCLE_OK", flush=True)


@contextlib.contextmanager
def closed_databases():
    """The in-process checks open the portable Data Dir's database; release it before the directory goes."""
    try:
        yield
    finally:
        import store_db

        store_db.close_all()


def run(artifact):
    repository = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repository / "scripts"))
    from package_release import TEXT_SUFFIXES, sensitive_text_hit
    with zipfile.ZipFile(artifact) as archive:
        names = set(archive.namelist())
        required_templates = {"config/workbench.example.json", "config/google.example.json",
                              "config/google_config.example.json", "config/wechat.example.json",
                              "config/tools.example.json"}
        assert required_templates <= names, required_templates - names
        if "app/workbench/server.py" in names:
            # The source channel ships the React build and nothing else under static/.
            static = {name for name in names if name.startswith("app/workbench/static/") and not name.endswith("/")}
            assert "app/workbench/static/dist/index.html" in static, sorted(static)
            assets = static - {"app/workbench/static/dist/index.html"}
            assert all(re.fullmatch(r"app/workbench/static/dist/assets/[A-Za-z0-9_-]+\.(?:css|js)", name)
                       for name in assets), sorted(assets)
            assert {Path(name).suffix for name in assets} == {".css", ".js"}, sorted(assets)
        for name in names:
            if Path(name).suffix.lower() not in TEXT_SUFFIXES:
                continue
            content = archive.read(name).decode("utf-8-sig")
            assert not sensitive_text_hit(content), name
        for name in required_templates - {"config/google_config.example.json"}:
            parsed = json.loads(archive.read(name))
            if name == "config/google.example.json":
                assert parsed["enabled"] is False and parsed["drive"]["enabled"] is False
            if name == "config/wechat.example.json":
                assert parsed["enabled"] is False and parsed["protected_subtrees"] == []
    with tempfile.TemporaryDirectory(prefix="workbench-portable-acceptance-") as tmp, closed_databases():
        # The installed server reports the resolved data path, including on Windows.
        root = Path(tmp).resolve()
        with zipfile.ZipFile(artifact) as archive:
            assert "data/" in archive.namelist()
            assert not any(name.startswith("data/") and name != "data/" for name in archive.namelist())
            archive.extractall(root)
        sys.path.insert(0, str(root))
        import updater

        mock_installer = root / "mock_install.ps1"
        mock_installer.write_text(
            "param([switch]$DryRun,[switch]$Json,[string]$InstallDir='')\n"
            "$tool = Join-Path $env:TEMP 'wb-mock-wechat-cli.exe'\n"
            "Set-Content -LiteralPath $tool -Value 'mock' -NoNewline\n"
            "@{ state='ready'; message='ok'; tool=$tool } | ConvertTo-Json -Compress\n",
            encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("WORKBENCH_")}
        env["WORKBENCH_INSTALL_SCRIPT"] = str(mock_installer)
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            taken = occupied.getsockname()[1]
            subprocess.run([sys.executable, "launcher.py", "--initialize-only", "--port", str(taken)],
                           cwd=root, env=env, check=True)
        selected = int((root / "data/.env").read_text().split("=")[1])
        assert selected != taken and selected != 18765
        args = [sys.executable, "launcher.py", "--no-browser", "--port", str(selected)]

        def start():
            return subprocess.Popen(args, cwd=root, env=env, start_new_session=os.name != "nt")

        process = start()
        try:
            wait_ready(process, selected, root)
            with urllib.request.urlopen(f"http://127.0.0.1:{selected}/", timeout=5) as response:
                entry = response.read()
            assert b'id="root"' in entry and b"/dist/assets/" in entry, entry[:200]
            status = request(selected, "/api/setup")
            assert not status["settings"].get("complete")
            assert Path(status["data"]) == root / "data"
            categories = request(selected, "/api/overview?local_only=1")["categories"]
            assert [item["name"] for item in categories] == ["学习", "工作", "个人生活"], categories
            detected = request(selected, "/api/setup/detect-agents", {})
            assert isinstance(detected.get("installed"), list), detected
            installed = request(selected, "/api/setup/install-wechat-collector", {})
            assert installed.get("state") == "ready" and installed.get("tool"), installed
            assert request(selected, "/api/setup")["wechat_available"]
            try:
                request(selected, "/api/setup/complete", {}, origin="https://example.invalid")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
            else:
                raise AssertionError("Foreign Origin was accepted")
            request(selected, "/api/setup/messages", {"wechat": False, "frequency": "manual"})
            assert request(selected, "/api/setup")["settings"]["message_source"] == "manual"
            request(selected, "/api/setup/messages", {
                "wechat": False, "frequency": "custom", "custom_mode": "times",
                "custom_times": ["09", "18"],
            })
            custom = request(selected, "/api/setup")["settings"]
            assert custom["custom_mode"] == "times" and custom["custom_times"] == [9, 18], custom
            request(selected, "/api/setup/messages", {"wechat": False, "frequency": "manual"})
            request(selected, "/api/setup/schedule", {"mode": "local"})
            assert request(selected, "/api/setup")["settings"]["schedule_mode"] == "local"
            verify_local_schedules(selected)
            event = request(selected, "/api/projects/upsert", {"action": "create", "id": "LOCAL-EVENT",
                    "name": "Local schedule fixture", "local_schedule": True,
                    "deadline_at": "2030-01-03", "start_at": "2030-01-03T09:30"})
            assert event["project"]["local_schedule"]["start_at"] == "2030-01-03T09:30", event
            try:
                request(selected, "/api/projects/upsert", {"action": "create", "id": "LOCAL-BAD",
                        "name": "Bad local schedule", "local_schedule": True,
                        "deadline_at": "2030-01-03", "start_at": "09:30"})
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError("Invalid local schedule start time was accepted")
            overview = request(selected, "/api/overview?local_only=1")
            assert any(item.get("id") == "local:LOCAL-EVENT" and item.get("date") == "2030-01-03"
                       for item in overview["calendar_events"]), overview["calendar_events"]
            skill_root = root / "skill-target"
            installed_skill = request(selected, "/api/setup/install-skill", {"target_root": str(skill_root)})
            assert installed_skill["state"] == "ready", installed_skill
            skill_text = (skill_root / "workbench-ops/SKILL.md").read_text(encoding="utf-8")
            assert "127.0.0.1:PORT" in skill_text
            again = request(selected, "/api/setup/install-skill", {"target_root": str(skill_root)})
            assert again["state"] == "exists", again
            request(selected, "/api/projects/upsert", {"action": "delete", "id": "LOCAL-EVENT"})
            request(selected, "/api/setup/ai", {"selected": ["DeepSeek"],
                    "routing": {"organize": {"agent": "DeepSeek", "model": "local-fixture"}}})
            for service in ("calendar", "tasks", "drive"):
                request(selected, "/api/setup/google", {"service": service, "enabled": False})
            request(selected, "/api/projects/upsert", {"action": "create", "id": "ONBOARDING-SAMPLE",
                    "name": "Portable fixture", "deadline_at": "2030-01-01"})
            generated = request(selected, "/api/llm/generate-prompt", {
                "project_id": "ONBOARDING-SAMPLE", "agents": ["Codex"], "local": True, "channel": "orca",
            })
            assert generated["ok"] and generated["mode"] == "fallback" and generated["model_used"] == "", generated
            prompt = generated["prompt"]
            assert "Portable fixture" in prompt and "Codex" in prompt, prompt
            request(selected, "/api/setup/ai", {
                "selected": ["DeepSeek", "Codex CLI"], "provider": "DeepSeek",
                "routing": {"code": {"agents": ["Codex CLI", "DeepSeek"], "model": ""}},
                "roles": {"custom_demo": "演示任务"}, "preserve_routes": True,
                "disabled_tasks": ["organize"],
            })
            saved = request(selected, "/api/setup")["routing"]
            assert saved["code"]["agents"] == ["Codex CLI", "DeepSeek"], saved
            assert saved["code"]["agent"] == "Codex CLI", saved
            assert saved["_roles"]["custom_demo"] == "演示任务", saved
            assert saved["organize"]["model"] == "local-fixture", saved
            assert saved["_disabled_tasks"] == ["organize"], saved
            assistants = request(selected, "/api/overview?local_only=1")["assistant_agents"]
            assert assistants == ["DeepSeek", "Codex"], assistants
            request(selected, "/api/projects/upsert", {"action": "update", "id": "ONBOARDING-SAMPLE",
                    "status": "done", "completed": ["Fixture output"]})
            adopted = request(selected, "/api/wechat/adopt-proposals", {"proposals": [
                {"summary": "Offline event", "kind": "event", "mode": "create",
                 "start_at": "2030-01-02T09:00:00+08:00", "end_at": "2030-01-02T10:00:00+08:00",
                 "source_key": "fixture:1", "candidate_revision": 0},
            ]})
            assert adopted["ok"] and len(adopted["adopted"]) == 1, adopted
            source, = adopted["adopted"]
            assert source["local"] and not adopted["created_projects"], adopted
            overview = request(selected, "/api/overview?local_only=1")
            assert any(event["id"] == source["id"] and event["raw_start"][:10] == "2030-01-02"
                       for event in overview["calendar_events"]), overview["calendar_events"]
            request(selected, "/api/setup/complete", {})
        finally:
            stop(process, selected, root)
        verify_optional_integrations(root)
        history = root / "data/05_dispatch_logs/dispatch_history.jsonl"
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_text(json.dumps({"id": "DSP-FIXTURE", "project_id": "ONBOARDING-SAMPLE",
                                       "channel": "orca", "final_prompt": "Fixture prompt"}) + "\n", encoding="utf-8")
        protected = ["workbench.db", "config/onboarding.json",
                     "config/agent_routing.json", "05_dispatch_logs/dispatch_history.jsonl", ".env"]
        if (root / "data/config/credentials.dpapi.json").is_file():
            protected.append("config/credentials.dpapi.json")
        original = {name: (root / "data" / name).read_bytes() for name in protected}
        release = fixture(root / "app", root / "fixture.zip", "99.0.0")
        manifest = root / f"version-{release['channel']}.json"
        manifest.write_text(json.dumps(dict(release, sha256="0" * 64)), encoding="utf-8")
        try:
            updater.check(root, manifest.as_uri(), stage=True, allow_file=True)
        except ValueError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("Invalid checksum was accepted")
        manifest.write_text(json.dumps(release), encoding="utf-8")
        assert updater.check(root, manifest.as_uri(), stage=True, allow_file=True)["staged"]
        process = start()
        try:
            wait_ready(process, selected, root)
            assert (root / "app/VERSION").read_text().strip() == "99.0.0"
            assert request(selected, "/api/setup")["settings"]["complete"]
            overview = request(selected, "/api/overview?local_only=1")
            assert any(p["id"] == "ONBOARDING-SAMPLE" and p["status"] == "done" for p in overview["projects"])
        finally:
            stop(process, selected, root)
        backup = next((root / "backups").iterdir())
        for name, content in original.items():
            assert (root / "data" / name).read_bytes() == content, name
            assert (backup / "data" / name).read_bytes() == content, name
        if (root / "app/workbench/server.py").exists():
            release = fixture(root / "app", root / "crash.zip", "99.1.0", crash=True)
            manifest.write_text(json.dumps(release), encoding="utf-8")
            assert updater.check(root, manifest.as_uri(), stage=True, allow_file=True)["staged"]
            failure = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=40)
            assert failure.returncode != 0
            assert (root / "app/VERSION").read_text().strip() == "99.0.0"
            assert (root / "data/config/onboarding.json").read_bytes() == original["config/onboarding.json"]
        print("PORTABLE_INSTALL_SETUP_SAMPLE_UPDATE_OK", artifact.name, flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
