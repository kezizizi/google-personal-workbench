"""Isolated collection status and lock regressions."""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import onboarding
import config
import llm_service
import server
import wechat_auto_apply
import wechat_collect_runtime as runtime
from scripts import wechat_collector as collector


class CollectionStatusTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(config.TEST_MODE)
        self.root = config.DATA_DIR / ("collect-status-" + uuid.uuid4().hex)
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.inbox = self.root / "inbox"
        for module, name, value in (
            (runtime, "RUNTIME_DIR", self.root / "runtime"),
            (onboarding, "WECHAT_DIR", self.inbox),
        ):
            replacement = patch.object(module, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def get_status(self, query=""):
        handler = Mock(spec=server.WorkbenchHandler)
        handler.path = "/api/wechat/collect/status" + query
        server.WorkbenchHandler.do_GET(handler)
        return handler.send_json.call_args.args

    def test_stalled_run_keeps_lock_and_finishes_after_follow_up(self):
        def capture_run(args):
            runtime.begin("history", unit="sessions", total=2)
            runtime.advance(failed=True)
            with patch.object(runtime.time, "time", return_value=runtime.time.time() + 3600):
                _, status = self.get_status()
            active, = status["active_runs"]
            self.assertEqual(active["state"], "stalled")
            self.assertEqual(active["progress"], {
                "unit": "sessions", "total": 2, "completed": 1, "failed": 1,
            })
            self.assertEqual(onboarding.collect_wechat(
                require_enabled=False, allow_in_test=True)[0], 1)
            os.utime(self.inbox / ".collector.lock", (1, 1))
            contender = subprocess.run(
                [sys.executable, "-c", "from pathlib import Path; import sys; "
                 "from scripts import wechat_collector as c; c.configure_paths(Path(sys.argv[1])); "
                 "sys.exit(3 if c.acquire_collector_lock() is None else 0)", str(self.inbox)],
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
              patch.object(server, "run_wechat_follow_up", side_effect=follow_up)):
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
        })
        self.assertFalse(runtime.RUNTIME_DIR.exists())
        for i in range(22):
            with patch.object(runtime.time, "time", return_value=1000 + i), runtime.track("cli"):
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
            "c.configure_paths(Path(sys.argv[1])); c.runtime.RUNTIME_DIR = Path(sys.argv[2]); "
            "lock = c.acquire_collector_lock(); "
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
                require_enabled=False, allow_in_test=True)[0], 0)
        history = self.get_status()[1]["recent_runs"]
        self.assertEqual([run["state"] for run in history], ["success", "interrupted"])

    def test_separate_proposals_request_does_not_change_active_run(self):
        self.inbox.mkdir()
        raw = self.inbox / "fixture_wechat_raw.md"
        raw.write_text("synthetic", encoding="utf-8")
        handler = Mock(spec=server.WorkbenchHandler)
        with (runtime.track("manual"), patch.object(server, "WECHAT_DIR", self.inbox),
              patch.object(server, "analyze_wechat_log", return_value={"ok": True}),
              ThreadPoolExecutor(max_workers=1) as pool):
            before = self.get_status()[1]["active_runs"][0]
            pool.submit(server.WorkbenchHandler.handle_wechat_analyze_proposals,
                        handler, {"md_path": str(raw)}).result(timeout=10)
            after = self.get_status()[1]["active_runs"][0]
        self.assertEqual(handler.send_json.call_args.args[0], 200)
        for field in ("run_id", "stage", "stages", "last_progress_at", "progress"):
            self.assertEqual(after[field], before[field])

    def test_scheduled_partial_collection_and_follow_up(self):
        cfg = self.root / "wechat.json"
        source_name = "SENSITIVE_SESSION"
        source_text = "SENSITIVE_MESSAGE"
        cfg.write_text(json.dumps({
            "wechat_cli": sys.executable, "sessions": [source_name, "other"],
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
                    (False, [], "SENSITIVE_TRACEBACK", "fixture"))

        def brief(_collection):
            self.assertEqual(self.get_status()[1]["active_runs"][0]["stage"], "brief")
            return {"ok": True}

        settings = {"wechat": True, "frequency": "two_hours", "wechat_automation": True}
        with (patch.object(onboarding, "TEST_MODE", False),
              patch.object(onboarding, "GOOGLE_ENABLED", False),
              patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(onboarding, "settings", return_value=settings),
              patch.object(onboarding, "update_settings") as update,
              patch.object(server, "onboarding_settings", return_value=settings),
              patch.object(server, "WECHAT_DIR", self.inbox),
              patch.object(wechat_auto_apply, "WECHAT_DIR", self.inbox),
              patch.object(wechat_auto_apply, "active_cards", return_value=[]),
              patch.object(collector, "fetch_chat_history", side_effect=fetch),
              patch.object(llm_service, "_proposal_context", return_value=""),
              patch.object(llm_service, "_proposal_prompt", side_effect=lambda _, __, chunk: chunk),
              patch.object(llm_service, "split_log_chunks", return_value=["first", "second"]),
              patch.object(llm_service, "_analyze_chunk", side_effect=analyze),
              patch.object(server, "maybe_generate_brief_from_collection", side_effect=brief)):
            self.assertEqual(onboarding.run_scheduled_wechat(
                dt.datetime(2031, 5, 1, 10), server.run_wechat_follow_up), 1)
        update.assert_any_call(wechat_schedule_slot="2031-05-01 10")
        self.assertEqual(observed, [0, 1])
        status = self.get_status()[1]
        result = status["last_run"]
        self.assertEqual((result["trigger"], result["state"]), ("scheduled", "partial"))
        stages = {stage["stage"]: stage for stage in result["stages"]}
        self.assertEqual(list(stages), ["prepare", "discover", "history", "archive", "attachments",
                                       "isolated", "upload", "binding", "watermark",
                                       "analysis", "apply", "brief"])
        for name in ("history", "analysis"):
            self.assertEqual(stages[name]["state"], "partial")
            self.assertEqual(stages[name]["progress"]["completed"], 2)
            self.assertEqual(stages[name]["progress"]["failed"], 1)
        self.assertEqual(stages["apply"]["progress"]["total"], 0)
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
        result = subprocess.run(
            [sys.executable, str(script), "--config", str(self.root / "missing.json"), "--no-upload"],
            cwd=checkout, env=environment, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(json.loads(result.stdout)["ok"])
        last = self.get_status()[1]["last_run"]
        self.assertEqual((last["trigger"], last["state"], last["stage"]), ("cli", "failed", "prepare"))

    def test_binding_warning_does_not_corrupt_post_result(self):
        def collect(args):
            collector.print("binding warning", file=sys.stderr)
            collector.print('{"total_messages": 1}')
            return 0

        with patch.object(collector, "_run_collection", side_effect=collect):
            rc, out, err = onboarding.collect_wechat(require_enabled=False, allow_in_test=True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["total_messages"], 1)
        self.assertIn("binding warning", err)

    def test_failed_binding_journal_write_does_not_block_watermark(self):
        cfg = self.root / "wechat.json"
        cfg.write_text(json.dumps({"wechat_cli": sys.executable, "dynamic_context": {"enabled": False}}),
                       encoding="utf-8")
        write = runtime.atomic_write_json
        failed_stages = []

        def write_journal(path, record):
            stage = record["stages"][-1]
            if record["state"] == "running" and (
                (stage["stage"] == "binding" and stage["state"] == "failed")
                or stage["stage"] == "watermark"
            ):
                failed_stages.append(stage["stage"])
                raise OSError("journal unavailable")
            write(path, record)

        with (patch.object(onboarding, "wechat_config_path", return_value=cfg),
              patch.object(onboarding, "GOOGLE_ENABLED", False),
              patch.object(collector, "collect_attachments_for_tiers", return_value=[{"eligible": True}]),
              patch.object(collector, "render_attachments_markdown", return_value="fixture"),
              patch.object(collector, "run_auto_binding", side_effect=RuntimeError("binding failed")),
              patch.object(runtime, "atomic_write_json", side_effect=write_journal)):
            rc, out, err = onboarding.collect_wechat(
                no_bind=False, require_enabled=False, allow_in_test=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(failed_stages, ["binding", "watermark"])
        self.assertTrue(json.loads(out)["watermark_advanced"])
        self.assertTrue((self.inbox / "_watermark.json").is_file())
        self.assertIn("journal unavailable", err)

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
        with (patch.object(collector.sys, "platform", "linux"),
              patch.object(collector.subprocess, "run", side_effect=[
                subprocess.TimeoutExpired("gdrive", timeout),
                subprocess.CompletedProcess([], 0, "[]", ""),
                subprocess.TimeoutExpired("gdrive", timeout),
        ]) as call):
            ok, reason = collector.upload_to_drive("gdrive", self.root / "file", "folder")
            self.assertFalse(ok)
            self.assertIn("timed out", reason)
            self.assertIsNone(collector.ensure_drive_subfolder("gdrive", "folder", "date", {}))
        self.assertEqual([entry.kwargs["timeout"] for entry in call.call_args_list], [timeout] * 3)
        self.assertEqual([entry.args[0][2] for entry in call.call_args_list], ["upload", "ls", "mkdir"])

    @unittest.skipUnless(os.name == "nt", "Windows command wrapper")
    def test_drive_cmd_timeout_terminates_child_inheriting_output(self):
        pid_file = self.root / "child.pid"
        wrapper_py = self.root / "wrapper.py"
        wrapper_py.write_text(
            "import pathlib, subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(12)'])\n"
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
        deadline = time.monotonic() + 2
        while runtime.process_start(pid) != "" and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(runtime.process_start(pid), "")

    @unittest.skipUnless(os.name == "nt", "Windows command wrapper")
    def test_drive_cmd_preserves_output_and_exit_code(self):
        wrapper = self.root / "gdrive.cmd"
        wrapper.write_text("@echo Drive output\n@echo Drive error>&2\n@exit /b 7\n", encoding="ascii")
        result = collector.run_drive([str(wrapper)])
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, "Drive output\n")
        self.assertEqual(result.stderr, "Drive error\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
