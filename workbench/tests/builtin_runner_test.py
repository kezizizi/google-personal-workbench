"""内置执行器：事件解析、命令参数、中断、追加、恢复、计划模式与不显示窗口。

全部用仓库内的假助手（fixtures/fake_assistant.py）；不调用任何真实助手、模型或网络。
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
os.environ["WORKBENCH_MODE"] = "test"

import agent_events  # noqa: E402
import builtin_runner  # noqa: E402
import dispatch_grants  # noqa: E402
import store_fixtures  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_assistant.py"
PYTHON = str(Path(sys.base_prefix) / "python.exe") if os.name == "nt" else sys.executable


def eventually(check, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.03)
    raise AssertionError("Condition did not become true")


def card(card_id):
    return {"id": card_id, "name": "Card", "goal": "g", "status": "in_progress",
            "action_graph": {"version": 1, "nodes": [], "edges": []}}


class ParserTests(unittest.TestCase):
    def feed(self, agent, *objects):
        parser = agent_events.EventParser(agent)
        return [event for obj in objects for event in parser.feed(json.dumps(obj))]

    def test_claude_events(self):
        events = self.feed(
            "Claude",
            {"type": "system", "subtype": "init", "session_id": "s1", "permissionMode": "plan"},
            {"type": "assistant", "message": {"content": [
                {"type": "thinking", "thinking": "想"}, {"type": "text", "text": "说"},
                {"type": "tool_use", "id": "a", "name": "Write", "input": {"file_path": "x.py"}},
                {"type": "tool_use", "id": "b", "name": "Bash", "input": {"command": "npm test"}},
                {"type": "tool_use", "id": "c", "name": "Bash", "input": {"command": "ls"}},
                {"type": "tool_use", "id": "d", "name": "mcp__workbench__ask_user", "input": {"question": "?"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "b", "content": [{"type": "text", "text": "boom"}], "is_error": True},
                {"type": "tool_result", "tool_use_id": "c", "content": "a.txt"}]}},
            {"type": "result", "is_error": False, "result": "结论", "session_id": "s1"},
            "not json")
        kinds = [event["kind"] for event in events]
        self.assertEqual(kinds, ["session", "turn_started", "thinking", "message", "file_change", "tool_call",
                                 "tool_call", "question", "test", "tool_result", "turn_ended"])
        self.assertEqual(events[0]["native_id"], "s1")
        self.assertEqual(events[4]["paths"], ["x.py"])
        self.assertIs(events[8]["ok"], False)
        self.assertEqual(events[8]["command"], "npm test")
        self.assertEqual(events[-1]["text"], "结论")

    def test_codex_events(self):
        events = self.feed(
            "Codex",
            {"type": "thread.started", "thread_id": "t1"}, {"type": "turn.started"},
            {"type": "item.completed", "item": {"id": "1", "type": "reasoning", "text": "想"}},
            {"type": "item.started", "item": {"id": "2", "type": "command_execution", "command": "pytest"}},
            {"type": "item.completed", "item": {"id": "2", "type": "command_execution", "command": "pytest",
                                                "exit_code": 1, "aggregated_output": "1 failed"}},
            {"type": "item.completed", "item": {"id": "3", "type": "file_change",
                                                "changes": [{"path": "a", "kind": "add"}, {"path": "b", "kind": "add"}]}},
            {"type": "item.completed", "item": {"id": "4", "type": "agent_message", "text": "完成"}},
            {"type": "turn.failed", "error": {"message": "额度"}})
        self.assertEqual([event["kind"] for event in events],
                         ["session", "turn_started", "thinking", "tool_call", "test", "file_change", "message", "turn_ended"])
        self.assertIs(events[4]["ok"], False)
        self.assertEqual(events[5]["paths"], ["a", "b"])
        self.assertEqual(events[5]["action"], "add")
        self.assertEqual((events[-1]["ok"], events[-1]["text"]), (False, "额度"))

    def test_unsupported_agent(self):
        with self.assertRaises(ValueError):
            agent_events.EventParser("Unknown")


class CommandTests(unittest.TestCase):
    spec = {"command": "py", "args": ["mcp.py"], "env": {"WORKBENCH_PORT": "1", "WORKBENCH_GRANT_TOKEN": "pwg_x"}}

    def test_claude_plan_and_resume(self):
        plan = builtin_runner.claude_command(["claude"], mcp_config=Path("m.json"), plan_mode=True, resume_id="r1")
        self.assertIn("--strict-mcp-config", plan)
        self.assertEqual(plan[plan.index("--permission-mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", plan)
        self.assertEqual(plan[plan.index("--resume") + 1], "r1")
        full = builtin_runner.claude_command(["claude"], mcp_config=Path("m.json"), plan_mode=False)
        self.assertIn("--dangerously-skip-permissions", full)
        self.assertNotIn("--resume", full)

    def test_codex_plan_resume_and_mcp(self):
        plan = builtin_runner.codex_command(["codex"], mcp_spec=self.spec, plan_mode=True, resume_id="t1")
        self.assertEqual(plan[:3], ["codex", "exec", "resume"])
        self.assertIn('sandbox_mode="read-only"', plan)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", plan)
        self.assertEqual(plan[-2:], ["t1", "-"])
        self.assertIn("mcp_servers.workbench.command='py'", plan)
        self.assertIn("mcp_servers.workbench.env={WORKBENCH_PORT='1',WORKBENCH_GRANT_TOKEN='pwg_x'}", plan)
        full = builtin_runner.codex_command(["codex"], mcp_spec=self.spec, plan_mode=False)
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", full)

    def test_windows_gets_no_console(self):
        with patch.object(builtin_runner.os, "name", "nt"), patch.object(
                builtin_runner.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True):
            self.assertEqual(builtin_runner.hidden_window_options(), {"creationflags": 0x08000000})
        with patch.object(builtin_runner.os, "name", "posix"):
            self.assertEqual(builtin_runner.hidden_window_options(), {"start_new_session": True})


class RunnerTests(unittest.TestCase):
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
            self.store, self.root / "data", port=45123, popen=popen,
            resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.addCleanup(self.runner.shutdown)

    def start(self, agent="Claude", **kw):
        return self.runner.start(agent, "P1", str(self.work), "请做一件小事，完成后说明", **kw)

    def settled(self, run_id, state="done"):
        return eventually(lambda: (run := self.runner.get(run_id))["state"] == state and run)

    def kinds(self, run_id):
        return [event["kind"] for event in self.runner.events(run_id)]

    def records(self):
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def test_claude_run_records_timeline_and_hides_window(self):
        run = self.start("Claude")
        done = self.settled(run["id"])
        self.assertEqual(done["native_session_id"], "claude-sess-1")
        kinds = self.kinds(run["id"])
        self.assertEqual(kinds[0], "user_message")
        for expected in ("thinking", "message", "file_change", "test", "tool_result", "turn_ended"):
            self.assertIn(expected, kinds)
        launch = self.popen_calls[0]
        if os.name == "nt":
            self.assertTrue(launch["creationflags"] & subprocess.CREATE_NO_WINDOW)
        else:
            self.assertTrue(launch["start_new_session"])
        record = self.records()[0]
        self.assertIn("--strict-mcp-config", record["argv"])
        self.assertIn("--dangerously-skip-permissions", record["argv"])
        server = record["mcp_config"]["mcpServers"]["workbench"]
        token = server["env"]["WORKBENCH_GRANT_TOKEN"]
        self.assertEqual(server["env"]["WORKBENCH_PORT"], "45123")
        self.assertNotIn(token, " ".join(record["argv"]))
        self.assertNotIn(token, json.dumps(self.store.get_run(run["id"])))
        self.assertEqual(Path(record["cwd"]), self.work.resolve())
        self.assertFalse((self.root / "data" / "runtime" / "runs" / run["id"] / "mcp.json").exists())
        self.assertEqual(dispatch_grants.default_grants().lookup(token).state(time.time()), "ended")

    def test_codex_run_and_plan_mode(self):
        run = self.start("Codex", plan_mode=True)
        self.settled(run["id"])
        argv = self.records()[0]["argv"]
        self.assertIn('sandbox_mode="read-only"', argv)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", argv)
        kinds = self.kinds(run["id"])
        for expected in ("thinking", "tool_call", "test", "file_change", "message", "turn_ended"):
            self.assertIn(expected, kinds)
        self.assertTrue(self.runner.get(run["id"])["plan_mode"])

    def test_brief_placeholder_is_swapped_for_the_turn_token_only_in_the_process(self):
        for agent in ("Claude", "Codex"):
            run = self.runner.start(agent, "P1", str(self.work), f"{dispatch_grants.GRANT_PLACEHOLDER} 简报正文")
            self.settled(run["id"])
            events = self.runner.events(run["id"])
            echoed = next(e["text"] for e in events if e["kind"] == "message")
            self.assertIn("[redacted]", echoed)
            self.assertNotIn(dispatch_grants.TOKEN_PREFIX, json.dumps(events))
            sent = next(e["text"] for e in events if e["kind"] == "user_message")
            self.assertTrue(sent.startswith(dispatch_grants.GRANT_PLACEHOLDER))
            self.assertNotIn(dispatch_grants.TOKEN_PREFIX + "x", sent)

    def test_plan_mode_for_claude(self):
        run = self.start("Claude", plan_mode=True)
        self.settled(run["id"])
        argv = self.records()[0]["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "plan")

    def test_dsh_plan_queues_follow_up_with_a_fresh_grant(self):
        gate = self.root / "release-first-turn"
        os.environ["FAKE_ASSISTANT_GATE"] = str(gate)
        run_id = self.start("dsh", plan_mode=True)["id"]
        eventually(lambda: "turn_started" in self.kinds(run_id))
        self.runner.send(run_id, "继续核查")
        self.assertTrue(self.runner.events(run_id)[-1]["queued"])
        gate.touch()
        done = self.settled(run_id)
        self.assertEqual(done["native_session_id"], "dsh-session")
        self.assertEqual(done["turn_index"], 2)
        first, second = self.records()
        for record in (first, second):
            argv = record["argv"]
            self.assertLess(argv.index("--patch"), argv.index("--json"))
            self.assertEqual(argv[argv.index("--permission-mode") + 1], "read-only")
            self.assertEqual(argv[argv.index("--approval-policy") + 1], "never")
            self.assertEqual(argv[-2:], ["--", "-"])
        self.assertEqual(second["argv"][second["argv"].index("--session-id") + 1], "dsh-session")
        self.assertEqual(second["prompt"], "继续核查")
        self.assert_grants_cleaned(run_id, first["server"]["env"], second["server"]["env"])
        self.assertEqual([e["text"] for e in self.runner.events(run_id) if e["kind"] == "turn_ended"],
                         ["完成", "完成"])
        self.assertTrue({"thinking", "tool_call", "tool_result", "message"} <= set(self.kinds(run_id)))

    def test_dsh_reports_structured_credential_error(self):
        os.environ["FAKE_SCENARIO"] = "fail"
        run_id = self.start("dsh")["id"]
        failed = self.settled(run_id, "failed")
        self.assertIn("MISSING_CREDENTIAL", failed["error"])
        self.assertEqual(self.kinds(run_id).count("turn_ended"), 1)

    def test_agy_plan_streams_events_and_resumes_queued_follow_up(self):
        gate = self.root / "release-first-turn"
        os.environ["FAKE_ASSISTANT_GATE"] = str(gate)
        run_id = self.start("agy", plan_mode=True)["id"]
        eventually(lambda: "message" in self.kinds(run_id))
        self.runner.send(run_id, "继续核查")
        self.assertTrue(self.runner.events(run_id)[-1]["queued"])
        gate.touch()
        self.assertEqual(self.settled(run_id)["native_session_id"], "agy-session")
        first, second = self.records()
        for record in (first, second):
            self.assertEqual(record["argv"], ["acp", "--stdio", "--sandbox"])
            self.assertEqual(record["mode"], "plan")
            self.assertEqual(record["session"]["cwd"], record["cwd"])
        self.assertEqual(first["method"], "session/new")
        self.assertEqual(second["method"], "session/load")
        self.assertEqual(second["session"]["sessionId"], "agy-session")
        self.assertEqual(second["prompt"], "继续核查")
        self.assert_grants_cleaned(run_id, *({entry["name"]: entry["value"] for entry in
                                              record["session"]["mcpServers"][0]["env"]}
                                             for record in (first, second)))
        events = self.runner.events(run_id)
        self.assertEqual([e["text"] for e in events if e["kind"] == "turn_ended"], ["完成", "完成"])
        self.assertIn("thinking", self.kinds(run_id))
        self.assertIn("tool_call", self.kinds(run_id))
        self.assertIn("tool_result", self.kinds(run_id))
        self.assertNotIn("历史消息", [e.get("text") for e in events])

    def assert_grants_cleaned(self, run_id, first, second):
        self.assertNotEqual(first["WORKBENCH_GRANT_TOKEN"], second["WORKBENCH_GRANT_TOKEN"])
        for env in (first, second):
            self.assertEqual(env["WORKBENCH_PORT"], "45123")
            token = env["WORKBENCH_GRANT_TOKEN"]
            self.assertEqual(dispatch_grants.default_grants().lookup(token).state(time.time()), "ended")
            self.assertNotIn(token, json.dumps(self.store.get_run(run_id)))
        self.assertFalse(list((self.root / "data" / "runtime" / "runs" / run_id).glob("mcp.*")))
        for launch in self.popen_calls:
            if os.name == "nt":
                self.assertTrue(launch["creationflags"] & subprocess.CREATE_NO_WINDOW)
            else:
                self.assertTrue(launch["start_new_session"])

    def test_interrupt_then_resume(self):
        os.environ["FAKE_SCENARIO"] = "slow"
        run = self.start("Codex")
        eventually(lambda: "turn_started" in self.kinds(run["id"]))
        pid = self.runner.get(run["id"])["pid"]
        self.assertTrue(pid)
        self.runner.interrupt(run["id"])
        interrupted = self.settled(run["id"], "interrupted")
        self.assertIsNone(interrupted["pid"])
        self.assertTrue(any(event.get("interrupted") for event in self.runner.events(run["id"])))
        os.environ["FAKE_SCENARIO"] = "basic"
        self.runner.resume(run["id"], "接着做")
        self.settled(run["id"])
        resumed = self.records()[-1]["argv"]
        self.assertEqual(resumed[:2], ["exec", "resume"])
        self.assertIn("resume", resumed)
        self.assertEqual(resumed[-2], "codex-thread-1")
        with self.assertRaises(builtin_runner.RunError):
            self.runner.interrupt(run["id"])

    def test_claude_append_reaches_running_process(self):
        os.environ["FAKE_SCENARIO"] = "hold"
        run = self.start("Claude")
        eventually(lambda: "message" in self.kinds(run["id"]))
        self.runner.send(run["id"], "再加一句")
        self.settled(run["id"])
        texts = [event.get("text", "") for event in self.runner.events(run["id"])]
        self.assertTrue(any("追加：再加一句" in text for text in texts))
        self.assertEqual(len(self.records()), 1)  # 同一个进程，没有重启

    def test_codex_queue_delivered_after_turn(self):
        os.environ["FAKE_SCENARIO"] = "basic"
        original = self.runner.resolver
        gate = os.path.join(str(self.root), "gate")
        # 让第一轮在读完 stdin 之后等一个门文件，保证追加发生在运行中
        script = self.root / "gated.py"
        script.write_text(
            "import os,sys,time\n"
            f"gate={gate!r}\n"
            "sys.argv=[sys.argv[0]]+sys.argv[1:]\n"
            "if 'resume' not in sys.argv:\n"
            "    data=sys.stdin.read()\n"
            "    import io\n"
            "    sys.stdin=io.StringIO(data)\n"
            "    while not os.path.exists(gate): time.sleep(0.02)\n"
            f"exec(open({str(FAKE)!r},encoding='utf-8').read())\n", encoding="utf-8")
        self.runner.resolver = lambda agent: [PYTHON, str(script), agent.lower()]
        run = self.start("Codex")
        eventually(lambda: self.runner._live.get(run["id"]))
        queued = self.runner.send(run["id"], "补一句")
        self.assertEqual(queued["pending_count"], 1)
        self.assertNotIn("pending", queued)
        Path(gate).write_text("go", encoding="utf-8")
        eventually(lambda: self.runner.get(run["id"])["turn_index"] == 2)
        self.settled(run["id"])
        self.assertEqual(self.runner.get(run["id"])["pending_count"], 0)
        users = [event["text"] for event in self.runner.events(run["id"]) if event["kind"] == "user_message"]
        self.assertEqual(users[-1], "补一句")
        self.runner.resolver = original

    def test_question_raises_notice_and_flag(self):
        os.environ["FAKE_SCENARIO"] = "question"
        notices = []
        with self.store.changes.attach(__import__("queue").Queue()) as events:
            run = self.start("Claude")
            self.settled(run["id"])
            while not events.empty():
                notices.append(events.get())
        kinds = [(event["type"], event.get("notice")) for event in notices]
        self.assertIn(("run_notice", "question"), kinds)
        self.assertIn(("run_notice", "finished"), kinds)
        self.assertIn("question", self.kinds(run["id"]))

    def test_failure_is_reported(self):
        os.environ["FAKE_SCENARIO"] = "fail"
        run = self.start("Codex")
        failed = self.settled(run["id"], "failed")
        self.assertIn("额度用完", failed["error"])

    def test_restart_marks_running_as_interrupted_and_resumable(self):
        run = {"id": "run-old", "agent": "Claude", "card_id": "P1", "step_ids": [], "workspace_dir": str(self.work),
               "plan_mode": False, "model": "", "effort": "", "state": "running", "native_session_id": "claude-sess-1",
               "turn_index": 1, "pending": [], "awaiting_answer": False, "pid": None, "prompt": "p", "error": "",
               "exit_code": None, "created_at": "t", "updated_at": "t", "finished_at": None}
        self.store.save_run(run)
        again = builtin_runner.BuiltinRunner(self.store, self.root / "data", port=1,
                                             resolver=lambda agent: [PYTHON, str(FAKE), agent.lower()])
        self.assertEqual(again.get("run-old")["state"], "interrupted")
        again.resume("run-old")
        eventually(lambda: again.get("run-old")["state"] == "done")
        self.assertIn("--resume", self.records()[-1]["argv"])
        again.shutdown()

    def test_rejects_bad_input(self):
        with self.assertRaises(builtin_runner.RunError):
            self.runner.start("Unknown", "P1", str(self.work), "x")
        with self.assertRaises(builtin_runner.RunError):
            self.runner.start("Claude", "P1", str(self.work), "  ")
        with self.assertRaises(builtin_runner.RunError):
            self.runner.start("Claude", "P1", str(self.root / "missing"), "x")
        with self.assertRaises(LookupError):
            self.runner.start("Claude", "NOPE", str(self.work), "x")

    def test_test_mode_default_resolver_never_launches_real_assistants(self):
        with self.assertRaises(builtin_runner.RunError):
            builtin_runner.default_resolver("Claude")


if __name__ == "__main__":
    unittest.main()
