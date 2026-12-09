"""Exercise card coordination across the session boundary without providers."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dispatch_coordination import DispatchCoordination
from session_manager import _chat_output
from workbench_runtime import FakeClock, Runtime


class ChatOutputTest(unittest.TestCase):
    def test_keeps_public_progress_and_final_reply_distinct(self):
        raw = b'\n'.join([
            b'{"type":"item.completed","item":{"type":"reasoning","text":"private"}}',
            b'{"type":"item.completed","item":{"type":"agent_message","text":"checking"}}',
            b'{"type":"item.completed","item":{"type":"agent_message","text":"result"}}',
        ])
        self.assertEqual(("result", "", "", ["checking"]), _chat_output(raw))

    def test_dsh_thinking_and_text_deltas_do_not_duplicate_final_reply(self):
        raw = b'\n'.join([
            b'{"type":"thinking","text":"private"}',
            b'{"type":"text","text":"result"}',
            b'{"type":"final","text":"result"}',
        ])
        self.assertEqual(("result", "", "", []), _chat_output(raw))


class DispatchCoordinationTest(unittest.TestCase):
    request_id = "a" * 32

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.sessions = Mock(stopping=False)
        self.sessions.start_session.side_effect = lambda *args, **kwargs: {
            "session_id": f"session-{self.sessions.start_session.call_count}", "state": "running",
        }
        self.sessions.get_session.side_effect = lambda key: {"session_id": key, "state": "done"}
        self.sessions.get_settled_outcome.return_value = {"state": "done", "last_summary": "worker result"}
        # Fake clock + manual scheduler: coordination phases run only in settled(), in this
        # thread, so no state is read half-way and nothing writes after tearDown (#27).
        self.runtime = Runtime(FakeClock(), manual=True)
        self.addCleanup(self.runtime.stop)
        self.coordination = DispatchCoordination(self.sessions, self.root, self.runtime)

    def start(self, *, plan_mode=False, scope_context="", prompt="goal"):
        return self.coordination.start(self.root, "card", ["chosen"], "Codex",
                                       [("Codex", "code"), ("DeepSeek", "research")],
                                       prompt, self.request_id, True,
                                       scope_context=scope_context, plan_mode=plan_mode)

    def settled(self):
        self.runtime.scheduler.run_pending()
        self.assertEqual([], self.runtime.scheduler.pending())
        job = self.coordination.get(self.request_id)
        self.assertIn(job["state"], {"awaiting_review", "awaiting_plan", "blocked", "interrupted"})
        return job

    def test_starts_coordinator_first_and_returns_worker_results(self):
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[{"number":2,"instruction":"research the topic"},'
                      '{"number":1,"instruction":"write the code"}]}'}],
            [{"reply": '{"summary":"ready for review"}'}],
        ]
        original = self.start()
        job = self.settled()
        self.assertEqual("awaiting_review", job["state"])
        self.assertEqual("ready for review", job["summary"])
        launches = self.sessions.start_session.call_args_list
        self.assertEqual(["Codex", "DeepSeek", "Codex"], [call.args[0] for call in launches])
        for launch in launches[1:]:
            self.assertEqual(["chosen"], launch.kwargs["node_ids"])
            self.assertTrue(launch.kwargs["isolate_worktree"])
        self.assertIn("worker result", self.sessions.continue_session.call_args.args[1])
        self.assertEqual(original["session_id"], self.start()["session_id"])
        self.assertEqual(3, self.sessions.start_session.call_count)

    def test_worker_prompt_combines_instruction_dispatch_prompt_baseline_and_scope(self):
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[{"number":1,"instruction":"write the code"}]}'}],
            [{"reply": '{"summary":"ready"}'}],
        ]
        self.start(scope_context="SCOPE", prompt="ENVELOPE")
        self.settled()
        prompt = self.sessions.start_session.call_args_list[1].args[2]
        self.assertIn("write the code", prompt)
        self.assertIn("本次交付基准（原分工）：\ncode", prompt)
        self.assertIn("ENVELOPE", prompt)
        self.assertIn("SCOPE", prompt)

    def test_missing_instruction_blocks_before_launching(self):
        self.sessions.get_conversation.return_value = [{"reply": '{"start":[{"number":1}]}'}]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.assertEqual(1, self.sessions.start_session.call_count)

    def test_prose_with_braces_is_not_treated_as_protocol(self):
        self.sessions.get_conversation.return_value = [
            {"reply": '好的，示例是 {"start":[{"number":1,"instruction":"x"}]}'}]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.assertEqual(1, self.sessions.start_session.call_count)

    def test_never_executes_an_unapproved_assignment(self):
        self.sessions.get_conversation.return_value = [
            {"reply": '{"start":[{"number":1,"instruction":"a"},{"number":3,"instruction":"c"}]}'}]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.assertEqual(1, self.sessions.start_session.call_count)

    def test_plan_mode_waits_for_approval_and_then_launches(self):
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"plan":[{"number":1,"instruction":"do code"},'
                      '{"number":2,"instruction":"do research"}],"summary":"the plan"}'}],
            [{"reply": '{"summary":"done now"}'}],
        ]
        self.start(plan_mode=True)
        job = self.settled()
        self.assertEqual("awaiting_plan", job["state"])
        self.assertEqual("the plan", job["plan_summary"])
        self.assertEqual(1, self.sessions.start_session.call_count)
        self.assertEqual("do research", job["plan"][1]["instruction"])
        self.coordination.approve_plan(self.request_id)
        job = self.settled()
        self.assertEqual("awaiting_review", job["state"])
        self.assertTrue(self.sessions.continue_session.call_args.kwargs["plan_mode"])
        self.assertEqual(["Codex", "Codex", "DeepSeek"],
                         [call.args[0] for call in self.sessions.start_session.call_args_list])
        prompts = [call.args[2] for call in self.sessions.start_session.call_args_list[1:]]
        self.assertIn("do code", prompts[0])
        self.assertIn("do research", prompts[1])

    def test_plan_edit_overrides_generated_instruction(self):
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"plan":[{"number":1,"instruction":"do code"},'
                      '{"number":2,"instruction":"do research"}],"summary":"the plan"}'}],
            [{"reply": '{"summary":"done"}'}],
        ]
        self.start(plan_mode=True)
        self.settled()
        self.coordination.approve_plan(self.request_id, {"2": "edited research"})
        self.settled()
        prompts = [call.args[2] for call in self.sessions.start_session.call_args_list[1:]]
        self.assertIn("do code", prompts[0])
        self.assertIn("edited research", prompts[1])

    def test_plan_missing_instruction_blocks(self):
        self.sessions.get_conversation.return_value = [{"reply": '{"plan":[{"number":1}],"summary":"s"}'}]
        self.start(plan_mode=True)
        self.assertEqual("blocked", self.settled()["state"])
        self.assertEqual(1, self.sessions.start_session.call_count)

    def test_plan_first_coordination_keeps_the_coordinator_read_only(self):
        self.sessions.get_conversation.return_value = [
            {"reply": '{"plan":[{"number":1,"instruction":"a"},{"number":2,"instruction":"b"}],"summary":"s"}'}]
        self.start(plan_mode=True)
        self.assertEqual("awaiting_plan", self.settled()["state"])
        self.assertTrue(self.sessions.start_session.call_args_list[0].kwargs["plan_mode"])

    def test_retry_preserves_completed_worker_and_restarts_failed_worker(self):
        self.sessions.get_session.side_effect = lambda key: {
            "session_id": key, "state": "done", "native_session_id": "agent-thread",
        }
        self.sessions.get_settled_outcome.side_effect = lambda key: {
            "state": "failed" if key == "session-2" else "done", "last_summary": key,
        }
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[{"number":1,"instruction":"a"},{"number":2,"instruction":"b"}]}'}],
            [{"reply": '{"start":[{"number":1,"instruction":"a2"}]}'}],
            [{"reply": '{"summary":"recovered"}'}],
        ]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.coordination.retry(self.request_id, {"Codex", "DeepSeek"})
        job = self.settled()
        self.assertEqual("awaiting_review", job["state"])
        self.assertEqual(["session-4", "session-3"], [task["session_id"] for task in job["tasks"]])
        sessions = [
            {"session_id": "session-1", "agent": "Codex", "coordination_id": self.request_id},
            *({"session_id": f"session-{number}"} for number in range(2, 6)),
        ]
        self.coordination.label_worker_sessions(sessions)
        self.assertEqual("awaiting_review", sessions[0]["coordination_state"])
        self.assertEqual("session-4", sessions[1]["replaced_by"])
        self.assertEqual(1, sessions[1]["attempt"])
        self.assertEqual(2, sessions[3]["attempt"])
        self.assertEqual("Codex", sessions[3]["coordinated_by"])
        self.assertNotIn("replaced_by", sessions[2])
        self.assertNotIn("coordinated_by", sessions[4])

    def test_finished_worker_is_visible_while_its_peer_is_still_running(self):
        seen, polls = [], []

        def outcome(key):
            if key == "session-2":  # worker 1 is still running on its first two polls
                polls.append(key)
                if len(polls) == 2:  # worker 2 settled during the first poll round
                    seen.append([task["state"] for task in self.coordination.get(self.request_id)["tasks"]])
                if len(polls) <= 2:
                    return None
            return {"state": "done"}

        self.sessions.get_settled_outcome.side_effect = outcome
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[{"number":1,"instruction":"a"},{"number":2,"instruction":"b"}]}'}],
            [{"reply": '{"summary":"ready"}'}],
        ]
        before = self.runtime.clock.monotonic()
        self.start()
        self.assertEqual("awaiting_review", self.settled()["state"])
        self.assertEqual([["running", "done"]], seen)
        # The poll interval elapsed on the fake clock, not in real time.
        self.assertGreater(self.runtime.clock.monotonic(), before)

    def test_plan_first_job_is_not_awaiting_plan_before_the_plan_exists(self):
        self.sessions.get_conversation.return_value = [{"reply": '{"plan":[{"number":1}],"summary":"s"}'}]
        self.start(plan_mode=True)
        self.assertEqual("coordinating", self.coordination.get(self.request_id)["state"])
        self.assertEqual("blocked", self.settled()["state"])

    def test_stopped_runtime_interrupts_instead_of_starting_work(self):
        self.runtime.stop()
        self.sessions.get_conversation.return_value = [{"reply": '{"summary":"s"}'}]
        self.start()
        self.assertEqual("interrupted", self.coordination.get(self.request_id)["state"])

    def test_retry_one_failed_task_does_not_start_its_failed_peer(self):
        self.sessions.get_session.side_effect = lambda key: {
            "session_id": key, "state": "done", "native_session_id": "agent-thread",
        }
        self.sessions.get_settled_outcome.side_effect = lambda key: {
            "state": "failed" if key in {"session-2", "session-3"} else "done",
        }
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[{"number":1,"instruction":"a"},{"number":2,"instruction":"b"}]}'}],
            [{"reply": '{"start":[{"number":1,"instruction":"a2"}]}'}],
        ]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.coordination.retry(self.request_id, {"Codex", "DeepSeek"}, 1)
        job = self.settled()
        self.assertEqual("blocked", job["state"])
        self.assertEqual(["done", "failed"], [task["state"] for task in job["tasks"]])
        self.assertEqual(["session-4", "session-3"], [task["session_id"] for task in job["tasks"]])

    def test_unknown_worker_launch_is_never_retried(self):
        self.sessions.start_session.side_effect = [{"session_id": "coordinator"}, OSError("metadata write failed")]
        self.sessions.get_conversation.return_value = [{"reply": '{"start":[{"number":1,"instruction":"a"}]}'}]
        self.start()
        self.assertEqual("starting", self.settled()["tasks"][0]["state"])
        with self.assertRaisesRegex(RuntimeError, "启动结果未知"):
            self.coordination.retry(self.request_id, {"Codex", "DeepSeek"})
        self.assertEqual(2, self.sessions.start_session.call_count)


if __name__ == "__main__":
    unittest.main()
