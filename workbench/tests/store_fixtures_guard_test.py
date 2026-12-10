"""Fixture helpers that empty the default Store refuse to run outside an isolated test Data Dir."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import store_fixtures  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

TESTS = Path(__file__).resolve().parent


class FixtureGuardTest(unittest.TestCase):
    def test_refuses_outside_test_mode(self):
        with self.assertRaisesRegex(RuntimeError, "测试模式"):
            store_fixtures.require_isolated(test_mode=False, data_dir=TESTS)

    def test_refuses_the_real_data_dir_and_anything_inside_it(self):
        real = store_fixtures.real_data_dir()
        for target in (real, real / "02_inbox" / "wechat"):
            with self.assertRaisesRegex(RuntimeError, "真实数据目录"):
                store_fixtures.require_isolated(test_mode=True, data_dir=target)

    def test_allows_an_isolated_test_dir(self):
        store_fixtures.require_isolated(test_mode=True, data_dir=TESTS)

    def test_reset_seed_and_default_store_refuse_in_production_mode(self):
        # A throwaway Data Dir keeps this subprocess away from real data even if the guard were broken.
        for call in ("store_fixtures.reset()", "store_fixtures.seed(projects={'projects': []})",
                     "store_fixtures.default_store()"):
            with temp_directory() as scratch:
                env = {**{k: v for k, v in os.environ.items() if not k.startswith("WORKBENCH_")},
                       "WORKBENCH_MODE": "production", "WORKBENCH_DATA_DIR": str(Path(scratch) / "data"),
                       "PYTHONUTF8": "1"}
                code = f"import sys; sys.path.insert(0, r'{TESTS}'); import store_fixtures; {call}"
                result = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True,
                                        encoding="utf-8")
            self.assertNotEqual(result.returncode, 0, call)
            self.assertIn("RuntimeError", result.stderr, call)
            self.assertIn("测试模式", result.stderr, call)


if __name__ == "__main__":
    unittest.main()
