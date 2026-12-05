"""Exercise card coordination across the session boundary without providers."""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dispatch_coordination import DispatchCoordination
from session_manager import _chat_output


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
        self.coordination = DispatchCoordination(self.sessions, self.root)

    def start(self):
        return self.coordination.start(self.root, "card", ["chosen"], "Codex",
                                       [("Codex", "code"), ("DeepSeek", "research")],
                                       "goal", self.request_id, True)

    def settled(self):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            job = self.coordination.get(self.request_id)
            if job["state"] in {"awaiting_review", "blocked", "interrupted"}:
                return job
            time.sleep(.02)
        self.fail("Coordination did not settle")

    def test_starts_coordinator_first_and_returns_worker_results(self):
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[2,1]}'}],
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

    def test_never_executes_an_unapproved_assignment(self):
        self.sessions.get_conversation.return_value = [{"reply": '{"start":[1,3]}'}]
        self.start()
        self.assertEqual("blocked", self.settled()["state"])
        self.assertEqual(1, self.sessions.start_session.call_count)

    def test_retry_preserves_completed_worker_and_restarts_failed_worker(self):
        self.sessions.get_session.side_effect = lambda key: {
            "session_id": key, "state": "done", "native_session_id": "agent-thread",
        }
        self.sessions.get_settled_outcome.side_effect = lambda key: {
            "state": "failed" if key == "session-2" else "done", "last_summary": key,
        }
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[1,2]}'}],
            [{"reply": '{"start":[1]}'}],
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
        release = threading.Event()
        self.sessions.get_settled_outcome.side_effect = lambda key: (
            None if key == "session-2" and not release.is_set() else {"state": "done"}
        )
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[1,2]}'}],
            [{"reply": '{"summary":"ready"}'}],
        ]
        self.start()
        try:
            deadline = time.monotonic() + 2
            job = self.coordination.get(self.request_id)
            while job["tasks"][1]["state"] != "done" and time.monotonic() < deadline:
                time.sleep(.02)
                job = self.coordination.get(self.request_id)
            self.assertEqual(["running", "done"], [task["state"] for task in job["tasks"]])
        finally:
            release.set()
            self.settled()

    def test_retry_one_failed_task_does_not_start_its_failed_peer(self):
        self.sessions.get_session.side_effect = lambda key: {
            "session_id": key, "state": "done", "native_session_id": "agent-thread",
        }
        self.sessions.get_settled_outcome.side_effect = lambda key: {
            "state": "failed" if key in {"session-2", "session-3"} else "done",
        }
        self.sessions.get_conversation.side_effect = [
            [{"reply": '{"start":[1,2]}'}],
            [{"reply": '{"start":[1]}'}],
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
        self.sessions.get_conversation.return_value = [{"reply": '{"start":[1]}'}]
        self.start()
        self.assertEqual("starting", self.settled()["tasks"][0]["state"])
        with self.assertRaisesRegex(RuntimeError, "启动结果未知"):
            self.coordination.retry(self.request_id, {"Codex", "DeepSeek"})
        self.assertEqual(2, self.sessions.start_session.call_count)


if __name__ == "__main__":
    unittest.main()
