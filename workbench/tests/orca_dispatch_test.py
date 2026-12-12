"""Orca dispatch contract tests with synthetic CLI responses and isolated history."""

import io
import json
import re
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from urllib.request import urlopen
from unittest.mock import Mock, patch

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
os.environ.setdefault("WORKBENCH_MODE", "test")

from workspace_temp import temp_directory
from live_server import legacy_page
from split_patch import patch_server
import store_fixtures
import dispatch_adapters as dispatch
import dispatch_grants
import dispatch_history as history
import orca_dispatch as orca
import server
import workbench_tool
from wechat_diagnostics import redact_log


WORKSPACE = {"id": "repo::C:/workspace", "path": "C:/workspace", "displayName": "Active", "branch": "refs/heads/topic"}
LAUNCH = {"outcome": {"kind": "structured", "handle": "chat-123"}, "receipt": {"detail": "Native chat preference"}}
BODY = {"channel": "orca", "project_id": "TEST", "lead_agent": "Codex",
        "orca_worktree": f"id:{WORKSPACE['id']}", "prompt": "完整\n任务", "client_key": "one"}


class OrcaDispatchTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(temp_directory()))
        self.envelopes = directory / "envelopes"
        stack.enter_context(patch.object(orca.shutil, "which", return_value="orca.exe"))
        stack.enter_context(patch.multiple(dispatch, TEST_MODE=False, DISPATCH_ENVELOPES_DIR=self.envelopes,
                                         _IDEMPOTENCY_CACHE={}))
        stack.enter_context(store_fixtures.isolated_store(directory / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", directory / "runtime"))
        stack.enter_context(patch.multiple(history, DISPATCH_LOGS_DIR=directory / "history"))
        self.cli = stack.enter_context(patch.object(orca.subprocess, "run", side_effect=self.cli_response))

    def cli_response(self, command, **_kwargs):
        self.assertEqual(_kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        verb = command[1:3]
        if verb == ["agent", "installed"]:
            result = {"agents": [{"id": "codex"}, {"id": "antigravity"}, {"id": "dsh"}]}
        elif verb == ["worktree", "list"]:
            result = {"worktrees": [WORKSPACE, {**WORKSPACE, "id": "archived", "isArchived": True}]}
        elif verb == ["agent", "launch"]:
            self.assertEqual(len(list(self.envelopes.glob("*.md"))), 1)
            result = {"launch": LAUNCH}
        else:
            self.fail(f"Unexpected CLI call: {command}")
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "result": result}), "")

    def launch_command(self):
        return self.cli.call_args.args[0]

    def launch_token(self):
        command = self.launch_command()
        return re.search(r"pwg_[A-Za-z0-9_-]+", command[command.index("--prompt") + 1]).group(0)

    @contextmanager
    def service(self):
        with server.WorkbenchServer(("127.0.0.1", 0), server.WorkbenchHandler) as http:
            port = http.server_address[1]
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                with patch("dispatch_brief.PORT", port), patch_server("PORT", port):
                    yield port
            finally:
                http.shutdown()
                worker.join()

    def test_orca_writeback_and_settlement(self):
        store_fixtures.seed(projects={"projects": [{"id": "TEST", "name": "Card"}]})
        with self.service() as port:
            status, launch = dispatch.dispatch_unified(BODY)
            self.assertEqual(status, 200)
            dispatch_id = launch["dispatch_id"]
            token = self.launch_token()
            command = self.launch_command()
            self.assertIn(str(port), command[command.index("--prompt") + 1])
            for name, args in (("append_progress", {"progress": "Checked"}),
                               ("end_dispatch", {"summary": "Checked"})):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(workbench_tool.main([
                        "--token", token, "--port", str(port), "call", name, "--args", json.dumps(args),
                    ]), 0)
                self.assertTrue(json.loads(out.getvalue())["ok"])
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(workbench_tool.main([
                    "--token", token, "--port", str(port), "call", "read_card",
                ]), 1)
            self.assertEqual(json.loads(err.getvalue())["code"], "grant_ended")
            with urlopen(f"http://127.0.0.1:{port}/api/dispatch/status?"
                         f"project_id=TEST&dispatch_id={dispatch_id}", timeout=5) as response:
                payload = json.load(response)
                self.assertEqual((payload["state"], payload["output"]), ("done", "Checked"))
        self.assertEqual(dispatch.read_dispatch_status("TEST", dispatch_id)[1]["state"], "done")
        record = history.read_dispatch_history("TEST")[0]
        self.assertEqual(record["outcome"]["last_summary"], "Checked")
        (report,) = store_fixtures.default_store().list_verifications(card_id="TEST", dispatch_id=dispatch_id)
        self.assertEqual(report["summary"], "Checked")

    def test_user_end_is_card_scoped_idempotent_and_revokes_the_grant(self):
        store_fixtures.seed(projects={"projects": [{"id": "TEST", "name": "Card"}]})
        _, launch = dispatch.dispatch_unified(BODY)
        dispatch_id, token = launch["dispatch_id"], self.launch_token()
        self.assertEqual(dispatch.end_orca_dispatch("OTHER", dispatch_id)[0], 404)
        with self.service() as port, sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = legacy_page(browser)
                page.goto(f"http://127.0.0.1:{port}/#/card/TEST?dispatch")
                page.get_by_role("button", name="派单历史").click()
                page.get_by_role("button", name="查看派单日志").click()
                end = page.get_by_role("button", name="结束 Orca 派单")
                expect(end).to_be_enabled()
                end.click()
                expect(end).to_have_count(0)
                expect(page.get_by_role("region", name="派单历史")).to_contain_text("已关闭")
            finally:
                browser.close()
        self.assertEqual(dispatch.end_orca_dispatch("TEST", dispatch_id), (200, {"ok": True, "state": "closed"}))
        self.assertEqual(dispatch.read_dispatch_status("TEST", dispatch_id)[1]["state"], "closed")
        activity = store_fixtures.default_store().list_activity(card_id="TEST", entity="dispatch")
        self.assertEqual([(row["action"], row["actor"]["kind"]) for row in activity], [("ended", "user")])
        with self.assertRaises(dispatch_grants.ToolError) as error:
            dispatch_grants.default_grants().execute(token, "read_card", {})
        self.assertEqual(error.exception.code, "grant_ended")

    def test_orca_grant_expiry_rejects_new_and_repeated_calls(self):
        store_fixtures.seed(projects={"projects": [{"id": "TEST", "name": "Card"}]})
        _, launch = dispatch.dispatch_unified(BODY)
        grants, token = dispatch_grants.default_grants(), self.launch_token()
        grants.execute(token, "append_progress", {"progress": "Once"}, "once")
        with patch("workbench_runtime.clock", return_value=Mock(time=lambda: grants.lookup(token).expires_at)):
            self.assertEqual(dispatch.read_dispatch_status("TEST", launch["dispatch_id"])[1]["state"], "expired")
            for call_id in ("once", "new"):
                with self.assertRaises(dispatch_grants.ToolError) as error:
                    grants.execute(token, "append_progress", {"progress": "Once"}, call_id)
                self.assertEqual(error.exception.code, "grant_expired")

    def test_options_omit_archived_and_map_installed_agents(self):
        options = orca.choices()
        self.assertEqual(options["agents"], ["Antigravity", "Codex", "DeepSeek"])
        self.assertEqual(options["worktrees"], [{"selector": BODY["orca_worktree"], "name": "Active",
                                                 "path": WORKSPACE["path"], "branch": "topic"}])

    def test_codex_model_effort_focus_and_concurrent_idempotency(self):
        accounts = Mock()
        body = {**BODY, "model": "gpt-test", "effort": "high", "orca_focus": True, "generated_prompt": "原生成稿"}
        with ThreadPoolExecutor(2) as workers:
            first, second = workers.map(lambda _: dispatch.dispatch_unified(body, Mock(accounts=accounts)), range(2))
        self.assertEqual(first[0], 200)
        self.assertEqual(first[1]["orca_launch"], LAUNCH)
        self.assertEqual(second[1], {**first[1], "idempotent": True})
        accounts.validate.assert_called_once_with("Codex", "", "gpt-test", "high")
        self.assertEqual(self.cli.call_count, 3)
        cmd = self.launch_command()
        self.assertEqual(cmd[cmd.index("--model"):cmd.index("--focus")], ["--model", "gpt-test", "--effort", "high"])
        self.assertNotIn("--surface", cmd)
        sent = cmd[cmd.index("--prompt") + 1]
        self.assertTrue(sent.startswith(BODY["prompt"]))
        token = re.search(r"pwg_[A-Za-z0-9_-]+", sent).group(0)
        rows = history.read_dispatch_history("TEST")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["orca"]["launch"], LAUNCH)
        self.assertEqual(rows[0]["generated_prompt"], "原生成稿")
        self.assertEqual(rows[0]["final_prompt"], redact_log(sent.replace(token, dispatch_grants.GRANT_PLACEHOLDER)))
        self.assertEqual(redact_log(Path(first[1]["envelope_path"]).read_text(encoding="utf-8")), rows[0]["final_prompt"])
        grant = dispatch_grants.default_grants().lookup(token)
        self.assertEqual((grant.card_id, grant.agent, grant.state(dispatch_grants.GrantStore._now())),
                         ("TEST", "Codex", "active"))
        self.assertNotIn(token, dispatch_grants.default_grants().path.read_text(encoding="utf-8"))
        self.assertEqual(dispatch.read_dispatch_status("TEST", rows[0]["id"])[1]["state"], "launched")

    def test_antigravity_slug_only(self):
        accounts = Mock()
        body = {**BODY, "lead_agent": "Antigravity", "model": "gemini-4-neon-low"}
        status, _ = dispatch.dispatch_unified(body, Mock(accounts=accounts))
        self.assertEqual(status, 200)
        cmd = self.launch_command()
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon-low")
        self.assertNotIn("--effort", cmd)
        self.assertNotIn("--focus", cmd)

    def test_deepseek_default_model_uses_dsh_without_model_or_effort(self):
        self.assertEqual(dispatch.dispatch_unified({**BODY, "lead_agent": "DeepSeek"})[0], 200)
        cmd = self.launch_command()
        self.assertEqual(cmd[cmd.index("--agent") + 1], "dsh")
        self.assertNotIn("--model", cmd)
        self.assertNotIn("--effort", cmd)

    def test_registers_unlisted_execution_directory_once_and_launches_there(self):
        directory = self.envelopes.parent / "execution"
        directory.mkdir()
        commands = []
        registered = {"id": f"repo::{directory}", "path": str(directory), "displayName": "Execution"}

        def response(command, **kwargs):
            commands.append(command[1:3])
            if command[1:3] == ["repo", "add"]:
                self.assertEqual(command[3:7], ["--path", str(directory.resolve()), "--kind", "folder"])
                return subprocess.CompletedProcess(command, 0, '{"ok": true, "result": {}}', "")
            if command[1:3] == ["worktree", "list"] and ["repo", "add"] in commands:
                return subprocess.CompletedProcess(
                    command, 0, json.dumps({"ok": True, "result": {"worktrees": [registered]}}), "",
                )
            return self.cli_response(command, **kwargs)

        self.cli.side_effect = response
        body = {**BODY, "orca_worktree": "", "workspace_dir": str(directory)}
        first = dispatch.dispatch_unified(body)
        self.assertEqual(first[0], 200)
        self.assertTrue(dispatch.dispatch_unified(body)[1]["idempotent"])
        self.assertEqual(commands, [["agent", "installed"], ["worktree", "list"],
                                    ["repo", "add"], ["worktree", "list"], ["agent", "launch"]])
        cmd = self.launch_command()
        self.assertEqual(cmd[cmd.index("--worktree") + 1], f"id:{registered['id']}")
        self.assertEqual(history.read_dispatch_history("TEST")[0]["workspace_dir"], "[path]")

    def test_registration_timeout_rechecks_directory_without_resubmitting(self):
        directory = self.envelopes.parent.resolve()
        (directory / ".git").write_text("gitdir: mock", encoding="utf-8")
        workspace = {"selector": "id:recovered", "path": str(directory)}
        with patch.object(orca, "worktrees", side_effect=[[], [workspace]]), \
                patch.object(orca, "_run", side_effect=orca.OrcaError("lost reply")) as add:
            self.assertEqual(orca.resolve_workspace("", str(directory)), workspace)
        add.assert_called_once()
        self.assertIn("git", add.call_args.args[0])

    def test_rejections_do_not_launch_or_create_envelopes(self):
        for fields in ({"lead_agent": "Claude"}, {"lead_agent": "ChatGPT"}, {"orca_worktree": "new-child"},
                       {"orca_worktree": "id:archived"}, {"effort": "high"},
                       {"model": "no-such-model"}, {"model": "deepseek-v4-pro", "effort": "n/a",
                                                    "lead_agent": "DeepSeek"},
                       {"lead_agent": "Antigravity", "model": "gemini-4-neon-low", "effort": "low"}):
            with self.subTest(fields=fields):
                status, result = dispatch.dispatch_unified({**BODY, **fields})
                self.assertEqual(status, 400)
                self.assertTrue(result["error"])
        self.assertFalse(any(call.args[0][1:3] == ["agent", "launch"] for call in self.cli.call_args_list))
        self.assertFalse(self.envelopes.exists())

    def test_unknown_launch_is_recorded_and_not_rerun_on_retry(self):
        def missing_reply(command, **kwargs):
            if command[1:3] == ["agent", "launch"]:
                raise subprocess.TimeoutExpired(command, 60)
            return self.cli_response(command, **kwargs)

        self.cli.side_effect = missing_reply
        self.assertEqual(dispatch.dispatch_unified(BODY)[0], 502)
        status, result = dispatch.dispatch_unified(BODY)
        self.assertEqual(status, 502)
        self.assertTrue(result["idempotent"])
        self.assertEqual(self.cli.call_count, 3)
        self.assertIn("待确认", history.read_dispatch_history("TEST")[0]["orca"]["error"])

    def test_rejected_launch_revokes_grant_and_redacts_echoed_error(self):
        def rejected(command, **kwargs):
            if command[1:3] != ["agent", "launch"]:
                return self.cli_response(command, **kwargs)
            output = {"ok": False, "error": {"code": "invalid_argument", "message": command[command.index("--prompt") + 1]}}
            return subprocess.CompletedProcess(command, 1, json.dumps(output), "")

        self.cli.side_effect = rejected
        status, response = dispatch.dispatch_unified(BODY)
        self.assertEqual(status, 400)
        cmd = self.launch_command()
        token = re.search(r"pwg_[A-Za-z0-9_-]+", cmd[cmd.index("--prompt") + 1]).group(0)
        grant = dispatch_grants.default_grants().lookup(token)
        self.assertEqual(grant.state(dispatch_grants.GrantStore._now()), "ended")
        self.assertNotIn(token, json.dumps(response))
        self.assertNotIn(token, json.dumps(history.read_dispatch_history("TEST")))

    def test_long_prompt_delivered_by_envelope(self):
        prompt = "长任务" * 50000
        status, result = dispatch.dispatch_unified({**BODY, "prompt": prompt})
        self.assertEqual(status, 200)
        cmd = self.launch_command()
        self.assertIn(result["envelope_path"], cmd[cmd.index("--prompt") + 1])
        sent = cmd[cmd.index("--prompt") + 1]
        token = re.search(r"pwg_[A-Za-z0-9_-]+", sent).group(0)
        row = history.read_dispatch_history("TEST")[0]
        self.assertEqual(row["transport_prompt"], redact_log(sent.replace(token, dispatch_grants.GRANT_PLACEHOLDER)))
        self.assertNotIn(result["envelope_path"], row["transport_prompt"])
        self.assertTrue(row["final_prompt"].startswith(prompt))
        self.assertEqual(redact_log(Path(result["envelope_path"]).read_text(encoding="utf-8")), row["final_prompt"])

    def test_test_mode_blocks_launch(self):
        with patch.object(dispatch, "TEST_MODE", True):
            self.assertEqual(dispatch.dispatch_unified(BODY)[0], 403)
        self.cli.assert_not_called()

    def test_generated_prompt_keeps_orca_instructions_after_online_rewrite(self):
        import server
        from split_patch import patch_server, patch_server_multiple  # noqa: E402

        store_fixtures.seed(projects={"projects": [{"id": "TEST", "name": "Card", "goal": "Goal",
                                                   "completion_criteria": "Record findings",
                                                   "action_graph": {"nodes": [{"id": "N1", "text": "Check evidence"}]}}]})
        suggestions = {"task_wording": "Check the deliverables.", "selected_skills": [],
                       "assignments": {"Codex": "Verify the evidence.", "DeepSeek": "Prepare a checklist."}}
        with patch_server_multiple(load_local_skills=lambda: [], load_all_attachments=lambda: []), \
                patch_server("call_llm_with_meta", return_value=(True, json.dumps(suggestions), "mock")):
            for online in (False, True):
                handler = Mock()
                server.WorkbenchHandler.handle_generate_prompt(
                    handler, {"channel": "orca", "agents": ["Codex", "DeepSeek"], "online": online,
                              "project_id": "TEST", "plan_mode": True, "selected_node_ids": ["N1"]},
                )
                status, response = handler.send_json.call_args.args
                self.assertEqual(status, 200)
                self.assertEqual(response["model_used"], "mock" if online else "")
                self.assertNotIn("固定格式回执模板", response["prompt"])
                self.assertNotIn("[回执｜卡片ID", response["prompt"])
                self.assertIn("$orchestration", response["prompt"])
                self.assertIn("用户批准方案后才可启动分工", response["prompt"])
                self.assertEqual(response["brief"]["template"], "lead")
                self.assertIn("DeepSeek", response["prompt"])
        self.assertEqual(response["prompt"].count("【工作台工具授权】"), 1)
        self.assertIn(response["brief"]["writeback"], response["prompt"])
        status, result = dispatch.dispatch_unified({
            **BODY, "prompt": response["prompt"], "generated_prompt": response["prompt"],
            "brief": response["brief"], "validation": response["validation"], "selected_node_ids": ["N1"],
        })
        self.assertEqual(status, 200, result)
        cmd = self.launch_command()
        sent = cmd[cmd.index("--prompt") + 1]
        token = re.search(r"pwg_[A-Za-z0-9_-]+", sent).group(0)
        self.assertEqual(sent.replace(token, dispatch_grants.GRANT_PLACEHOLDER), response["prompt"])
        self.assertEqual(dispatch_grants.default_grants().lookup(token).step_ids, ("N1",))
        row = history.read_dispatch_history("TEST")[0]
        self.assertEqual(row["final_prompt"], redact_log(response["prompt"]))
        self.assertEqual(row["brief"], redact_log(response["brief"]))
        self.assertNotIn(token, json.dumps(row))


if __name__ == "__main__":
    unittest.main()
