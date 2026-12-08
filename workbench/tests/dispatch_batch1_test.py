"""Batch 1 tests: AgentCatalog SSOT, prompt and writeback contracts."""
from __future__ import annotations

import json
import os
import sys
import unittest
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

os.environ.setdefault("WORKBENCH_MODE", "test")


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
        catalog = {entry["name"]: entry for entry in agent_catalog.catalog_for_client()}
        self.assertEqual(catalog["Codex"]["pty_command"], ["codex", "{prompt}"])
        self.assertEqual(catalog["Claude"]["resume_args"], ["--resume", "{native_session_id}", "{prompt}"])
        self.assertEqual(catalog["ChatGPT"]["pty_command"], [])

    def test_prompt_clean_and_portable_online_uses_main_model(self):
        import llm_service
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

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
        with temp_directory() as tmp:
            pjson = Path(tmp) / "ACTIVE_PROJECTS.json"
            pjson.write_text(json.dumps({"projects": [proj]}), encoding="utf-8")
            with patch_server_multiple(
                PROJECTS_JSON=pjson,
                load_local_skills=lambda: [], load_all_attachments=lambda: [],
            ), patch_server("call_llm_with_meta", return_value=(
                True, json.dumps({"selected_skills": [], "prompt": (
                    f"一、核心目标\n完成步骤1\n\n二、必要背景与资料\n工作区：{ROOT}"
                )}), "MockModel"
            )) as llm_call:
                server.WorkbenchHandler.handle_generate_prompt(handler, {
                    "project_id": "P-CLEAN", "agents": ["Codex"], "online": True, "channel": "local_cli",
                })
                llm_call.assert_called_once()
                self.assertIsNone(llm_call.call_args.kwargs["timeout"])
                self.assertTrue(llm_call.call_args.kwargs["single_attempt"])
                code, resp = handler.send_json.call_args.args
                self.assertEqual(code, 200)
                self.assertEqual(resp["model_used"], "MockModel")
                self.assertEqual(resp["matched_skills"], [])
                self.assertIn("暂无自动匹配", resp["prompt"])

    def test_model_wait_has_no_response_deadline_after_connecting(self):
        import onboarding

        class SlowModel(BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(0.15)
                self.send_response(200)
                self.end_headers()
                time.sleep(0.15)
                self.wfile.write(b"model response")

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowModel) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                endpoint = f"http://127.0.0.1:{server.server_port}/"
                with onboarding.provider_opener(endpoint, wait_for_model=True).open(
                    endpoint, timeout=0.05,
                ) as response:
                    self.assertEqual(response.read(), b"model response")
            finally:
                server.shutdown()
                thread.join()

    def test_declared_model_failure_returns_template_without_retry(self):
        import llm_service
        import onboarding
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

        opener = Mock()
        request_error = urllib.error.HTTPError("http://127.0.0.1", 429, "quota", {}, Mock())
        opener.open.side_effect = request_error
        with temp_directory() as tmp:
            path = Path(tmp) / "projects.json"
            path.write_text(json.dumps({"projects": [{"id": "P-FAIL", "name": "Fixture", "goal": "Use template"}]}),
                            encoding="utf-8")
            with patch_server_multiple(PROJECTS_JSON=path, load_local_skills=lambda: [], load_all_attachments=lambda: []), \
                    patch.object(llm_service, "TEST_MODE", False), patch.multiple(
                        onboarding, TEST_MODE=False, credential_names=lambda: ["Gemini"],
                        credential=lambda _: "fixture", provider_opener=Mock(return_value=opener),
                        settings=lambda: {"builtin_provider": "Gemini", "builtin_model": "test-model"},
                    ):
                handler = Mock()
                server.WorkbenchHandler.handle_generate_prompt(handler, {
                    "project_id": "P-FAIL", "agents": ["Codex"], "online": True, "channel": "direct_chat",
                })
        opener.open.assert_called_once()
        request_error.fp.read.assert_not_called()
        code, result = handler.send_json.call_args.args
        self.assertEqual(code, 200)
        self.assertEqual(result["mode"], "fallback")
        self.assertIn("HTTP 429", result["notice"])
        self.assertIn("Use template", result["prompt"])

    def test_prompt_filters_preferences_and_only_probes_effective_target(self):
        import mcp_bindings
        import onboarding
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

        handler = Mock(spec=server.WorkbenchHandler)
        project = {"id": "P-TEST", "name": "测试", "goal": "验收产出"}
        model_prompt = "一、核心目标\n验收产出\n\n二、必要背景与资料\n进行中"
        with temp_directory() as tmp:
            path = Path(tmp)
            profile = path / "USER_PROFILE.md"
            profile.write_text("PROFILE_SENTINEL", encoding="utf-8")
            routing = path / "routing.json"
            routing.write_text(json.dumps({"_roles": {"mixed": "混合规则", "ignored": "无关规则",
                                                     "single": "单助手规则", "disabled": "禁用规则"},
                                           "_disabled_tasks": ["disabled"],
                                           "mixed": {"agents": ["Claude", "Codex"], "instruction": "MIXED_SENTINEL"},
                                           "single": {"agent": "Claude", "instruction": "CLAUDE_SENTINEL"},
                                           "ignored": {"agent": "Cursor", "instruction": "CURSOR_SENTINEL"},
                                           "disabled": {"agent": "Codex", "instruction": "DISABLED_SENTINEL"}}),
                               encoding="utf-8")
            with patch_server_multiple(USER_PROFILE_MD=profile, load_json=lambda _: {"projects": [project]},
                                load_local_skills=lambda: [{"name": "unrelated", "description": "oceanography"}],
                                load_all_attachments=lambda: []), patch.object(onboarding, "ROUTING", routing), \
                 patch.object(mcp_bindings, "binding_status", return_value=[
                     {"agent": "Claude", "installed": True}
                 ]) as probe, patch_server("call_llm_with_meta", return_value=(
                     True, json.dumps({"prompt": model_prompt, "selected_skills": []}), "MockModel"
                 )) as model:
                base = {"project_id": project["id"], "channel": "local_cli", "online": True}
                server.WorkbenchHandler.handle_generate_prompt(handler, {**base, "agents": ["Codex"], "lead_agent": "Claude"})
                probe.assert_called_once_with(agent="Codex")
                prompt = model.call_args.args[0]
                for secret in ("PROFILE_SENTINEL", "CURSOR_SENTINEL", "CLAUDE_SENTINEL", "DISABLED_SENTINEL"):
                    self.assertNotIn(secret, prompt)
                self.assertIn("MIXED_SENTINEL", prompt)
                self.assertIn('"agents": ["Codex"]', prompt)
                draft = handler.send_json.call_args.args[1]["prompt"]
                for obsolete in ("MCP", "回执", "使用中文表达", "MIXED_SENTINEL"):
                    self.assertNotIn(obsolete, draft)

                probe.reset_mock()
                server.WorkbenchHandler.handle_generate_prompt(handler, {
                    **base, "agents": ["Codex", "Claude"], "lead_agent": "Claude", "selected_skills": ["manual-only"],
                })
                probe.assert_called_once_with(agent="Claude")
                self.assertIn("CLAUDE_SENTINEL", model.call_args.args[0])
                response = handler.send_json.call_args.args[1]
                self.assertEqual(response["matched_skills"], ["manual-only"])
                self.assertIn("- manual-only", response["prompt"])
                self.assertIn("工作台 MCP 回写", response["prompt"])
                self.assertNotIn("回执｜", response["prompt"])

                server.WorkbenchHandler.handle_generate_prompt(handler, {
                    **base, "agents": ["Codex"], "online": False, "objective": "列出未完成项",
                })
                response = handler.send_json.call_args.args[1]
                self.assertEqual(response["matched_skills"], [])
                self.assertIn("暂无自动匹配", response["prompt"])
                self.assertIn("验收产出", response["prompt"])
                self.assertIn("补充交付要求：列出未完成项", response["prompt"])
                self.assertEqual(response["notice"], "")

                model.return_value = (False, "offline", "")
                with patch_server("channel_blocked_skills", return_value={"blocked"}):
                    server.WorkbenchHandler.handle_generate_prompt(handler, {
                        **base, "channel": "direct_chat", "agents": ["Codex"],
                        "selected_skills": ["manual-only", "BLOCKED"],
                    })
                response = handler.send_json.call_args.args[1]
                self.assertEqual(response["matched_skills"], ["manual-only"])
                self.assertIn("回执｜卡片ID：P-TEST", response["prompt"])
                self.assertTrue(response["notice"])

    def test_prompt_accepts_windows_slashes_and_skill_terms_in_task_prose(self):
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

        handler = Mock(spec=server.WorkbenchHandler)
        step = r"核对 C:\workspace\notes 的关联 Skills 与群聊唤醒说明"
        project = {
            "id": "P-PATH", "name": "检查路径", "goal": "核对关联 Skills 的说明",
            "workspace_dir": r"C:\workspace", "attachments": ["notes.md"],
            "action_graph": {"nodes": [{"id": "N1", "text": step}], "edges": []},
        }
        attachment = {"filename": "notes.md", "local_path": r"D:\资料\notes.md"}
        normalized_step = step.replace("\\", "/")
        prompt = (
            f"一、核心目标\n- {normalized_step}\n"
            "二、必要背景与资料\n- 工作区 C:/workspace\n- 原件 D:/资料/notes.md"
        )
        with patch_server_multiple(load_json=lambda _: {"projects": [project]}, load_local_skills=lambda: [],
                            load_all_attachments=lambda: [attachment], dispatch_mcp_installed=lambda _: False), \
             patch_server("call_llm_with_meta") as model:
            args = {"project_id": "P-PATH", "agents": ["Codex"], "online": True, "channel": "local_cli",
                    "selected_node_ids": ["N1"]}
            variants = ((prompt, True), (prompt.replace("D:/资料/notes.md", "D:/elsewhere/notes.md"), False),
                        (prompt + "\n\n### 三、关联 Skills\n- unrelated", False))
            for rendered, accepted in variants:
                with self.subTest(accepted=accepted, rendered=rendered):
                    model.return_value = True, json.dumps({"prompt": rendered, "selected_skills": []}), "MockModel"
                    server.WorkbenchHandler.handle_generate_prompt(handler, args)
                    status, response = handler.send_json.call_args.args
                    self.assertEqual(status, 200)
                    self.assertEqual(response["model_used"], "MockModel" if accepted else "")
                    self.assertEqual(bool(response["notice"]), not accepted)

    def test_node_updates_and_handoff_save_non_clobbering(self):
        import action_graph
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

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
        with temp_directory() as tmp:
            tpath = Path(tmp)
            pjson = tpath / "ACTIVE_PROJECTS.json"
            pmd = tpath / "ACTIVE_PROJECTS.md"
            hdir = tpath / "handoff"
            pjson.write_text(json.dumps({"projects": [{
                "id": "P-HO", "name": "HO", "status": "in_progress",
                "action_graph": graph, "next_actions": ["step 1", "step 2"], "blockers": ["existing blk"],
            }]}), encoding="utf-8")
            with patch_server_multiple(
                PROJECTS_JSON=pjson, PROJECTS_MD=pmd, HANDOFF_DIR=hdir,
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

        with temp_directory() as tmp:
            with patch.multiple(onboarding, CONFIG=Path(tmp)), \
                    patch.object(onboarding, "_use_dpapi", return_value=False):
                onboarding.save_credential("Gemini", "secret-key-posix")
                self.assertEqual(onboarding.credential("Gemini"), "secret-key-posix")
                self.assertTrue((Path(tmp) / "credentials.local.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
