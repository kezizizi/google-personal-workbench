#!/usr/bin/env python3
"""收束建卡方式（#82）：先有日程/待办再设为行动卡；行动卡不带时间；删除“已停用”。"""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402

if not config.TEST_MODE or config.DATA_DIR.name == ".personal-workbench":
    raise RuntimeError("拒绝运行：需要 WORKBENCH_MODE=test 且 WORKBENCH_DATA_DIR 指向临时目录")

import action_cards  # noqa: E402
import assistant_skills  # noqa: E402
import candidate_landing  # noqa: E402
import overview  # noqa: E402
import store_backup  # noqa: E402
import store_db  # noqa: E402
import store_fixtures  # noqa: E402
import workbench_tools  # noqa: E402
from live_server import live_server  # noqa: E402
from store import Actor, InvalidInput, Store  # noqa: E402

USER = Actor(kind="user", source="ui")


class CardCreationRuleStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(data_dir=Path(self.tmp.name))
        self.category = self.store.create_category({"name": "研究", "color": "mist"}, USER)[0]["id"]

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_create_and_update_card_reject_time_fields_and_deprecated_status(self):
        with self.assertRaises(InvalidInput):
            self.store.create_card({"name": "带截止", "category": self.category, "due_at": "2031-05-10"}, USER)
        with self.assertRaises(InvalidInput):
            self.store.create_card({"name": "带截止2", "category": self.category, "deadline_at": "2031-05-10"}, USER)
        with self.assertRaises(InvalidInput):
            self.store.create_card({"name": "已停用卡", "category": self.category, "status": "deprecated"}, USER)

        card, _ = self.store.create_card({"name": "持续推进卡", "category": self.category, "goal": "长期推进"}, USER)
        self.assertNotIn("due_at", card)
        self.assertNotIn("deadline_at", card)
        with self.assertRaises(InvalidInput):
            self.store.update_card(card["id"], {"due_at": "2031-05-11"}, card["revision"], USER)
        with self.assertRaises(InvalidInput):
            self.store.update_card(card["id"], {"status": "deprecated"}, card["revision"], USER)

    def test_candidate_landing_disallows_new_card_and_allows_entry_and_append(self):
        self.assertNotIn("card", candidate_landing.LANDING_ACTIONS)
        self.assertNotIn("create_card", workbench_tools._TOOLS)

        card, _ = self.store.create_card({"name": "论文修改", "category": self.category}, USER)
        with self.assertRaises(InvalidInput):
            self.store.create_candidate({
                "summary": "持续跟进某事", "kind": "card", "mode": "create",
                "background": "背景", "goal": "目标",
            }, USER)
        c_ongoing, _ = self.store.create_candidate({
            "summary": "持续跟进某事", "kind": "", "mode": "create",
            "background": "背景", "goal": "目标",
        }, USER)
        # kind="card" should not be accepted or suggested as "card"
        suggestion = candidate_landing.suggest_landing(
            {"id": "C1", "summary": "某个事项", "kind": "", "mode": "ongoing"}, [card], [])
        self.assertNotEqual(suggestion["action"], "card")

        with self.assertRaises(InvalidInput):
            self.store.confirm_candidate(c_ongoing["id"], c_ongoing["revision"], {"action": "card"})

        # Undated todo candidate lands as undated todo entry with source_text in notes
        c_todo, _ = self.store.create_candidate({
            "summary": "补交材料", "kind": "task", "mode": "create",
            "due_at": "", "background": "群通知", "goal": "提交",
            "source_text": "张三 09:00: 请尽快补交材料",
        }, USER)
        _, result, _ = self.store.confirm_candidate(c_todo["id"], c_todo["revision"], {"action": "entry"})
        self.assertEqual(result["kind"], "entry")
        entry = self.store.get_calendar_entry(result["id"])
        self.assertEqual(entry["kind"], "todo")
        self.assertEqual(entry["due_at"], "")
        self.assertIn("请尽快补交材料", entry["notes"])

        # Append still works
        c_append, _ = self.store.create_candidate({
            "summary": "论文修改", "kind": "task", "mode": "append",
            "target_project_id": card["id"], "goal": "已完成二稿",
        }, USER)
        _, append_res, _ = self.store.confirm_candidate(
            c_append["id"], c_append["revision"], {"action": "append", "card_id": card["id"]})
        self.assertEqual(append_res["kind"], "append")
        updated = self.store.get_card(card["id"])
        self.assertTrue(any("已完成二稿" in line for line in updated["progress"]))


class CardMigrationTest(unittest.TestCase):
    def test_migration_converts_legacy_deadline_and_deprecated_with_backup_and_idempotency(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            db = store_db.Database(root / store_db.DB_NAME)
            db.open()
            try:
                with db.transaction():
                    db.create_schema()
                    db.save_documents(
                        projects={
                            "version": "2.0",
                            "categories": [{"id": "cat-1", "name": "工作", "color": "mist"}],
                            "projects": [
                                {
                                    "id": "CARD-DUE",
                                    "name": "旧带截止卡",
                                    "category": "cat-1",
                                    "status": "in_progress",
                                    "background": "旧背景",
                                    "goal": "旧目标",
                                    "deadline_at": "2031-06-15",
                                    "completed": [],
                                    "revision": 2,
                                },
                                {
                                    "id": "CARD-DEP",
                                    "name": "旧已停用卡",
                                    "category": "cat-1",
                                    "status": "deprecated",
                                    "background": "",
                                    "goal": "",
                                    "completed": [],
                                    "revision": 1,
                                },
                                {
                                    "id": "CARD-BOTH",
                                    "name": "旧停用带截止卡",
                                    "category": "cat-1",
                                    "status": "deprecated",
                                    "background": "",
                                    "goal": "",
                                    "deadline_at": "2031-06-20",
                                    "completed": [],
                                    "revision": 3,
                                },
                            ],
                        },
                        schedules=[],
                        assign_revisions=False,
                    )
            finally:
                db.close()

            store = Store(data_dir=root)
            try:
                # 1. Pre-migration backup created
                backups = store_backup.list_backups(root / "backups")
                self.assertTrue(any(b["kind"] == "pre-migrate" for b in backups), backups)

                # 2. Cards cleaned & statuses migrated
                raw_cards = {c["id"]: c for c in store._db.load_cards()}
                for cid in ("CARD-DUE", "CARD-DEP", "CARD-BOTH"):
                    self.assertNotIn("deadline_at", raw_cards[cid])
                    self.assertNotIn("due_at", raw_cards[cid])
                self.assertEqual(raw_cards["CARD-DUE"]["status"], "in_progress")
                self.assertEqual(raw_cards["CARD-DEP"]["status"], "archived")
                self.assertEqual(raw_cards["CARD-BOTH"]["status"], "archived")

                # 3. Todo entries created and linked to cards
                entries = store.list_calendar_entries()
                due_entries = [e for e in entries if e["card_id"] == "CARD-DUE"]
                self.assertEqual(len(due_entries), 1)
                self.assertEqual((due_entries[0]["kind"], due_entries[0]["due_at"], due_entries[0]["status"]),
                                 ("todo", "2031-06-15", "open"))
                both_entries = [e for e in entries if e["card_id"] == "CARD-BOTH"]
                self.assertEqual(len(both_entries), 1)
                self.assertEqual((both_entries[0]["kind"], both_entries[0]["due_at"], both_entries[0]["status"]),
                                 ("todo", "2031-06-20", "done"))
                entry_count = len(entries)
                revs = {cid: raw_cards[cid]["revision"] for cid in raw_cards}
            finally:
                store.close()

            # 4. Idempotent on second open
            store2 = Store(data_dir=root)
            try:
                self.assertEqual(len(store2.list_calendar_entries()), entry_count)
                raw_cards2 = {c["id"]: c for c in store2._db.load_cards()}
                self.assertEqual({cid: raw_cards2[cid]["revision"] for cid in raw_cards2}, revs)
            finally:
                store2.close()
                store_db.close_all()


class CardCreationRuleHttpTest(unittest.TestCase):
    def test_http_rejects_card_with_time_and_populates_next_schedule_on_overview(self):
        import re
        with live_server() as (port, _, _):
            url = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{url}/", timeout=10) as home:
                html = home.read().decode("utf-8", errors="replace")
            match = re.search(r'<meta name="workbench-csrf" content="([^"]+)"', html)
            csrf = match.group(1) if match else ""
            def request(method, path, body=None):
                data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers = {"X-CSRF-Token": csrf, "Content-Type": "application/json"} if body is not None else {}
                req = urllib.request.Request(f"{url}{path}", data=data, headers=headers, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            status, _ = request("POST", "/api/projects/upsert", {
                "action": "create", "name": "带截止卡", "deadline_at": "2031-05-10",
            })
            self.assertEqual(status, 400)

            status, _ = request("POST", "/api/projects/upsert", {
                "action": "create", "name": "带本地日程卡", "local_schedule": True, "deadline_at": "2031-05-10",
            })
            self.assertEqual(status, 400)

            status, created_entry = request("POST", "/api/store/calendar-entries", {
                "op": "create",
                "fields": {"kind": "event", "title": "准备PPE故事", "start_at": "2031-05-15T14:00", "end_at": "2031-05-15T15:00"},
            })
            self.assertEqual(status, 200)
            entry_id = created_entry["item"]["id"]
            rev = created_entry["item"]["revision"]

            status, promoted = request("POST", "/api/store/calendar-entries", {
                "op": "create_card", "id": entry_id, "expected_revision": rev,
            })
            self.assertEqual(status, 200)
            card_id = promoted["item"]["card_id"]

            status, ov = request("GET", "/api/overview")
            self.assertEqual(status, 200)
            card = next(p for p in ov["projects"] if p["id"] == card_id)
            self.assertIsNotNone(card.get("next_schedule"))
            self.assertEqual(card["next_schedule"]["id"], entry_id)
            ev = next(e for e in ov["calendar_events"] if e["id"] == entry_id)
            self.assertEqual(ev["bound_project_id"], card_id)


if __name__ == "__main__":
    unittest.main()
