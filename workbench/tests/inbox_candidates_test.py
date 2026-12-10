#!/usr/bin/env python3
"""收件箱候选一步落地（#49，ADR 0024）：Store 的原子确认、失败回滚、预选建议与接口。

只用临时数据目录里的隔离 Store 和私有端口的测试服务，不读写真实数据目录。
"""

from __future__ import annotations

import datetime as dt
import json
import queue
import sqlite3
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import import_sources  # noqa: E402
import llm_service  # noqa: E402
import store_db  # noqa: E402
import store_fixtures  # noqa: E402
from candidate_landing import landing_defaults, suggest_landing  # noqa: E402
from live_server import live_server  # noqa: E402
from store import Actor, InvalidInput, RevisionConflict, Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

NOW = dt.datetime(2031, 5, 8, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
CATEGORIES = [{"id": "work", "name": "工作"}, {"id": "life", "name": "生活"}]
USER = Actor(source="test")


def make_store(root):
    store = Store(data_dir=Path(root), clock=lambda: NOW)
    return store


def candidate(store, **fields):
    row, _ = store.create_candidate({"summary": "周五组会", "kind": "event", "category": "work",
                                     "start_at": "2031-05-09T10:00", "end_at": "2031-05-09T11:00",
                                     "location": "会议室 A", "goal": "准备汇报", **fields}, Actor(source="微信"))
    return row


class ConfirmLanding(unittest.TestCase):
    def setUp(self):
        self.scratch = temp_directory()
        self.root = self.scratch.__enter__()
        self.store = make_store(self.root)
        self.addCleanup(self.scratch.__exit__, None, None, None)
        self.addCleanup(self.store.close)
        self.category = self.store.list_categories()[0]["id"]
        self.card, _ = self.store.create_card({"name": "组会材料", "category": self.category}, USER)

    def events(self):
        feed = queue.Queue()
        context = self.store.changes.attach(feed)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return feed

    def drain(self, feed):
        items = []
        while not feed.empty():
            items.append(feed.get_nowait())
        return items

    def test_unconfirmed_candidates_do_not_reach_cards_or_calendar(self):
        cards_before = self.store.list_cards()
        candidate(self.store)
        candidate(self.store, summary="另一件事", kind="task")
        self.assertEqual(self.store.list_cards(), cards_before)
        self.assertEqual(self.store.list_calendar_entries(), [])
        self.assertEqual(self.store.list_calendar_occurrences("2031-05-01", "2031-06-01"), [])

    def test_confirm_as_calendar_entry_is_one_step(self):
        row = candidate(self.store, attachments=["C:/files/agenda.pdf"])
        feed = self.events()
        done, result, entries = self.store.confirm_candidate(
            row["id"], row["revision"], {"action": "entry", "fields": {"category": self.category}})
        self.assertEqual(done["state"], "applied")
        self.assertEqual(done["revision"], row["revision"] + 1)
        entry = self.store.get_calendar_entry(result["id"])
        self.assertEqual((entry["title"], entry["kind"], entry["location"]), ("周五组会", "event", "会议室 A"))
        self.assertTrue(entry["start_at"].startswith("2031-05-09T10:00"), entry["start_at"])
        self.assertEqual(entry["attachments"], ["C:/files/agenda.pdf"])
        self.assertEqual(done["result"], {"kind": "entry", "id": entry["id"], "card_id": ""})
        self.assertEqual({item["type"] for item in self.drain(feed)}, {"store_change"})
        activity = self.store.list_activity(entity="calendar_entry", entity_id=entry["id"])
        self.assertEqual(activity[0]["actor"]["kind"], "candidate")
        self.assertEqual(activity[0]["actor"]["candidate_id"], row["id"])
        self.assertEqual(activity[0]["candidate_source"], "微信")

    def test_todo_entry_can_link_a_card_and_records_card_activity(self):
        row = candidate(self.store, summary="交材料", kind="task", due_at="2031-05-12", start_at="", end_at="")
        _, result, _ = self.store.confirm_candidate(
            row["id"], row["revision"], {"action": "entry", "fields": {"card_id": self.card["id"]}})
        entry = self.store.get_calendar_entry(result["id"])
        self.assertEqual((entry["kind"], entry["due_at"], entry["card_id"]), ("todo", "2031-05-12", self.card["id"]))
        trail = self.store.list_activity(card_id=self.card["id"])
        self.assertIn(("calendar_entry", "created"), {(item["entity"], item["action"]) for item in trail})
        self.assertIn(("candidate", "confirmed"), {(item["entity"], item["action"]) for item in trail})

    def test_todo_deadline_time_is_preserved_when_landed(self):
        row = candidate(self.store, summary="递交材料", kind="task", due_at="2030-01-08T16:30", start_at="", end_at="")
        _, result, _ = self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})
        entry = self.store.get_calendar_entry(result["id"])
        self.assertTrue(entry["due_at"].startswith("2030-01-08T16:30"), entry["due_at"])

    def test_confirm_as_action_card_mounts_attachments_and_logs_activity(self):
        row = candidate(self.store, summary="整理申报材料", kind="", mode="ongoing", background="年度申报",
                        goal="本月提交", attachments=["C:/files/a.docx", "C:/files/b.xlsx"])
        _, result, _ = self.store.confirm_candidate(row["id"], row["revision"], {"action": "card"})
        card = self.store.get_card_context(result["id"])
        self.assertEqual((card["name"], card["background"], card["goal"]), ("整理申报材料", "年度申报", "本月提交"))
        self.assertEqual(card["attachments"], ["C:/files/a.docx", "C:/files/b.xlsx"])
        self.assertEqual(card["revision"], 1)
        trail = self.store.list_activity(card_id=card["id"])
        created = next(item for item in trail if item["entity"] == "card")
        self.assertEqual((created["action"], created["actor"]["kind"], created["actor"]["candidate_id"]),
                         ("created", "candidate", row["id"]))

    def test_confirm_as_append_adds_progress_and_attachments_to_the_chosen_card(self):
        row = candidate(self.store, summary="材料已发给老师", kind="", mode="append", goal="材料已发给老师",
                        attachments=["C:/files/final.pdf"])
        done, result, _ = self.store.confirm_candidate(
            row["id"], row["revision"], {"action": "append", "card_id": self.card["id"]})
        card = self.store.get_card_context(self.card["id"])
        self.assertEqual(card["progress"], ["05-08 09:30 材料已发给老师"])
        self.assertEqual(card["attachments"], ["C:/files/final.pdf"])
        self.assertEqual(card["revision"], self.card["revision"] + 1)
        self.assertEqual(result, {"kind": "append", "id": self.card["id"], "card_id": self.card["id"]})
        self.assertEqual(done["state"], "applied")

    def test_user_edits_override_defaults_and_attachments_can_be_dropped(self):
        row = candidate(self.store, attachments=["C:/files/a.pdf"])
        _, result, _ = self.store.confirm_candidate(row["id"], row["revision"], {
            "action": "entry", "attachments": [], "fields": {"title": "改名后的组会", "location": ""}})
        entry = self.store.get_calendar_entry(result["id"])
        self.assertEqual((entry["title"], entry["location"], entry["attachments"]), ("改名后的组会", "", []))

    def test_confirming_twice_or_with_stale_revision_is_refused(self):
        row = candidate(self.store)
        with self.assertRaises(RevisionConflict):
            self.store.confirm_candidate(row["id"], row["revision"] + 5, {"action": "entry"})
        self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})
        with self.assertRaises(RevisionConflict):
            self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})
        refreshed = self.store.get_candidate(row["id"])
        with self.assertRaises(InvalidInput):
            self.store.confirm_candidate(row["id"], refreshed["revision"], {"action": "entry"})
        self.assertEqual(len(self.store.list_calendar_entries()), 1)

    def test_validation_failure_leaves_nothing_behind(self):
        row = candidate(self.store, start_at="", end_at="")
        before = self.snapshot()
        for landing in ({"action": "entry"},  # 活动缺开始时间
                        {"action": "append", "card_id": "CARD-missing"},
                        {"action": "append"},
                        {"action": "teleport"},
                        {"action": "card", "fields": {"category": "no-such-category"}}):
            with self.assertRaises(InvalidInput, msg=landing):
                self.store.confirm_candidate(row["id"], row["revision"], landing)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.get_candidate(row["id"])["state"], "pending")

    def snapshot(self):
        return (self.store.list_cards(), self.store.list_calendar_entries(), self.store.list_candidates(),
                len(self.store.list_activity(limit=1000)))

    def test_database_failure_rolls_everything_back_for_every_landing(self):
        row = candidate(self.store, attachments=["C:/files/a.pdf"])
        landings = [{"action": "entry"}, {"action": "card"}, {"action": "append", "card_id": self.card["id"]}]
        for landing in landings:
            before = self.snapshot()
            feed = self.events()
            calls = []
            original = store_db.Database.append_activity

            def failing(database, entry, _original=original, _calls=calls):
                _calls.append(entry["entity"])
                if len(_calls) == 2:  # 第一条动态已写入，第二条失败：整个事务必须撤销
                    raise sqlite3.OperationalError("disk I/O error")
                return _original(database, entry)

            with patch.object(store_db.Database, "append_activity", failing):
                with self.assertRaises(Exception) as caught:
                    self.store.confirm_candidate(row["id"], row["revision"], landing)
            self.assertEqual(len(calls), 2, landing)
            self.assertEqual(caught.exception.write_state["failed_step"], "database")
            self.assertEqual(self.snapshot(), before, landing)
            self.assertEqual(self.store.get_candidate(row["id"])["state"], "pending")
            self.assertEqual(self.store.get_candidate(row["id"])["revision"], row["revision"])
            self.assertEqual(self.drain(feed), [], "失败的事务不能发布 store_change")
        # 回滚后同一条候选仍然可以正常确认
        self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})

    def test_ignore_and_restore_keep_nothing_on_the_board(self):
        row = candidate(self.store)
        ignored, _ = self.store.ignore_candidate(row["id"], row["revision"], USER)
        self.assertEqual(ignored["state"], "ignored")
        with self.assertRaises(InvalidInput):
            self.store.confirm_candidate(row["id"], ignored["revision"], {"action": "entry"})
        restored, _ = self.store.restore_candidate(row["id"], ignored["revision"], USER)
        self.assertEqual(restored["state"], "pending")
        self.assertEqual(self.store.list_calendar_entries(), [])

    def test_generic_update_cannot_change_state_or_edit_a_handled_candidate(self):
        row = candidate(self.store)
        with self.assertRaises(InvalidInput):
            self.store.update_candidate(row["id"], {"state": "applied"}, row["revision"], USER)
        done, _, _ = self.store.confirm_candidate(row["id"], row["revision"], {"action": "entry"})
        with self.assertRaises(InvalidInput):
            self.store.update_candidate(row["id"], {"summary": "改"}, done["revision"], USER)


class Suggestions(unittest.TestCase):
    CARDS = [{"id": "CARD-1", "name": "论文初稿", "status": "in_progress"},
             {"id": "CARD-2", "name": "已结束的事", "status": "done"}]

    def test_explicit_analysis_target_is_preselected_with_reason(self):
        found = suggest_landing({"summary": "导师反馈了意见", "mode": "append", "target_project_id": "CARD-1"},
                                self.CARDS, [])
        self.assertEqual((found["action"], found["card_id"]), ("append", "CARD-1"))
        self.assertIn("论文初稿", found["reason"])

    def test_similar_card_name_suggests_append_but_finished_cards_are_never_suggested(self):
        found = suggest_landing({"summary": "论文初稿", "kind": "task"}, self.CARDS, [])
        self.assertEqual((found["action"], found["card_id"]), ("append", "CARD-1"))
        none = suggest_landing({"summary": "已结束的事", "kind": "task", "due_at": "2031-05-09"}, self.CARDS, [])
        self.assertEqual((none["action"], none["card_id"]), ("entry", ""))

    def test_kind_decides_the_default_and_unknown_has_no_preselection(self):
        self.assertEqual(suggest_landing({"summary": "开会", "kind": "event"}, [], [])["action"], "entry")
        self.assertEqual(suggest_landing({"summary": "长期事项", "mode": "ongoing"}, [], [])["action"], "card")
        unknown = suggest_landing({"summary": "不明", "kind": ""}, [], [])
        self.assertEqual(unknown["action"], "")
        self.assertTrue(unknown["reason"])
        missing = suggest_landing({"summary": "不明进展", "mode": "append"}, [], [])
        self.assertEqual((missing["action"], missing["card_id"]), ("", ""))

    def test_similar_entry_on_the_same_day_is_flagged_not_blocking(self):
        found = suggest_landing({"summary": "周五组会", "kind": "event", "start_at": "2031-05-09T10:00"}, [],
                                [{"id": "LS-1", "title": "周五组会", "start_at": "2031-05-09T10:00"},
                                 {"id": "LS-2", "title": "周五组会", "start_at": "2031-06-09T10:00"}])
        self.assertEqual([item["id"] for item in found["similar_entries"]], ["LS-1"])
        self.assertEqual(found["action"], "entry")

    def test_defaults_use_candidate_fields_and_drop_unknown_category(self):
        row = {"summary": "交报告", "kind": "task", "due_at": "2031-05-12", "category": "gone", "goal": "写完",
               "background": "课程"}
        entry = landing_defaults(row, "entry", ["work"])
        self.assertEqual((entry["kind"], entry["due_at"], entry["category"], entry["notes"]),
                         ("todo", "2031-05-12", "", "课程\n\n写完"))
        self.assertNotIn("category", landing_defaults(row, "card", ["work"]))


class Registration(unittest.TestCase):
    """候选卡的登记（所有来源共用）：重复合并、日期证据、附件随候选登记。"""

    def setUp(self):
        folder = temp_directory()
        root = folder.__enter__()
        self.addCleanup(folder.__exit__, None, None, None)
        isolated = store_fixtures.isolated_store(Path(root) / "store")
        self.store = isolated.__enter__()
        self.addCleanup(isolated.__exit__, None, None, None)
        self.category = self.store.list_categories()[0]["id"]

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

    def test_registered_candidates_are_pending_and_carry_their_attachments(self):
        row, = import_sources.register_import_candidates(
            [{"kind": "task", "mode": "create", "summary": "交材料", "attachments": ["C:/files/a.pdf", " "]}],
            "粘贴文本", "batch")
        view = self.store.get_candidate(row["id"])
        self.assertEqual((view["state"], view["attachments"]), ("pending", ["C:/files/a.pdf"]))
        self.assertEqual(self.store.list_cards(), [])
        self.assertEqual(self.store.list_calendar_entries(), [])

    def test_undated_wechat_task_keeps_the_message_date_as_evidence(self):
        line = "- [2030-01-05 09:10:00] Colleague: submit the proposal"
        more = "- [2030-01-06 12:00:00] Colleague: follow up in the group"
        analyzed = {"kind": "task", "mode": "create", "summary": "Submit the proposal",
                    "due_at": "", "evidence": line}
        with patch.object(llm_service, "_proposal_context", return_value={}), \
                patch.object(llm_service, "_proposal_prompt", return_value="prompt"), \
                patch.object(llm_service, "call_analysis_model",
                             return_value=(json.dumps({"proposals": [analyzed]}), "model")):
            result = llm_service.analyze_text_to_proposals(line + "\n" + more, "微信增量采集记录")
        proposal, = result["proposals"]
        self.assertEqual(proposal["due_at"], "")
        self.assertEqual(proposal["source_day"], "2030-01-05")


class InboxApi(unittest.TestCase):
    def test_api_confirm_batch_and_listing_over_http(self):
        with live_server() as (port, _data_dir, _scratch):
            base = f"http://127.0.0.1:{port}/"
            csrf = None

            def call(path, body=None):
                nonlocal csrf
                if csrf is None:
                    html = urllib.request.urlopen(base).read().decode("utf-8")
                    csrf = html.split('name="workbench-csrf" content="')[1].split('"')[0]
                request = urllib.request.Request(
                    base + path, data=None if body is None else json.dumps(body).encode(),
                    headers={"X-CSRF-Token": csrf, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(request) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            def store(collection, body):
                status, payload = call(f"api/store/{collection}", body)
                self.assertEqual(status, 200, payload)
                return payload["item"]

            category = store("categories", {"op": "create", "fields": {"name": "研究", "color": "mist"}})["id"]
            card = store("cards", {"op": "create", "fields": {"name": "论文初稿", "category": category}})
            first = store("candidates", {"op": "create", "fields": {
                "summary": "组会", "kind": "event", "start_at": "2031-05-09T10:00", "end_at": "2031-05-09T11:00"}})
            second = store("candidates", {"op": "create", "fields": {"summary": "论文初稿有进展", "mode": "append",
                                                                       "goal": "第二章写完"}})
            third = store("candidates", {"op": "create", "fields": {"summary": "长期整理", "mode": "ongoing",
                                                                      "attachments": ["C:/files/x.txt"]}})
            fourth = store("candidates", {"op": "create", "fields": {"summary": "不要的"}})

            status, listing = call("api/inbox")
            self.assertEqual(status, 200)
            self.assertEqual([entry["type"] for entry in listing["types"]],
                             ["candidate", "verification", "proposal", "collection_scope", "review", "preference", "learning_review", "suggestion"])
            self.assertEqual(listing["types"][0]["count"], 4)
            by_id = {item["id"]: item for item in listing["items"]}
            self.assertEqual(by_id[first["id"]]["suggestion"]["action"], "entry")
            self.assertEqual(by_id[third["id"]]["suggestion"]["action"], "card")
            self.assertTrue(all(item["suggestion"]["reason"] for item in listing["items"]))
            status, filtered = call("api/inbox?type=suggestion")
            self.assertEqual((status, filtered["items"]), (200, []))

            status, nothing = call("api/store/calendar-entries")
            self.assertEqual(nothing["items"], [])  # 未确认的候选不出现在日历
            self.assertEqual(len(call("api/store/cards")[1]["items"]), 1)

            status, outcome = call("api/inbox/candidates", {"action": "confirm", "items": [
                {"id": first["id"], "expected_revision": first["revision"], "landing": {"action": "entry"}},
                {"id": second["id"], "expected_revision": second["revision"],
                 "landing": {"action": "append", "card_id": card["id"]}},
                {"id": third["id"], "expected_revision": third["revision"], "landing": {"action": "card"}},
                {"id": fourth["id"], "expected_revision": fourth["revision"], "landing": {"action": "entry"}},
            ]})
            self.assertEqual(status, 200, outcome)
            results = {row["id"]: row for row in outcome["results"]}
            self.assertEqual([results[item["id"]]["ok"] for item in (first, second, third, fourth)],
                             [True, True, True, False])
            self.assertIn("开始时间", results[fourth["id"]]["error"])
            self.assertEqual(len(call("api/store/calendar-entries")[1]["items"]), 1)
            self.assertEqual(len(call("api/store/cards")[1]["items"]), 2)
            progress = call(f"api/store/cards?id={card['id']}")[1]["item"]["progress"]
            self.assertTrue(progress[0].endswith("第二章写完"))
            created_card = next(row for row in call("api/store/cards")[1]["items"] if row["name"] == "长期整理")
            self.assertEqual(created_card["id"], results[third["id"]]["result"]["id"])

            status, outcome = call("api/inbox/candidates", {"action": "ignore", "items": [
                {"id": fourth["id"], "expected_revision": fourth["revision"]},
                {"id": first["id"], "expected_revision": first["revision"]}]})
            rows = {row["id"]: row for row in outcome["results"]}
            self.assertTrue(rows[fourth["id"]]["ok"])
            self.assertFalse(rows[first["id"]]["ok"])  # 已处理的不能再忽略
            status, pending = call("api/inbox")
            self.assertEqual(pending["items"], [])
            status, handled = call("api/inbox?state=handled")
            self.assertEqual({item["id"] for item in handled["items"]}, {first["id"], second["id"], third["id"], fourth["id"]})

            status, bad = call("api/inbox/candidates", {"action": "burn", "items": []})
            self.assertEqual(status, 400)
            status, bad = call("api/store/candidates", {"op": "update", "id": fourth["id"],
                                                         "expected_revision": 9, "fields": {"state": "applied"}})
            self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
