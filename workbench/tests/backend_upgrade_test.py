"""Backend contracts for model/effort, session close, summaries, and schedule."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[2]
PYTHON = str(Path(sys.base_prefix) / "python.exe") if os.name == "nt" else sys.executable


class CatalogOptionTests(unittest.TestCase):
    def test_every_agent_exposes_optional_options(self):
        import agent_catalog

        for entry in agent_catalog.catalog_for_client():
            for key in ("models", "default_model", "efforts", "default_effort"):
                self.assertIn(key, entry)

    def test_codex_never_forces_an_api_only_model(self):
        import agent_catalog

        entry = agent_catalog.agent_catalog_entry("Codex")
        self.assertEqual(entry["default_model"], "")
        self.assertNotIn("gpt-6.2-sol", entry["models"])
        self.assertEqual(agent_catalog.agent_option_args("Codex"), [])
        self.assertEqual(
            agent_catalog.agent_option_args("Codex", "gpt-6.2-astra", "high"),
            ["--model", "gpt-6.2-astra", "-c", "model_reasoning_effort=high"],
        )
        self.assertEqual(
            agent_catalog.agent_option_args("Claude", "sonnet", "low"),
            ["--model", "sonnet", "--effort", "low"],
        )
        with self.assertRaises(ValueError):
            agent_catalog.resolve_agent_options("Codex", "gpt-6.2-sol", None)
        with self.assertRaises(ValueError):
            agent_catalog.resolve_agent_options("Antigravity", "unknown-model", None)

    def test_headless_builder_adds_full_access_and_explicit_flags(self):
        import dispatch_adapters

        plain, _ = dispatch_adapters.build_local_cli_command(
            "Codex", "codex.exe", str(ROOT), "do it", ROOT / "envelope.md",
        )
        self.assertEqual(plain, ["codex.exe", "exec", "--skip-git-repo-check", "-C",
                                 str(ROOT), "--dangerously-bypass-approvals-and-sandbox", "-"])
        with_flags, _ = dispatch_adapters.build_local_cli_command(
            "Codex", "codex.exe", str(ROOT), "do it", ROOT / "envelope.md",
            model="gpt-6.2-astra", effort="medium",
        )
        self.assertIn("--model", with_flags)
        self.assertIn("model_reasoning_effort=medium", with_flags)


class SessionCloseTests(unittest.TestCase):
    def setUp(self):
        from session_manager import SessionManager

        temporary = temp_directory()
        self.root = temporary.__enter__()
        self.addCleanup(temporary.__exit__, None, None, None)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.manager = SessionManager(self.root, idle_after=0.2, allow_test_processes=True)
        self.addCleanup(self.manager.shutdown)

    def test_summary_strips_ansi_box_drawing_and_repeated_hints(self):
        from session_manager import _clean_summary

        raw = (
            "\x1b[32m任务完成\x1b[0m\r\n"
            "╭──────────────────────────╮\r\n"
            "│ 已完成文件核对           │\r\n"
            "╰──────────────────────────╯\r\n"
            "\r\n\r\n"
            "esc to interrupt\r\n"
            "esc to interrupt\r\n"
            "? for shortcuts\r\n"
            "? for shortcuts\r\n"
            "下一步：提交审核\r\n"
        )
        summary = _clean_summary(raw)
        self.assertIn("任务完成", summary)
        self.assertIn("已完成文件核对", summary)
        self.assertIn("下一步：提交审核", summary)
        self.assertNotIn("╭", summary)
        self.assertNotIn("\x1b", summary)
        self.assertEqual(summary.count("esc to interrupt"), 0)
        self.assertEqual(summary.count("? for shortcuts"), 0)

    def test_close_terminates_live_pty_and_hides_session(self):
        session = self.manager.start_session(
            "Example", self.workspace, argv=[PYTHON, "-u", "-c", "import time; time.sleep(60)"],
        )
        session_id = session["session_id"]
        self.assertTrue(any(row["session_id"] == session_id for row in self.manager.list_sessions()))
        closed = self.manager.close_session(session_id)
        self.assertEqual(closed["state"], "closed")
        self.assertTrue(closed["closed"])
        self.assertFalse(any(row["session_id"] == session_id for row in self.manager.list_sessions()))
        self.assertTrue(any(row["session_id"] == session_id
                            for row in self.manager.list_sessions(include_closed=True)))
        self.assertEqual(self.manager.list_sessions(states=["closed"])[0]["session_id"], session_id)
        with self.assertRaises(RuntimeError):
            self.manager.continue_session(session_id, "again")

    def start_http_server(self):
        from server import WorkbenchHandler, WorkbenchServer
        from split_patch import patch_server
        from wave_orchestrator import WaveOrchestrator

        httpd = WorkbenchServer(("127.0.0.1", 0), WorkbenchHandler)
        httpd.dispatch_runtime = self.manager, WaveOrchestrator(self.manager, self.root)
        for name, value in (("PORT", httpd.server_port), ("TEST_MODE", False)):
            patcher = patch_server(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            httpd.shutdown()
            httpd.server_close()
            thread.join(2)

        self.addCleanup(cleanup)
        return httpd

    def test_http_close_and_model_validation(self):
        from server import CSRF_TOKEN

        httpd = self.start_http_server()

        def request(method, path, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            try:
                headers = {"X-CSRF-Token": CSRF_TOKEN, "Content-Type": "application/json"}
                conn.request(method, path, json.dumps(body) if body is not None else None, headers)
                with conn.getresponse() as response:
                    return response.status, json.loads(response.read())
            finally:
                conn.close()

        status, payload = request("POST", "/api/sessions", {
            "agent": "Codex", "workspace_dir": str(self.workspace), "model": "gpt-6.2-sol",
        })
        self.assertEqual(status, 400, payload)
        self.assertEqual(payload["code"], "invalid_request")

        session = self.manager.start_session(
            "Example", self.workspace, argv=[PYTHON, "-u", "-c", "import time; time.sleep(60)"],
        )
        session_id = session["session_id"]
        status, closed = request("POST", f"/api/sessions/{session_id}/close", {})
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["state"], "closed")
        status, listing = request("GET", "/api/sessions")
        self.assertEqual(status, 200)
        self.assertNotIn(session_id, [row["session_id"] for row in listing["sessions"]])
        status, listing = request("GET", "/api/sessions?include_closed=1")
        self.assertIn(session_id, [row["session_id"] for row in listing["sessions"]])

    def test_multicharacter_input_submits_but_single_keystroke_stays_raw(self):
        child = Mock(pid=None)
        child.exit_code.return_value = None
        child.read.side_effect = lambda size: time.sleep(0.05) or b""
        written = []
        child.write.side_effect = lambda data: written.append(data) or len(data)
        with patch("session_manager.PtyProcess.spawn", return_value=child):
            session = self.manager.start_session("Example", self.workspace, argv=[PYTHON])
        session_id = session["session_id"]
        self.manager.write_input(session_id, b"r")
        self.manager.write_input(session_id, "继续执行".encode("utf-8"))
        self.manager.write_input(session_id, b"raw text", submit=False)
        wanted = "继续执行".encode("utf-8") + (b"\r" if os.name == "nt" else b"\n")
        self.assertEqual(written[:3], [b"r", wanted, b"raw text"])
        child.exit_code.return_value = 0
        child.read.side_effect = None
        child.read.return_value = b""


class WechatScheduleTests(unittest.TestCase):
    def test_new_and_legacy_schedules_normalize(self):
        from config import normalize_wechat_schedule

        self.assertEqual(
            normalize_wechat_schedule({"schedule_mode": "interval", "interval_hours": 6}),
            {"schedule_mode": "interval", "interval_hours": 6, "fixed_times": []},
        )
        self.assertEqual(
            normalize_wechat_schedule({"schedule_mode": "fixed_times",
                                       "fixed_times": ["21:15", "08:30"]}),
            {"schedule_mode": "fixed_times", "interval_hours": 2,
             "fixed_times": ["08:30", "21:15"]},
        )
        self.assertEqual(
            normalize_wechat_schedule({"frequency": "two_hours"})["interval_hours"], 2,
        )
        self.assertEqual(
            normalize_wechat_schedule({"frequency": "morning_evening"})["fixed_times"],
            ["09:00", "21:00"],
        )
        self.assertEqual(
            normalize_wechat_schedule({"frequency": "custom", "custom_mode": "hours",
                                       "custom_hours": 6})["interval_hours"], 6,
        )
        self.assertEqual(
            normalize_wechat_schedule({"schedule_mode": "two_hours"})["interval_hours"], 2,
        )
        self.assertEqual(
            normalize_wechat_schedule({"schedule_mode": "fixed_times",
                                       "fixed_times": ["9:00"]})["fixed_times"],
            ["09:00"],
        )

    def test_scheduled_due_uses_custom_interval_and_fixed_times(self):
        import onboarding

        cfg = self._wechat_config({"enabled": True, "cli_path": sys.executable})
        settings = {"wechat": True, "wechat_schedule_mode": "interval",
                    "wechat_interval_hours": 6, "wechat_automation": False}
        with patch.object(onboarding, "wechat_config_path", return_value=cfg), \
                patch.object(onboarding, "settings", return_value=settings), \
                patch.object(onboarding, "collect_wechat") as collect, \
                patch.object(onboarding, "update_settings"):
            collect.return_value = Mock(code=1, summary={}, total_messages=0, errors_count=0,
                                        usable=False)
            self.assertIsNone(onboarding.run_scheduled_wechat(dt.datetime(2031, 5, 1, 5), None))
            self.assertEqual(onboarding.run_scheduled_wechat(dt.datetime(2031, 5, 1, 6), None), 1)
        settings = {**settings, "wechat_schedule_mode": "fixed_times",
                    "wechat_fixed_times": ["08:30", "21:15"]}
        with patch.object(onboarding, "wechat_config_path", return_value=cfg), \
                patch.object(onboarding, "settings", return_value=settings), \
                patch.object(onboarding, "collect_wechat") as collect, \
                patch.object(onboarding, "update_settings") as update:
            collect.return_value = Mock(code=1, summary={}, total_messages=0, errors_count=0,
                                        usable=True)
            self.assertIsNone(onboarding.run_scheduled_wechat(dt.datetime(2031, 5, 1, 8, 0), None))
            self.assertEqual(onboarding.run_scheduled_wechat(dt.datetime(2031, 5, 1, 8, 30), None), 1)
            self.assertEqual(update.call_args.kwargs["wechat_schedule_slot"], "2031-05-01 08:30")

    def _wechat_config(self, payload):
        directory = temp_directory()
        path = Path(directory.__enter__()) / "wechat.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(directory.__exit__, None, None, None)
        return path


class ActionGraphWidthTests(unittest.TestCase):
    def test_width_is_clamped_to_180_360_and_text_is_preserved(self):
        from action_graph import normalize_action_graph

        graph = normalize_action_graph({
            "version": 1,
            "nodes": [
                {"id": "n1", "text": "启动", "w": 120},
                {"id": "n2", "text": "这是一个很长的行动步骤标题" * 6, "w": 999},
            ],
            "edges": [],
        })
        self.assertEqual(graph["nodes"][0]["w"], 180)
        self.assertEqual(graph["nodes"][1]["w"], 360)
        self.assertEqual(graph["nodes"][1]["text"], "这是一个很长的行动步骤标题" * 6)


class LegacyAssistantStepTests(unittest.TestCase):
    """v2 keeps only four assistants (#32); old steps must still show who they were assigned to."""

    def test_removed_assistant_names_survive_normalization(self):
        from action_graph import normalize_action_graph

        graph = normalize_action_graph({
            "version": 1,
            "nodes": [
                {"id": "n1", "text": "让 Gemini 整理资料", "owner": "agent", "agents": ["Gemini"]},
                {"id": "n2", "text": "让 Codex 实现", "owner": "agent", "agents": ["codex"]},
                {"id": "n3", "text": "归我做", "owner": "human", "agents": ["Cursor"]},
                {"id": "n4", "text": "脏名字", "owner": "agent", "agents": ["  ", "bad\nname", "x" * 80]},
            ],
            "edges": [],
        })
        self.assertEqual(graph["nodes"][0]["agents"], ["Gemini"])  # 原文保留，不报错
        self.assertEqual(graph["nodes"][1]["agents"], ["Codex"])   # 目录内仍归一成规范名
        self.assertEqual(graph["nodes"][2]["agents"], [])          # 归人负责时不记助手
        self.assertEqual(graph["nodes"][3]["agents"], [])          # 空名、控制字符与超长名丢弃


if __name__ == "__main__":
    unittest.main()
