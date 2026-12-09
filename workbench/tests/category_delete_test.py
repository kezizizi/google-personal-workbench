#!/usr/bin/env python3
"""删除分类（#72，ADR-0030）：其下事项转入“未分类”，或按选择同时永久删除其下日程。

全部使用隔离的临时数据目录与假 Google 接口，不读写真实数据目录。
"""

from __future__ import annotations

import queue
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import store_db  # noqa: E402
from google_import import import_google  # noqa: E402
from store import Actor, NotFound, RevisionConflict, Store  # noqa: E402

USER = Actor(kind="user", source="ui")


class FakeGoogle:
    """只读的假 Google 接口：两个日历、一个任务列表。"""

    def list_items(self, service, path, params=None):
        if path == "/users/me/calendarList":
            return [{"id": "holidays", "summary": "节假日"}, {"id": "work", "summary": "工作日历"}]
        if path == "/users/@me/lists":
            return [{"id": "todo", "title": "节假日"}]
        if path == "/calendars/holidays/events":
            return [{"id": "h1", "summary": "春节", "start": {"date": "2030-02-01"}, "end": {"date": "2030-02-02"}}]
        if path == "/calendars/work/events":
            return [{"id": "w1", "summary": "周会", "start": {"date": "2030-02-03"}, "end": {"date": "2030-02-04"}}]
        if path == "/lists/todo/tasks":
            return [{"id": "t1", "title": "节假日待办"}]
        return []


class CategoryDeleteCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(store_db.close_all)
        self.store = Store(data_dir=Path(tmp.name) / "data")
        self.events: queue.Queue = queue.Queue()
        attach = self.store.changes.attach(self.events)
        attach.__enter__()
        self.addCleanup(attach.__exit__, None, None, None)

    def drain(self):
        found = []
        while True:
            try:
                found.append(self.events.get_nowait())
            except queue.Empty:
                return found

    def category(self, name):
        category, _ = self.store.create_category({"name": name}, USER)
        return category

    def card(self, name, category):
        card, _ = self.store.create_card({"name": name, "category": category["id"]}, USER)
        return card

    def entry(self, title, category, **fields):
        entry, _ = self.store.create_calendar_entry(
            {"kind": "event", "title": title, "category": category["id"], "start_at": "2030-03-01T09:00:00",
             "end_at": "2030-03-01T10:00:00", **fields}, USER)
        return entry

    def link(self, card_id, entry_id):
        with self.store.edit(projects=True) as ws:
            next(c for c in ws.projects["projects"] if c["id"] == card_id)["linked_source"] = {
                "local": True, "item_id": entry_id}
            ws.save_projects()

    def entries(self):
        return {row["id"]: row for row in self.store.list_calendar_entries()}


class DeleteCategoryTest(CategoryDeleteCase):
    def test_default_moves_cards_and_entries_to_uncategorized(self):
        target, other = self.category("目标"), self.category("其他")
        cards = [self.card("卡一", target), self.card("卡二", target)]
        kept = self.card("别处", other)
        entries = [self.entry("日程一", target), self.entry("日程二", target,
                                                        recurrence={"frequency": "daily", "until": "2030-03-05"})]
        elsewhere = self.entry("别处日程", other)
        self.assertEqual(self.store.category_usage(target["id"]), {"cards": 2, "entries": 2})
        self.drain()
        item, activity = self.store.delete_category(target["id"], target["revision"], USER)
        self.assertIsNone(item)
        self.assertEqual(activity["entity"], "category")
        self.assertNotIn(target["id"], {c["id"] for c in self.store.list_categories()})
        for card in cards:
            now = self.store.get_card(card["id"])
            self.assertEqual((now["category"], now["revision"]), ("", card["revision"] + 1))
            moved = self.store.list_activity(card_id=card["id"], limit=1)[0]
            self.assertEqual((moved["action"], moved["actor"]["source"], moved["category_name"]),
                             ("category_deleted", "category-delete", "目标"))
            self.assertEqual(moved["changes"]["category"], {"before": target["id"], "after": ""})
        for entry in entries:
            now = self.entries()[entry["id"]]
            self.assertEqual((now["category"], now["revision"]), ("", entry["revision"] + 1))
        self.assertEqual(self.store.get_card(kept["id"])["revision"], kept["revision"])
        self.assertEqual(self.entries()[elsewhere["id"]]["revision"], elsewhere["revision"])
        events = [(e["entity"], e["action"]) for e in self.drain()]
        self.assertEqual(sorted(events), sorted([("category", "deleted")] + [("card", "category_deleted")] * 2
                                                + [("calendar_entry", "updated")] * 2))
        self.assertEqual(self.store.deleted_category_names(), ["目标"])
        with self.assertRaises(NotFound):
            self.store.delete_category(target["id"], target["revision"], USER)

    def test_delete_entries_option_removes_series_links_and_keeps_cards(self):
        target, other = self.category("目标"), self.category("其他")
        card = self.card("在目标里的卡", target)
        outsider = self.card("外面的卡", other)  # 它关联了目标里的日程
        single = self.entry("单次", target, card_id=outsider["id"])
        series = self.entry("系列", target, recurrence={"frequency": "daily", "until": "2030-03-09"})
        survivor = self.entry("别处日程", other)
        self.link(card["id"], series["id"])
        self.assertEqual(self.store.category_usage(target["id"]), {"cards": 1, "entries": 2})
        self.drain()
        card_revision = self.store.get_card(card["id"])["revision"]
        self.store.delete_category(target["id"], target["revision"], USER, delete_entries=True)
        rows = self.entries()
        self.assertEqual(set(rows), {survivor["id"]})
        moved = self.store.get_card(card["id"])
        self.assertEqual((moved["category"], self.store._db.load_card(card["id"])["linked_source"]), ("", None))
        self.assertEqual(moved["revision"], card_revision + 1)  # 一次写入：category 与关联同时变化
        note = self.store.list_activity(card_id=card["id"], limit=1)[0]
        self.assertEqual((note["action"], note["entries_deleted"], note["moved"]), ("category_deleted", 1, True))
        outside = self.store.list_activity(card_id=outsider["id"], limit=2)
        unmoved = next(row for row in outside if row["action"] == "category_deleted")
        self.assertEqual((unmoved["moved"], unmoved["entries_deleted"]), (False, 1))
        self.assertEqual(self.store.get_card(outsider["id"])["category"], other["id"])
        events = self.drain()
        deleted = [e["id"] for e in events if e["entity"] == "calendar_entry" and e["action"] == "deleted"]
        self.assertEqual(sorted(deleted), sorted([single["id"], series["id"]]))
        self.assertEqual(self.store.deleted_category_names(), ["目标"])

    def test_deleting_the_last_category_and_stale_revision(self):
        only = self.category("唯一")
        for existing in [c for c in self.store.list_categories() if c["id"] != only["id"]]:
            self.store.delete_category(existing["id"], existing["revision"], USER)
        card = self.card("孤卡", only)
        with self.assertRaises(RevisionConflict):
            self.store.delete_category(only["id"], only["revision"] + 5, USER)
        self.assertEqual(self.store.get_card(card["id"])["category"], only["id"])
        self.store.delete_category(only["id"], only["revision"], USER)
        self.assertEqual(self.store.list_categories(), [])
        self.assertEqual(self.store.get_card(card["id"])["category"], "")
        # 没有分类后新卡片也不会复活默认分类
        fresh, _ = self.store.create_card({"name": "新卡"}, USER)
        self.assertEqual((fresh["category"], self.store.list_categories()), ("", []))

    def test_failure_rolls_everything_back_without_events(self):
        for delete_entries in (False, True):
            with self.subTest(delete_entries=delete_entries):
                target = self.category(f"回滚{delete_entries}")
                card = self.card("卡", target)
                entry = self.entry("日程", target, card_id=card["id"])
                self.link(card["id"], entry["id"])
                before = (self.store.get_card(card["id"]), self.entries()[entry["id"]],
                          self.store.list_categories(), self.store.deleted_category_names())
                self.drain()
                with patch.object(store_db.Database, "append_activity", side_effect=sqlite3.OperationalError("boom")):
                    with self.assertRaises(Exception):
                        self.store.delete_category(target["id"], target["revision"], USER,
                                                   delete_entries=delete_entries)
                after = (self.store.get_card(card["id"]), self.entries()[entry["id"]],
                         self.store.list_categories(), self.store.deleted_category_names())
                self.assertEqual(before, after)
                self.assertEqual(self.drain(), [])

    def test_a_category_with_1000_entries_is_deleted_within_a_second(self):
        for delete_entries in (False, True):
            target = self.category(f"大分类{delete_entries}")
            database = self.store._db
            items = database.load_schedules()
            items += [{"id": f"LS-big{delete_entries}{i:04d}", "kind": "event", "name": f"日程{i}",
                       "category": target["id"], "start_at": "2030-03-01T09:00:00", "end_at": "2030-03-01T10:00:00",
                       "revision": 1} for i in range(1000)]
            with database.transaction():
                database.save_documents(schedules=items, assign_revisions=False)
            started = time.perf_counter()
            self.store.delete_category(target["id"], target["revision"], USER, delete_entries=delete_entries)
            self.assertLess(time.perf_counter() - started, 1.0)
            remaining = [row for row in self.store.list_calendar_entries() if row["id"].startswith(f"LS-big{delete_entries}")]
            self.assertEqual(len(remaining), 0 if delete_entries else 1000)


class ReimportTest(CategoryDeleteCase):
    def test_deleted_category_names_are_skipped_on_reimport_in_both_modes(self):
        for delete_entries in (False, True):
            with self.subTest(delete_entries=delete_entries):
                if delete_entries:  # 第二轮：全新数据目录
                    self.tearDown_store()
                starter = [c["name"] for c in self.store.list_categories()]
                first = import_google(self.store, FakeGoogle())
                self.assertEqual(first["errors"], [])
                holiday = next(c for c in self.store.list_categories() if c["name"] == "节假日")
                self.store.delete_category(holiday["id"], holiday["revision"], USER, delete_entries=delete_entries)
                titles = lambda: sorted(r["title"] for r in self.store.list_calendar_entries())  # noqa: E731
                expected = ["周会"] if delete_entries else ["周会", "春节", "节假日待办"]
                self.assertEqual(titles(), sorted(expected))
                second = import_google(self.store, FakeGoogle())
                self.assertEqual(second["entries"], 0)
                self.assertEqual(titles(), sorted(expected))
                self.assertEqual(sorted(c["name"] for c in self.store.list_categories()),
                                 sorted([*starter, "工作日历"]))
                self.assertTrue(any("节假日" in w and "已被你删除" in w for w in second["warnings"]), second)
                self.assertEqual(second["calendars"], 1)

    def tearDown_store(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.store = Store(data_dir=Path(tmp.name) / "data2")

    def test_recreating_the_category_by_hand_allows_it_again(self):
        import_google(self.store, FakeGoogle())
        holiday = next(c for c in self.store.list_categories() if c["name"] == "节假日")
        self.store.delete_category(holiday["id"], holiday["revision"], USER, delete_entries=True)
        self.category("节假日")
        self.assertEqual(self.store.deleted_category_names(), [])
        report = import_google(self.store, FakeGoogle())
        self.assertEqual(report["calendars"], 2)  # 手动重建后，同名日历照常导入（不再被跳过）
        self.assertFalse(any("已被你删除" in w for w in report["warnings"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
