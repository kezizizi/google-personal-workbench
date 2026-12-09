"""主导助手分工（#55，ADR 0022）：多助手派单必须指定主导、启动与查询分工、上限 3、禁止嵌套。

全部用仓库内的假助手（fixtures/fake_assistant.py）；不调用任何真实助手、模型或网络。
这里在进程内直接驱动执行器与工具授权；经真实 HTTP 的端到端见 lead_assignment_live_test.py。
"""
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["WORKBENCH_MODE"] = "test"

import builtin_runner  # noqa: E402
import dispatch_grants  # noqa: E402
import store_fixtures  # noqa: E402
from builtin_runner_test import FAKE, PYTHON, card, eventually  # noqa: E402
from workbench_tools import ToolError, mcp_tool_list  # noqa: E402

SLOW = "[[slow]]"


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_directory()))
        stack.enter_context(store_fixtures.isolated_store(self.root / "store"))
        stack.enter_context(patch.object(dispatch_grants, "RUNTIME_DIR", self.root / "runtime"))
        store_fixtures.seed(projects={"projects": [card("P1")]})
        self.store = store_fixtures.default_store()
        self.work = self.root / "work"
        self.work.mkdir()
        self.record = self.root / "record.jsonl"
        stack.enter_context(patch.dict(os.environ, {"FAKE_ASSISTANT_RECORD": str(self.record), "FAKE_SCENARIO": "basic"}))
        self.popen_calls = []

        def popen(command, **kwargs):
            self.popen_calls.append(kwargs)
            return subprocess.Popen(command, **kwargs)

        self.runner = builtin_runner.BuiltinRunner(
            self.store, self.root / "data", port=45124, popen=popen,
            resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(self.runner.shutdown)
        self.grants = dispatch_grants.default_grants()

    # -- 辅助

    def lead(self, directory=None, **kw):
        """一个会一直运行的主导（假助手的 slow 场景），成员为 Claude 与 Codex。"""
        kw.setdefault("team", ["Claude", "Codex"])
        kw.setdefault("lead_agent", "Claude")
        run = self.runner.start("", "P1", str(directory or self.work), "协调 " + SLOW, **kw)
        eventually(lambda: "turn_started" in self.kinds(run["id"]))
        return run

    def kinds(self, run_id):
        return [event["kind"] for event in self.runner.events(run_id)]

    def records(self):
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def mcp_env(self, index):
        """第 index 次 Claude 启动（只有 Claude 的启动带 MCP 配置文件）所带的工作台环境。"""
        def find():
            rows = [row for row in self.records() if "mcp_config" in row] if self.record.exists() else []
            return rows[index] if len(rows) > index else None
        return eventually(find)["mcp_config"]["mcpServers"]["workbench"]["env"]

    def settled(self, run_id, state="done"):
        return eventually(lambda: (run := self.runner.get(run_id))["state"] == state and run)

    def assign(self, lead_id, agent="Claude", instruction="做一件事 " + SLOW, **kw):
        return self.runner.start_assignment(lead_id, agent, instruction, **kw)

    def stop_all(self, lead_id):
        for run in self.runner.dispatch_runs(lead_id):
            if run["state"] == "running":
                try:
                    self.runner.interrupt(run["id"])
                except builtin_runner.RunError:
                    pass  # 主导先停时，分工已被自动停止

    # -- 多助手派单必须指定主导

    def test_multi_assistant_dispatch_requires_a_lead_among_the_members(self):
        with self.assertRaisesRegex(builtin_runner.RunError, "必须指定主导"):
            self.runner.start("", "P1", str(self.work), "x", team=["Claude", "Codex"])
        with self.assertRaisesRegex(builtin_runner.RunError, "必须是本次派单的成员"):
            self.runner.start("", "P1", str(self.work), "x", team=["Claude", "Codex"], lead_agent="Gemini")
        with self.assertRaisesRegex(builtin_runner.RunError, "启动的是主导"):
            self.runner.start("Codex", "P1", str(self.work), "x", team=["Claude", "Codex"], lead_agent="Claude")
        self.assertEqual(self.store.list_runs(), [])
        self.assertFalse(self.popen_calls)

    def test_lead_run_carries_dispatch_identity_and_lead_scope(self):
        lead = self.lead()
        self.assertEqual((lead["role"], lead["agent"], lead["dispatch_id"]), ("lead", "Claude", lead["id"]))
        self.assertEqual(lead["team"], ["Claude", "Codex"])
        scopes = self.mcp_env(0)["WORKBENCH_TOOL_SCOPES"].split(",")
        self.assertIn("dispatch:lead", scopes)
        names = {tool["name"] for tool in mcp_tool_list(scopes)}
        self.assertTrue({"start_assignment", "read_assignments", "end_dispatch"} <= names)
        self.stop_all(lead["id"])

    def test_single_assistant_dispatch_has_no_assignment_tools(self):
        solo = self.runner.start("Claude", "P1", str(self.work), "单人 " + SLOW)
        self.assertEqual(solo["role"], "solo")
        scopes = self.mcp_env(0)["WORKBENCH_TOOL_SCOPES"].split(",")
        self.assertFalse({"start_assignment", "read_assignments"} & {tool["name"] for tool in mcp_tool_list(scopes)})
        with self.assertRaises(builtin_runner.RunError):
            self.assign(solo["id"])
        self.stop_all(solo["id"])

    # -- 启动与查询

    def test_lead_starts_assignment_in_same_dispatch_and_directory(self):
        lead = self.lead(step_ids=["S1", "S2"])
        started = self.assign(lead["id"], "Codex", "整理资料 [[basic]]", step_ids=["S2"])
        self.assertTrue(started["ok"])
        child = self.settled(started["assignment_id"])
        self.assertEqual((child["role"], child["agent"], child["dispatch_id"], child["parent_run_id"]),
                         ("assignment", "Codex", lead["id"], lead["id"]))
        self.assertEqual((child["step_ids"], child["instruction"]), (["S2"], "整理资料 [[basic]]"))
        self.assertEqual(Path(self.records()[-1]["cwd"]), self.work.resolve())
        self.assertIn("整理资料", child["prompt"])
        listing = self.runner.dispatch_runs(lead["id"])
        self.assertEqual([run["id"] for run in listing], [lead["id"], child["id"]])
        # 主导的时间线记下了启动了谁、交代了什么，以及结束
        events = self.runner.events(lead["id"])
        begin = next(e for e in events if e["kind"] == "assignment_started")
        self.assertEqual((begin["run_id"], begin["agent"], begin["instruction"], begin["step_ids"]),
                         (child["id"], "Codex", "整理资料 [[basic]]", ["S2"]))
        end = eventually(lambda: next((e for e in self.runner.events(lead["id"]) if e["kind"] == "assignment_ended"), None))
        self.assertEqual((end["run_id"], end["state"]), (child["id"], "done"))
        self.assertIn("收到：", end["text"])
        actions = [entry["action"] for entry in self.store.list_activity(card_id="P1")]
        self.assertIn("assignment_started", actions)
        self.assertIn("assignment_ended", actions)
        self.stop_all(lead["id"])

    def test_read_assignments_returns_results_and_can_wait(self):
        lead = self.lead()
        quick = self.assign(lead["id"], "Codex", "快 [[basic]]")["assignment_id"]
        slow = self.assign(lead["id"], "Claude", "慢 " + SLOW)["assignment_id"]
        eventually(lambda: self.runner.get(quick)["state"] == "done")
        waited = self.runner.read_assignments(lead["id"], quick, wait_seconds=5)
        self.assertEqual([(row["state"], bool(row["result"])) for row in waited["assignments"]], [("done", True)])
        began = time.monotonic()
        partial = self.runner.read_assignments(lead["id"], wait_seconds=1)
        self.assertGreaterEqual(time.monotonic() - began, 0.9)
        states = {row["assignment_id"]: row["state"] for row in partial["assignments"]}
        self.assertEqual(states, {quick: "done", slow: "running"})
        self.assertEqual(partial["running"], 1)
        with self.assertRaises(builtin_runner.RunError):
            self.runner.read_assignments(lead["id"], "run-nope")
        self.runner.interrupt(slow)
        done = self.runner.read_assignments(lead["id"], slow, wait_seconds=5)
        self.assertEqual(done["assignments"][0]["state"], "interrupted")
        self.stop_all(lead["id"])

    def test_assignment_needs_instruction_known_member_and_scoped_steps(self):
        lead = self.lead(step_ids=["S1"])
        with self.assertRaisesRegex(builtin_runner.RunError, "分工指令"):
            self.assign(lead["id"], instruction="   ")
        with self.assertRaisesRegex(builtin_runner.RunError, "成员"):
            self.assign(lead["id"], agent="Gemini")
        with self.assertRaisesRegex(builtin_runner.RunError, "范围"):
            self.assign(lead["id"], step_ids=["S9"])
        self.assertEqual(len(self.runner.dispatch_runs(lead["id"])), 1)
        self.stop_all(lead["id"])

    def test_plan_mode_lead_starts_nothing_until_approved(self):
        lead = self.lead(plan_mode=True)
        with self.assertRaisesRegex(builtin_runner.RunError, "批准"):
            self.assign(lead["id"])
        self.stop_all(lead["id"])

    # -- 主导结束，分工自动停止（#73）

    def test_interrupting_the_lead_stops_running_assignments_and_records_why(self):
        lead = self.lead()
        running = self.assign(lead["id"])["assignment_id"]
        quick = self.assign(lead["id"], "Codex", "快 [[basic]]")["assignment_id"]
        self.settled(quick)
        self.runner.interrupt(lead["id"])
        stopped = self.settled(running, "interrupted")
        self.assertEqual(stopped["state"], "interrupted")
        self.settled(lead["id"], "interrupted")
        end = eventually(lambda: next((e for e in self.runner.events(running) if e["kind"] == "turn_ended" and e.get("interrupted")), None))
        self.assertIn("主导助手被中断", end["text"])
        note = eventually(lambda: next((e for e in self.runner.events(lead["id"]) if e["kind"] == "assignments_stopped"), None))
        self.assertEqual(note["run_ids"], [running])  # 已完成的分工不受影响
        self.assertEqual(self.runner.get(quick)["state"], "done")
        self.assertIn("1 个未结束的分工已自动停止", note["text"])

    def test_lead_exiting_by_itself_stops_assignments_too(self):
        lead = self.runner.start("", "P1", str(self.work), "收尾 [[basic]]", team=["Claude", "Codex"], lead_agent="Claude")
        self.settled(lead["id"])
        # 主导自行结束时手头没有分工：不留多余记录
        self.assertNotIn("assignments_stopped", self.kinds(lead["id"]))
        resumed = self.lead()
        child = self.assign(resumed["id"])["assignment_id"]
        # 主导进程自行退出（崩溃）：状态为失败，分工同样停止
        with self.runner.lock:
            live = self.runner._live[resumed["id"]]
        live.process.kill()
        self.settled(resumed["id"], "failed")
        self.settled(child, "interrupted")
        note = eventually(lambda: next((e for e in self.runner.events(resumed["id"]) if e["kind"] == "assignments_stopped"), None))
        self.assertEqual((note["state"], note["run_ids"]), ("failed", [child]))

    def test_queued_dispatch_starts_only_after_the_lead_and_its_assignments_stop(self):
        lead = self.lead()
        child = self.assign(lead["id"])["assignment_id"]
        waiting = self.runner.start("Codex", "P1", str(self.work), "排队 [[basic]]")
        self.assertEqual(waiting["state"], "queued")
        self.runner.interrupt(lead["id"])
        self.settled(child, "interrupted")
        self.settled(lead["id"], "interrupted")
        self.settled(waiting["id"], "done")  # 目录释放后自动开始，分工被停止不引发排队启动异常

    # -- 上限 3

    def test_at_most_three_assignments_run_at_once(self):
        lead = self.lead()
        ids = [self.assign(lead["id"])["assignment_id"] for _ in range(3)]
        with self.assertRaisesRegex(builtin_runner.RunError, "最多 3 个"):
            self.assign(lead["id"])
        self.assertEqual(len(self.runner.dispatch_runs(lead["id"])), 4)
        self.runner.interrupt(ids[0])
        self.settled(ids[0], "interrupted")
        fourth = self.assign(lead["id"])  # 腾出一个名额后可以再启动
        self.assertEqual(fourth["running_assignments"], 3)
        self.stop_all(lead["id"])

    def test_limit_counts_each_dispatch_separately(self):
        other = self.root / "other"  # 同目录的第二个派单要排队；这里要的是两个都在运行的派单
        other.mkdir()
        first, second = self.lead(), self.lead(other)
        for _ in range(3):
            self.assign(first["id"])
        self.assign(second["id"])  # 另一个派单有自己的名额
        self.stop_all(first["id"])
        self.stop_all(second["id"])

    # -- 禁止嵌套

    def test_assignments_cannot_start_assignments(self):
        lead = self.lead()
        child = self.assign(lead["id"])["assignment_id"]
        with self.assertRaisesRegex(builtin_runner.RunError, "不能再启动分工"):
            self.runner.start_assignment(child, "Codex", "再分一层")
        with self.assertRaisesRegex(builtin_runner.RunError, "不能再启动分工"):
            self.runner.read_assignments(child)
        # 授权层也没有这个范围：分工的令牌连这两个工具都看不到
        scopes = self.mcp_env(1)["WORKBENCH_TOOL_SCOPES"].split(",")
        listed = {tool["name"] for tool in mcp_tool_list(scopes)}
        self.assertFalse({"start_assignment", "read_assignments", "end_dispatch", "ask_user"} & listed)
        token = self.mcp_env(1)["WORKBENCH_GRANT_TOKEN"]
        for name, args in (("start_assignment", {"agent": "Codex", "instruction": "嵌套"}),
                           ("read_assignments", {}), ("end_dispatch", {})):
            with self.assertRaises(ToolError) as caught:
                self.grants.execute(token, name, args)
            self.assertEqual(caught.exception.code, "unknown_tool")
        self.assertEqual(len(self.runner.dispatch_runs(lead["id"])), 2)
        self.stop_all(lead["id"])

    # -- 经工具授权调用

    def test_lead_token_drives_the_tools_and_end_dispatch_stops_assignments(self):
        lead = self.lead()
        token = self.mcp_env(0)["WORKBENCH_GRANT_TOKEN"]
        started = self.grants.execute(token, "start_assignment",
                                      {"agent": "Claude", "instruction": "长任务 " + SLOW}, "call-1")
        again = self.grants.execute(token, "start_assignment",
                                    {"agent": "Claude", "instruction": "长任务 " + SLOW}, "call-1")
        self.assertEqual(again, started)  # 同一调用编号只生效一次
        self.assertEqual(len(self.runner.dispatch_runs(lead["id"])), 2)
        with self.assertRaises(ToolError) as caught:
            self.grants.execute(token, "start_assignment", {"agent": "Codex", "instruction": ""})
        self.assertEqual(caught.exception.code, "invalid_arguments")
        with self.assertRaises(ToolError) as caught:
            self.grants.execute(token, "start_assignment", {"agent": "Gemini", "instruction": "x"})
        self.assertEqual(caught.exception.code, "assignment_rejected")
        listing = self.grants.execute(token, "read_assignments", {})
        self.assertEqual(listing["assignments"][0]["state"], "running")
        child_token = self.mcp_env(1)["WORKBENCH_GRANT_TOKEN"]
        self.assertEqual(self.grants.lookup(child_token).role, "assignment")
        self.grants.execute(token, "end_dispatch", {"summary": "完成"})
        self.settled(started["assignment_id"], "interrupted")
        for secret in (token, child_token):
            self.assertEqual(self.grants.lookup(secret).state(time.time()), "ended")
        self.stop_all(lead["id"])

    def test_assignment_finish_revokes_only_its_own_grant(self):
        lead = self.lead()
        child = self.assign(lead["id"], "Codex", "快 [[basic]]")["assignment_id"]
        self.settled(child)
        lead_token = self.mcp_env(0)["WORKBENCH_GRANT_TOKEN"]
        self.assertEqual(self.grants.lookup(lead_token).state(time.time()), "active")
        self.assertEqual(self.grants.execute(lead_token, "read_assignments", {})["assignments"][0]["state"], "done")
        self.stop_all(lead["id"])

    def test_tokens_are_never_stored_in_run_records_or_events(self):
        lead = self.lead()
        child = self.assign(lead["id"])["assignment_id"]
        tokens = [self.mcp_env(0)["WORKBENCH_GRANT_TOKEN"], self.mcp_env(1)["WORKBENCH_GRANT_TOKEN"]]
        dump = json.dumps([self.store.get_run(lead["id"]), self.store.get_run(child),
                           self.runner.events(lead["id"]), self.runner.events(child)])
        for token in tokens:
            self.assertNotIn(token, dump)
        self.stop_all(lead["id"])

    def test_assignment_processes_start_without_a_console_window(self):
        lead = self.lead()
        self.assign(lead["id"])
        self.assertEqual(len(self.popen_calls), 2)
        for launch in self.popen_calls:
            if os.name == "nt":
                self.assertTrue(launch["creationflags"] & subprocess.CREATE_NO_WINDOW)
            else:
                self.assertTrue(launch["start_new_session"])
        self.stop_all(lead["id"])

    # -- 重启与目录占用的接口

    def test_restart_interrupts_the_whole_dispatch(self):
        lead = self.lead()
        child = self.assign(lead["id"])["assignment_id"]
        self.runner.shutdown()
        again = builtin_runner.BuiltinRunner(self.store, self.root / "data", port=1,
                                             resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(again.shutdown)
        self.assertEqual({again.get(run_id)["state"] for run_id in (lead["id"], child)}, {"interrupted"})

    def test_dispatch_lifecycle_hooks_bracket_the_whole_dispatch(self):
        calls = []
        self.runner._on_dispatch_started = lambda run: calls.append(("start", run["id"]))
        self.runner._on_dispatch_idle = lambda dispatch_id, card_id: calls.append(("idle", dispatch_id))
        lead = self.lead()
        child = self.assign(lead["id"])["assignment_id"]
        self.runner.interrupt(child)
        self.settled(child, "interrupted")
        self.assertEqual(calls, [("start", lead["id"])])  # 主导还在运行，派单没有空闲
        self.runner.interrupt(lead["id"])
        self.settled(lead["id"], "interrupted")
        eventually(lambda: len(calls) == 2)
        self.assertEqual(calls, [("start", lead["id"]), ("idle", lead["id"])])


if __name__ == "__main__":
    unittest.main()
