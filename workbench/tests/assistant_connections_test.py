"""Assistant connections (ADR 0039): install/update/remove the workbench MCP entry in fake assistant configs.

Every file here lives in a temporary directory that stands in for the user's home; the real assistant
configuration is never read or written (WORKBENCH_ASSISTANT_CONFIG_ROOT redirects every path).
"""
import json
import logging
import os
import sys
import tomllib
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WORKBENCH_MODE"] = "test"

import assistant_connections as connections  # noqa: E402
import standing_grants  # noqa: E402
import workbench_tool_client as tool_client  # noqa: E402

CODEX_TEXT = """# my codex settings
model = "gpt-test"

[mcp_servers.agent-workbench]
command = "node"
args = ["other.js"]

[mcp_servers.personal-workbench]
command = "C:/old/python.exe"
args = ["C:/old/workbench_mcp.py"]

[mcp_servers.personal-workbench.env]
WORKBENCH_PORT = "19065"

[mcp_servers.docs]
command = "docs-server"

[profiles.fast]
model = "mini"
"""
CLAUDE_DOC = {"numStartups": 7, "projects": {"X": {"allowedTools": []}},
              "mcpServers": {"other": {"type": "stdio", "command": "other", "args": [], "env": {}}}}
AGY_DOC = {"mcpServers": {"fs": {"command": "npx", "args": ["fs"]}}}
DSH_TEXT = "# user patches\n- insert:\n    - id: mine\n      name: '@x/y'\n      config: {}\n"


class ConnectionsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory())) / "home"
        self.root.mkdir()
        self.data = Path(stack.enter_context(temp_directory()))
        stack.enter_context(patch.dict(os.environ, {connections.ENV_ROOT: str(self.root)}))
        stack.enter_context(patch.object(standing_grants, "RUNTIME_DIR", self.data / "runtime"))
        self.standing = standing_grants.default_standing_grants()
        self.paths = {"claude": self.root / ".claude.json", "codex": self.root / ".codex" / "config.toml",
                      "antigravity": self.root / ".gemini" / "config" / "mcp_config.json",
                      "deepseek": self.root / ".dsh" / "cordis.patch.yml"}

    # ------------------------------------------------------------ fixtures

    def seed(self, *agents):
        for agent in agents or tuple(self.paths):
            path = self.paths[agent]
            path.parent.mkdir(parents=True, exist_ok=True)
            if agent == "claude":
                path.write_text(json.dumps(CLAUDE_DOC, indent=2), encoding="utf-8")
            elif agent == "codex":
                path.write_text(CODEX_TEXT, encoding="utf-8", newline="")
            elif agent == "antigravity":
                path.write_text(json.dumps(AGY_DOC, indent=2), encoding="utf-8")
            else:
                path.write_text(DSH_TEXT, encoding="utf-8")

    def row(self, agent):
        return next(item for item in connections.overview()["agents"] if item["id"] == agent)

    def installed_token(self, agent):
        return connections._token_of(connections._entry_of(agent, self.paths[agent].read_text(encoding="utf-8")))

    def backups(self, agent):
        path = self.paths[agent]
        return sorted(path.parent.glob(f"{path.name}.bak-workbench-*"))

    # ------------------------------------------------------------ status

    def test_unavailable_until_the_assistant_has_a_config_directory(self):
        self.assertEqual({item["state"] for item in connections.overview()["agents"]}, {"unavailable"})
        with self.assertRaises(connections.AssistantConnectionError):
            connections.perform("codex", "install")
        self.assertFalse(self.paths["codex"].exists())
        self.assertFalse(self.paths["codex"].parent.exists())  # never creates the assistant's directory

    def test_statuses(self):
        self.seed()
        for agent in self.paths:
            row = self.row(agent)
            self.assertEqual((row["state"], row["token"]["state"]), ("not_installed", "none"), agent)
            self.assertEqual(row["legacy"], agent == "codex")
        for agent in self.paths:
            result = connections.perform(agent, "install")
            self.assertTrue(result["handshake"]["ok"], (agent, result["handshake"]))
            self.assertEqual(self.row(agent)["state"], "current", agent)
            self.assertEqual(self.row(agent)["handshake"]["tool_count"], 10)
        for agent in self.paths:
            self.assertEqual(self.row(agent)["token"]["state"], "active")

    def test_outdated_when_tool_table_port_or_path_changes(self):
        self.seed("claude", "codex")
        for agent in ("claude", "codex"):
            connections.perform(agent, "install")
        with patch.object(connections, "tool_revision", return_value="newer-tools"):
            for agent in ("claude", "codex"):
                row = self.row(agent)
                self.assertEqual(row["state"], "outdated", agent)
                self.assertTrue(any("工具表已升级" in issue for issue in row["issues"]), row)
        with patch.object(connections, "PORT", 29999):
            self.assertTrue(any("端口" in issue for issue in self.row("claude")["issues"]))
        with patch.object(sys, "executable", str(self.root / "other-python.exe")):
            row = self.row("claude")
            self.assertEqual(row["state"], "outdated")
            self.assertTrue(any("路径" in issue for issue in row["issues"]), row)

    def test_broken_entries(self):
        self.seed("claude", "codex")
        connections.perform("claude", "install")
        connections.perform("codex", "install")
        # Python or the program is gone.
        text = self.paths["claude"].read_text(encoding="utf-8")
        doc = json.loads(text)
        doc["mcpServers"]["workbench_manual"]["command"] = str(self.root / "no-such-python.exe")
        self.paths["claude"].write_text(json.dumps(doc), encoding="utf-8")
        row = self.row("claude")
        self.assertEqual(row["state"], "broken")
        self.assertTrue(any("命令找不到" in issue for issue in row["issues"]), row)
        # The program exists but the handshake fails.
        bad = self.root / "bad_server.py"
        bad.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
        text = self.paths["codex"].read_text(encoding="utf-8")
        current = connections._entry_of("codex", text)
        text = text.replace(current["args"][0].replace("\\", "/"), str(bad)).replace(current["args"][0], str(bad))
        self.paths["codex"].write_text(text, encoding="utf-8", newline="")
        row = self.row("codex")
        self.assertEqual(row["state"], "broken")
        self.assertFalse(row["handshake"]["ok"])
        self.assertTrue(any("握手失败" in issue for issue in row["issues"]), row)

    def test_unparseable_config_is_reported_and_left_alone(self):
        self.seed("claude", "codex")
        self.paths["claude"].write_text("{not json", encoding="utf-8")
        self.paths["codex"].write_text("[broken\n", encoding="utf-8")
        for agent in ("claude", "codex"):
            before = self.paths[agent].read_bytes()
            self.assertEqual(self.row(agent)["state"], "broken")
            with self.assertRaises(connections.AssistantConnectionError):
                connections.perform(agent, "install")
            self.assertEqual(self.paths[agent].read_bytes(), before)
            self.assertEqual(self.backups(agent), [])
        self.assertEqual(self.standing.status("claude")["state"], "none")  # no token for a write that never happened

    # ------------------------------------------------------------ install, update, remove

    def test_install_writes_one_entry_and_keeps_everything_else(self):
        self.seed()
        result = connections.perform("codex", "install")
        self.assertTrue(result["changed"] and result["backup"])
        text = self.paths["codex"].read_text(encoding="utf-8")
        parsed = tomllib.loads(text)
        entry = parsed["mcp_servers"]["workbench_manual"]
        self.assertEqual(entry["command"], sys.executable)
        self.assertEqual(entry["env"][tool_client.ENV_SCOPES], "manual")
        self.assertEqual(entry["env"][tool_client.ENV_PORT], str(connections.PORT))
        token = entry["env"][tool_client.ENV_TOKEN]
        self.assertTrue(self.standing.is_active("codex", token))
        # Every other table is untouched, including the legacy and foreign ones.
        original = tomllib.loads(CODEX_TEXT)
        for key, value in original["mcp_servers"].items():
            self.assertEqual(parsed["mcp_servers"][key], value, key)
        self.assertEqual(parsed["profiles"], original["profiles"])
        self.assertTrue(text.startswith(CODEX_TEXT.rstrip()))

        connections.perform("claude", "install")
        claude = json.loads(self.paths["claude"].read_text(encoding="utf-8"))
        self.assertEqual(claude["numStartups"], 7)
        self.assertEqual(claude["projects"], CLAUDE_DOC["projects"])
        self.assertEqual(claude["mcpServers"]["other"], CLAUDE_DOC["mcpServers"]["other"])
        self.assertEqual(claude["mcpServers"]["workbench_manual"]["type"], "stdio")

        connections.perform("deepseek", "install")
        yaml_text = self.paths["deepseek"].read_text(encoding="utf-8")
        self.assertTrue(yaml_text.startswith(DSH_TEXT.rstrip()))
        self.assertIn(connections.DSH_BEGIN, yaml_text)
        self.assertIn("workbench-mcp-manual", yaml_text)
        self.assertNotIn("id: workbench-mcp\n", yaml_text)  # distinct from the per-dispatch id

    def test_crlf_line_endings_survive(self):
        self.seed()
        self.paths["codex"].write_bytes(CODEX_TEXT.replace("\n", "\r\n").encode("utf-8"))
        connections.perform("codex", "install")
        raw = self.paths["codex"].read_bytes()
        self.assertNotIn(b"\r\r", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

    def test_update_reuses_the_token_and_replaces_the_stale_entry(self):
        self.seed("claude", "codex", "antigravity", "deepseek")
        for agent in self.paths:
            connections.perform(agent, "install")
            first = self.installed_token(agent)
            created = self.standing.status(agent)["created_at"]
            with patch.object(connections, "tool_revision", return_value="newer-tools"):
                self.assertEqual(self.row(agent)["state"], "outdated")
                result = connections.perform(agent, "install")  # "update"
                self.assertTrue(result["changed"])
                self.assertEqual(self.row(agent)["state"], "current", agent)
                again = connections.perform(agent, "install")
                self.assertFalse(again["changed"], agent)  # nothing left to update
            self.assertEqual(self.installed_token(agent), first, agent)
            self.assertEqual(self.standing.status(agent)["created_at"], created)
            text = self.paths[agent].read_text(encoding="utf-8")
            self.assertEqual(text.count(first), 1, agent)  # replaced, not duplicated

    def test_regenerate_and_revoke(self):
        self.seed("claude")
        connections.perform("claude", "install")
        first = self.installed_token("claude")
        connections.perform("claude", "regenerate")
        second = self.installed_token("claude")
        self.assertNotEqual(first, second)
        self.assertFalse(self.standing.is_active("claude", first))
        self.assertTrue(self.standing.is_active("claude", second))
        connections.perform("claude", "revoke")
        self.assertEqual(self.standing.status("claude")["state"], "revoked")
        row = self.row("claude")
        self.assertEqual((row["state"], row["token"]["state"]), ("outdated", "revoked"))
        # A revoked token is never reused: the next install writes a fresh one.
        connections.perform("claude", "install")
        self.assertNotIn(self.installed_token("claude"), (first, second))
        self.assertEqual(self.row("claude")["state"], "current")

    def test_remove_deletes_only_our_entry_and_revokes_the_token(self):
        self.seed()
        for agent in self.paths:
            connections.perform(agent, "install")
        token = self.installed_token("codex")
        for agent in self.paths:
            result = connections.perform(agent, "remove")
            self.assertTrue(result["changed"])
            self.assertEqual(self.row(agent)["state"], "not_installed", agent)
            self.assertEqual(self.standing.status(agent)["state"], "revoked", agent)
        self.assertFalse(self.standing.is_active("codex", token))
        parsed = tomllib.loads(self.paths["codex"].read_text(encoding="utf-8"))
        original = tomllib.loads(CODEX_TEXT)
        self.assertEqual(parsed, original)  # back to exactly what the user had, legacy entry included
        self.assertEqual(json.loads(self.paths["claude"].read_text(encoding="utf-8")), CLAUDE_DOC)
        self.assertEqual(json.loads(self.paths["antigravity"].read_text(encoding="utf-8")), AGY_DOC)
        self.assertEqual(self.paths["deepseek"].read_text(encoding="utf-8").strip(), DSH_TEXT.strip())

    def test_remove_when_nothing_is_installed_changes_nothing(self):
        self.seed("claude")
        before = self.paths["claude"].read_bytes()
        result = connections.perform("claude", "remove")
        self.assertFalse(result["changed"])
        self.assertEqual(self.paths["claude"].read_bytes(), before)
        self.assertEqual(self.backups("claude"), [])

    def test_legacy_entry_is_removed_only_on_request_and_only_that_entry(self):
        self.seed("codex", "claude")
        doc = json.loads(self.paths["claude"].read_text(encoding="utf-8"))
        doc["mcpServers"]["personal-workbench"] = {"command": "old"}
        doc["mcpServers"]["agent-workbench"] = {"command": "other-project"}
        self.paths["claude"].write_text(json.dumps(doc), encoding="utf-8")
        connections.perform("codex", "install")
        connections.perform("claude", "install")
        self.assertTrue(self.row("codex")["legacy"] and self.row("claude")["legacy"])
        connections.perform("codex", "remove_legacy")
        connections.perform("claude", "remove_legacy")
        for agent in ("codex", "claude"):
            self.assertFalse(self.row(agent)["legacy"])
            self.assertEqual(self.row(agent)["state"], "current")
        codex = tomllib.loads(self.paths["codex"].read_text(encoding="utf-8"))["mcp_servers"]
        self.assertEqual(set(codex), {"agent-workbench", "docs", "workbench_manual"})
        claude = json.loads(self.paths["claude"].read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(set(claude), {"other", "agent-workbench", "workbench_manual"})

    def test_unsafe_layouts_are_refused_without_touching_the_file(self):
        self.seed("codex", "deepseek")
        inline = 'model = "x"\n[mcp_servers]\nworkbench_manual = { command = "x", args = [] }\n'
        self.paths["codex"].write_text(inline, encoding="utf-8", newline="")
        self.paths["deepseek"].write_text("key: value\n", encoding="utf-8")
        for agent in ("codex", "deepseek"):
            before = self.paths[agent].read_bytes()
            with self.assertRaises(connections.AssistantConnectionError):
                connections.perform(agent, "install")
            self.assertEqual(self.paths[agent].read_bytes(), before, agent)
        self.assertEqual(self.standing.status("codex")["state"], "none")

    # ------------------------------------------------------------ backups and plaintext

    def test_backups_exist_and_hold_no_plaintext_token(self):
        self.seed("claude")
        original = self.paths["claude"].read_text(encoding="utf-8")
        connections.perform("claude", "install")
        first_backup = self.backups("claude")
        self.assertEqual(len(first_backup), 1)
        self.assertEqual(first_backup[0].read_text(encoding="utf-8"), original)
        token = self.installed_token("claude")
        connections.perform("claude", "regenerate")  # the backup of this write contains the old token
        connections.perform("claude", "remove")
        for backup in self.backups("claude"):
            self.assertNotIn(standing_grants.TOKEN_PREFIX, backup.read_text(encoding="utf-8"))
        self.assertLessEqual(len(self.backups("claude")), connections.MAX_BACKUPS)

    def test_plaintext_is_only_in_the_config_file(self):
        self.seed()
        tokens = {}
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        errors = []
        for agent in self.paths:
            result = connections.perform(agent, "install")
            tokens[agent] = self.installed_token(agent)
            errors.append(json.dumps(result, ensure_ascii=False))
            errors.append(json.dumps(self.row(agent), ensure_ascii=False))
        errors.append(json.dumps(connections.overview(), ensure_ascii=False))
        for agent, token in tokens.items():
            self.assertTrue(token.startswith(standing_grants.TOKEN_PREFIX))
            for chunk in errors:
                self.assertNotIn(token, chunk)
            for record in records:
                self.assertNotIn(token, record.getMessage())
            stored = (self.data / "runtime" / "assistant-tokens.json").read_text(encoding="utf-8")
            self.assertNotIn(token, stored)
            # Only the agent's own config file holds it.
            for other, path in self.paths.items():
                self.assertEqual(token in path.read_text(encoding="utf-8"), other == agent, (agent, other))
        # An error message built from a corrupt file never echoes file content.
        self.paths["claude"].write_text('{"mcpServers": ' + tokens["claude"], encoding="utf-8")
        with self.assertRaises(connections.AssistantConnectionError) as caught:
            connections.perform("claude", "install")
        self.assertNotIn(tokens["claude"], str(caught.exception))

    def test_token_file_is_restricted_where_the_platform_allows(self):
        self.seed("claude")
        result = connections.perform("claude", "install")
        if os.name != "nt":
            self.assertEqual(self.paths["claude"].stat().st_mode & 0o777, 0o600)
        self.assertIn("restricted", result)

    # ------------------------------------------------------------ isolation

    def test_without_an_override_root_the_test_instance_touches_nothing(self):
        with patch.dict(os.environ):
            os.environ.pop(connections.ENV_ROOT)
            with patch.object(Path, "home", side_effect=AssertionError("the real home must not be consulted")):
                self.assertEqual(connections.overview()["enabled"], False)
                with self.assertRaises(connections.AssistantConnectionError) as caught:
                    connections.perform("codex", "install")
                self.assertEqual(caught.exception.status, 403)

    def test_per_dispatch_injection_is_unchanged(self):
        spec = tool_client.mcp_server_spec("pwg_" + "a" * 43, 19999, ["dispatch:read", "dispatch:write"])
        self.assertEqual(set(spec["env"]), {tool_client.ENV_PORT, tool_client.ENV_TOKEN, tool_client.ENV_SCOPES})
        import builtin_runner

        overrides = builtin_runner.codex_mcp_overrides(spec)
        self.assertTrue(all(item.startswith("mcp_servers.workbench.") or item == "-c" for item in overrides))
        patch_text = builtin_runner.dsh_mcp_patch(spec)
        self.assertIn('"workbench-mcp"', patch_text)
        self.assertNotIn(connections.DSH_ENTRY_ID, patch_text)
        self.assertNotEqual(json.loads(patch_text)[0]["insert"][0]["config"]["serverName"], connections.DSH_SERVER_NAME)


if __name__ == "__main__":
    unittest.main()
