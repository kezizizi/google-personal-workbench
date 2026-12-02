"""Verify private compatibility using copied code, fake IDs and mocked integrations."""
import datetime as dt
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def exercise_case(case):
    import config
    import google_sync
    import server
    from scripts import wechat_collector

    handler = Mock(spec=server.WorkbenchHandler)
    handler.trusted_local.return_value = True
    handler.headers = Mock()
    handler.headers.get_content_type.return_value = "application/json"
    handler.headers.get.side_effect = lambda name, default=None: (
        server.CSRF_TOKEN if name == "X-CSRF-Token" else "128" if name == "Content-Length" else default)
    handler.read_body_json.return_value = {}
    handler.handle_installation_request.side_effect = lambda path, body: (
        server.WorkbenchHandler.handle_installation_request(handler, path, body))

    def call(method, path):
        handler.path = path
        handler.send_json.reset_mock()
        method(handler)
        return handler.send_json.call_args.args

    if case == "missing":
        assert config.WORKBENCH_PROFILE == "private"
        assert config.DATA_DIR == ROOT
        with patch.object(google_sync, "run_cmd") as command:
            assert config.GOOGLE_CONFIG_ERROR
            assert not config.google_available()
            assert google_sync.fetch_google_data(True)[2] == [config.GOOGLE_CONFIG_ERROR]
            google_sync.sync_projects_to_drive_async()
            command.assert_not_called()
        assert call(server.WorkbenchHandler.do_POST, "/api/source/update") == (
            503, {"error": config.GOOGLE_CONFIG_ERROR})
        assert not (ROOT / "data").exists()
        return

    assert config.WORKBENCH_PROFILE == "private" and config.TEST_MODE
    assert config.DATA_DIR == ROOT / ".workbench-test" / str(config.PORT)
    assert not config.google_available()
    assert len(config.CALENDARS) == len(config.TASK_LISTS) == 8
    categories = server.get_categories({})
    assert len(config.SOURCE_CATEGORY_MAP) == 7
    for name, category in config.SOURCE_CATEGORY_MAP.items():
        assert server.map_source_to_category(name, categories) == category
    linked = {"kind": "event", "container_id": config.CALENDARS[0]["id"], "item_id": "fixture-event"}
    write_json(config.PROJECTS_JSON, {"projects": [{"id": "P1", "name": "Legacy card", "linked_source": linked}]})
    assert server.build_overview(local_only=True)["projects"][0]["linked_source"] == linked
    assert server.load_json(config.PROJECTS_JSON)["projects"][0]["linked_source"] == linked

    history = config.DISPATCH_LOGS_DIR / "dispatch_history.jsonl"
    history.parent.mkdir(parents=True)
    history.write_text('{"project_id":"P1","channel":"direct_chat","group_name":"Fixture group"}\nnull\n',
                       encoding="utf-8-sig")
    new = server.record_dispatch_history({"project_id": "P1", "channel": "local_cli", "final_prompt": "Fixture"},
                                         sync_drive=False)
    handler.path = "/api/dispatch/history?project_id=P1"
    code, response = call(server.WorkbenchHandler.do_GET, handler.path)
    assert code == 200
    assert [row["channel"] for row in response["items"]] == ["local_cli", "direct_chat"]
    assert response["items"][0]["id"] == new["id"]

    watermark = config.WECHAT_DIR / "_watermark.json"
    ledger = config.WECHAT_DIR / "_attachments_ledger.json"
    collector_settings = config.WECHAT_COLLECTOR.with_name("wechat_config.json")
    write_json(watermark, {"last_end_time": "2026-11-27 12:00:00"})
    write_json(ledger, {"fixture": {"last_seen": "2026-11-27"}})
    write_json(collector_settings, {"wechat_cli": "synthetic-wechat"})
    protected = (watermark, ledger, collector_settings, config.GOOGLE_CONFIG_PATH)
    before = [p.read_bytes() for p in protected]
    result = wechat_collector.compute_window(
        now=dt.datetime(2026, 11, 28, 12), hours=None, max_backfill_days=7,
        default_first_run_hours=72, watermark_path=watermark, since_last=True,
    )
    assert result[0] == dt.datetime(2026, 11, 27, 12), result
    assert before == [p.read_bytes() for p in protected]
    for path in ("/api/setup", "/api/setup/google-callback", "/api/setup/complete", "/api/update"):
        assert call(server.WorkbenchHandler.do_GET, path)[0] == 403
        assert call(server.WorkbenchHandler.do_POST, path)[0] == 403
    code, preferences = call(server.WorkbenchHandler.do_GET, "/api/settings")
    assert code == 200 and preferences["google_config"]["configured"]
    assert not preferences["google_linked"]
    assert server.build_overview(local_only=True)["assistant_agents"] == [
        "Codex", "Claude", "Gemini", "Antigravity", "DeepSeek"]
    changes = {
        "messages": {"wechat": False, "frequency": "manual"},
        "ai": {"selected": ["Codex CLI", "Gemini CLI"], "routing": {}},
        "timezone": {"time_zone": "Asia/Shanghai"},
        "credential": {"provider": "OpenAI 兼容", "builtin_model": "fixture-model",
                       "custom_api": "https://example.invalid/v1"},
    }
    for action, payload in changes.items():
        handler.read_body_json.return_value = payload
        assert call(server.WorkbenchHandler.do_POST, "/api/settings/" + action)[0] == 200
    handler.read_body_json.return_value = {"mode": "wechat", "time": "08:30"}
    assert call(server.WorkbenchHandler.do_POST, "/api/settings/brief")[0] == 200
    _, preferences = call(server.WorkbenchHandler.do_GET, "/api/settings")
    assert preferences["settings"]["builtin_model"] == "fixture-model"
    assert preferences["settings"]["message_source"] == "manual"
    assert preferences["settings"]["brief_mode"] == "wechat"
    assert preferences["settings"]["brief_time"] == "08:30"
    assert preferences["time_zone"] == "Asia/Shanghai"
    assert server.build_overview(local_only=True)["assistant_agents"] == ["Codex", "Gemini"]
    assert before == [p.read_bytes() for p in protected]
    for action in ("google", "complete", "update"):
        assert call(server.WorkbenchHandler.do_POST, "/api/settings/" + action)[0] == 403
    handler.read_body_json.return_value = {}
    assert call(server.WorkbenchHandler.do_POST, "/api/settings/install-skill")[0] == 403
    today = config.workbench_now().date().isoformat()
    server.WorkbenchHandler.handle_schedule_create(handler, {
        "kind": "event", "name": "Local fixture", "start_at": today + "T09:00",
        "end_at": today + "T10:00", "deadline_at": today,
    })
    handler.handle_local_schedule_upsert.assert_called_once()
    args = handler.handle_local_schedule_upsert.call_args.args[0]
    server.WorkbenchHandler.handle_local_schedule_upsert(handler, args)
    assert any(row["summary"] == "Local fixture"
               for row in server.build_overview(local_only=True)["calendar_events"])
    assert server.normalize_dispatch_channel("local_cli") == "local_cli"
    assert server.normalize_dispatch_channel("direct_chat") == "direct_chat"
    assert server.normalize_dispatch_channel("web_pack") == "direct_chat"
    assert server.normalize_dispatch_channel("group_chat") == "direct_chat"
    # 未注册的接口按未知路径处理，不会因为历史功能残留而复活。
    handler.wfile = Mock()
    handler.send_response.reset_mock()
    handler.path = "/api/unknown-route"
    server.WorkbenchHandler.do_GET(handler)
    assert handler.send_response.call_args.args[0] == 404

    # --- 项1：新建日程在已连接时写入 Google，失败保留本地记录且幂等 ---
    import onboarding
    event_target = server.resolve_schedule_target("event", "academic")
    assert event_target and event_target["name"] == "学习" and event_target["id"], event_target
    task_target = server.resolve_schedule_target("task", "academic")
    assert task_target and task_target["name"] == "学习" and task_target["id"], task_target
    fallback_target = server.resolve_schedule_target("event", "")
    assert fallback_target and fallback_target["name"] == "个人生活", fallback_target

    # 分服务连接能力必须互相独立，前端据此决定是否显示 Google 来源与「双向同步」。
    for calendar_bin, tasks_ok, want in (
        ("mock-gcal", False, {"calendar": True, "tasks": False}),
        (None, True, {"calendar": False, "tasks": True}),
        (None, False, {"calendar": False, "tasks": False}),
    ):
        with (patch.object(server, "get_gcalendar_bin", return_value=calendar_bin),
              patch.object(server, "google_tasks_available", return_value=tasks_ok)):
            caps = server.build_overview(local_only=True)["google_capabilities"]
        assert caps["calendar"] is want["calendar"] and caps["tasks"] is want["tasks"], (caps, want)
    if os.name == "nt":
        with (patch.object(server, "google_available", return_value=True),
              patch.object(server, "get_gcalendar_bin", return_value="mock-gcal"),
              patch.object(server, "resolve_schedule_target",
                           return_value={"name": "学业/科研", "id": "cal-academic"}),
              patch.object(server, "patch_google_cache_item_add"),
              patch.object(server, "save_remote_cache_to_disk"),
              patch.object(server, "run_cmd", return_value=(0, '{"id": "evt-1"}', "")) as created):
            handler.send_json.reset_mock()
            server.WorkbenchHandler.handle_schedule_create(handler, {
                "kind": "event", "name": "Google fixture", "category": "academic",
                "start_at": today + "T09:00", "end_at": today + "T10:00", "client_key": "KEY-SYN-1"})
            code, payload = handler.send_json.call_args.args
            assert code == 200 and payload["google"] and payload["sync_state"] == "synced", payload
            assert created.call_args.args[0][:3] == ["mock-gcal", "mutate", "create"], created.call_args
            argv = created.call_args.args[0]
            assert "--time-zone" not in argv and "--timezone" not in argv
            assert argv[argv.index("--start") + 1].endswith("+08:00")
            handler.send_json.reset_mock()
            server.WorkbenchHandler.handle_schedule_create(handler, {
                "kind": "event", "name": "Google fixture", "category": "academic",
                "start_at": today + "T09:00", "end_at": today + "T10:00", "client_key": "KEY-SYN-1"})
            code, payload = handler.send_json.call_args.args
            assert code == 200 and payload.get("idempotent") is True, payload
            assert created.call_count == 1, created.call_count

        with (patch.object(server, "google_available", return_value=True),
              patch.object(server, "get_gcalendar_bin", return_value="mock-gcal"),
              patch.object(server, "resolve_schedule_target",
                           return_value={"name": "学业/科研", "id": "cal-academic"}),
              patch.object(server, "run_cmd", return_value=(1, "", "unknown flag: --time-zone"))):
            handler.send_json.reset_mock()
            server.WorkbenchHandler.handle_schedule_create(handler, {
                "kind": "event", "name": "Fallback fixture", "category": "academic",
                "start_at": today + "T11:00", "end_at": today + "T12:00", "client_key": "KEY-SYN-2"})
            code, payload = handler.send_json.call_args.args
            assert code == 200 and payload["google"] is False, payload
            local_id = payload["local_item"]["id"]
            assert payload["sync_state"] == "pending_remote" and payload["retryable"], payload
            assert any(row.get("name") == "Fallback fixture" for row in server.load_local_schedules())
            with (patch.object(server, "google_available", return_value=True),
                  patch.object(server, "get_gcalendar_bin", return_value="mock-gcal"),
                  patch.object(server, "resolve_schedule_target",
                               return_value={"name": "学业/科研", "id": "cal-academic"}),
                  patch.object(server, "patch_google_cache_item_add"),
                  patch.object(server, "save_remote_cache_to_disk"),
                  patch.object(server, "run_cmd", return_value=(0, '{"id": "evt-2"}', ""))):
                handler.send_json.reset_mock()
                server.WorkbenchHandler.handle_schedule_create(handler, {"retry_local_id": local_id})
                code, payload = handler.send_json.call_args.args
                assert code == 200 and payload["google"] and payload["sync_state"] == "synced", payload
            assert not any(row.get("name") == "Fallback fixture" for row in server.load_local_schedules())

        for index, result in enumerate(((124, '{"id":"partial"}', ""),
                                        (0, '[]', ""), (0, '{}', ""))):
            with (patch.object(server, "google_tasks_available", return_value=True),
                  patch.object(server, "run_cmd", return_value=result) as create):
                body = {"kind": "task", "name": "Task fixture", "category": "academic",
                        "start_at": today, "client_key": f"KEY-UNKNOWN-{index}"}
                server.WorkbenchHandler.handle_schedule_create(handler, body)
                code, payload = handler.send_json.call_args.args
                assert code == 200 and payload["sync_state"] == "remote_unknown" and not payload["retryable"]
                assert payload["local_item"]["kind"] == "task"
                assert create.call_args.args[0][2:] == [
                    "add", "--list", task_target["id"], "--title", "Task fixture",
                    "--due", today, "--notes", "",
                ]
                server.WorkbenchHandler.handle_schedule_create(handler, body)
                assert handler.send_json.call_args.args[1]["sync_state"] == "remote_unknown"
                server.WorkbenchHandler.handle_schedule_create(handler, {"retry_local_id": payload["local_item"]["id"]})
                assert handler.send_json.call_args.args[0] == 409
                assert create.call_count == 1

        # Exercise the real POST route and the private Tasks subprocess wrapper together.
        fixture_process = Mock(returncode=0)
        fixture_process.communicate.return_value = ('{"id":"fixture-task"}', "")
        with server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler) as app:
            port = app.server_port
            serving = threading.Thread(target=app.serve_forever, daemon=True)
            with (patch.object(server, "PORT", port),
                  patch.object(server, "google_tasks_available", return_value=True),
                  patch.object(config, "google_tasks_available", return_value=True),
                  patch.object(config.subprocess, "Popen", return_value=fixture_process) as child):
                serving.start()
                try:
                    with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
                        csrf = re.search(rb'name="workbench-csrf" content="([^"]+)"', response.read())
                        assert csrf, "Missing CSRF meta tag"
                    body = {"kind": "task", "name": "HTTP fixture", "category": "academic",
                            "deadline_at": today, "client_key": "KEY-HTTP-FIXTURE"}
                    for _ in range(2):
                        request = Request(f"http://127.0.0.1:{port}/api/schedules/create",
                                          data=json.dumps(body).encode(),
                                          headers={"Content-Type": "application/json",
                                                   "X-CSRF-Token": csrf[1].decode("ascii")})
                        with urlopen(request, timeout=5) as response:
                            result = json.load(response)
                        assert result["google"] and result["item"]["list_id"] == task_target["id"], result
                    assert result["idempotent"]
                    child.assert_called_once()
                    argv = child.call_args.args[0]
                    assert argv[:4] == [server.PYTHON_EXE, str(config.GTASKS_CLI),
                                        "--data-dir", str(config.GTASKS_DATA_DIR)]
                    assert argv[4:] == ["add", "--list", task_target["id"], "--title", "HTTP fixture",
                                        "--due", today, "--notes", ""]
                    assert child.call_args.kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
                finally:
                    app.shutdown()
                    serving.join()

        legacy_id = "LS-legacy-fixture"
        legacy_item = {"id": legacy_id, "name": "Legacy rejected fixture", "kind": "event",
                       "category": "academic", "start_at": today + "T13:00", "end_at": today + "T14:00"}
        server.normalize_local_schedule(legacy_item)
        server.save_local_schedules([*server.load_local_schedules(), legacy_item])
        requests = server.load_schedule_requests()
        requests["KEY-LEGACY-FIXTURE"] = {"local_id": legacy_id, "name": legacy_item["name"],
                                          "kind": "event", "sync_state": "pending_remote"}
        server.save_schedule_requests(requests)
        with (patch.object(server, "get_gcalendar_bin", return_value="mock-gcal"),
              patch.object(server, "run_cmd", return_value=(0, '{"id":"fixture-legacy"}', "")) as create):
            retry = {"retry_local_id": legacy_id}
            server.WorkbenchHandler.handle_schedule_create(handler, retry)
            assert handler.send_json.call_args.args[0] == 409
            create.assert_not_called()
            server.WorkbenchHandler.handle_schedule_create(handler, dict(retry, confirm_legacy_rejection=True))
            assert handler.send_json.call_args.args[1]["item"]["cal_id"] == event_target["id"]
            assert all(row["id"] != legacy_id for row in server.load_local_schedules())
            server.WorkbenchHandler.handle_schedule_create(handler, retry)
            assert handler.send_json.call_args.args[1]["idempotent"]
            create.assert_called_once()

        # --- 项3：私用主力模型迁移（假密钥、临时路径） ---
        with temp_directory(prefix="private-model-migration-") as tmpdir:
            fake_settings = Path(tmpdir) / "settings.json"
            legacy = {"OPENAI_BASE_URL": "https://example.invalid/v1",
                      "OPENAI_MODEL": "fixture-migrate-model",
                      "OPENAI_API_KEY": "fixture-key-1234567890"}

            def fake_lookup(names, _legacy=legacy):
                return next((_legacy[name] for name in names if _legacy.get(name)), "")

            with patch.object(onboarding, "_legacy_model_lookup", fake_lookup):
                blocked = onboarding.migrate_private_model()
                assert blocked["state"] == "unsupported_mode" and not blocked["ok"], blocked
            with (patch.object(onboarding, "PORTABLE", True), patch.object(onboarding, "TEST_MODE", False),
                  patch.object(onboarding, "_legacy_model_lookup", fake_lookup)):
                blocked_profile = onboarding.migrate_private_model()
                assert blocked_profile["state"] == "unsupported_profile", blocked_profile
            with (patch.object(onboarding, "PORTABLE", False), patch.object(onboarding, "TEST_MODE", False),
                  patch.object(onboarding, "SETTINGS", fake_settings),
                  patch.object(onboarding, "CONFIG", Path(tmpdir)),
                  patch.object(onboarding, "_legacy_model_lookup", lambda names: "")):
                missing = onboarding.migrate_private_model()
                assert missing["state"] == "no_legacy" and not missing["applied"], missing
            with (patch.object(onboarding, "PORTABLE", False), patch.object(onboarding, "TEST_MODE", False),
                  patch.object(onboarding, "SETTINGS", fake_settings),
                  patch.object(onboarding, "CONFIG", Path(tmpdir)),
                  patch.object(onboarding, "_legacy_model_lookup", fake_lookup)):
                dry = onboarding.migrate_private_model(dry_run=True)
                assert dry["state"] == "migrate" and dry["dry_run"] and not dry["applied"], dry
                assert not fake_settings.exists()
                applied = onboarding.migrate_private_model()
                assert applied["applied"] and applied["provider"] == "OpenAI 兼容", applied
                stored = json.loads(fake_settings.read_text(encoding="utf-8"))
                assert stored["builtin_model"] == "fixture-migrate-model"
                assert stored["custom_api"] == "https://example.invalid/v1"
                assert onboarding.credential("OpenAI 兼容") == "fixture-key-1234567890"
                assert applied["key_fingerprint"] == onboarding._key_fingerprint("fixture-key-1234567890")
                again = onboarding.migrate_private_model()
                assert again["state"] == "already_configured" and not again["applied"], again
                assert json.loads(fake_settings.read_text(encoding="utf-8"))["builtin_model"] == "fixture-migrate-model"


class Profiles(unittest.TestCase):
    def test_private_cases_and_profile_selection(self):
        with temp_directory(prefix="dual-profile-test-") as tmp:
            app = Path(tmp) / "app"
            for name in ("workbench", "scripts"):
                shutil.copytree(ROOT / name, app / name, ignore=shutil.ignore_patterns(
                    "__pycache__", "google_config.json", "wechat_config.json"))
            env = {key: value for key, value in os.environ.items() if not key.startswith("WORKBENCH_")}
            env.update(PYTHONPATH=os.pathsep.join(map(str, (app / "workbench", app))), PYTHONUTF8="1")
            env["WORKBENCH_PORT"] = "18785"
            runner = app / "workbench/tests/private_profile_test.py"
            for private_selector in ({"WORKBENCH_PROFILE": "private"}, {"WORKBENCH_PRIVATE": "1"}):
                subprocess.run([sys.executable, str(runner), "missing"], cwd=app,
                               env={**env, **private_selector}, check=True)
            (app / "VERSION").write_text("0.2.4", encoding="utf-8")
            for selector in ({"WORKBENCH_PROFILE": "commercial"}, {"WORKBENCH_COMMERCIAL": "1"}):
                subprocess.run([sys.executable, "-c", (
                    "import config; assert config.WORKBENCH_PROFILE == 'portable'; "
                    "assert config.DATA_DIR == config.APP_DIR.parent / 'data'; "
                    "assert config.BRIEFS_DIR == config.DATA_DIR / 'briefs'; "
                    "assert config.WECHAT_DIR == config.DATA_DIR / 'inbox/wechat'"
                )], cwd=app, env={**env, **selector}, check=True)
            env["WORKBENCH_MODE"] = "test"
            subprocess.run([sys.executable, "-c", (
                "import config, server; assert config.PORTABLE; "
                "assert config.DATA_DIR == config.APP_DIR / '.workbench-test' / str(config.PORT); "
                "assert server.normalize_dispatch_channel('group_chat') == 'direct_chat'"
            )], cwd=app, env=env, check=True)
            env["WORKBENCH_PROFILE"] = "private"
            data = json.loads((ROOT / "config/google_config.example.json").read_text(encoding="utf-8"))
            for i, row in enumerate(data["calendars"]):
                row["id"] = f"synthetic-calendar-{i}"
            for key in ("task_lists", "drive_ids"):
                data[key] = {name: f"synthetic-{key}-{i}" for i, name in enumerate(data[key])}
            write_json(app / ".workbench-test/18785/config/google_config.json", data)
            subprocess.run([sys.executable, str(runner), "configured"], cwd=app, env=env, check=True)
            for profile in ("portable", "private"):
                env["WORKBENCH_PROFILE"] = profile
                for port in ("18765", "19065", "12131"):
                    env["WORKBENCH_PORT"] = port
                    result = subprocess.run([sys.executable, "-c", "import config"], cwd=app, env=env,
                                            capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"non-reserved", result.stderr)

    def test_skill_discovery_from_simulated_home(self):
        """派单技能从当前用户主目录自动发现；隔离实例只读自身有界 fixture。"""
        with temp_directory(prefix="skill-home-") as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / "home" / "user1"
            skills = home / ".agents" / "skills"
            for name in ("alpha-skill", "beta-skill"):
                folder = skills / name
                folder.mkdir(parents=True)
                (folder / "SKILL.md").write_text(
                    "---\nname: %s\ndescription: fixture %s role\n---\n" % (name, name), encoding="utf-8")
            broken = skills / "broken-skill"
            broken.mkdir()
            (broken / "SKILL.md").write_bytes(b"\xff\xfe\x00not-utf8")
            app = tmp_path / "app"
            for name in ("workbench", "scripts"):
                shutil.copytree(ROOT / name, app / name, ignore=shutil.ignore_patterns(
                    "__pycache__", "google_config.json", "wechat_config.json"))
            (app / "VERSION").write_text("0.2.4", encoding="utf-8")
            # 旧配置 skills_dir 指向诱饵目录：新逻辑必须忽略它
            decoy = tmp_path / "decoy-skills"
            (decoy / "decoy-skill").mkdir(parents=True)
            (decoy / "decoy-skill" / "SKILL.md").write_text(
                "---\nname: decoy-skill\ndescription: must not be discovered\n---\n", encoding="utf-8")
            data = json.loads((ROOT / "config/google_config.example.json").read_text(encoding="utf-8"))
            for i, row in enumerate(data["calendars"]):
                row["id"] = "fixture-cal-%d" % i
            data["task_lists"] = {name: "fixture-list-%d" % i for i, name in enumerate(data["task_lists"])}
            data["drive_ids"] = {name: "fixture-drive-%d" % i for i, name in enumerate(data["drive_ids"])}
            data["skills_dir"] = str(decoy)
            write_json(app / "config/google_config.json", data)
            fixture_root = app / ".workbench-test/18796/skills/gamma-skill"
            fixture_root.mkdir(parents=True)
            (fixture_root / "SKILL.md").write_text(
                "---\nname: gamma-skill\ndescription: isolated fixture\n---\n", encoding="utf-8")

            base_env = {k: v for k, v in os.environ.items() if not k.startswith("WORKBENCH_")}
            base_env["PYTHONPATH"] = os.pathsep.join(map(str, (app / "workbench", app)))
            base_env["PYTHONUTF8"] = "1"
            base_env["USERPROFILE"] = str(home)
            base_env["HOME"] = str(home)

            normal_code = (
                "import pathlib, config, storage\n"
                "assert config.SKILLS_DIR == pathlib.Path.home() / '.agents' / 'skills', config.SKILLS_DIR\n"
                "names = {s['name'] for s in storage.load_local_skills(force=True)}\n"
                "assert {'alpha-skill', 'beta-skill'} <= names, names\n"
                "assert 'decoy-skill' not in names, names\n"
                "print('SKILL_DISCOVERY_OK', len(names))\n"
            )
            for profile in ("private", "portable"):
                env = dict(base_env, WORKBENCH_PROFILE=profile, WORKBENCH_PORT="18795")
                result = subprocess.run([sys.executable, "-c", normal_code], cwd=app, env=env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, "%s: %s" % (profile, result.stderr))
                self.assertIn("SKILL_DISCOVERY_OK", result.stdout)

            isolated_code = (
                "import pathlib, config, storage\n"
                "assert str(config.SKILLS_DIR).startswith(str(config.DATA_DIR)), config.SKILLS_DIR\n"
                "assert config.SKILLS_DIR != pathlib.Path.home() / '.agents' / 'skills'\n"
                "names = {s['name'] for s in storage.load_local_skills(force=True)}\n"
                "assert 'gamma-skill' in names, names\n"
                "assert 'alpha-skill' not in names and 'decoy-skill' not in names, names\n"
                "print('ISOLATED_SKILL_DISCOVERY_OK', len(names))\n"
            )
            env = dict(base_env, WORKBENCH_MODE="test", WORKBENCH_PORT="18796")
            env.pop("WORKBENCH_PROFILE", None)
            result = subprocess.run([sys.executable, "-c", isolated_code], cwd=app, env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ISOLATED_SKILL_DISCOVERY_OK", result.stdout)

            cache_code = (
                "import storage\n"
                "first = {s['name'] for s in storage.load_local_skills(force=True)}\n"
                "assert 'alpha-skill' in first, first\n"
                "new = storage.SKILLS_DIR / 'delta-skill'\n"
                "new.mkdir(parents=True, exist_ok=True)\n"
                "new.joinpath('SKILL.md').write_text('---' + chr(10) + 'name: delta-skill' + chr(10) "
                "+ 'description: added later' + chr(10) + '---' + chr(10), encoding='utf-8')\n"
                "cached = {s['name'] for s in storage.load_local_skills()}\n"
                "assert 'delta-skill' not in cached, cached\n"
                "storage._SKILLS_CACHE['loaded_at'] = 0\n"
                "refreshed = {s['name'] for s in storage.load_local_skills()}\n"
                "assert 'delta-skill' in refreshed, refreshed\n"
                "print('SKILL_CACHE_REFRESH_OK')\n"
            )
            env = dict(base_env, WORKBENCH_PROFILE="private", WORKBENCH_PORT="18795")
            result = subprocess.run([sys.executable, "-c", cache_code], cwd=app, env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("SKILL_CACHE_REFRESH_OK", result.stdout)

    def test_portable_archive_allowlist(self):
        with temp_directory(prefix="dual-profile-archive-") as tmp:
            archive = Path(tmp) / "portable.zip"
            subprocess.run([sys.executable, "scripts/package_release.py", str(archive)], cwd=ROOT, check=True)
            for path in Path(tmp).glob("*.zip"):
                with zipfile.ZipFile(path) as package:
                    package.extractall(Path(tmp) / path.stem)
                    names = package.namelist()
                    if path.name.startswith("workbench-app-"):
                        assert {"licenses/LICENSE", "licenses/NOTICE",
                                "workbench/wechat_collect_runtime.py"}.issubset(names)
                        app = Path(tmp) / path.stem
                    else:
                        assert {"LICENSE", "NOTICE", "launcher.py", "app/licenses/LICENSE", "app/licenses/NOTICE",
                                "app/workbench/google_oauth.py",
                                "app/workbench/google_health.py",
                                "app/workbench/artifact_discovery.py",
                                "app/workbench/pty_backend.py",
                                "app/workbench/session_manager.py",
                                "app/workbench/wave_orchestrator.py",
                                "app/workbench/ws_protocol.py",
                                "app/workbench/wechat_auto_apply.py",
                                "app/workbench/wechat_collect_runtime.py"}.issubset(names)
                        app = Path(tmp) / path.stem / "app"
                    result = subprocess.run(
                        [sys.executable, "-c", "import sys; sys.path.insert(0, 'workbench'); import server"],
                        cwd=app, capture_output=True, text=True, timeout=30,
                        env={**os.environ, "WORKBENCH_PROFILE": "portable", "WORKBENCH_MODE": "production",
                             "WORKBENCH_DATA_DIR": str(Path(tmp) / "data")})
                    assert result.returncode == 0, result.stderr
                    assert all(not name.endswith(("google_config.json", "wechat_config.json", "dispatch_history.jsonl",
                                                  "_watermark.json", "_attachments_ledger.json")) for name in names)
                    assert "data/" not in names or not any(name.startswith("data/") for name in names if name != "data/")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in {"missing", "configured"}:
        exercise_case(sys.argv[1])
    else:
        unittest.main()
