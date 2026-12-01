"""Batch 2 dispatch adapter and MCP contract tests."""
import json
import os
import sys
import tempfile
from urllib.error import URLError
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WORKBENCH_MODE"] = "test"

import dispatch_adapters as adapters
import dispatch_history
import workbench_mcp as mcp
import onboarding
import orca_service
import server


class Batch2Tests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.projects = self.root / "projects.json"
        stack.enter_context(patch.multiple(
            adapters, PROJECTS_JSON=self.projects,
            DISPATCH_RUNS_DIR=self.root / "runs",
            DISPATCH_ENVELOPES_DIR=self.root / "envelopes",
            _IDEMPOTENCY_CACHE={},
        ))
        stack.enter_context(patch.multiple(
            dispatch_history, DISPATCH_LOGS_DIR=self.root / "history",
            sync_dispatch_logs_to_drive_async=Mock(),
        ))
        stack.enter_context(patch.multiple(
            server, PROJECTS_JSON=self.projects, PROJECTS_MD=self.root / "projects.md",
            sync_projects_to_drive_async=Mock(), get_gdrive_bin=Mock(return_value=None),
        ))
        stack.enter_context(patch.multiple(
            mcp, PROJECTS_JSON=self.projects, PROJECTS_MD=self.root / "projects.md",
        ))

    def test_probe_local_cli_agents(self):
        binary = str(self.root / "codex.exe")
        with patch.object(adapters.shutil, "which", side_effect=lambda name: binary if name == "codex" else None):
            result = adapters.probe_local_cli_agents()
        self.assertEqual(result["available"], ["Codex"])
        self.assertEqual(result["agents"]["Codex"]["path"], binary)
        self.assertEqual(result["agents"]["Claude"]["state"], "not_installed")
        unsupported = set(adapters.ALLOWED_AGENTS) - set(adapters.LOCAL_AGENTS)
        self.assertTrue(unsupported)
        for name in unsupported:
            self.assertEqual(result["agents"][name]["state"], "unsupported")

    def test_cli_dispatch_status_and_receipt(self):
        body = {"project_id": "P1", "agents": ["Codex"], "workspace_dir": str(self.root), "prompt": "Check the card"}
        receipt = "- 本次进展：完成核查\n- 下一步：复核\n- 卡点：暂无\n- 产出正文：核查记录"
        release = threading.Event()
        worker = threading.Thread
        workers = []

        def start_worker(*args, **kwargs):
            thread = worker(*args, **kwargs)
            workers.append(thread)
            return thread

        def communicate(*, input, timeout):
            if not release.wait(5):
                raise TimeoutError("Test did not release the mocked process")
            return receipt, ""

        proc = Mock(returncode=0)
        proc.communicate.side_effect = communicate
        with patch.object(adapters, "TEST_MODE", False), \
                patch.object(adapters.shutil, "which", return_value="synthetic-codex"), \
                patch.object(adapters.subprocess, "Popen", return_value=proc) as popen, \
                patch.object(adapters.threading, "Thread", side_effect=start_worker):
            try:
                status, result = adapters.send_local_cli_dispatch(body)
                self.assertEqual(status, 202, result)
                dispatch_id = result["dispatch_id"]
                self.assertEqual(Path(result["envelope_path"]).read_text(encoding="utf-8"), body["prompt"])
                code, running = adapters.read_dispatch_status("P1", dispatch_id)
                self.assertEqual((code, running["state"]), (200, "running"))
            finally:
                release.set()
                for thread in workers:
                    thread.join(timeout=6)
                    self.assertFalse(thread.is_alive())
            popen.assert_called_once()
            proc.communicate.assert_called_once_with(input=body["prompt"], timeout=300)
        code, done = adapters.read_dispatch_status("P1", dispatch_id)
        self.assertEqual((code, done["state"], done["exit_code"]), (200, "done", 0))
        self.assertEqual(done["parsed_receipt"], {
            "progress": "完成核查", "next_action": "复核", "blocker": "暂无", "output_body": "核查记录",
        })

    def test_test_mode_blocks_cli_dispatch(self):
        with patch.object(adapters, "TEST_MODE", True), patch.object(adapters.subprocess, "Popen") as popen:
            self.assertEqual(adapters.send_local_cli_dispatch({"prompt": "Check the card"})[0], 403)
            popen.assert_not_called()
        self.assertFalse(adapters.DISPATCH_ENVELOPES_DIR.exists())

    def test_unified_deeplink_and_client_key(self):
        for lead, scheme in (("Cursor", "cursor"), ("Codex", "vscode")):
            with self.subTest(lead=lead):
                body = {
                    "channel": "deeplink", "client_key": lead, "lead_agent": lead,
                    "workspace_dir": str(self.root), "prompt": "Inspect workspace",
                }
                code, first = adapters.dispatch_unified(body)
                self.assertEqual(code, 200, first)
                self.assertEqual(first["adapter"], "deeplink_envelope")
                self.assertEqual(first["deeplink"], f"{scheme}://file/{self.root.resolve().as_posix()}")
                code, retry = adapters.dispatch_unified({**body, "prompt": "Retry"})
                self.assertEqual(code, 200, retry)
                self.assertEqual(retry, {**first, "idempotent": True})
                self.assertEqual(Path(first["envelope_path"]).read_text(encoding="utf-8"), body["prompt"])
        self.assertEqual(len(list(adapters.DISPATCH_ENVELOPES_DIR.glob("*.md"))), 2)
        history = dispatch_history.read_dispatch_history()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["id"], first["dispatch_id"])
        self.assertTrue(all(row["channel"] == "direct_chat" for row in history))
        self.assertEqual(adapters.read_dispatch_status("", first["dispatch_id"])[1]["state"], "manual")

    def test_dispatch_input_types(self):
        for send in (adapters.send_local_cli_dispatch, adapters.build_deeplink_envelope):
            for body in ({"prompt": 5}, {"prompt": "Check", "agents": "Codex"},
                         {"prompt": "Check", "agents": [5]}):
                self.assertEqual(send(body)[0], 400)

    def test_unified_portable_orca_opt_in(self):
        with patch.object(orca_service, "PORTABLE", True), \
                patch.object(onboarding, "settings", return_value={"orca": False}) as settings, \
                patch.object(orca_service, "get_orca_bin", return_value=None) as binary:
            self.assertEqual(adapters.dispatch_unified({"channel": "orca", "prompt": "Check"})[0], 400)
            binary.assert_not_called()
            settings.return_value = {"orca": True}
            self.assertEqual(adapters.dispatch_unified({"channel": "orca", "prompt": "Check"})[0], 500)
            binary.assert_called_once()

    def test_mcp_client_config(self):
        for frozen, compiled in ((False, False), (True, False), (False, True)):
            with patch.multiple(mcp, FROZEN=frozen, COMPILED=compiled, PORT=18880, DATA_DIR=self.root):
                config = mcp.mcp_client_config()["mcpServers"]["personal-workbench"]
            self.assertEqual(config["command"], sys.executable)
            self.assertEqual(config["args"], ["--mcp"] if frozen or compiled else [str(Path(mcp.__file__).resolve())])
            self.assertEqual(config["env"], {
                "WORKBENCH_PROFILE": mcp.WORKBENCH_PROFILE,
                "WORKBENCH_PORT": "18880", "WORKBENCH_DATA_DIR": str(self.root),
            })

    def test_mcp_live_writeback(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
            "action_graph": {"nodes": [{"id": "N1", "text": "Inspect"}], "edges": []},
        }]}), encoding="utf-8")
        with server.WorkbenchServer(("127.0.0.1", 0), server.WorkbenchHandler) as http:
            port = http.server_address[1]
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                with patch.object(server, "PORT", port), patch.object(mcp, "PORT", port), \
                        patch.object(mcp, "atomic_write_json") as offline:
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
                    offline.assert_not_called()
            finally:
                http.shutdown()
                worker.join()
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(card["action_graph"]["nodes"][0]["status"], "done")
        self.assertTrue(card["completed"][0].endswith("[Agent] Checked"))

    def test_silent_handoff_keeps_completed_steps_and_blockers(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
            "action_graph": {"nodes": [
                {"id": "N1", "text": "Inspect.", "status": "done", "blocker": "Old closed blocker"},
                {"id": "N2", "text": "Review", "status": "in_progress", "blocker": "Waiting"},
            ], "edges": []},
        }]}), encoding="utf-8")
        server.WorkbenchHandler.handle_project_upsert_silent(None, "P1", "Checked", " inspect ", "Needs input")
        server.WorkbenchHandler.handle_project_upsert_silent(None, "P1", "Updated", "Archive", "Needs input")
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        nodes = card["action_graph"]["nodes"]
        self.assertEqual([(node["text"], node["status"]) for node in nodes],
                         [("Inspect.", "done"), ("Review", "in_progress"), ("Archive", "todo")])
        self.assertEqual(nodes[0]["blocker"], "Old closed blocker")
        self.assertEqual(card["blockers"], ["Waiting", "Needs input"])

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
        with patch.object(mcp, "build_opener") as opener:
            opener.return_value.open.side_effect = URLError(ConnectionRefusedError())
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
