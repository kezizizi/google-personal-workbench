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

    def command(self, agent, read_only=False):
        return structured_chat_command(agent, agent.lower(), None, [], read_only=read_only,
                                       session_dir=self.root)

    def test_headless_sessions_reach_every_tool(self):
        self.assertIn("--dangerously-skip-permissions", self.command("Antigravity"))
        codex = self.command("Codex")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", codex)
        self.assertNotIn('sandbox_mode="read-only"', " ".join(codex))
        self.assertNotIn("--patch", self.command("DeepSeek"))

    def test_plan_first_keeps_an_agent_side_read_only_gate(self):
        agy = self.command("Antigravity", read_only=True)
        self.assertIn("--dangerously-skip-permissions", agy)
        self.assertEqual("plan", agy[agy.index("--mode") + 1])
        self.assertIn("--sandbox", agy)
        self.assertIn('sandbox_mode="read-only"', " ".join(self.command("Codex", read_only=True)))
        self.assertIn("--patch", self.command("DeepSeek", read_only=True))
        self.assertTrue((self.root / "read-only.yml").is_file())


if __name__ == "__main__":
    unittest.main()