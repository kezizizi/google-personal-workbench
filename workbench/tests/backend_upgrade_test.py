"""Backend contracts for model/effort options and schedule."""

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
