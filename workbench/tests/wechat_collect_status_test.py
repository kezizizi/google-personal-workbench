"""Isolated collection status and lock regressions."""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_CLI = str(Path(sys.executable).resolve())
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import onboarding
import config
import drive_layout
import llm_service
import server
import attachments  # noqa: E402
import wechat_archive  # noqa: E402
import wechat_pipeline  # noqa: E402
from split_patch import patch_server  # noqa: E402
import wechat_collect_runtime as runtime
import wechat_drive
import wechat_jobs
from scripts import wechat_collector as collector
import workbench_runtime
from workbench_runtime import FakeClock, Runtime


class CollectionStatusTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE)
        self.root = config.DATA_DIR / ("collect-status-" + uuid.uuid4().hex)
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.inbox = self.root / "inbox"
        projects = self.root / "ACTIVE_PROJECTS.json"
        projects.write_text('{"projects": []}', encoding="utf-8")
        cfg = self.root / "default-wechat.json"
        cfg.write_text(json.dumps({"enabled": True, "cli_path": FIXTURE_CLI}), encoding="utf-8")
        patcher = patch.object(onboarding, "wechat_config_path", return_value=cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        for module, name, value in (
            (runtime, "RUNTIME_DIR", self.root / "runtime"),
            (runtime, "WECHAT_DIR", self.inbox),
            (onboarding, "WECHAT_DIR", self.inbox),
        ):
            replacement = patch.object(module, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        for name, value in (("WECHAT_DIR", self.inbox), ("PROJECTS_JSON", projects)):
            replacement = patch_server(name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def use_fake_clock(self):
        """Install a Runtime on a FakeClock for this test and return the clock."""
        clock = FakeClock()
        context = workbench_runtime.using(Runtime(clock))
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return clock

    @contextmanager
    def fake_clock_runtime(self, ready, jump):
        """Run on a FakeClock that moves only once ``ready()`` is true, by ``jump`` seconds (#28).

        The run budget is measured on the fake clock, so the watchdog fires when the
        test says the stage is under way, never because the machine was slow. The loop
        below only waits for an observable event; its real-time cap is a safety net.
        """
        clock = FakeClock()
        with workbench_runtime.using(Runtime(clock)) as fake_runtime:
            def advance_when_ready():
                end = time.monotonic() + 30
                while time.monotonic() < end and not fake_runtime.stopping:
                    if ready():
                        clock.advance(jump)
                        return
                    time.sleep(0.01)

            workbench_runtime.spawn("test-clock-advancer", advance_when_ready)
            yield clock

    def assert_process_exits(self, pid: int, timeout: float = 15.0):
        """Wait for a terminated child PID to disappear and fail with diagnostics if it lingers."""
        deadline = time.monotonic() + timeout
        current = runtime.process_start(pid)
        while current != "" and time.monotonic() < deadline:
            time.sleep(0.02)
            current = runtime.process_start(pid)
        if current != "":
            self.fail(f"Process {pid} did not exit within {timeout:.1f}s (process_start={current!r})")

    def get_status(self, query=""):
        handler = Mock(spec=server.WorkbenchHandler)
        handler.path = "/api/wechat/collect/status" + query
        server.WorkbenchHandler.do_GET(handler)
        return handler.send_json.call_args.args

    def test_recent_session_containers_are_excluded_without_dropping_unknown_chats(self):
        start = dt.datetime(2030, 1, 8, 12)
        end = start + dt.timedelta(hours=1)
        rows = [{"chat": name, "username": name, "is_group": False, "timestamp": start.timestamp()}
                for name in ("@placeholder_foldgroup", "brandsessionholder", "brandservicesessionholder",
                             "someone-without-contact-record")]
        names, error = collector.discover_dynamic_sessions("", start, end, {}, set(), prefetched_items=rows)
        self.assertIsNone(error)
        self.assertEqual(names, ["someone-without-contact-record"])

    def test_dynamic_only_preserves_fixed_configuration(self):
        cfg = onboarding.wechat_config_path()
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["fixed"],
            "dynamic_context": {"enabled": True}, "dynamic_groups": {"enabled": False},
            "attachments": {"enabled": False},
        }), encoding="utf-8")
        onboarding.save_wechat_filters({"dynamic_only": True})
        self.assertEqual(onboarding.wechat_filter_config()["sessions"], ["fixed"])
        now = dt.datetime.now()
        rows = [
            {"chat": chat, "username": username, "is_group": group,
             "timestamp": (now - dt.timedelta(minutes=1)).timestamp()}
            for chat, username, group in (("recent", "wxid_fixture", False), ("group", "fixture@chatroom", True))
        ]
        with (patch.object(collector, "fetch_recent_sessions", return_value=(rows, None)),
              patch.object(collector, "fetch_chat_history", return_value={
                  "ok": True, "chat": "recent", "count": 0, "messages": [], "error": None}) as fetch,
              patch.object(onboarding, "DRIVE_ENABLED", False)):
            result = onboarding.collect_wechat(hours=1, no_advance=True, allow_in_test=True)
        self.assertEqual(result.code, 0)
        self.assertEqual([call.args[1] for call in fetch.call_args_list], ["recent"])

    def test_status_uses_committed_watermark_or_legacy_archive_only(self):
        self.inbox.mkdir()
        legacy = "2026-12-02 11:37:14"
        newer = "2026-12-04 02:40:45"
        for stamp, end in (("2026-12-02_1137", legacy),
                           ("2026-12-04_024045_" + "a" * 32, newer)):
            (self.inbox / f"{stamp}_wechat_raw.json").write_text(json.dumps({
                "window": {"end": end}, "errors": [],
            }), encoding="utf-8")
        self.assertEqual(wechat_archive.wechat_collection_start(), legacy)
        self.assertEqual(self.get_status()[1]["watermark"], {"end": legacy, "source": "legacy_archive"})
        (self.inbox / "_watermark.json").write_text(json.dumps({"last_end_time": newer}), encoding="utf-8")
        self.assertEqual(self.get_status()[1]["watermark"], {"end": newer, "source": "file"})

    def test_manual_incremental_can_keep_watermark(self):
        handler = Mock(spec=server.WorkbenchHandler)
        result = runtime.CollectionResult(0, '{"total_messages": 0, "watermark_advanced": false}')
        with (patch_server("wechat_collection_start", return_value="2026-12-02 11:37:14"),
              patch.object(onboarding, "collect_wechat", return_value=result) as collect):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "since_last", "no_advance": True})
        self.assertTrue(collect.call_args.kwargs["since_last"])
        self.assertTrue(collect.call_args.kwargs["no_advance"])

    def test_attachment_history_failure_keeps_messages_and_advances_watermark(self):
        cfg = onboarding.wechat_config_path()
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["sample"],
            "dynamic_context": {"enabled": False},
        }), encoding="utf-8")
        self.inbox.mkdir()
        watermark = self.inbox / "_watermark.json"
        original = '{"last_end_time": "2026-12-02 11:37:14"}'
        watermark.write_text(original, encoding="utf-8")

        def fetch(_cli, chat, *_window, with_media=False):
            return {"ok": not with_media, "chat": chat, "count": 1,
                    "messages": ["[文件] sample"], "error": "fixture" if with_media else None}

        with (patch.object(collector, "fetch_chat_history", side_effect=fetch),
              patch.object(onboarding, "DRIVE_ENABLED", False)):
            result = onboarding.collect_wechat(allow_in_test=True, since_last=True)
        self.assertEqual(result.code, 0, result.error)
        self.assertTrue(result.payload["watermark_advanced"])
        self.assertEqual(len(result.payload["attachment_warnings"]), 1)
        self.assertNotEqual(json.loads(watermark.read_text(encoding="utf-8"))["last_end_time"],
                            "2026-12-02 11:37:14")

    def test_collection_run_rejects_admission_before_creating_a_journal(self):
        cfg = self.root / "admission.json"
        collect = Mock()
        for document, expected in (
            ({"enabled": False, "cli_path": FIXTURE_CLI}, 4),
            ({"enabled": True, "cli_path": ""}, 2),
        ):
            cfg.write_text(json.dumps(document), encoding="utf-8")
            result = runtime.run_collection("manual", cfg, self.inbox, {}, collect)
            self.assertEqual(result.code, expected)
        collect.assert_not_called()
        self.assertFalse(self.inbox.exists())
        self.assertIsNone(runtime.status()["last_run"])

    def test_collection_run_holds_archive_lock_through_partial_follow_up(self):
        cfg = onboarding.wechat_config_path()
        payload = {"total_messages": 3, "errors_count": 1}
        collect = Mock(return_value=(1, json.dumps(payload), ""))
        observed = []

        def follow_up(data):
            self.assertEqual(data, {**payload, "collection_partial": True})
            trigger = runtime.status()["active_runs"][0]["trigger"]
            self.assertIsNone(runtime.acquire_archive_lock(self.inbox))
            contender = runtime.run_collection("cli", cfg, self.inbox, {}, collect)
            self.assertEqual(contender.code, 3)
            observed.append(trigger)

        manual = runtime.run_collection("manual", cfg, self.inbox, {}, collect,
                                        follow_up=follow_up)
        self.assertTrue(manual.partial)
        self.assertEqual(observed, ["manual"])
        result = runtime.run_collection("scheduled", cfg, self.inbox, {}, collect,
                                        follow_up=follow_up)
        self.assertEqual(result.code, 1)
        self.assertEqual(observed, ["manual", "scheduled"])
        self.assertEqual(collect.call_count, 2)
        self.assertEqual([row["state"] for row in runtime.status()["recent_runs"]],
                         ["partial", "partial"])
        with runtime.acquire_archive_lock(self.inbox):
            self.assertEqual(runtime.status()["active_runs"], [])

    def test_collection_run_does_not_follow_up_on_failure_without_messages(self):
        cfg = onboarding.wechat_config_path()
        follow_up = Mock()
        for output in ('{"total_messages": 0}', '{"error": "discovery failed"}', "invalid JSON"):
            result = runtime.run_collection("scheduled", cfg, self.inbox, {},
                                            Mock(return_value=(1, output, "")), follow_up=follow_up)
            self.assertFalse(result.usable)
            self.assertEqual(runtime.status()["last_run"]["state"], "failed")
        follow_up.assert_not_called()

    def test_status_projects_only_safe_relative_artifacts_and_finish_time(self):
        self.inbox.mkdir()
        with runtime.track("manual"):
            _, status = self.get_status()
            active, = status["active_runs"]
            self.assertIsNone(active["finished_at"])
            self.assertEqual(active["artifact_paths"], [])
        journal, = (runtime.RUNTIME_DIR / "wechat-collect").glob("*.json")
        record = json.loads(journal.read_bytes())
        basename = "2031-05-01_1200_wechat_raw.md"
        (self.inbox / basename).write_text("fixture", encoding="utf-8")
        record["artifact_paths"] = [basename, str(self.inbox / basename), "../" + basename,
                                    "restricted/" + basename, "fixture_unrelated.md"]
        journal.write_text(json.dumps(record), encoding="utf-8")
        last = self.get_status("?limit=1")[1]["last_run"]
        self.assertIsNotNone(last["finished_at"])
        self.assertEqual(last["artifact_paths"], [basename])

    def test_collector_rejects_unsafe_isolated_subfolder_before_writing(self):
        cfg = self.root / "wechat.json"
        doc = {"enabled": True, "cli_path": FIXTURE_CLI,
               "dynamic_context": {"enabled": False}, "attachments": {"enabled": False},
               "protected_subtrees": ["restricted"]}
        handler = Mock(spec=server.WorkbenchHandler)
        with (patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(onboarding, "DRIVE_ENABLED", False),
              patch.object(collector, "fetch_chat_history") as fetch):
            for subfolder in ("../outside", str(self.root / "outside"), "restricted/nested"):
                doc["isolated_sessions"] = [{"chat": "synthetic-session", "subfolder": subfolder}]
                cfg.write_text(json.dumps(doc), encoding="utf-8")
                server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
                self.assertEqual(handler.send_json.call_args.args[0], 500)
            fetch.assert_not_called()
        self.assertFalse((self.root / "outside").exists())
        self.assertEqual(list(self.inbox.glob("*_wechat_raw.*")), [])

    def test_reparse_point_is_rejected_by_config(self):
        from config import ConfigError, save_config

        outside = self.root / "outside"
        outside.mkdir()
        redirected = self.root / "02_inbox" / "wechat"
        redirected.parent.mkdir()
        if os.name == "nt":
            env = {**os.environ, "WB_TEST_LINK": str(redirected), "WB_TEST_TARGET": str(outside)}
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "New-Item -ErrorAction Stop -ItemType Junction -Path $env:WB_TEST_LINK "
                 "-Target $env:WB_TEST_TARGET | Out-Null"],
                env=env, check=True, capture_output=True, timeout=10)
        else:
            redirected.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ConfigError, "protected_subtrees"):
            save_config(self.root, "wechat.json", {"protected_subtrees": ["restricted"]})

    def test_manual_admission_and_lock_conflicts_leave_no_run(self):
        cfg = self.root / "wechat.json"
        handler = Mock(spec=server.WorkbenchHandler)

        def collect():
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
            return handler.send_json.call_args.args

        with patch.object(onboarding, "wechat_config_path", return_value=cfg):
            cfg.write_text(json.dumps({"enabled": False, "cli_path": FIXTURE_CLI}), encoding="utf-8")
            self.assertEqual(collect()[0], 403)
            cfg.write_text('{"enabled":true,"cli_path":""}', encoding="utf-8")
            self.assertEqual(collect()[0], 400)
            cfg.write_text(json.dumps({"enabled": True, "cli_path": FIXTURE_CLI}), encoding="utf-8")
            with runtime.acquire_archive_lock(self.inbox):
                self.assertEqual(collect()[0], 409)
            self.assertFalse((self.inbox / "_watermark.json").exists())
            self.assertFalse(runtime.RUNTIME_DIR.exists())

    def test_watchdog_cancels_follow_up_process_and_unlocks(self):
        cfg = self.root / "wechat.json"
        cfg.write_text(json.dumps({"enabled": True, "cli_path": FIXTURE_CLI}), encoding="utf-8")
        handler = Mock(spec=server.WorkbenchHandler)
        child_pid = self.root / "watchdog-child.pid"
        wrapper = self.root / "watchdog-wrapper.py"
        wrapper.write_text(
            "import pathlib, subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
            "child.wait()\n", encoding="utf-8")

        def collect(_args):
            collector.print('{"ok": true, "total_messages": 1}')
            return 0

        def follow_up(_payload):
            runtime.begin("brief")
            collector.run_wechat_cli(sys.executable, [str(wrapper), str(child_pid)])
            (self.inbox / "_watermark.json").write_text("late write")
            return {}

        with (self.fake_clock_runtime(child_pid.exists, 2),
              patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(runtime, "RUN_TIMEOUT_SECONDS", 1.5, create=True),
              patch.object(collector, "CLI_TIMEOUT_SECONDS", 4),
              patch.object(collector, "_run_collection", side_effect=collect),
              patch_server("run_wechat_follow_up", side_effect=follow_up)):
            started = time.monotonic()
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
            # The child sleeps 60 real seconds: finishing early proves the watchdog killed it.
            self.assertLess(time.monotonic() - started, 8)
            code, body = handler.send_json.call_args.args
            self.assertEqual((code, body["error_code"]), (504, "wechat_collect_timeout"))
            last = self.get_status()[1]["last_run"]
            self.assertEqual((last["state"], last["stage"]), ("interrupted", "brief"))
            self.assertEqual(last["error_code"], "wechat_collect_timeout")
            self.assertFalse((self.inbox / "_watermark.json").exists())
            self.assertEqual(onboarding.collect_wechat(allow_in_test=True).code, 0)
        pid = int(child_pid.read_text())
        self.assert_process_exits(pid)

    def test_watchdog_bounds_model_transport_during_follow_up(self):
        handler = Mock(spec=server.WorkbenchHandler)
        release = threading.Event()
        entered = threading.Event()

        def collect(_args):
            collector.print('{"ok": true, "total_messages": 1}')
            return 0

        def blocking_open(*_args, **_kwargs):
            entered.set()
            release.wait(2.5)
            raise TimeoutError("synthetic model transport timeout")

        def follow_up(_payload):
            runtime.begin("analysis")
            llm_service.call_openai_compatible(
                "Synthetic prompt", "http://127.0.0.1:1/v1", "fixture-model", "", 5)
            self.fail("Follow-up resumed after the deadline")

        opener = Mock()
        opener.open.side_effect = blocking_open
        with (self.fake_clock_runtime(entered.is_set, 1),
              patch.object(runtime, "RUN_TIMEOUT_SECONDS", 0.5),
              patch.object(collector, "_run_collection", side_effect=collect),
              patch.object(onboarding, "provider_opener", return_value=opener),
              patch_server("run_wechat_follow_up", side_effect=follow_up)):
            try:
                started = time.monotonic()
                server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
                self.assertTrue(entered.is_set())
                # The transport blocks for 2.5 real seconds: returning earlier proves it was cut off.
                self.assertLess(time.monotonic() - started, 2.4)
                self.assertEqual(handler.send_json.call_args.args[0], 504)
                self.assertEqual(self.get_status()[1]["last_run"]["state"], "interrupted")
                self.assertEqual(onboarding.collect_wechat(allow_in_test=True).code, 0)
            finally:
                release.set()

    def test_real_stage_error_is_persisted_and_redacted_before_response(self):
        cfg = self.root / "wechat.json"
        private_chat = "synthetic-private-session"
        cfg.write_text(json.dumps({"enabled": True, "cli_path": FIXTURE_CLI,
                                   "isolated_sessions": [{"chat": private_chat}]}), encoding="utf-8")
        detail = (
            "Traceback (most recent call last):\n"
            '  File "/home/fixture/worker.py", line 1, in run\n'
            f"PermissionError: database is locked in {private_chat}; "
            "api_key=synthetic-value; 'Q:/Fixture User/private.db'"
        )
        handler = Mock(spec=server.WorkbenchHandler)
        with (patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(collector, "_run_collection", side_effect=RuntimeError(detail))):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
        code, response = handler.send_json.call_args.args
        self.assertEqual(code, 500)
        journal, = (runtime.RUNTIME_DIR / "wechat-collect").glob("*.json")
        saved = json.loads(journal.read_bytes())
        last = self.get_status()[1]["last_run"]
        self.assertEqual(last["error_code"], "prepare_failed")
        self.assertIn("database is locked", last["error"])
        self.assertEqual(saved["error_detail"], saved["stages"][-1]["error_detail"])
        for payload in (response, saved, last):
            encoded = json.dumps(payload)
            for value in ("Traceback", "synthetic-value", private_chat, "/home/fixture", "Fixture User"):
                self.assertNotIn(value, encoded)

    def test_same_second_collections_keep_distinct_archives_and_application_keys(self):
        cfg = self.root / "wechat.json"
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["synthetic-main"],
            "dynamic_context": {"enabled": False},
            "isolated_sessions": [{"chat": "synthetic-isolated", "subfolder": "separate"}],
        }), encoding="utf-8")
        compute_window = collector.compute_window
        fixed_time = dt.datetime(2031, 5, 1, 12)

        def collect():
            result = onboarding.collect_wechat(
                allow_in_test=True, follow_up=server.run_wechat_follow_up)
            self.assertEqual(result.code, 0, result.error)
            return result.payload

        def fetch(_cli, chat, *_args):
            return {"ok": True, "chat": chat, "count": 1, "messages": ["synthetic message"]}

        def analyze(*_args, **_kwargs):
            return {"ok": True, "status": "success", "proposals": [{
                "summary": "Fixture task", "goal": "Send fixture", "mode": "create",
                "kind": "task", "evidence": "- synthetic message",
            }]}

        with (patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(onboarding, "DRIVE_ENABLED", False),
              patch.object(collector, "compute_window",
                           side_effect=lambda **kw: compute_window(**{**kw, "now": fixed_time})),
              patch.object(collector, "fetch_recent_sessions", return_value=([
                  {"username": "fixture-main-id", "chat": "synthetic-main"},
              ], None)),
              patch.object(collector, "fetch_chat_history", side_effect=fetch),
              patch.object(collector, "collect_attachments_for_tiers", return_value=[{"eligible": True}]),
              patch.object(collector, "render_attachments_markdown", return_value="synthetic attachment"),
              patch_server("WECHAT_DIR", self.inbox),
              patch_server("maybe_generate_brief_from_collection", return_value={"ok": True}),
              patch_server("analyze_text_to_proposals", side_effect=analyze)):
            first, second = collect(), collect()
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertNotEqual(first["md_path"], second["md_path"])
            for collection in (first, second):
                self.assertRegex(collection["run_id"], r"^[0-9a-f]{32}$")
                self.assertRegex(collection["archive_stamp"], r"^\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?$")
                raw = Path(collection["md_path"])
                index = Path(collection["attachments_summary"]["index_md_path"])
                isolated = Path(collection["isolated_outputs"][0]["md_path"])
                proposals = wechat_archive.wechat_proposals_path(raw)
                for path in (raw, raw.with_suffix(".json"), index, isolated,
                             isolated.with_suffix(".json"), proposals):
                    self.assertTrue(path.is_file())
                    self.assertTrue(path.name.startswith(collection["archive_stamp"]))
                self.assertEqual(collection["binding_summary"]["mode"], "manual")
                self.assertFalse(collection["binding_summary"]["enabled"])
            for record in self.get_status()[1]["recent_runs"]:
                self.assertEqual(len(record["artifact_paths"]), 4)
                self.assertTrue(all(re.match(r"^\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?_", path)
                                    for path in record["artifact_paths"]))

    def test_stalled_run_keeps_lock_and_finishes_after_follow_up(self):
        clock = self.use_fake_clock()

        def capture_run(args):
            runtime.begin("history", unit="sessions", total=2)
            runtime.advance(failed=True)
            with patch.object(clock, "time", return_value=clock.time() + 3600):
                _, status = self.get_status()
            active, = status["active_runs"]
            self.assertEqual(active["state"], "stalled")
            self.assertEqual(active["progress"], {
                "unit": "sessions", "total": 2, "completed": 1, "failed": 1,
            })
            self.assertEqual(onboarding.collect_wechat(
                allow_in_test=True).code, 3)
            os.utime(self.inbox / ".collector.lock", (1, 1))
            contender = subprocess.run(
                [sys.executable, "-c", "from pathlib import Path; import sys; "
                 "from scripts import wechat_collector as c; "
                 "sys.exit(3 if c.runtime.acquire_archive_lock(Path(sys.argv[1])) is None else 0)", str(self.inbox)],
                cwd=ROOT, capture_output=True, timeout=15,
            )
            self.assertEqual(contender.returncode, 3, contender.stderr)
            collector.print(json.dumps({"ok": True, "total_messages": 3}))
            return 0

        handler = Mock(spec=server.WorkbenchHandler)

        def follow_up(payload):
            _, status = self.get_status()
            self.assertEqual(len(status["active_runs"]), 1)
            return {}

        with (patch.object(collector, "_run_collection", side_effect=capture_run),
              patch_server("run_wechat_follow_up", side_effect=follow_up)):
            server.WorkbenchHandler.handle_collect_wechat(handler, {"mode": "days", "days": 1})
        self.assertEqual(handler.send_json.call_args.args[0], 200)
        _, status = self.get_status()
        self.assertEqual(status["active_runs"], [])
        self.assertEqual(len(status["recent_runs"]), 1)
        self.assertEqual(status["last_run"]["trigger"], "manual")
        self.assertEqual(status["last_run"]["state"], "partial")

    def test_interrupted_status_is_read_only(self):
        path = runtime.RUNTIME_DIR / "wechat-collect"
        path.mkdir(parents=True)
        with runtime.track("cli"):
            pass
        record, = path.glob("*.json")
        saved = json.loads(record.read_bytes())
        saved.update(state="running", finished_at=None, pid=os.getpid(), process_start="reused")
        record.write_text(json.dumps(saved), encoding="utf-8")
        before = (record.read_bytes(), record.stat().st_mtime_ns)
        with patch.object(runtime, "atomic_write_json", side_effect=AssertionError("status wrote")):
            code, status = self.get_status("?limit=1")
        self.assertEqual(code, 200)
        self.assertEqual(status["active_runs"], [])
        self.assertEqual(status["last_run"]["state"], "interrupted")
        self.assertEqual(status["recent_runs"], [status["last_run"]])
        self.assertEqual(before, (record.read_bytes(), record.stat().st_mtime_ns))
        with runtime.track("manual"):
            pass
        self.assertEqual(json.loads(record.read_bytes())["state"], "interrupted")

    def test_recent_limits_and_access_control(self):
        self.assertEqual(self.get_status()[1], {
            "ok": True, "active_runs": [], "last_run": None, "recent_runs": [],
            "watermark": {"end": None, "source": "unset"},
        })
        self.assertFalse(runtime.RUNTIME_DIR.exists())
        clock = self.use_fake_clock()
        for i in range(22):
            with patch.object(clock, "time", return_value=1000 + i), runtime.track("cli"):
                pass
        for query, expected in (("", 10), ("?limit=2", 2), ("?limit=99", 20)):
            code, status = self.get_status(query)
            self.assertEqual(code, 200)
            self.assertEqual(len(status["recent_runs"]), expected)
            self.assertEqual(status["last_run"], status["recent_runs"][0])
            dates = [run["started_at"] for run in status["recent_runs"]]
            self.assertEqual(dates, sorted(dates, reverse=True))
        for query in ("?limit=0", "?limit=", "?limit=no", "?limit=1&limit=2"):
            self.assertEqual(self.get_status(query)[0], 400)
        handler = Mock(spec=server.WorkbenchHandler)
        handler.path = "/api/wechat/collect/status"
        handler.trusted_local.return_value = False
        server.WorkbenchHandler.do_GET(handler)
        self.assertEqual(handler.send_json.call_args.args[0], 403)

    def test_process_exit_releases_collector_lock_and_interrupts_run(self):
        child = (
            "from pathlib import Path; import os, sys; "
            "from scripts import wechat_collector as c; "
            "c.runtime.RUNTIME_DIR = Path(sys.argv[2]); "
            "lock = c.runtime.acquire_archive_lock(Path(sys.argv[1])); "
            "assert lock is not None; "
            "run = c.runtime.track('cli'); run.__enter__(); os._exit(42)"
        )
        process = subprocess.run(
            [sys.executable, "-c", child, str(self.inbox), str(runtime.RUNTIME_DIR)],
            cwd=ROOT, capture_output=True, timeout=15,
        )
        self.assertEqual(process.returncode, 42, process.stderr)
        self.assertEqual(self.get_status()[1]["last_run"]["state"], "interrupted")
        with patch.object(collector, "_run_collection", return_value=0):
            self.assertEqual(onboarding.collect_wechat(
                allow_in_test=True).code, 0)
        history = self.get_status()[1]["recent_runs"]
        self.assertEqual([run["state"] for run in history], ["success", "interrupted"])

    def test_separate_proposals_request_does_not_change_active_run(self):
        self.inbox.mkdir()
        raw = self.inbox / "fixture_wechat_raw.md"
        raw.write_text("synthetic", encoding="utf-8")
        handler = Mock(spec=server.WorkbenchHandler)
        with (runtime.track("manual"), patch_server("WECHAT_DIR", self.inbox),
              patch_server("analyze_wechat_log", return_value={"ok": True}),
              ThreadPoolExecutor(max_workers=1) as pool):
            before = self.get_status()[1]["active_runs"][0]
            pool.submit(server.WorkbenchHandler.handle_wechat_analyze_proposals,
                        handler, {"md_path": str(raw)}).result(timeout=10)
            after = self.get_status()[1]["active_runs"][0]
        self.assertEqual(handler.send_json.call_args.args[0], 200)
        for field in ("run_id", "stage", "stages", "last_progress_at", "progress"):
            self.assertEqual(after[field], before[field])

    def test_upload_skips_without_drive_folders_and_keeps_later_stages(self):
        cfg = self.root / "wechat-no-drive.json"
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["A"],
            "dynamic_groups": {"enabled": False}, "dynamic_context": {"enabled": False},
            "attachments": {"enabled": False},
        }), encoding="utf-8")
        args = argparse.Namespace(config=str(cfg), hours=1, since_last=False, no_upload=False,
                                  no_advance=False, cli_path=FIXTURE_CLI)
        self.inbox.mkdir(parents=True, exist_ok=True)

        with patch.object(collector, "INBOX_DIR", self.inbox), \
                patch.object(collector, "WATERMARK_PATH", self.inbox / "_watermark.json"), \
                patch.object(collector, "fetch_recent_sessions", return_value=([], None)), \
                patch.object(collector, "fetch_chat_history", return_value={
                    "ok": True, "chat": "A", "count": 1, "messages": ["fixture"], "error": ""}), \
                patch.object(collector, "collect_attachments_for_tiers", return_value=[]), \
                patch.object(collector, "resolve_gdrive_bin", return_value="gdrive"), \
                patch.object(collector, "upload_to_drive") as upload, \
                patch.object(config, "GOOGLE_ENABLED", True), \
                patch.object(config, "GOOGLE_CONFIG_ERROR", ""):
            with runtime.track("manual"):
                code = collector._run_collection(args)

        self.assertEqual(code, 0)
        upload.assert_not_called()
        record = runtime.status()["recent_runs"][0]
        stages = {stage["stage"]: stage for stage in record["stages"]}
        self.assertEqual(record["state"], "success")
        self.assertEqual(stages["upload"]["state"], "skipped")
        self.assertEqual(stages["binding"]["state"], "skipped")
        self.assertEqual(stages["watermark"]["state"], "success")
        self.assertNotIn("upload", [name for name, stage in stages.items()
                                    if stage["state"] in {"failed", "partial"}])
        self.assertTrue((self.inbox / "_watermark.json").is_file())

    def test_scheduled_partial_collection_and_follow_up(self):
        cfg = self.root / "wechat.json"
        source_name = "SENSITIVE_SESSION"
        source_text = "SENSITIVE_MESSAGE"
        cfg.write_text(json.dumps({
            "wechat_cli": FIXTURE_CLI, "sessions": [source_name, "other"],
            "dynamic_context": {"enabled": False},
            "attachments": {"enabled": False},
        }), encoding="utf-8")
        observed = []

        def fetch(cli, name, *_args):
            success = name == source_name
            return {"ok": success, "chat": name, "count": int(success),
                    "messages": [source_text] if success else [],
                    "error": str(self.root) + " SENSITIVE_TRACEBACK"}

        def analyze(prompt, *, offset):
            _, envelope = self.get_status()
            observed.append(envelope["active_runs"][0]["progress"]["completed"])
            return ((True, [], "", "fixture") if prompt.endswith("first") else
                    (False, [], "synthetic model timeout /home/fixture/SENSITIVE_TRACEBACK", "fixture"))

        def brief(_collection):
            self.assertEqual(self.get_status()[1]["active_runs"][0]["stage"], "brief")
            return {"ok": True}

        settings = {"wechat": True, "frequency": "two_hours"}
        with (patch.object(onboarding, "TEST_MODE", False),
              patch.object(onboarding, "GOOGLE_ENABLED", False),
              patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(onboarding, "settings", return_value=settings),
              patch.object(onboarding, "update_settings") as update,
              patch_server("onboarding_settings", return_value=settings),
              patch_server("WECHAT_DIR", self.inbox),
              patch.object(collector, "fetch_chat_history", side_effect=fetch),
              patch.object(llm_service, "_proposal_context", return_value={}),
              patch.object(llm_service, "_proposal_prompt", side_effect=lambda _, __, chunk: chunk),
              patch.object(llm_service, "split_log_chunks", return_value=["first", "second"]),
              patch.object(llm_service, "_analyze_chunk", side_effect=analyze),
              patch_server("maybe_generate_brief_from_collection", side_effect=brief)):
            self.assertEqual(onboarding.run_scheduled_wechat(
                dt.datetime(2031, 5, 1, 10), server.run_wechat_follow_up), 1)
        self.assertEqual(update.call_args.kwargs["wechat_schedule_slot"], "2031-05-01 10")
        self.assertEqual(observed, [0, 1])
        status = self.get_status()[1]
        result = status["last_run"]
        self.assertEqual((result["trigger"], result["state"]), ("scheduled", "partial"))
        stages = {stage["stage"]: stage for stage in result["stages"]}
        self.assertEqual(list(stages), ["prepare", "discover", "history", "archive", "attachments",
                                       "isolated", "upload", "binding", "watermark",
                                       "analysis", "brief"])
        for name in ("history", "analysis"):
            self.assertEqual(stages[name]["state"], "partial")
            self.assertEqual(stages[name]["progress"]["completed"], 2)
            self.assertEqual(stages[name]["progress"]["failed"], 1)
        self.assertEqual(stages["brief"]["state"], "success")
        self.assertNotIn("SENSITIVE", json.dumps(status))
        self.assertNotIn(str(self.root), str(status))
        self.assertFalse((self.inbox / "_watermark.json").exists())

    def test_standalone_cli_writes_profile_runtime(self):
        checkout = self.root / "checkout"
        (checkout / "scripts").mkdir(parents=True)
        (checkout / "workbench").mkdir()
        script = checkout / "scripts" / "wechat_collector.py"
        shutil.copyfile(ROOT / "scripts" / script.name, script)
        for module in (ROOT / "workbench").glob("*.py"):
            shutil.copyfile(module, checkout / "workbench" / module.name)
        environment = {key: value for key, value in os.environ.items() if not key.startswith("WORKBENCH_")}
        environment.update(WORKBENCH_MODE="production", WORKBENCH_DATA_DIR=str(self.root), PYTHONIOENCODING="utf-8")
        cfg = self.root / "standalone.json"
        args = [sys.executable, str(script), "--config", str(cfg), "--no-upload"]
        cfg.write_text(json.dumps({"enabled": False, "cli_path": FIXTURE_CLI}), encoding="utf-8")
        disabled = subprocess.run(args, cwd=checkout, env=environment, capture_output=True, timeout=15)
        self.assertEqual(disabled.returncode, 4, disabled.stderr)
        self.assertEqual(json.loads(disabled.stdout)["error_code"], "wechat_collect_disabled")
        self.assertFalse(runtime.RUNTIME_DIR.exists())
        cfg.write_text(json.dumps({"enabled": True, "cli_path": FIXTURE_CLI,
                                   "history_limit": "invalid"}), encoding="utf-8")
        result = subprocess.run(args, cwd=checkout, env=environment, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(json.loads(result.stdout)["ok"])
        last = self.get_status()[1]["last_run"]
        self.assertEqual((last["trigger"], last["state"], last["stage"]), ("cli", "failed", "prepare"))

    def test_binding_warning_does_not_corrupt_post_result(self):
        def collect(args):
            collector.print("binding warning", file=sys.stderr)
            collector.print('{"total_messages": 1}')
            return 0

        for stderr in (sys.stderr, None):
            with (self.subTest(stderr_available=stderr is not None),
                  patch.object(sys, "stderr", stderr),
                  patch.object(collector, "_run_collection", side_effect=collect)):
                result = onboarding.collect_wechat(allow_in_test=True)
                self.assertEqual(result.code, 0)
                self.assertEqual(result.total_messages, 1)
                self.assertIn("binding warning", result.error)

    def test_terminal_write_failure_in_this_process_is_interrupted_immediately(self):
        write = runtime.atomic_write_json

        def write_running_only(path, record):
            if record["state"] != "running":
                raise OSError("terminal journal write failed")
            write(path, record)

        with patch.object(runtime, "atomic_write_json", side_effect=write_running_only):
            with runtime.track("manual"):
                self.assertEqual(self.get_status()[1]["active_runs"][0]["state"], "running")
        record, = (runtime.RUNTIME_DIR / "wechat-collect").glob("*.json")
        before = record.read_bytes()
        self.assertEqual(json.loads(before)["state"], "running")
        with patch.object(runtime, "atomic_write_json", side_effect=AssertionError("GET wrote")):
            status = self.get_status()[1]
        self.assertEqual(status["active_runs"], [])
        self.assertEqual(status["last_run"]["state"], "interrupted")
        self.assertEqual(record.read_bytes(), before)

    def test_drive_commands_all_have_timeout(self):
        timeout = collector.DRIVE_TIMEOUT_SECONDS
        with patch.object(collector, "run_process_tree", side_effect=[
            subprocess.TimeoutExpired("gdrive", timeout),
        ]) as call:
            ok, reason = collector.upload_to_drive("gdrive", self.root / "file", "folder")
            self.assertFalse(ok)
            self.assertIn("timed out", reason)
        self.assertEqual([entry.kwargs["timeout"] for entry in call.call_args_list], [timeout])
        self.assertEqual([entry.args[0][2] for entry in call.call_args_list], ["upload"])

    @unittest.skipUnless(os.name == "nt", "Windows command wrapper")
    def test_drive_cmd_timeout_terminates_child_inheriting_output(self):
        pid_file = self.root / "child.pid"
        wrapper_py = self.root / "wrapper.py"
        wrapper_py.write_text(
            "import pathlib, subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "pathlib.Path(__file__).with_name('child.pid').write_text(str(child.pid))\n"
            "child.wait()\n", encoding="utf-8")
        wrapper = self.root / "gdrive.cmd"
        wrapper.write_text('@"%WB_TEST_PYTHON%" "%~dp0wrapper.py"\n', encoding="ascii")
        with (patch.dict(os.environ, {"WB_TEST_PYTHON": sys.executable}),
              patch.object(collector, "DRIVE_TIMEOUT_SECONDS", 1)):
            started = time.monotonic()
            result = collector.run_drive([str(wrapper)])
            elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertLess(elapsed, 5)
        pid = int(pid_file.read_text())
        self.assert_process_exits(pid)

    @unittest.skipUnless(os.name == "nt", "Windows command wrapper")
    def test_drive_cmd_preserves_output_and_exit_code(self):
        wrapper = self.root / "gdrive.cmd"
        wrapper.write_text("@echo Drive output\n@echo Drive error>&2\n@exit /b 7\n", encoding="ascii")
        result = collector.run_drive([str(wrapper)])
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, "Drive output\n")
        self.assertEqual(result.stderr, "Drive error\n")

    def test_manual_analysis_job_reports_progress_without_starting_collection(self):
        self.inbox.mkdir(parents=True, exist_ok=True)
        raw = self.inbox / "fixture_wechat_raw.md"
        raw.write_text("synthetic archive", encoding="utf-8")
        handler = Mock(spec=server.WorkbenchHandler)
        began = threading.Event()
        proceed = threading.Event()

        def analyze(_text, _label, *, progress, progress_sources):
            progress(1, 2, 0)
            began.set()
            self.assertTrue(proceed.wait(3))
            return {"ok": True, "status": "success", "proposals": [{
                "summary": "synthetic proposal", "goal": "Submit the form", "evidence": "synthetic archive",
                "mode": "create", "kind": "task",
            }]}

        try:
            with patch_server("analyze_text_to_proposals", side_effect=analyze):
                server.WorkbenchHandler.handle_wechat_analyze_proposals(handler, {"md_path": str(raw)}, background=True)
                code, accepted = handler.send_json.call_args.args
                self.assertEqual(code, 202)
                self.assertTrue(began.wait(3))
                job_id = accepted["job_id"]
                self.assertEqual(wechat_jobs.status(job_id)["progress"], {"completed": 1, "total": 2, "failed": 0})
                self.assertEqual(runtime.status()["active_runs"], [])
                proceed.set()
                for _ in range(100):
                    receipt = wechat_jobs.status(job_id)
                    if receipt["state"] == "finished":
                        break
                    time.sleep(0.01)
                self.assertEqual(receipt["result"]["proposals"][0]["summary"], "synthetic proposal")
                self.assertTrue(wechat_archive.wechat_proposals_path(raw).is_file())
        finally:
            proceed.set()

    def test_public_drive_retry_reuses_file_id_and_cleans_legacy_metadata(self):
        self.inbox.mkdir(parents=True, exist_ok=True)
        raw = self.inbox / "fixture_wechat_raw.md"
        raw.write_text("- **已单独分流（不进日报主归档）**：secret\nnormal\n", encoding="utf-8")
        attempts = []

        def drive(_service, method, path, _params, payload=None, *, media=None):
            if path == "/files/generateIds":
                return {"ids": ["pinned"]}
            self.assertEqual(method, "POST")
            self.assertEqual(media.read_text(encoding="utf-8"), "normal\n")
            attempts.append(payload)
            if len(attempts) == 1:
                raise TimeoutError()
            return {"id": "pinned", "name": raw.name, "parents": ["new-folder"]}

        with (patch.object(wechat_drive, "WECHAT_DIR", self.inbox),
              patch.object(wechat_drive, "RUNTIME_DIR", self.root),
              patch.object(wechat_drive.google_oauth, "available", return_value=True),
              patch.object(wechat_drive.google_oauth, "call", side_effect=drive)):
            with self.assertRaises(TimeoutError):
                wechat_drive.upload(raw, "folder")
            wechat_drive.upload(raw, "new-folder")
            wechat_drive.upload(raw, "new-folder")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["id"], attempts[1]["id"])
        self.assertEqual([row["parents"] for row in attempts], [["folder"], ["new-folder"]])

    def test_public_drive_requires_saved_opt_in_even_with_a_folder(self):
        cfg = onboarding.wechat_config_path()
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["Normal"],
            "dynamic_groups": {"enabled": False}, "dynamic_context": {"enabled": False},
            "attachments": {"enabled": False},
            "drive_folders": {"wechat_inbox": "legacy"},
        }), encoding="utf-8")
        history = {"ok": True, "chat": "Normal", "count": 1, "messages": ["fixture message"]}
        with (patch.object(wechat_drive, "resolve_archive_folder",
                           return_value={"id": "new-folder", "name": "02_inbox/wechat", "root": "root-folder"}),
              patch.object(wechat_drive, "upload") as upload,
              patch.object(onboarding, "DRIVE_ENABLED", True),
              patch.object(collector, "fetch_chat_history", return_value=history)):
            self.assertFalse(onboarding.wechat_filter_config()["drive_archive_enabled"])
            onboarding.configure_wechat_drive()
            self.assertFalse(onboarding.wechat_filter_config()["drive_archive_enabled"])
            result = onboarding.collect_wechat(allow_in_test=True)
            self.assertEqual(result.code, 0)
            self.assertIn("未开启", result.payload["upload_status"])
            upload.assert_not_called()
            onboarding.save_wechat_filters({"drive_archive_enabled": True})
            result = onboarding.collect_wechat(allow_in_test=True)
            self.assertEqual(result.code, 0, result.error)
            upload.assert_called_once_with(Path(result.payload["md_path"]), "new-folder")

    def test_attachment_candidates_list_registered_originals(self):
        self.inbox.mkdir(parents=True, exist_ok=True)
        target = self.root / "原件.docx"
        target.write_text("x", encoding="utf-8")
        (self.inbox / "2031-05-01_1200_attachments.json").write_text(json.dumps({
            "window": {"end": "2031-05-01 12:00"},
            "records": [
                {"filename": "原件.docx", "local_path": str(target), "chat": "某群", "sender": "甲",
                 "time": "2031-05-01 11:00", "size_bytes": 1, "eligible": True},
                {"filename": "未下载.docx", "local_path": "", "chat": "某群", "sender": "乙",
                 "time": "2031-05-01 11:01", "size_bytes": None, "eligible": False},
            ],
        }, ensure_ascii=False), encoding="utf-8")
        projects = self.root / "projects.json"
        projects.write_text(json.dumps({"projects": [{"id": "CARD-1", "attachments": [str(target)]}]},
                                       ensure_ascii=False), encoding="utf-8")
        with (patch_server("WECHAT_DIR", self.inbox),
              patch_server("PROJECTS_JSON", projects)):
            payload = attachments.wechat_attachment_candidates()
            self.assertEqual([row["filename"] for row in payload["candidates"]], ["原件.docx"])
            self.assertEqual(payload["candidates"][0]["bound_cards"], ["CARD-1"])
            self.assertTrue(payload["candidates"][0]["exists"])
            self.assertEqual(attachments.wechat_attachment_candidates(search="查无此人")["total"], 0)

    def test_drive_archive_folder_follows_the_standard_layout(self):
        calls = []

        def ensure(parent, name):
            calls.append((parent, name))
            return f"id-{name}"

        folder = {"id": "id-wechat", "name": "wechat", "mimeType": "application/vnd.google-apps.folder",
                  "trashed": False, "ownedByMe": True, "capabilities": {"canAddChildren": True}}
        with (patch.object(drive_layout.google_oauth, "available", return_value=True),
              patch.object(drive_layout.google_oauth, "call", return_value=folder),
              patch.object(drive_layout.google_oauth, "drive_child", return_value=None),
              patch.object(drive_layout.google_oauth, "ensure_drive_folder", side_effect=ensure),
              patch.object(drive_layout, "_folder_alive", return_value=False),
              patch.object(drive_layout, "_persist")):
            result = drive_layout.ensure_layout()
        self.assertTrue(result["ok"])
        self.assertEqual(calls[0], ("root", "Personal_Workbench"))
        self.assertIn(("id-02_inbox", "wechat"), calls)
        self.assertIn(("id-02_inbox", "attachments"), calls)
        self.assertEqual(result["folders"]["wechat_inbox"], "id-wechat")

    def test_drive_root_self_heals_a_stale_configured_id(self):
        folder = {"id": "fresh-root", "mimeType": "application/vnd.google-apps.folder", "trashed": False}
        with (patch.object(drive_layout, "_folder_alive", return_value=False),
              patch.object(drive_layout.google_oauth, "drive_child",
                           return_value={"id": "fresh-root"}),
              patch.object(drive_layout.google_oauth, "call", return_value=folder)):
            self.assertEqual(drive_layout.resolve_root(), "fresh-root")

    def test_drive_destination_must_be_owned_by_the_user(self):
        folder = {"id": "mine", "name": "微信归档", "mimeType": "application/vnd.google-apps.folder",
                  "trashed": False, "ownedByMe": True, "capabilities": {"canAddChildren": True}}
        with (patch.object(wechat_drive.google_oauth, "available", return_value=True),
              patch.object(wechat_drive.google_oauth, "call", return_value=folder) as call):
            self.assertEqual(wechat_drive.choose_folder("mine"), {"id": "mine", "name": "微信归档"})
        self.assertIn("ownedByMe", call.call_args.args[3]["fields"])

        legacy = {key: value for key, value in folder.items() if key != "ownedByMe"}
        legacy["owners"] = [{"me": True}]
        with (patch.object(wechat_drive.google_oauth, "available", return_value=True),
              patch.object(wechat_drive.google_oauth, "call", return_value=legacy)):
            self.assertEqual(wechat_drive.choose_folder("mine")["id"], "mine")

        for not_mine in ({**folder, "ownedByMe": False},
                         {**legacy, "owners": [{"me": False}]},
                         {key: value for key, value in folder.items() if key != "ownedByMe"}):
            with (patch.object(wechat_drive.google_oauth, "available", return_value=True),
                  patch.object(wechat_drive.google_oauth, "call", return_value=not_mine)):
                with self.assertRaisesRegex(ValueError, "我的云端硬盘"):
                    wechat_drive.choose_folder("shared")

    def test_watermark_undo_restores_previous_only_for_latest_run(self):
        self.inbox.mkdir(parents=True, exist_ok=True)
        cursor = self.inbox / "_watermark.json"
        run_id = uuid.uuid4().hex
        cursor.write_text(json.dumps({"last_end_time": "2026-12-04 04:00:00", "run_id": run_id,
                                      "previous_end_time": None}), encoding="utf-8")
        with patch.object(runtime, "status", return_value={"last_run": {"run_id": "different"}}):
            with self.assertRaises(ValueError):
                collector.undo_watermark(self.inbox, "2026-12-04 04:00:00", run_id)
        with patch.object(runtime, "status", return_value={"last_run": {"run_id": run_id}}):
            self.assertIsNone(collector.undo_watermark(self.inbox, "2026-12-04 04:00:00", run_id))
        self.assertEqual(collector.collection_watermark(cursor), (None, "unset"))

    def test_archive_only_and_excluded_sessions_do_not_enter_normal_archive(self):
        cfg = self.root / "rules.json"
        cfg.write_text(json.dumps({
            "enabled": True, "cli_path": FIXTURE_CLI, "sessions": ["Private alias", "Normal", "Unresolved"],
            "session_rules": {"private-id": "archive_only", "excluded-id": "exclude"},
            "dynamic_groups": {"enabled": False}, "dynamic_context": {"enabled": True},
            "attachments": {"enabled": False},
        }), encoding="utf-8")
        recent = [
            {"username": "private-id", "chat": "Private alias", "is_group": False, "timestamp": time.time() - 60},
            {"username": "excluded-id", "chat": "Excluded", "is_group": False, "timestamp": time.time() - 60},
            {"username": "normal-id", "chat": "Normal", "is_group": False, "timestamp": time.time() - 60},
        ]

        def fetch(_cli, chat, *_args):
            return {"ok": True, "chat": chat, "count": 1, "messages": [chat + " fixture content"]}

        with (patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(collector, "fetch_recent_sessions", return_value=(recent, None)),
              patch.object(collector, "fetch_chat_history", side_effect=fetch) as history):
            result = onboarding.collect_wechat(allow_in_test=True)
        self.assertEqual(result.code, 1, result.error)
        self.assertFalse(result.payload["watermark_advanced"])
        self.assertEqual([call.args[1] for call in history.call_args_list], ["normal-id", "private-id"])
        ordinary = Path(result.payload["md_path"]).read_text(encoding="utf-8")
        self.assertIn("normal-id fixture content", ordinary)
        self.assertNotIn("Private alias", ordinary)
        self.assertNotIn("private-id", ordinary)
        isolated = Path(result.payload["isolated_outputs"][0]["md_path"])
        self.assertIn("private-id fixture content", isolated.read_text(encoding="utf-8"))
        self.assertTrue(config.is_protected_subtree(isolated))


if __name__ == "__main__":
    unittest.main(verbosity=2)
