"""MCP 装配：只改目标助手配置里的 personal-workbench 一条服务器。"""
import json
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mcp_bindings
from mcp_bindings import SERVER_NAME, binding_status, set_binding, unsupported_agents

# 中性占位：显式登记在 privacy_scan_test 的夹具白名单里，不指向任何真实本机目录。
PAYLOAD = {
    "command": r"C:\Users\example\tools\python.exe",
    "args": ["-X", "utf8", r"C:\Users\example\workbench\workbench_mcp.py"],
    "env": {"WORKBENCH_DATA_DIR": r"C:\Users\example\.personal-workbench", "WORKBENCH_PORT": "19065"},
}


class TomlBindingTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())

    def write(self, text, name="config.toml"):
        path = self.root / name
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def test_install_appends_and_keeps_neighbouring_servers(self):
        path = self.write("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n\n[model_providers.custom]\nname = \"custom\"\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            row = set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
        text = path.read_text(encoding="utf-8")
        self.assertTrue(row["installed"])
        self.assertTrue(row["changed"])
        self.assertIn("[mcp_servers.zotero]", text)
        self.assertIn("[model_providers.custom]", text)
        self.assertIn(f"[mcp_servers.{SERVER_NAME}]", text)
        self.assertIn("startup_timeout_sec = 60", text)
        self.assertIn(f"[mcp_servers.{SERVER_NAME}.env]", text)
        self.assertIn("WORKBENCH_PORT = '19065'", text)

    def test_install_is_idempotent(self):
        path = self.write("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
            before = path.read_bytes()
            row = set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
        self.assertFalse(row["changed"])
        self.assertEqual(path.read_bytes(), before)

    def test_uninstall_removes_only_our_tables(self):
        original = ("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n\n"
                    f"[mcp_servers.{SERVER_NAME}]\ncommand = 'py'\n"
                    f"[mcp_servers.{SERVER_NAME}.env]\nWORKBENCH_PORT = '19065'\n\n"
                    "[model_providers.custom]\nname = \"custom\"\n")
        path = self.write(original)
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            row = set_binding("Codex", False, {"Codex": {"format": "toml", "path": path}})
        text = path.read_text(encoding="utf-8")
        self.assertFalse(row["installed"])
        self.assertNotIn(SERVER_NAME, text)
        self.assertIn("[mcp_servers.zotero]", text)
        self.assertIn("[model_providers.custom]", text)

    def test_crlf_is_preserved(self):
        path = self.write("[mcp_servers.zotero]\r\ncommand = 'zotero-mcp'\r\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
        raw = path.read_bytes().decode("utf-8")
        self.assertIn(f"[mcp_servers.{SERVER_NAME}]", raw)
        self.assertNotIn("\n", raw.replace("\r\n", ""))

    def test_install_backs_up_the_previous_file(self):
        path = self.write("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
        backups = list(self.root.glob("config.toml.bak-mcp-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("[mcp_servers.zotero]", backups[0].read_text(encoding="utf-8"))

    def test_backups_do_not_collide_within_one_second(self):
        path = self.write("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
            set_binding("Codex", False, {"Codex": {"format": "toml", "path": path}})
        backups = list(self.root.glob("config.toml.bak-mcp-*"))
        self.assertEqual(len(backups), 2)
        contents = sorted(backup.read_text(encoding="utf-8") for backup in backups)
        self.assertTrue(any(SERVER_NAME not in text for text in contents))
        self.assertTrue(any(SERVER_NAME in text for text in contents))

    def test_backups_are_pruned_to_the_cap(self):
        path = self.write("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            for _ in range(mcp_bindings.MAX_BACKUPS + 2):
                set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
                set_binding("Codex", False, {"Codex": {"format": "toml", "path": path}})
        self.assertEqual(len(list(self.root.glob("config.toml.bak-mcp-*"))), mcp_bindings.MAX_BACKUPS)


class JsonBindingTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())

    def test_install_creates_file_and_keeps_other_keys(self):
        path = self.root / "settings.json"
        path.write_text(json.dumps({"model": "x", "hooks": {"a": 1}}), encoding="utf-8")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            row = set_binding("Claude", True, {"Claude": {"format": "json", "path": path}})
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(row["installed"])
        self.assertEqual(doc["model"], "x")
        self.assertEqual(doc["hooks"], {"a": 1})
        self.assertEqual(doc["mcpServers"][SERVER_NAME]["command"], PAYLOAD["command"])

    def test_install_creates_missing_file_inside_existing_directory(self):
        path = self.root / "mcp.json"
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            row = set_binding("Claude", True, {"Claude": {"format": "json", "path": path}})
        self.assertTrue(path.is_file())
        self.assertTrue(row["installed"])

    def test_uninstall_drops_empty_map(self):
        path = self.root / "settings.json"
        path.write_text(json.dumps({"mcpServers": {SERVER_NAME: PAYLOAD}, "model": "x"}), encoding="utf-8")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            set_binding("Claude", False, {"Claude": {"format": "json", "path": path}})
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("mcpServers", doc)
        self.assertEqual(doc["model"], "x")

    def test_broken_json_is_reported_not_overwritten(self):
        path = self.root / "settings.json"
        path.write_text("{oops", encoding="utf-8")
        with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
            with self.assertRaises(ValueError):
                set_binding("Claude", True, {"Claude": {"format": "json", "path": path}})
        self.assertEqual(path.read_text(encoding="utf-8"), "{oops")


class AgentSelectionTests(unittest.TestCase):
    def test_unknown_agent_is_rejected_with_the_supported_list(self):
        with self.assertRaises(ValueError) as caught:
            set_binding("ChatGPT", True, {"Codex": {"format": "toml", "path": Path("nope.toml")}})
        self.assertIn("不支持装配 MCP", str(caught.exception))

    def test_alias_resolves_to_catalog_name(self):
        with ExitStack() as stack:
            root = stack.enter_context(temp_directory())
            path = root / "config.toml"
            path.write_text("", encoding="utf-8")
            with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
                row = set_binding("Codex CLI", True, {"Codex": {"format": "toml", "path": path}})
        self.assertEqual(row["agent"], "Codex")

    def test_missing_config_directory_is_reported(self):
        with ExitStack() as stack:
            root = stack.enter_context(temp_directory())
            with self.assertRaises(ValueError) as caught:
                set_binding("Claude", True, {"Claude": {"format": "json", "path": root / "missing" / "mcp.json"}})
        self.assertIn("配置目录", str(caught.exception))

    def test_status_reports_availability_and_install_state(self):
        with ExitStack() as stack:
            root = stack.enter_context(temp_directory())
            toml = root / "config.toml"
            toml.write_text(f"[mcp_servers.{SERVER_NAME}]\ncommand = 'py'\n", encoding="utf-8")
            with patch.object(mcp_bindings, "_config_targets", return_value={
                "Codex": {"format": "toml", "path": toml},
                "Claude": {"format": "json", "path": root / "missing" / "mcp.json"},
            }):
                rows = {row["agent"]: row for row in binding_status()}
        self.assertTrue(rows["Codex"]["installed"])
        self.assertTrue(rows["Codex"]["available"])
        self.assertFalse(rows["Claude"]["available"])
        self.assertIn("配置目录", rows["Claude"]["note"])

    def test_home_directory_is_not_evidence_of_installation(self):
        # Claude 的配置文件直接躺在用户主目录下，home 永远存在，不能算"已安装"。
        missing = Path.home() / ".workbench-binding-does-not-exist.json"
        with patch.object(mcp_bindings, "_config_targets", return_value={
            "Claude": {"format": "json", "path": missing},
        }):
            rows = {row["agent"]: row for row in binding_status()}
        self.assertFalse(rows["Claude"]["available"])
        self.assertIn("配置目录", rows["Claude"]["note"])

    def test_unsupported_agents_lists_local_assistants_without_a_binding(self):
        with patch.object(mcp_bindings, "_config_targets", return_value={
            "Codex": {"format": "toml", "path": Path("nope.toml")},
        }):
            names = unsupported_agents()
        self.assertNotIn("Codex", names)
        self.assertIn("Antigravity", names)
        self.assertIn("DeepSeek", names)
        self.assertNotIn("ChatGPT", names)
        self.assertNotIn("Muse", names)

    def test_server_payload_matches_the_mcp_client_config(self):
        payload = mcp_bindings.server_payload()
        self.assertTrue(payload["command"])
        self.assertIsInstance(payload["args"], list)


class TomlParsesTests(unittest.TestCase):
    """Codex 用真正的 TOML 解析器读配置，写出来的块必须能被解析。"""

    def test_generated_toml_parses_into_mcp_servers(self):
        try:
            import tomllib
        except ModuleNotFoundError:  # Python 3.10 没有 tomllib
            self.skipTest("tomllib 需要 Python 3.11+")
        with ExitStack() as stack:
            root = stack.enter_context(temp_directory())
            path = root / "config.toml"
            path.write_text("[mcp_servers.zotero]\ncommand = 'zotero-mcp'\n", encoding="utf-8")
            with patch.object(mcp_bindings, "server_payload", return_value=PAYLOAD):
                set_binding("Codex", True, {"Codex": {"format": "toml", "path": path}})
            text = path.read_bytes().decode("utf-8")
        doc = tomllib.loads(text)
        entry = doc["mcp_servers"][SERVER_NAME]
        self.assertEqual(entry["command"], PAYLOAD["command"])
        self.assertEqual(entry["args"], PAYLOAD["args"])
        self.assertEqual(entry["env"], PAYLOAD["env"])
        self.assertEqual(entry["startup_timeout_sec"], 60)
        self.assertEqual(doc["mcp_servers"]["zotero"]["command"], "zotero-mcp")


class PromptTests(unittest.TestCase):
    def test_prompt_carries_local_paths_and_tool_names(self):
        prompt = mcp_bindings.agent_prompt()
        payload = mcp_bindings.server_payload()
        self.assertIn(payload["command"], prompt)
        for arg in payload["args"]:
            self.assertIn(arg, prompt)
        for value in payload["env"].values():
            self.assertIn(value, prompt)
        for tool in ("list_action_cards", "get_dispatch_context", "patch_action_step", "append_card_progress"):
            self.assertIn(tool, prompt)
        self.assertIn("personal-workbench", prompt)
        self.assertIn("ACTIVE_PROJECTS.json", prompt)

    def test_prompt_targets_any_agent_not_only_dsh(self):
        prompt = mcp_bindings.agent_prompt()
        self.assertIn("按你是谁这样加", prompt)
        for agent in ("Codex", "Claude", "Antigravity", "DeepSeek"):
            self.assertIn(agent, prompt)
        self.assertNotIn("给当前这个 DSH 会话", prompt)
        self.assertIn("install_bundle", prompt)

    def test_prompt_uses_one_server_name_everywhere(self):
        prompt = mcp_bindings.agent_prompt()
        self.assertIn("serverName: personal-workbench", prompt)
        self.assertNotIn("serverName: workbench", prompt)
        self.assertIn(SERVER_NAME, prompt)

    def test_prompt_lists_the_real_config_paths(self):
        prompt = mcp_bindings.agent_prompt()
        for target in mcp_bindings._config_targets().values():
            self.assertIn(str(target["path"]), prompt)

    def test_prompt_has_no_unexpanded_placeholders(self):
        prompt = mcp_bindings.agent_prompt()
        for token in ("{command}", "{args}", "{env_lines}", "{env_inline}", "{reference}", "{PROJECTS_JSON}"):
            self.assertNotIn(token, prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
