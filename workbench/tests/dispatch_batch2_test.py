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
        store_fixtures.seed(projects={"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
            "action_graph": {"nodes": [{"id": "N1", "text": "Inspect"}], "edges": []},
        }]})
        with self._mcp_service():
            for node_id, status, message in (
                ("N2", "done", "Unknown action node"),
                ("N1", [], "步骤状态无效"),
            ):
                with self.assertRaisesRegex(ValueError, message):
                    mcp._tool_patch_action_step({"project_id": "P1", "node_id": node_id, "status": status})
            reported = mcp._tool_patch_action_step({"project_id": "P1", "node_id": "N1", "status": "done"})
            self.assertTrue(reported["ok"] and reported["pending_verification"] and reported["verification_id"])
            result = mcp._tool_append_card_progress({"project_id": "P1", "progress": "Checked", "agent": "Codex"})
            self.assertTrue(result["pending_verification"])
        # 回写只登记待核验，卡片本身不变，直到用户确认
        card = store_fixtures.cards()[0]
        self.assertEqual(card["status"], "in_progress")
        self.assertNotIn("done", [node.get("status") for node in card["action_graph"]["nodes"]])
        self.assertFalse(card.get("completed"))
        store = store_fixtures.default_store()
        self.assertEqual(len(store.list_verifications(state="pending")), 2)
        for row in store.list_verifications(state="pending"):
            store.confirm_verification(row["id"], row["revision"])
        card = store_fixtures.cards()[0]
        self.assertEqual(card["action_graph"]["nodes"][0]["status"], "done")
        self.assertTrue(card["completed"][0].endswith("[Codex] Checked"))

    def test_mcp_rpc_card_tools(self):
        first = {"id": "N1", "text": "Inspect", "owner": "agent", "status": "todo", "blocker": ""}
        other = {
            "id": "N2", "text": "Review", "owner": "agent", "status": "todo", "blocker": "Waiting",
            "agents": [], "x": 284, "y": 28, "w": 216, "updated_at": "2026-12-01T09:00:00+08:00",
        }
        graph = {"version": 1, "nodes": [first, other], "edges": []}
        store_fixtures.seed(projects={"projects": [
            {"id": "P1", "name": "Card", "goal": "Private card goal", "status": "in_progress", "action_graph": graph},
            {"id": "P2", "name": "Closed", "status": "done"},
        ]})
        record = dispatch_history.record_dispatch_history({
            "project_id": "P1", "selected_node_ids": ["N1"], "final_prompt": "Inspect",
        })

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
            step = call("patch_action_step", project_id="P1", node_id="N1", status="done", dispatch_id=record["id"])
            progress = call("append_card_progress", project_id="P1", progress="Inspected", agent="Codex",
                            dispatch_id=record["id"], session_id="sess-1")
        self.assertTrue(step["pending_verification"] and progress["pending_verification"])
        context = call("get_dispatch_context", dispatch_id=record["id"])
        self.assertEqual(context["card"]["status"], "in_progress")  # 回写不直接改卡
        self.assertEqual(context["card"]["selected_steps"][0]["status"], "todo")
        self.assertEqual({row["state"] for row in context["verifications"]}, {"pending"})
        by_summary = {row["summary"]: row for row in context["verifications"]}
        self.assertEqual(by_summary["Inspected"]["session_id"], "sess-1")
        # 退回的原因助手读得到
        store = store_fixtures.default_store()
        store.return_verification(by_summary["Inspected"]["id"], by_summary["Inspected"]["revision"], "证据不足")
        returned = call("get_dispatch_context", dispatch_id=record["id"])["verifications"]
        self.assertIn(("returned", "证据不足"), {(row["state"], row["return_reason"]) for row in returned})
        step_row = next(row for row in returned if row["state"] == "pending")
        store.confirm_verification(step_row["id"], step_row["revision"])
        saved = store_fixtures.cards()[0]
        nodes = {node["id"]: node for node in saved["action_graph"]["nodes"]}
        self.assertEqual(nodes["N1"]["status"], "done")
        self.assertEqual(nodes["N2"], other)


if __name__ == "__main__":
    unittest.main(verbosity=2)
