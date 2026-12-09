"""Exercise the candidate service used by the import and automation endpoints."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import action_cards  # noqa: E402
import import_candidates  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
from split_patch import patch_server, patch_server_multiple  # noqa: E402
import llm_service
from storage import get_categories


class CandidateFlowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.addCleanup(patch.stopall)
        patch_server_multiple(PROJECTS_JSON=root / "projects.json", PROJECTS_MD=root / "projects.md",
                       LOCAL_SCHEDULES_JSON=root / "local.json",
                       TEST_MODE=True).start()
        self.category = get_categories({})[0]["id"]
        server.atomic_write_json(server.PROJECTS_JSON, {"projects": []})

    def proposal(self, **overrides):
        proposal = {"kind": "task", "mode": "create", "summary": "提交方案", "due_at": "2030-01-08",
                    "category": self.category, **overrides}
        row, = import_sources.register_import_candidates([proposal], "微信", "archive")
        return row["id"]

    def change(self, candidate, action, edits=None, **kwargs):
        revision = import_sources.load_import_candidates()[candidate]["revision"]
        return import_candidates.change_import_candidate(candidate, action, edits or {}, revision=revision, **kwargs)

    def test_candidate_acceptance_creates_one_source_and_no_card(self):
        candidate = self.proposal()
        results = [self.change(candidate, "accept", {}) for _ in range(2)]
        self.assertEqual(results[0]["result"], results[1]["result"])
        self.assertEqual(len(server.load_local_schedules()), 1)
        self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"], [])
        reverted = self.change(candidate, "withdraw", {"confirmed": True})
        self.assertEqual(reverted["state"], "pending")
        self.assertEqual(server.load_local_schedules(), [])

    def test_undated_wechat_task_keeps_the_message_date_as_evidence(self):
        line = "- [2030-01-05 09:10:00] Colleague: submit the proposal"
        more = "- [2030-01-06 12:00:00] Colleague: follow up in the group"
        analyzed = {"kind": "task", "mode": "create", "summary": "Submit the proposal",
                    "due_at": "", "evidence": line}
        with patch.object(llm_service, "_proposal_context", return_value={}), \
                patch.object(llm_service, "_proposal_prompt", return_value="prompt"), \
                patch.object(llm_service, "_analyze_chunk", return_value=(True, [analyzed], "", "model")):
            result = llm_service.analyze_text_to_proposals(f"{line}\n{more}", "微信增量采集记录")
        proposal, = result["proposals"]
        self.assertEqual(proposal["due_at"], "")
        self.assertEqual(proposal["source_day"], "2030-01-05")

    def test_can_reclassify_to_progress_on_an_unboarded_task_and_withdraw_after_promotion(self):
        task_id = self.change(self.proposal(), "accept")["result"]["id"]
        target, = import_sources.import_progress_targets()
        candidate = self.proposal(summary="收到审核反馈", goal="审核已完成")
        self.change(candidate, "edit", {"mode": "append", "target_source_id": target["key"]})
        result = self.change(candidate, "append")["result"]
        self.assertEqual(result["id"], task_id)
        self.assertEqual(self.change(candidate, "append")["result"], result)
        self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"], [])
        status, promoted = action_cards._upsert_project({
            "action": "create_from_source", "kind": "task", "item_id": task_id,
            "summary": "提交方案", "local": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(promoted["project"]["completed"], [result["line"]])
        self.assertEqual(self.change(candidate, "withdraw", {"confirmed": True})["state"], "pending")
        self.assertEqual(server.load_json(server.PROJECTS_JSON)["projects"][0]["completed"], [])

    def test_overlapping_evidence_deduplicates_rephrased_proposals_but_keeps_other_actions(self):
        first = {"kind": "task", "mode": "create", "category": self.category,
                 "summary": "提交方案", "goal": "把方案交给课题组",
                 "source_session": "课题组", "evidence": "请把方案交给课题组，并预约会议室",
                 "evidence_refs": ["请把方案交给课题组，并预约会议室"]}
        other = {**first, "summary": "预约会议室", "goal": "预约会议室"}
        a, b = import_sources.register_import_candidates([first, other], "微信", "archive-1")
        repeat, = import_sources.register_import_candidates([{**first, "summary": "上交方案材料"}], "微信", "archive-2")
        self.assertEqual(repeat["id"], a["id"])
        self.assertNotEqual(a["id"], b["id"])

    def test_task_deadline_time_is_preserved_in_the_local_schedule(self):
        candidate = self.proposal(due_at="2030-01-08T16:30")
        self.change(candidate, "accept", {})
        tasks = {}
        local_schedules.inject_local_schedules([], tasks)
        source, = tasks["items"]
        self.assertEqual(source["due_date"], "2030-01-08")
        self.assertEqual(source["raw_start"][:16], "2030-01-08T16:30")

    def test_duplicate_requires_decision_and_reverting_association_preserves_source(self):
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
