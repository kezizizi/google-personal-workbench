"""Batch 1 tests: AgentCatalog SSOT, prompt/writeback contracts, dsh_dispatch, and Orca fallback."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

os.environ.setdefault("WORKBENCH_MODE", "test")
os.environ.setdefault("WORKBENCH_PROFILE", "private")


class Batch1Tests(unittest.TestCase):
    def test_agent_catalog_ssot_and_aliases(self):
        import agent_catalog
        import config
        import onboarding

        self.assertEqual(config.ALLOWED_AGENTS, agent_catalog.ALLOWED_AGENTS)
        self.assertEqual(config.LOCAL_AGENTS, agent_catalog.LOCAL_AGENTS)
        for name in ("Codex", "Claude", "Gemini", "Antigravity", "DeepSeek", "Cursor", "Kimi", "WorkBuddy"):
            self.assertIn(name, config.LOCAL_AGENTS)
        self.assertEqual(agent_catalog.canonical_agent_name("Codex CLI"), "Codex")
        self.assertEqual(agent_catalog.canonical_agent_name("Claude Code"), "Claude")
        self.assertEqual(agent_catalog.canonical_agent_name("Gemini CLI"), "Gemini")
        self.assertIn("DeepSeek", onboarding.AGENT_COMMANDS)
        self.assertIn("Kimi", onboarding.AGENT_COMMANDS)

    def test_dsh_dispatch_validation_and_cleanup(self):
        import dsh_dispatch

        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "req.json"
            req.write_text(json.dumps({"model": "deepseek-v4.1-flash", "provider": "bohrium", "prompt": "hi"}), encoding="utf-8")
            with patch.object(dsh_dispatch.shutil, "which", return_value=None):
                with self.assertRaises(SystemExit):
                    dsh_dispatch.main(req)
            # Request file must not be deleted before launcher validation succeeds.
            self.assertTrue(req.exists())

            fake_launcher = Path(tmp) / "dsh-tui.cmd"
            fake_launcher.write_text("", encoding="utf-8")
            fake_js = Path(tmp) / "node_modules/@deepseek-harness-tui/dsh-tui/bin/dsh-tui.js"
            fake_js.parent.mkdir(parents=True, exist_ok=True)
            fake_js.write_text("", encoding="utf-8")
            fake_node = Path(tmp) / "node.exe"
            fake_node.write_text("", encoding="utf-8")

            def fake_which(name):
                if name == "dsh-tui":
                    return str(fake_launcher)
                if name == "node.exe":
                    return str(fake_node)
                return None

            with patch.object(dsh_dispatch.shutil, "which", side_effect=fake_which), \
                    patch.object(dsh_dispatch.subprocess, "call", return_value=0) as call:
                rc = dsh_dispatch.main(req)
            self.assertEqual(rc, 0)
            self.assertFalse(req.exists())
            cmd = call.call_args.args[0]
            self.assertIn("--patch", cmd)
            self.assertEqual(cmd[-2:], ["--", "hi"])

    def test_orca_no_bin_and_read_dispatch_and_workspace_guard(self):
        import orca_service

        with patch.object(orca_service, "get_orca_bin", return_value=None):
            compat = orca_service.get_orca_agent_compat(force=True)
            self.assertEqual(compat["available"], [])
            self.assertEqual(compat["agents"]["Codex"]["state"], orca_service.COMPAT_UNAVAILABLE)
            status, body = orca_service.send_orca_dispatch({"prompt": "hello", "agents": ["Codex"]})
            self.assertEqual(status, 500)
            self.assertIn("Orca CLI", body["error"])

        with patch.object(orca_service, "get_orca_bin", return_value="synthetic-orca"), \
                patch.object(orca_service, "run_cmd", side_effect=[
                    (0, json.dumps({"ok": True, "result": {"agents": [
                        {"orcaSessionId": "s1", "state": "done", "lastAssistantMessage": "DONE_OK"}
                    ]}}), ""),
                ]), \
                patch.object(orca_service, "read_dispatch_history", return_value=[{
                    "id": "DSP-1", "channel": "orca", "group_id": "structured-agent-session-s1",
                    "orca_outcome_kind": "structured", "orca_session_id": "s1",
                }]):
            st, res = orca_service.read_orca_dispatch("P1", "DSP-1")
            self.assertEqual(st, 200)
            self.assertEqual(res["state"], "done")
            self.assertEqual(res["output"], "DONE_OK")

    def test_prompt_clean_and_portable_online_uses_main_model(self):
        import llm_service
        import server

        proj = {
            "id": "P-CLEAN",
            "name": "测试卡片",
            "status": "in_progress",
            "background": "背景",
            "goal": "目标",
            "completed": [],
            "next_actions": ["步骤1"],
            "blockers": [],
            "workspace_dir": str(ROOT),
        }
        prompt = llm_service.build_fallback_dispatch_prompt(
            proj, ["Codex"], "Codex", "完成步骤1", [], [], "direct_chat"
        )
        self.assertNotIn("in_progress", prompt)
        self.assertNotIn("POST /api/projects/upsert", prompt)
        self.assertNotIn("02_inbox/", prompt)
        self.assertIn("进行中", prompt)

        handler = Mock(spec=server.WorkbenchHandler)
        with tempfile.TemporaryDirectory() as tmp:
            pjson = Path(tmp) / "ACTIVE_PROJECTS.json"
            pjson.write_text(json.dumps({"projects": [proj]}), encoding="utf-8")
            with patch.multiple(
                server, PORTABLE=True, PROJECTS_JSON=pjson,
                load_local_skills=lambda: [], load_all_attachments=lambda: [],
            ), patch.object(server, "call_llm_with_meta", return_value=(
                True, json.dumps({"selected_skills": [], "prompt": "一、核心目标\n做\n\n二、事务当前状态与背景\n" + ("x" * 220)}), "MockModel"
            )) as llm_call:
                server.WorkbenchHandler.handle_generate_prompt(handler, {
                    "project_id": "P-CLEAN", "agents": ["Codex"], "online": True,
                })
                llm_call.assert_called_once()
                code, resp = handler.send_json.call_args.args
                self.assertEqual(code, 200)
                self.assertEqual(resp["model_used"], "MockModel")

    def test_node_updates_and_handoff_save_non_clobbering(self):
        import action_graph
        import server

        graph = {
            "version": 1,
            "nodes": [
                {"id": "N1", "text": "step 1", "owner": "agent", "status": "todo", "blocker": ""},
                {"id": "N2", "text": "step 2", "owner": "agent", "status": "todo", "blocker": "existing blk"},
            ],
            "edges": [{"id": "E1", "from": "N1", "to": "N2", "style": "arrow", "label": ""}],
        }
        patched = action_graph.apply_node_updates(graph, [{"id": "N1", "status": "done", "blocker": ""}])
        by_id = {n["id"]: n for n in patched["nodes"]}
        self.assertEqual(by_id["N1"]["status"], "done")
        self.assertEqual(by_id["N2"]["status"], "todo")
        self.assertEqual(by_id["N2"]["blocker"], "existing blk")

        handler = Mock(spec=server.WorkbenchHandler)
        handler.handle_project_upsert_silent.side_effect = (
            lambda *a, **kw: server.WorkbenchHandler.handle_project_upsert_silent(handler, *a, **kw)
        )
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            pjson = tpath / "ACTIVE_PROJECTS.json"
            pmd = tpath / "ACTIVE_PROJECTS.md"
            hdir = tpath / "handoff"
            pjson.write_text(json.dumps({"projects": [{
                "id": "P-HO", "name": "HO", "status": "in_progress",
                "action_graph": graph, "next_actions": ["step 1", "step 2"], "blockers": ["existing blk"],
            }]}), encoding="utf-8")
            with patch.multiple(
                server, PROJECTS_JSON=pjson, PROJECTS_MD=pmd, HANDOFF_DIR=hdir,
                TEST_MODE=True, get_gdrive_bin=lambda: None, sync_projects_to_drive_async=lambda: None,
            ):
                server.WorkbenchHandler.handle_handoff_save(handler, {
                    "project_id": "P-HO",
                    "agent": "Codex",
                    "content": "- 本次进展：完成 step 1\n- 下一步：继续 step 2\n- 卡点：暂无",
                })
                code, resp = handler.send_json.call_args.args
                self.assertEqual(code, 200)
                self.assertTrue(Path(resp["file"]).is_file())
                saved = json.loads(pjson.read_text(encoding="utf-8"))["projects"][0]
                self.assertEqual(saved["status"], "needs_verification")
                saved_nodes = {n["id"]: n for n in saved["action_graph"]["nodes"]}
                self.assertEqual(saved_nodes["N1"]["status"], "todo")
                self.assertEqual(saved_nodes["N2"]["blocker"], "existing blk")

    def test_non_windows_credential_fallback(self):
        import onboarding

        with tempfile.TemporaryDirectory() as tmp:
            with patch.multiple(onboarding, CONFIG=Path(tmp)), \
                    patch.object(onboarding, "_use_dpapi", return_value=False):
                onboarding.save_credential("Gemini", "secret-key-posix")
                self.assertEqual(onboarding.credential("Gemini"), "secret-key-posix")
                self.assertTrue((Path(tmp) / "credentials.local.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
