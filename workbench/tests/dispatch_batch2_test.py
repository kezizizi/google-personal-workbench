"""Batch 2 dispatch adapter tests."""
import json
import os
import sys
import threading
import unittest

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WORKBENCH_MODE"] = "test"

import dispatch_adapters as adapters
import dispatch_history
import onboarding
import server
from split_patch import patch_server, patch_server_multiple  # noqa: E402
import store_fixtures  # noqa: E402


class Batch2Tests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        stack.enter_context(patch.multiple(
            adapters,
            DISPATCH_ENVELOPES_DIR=self.root / "envelopes",
            _IDEMPOTENCY_CACHE={},
        ))
        stack.enter_context(patch.multiple(
            dispatch_history, DISPATCH_LOGS_DIR=self.root / "history",
        ))

    def test_probe_local_cli_agents(self):
        binary = str(self.root / "codex.exe")
        with patch.object(adapters.shutil, "which", side_effect=lambda name, *, path=None: binary if name == "codex" else None):
            result = adapters.probe_local_cli_agents()
        self.assertEqual(result["available"], ["Codex"])
        self.assertEqual(result["agents"]["Codex"]["path"], binary)
        self.assertEqual(result["agents"]["Claude"]["state"], "not_installed")
        # v2 catalog: every remaining assistant is local, so none is reported as a web assistant.
        self.assertEqual(set(adapters.ALLOWED_AGENTS) - set(adapters.LOCAL_AGENTS), set())
        self.assertEqual(set(result["agents"]), set(adapters.ALLOWED_AGENTS))

    def test_antigravity_structured_chat_uses_catalog_command_without_changing_generic_cli(self):
        binaries = {"antigravity": "C:/bin/antigravity.exe", "agy": "C:/bin/agy.exe"}
        with patch.object(adapters.shutil, "which", side_effect=lambda name, *, path=None: binaries.get(name)):
            self.assertEqual(adapters._resolve_cli_binary("Antigravity"),
                             ("antigravity", binaries["antigravity"]))
            self.assertEqual(adapters._resolve_cli_binary("Antigravity", structured=True),
                             ("agy", binaries["agy"]))

        with patch.object(adapters.shutil, "which", side_effect=lambda name, *, path=None: binaries.get(name)
                          if name == "antigravity" else None):
            result = adapters.probe_local_cli_agents()
        self.assertEqual(result["agents"]["Antigravity"]["state"], "available")
        self.assertEqual(result["agents"]["Antigravity"]["command"], "antigravity")
        self.assertEqual(result["agents"]["Antigravity"]["structured_chat_state"], "not_installed")

    def test_removed_channels_do_not_launch_or_record_a_dispatch(self):
        for channel in (None, "local_cli", "direct_chat", "deeplink"):
            with self.subTest(channel=channel), patch.object(adapters, "TEST_MODE", False):
                code, result = adapters.dispatch_unified({"channel": channel, "prompt": "Check fixture"})
                self.assertEqual(code, 400, result)
        self.assertFalse(adapters.DISPATCH_ENVELOPES_DIR.exists())
        self.assertEqual(dispatch_history.read_dispatch_history(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
