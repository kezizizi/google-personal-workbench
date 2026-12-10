#!/usr/bin/env python3
"""日程一键设为行动卡（#80）：建卡与关联日程是一个原子操作。

Store 层：卡片内容、表单未保存的修改、失败不留孤儿卡、已关联拒绝、重复日程、活动记录；
HTTP 层：`POST /api/store/calendar-entries` 的 `op=create_card`（不新增路由）。
全部使用隔离的临时数据目录。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402

if not config.TEST_MODE or config.DATA_DIR.name == ".personal-workbench":
    raise RuntimeError("拒绝运行：需要 WORKBENCH_MODE=test 且 WORKBENCH_DATA_DIR 指向临时目录（建议用 run_all.py）")
import store_db  # noqa: E402
from live_server import live_server  # noqa: E402
from store import Actor, InvalidInput, RevisionConflict, Store  # noqa: E402

USER = Actor(kind="user", source="ui")


class EntryToCardStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(data_dir=Path(self.tmp.name))
        self.category = self.store.create_category({"name": "研究", "color": "mist"}, USER)[0]["id"]
        self.other = self.store.create_category({"name": "生活", "color": "mist"}, USER)[0]["id"]

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def event(self, **fields):
        base = {"kind": "event", "title": "导师组会", "category": self.category,
                "start_at": "2031-05-08T09:00", "end_at": "2031-05-08T10:30",
                "location": "三楼会议室", "notes": "带上周报"}
        return self.store.create_calendar_entry({**base, **fields}, USER)[0]

    def test_event_becomes_card_with_background_and_link(self):
        entry = self.event()
        item, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        card = self.store.get_card(item["card_id"])
        self.assertEqual(card["name"], "导师组会")
        self.assertEqual(card["category"], self.category)
        self.assertEqual(card["goal"], "")
        self.assertEqual(card["status"], "in_progress")
        for part in ("2031-05-08 09:00", "2031-05-08 10:30", "三楼会议室", "带上周报"):
            self.assertIn(part, card["background"])
        saved = self.store.get_calendar_entry(entry["id"])
        self.assertEqual(saved["card_id"], card["id"])
        self.assertEqual(saved["revision"], entry["revision"] + 1)
        self.assertEqual(item, saved)

    def test_background_omits_what_is_missing(self):
        entry = self.event(end_at="", location="", notes="")
        item, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        background = self.store.get_card(item["card_id"])["background"]
        self.assertIn("2031-05-08 09:00", background)
        self.assertNotIn("地点", background)
        self.assertNotIn("备注", background)
        self.assertNotIn("结束", background)

    def test_all_day_and_todo_backgrounds(self):
        day = self.event(start_at="2031-05-08", end_at="2031-05-10", location="", notes="")
        item, _ = self.store.create_card_from_entry(day["id"], None, day["revision"], USER)
        background = self.store.get_card(item["card_id"])["background"]
        self.assertIn("2031-05-08", background)
        self.assertIn("2031-05-09", background)  # 全天的结束日存的是次日，卡片里写最后一天
        self.assertNotIn("2031-05-10", background)
        todo = self.store.create_calendar_entry(
            {"kind": "todo", "title": "交报告", "due_at": "2031-05-09T18:00", "notes": "盖章"}, USER)[0]
        item, _ = self.store.create_card_from_entry(todo["id"], None, todo["revision"], USER)
        background = self.store.get_card(item["card_id"])["background"]
        self.assertIn("截止", background)
        self.assertIn("2031-05-09 18:00", background)
        self.assertIn("盖章", background)

    def test_unsaved_form_changes_are_saved_first_and_used(self):
        entry = self.event()
        item, _ = self.store.create_card_from_entry(
            entry["id"], {"title": "改过的组会", "category": self.other, "location": "线上", "notes": ""},
            entry["revision"], USER)
        card = self.store.get_card(item["card_id"])
        self.assertEqual((card["name"], card["category"]), ("改过的组会", self.other))
        self.assertIn("线上", card["background"])
        self.assertNotIn("三楼会议室", card["background"])
        saved = self.store.get_calendar_entry(entry["id"])
        self.assertEqual((saved["title"], saved["category"], saved["location"]), ("改过的组会", self.other, "线上"))
        self.assertEqual(saved["revision"], entry["revision"] + 1)  # 保存与关联合并成一次修订

    def test_failure_leaves_no_orphan_card_and_entry_unchanged(self):
        entry = self.event()
        before_cards = self.store.list_cards()
        before_activity = len(self.store.list_activity(limit=1000))
        real = store_db.Database.append_activity
        calls = []

        def fail_second(database, row):
            calls.append(row["entity"])
            if len(calls) == 2:
                raise store_db.sqlite3.OperationalError("disk full (simulated)")
            return real(database, row)

        with patch.object(store_db.Database, "append_activity", fail_second):
            with self.assertRaises(Exception):
                self.store.create_card_from_entry(entry["id"], {"title": "新名字"}, entry["revision"], USER)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.store.list_cards(), before_cards)
        self.assertEqual(self.store.get_calendar_entry(entry["id"]), entry)
        self.assertEqual(len(self.store.list_activity(limit=1000)), before_activity)

    def test_invalid_form_fields_create_nothing(self):
        entry = self.event()
        for bad in ({"title": "  "}, {"category": "no-such"}, {"card_id": "CARD-x"}, {"start_at": "不是时间"}):
            with self.assertRaises(InvalidInput, msg=str(bad)):
                self.store.create_card_from_entry(entry["id"], bad, entry["revision"], USER)
        self.assertEqual(self.store.list_cards(), [])
        self.assertEqual(self.store.get_calendar_entry(entry["id"]), entry)

    def test_stale_revision_conflicts_and_creates_nothing(self):
        entry = self.event()
        self.store.update_calendar_entry(entry["id"], {"notes": "别处改的"}, entry["revision"], USER)
        with self.assertRaises(RevisionConflict):
            self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        self.assertEqual(self.store.list_cards(), [])

    def test_already_linked_entry_is_refused(self):
        entry = self.event()
        item, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        with self.assertRaises(InvalidInput):
            self.store.create_card_from_entry(entry["id"], None, item["revision"], USER)
        self.assertEqual(len(self.store.list_cards()), 1)

    def test_entry_that_lost_its_card_can_get_a_new_one(self):
        entry = self.event()
        item, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        card = self.store.get_card(item["card_id"])
        self.store.delete_card(card["id"], card["revision"], USER)
        lost = self.store.get_calendar_entry(entry["id"])
        self.assertTrue(lost["card_deleted"])
        again, _ = self.store.create_card_from_entry(entry["id"], None, lost["revision"], USER)
        self.assertTrue(again["card_id"])
        self.assertFalse(again["card_deleted"])

    def test_recurring_entry_gets_one_card_for_the_whole_series(self):
        entry = self.event(recurrence={"frequency": "weekly", "weekdays": [3]})
        item, _ = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        self.assertEqual(len(self.store.list_cards()), 1)
        occurrences = self.store.list_calendar_occurrences("2031-05-01", "2031-06-30")
        mine = [row for row in occurrences if row["id"] == entry["id"]]
        self.assertGreater(len(mine), 3)
        self.assertEqual({row["card_id"] for row in mine}, {item["card_id"]})

    def test_activity_records_card_creation_and_entry_link(self):
        entry = self.event()
        item, activity = self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        card_id = item["card_id"]
        rows = self.store.list_activity(card_id=card_id, limit=100)
        pairs = {(row["entity"], row["action"]) for row in rows}
        self.assertIn(("card", "created"), pairs)
        self.assertIn(("calendar_entry", "updated"), pairs)
        linked = next(row for row in rows if row["entity"] == "calendar_entry" and row["action"] == "updated")
        self.assertEqual(linked["entity_id"], entry["id"])
        self.assertIn("card_id", json.dumps(linked["changes"]))
        self.assertEqual(activity["entity"], "calendar_entry")
        self.assertEqual(linked["actor"]["kind"], "user")

    def test_publishes_one_store_change_per_record(self):
        import queue

        entry = self.event()
        events = queue.Queue()
        with self.store.changes.attach(events):
            self.store.create_card_from_entry(entry["id"], None, entry["revision"], USER)
        seen = []
        while not events.empty():
            seen.append(events.get_nowait())
        self.assertEqual(sorted(event["entity"] for event in seen), ["calendar_entry", "card"])


class EntryToCardHttpTest(unittest.TestCase):
    def test_op_create_card_over_http(self):
        with live_server() as (port, _data_dir, _):
            base = f"http://127.0.0.1:{port}"
            page = urllib.request.urlopen(base + "/").read().decode("utf-8")
            csrf = page.split('name="workbench-csrf" content="', 1)[1].split('"', 1)[0]

            def post(body):
                request = urllib.request.Request(
                    base + "/api/store/calendar-entries", data=json.dumps(body).encode("utf-8"), method="POST",
                    headers={"X-CSRF-Token": csrf, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(request, timeout=30) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as exc:
                    with exc:
                        return exc.code, json.loads(exc.read())

            status, created = post({"op": "create", "fields": {"kind": "event", "title": "例会",
                                                                  "start_at": "2031-05-08T09:00"}})
            self.assertEqual(status, 200)
            item = created["item"]
            status, body = post({"op": "create_card", "id": item["id"], "expected_revision": item["revision"],
                                 "fields": {"title": "例会（改）"}})
            self.assertEqual(status, 200, body)
            self.assertTrue(body["item"]["card_id"])
            self.assertEqual(body["item"]["title"], "例会（改）")
            self.assertEqual(body["activity"]["entity"], "calendar_entry")
            status, body = post({"op": "create_card", "id": item["id"], "expected_revision": body["item"]["revision"]})
            self.assertEqual(status, 400)
            status, body = post({"op": "create_card", "id": item["id"], "expected_revision": item["revision"]})
            self.assertEqual(status, 409)
            self.assertEqual(body["code"], "revision_conflict")


if __name__ == "__main__":
    unittest.main()
