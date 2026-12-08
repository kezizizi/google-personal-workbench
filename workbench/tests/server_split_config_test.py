"""Runtime config refreshes must reach every module split out of server.py."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server  # noqa: E402,F401
import config  # noqa: E402
from split_patch import split_modules  # noqa: E402
import google_drive_cards  # noqa: E402
import google_sync  # noqa: E402
import storage  # noqa: E402

STALE = object()


class SplitConfigRefresh(unittest.TestCase):
    def stale_bindings(self, names):
        stack = []
        for module in (*split_modules(), google_drive_cards, google_sync, storage):
            for name in names:
                if name in vars(module):
                    patcher = patch.object(module, name, STALE)
                    patcher.start()
                    stack.append(patcher)
                    self.addCleanup(patcher.stop)
        self.assertTrue(stack)

    def assert_refreshed(self, names):
        for module in (*split_modules(), google_drive_cards, google_sync, storage):
            for name in names:
                if name in vars(module):
                    self.assertIs(vars(module)[name], getattr(config, name), f"{module.__name__}.{name}")

    def test_reload_runtime_configs_refreshes_split_modules(self):
        names = ("GOOGLE_ENABLED", "DRIVE_ENABLED", "DRIVE_ROOT_NAME", "CALENDARS", "SOURCE_CATEGORY_MAP", "TASK_LISTS")
        self.stale_bindings(names)
        config.reload_runtime_configs()
        self.assert_refreshed(names)

    def test_update_google_flags_refreshes_split_modules(self):
        self.stale_bindings(("GOOGLE_ENABLED", "DRIVE_ENABLED"))
        with patch.object(config, "save_config", lambda _root, _name, doc: doc):
            config.update_google_flags()
        self.assert_refreshed(("GOOGLE_ENABLED", "DRIVE_ENABLED"))


if __name__ == "__main__":
    unittest.main()
