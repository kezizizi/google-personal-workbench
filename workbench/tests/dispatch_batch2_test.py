"""Batch 2 dispatch adapter and MCP contract tests."""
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
import workbench_mcp as mcp
import onboarding
import server
from split_patch import patch_server, patch_server_multiple  # noqa: E402


class Batch2Tests(unittest.TestCase):
    def test_write_envelope_upload_is_best_effort(self):
        drive = adapters.drive_layout
        with patch.multiple(adapters.config, GOOGLE_ENABLED=True, DRIVE_ENABLED=True, TEST_MODE=False), \
             patch.object(drive.google_oauth, "available", return_value=True) as available, \
             patch.object(drive, "upload") as upload:
            upload.side_effect = lambda path, folder: self.assertEqual(path.read_text(encoding="utf-8"), "正文")
            path = adapters._write_envelope("DSP-DRIVE", "正文")
            available.assert_called_once_with("drive")
            upload.assert_called_once_with(path, "dispatch_logs")
            upload.side_effect = OSError("offline")
            with self.assertLogs(adapters.LOGGER, level="WARNING"):
                path = adapters._write_envelope("DSP-OFFLINE", "本地保留")
            self.assertEqual(path.read_text(encoding="utf-8"), "本地保留")
            upload.reset_mock()
            available.return_value = False
            self.assertTrue(adapters._write_envelope("DSP-UNLINKED", "正文").exists())
            upload.assert_not_called()
            available.return_value = True
            with patch.object(adapters, "is_local_only_dispatch", return_value=True):
                self.assertTrue(adapters._write_envelope("DSP-LOCAL", "正文", project_id="LOCAL-1").exists())
            upload.assert_not_called()

    def test_write_envelope_stays_local_when_drive_is_disabled_or_in_test_mode(self):
        drive = adapters.drive_layout
        for enabled, test_mode in ((False, False), (True, True)):
            with self.subTest(drive_enabled=enabled, test_mode=test_mode), \
                 patch.multiple(adapters.config, GOOGLE_ENABLED=True, DRIVE_ENABLED=enabled, TEST_MODE=test_mode), \
                 patch.object(drive.google_oauth, "available", return_value=True) as available, \
                 patch.object(drive, "upload") as upload:
                path = adapters._write_envelope("DSP-ISOLATED", "保留在本地")
                self.assertEqual(path.read_text(encoding="utf-8"), "保留在本地")
                available.assert_not_called()
                upload.assert_not_called()

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        self.projects = self.root / "projects.json"
        stack.enter_context(patch.multiple(
            adapters,
            DISPATCH_ENVELOPES_DIR=self.root / "envelopes",
            _IDEMPOTENCY_CACHE={},
        ))
        stack.enter_context(patch.multiple(
            dispatch_history, DISPATCH_LOGS_DIR=self.root / "history",
            sync_dispatch_logs_to_drive_async=Mock(),
        ))
        stack.enter_context(patch_server_multiple(
            PROJECTS_JSON=self.projects, PROJECTS_MD=self.root / "projects.md",
            get_gdrive_bin=Mock(return_value=None),
        ))
        stack.enter_context(patch.object(mcp, "PROJECTS_JSON", self.projects))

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

    def test_mcp_client_config(self):
        for frozen, compiled in ((False, False), (True, False), (False, True)):
            with patch.multiple(mcp, FROZEN=frozen, COMPILED=compiled, PORT=18880, DATA_DIR=self.root):
                config = mcp.mcp_client_config()["mcpServers"]["personal-workbench"]
            self.assertEqual(config["command"], sys.executable)
            self.assertEqual(config["args"], ["--mcp"] if frozen or compiled else [str(Path(mcp.__file__).resolve())])
            self.assertEqual(config["env"], {
                "WORKBENCH_PORT": "18880", "WORKBENCH_DATA_DIR": str(self.root),
            })

    @contextmanager
    def _mcp_service(self):
        with server.WorkbenchServer(("127.0.0.1", 0), server.WorkbenchHandler) as http:
            port = http.server_address[1]
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                with patch_server("PORT", port), patch.object(mcp, "PORT", port):
                    yield
            finally:
                http.shutdown()
                worker.join()

    def test_mcp_live_writeback(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
            "action_graph": {"nodes": [{"id": "N1", "text": "Inspect"}], "edges": []},
        }]}), encoding="utf-8")
        with self._mcp_service():
            for node_id, status, message in (
                ("N2", "done", "Unknown action node"),
                ("N1", [], "Invalid action node status"),
            ):
                with self.assertRaisesRegex(ValueError, message):
                    mcp._tool_patch_action_step({"project_id": "P1", "node_id": node_id, "status": status})
            self.assertTrue(mcp._tool_patch_action_step({
                "project_id": "P1", "node_id": "N1", "status": "done",
            })["ok"])
            result = mcp._tool_append_card_progress({"project_id": "P1", "progress": "Checked"})
            self.assertEqual(result["status"], "needs_verification")
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(card["action_graph"]["nodes"][0]["status"], "done")
        self.assertTrue(card["completed"][0].endswith("[Agent] Checked"))

    def test_mcp_rpc_card_tools(self):
        first = {"id": "N1", "text": "Inspect", "owner": "agent", "status": "todo", "blocker": ""}
        other = {
            "id": "N2", "text": "Review", "owner": "agent", "status": "todo", "blocker": "Waiting",
            "agents": [], "x": 284, "y": 28, "w": 216, "updated_at": "2026-12-01T09:00:00+08:00",
        }
        graph = {"version": 1, "nodes": [first, other], "edges": []}
        self.projects.write_text(json.dumps({"projects": [
            {"id": "P1", "name": "Card", "goal": "Private card goal", "status": "in_progress", "action_graph": graph},
            {"id": "P2", "name": "Closed", "status": "done"},
        ]}), encoding="utf-8")
        record = dispatch_history.record_dispatch_history({
            "project_id": "P1", "selected_node_ids": ["N1"], "final_prompt": "Inspect",
        }, sync_drive=False)

        def rpc(method, **params):
            response = mcp.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            self.assertEqual((response["jsonrpc"], response["id"]), ("2.0", 1))
            self.assertNotIn("error", response)
            result = response["result"]
            self.assertFalse(result.get("isError"), result)
            return result

        def call(name, **arguments):
            return json.loads(rpc("tools/call", name=name, arguments=arguments)["content"][0]["text"])

        self.assertEqual(rpc("initialize")["protocolVersion"], "2024-11-05")
        self.assertEqual({tool["name"] for tool in rpc("tools/list")["tools"]}, {
            "list_action_cards", "get_dispatch_context", "patch_action_step", "append_card_progress",
        })
        self.assertEqual([card["id"] for card in call("list_action_cards")["cards"]], ["P1"])
        context = call("get_dispatch_context", dispatch_id=record["id"])
        self.assertEqual(context["dispatch"], record)
        self.assertEqual(context["card"]["id"], "P1")
        self.assertEqual(context["card"]["next_actions"], ["Inspect"])
        self.assertNotIn("goal", context["card"])
        self.assertEqual([step["id"] for step in context["card"]["selected_steps"]], ["N1"])
        with self.assertRaisesRegex(ValueError, "outside the dispatch scope"):
            mcp._tool_patch_action_step({"project_id": "P1", "node_id": "N2", "dispatch_id": record["id"]})
        with self._mcp_service():
            self.assertTrue(call("patch_action_step", project_id="P1", node_id="N1",
                                 status="done", dispatch_id=record["id"])["ok"])
            progress = call("append_card_progress", project_id="P1", progress="Inspected", agent="Codex")
        self.assertEqual(progress["status"], "needs_verification")
        card = call("get_dispatch_context", dispatch_id=record["id"])["card"]
        self.assertEqual(card["status"], "needs_verification")
        self.assertTrue(card["completed"][0].endswith("[Codex] Inspected"))
        self.assertEqual(card["selected_steps"][0]["status"], "done")
        saved = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        nodes = {node["id"]: node for node in saved["action_graph"]["nodes"]}
        self.assertEqual(nodes["N1"]["status"], "done")
        self.assertEqual(nodes["N2"], other)


if __name__ == "__main__":
    unittest.main(verbosity=2)
