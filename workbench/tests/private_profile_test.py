"""Compatibility contract for one-time migration from legacy in-place data."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config_kernel import migrate_legacy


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
