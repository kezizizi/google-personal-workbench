"""Standing tokens for manual sessions (ADR 0039): hash-only storage, inbox-only writes, explicit card_id.

Runs against an isolated Store, a temporary runtime directory and a loopback server on a random port.
"""
import os
import socket
import sys
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["WORKBENCH_MODE"] = "test"

import dispatch_grants  # noqa: E402
import server  # noqa: E402
import standing_grants  # noqa: E402
import store_fixtures  # noqa: E402
import workbench_mcp as mcp  # noqa: E402
import workbench_tool_client as client  # noqa: E402
import workbench_tools as tools  # noqa: E402
from split_patch import patch_server  # noqa: E402

DISPATCH_TOOLS = {"read_card", "read_schedule", "read_memory", "update_steps", "append_progress", "report_blocker",
                  "register_artifact", "ask_user", "end_dispatch", "propose_schedule"}
MANUAL_TOOLS = {"list_cards", "read_card", "read_schedule", "read_memory", "update_steps", "append_progress",
                "report_blocker", "register_artifact", "ask_user", "propose_schedule"}


def card(card_id, status="in_progress"):
    nodes = [{"id": "N1", "text": "Step one", "owner": "agent", "status": "todo", "blocker": ""}]
    return {"id": card_id, "name": f"Card {card_id}", "goal": "g", "status": status,
            "action_graph": {"version": 1, "nodes": nodes, "edges": []}}


class StandingTokenTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        for module in (dispatch_grants, standing_grants):
            stack.enter_context(patch.object(module, "RUNTIME_DIR", self.root / "runtime"))
        store_fixtures.seed(projects={"projects": [card("P1"), card("OLD", "archived")]})
        self.store = store_fixtures.default_store()
        self.standing = standing_grants.default_standing_grants()
        self.token = standing_grants.new_token()
        self.standing.register("claude", self.token)

    @contextmanager
    def service(self):
        with server.WorkbenchServer(("127.0.0.1", 0), server.WorkbenchHandler) as http:
            port = http.server_address[1]
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                with patch_server("PORT", port):
                    yield port
            finally:
                http.shutdown()
                worker.join()

    def call(self, port, name, token=None, **arguments):
        try:
            return client.call_tool(name, arguments, port=port, token=token or self.token)
        except client.ClientError as exc:
            return exc

    def test_only_a_hash_is_stored(self):
        text = (self.root / "runtime" / "assistant-tokens.json").read_text(encoding="utf-8")
        self.assertNotIn(self.token, text)
        self.assertNotIn(self.token[len(standing_grants.TOKEN_PREFIX):], text)
        status = self.standing.status("claude")
        self.assertEqual(status["state"], "active")
        self.assertNotIn("hash", status)
        self.assertTrue(self.standing.is_active("claude", self.token))
        self.assertFalse(self.standing.is_active("codex", self.token))

    def test_tool_surfaces(self):
        manual = {tool["name"] for tool in tools.mcp_tool_list([tools.SCOPE_MANUAL])}
        self.assertEqual(manual, MANUAL_TOOLS)
        for forbidden in ("end_dispatch", "start_assignment", "read_assignments"):
            self.assertNotIn(forbidden, manual)
        by_name = {tool["name"]: tool for tool in tools.mcp_tool_list([tools.SCOPE_MANUAL])}
        for name in ("read_card", "update_steps", "append_progress", "report_blocker", "register_artifact",
                     "propose_schedule", "ask_user"):
            self.assertEqual(by_name[name]["inputSchema"]["required"][0], "card_id", name)
        self.assertNotIn("card_id", by_name["list_cards"]["inputSchema"]["properties"])
        # The dispatch surface is untouched: no list_cards, no card_id.
        dispatch = {tool["name"]: tool for tool in tools.mcp_tool_list()}
        self.assertEqual(set(dispatch), DISPATCH_TOOLS)
        self.assertTrue(all("card_id" not in tool["inputSchema"]["properties"] for tool in dispatch.values()))
        lead = {tool["name"] for tool in tools.mcp_tool_list([tools.SCOPE_LEAD])}
        self.assertNotIn("list_cards", lead)

    def test_mcp_server_lists_manual_tools_from_its_scopes_env(self):
        with patch.dict(os.environ, {"WORKBENCH_TOOL_SCOPES": tools.SCOPE_MANUAL}):
            response = mcp.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual({tool["name"] for tool in response["result"]["tools"]}, MANUAL_TOOLS)

    def test_writes_land_in_the_inbox_only(self):
        with self.service() as port:
            listed = self.call(port, "list_cards")
            self.assertEqual([item["id"] for item in listed["cards"]], ["P1"])  # archived card is not offered
            self.assertEqual(set(listed["cards"][0]), {"id", "name", "status", "category"})
            before = self.store.get_card("P1")
            result = self.call(port, "append_progress", card_id="P1", progress="Wrote the draft")
            self.assertTrue(result["pending_verification"])
            self.assertEqual(self.store.get_card("P1"), before)  # the card itself did not change
            rows = self.store.list_verifications(card_id="P1")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["agent"], "Claude（手动会话）")
            self.assertEqual(rows[0]["dispatch_id"], "manual-claude")
            update = self.call(port, "update_steps", card_id="P1", steps=[{"id": "N1", "status": "done"}])
            self.assertTrue(update["pending_verification"])
            candidate = self.call(port, "propose_schedule", card_id="P1", summary="Sync", kind="event",
                                  start_at="2031-01-02T09:00")
            self.assertTrue(candidate["candidate_id"])
            self.assertEqual(self.store.read_schedule_items(), [])  # nothing reached the calendar
            created = self.store.get_candidate(candidate["candidate_id"])
            self.assertEqual(created["source"], "Claude（手动会话）")
            asked = self.call(port, "ask_user", card_id="P1", question="Which draft?")
            self.assertTrue(asked["asked"])
            read = self.call(port, "read_card", card_id="P1")
            self.assertEqual(read["card"]["id"], "P1")
            self.assertEqual(len(read["verifications"]), 2)

    def test_card_id_is_required_and_checked(self):
        with self.service() as port:
            missing = self.call(port, "append_progress", progress="x")
            self.assertEqual(missing.code, "invalid_arguments")
            self.assertIn("card_id", str(missing))
            self.assertEqual(self.call(port, "append_progress", card_id="NOPE", progress="x").code, "card_not_found")
            self.assertEqual(self.call(port, "append_progress", card_id="OLD", progress="x").code, "card_archived")
            self.assertEqual(self.call(port, "propose_schedule", card_id="OLD", summary="s", kind="task").code,
                             "card_archived")
            self.assertEqual(self.call(port, "ask_user", card_id="OLD", question="q").code, "card_archived")
            self.assertEqual(self.store.list_verifications(), [])
            self.assertEqual(self.store.list_candidates(), [])

    def test_no_lead_no_control_no_direct_writes(self):
        with self.service() as port:
            for name, args in (("end_dispatch", {}), ("start_assignment", {"agent": "Codex", "instruction": "x"}),
                               ("read_assignments", {}), ("patch_card", {"card_id": "P1"}),
                               ("create_entry", {"summary": "x"})):
                self.assertEqual(self.call(port, name, **args).code, "unknown_tool", name)

    def test_revoke_is_immediate_and_regeneration_replaces_the_token(self):
        with self.service() as port:
            self.assertEqual(self.call(port, "list_cards")["cards"][0]["id"], "P1")
            self.assertTrue(self.standing.revoke("claude"))
            dead = self.call(port, "list_cards")
            self.assertEqual(dead.code, "grant_revoked")
            self.assertEqual(self.standing.status("claude")["state"], "revoked")
            self.assertFalse(self.standing.is_active("claude", self.token))
            fresh = standing_grants.new_token()
            self.standing.register("claude", fresh)
            self.assertEqual(self.call(port, "list_cards").code, "invalid_grant")  # the old plaintext is gone
            self.assertEqual(self.call(port, "list_cards", token=fresh)["cards"][0]["id"], "P1")
            self.assertEqual(self.call(port, "list_cards", token="pwl_" + "x" * 43).code, "invalid_grant")

    def test_last_use_is_recorded_without_the_token(self):
        self.assertEqual(self.standing.status("claude")["last_used_at"], 0)
        with self.service() as port:
            self.call(port, "list_cards")
        self.assertGreater(self.standing.status("claude")["last_used_at"], 0)

    def test_call_id_makes_a_retry_apply_once(self):
        with self.service() as port:
            first = client.call_tool("append_progress", {"card_id": "P1", "progress": "once"}, port=port,
                                     token=self.token, call_id="c-1")
            again = client.call_tool("append_progress", {"card_id": "P1", "progress": "once"}, port=port,
                                     token=self.token, call_id="c-1")
            self.assertEqual(first, again)
            self.assertEqual(len(self.store.list_verifications(card_id="P1")), 1)
            with self.assertRaises(client.ClientError) as caught:
                client.call_tool("append_progress", {"card_id": "P1", "progress": "other"}, port=port,
                                 token=self.token, call_id="c-1")
            self.assertEqual(caught.exception.code, "call_id_conflict")

    def test_dispatch_tokens_still_work_and_are_not_manual(self):
        grants = dispatch_grants.default_grants()
        dispatch_token = grants.mint("DSP-1", "P1", [], agent="Codex")
        with self.service() as port:
            read = client.call_tool("read_card", {}, port=port, token=dispatch_token)
            self.assertEqual(read["card"]["id"], "P1")
            with self.assertRaises(client.ClientError) as caught:
                client.call_tool("list_cards", {}, port=port, token=dispatch_token)
            self.assertEqual(caught.exception.code, "unknown_tool")
            with self.assertRaises(client.ClientError):  # a dispatch token cannot take a card_id
                client.call_tool("read_card", {"card_id": "P2"}, port=port, token=dispatch_token)

    def test_redaction_covers_standing_tokens(self):
        sample = f"export X={self.token} and {dispatch_grants.TOKEN_PREFIX}{'a' * 43}"
        cleaned = dispatch_grants.redact_grant_tokens(sample)
        self.assertNotIn(self.token, cleaned)
        self.assertNotIn("a" * 43, cleaned)
        self.assertNotIn(self.token, standing_grants.redact_tokens(sample))
        from wechat_diagnostics import redact_log

        self.assertNotIn(self.token, str(redact_log({"note": sample})))

    def test_free_port_is_not_the_production_port(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.assertNotEqual(probe.getsockname()[1], 19065)


if __name__ == "__main__":
    unittest.main()
