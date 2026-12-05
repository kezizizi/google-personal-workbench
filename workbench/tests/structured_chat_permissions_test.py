"""Workbench-launched headless sessions must reach every assistant tool."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dispatch_adapters import structured_chat_command


class StructuredChatPermissionsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def command(self, agent, plan_mode=False):
        return structured_chat_command(agent, agent.lower(), None, [], plan_mode=plan_mode,
                                       session_dir=self.root)

    def test_headless_sessions_reach_every_tool(self):
        self.assertIn("--dangerously-skip-permissions", self.command("Antigravity"))
        codex = self.command("Codex")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", codex)
        self.assertNotIn("-c", codex)
        deepseek = self.command("DeepSeek")
        self.assertIn("--patch", deepseek)
        self.assertIn("danger-full-access",
                      (self.root / "full-access.yml").read_text(encoding="utf-8"))

    def test_single_assistant_plan_first_keeps_its_read_only_gate(self):
        agy = self.command("Antigravity", plan_mode=True)
        self.assertIn("--dangerously-skip-permissions", agy)
        self.assertEqual("plan", agy[agy.index("--mode") + 1])
        self.assertIn("--sandbox", agy)
        codex = self.command("Codex", plan_mode=True)
        self.assertEqual('sandbox_mode="read-only"', codex[codex.index("-c") + 1])
        deepseek = self.command("DeepSeek", plan_mode=True)
        patch = Path(deepseek[deepseek.index("--patch") + 1])
        self.assertIn("mode: read-only", patch.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()