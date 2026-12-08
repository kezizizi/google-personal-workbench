"""Compatibility contract for one-time migration from legacy in-place data."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config import load_config, load_memory, save_config
from config_migration import migrate_legacy


class LegacyMigrationCompatibility(unittest.TestCase):
    def test_dry_run_then_idempotent_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old, new = root / "legacy", root / "data"
            (old / "01_state").mkdir(parents=True)
            (old / "01_state" / "ACTIVE_PROJECTS.json").write_text('{"projects":[]}', encoding="utf-8")
            preview = migrate_legacy(new, old, dry_run=True)
            self.assertTrue(preview["actions"])
            self.assertFalse(new.exists())
            self.assertTrue(migrate_legacy(new, old)["changed"])
            self.assertEqual(migrate_legacy(new, old)["actions"], [])

    def test_first_run_defaults_still_import_the_legacy_profile(self):
        """A running instance already wrote default templates before migrating.

        The kernel creates ``wechat.json`` / ``tools.json`` / ``memory.md`` at
        startup and the user may have toggled ``google.enabled`` / ``drive``
        before opening the migration panel. Those defaults must not make the
        legacy profile un-importable.
        """
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy, data = root / "legacy", root / "data"
            load_config(data, "wechat.json")
            load_config(data, "tools.json")
            load_config(data, "google.json")
            load_memory(data)
            google = load_config(data, "google.json")
            google["enabled"] = True
            google["drive"]["enabled"] = True
            save_config(data, "google.json", google)
            (data / "config" / "onboarding.json").write_text(json.dumps({
                "brief_mode": "daily", "step": 1,
                "brief_attempt_date": "2026-12-03", "brief_attempt_at": 123.0,
            }), encoding="utf-8")

            (legacy / "scripts").mkdir(parents=True)
            cli = legacy / "wechat-cli.exe"
            cli.write_text("", encoding="utf-8")
            (legacy / "scripts" / "wechat_config.json").write_text(json.dumps({
                "wechat_cli": str(cli),
                "isolated_sessions": [{"chat": "示例仅归档会话", "subfolder": "fixture"}],
                "attachments": {"enabled": True, "max_size_mb": 2.0,
                                "max_preview_chars": 4000},
                "drive_folders": {"wechat_inbox": "folder-wechat",
                                  "attachments_inbox": "folder-att"},
                "dynamic_groups": {"exclude_group_keywords": ["外卖"]},
            }, ensure_ascii=False), encoding="utf-8")
            (legacy / "config").mkdir(parents=True)
            (legacy / "config" / "google_config.json").write_text(json.dumps({
                "calendars": [{"id": "cal-1", "name": "工作", "color": "#2563EB"}],
                "task_lists": {"我的任务": "list-1"},
                "source_category_map": {"工作": "work"},
                "drive_ids": {"workbench_root": "drive-root"},
                "tools": {"gtasks_cli": "C:/gtasks.py"}, "skills_dir": "",
            }, ensure_ascii=False), encoding="utf-8")
            (legacy / "01_state" / "preferences").mkdir(parents=True)
            (legacy / "01_state" / "preferences" / "settings.json").write_text(json.dumps({
                "builtin_provider": "OpenAI 兼容",
                "builtin_model": "deepseek-v4.1-flash-1017",
                "custom_api": "https://open.bohrium.com/openapi/model-gateway/v1",
                "provider": "OpenAI 兼容", "step": 2, "tools": ["DeepSeek"],
                "brief_attempt_date": "2020-01-01",
            }, ensure_ascii=False), encoding="utf-8")
            (legacy / "01_state" / "preferences" / "credentials.dpapi.json").write_text(json.dumps({
                "Gemini": "sealed-gemini", "OpenAI 兼容": "sealed-openai",
            }, ensure_ascii=False), encoding="utf-8")
            (legacy / "00_profile").mkdir(parents=True)
            (legacy / "00_profile" / "MEMORY.md").write_text("# 旧档案\n记住这件事。\n", encoding="utf-8")

            report = migrate_legacy(data, legacy)
            self.assertEqual(report["failures"], [])
            self.assertTrue(report["changed"])
            self.assertGreaterEqual(report["applied"], 4)

            wechat = load_config(data, "wechat.json")
            self.assertEqual(Path(wechat["cli_path"]), cli.resolve())
            self.assertEqual(wechat["sessions"], [])
            self.assertEqual(wechat["isolated_sessions"], [
                {"chat": "示例仅归档会话", "subfolder": "_archive_only"},
            ])
            self.assertEqual(wechat["attachments"], {"enabled": True})
            self.assertEqual(wechat["drive_folders"],
                             {"wechat_inbox": "folder-wechat", "attachments_inbox": "folder-att"})
            self.assertTrue(wechat["enabled"])

            vault = json.loads(
                (data / "config" / "credentials.dpapi.json").read_text(encoding="utf-8"))
            self.assertEqual(vault["Gemini"], "sealed-gemini")
            self.assertEqual(vault["OpenAI 兼容"], "sealed-openai")

            onboarding = json.loads(
                (data / "config" / "onboarding.json").read_text(encoding="utf-8"))
            self.assertEqual(onboarding["builtin_provider"], "OpenAI 兼容")
            self.assertEqual(onboarding["builtin_model"], "deepseek-v4.1-flash-1017")
            self.assertEqual(onboarding["custom_api"], "https://open.bohrium.com/openapi/model-gateway/v1")
            self.assertEqual(onboarding["step"], 1)
            self.assertEqual(onboarding["brief_attempt_date"], "2026-12-03")
            self.assertEqual(onboarding["tools"], ["DeepSeek"])

            google = load_config(data, "google.json")
            self.assertTrue(google["enabled"])
            self.assertTrue(google["drive"]["enabled"])
            self.assertEqual([row["id"] for row in google["calendars"]], ["cal-1"])
            self.assertEqual(google["task_lists"], {"我的任务": "list-1"})
            self.assertEqual(google["drive_ids"], {"workbench_root": "drive-root"})
            self.assertEqual(google["source_category_map"], {"工作": "work"})
            self.assertEqual(google["tools"], {"gtasks_cli": "C:/gtasks.py"})

            self.assertEqual(
                (data / "config" / "memory.md").read_text(encoding="utf-8"),
                "# 旧档案\n记住这件事。\n")

            # A second run must find nothing left to write.
            again = migrate_legacy(data, legacy)
            self.assertEqual(again["actions"], [])
            self.assertEqual(again["applied"], 0)
            self.assertFalse(again["changed"])

    def test_legacy_profile_selectors_do_not_change_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, WORKBENCH_DATA_DIR=str(Path(temp) / "data"),
                       WORKBENCH_MODE="test", WORKBENCH_PORT="18891",
                       WORKBENCH_PROFILE="private", WORKBENCH_PRIVATE="1")
            env["PYTHONPATH"] = str(ROOT)
            result = subprocess.run(
                [sys.executable, "-c", "import config; assert config.RUNTIME_PROFILE == 'public'; "
                 "assert config.DATA_DIR.name == '18891'; print('PUBLIC_MIGRATION_COMPAT_OK')"],
                cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PUBLIC_MIGRATION_COMPAT_OK", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
