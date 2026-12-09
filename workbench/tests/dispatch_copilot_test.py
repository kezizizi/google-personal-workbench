"""派单副驾驶（#61）：命令面板里针对当前卡片的派单流程。

模型是 patch 出来的假回复，助手是仓库内的假助手（fixtures/fake_assistant.py）；
不调用任何真实助手、模型或网络，数据在临时目录里。
"""

import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
os.environ.update(WORKBENCH_MODE="test", WORKBENCH_PORT="19128")
sys.path[:0] = [str(ROOT / "workbench"), str(ROOT)]

import builtin_runner  # noqa: E402
import dispatch_grants  # noqa: E402
import inbox  # noqa: E402
import llm_service as llm  # noqa: E402
import run_routes  # noqa: E402
import server  # noqa: E402
import store_fixtures  # noqa: E402
from split_patch import patch_server  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_assistant.py"
PYTHON = str(Path(sys.base_prefix) / "python.exe") if os.name == "nt" else sys.executable


def eventually(check, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.03)
    raise AssertionError("Condition did not become true")


class DispatchCopilotTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.data = Path(stack.enter_context(temp_directory()))
        for name, path in {
            "DATA_DIR": self.data, "BRIEFS_DIR": self.data / "briefs", "WECHAT_DIR": self.data / "wechat",
            "USER_PROFILE_MD": self.data / "00_profile" / "USER_PROFILE.md",
            "CHAT_HISTORY_JSON": self.data / "01_state" / "chat_history.json",
            "MEMORY_MD": self.data / "00_profile" / "MEMORY.md",
        }.items():
            stack.enter_context(patch_server(name, path))
        stack.enter_context(store_fixtures.isolated_store(self.data / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", self.data / "runtime"))
        self.work = self.data / "work"
        self.work.mkdir()
        self.record = self.data / "record.jsonl"
        stack.enter_context(patch.dict(os.environ, {"FAKE_ASSISTANT_RECORD": str(self.record), "FAKE_SCENARIO": "basic"}))
        store_fixtures.seed(projects={"projects": [
            {"id": "paper", "name": "论文初稿", "status": "in_progress", "goal": "写完初稿", "completion_criteria": "三章齐全",
             "workspace_dir": str(self.work), "completed": []},
            {"id": "bare", "name": "没标准的卡", "status": "in_progress", "goal": "做点事", "workspace_dir": str(self.work),
             "completed": []},
            {"id": "nodir", "name": "没目录的卡", "status": "in_progress", "goal": "做点事", "completion_criteria": "做完",
             "completed": []}]})
        self.store = store_fixtures.default_store()
        self.popens = []

        def popen(command, **kwargs):
            self.popens.append(command)
            return subprocess.Popen(command, **kwargs)

        self.runner = builtin_runner.BuiltinRunner(
            self.store, self.data / "runner", port=45124, popen=popen,
            resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(self.runner.shutdown)
        self.handler = Mock(spec=server.WorkbenchHandler)
        self.handler.server = SimpleNamespace(builtin_runner=self.runner)

    def chat(self, calls, context=None, final="好的"):
        tools = [{"id": f"call-{index}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                 for index, (name, args) in enumerate(calls)]
        native = llm.ModelReply("", message={"role": "assistant", "content": None, "tool_calls": tools})
        with patch_server("call_llm_with_meta", side_effect=[(True, native, "fixture"), (True, final, "fixture")]) as call:
            server.WorkbenchHandler.handle_llm_chat(self.handler, {"message": "派单", **({"context": context} if context else {})})
        return self.handler.send_json.call_args.args[1], call

    @staticmethod
    def tool_result(call):
        return json.loads(call.call_args_list[1].kwargs["messages"][-1]["content"])

    def apply(self, proposal, arguments=None):
        item = {"id": proposal["id"], "expected_revision": proposal["revision"], **({"arguments": arguments} if arguments else {})}
        return inbox.apply_proposals(self.store, "apply", [item], lambda: self.runner)[0]

    def propose(self, **arguments):
        reply, call = self.chat([("start_dispatch", {"agent": "Claude", **arguments})], context={"view": "board", "card_id": "paper"})
        return reply["proposals"], call

    def test_dispatch_is_sent_only_after_the_proposal_is_applied(self):
        proposals, call = self.propose(prompt="模型想夹带的提示词", card_revision="伪造")
        self.assertEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual((proposal["tool"], proposal["state"], proposal["card_id"]), ("start_dispatch", "pending", "paper"))
        self.assertIn("论文初稿", proposal["summary"])
        self.assertTrue(self.tool_result(call)["proposed"])
        # 提示词是工作台按简报渲染的，模型传来的被覆盖；提议阶段没有任何运行、没有启动任何进程。
        shown = proposal["arguments"]["prompt"]
        self.assertIn("三章齐全", shown)
        self.assertNotIn("夹带", shown)
        self.assertNotEqual(proposal["arguments"]["card_revision"], "伪造")
        self.assertEqual((self.runner.list(), self.popens), ([], []))
        # 不要：仍然没有运行。
        inbox.apply_proposals(self.store, "dismiss", [{"id": proposal["id"], "expected_revision": proposal["revision"]}])
        self.assertEqual((self.runner.list(), self.popens), ([], []))
        # 重新提议并应用：恰好一次运行，发出的就是提议卡上展示的那份；再应用一次不会再派。
        proposal = self.propose()[0][0]
        shown = proposal["arguments"]["prompt"]
        self.assertEqual(self.runner.list(), [])
        result = self.apply(proposal)
        self.assertTrue(result["ok"], result)
        runs = self.runner.list()
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]["prompt"], runs[0]["card_id"], runs[0]["agent"]), (shown, "paper", "Claude"))
        self.assertFalse(self.apply(proposal)["ok"])
        eventually(lambda: self.runner.get(runs[0]["id"])["state"] == "done")
        self.assertEqual(len(self.runner.list()), 1)
        self.assertEqual(len(self.popens), 1)

    def test_edited_prompt_is_the_one_sent_and_must_stay_valid(self):
        proposal = self.propose()[0][0]
        bad = inbox.apply_proposals(self.store, "apply", [{"id": proposal["id"], "expected_revision": proposal["revision"],
                                                           "arguments": {**proposal["arguments"], "bogus": 1}}], lambda: self.runner)[0]
        self.assertFalse(bad["ok"])
        self.assertEqual(self.runner.list(), [])
        edited = proposal["arguments"]["prompt"] + "\n补充：只改第二章。"
        self.assertTrue(self.apply(proposal, {**proposal["arguments"], "prompt": edited})["ok"])
        self.assertEqual(self.runner.list()[0]["prompt"], edited)

    def test_missing_completion_criteria_makes_no_proposal_and_can_be_filled_by_a_proposal(self):
        context = {"view": "board", "card_id": "bare"}
        reply, call = self.chat([("preview_dispatch", {"agent": "Claude"})], context=context)
        result = self.tool_result(call)
        self.assertEqual(result["missing"], ["completion_criteria"])
        self.assertNotIn("prompt_preview", result)
        reply, call = self.chat([("start_dispatch", {"agent": "Claude"})], context=context)
        self.assertEqual(reply["proposals"], [])
        self.assertEqual(self.tool_result(call)["missing"], ["completion_criteria"])
        # 补齐完成标准也只是一张提议，应用后才写进卡片。
        reply, _ = self.chat([("update_card", {"completion_criteria": "交付三章并通过自查"})], context=context)
        fill = reply["proposals"][0]
        self.assertIn("完成标准", fill["summary"])
        self.assertEqual(self.store.get_card("bare")["completion_criteria"], "")
        self.assertTrue(inbox.apply_proposals(self.store, "apply", [{"id": fill["id"], "expected_revision": fill["revision"]}])[0]["ok"])
        self.assertEqual(self.store.get_card("bare")["completion_criteria"], "交付三章并通过自查")
        reply, call = self.chat([("preview_dispatch", {"agent": "Claude"})], context=context)
        result = self.tool_result(call)
        self.assertEqual(result["missing"], [])
        self.assertIn("交付三章并通过自查", result["prompt_preview"])
        self.assertEqual((self.runner.list(), self.popens), ([], []))  # 预览不派单

    def test_unsupported_agent_missing_directory_and_stale_card_are_refused(self):
        reply, call = self.chat([("start_dispatch", {"agent": "Gemini"})], context={"view": "board", "card_id": "paper"})
        self.assertEqual(reply["proposals"], [])
        self.assertFalse(self.tool_result(call)["ok"])
        reply, call = self.chat([("start_dispatch", {"agent": "Codex"})], context={"view": "board", "card_id": "nodir"})
        self.assertEqual(reply["proposals"], [])
        self.assertIn("工作区目录", self.tool_result(call)["error"])
        proposal = self.propose()[0][0]
        self.store.update_card("paper", {"goal": "改了目标"}, self.store.get_card("paper").get("revision"),
                               __import__("store").Actor(kind="user"))
        result = self.apply(proposal)
        self.assertFalse(result["ok"])
        self.assertIn("已变化", result["error"])
        self.assertEqual(self.runner.list(), [])

    def test_multi_assistant_dispatch_needs_a_lead_and_keeps_the_team(self):
        context = {"view": "board", "card_id": "paper"}
        reply, call = self.chat([("start_dispatch", {"agents": ["Claude", "Codex"]})], context=context)
        self.assertEqual(reply["proposals"], [])
        self.assertIn("主导", self.tool_result(call)["error"])
        reply, call = self.chat([("start_dispatch", {"agents": ["Claude", "Codex"], "lead_agent": "Codex"})], context=context)
        arguments = reply["proposals"][0]["arguments"]
        self.assertEqual((arguments["agents"], arguments["lead_agent"], arguments["agent"]), (["Claude", "Codex"], "Codex", "Codex"))
        self.assertIn("主导", reply["proposals"][0]["summary"])
        self.assertEqual((self.runner.list(), self.popens), ([], []))

    def test_assistant_question_is_answered_in_the_palette_and_reaches_the_assistant(self):
        self.store.update_card("paper", {"goal": "写完初稿 [[question]]"}, self.store.get_card("paper").get("revision"),
                               __import__("store").Actor(kind="user"))
        proposal = self.propose()[0][0]
        run_id = self.apply(proposal)["proposal"]["result"]["id"]
        eventually(lambda: self.runner.get(run_id)["state"] == "done")
        reply, call = self.chat([("summarize_dispatch", {})], context={"view": "board", "card_id": "paper"})
        summary = self.tool_result(call)
        self.assertEqual(summary["run"]["id"], run_id)
        self.assertTrue(summary["run"]["awaiting_answer"])
        self.assertEqual(summary["question"], "用哪个分支？")
        # 面板的回答框走的就是运行接口的 message 操作。
        answered = run_routes.RunRoutes._runs_write(self.runner, {"action": "message", "run_id": run_id, "text": "用 main 分支"})
        self.assertEqual(answered["run"]["id"], run_id)
        eventually(lambda: len([line for line in self.record.read_text(encoding="utf-8").splitlines() if line]) >= 2)
        launches = [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]
        self.assertIn("--resume", launches[1]["argv"])
        events = eventually(lambda: [e for e in self.runner.events(run_id) if e["kind"] == "message" and "用 main 分支" in e["text"]])
        self.assertTrue(events)  # 假助手回显收到的那句话：回答确实送到了助手
        users = [event["text"] for event in self.runner.events(run_id) if event["kind"] == "user_message"]
        self.assertEqual(users[-1], "用 main 分支")

    def test_summary_after_the_dispatch_ends_lists_pending_verifications(self):
        proposal = self.propose()[0][0]
        run_id = self.apply(proposal)["proposal"]["result"]["id"]
        eventually(lambda: self.runner.get(run_id)["state"] == "done")
        actor = __import__("store").Actor(kind="assistant", name="Claude", dispatch_id=run_id)
        self.store.create_verification("paper", {"progress": "第二章写完"}, actor)
        self.store.create_verification("paper", {"progress": "不相关的另一次派单"},
                                       __import__("store").Actor(kind="assistant", name="Claude", dispatch_id="other"))
        reply, call = self.chat([("summarize_dispatch", {"card_id": "current"})], context={"view": "board", "card_id": "paper"})
        summary = self.tool_result(call)
        self.assertEqual(summary["run"]["state"], "done")
        self.assertIn("完成", summary["conclusion"])
        self.assertEqual(len(summary["pending_verifications"]), 1)
        self.assertIn("核验", summary["message"])
        self.assertEqual(self.tool_result(self.chat([("summarize_dispatch", {})], context={"view": "board", "card_id": "bare"})[1])["run"], None)


if __name__ == "__main__":
    unittest.main()
