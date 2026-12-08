"""Batch 2 dispatch adapter and MCP contract tests."""
import json
import os
import subprocess
import sys
import time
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
            adapters, PROJECTS_JSON=self.projects,
            DISPATCH_RUNS_DIR=self.root / "runs",
            DISPATCH_ENVELOPES_DIR=self.root / "envelopes",
            _IDEMPOTENCY_CACHE={},
            _RECEIPT_LEDGER_PATH=self.root / "receipt-ledger.json",
        ))
        stack.enter_context(patch.multiple(
            dispatch_history, DISPATCH_LOGS_DIR=self.root / "history",
            sync_dispatch_logs_to_drive_async=Mock(),
        ))
        stack.enter_context(patch_server_multiple(
            PROJECTS_JSON=self.projects, PROJECTS_MD=self.root / "projects.md",
            sync_projects_to_drive_async=Mock(), get_gdrive_bin=Mock(return_value=None),
        ))
        stack.enter_context(patch.object(mcp, "PROJECTS_JSON", self.projects))

    def test_probe_local_cli_agents(self):
        binary = str(self.root / "codex.exe")
        with patch.object(adapters.shutil, "which", side_effect=lambda name, *, path=None: binary if name == "codex" else None):
            result = adapters.probe_local_cli_agents()
        self.assertEqual(result["available"], ["Codex"])
        self.assertEqual(result["agents"]["Codex"]["path"], binary)
        self.assertEqual(result["agents"]["Claude"]["state"], "not_installed")
        unsupported = set(adapters.ALLOWED_AGENTS) - set(adapters.LOCAL_AGENTS)
        self.assertTrue(unsupported)
        for name in unsupported:
            self.assertEqual(result["agents"][name]["state"], "unsupported")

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

    def test_receipt_reconciliation_is_scoped_and_persistently_idempotent(self):
        other = {"id": "N2", "text": "Unselected task", "owner": "agent",
                 "status": "todo", "blocker": "existing", "x": 284, "y": 28, "w": 216}
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
            "action_graph": {"version": 1, "nodes": [
                {"id": "N1", "text": "Selected task", "owner": "agent",
                 "status": "todo", "blocker": "", "x": 28, "y": 28, "w": 216},
                other,
            ], "edges": []},
        }]}), encoding="utf-8")
        receipt = {"progress": "完成核查", "next_action": "复核",
                   "blocker": "等待输入", "output_body": "核查记录"}
        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync:
            first = adapters.reconcile_dispatch_receipt(
                "P1", receipt, selected_node_ids=["N1"],
                session_id="session-1", turn_index=1, actor="Codex",
            )
        self.assertEqual(first["status"], "applied")
        self.assertIn("next_action", first["ignored"])
        sync.assert_called_once_with()
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(card["status"], "needs_verification")
        self.assertTrue(any("完成核查" in line for line in card["completed"]))
        nodes = {node["id"]: node for node in card["action_graph"]["nodes"]}
        self.assertEqual(set(nodes), {"N1", "N2"})
        self.assertEqual(card["action_graph"]["edges"], [])
        self.assertEqual(nodes["N1"]["blocker"], "等待输入")
        self.assertEqual(
            {key: nodes["N2"][key] for key in ("id", "text", "owner", "status", "blocker")},
            {key: other[key] for key in ("id", "text", "owner", "status", "blocker")},
        )
        self.assertNotIn("复核", card["next_actions"])

        # The ledger is on disk, so a fresh call after a process restart stays idempotent.
        duplicate = adapters.reconcile_dispatch_receipt(
            "P1", receipt, selected_node_ids=["N1"],
            session_id="session-1", turn_index=1, actor="Codex",
        )
        self.assertEqual(duplicate["status"], "skipped")
        self.assertIn("already", duplicate["reason"])
        saved = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(sum("完成核查" in line for line in saved["completed"]), 1)
        ledger = json.loads((self.root / "receipt-ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["entries"]), 1)

        unchanged = adapters.reconcile_dispatch_receipt(
            "P1", {**receipt, "output_body": "different body"}, selected_node_ids=["N1"],
            session_id="session-1", turn_index=1, actor="Codex",
        )
        self.assertEqual(unchanged["status"], "skipped")
        self.assertEqual(unchanged["updated_nodes"], [])
        final = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(sum("完成核查" in line for line in final["completed"]), 1)

    def test_receipt_write_failure_is_structured_and_not_marked_applied(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
        }]}), encoding="utf-8")
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync, \
                patch.object(adapters, "atomic_write_json", side_effect=OSError("disk full")):
            result = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-2", turn_index=1, actor="Codex",
            )
        self.assertEqual(result["status"], "failed")
        self.assertIn("disk full", result["reason"])
        sync.assert_not_called()
        self.assertFalse((self.root / "receipt-ledger.json").exists())

    def _write_receipt_card(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
        }]}), encoding="utf-8")

    def _card_progress_count(self, text):
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        return sum(text in line for line in card.get("completed") or [])

    def test_markdown_export_failure_is_derived_and_keeps_receipt_applied(self):
        self._write_receipt_card()
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync, \
                patch.object(adapters, "atomic_write_text", side_effect=OSError("export locked")):
            result = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-md", turn_index=1, actor="Codex",
            )
        # The card is the publication; a failed derived export must not undo it.
        self.assertEqual(result["status"], "applied", result)
        sync.assert_called_once_with()
        self.assertEqual(self._card_progress_count("完成核查"), 1)
        ledger = json.loads((self.root / "receipt-ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["entries"]), 1)
        self.assertEqual(ledger["pending"], {})

        replay = adapters.reconcile_dispatch_receipt(
            "P1", receipt, session_id="session-md", turn_index=1, actor="Codex",
        )
        self.assertEqual(replay["status"], "skipped")
        self.assertIn("already", replay["reason"])
        self.assertEqual(self._card_progress_count("完成核查"), 1)

    def test_interruption_after_card_write_recovers_durable_identity(self):
        self._write_receipt_card()
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        ledger_path = self.root / "receipt-ledger.json"
        real_write = adapters.atomic_write_json
        ledger_writes = []

        def interrupted_ledger_write(path, data):
            if Path(path) == ledger_path:
                ledger_writes.append(dict(data))
                if len(ledger_writes) == 2:  # the finalize right after the card write
                    raise OSError("ledger finalize interrupted")
            return real_write(path, data)

        with patch.object(adapters, "sync_projects_to_drive_async", create=True), \
                patch.object(adapters, "atomic_write_json", side_effect=interrupted_ledger_write):
            result = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-crash", turn_index=1, actor="Codex",
            )
        # The card write succeeded, so the caller must not be told it failed.
        self.assertEqual(result["status"], "applied", result)
        self.assertEqual(self._card_progress_count("完成核查"), 1)
        stranded = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(stranded["entries"], {})
        self.assertEqual(len(stranded["pending"]), 1)
        claimed_key = next(iter(stranded["pending"]))
        # The card write landed and recorded the identity atomically with it.
        card_doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertIn(claimed_key, card_doc["receipt_ledger"])

        # Restart: the stranded claim is finalized and replay stays at-most-once.
        replay = adapters.reconcile_dispatch_receipt(
            "P1", receipt, session_id="session-crash", turn_index=1, actor="Codex",
        )
        self.assertEqual(replay["status"], "skipped")
        self.assertIn("already", replay["reason"])
        self.assertEqual(self._card_progress_count("完成核查"), 1)
        recovered = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(set(recovered["entries"]), {claimed_key})
        self.assertEqual(recovered["pending"], {})

    def test_interruption_before_card_write_retries_instead_of_dropping_receipt(self):
        self._write_receipt_card()
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        ledger_path = self.root / "receipt-ledger.json"
        key = f"session-precard:1:{adapters._receipt_digest(receipt)}"
        # A crash after the claim landed but before the card write completed
        # leaves this claim with no card record to confirm it.
        ledger_path.write_text(json.dumps({
            "version": 1, "entries": {}, "pending": {key: "2025-01-01T00:00:00"},
        }), encoding="utf-8")

        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync:
            result = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-precard", turn_index=1, actor="Codex",
            )
        # The card never committed, so recovery must retry the receipt rather
        # than treating the stranded claim as already applied.
        self.assertEqual(result["status"], "applied", result)
        sync.assert_called_once_with()
        self.assertEqual(self._card_progress_count("完成核查"), 1)
        saved = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["pending"], {})
        self.assertIn(key, saved["entries"])
        card_doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertIn(key, card_doc["receipt_ledger"])

        replay = adapters.reconcile_dispatch_receipt(
            "P1", receipt, session_id="session-precard", turn_index=1, actor="Codex",
        )
        self.assertEqual(replay["status"], "skipped")
        self.assertEqual(self._card_progress_count("完成核查"), 1)

    def test_card_write_failure_releases_claim_for_a_later_retry(self):
        self._write_receipt_card()
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        real_write = adapters.atomic_write_json

        def failing_card_write(path, data):
            if Path(path) == self.projects:
                raise OSError("card busy")
            return real_write(path, data)

        with patch.object(adapters, "atomic_write_json", side_effect=failing_card_write):
            failed = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-retry", turn_index=1, actor="Codex",
            )
        self.assertEqual(failed["status"], "failed")
        self.assertIn("card busy", failed["reason"])
        claimed = json.loads((self.root / "receipt-ledger.json").read_text(encoding="utf-8"))
        self.assertEqual((claimed["entries"], claimed["pending"]), ({}, {}))
        self.assertEqual(self._card_progress_count("完成核查"), 0)

        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync:
            retried = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-retry", turn_index=1, actor="Codex",
            )
        self.assertEqual(retried["status"], "applied", retried)
        sync.assert_called_once_with()
        self.assertEqual(self._card_progress_count("完成核查"), 1)

    def test_card_write_failure_with_release_save_failure_still_retries(self):
        self._write_receipt_card()
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        ledger_path = self.root / "receipt-ledger.json"
        real_write = adapters.atomic_write_json
        ledger_writes = []

        def broken_write(path, data):
            if Path(path) == ledger_path:
                ledger_writes.append(dict(data))
                if len(ledger_writes) >= 2:  # the release save, not the claim
                    raise OSError("ledger busy")
                return real_write(path, data)
            if Path(path) == self.projects:
                raise OSError("card busy")
            return real_write(path, data)

        with patch.object(adapters, "atomic_write_json", side_effect=broken_write):
            failed = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-relfail", turn_index=1, actor="Codex",
            )
        self.assertEqual(failed["status"], "failed")
        self.assertIn("card busy", failed["reason"])
        self.assertEqual(self._card_progress_count("完成核查"), 0)
        # Releasing the claim could not be persisted, so it is still pending.
        stranded = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(stranded["entries"], {})
        self.assertEqual(len(stranded["pending"]), 1)

        with patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync:
            retried = adapters.reconcile_dispatch_receipt(
                "P1", receipt, session_id="session-relfail", turn_index=1, actor="Codex",
            )
        # The unconfirmed pending claim is dropped, not promoted, and the
        # receipt is applied exactly once on the retry.
        self.assertEqual(retried["status"], "applied", retried)
        sync.assert_called_once_with()
        self.assertEqual(self._card_progress_count("完成核查"), 1)
        recovered = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(recovered["pending"], {})
        self.assertEqual(len(recovered["entries"]), 1)
    def test_receipt_graph_failure_is_structured_and_not_marked_applied(self):
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Card", "status": "in_progress",
        }]}), encoding="utf-8")
        with patch.object(adapters, "patch_scoped_graph", side_effect=RuntimeError("graph boom")), \
                patch.object(adapters, "sync_projects_to_drive_async", create=True) as sync:
            result = adapters.reconcile_dispatch_receipt(
                "P1", {"blocker": "等待输入"}, session_id="session-3", turn_index=1,
            )
        self.assertEqual(result["status"], "failed")
        self.assertIn("graph boom", result["reason"])
        sync.assert_not_called()
        self.assertFalse((self.root / "receipt-ledger.json").exists())

    def test_idempotency_cache_composite_key_ttl_and_capacity(self):
        first = {"channel": "deeplink", "client_key": "same", "project_id": "P1",
                 "lead_agent": "Cursor", "workspace_dir": str(self.root), "prompt": "one"}
        self.assertEqual(adapters.dispatch_unified(first)[0], 200)
        other_project = {**first, "project_id": "P2", "prompt": "two"}
        code, second = adapters.dispatch_unified(other_project)
        self.assertEqual(code, 200)
        self.assertNotEqual(second["dispatch_id"], adapters._IDEMPOTENCY_CACHE[
            ("P1", "deeplink", "same")][1]["dispatch_id"])
        self.assertFalse(second.get("idempotent", False))

        with patch.multiple(adapters, _IDEMPOTENCY_CACHE={}, _IDEMPOTENCY_TTL=0.05,
                            _IDEMPOTENCY_CACHE_LIMIT=2):
            bodies = [
                {"channel": "deeplink", "client_key": f"k{i}", "project_id": "P1",
                 "lead_agent": "Cursor", "workspace_dir": str(self.root), "prompt": f"p{i}"}
                for i in range(3)
            ]
            for body in bodies:
                self.assertEqual(adapters.dispatch_unified(body)[0], 200)
            self.assertLessEqual(len(adapters._IDEMPOTENCY_CACHE), 2)
            code, cached = adapters.dispatch_unified(bodies[-1])
            self.assertTrue(cached["idempotent"])
            time.sleep(0.08)
            code, expired = adapters.dispatch_unified({**bodies[-1], "prompt": "new"})
            self.assertEqual(code, 200)
            self.assertFalse(expired.get("idempotent", False))

    def test_cli_timeout_kills_child_tree_and_records_124(self):
        script = """
import subprocess, sys, time
from pathlib import Path
subprocess.Popen([sys.executable, "-c",
    "import time; from pathlib import Path; time.sleep(2); Path('child-alive.txt').write_text('alive')"])
time.sleep(20)
"""
        adapters._run_local_cli_worker(
            "DSP-TIMEOUT", [sys.executable, "-u", "-c", script], None, str(self.root), timeout=0.6,
        )
        run = json.loads((self.root / "runs" / "DSP-TIMEOUT.json").read_text(encoding="utf-8"))
        self.assertEqual((run["state"], run["exit_code"]), ("failed", 124))
        # The grandchild would write this file if only the .cmd/python parent were killed.
        time.sleep(2.4)
        self.assertFalse((self.root / "child-alive.txt").exists())

    def test_cli_timeout_fallback_uses_bounded_communicate(self):
        timeouts = [subprocess.TimeoutExpired(["synthetic"], 1) for _ in range(3)]
        proc = Mock()
        proc.pid = 9876
        proc.stdout = Mock()
        proc.stderr = Mock()
        proc.communicate.side_effect = timeouts
        with patch.object(adapters.subprocess, "Popen", return_value=proc), \
                patch.object(adapters, "_terminate_cli_tree", side_effect=OSError("tree denied")):
            adapters._run_local_cli_worker(
                "DSP-TIMEOUT-FALLBACK", ["synthetic"], None, str(self.root), timeout=0.1,
            )
        calls = proc.communicate.call_args_list
        self.assertEqual(calls[1].kwargs["timeout"], 5)
        self.assertEqual(calls[2].kwargs["timeout"], 2)
        proc.kill.assert_called_once_with()
        proc.stdout.close.assert_called_once_with()
        proc.stderr.close.assert_called_once_with()
        run = json.loads((self.root / "runs" / "DSP-TIMEOUT-FALLBACK.json").read_text(encoding="utf-8"))
        self.assertEqual((run["state"], run["exit_code"]), ("failed", 124))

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
