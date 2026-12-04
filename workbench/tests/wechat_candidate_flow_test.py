"""Exercise the candidate service used by the import and automation endpoints."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import llm_service
from google_sync import GoogleScheduleWriteResult


class CandidateFlowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.addCleanup(patch.stopall)
        patch.multiple(server, PROJECTS_JSON=root / "projects.json", PROJECTS_MD=root / "projects.md",
                       LOCAL_SCHEDULES_JSON=root / "local.json", SCHEDULE_REQUESTS_JSON=root / "requests.json",
                       TEST_MODE=True).start()
        self.category = server.get_categories({})[0]["id"]
        server.atomic_write_json(server.PROJECTS_JSON, {"projects": []})

    def proposal(self, **overrides):
        proposal = {"kind": "task", "mode": "create", "summary": "提交方案", "due_at": "2030-01-08",
                    "category": self.category, **overrides}
        row, = server.register_import_candidates([proposal], "微信", "archive")
        return row["id"]

    def change(self, candidate, action, edits=None, **kwargs):
        revision = server.load_import_candidates()[candidate]["revision"]
        return server.change_import_candidate(candidate, action, edits or {}, revision=revision, **kwargs)

    def test_candidate_acceptance_creates_one_source_and_no_card(self):
        with patch.object(server, "google_tasks_available", return_value=False):
            candidate = self.proposal()
            results = [self.change(candidate, "accept", {}) for _ in range(2)]
            self.assertEqual(results[0]["result"], results[1]["result"])
            self.assertEqual(len(server.load_local_schedules()), 1)
            self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"], [])
            reverted = self.change(candidate, "withdraw", {"confirmed": True})
            self.assertEqual(reverted["state"], "pending")
            self.assertEqual(server.load_local_schedules(), [])

    def test_undated_wechat_task_uses_the_cited_message_day(self):
        line = "- [2030-01-05 09:10:00] Colleague: submit the proposal"
        more = "- [2030-01-06 12:00:00] Colleague: follow up in the group"
        analyzed = {"kind": "task", "mode": "create", "summary": "Submit the proposal",
                    "due_at": "", "evidence": line}
        with patch.object(llm_service, "_proposal_context", return_value={}), \
                patch.object(llm_service, "_proposal_prompt", return_value="prompt"), \
                patch.object(llm_service, "_analyze_chunk", return_value=(True, [analyzed], "", "model")):
            result = llm_service.analyze_text_to_proposals(f"{line}\n{more}", "微信增量采集记录")
        proposal, = result["proposals"]
        self.assertEqual(proposal["due_at"], "2030-01-05")
        self.assertTrue(proposal["date_from_message"])

    def test_google_destination_and_board_category_are_independent(self):
        candidate = self.proposal(container_id="tasklist-x")
        with patch.object(server, "google_tasks_available", return_value=True), \
                patch.object(server, "google_containers", return_value={"tasklists": [{"id": "tasklist-x", "title": "External list"}]}), \
                patch.object(server, "write_google_schedule", return_value=GoogleScheduleWriteResult(
                    "synced", "remote-task", "tasklist-x", "External list")) as write, \
                patch.object(server, "project_google_schedule_write", return_value={"id": "remote-task"}):
            result = self.change(candidate, "accept", {})["result"]
        request, = write.call_args.args
        self.assertEqual((request["category"], request["container_id"]), (self.category, "tasklist-x"))
        self.assertEqual(result["id"], "remote-task")
        self.assertEqual(result["sync_state"], "synced")
        self.assertEqual(server.load_local_schedules(), [])
        self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"], [])

    def test_activity_uses_the_selected_google_calendar(self):
        candidate = self.proposal(kind="event", due_at="", start_at="2030-01-08", end_at="2030-01-09",
                                  container_id="cal-x")
        with patch.object(server, "get_gcalendar_bin", return_value="calendar-test"), \
                patch.object(server, "google_containers", return_value={"calendars": [{"id": "cal-x", "name": "External calendar"}]}), \
                patch.object(server, "write_google_schedule", return_value=GoogleScheduleWriteResult(
                    "synced", "remote-event", "cal-x", "External calendar")) as write, \
                patch.object(server, "project_google_schedule_write", return_value={"id": "remote-event"}):
            result = self.change(candidate, "accept", {})["result"]
        request, = write.call_args.args
        self.assertEqual((request["kind"], request["category"], request["container_id"]),
                         ("event", self.category, "cal-x"))
        self.assertEqual(result["id"], "remote-event")

    def test_task_deadline_time_is_preserved_in_the_local_schedule(self):
        candidate = self.proposal(due_at="2030-01-08T16:30")
        with patch.object(server, "google_tasks_available", return_value=False):
            self.change(candidate, "accept", {})
        tasks = {}
        server.inject_local_schedules([], tasks)
        source, = tasks["items"]
        self.assertEqual(source["due_date"], "2030-01-08")
        self.assertEqual(source["raw_start"][:16], "2030-01-08T16:30")

    def test_duplicate_requires_decision_and_reverting_association_preserves_source(self):
        with patch.object(server, "google_tasks_available", return_value=False):
            first = self.proposal()
            original = self.change(first, "accept", {})["result"]
            second = self.proposal(due_at="2030-01-09")
            with self.assertRaisesRegex(ValueError, "同名"):
                self.change(second, "accept", {})
            match = self.change(second, "accept", {
                "duplicate_choice": "associate", "match_id": original["id"],
            })["result"]
            self.assertEqual(match["id"], original["id"])
            self.change(second, "withdraw", {"confirmed": True})
            self.assertEqual([item["id"] for item in server.load_local_schedules()], [original["id"]])

    def test_unknown_google_result_does_not_resend_or_discard_source(self):
        candidate = self.proposal(container_id="tasklist-x")
        with patch.object(server, "google_tasks_available", return_value=True), \
                patch.object(server, "google_containers", return_value={"tasklists": [{"id": "tasklist-x", "title": "External list"}]}), \
                patch.object(server, "write_google_schedule", return_value=GoogleScheduleWriteResult("remote_unknown")) as write:
            for _ in range(2):
                self.assertEqual(self.change(candidate, "accept", {})["result"]["sync_state"], "remote_unknown")
            self.assertEqual(write.call_count, 1)
            self.assertEqual(len(server.load_local_schedules()), 1)
            with self.assertRaisesRegex(ValueError, "核对"):
                self.change(candidate, "withdraw", {"confirmed": True})

    def test_ongoing_requires_manual_selection_and_creates_local_only_card(self):
        candidate = self.proposal()
        with self.assertRaises(ValueError):
            self.change(candidate, "ongoing", {}, automatic=True)
        self.change(candidate, "edit", {"mode": "ongoing"})
        with self.assertRaises(ValueError):
            self.change(candidate, "accept", {}, automatic=True)
        result = self.change(candidate, "ongoing", {})["result"]
        card, = server.load_json(server.PROJECTS_JSON)["projects"]
        self.assertEqual(card["id"], result["id"])
        self.assertTrue(card["local_card_only"])
        self.assertEqual(server.load_local_schedules(), [])

    def test_progress_is_applied_once_and_withdrawal_preserves_other_lines(self):
        server.atomic_write_json(server.PROJECTS_JSON, {"projects": [{"id": "CARD-A", "status": "in_progress",
                                 "name": "Existing", "category": self.category, "completed": ["old"]}]})
        candidate = self.proposal(mode="append", target_project_id="CARD-A", goal="new progress")
        for _ in range(2):
            self.change(candidate, "append", {})
        card, = server.load_json(server.PROJECTS_JSON)["projects"]
        self.assertEqual(len(card["completed"]), 2)
        self.change(candidate, "withdraw", {})
        self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"][0]["completed"], ["old"])


if __name__ == "__main__":
    unittest.main()
