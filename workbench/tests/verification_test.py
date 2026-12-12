#!/usr/bin/env python3
"""助手回写的待核验条目与卡片动态（#50，ADR 0024）：原子确认、退回、失败回滚、旧库升级与接口。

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

import inbox  # noqa: E402
import store_db  # noqa: E402
from live_server import live_server  # noqa: E402
from store import Actor, InvalidInput, NotFound, RevisionConflict, Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

NOW = dt.datetime(2031, 5, 8, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
USER = Actor(source="test")
CODEX = Actor(kind="assistant", name="Codex", dispatch_id="DSP-1", source="projects/upsert")


class StoreVerification(unittest.TestCase):
    def setUp(self):
        self.scratch = temp_directory()
        self.root = self.scratch.__enter__()
        self.store = Store(data_dir=Path(self.root), clock=lambda: NOW)
        self.addCleanup(self.scratch.__exit__, None, None, None)
        self.addCleanup(self.store.close)
        self.card, _ = self.store.create_card({"name": "申报材料", "status": "in_progress"}, USER)
        self.step, _ = self.store.create_step(self.card["id"], {"text": "整理附件"}, USER)

    def snapshot(self):
        return (self.store.list_cards(), self.store.list_steps(self.card["id"]),
                self.store.list_verifications(), self.store.list_activity(limit=None))

    def propose(self, **changes):
        changes = changes or {"progress": "第二章写完"}
        row, _ = self.store.create_verification(self.card["id"], changes, CODEX, session_id="sess-7")
        return row

    def events(self):
        feed = queue.Queue()
        context = self.store.changes.attach(feed)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return feed

    def test_a_report_changes_nothing_until_the_user_confirms(self):
        before = self.store.list_cards()
        row = self.propose(progress="第二章写完", status="done")
        self.assertEqual(self.store.list_cards(), before)
        self.assertEqual(self.store.get_card(self.card["id"])["status"], "in_progress")
        self.assertEqual((row["state"], row["agent"], row["dispatch_id"], row["session_id"], row["card_id"]),
                         ("pending", "Codex", "DSP-1", "sess-7", self.card["id"]))
        proposed = self.store.list_activity(card_id=self.card["id"], entity="verification")[0]
        self.assertEqual((proposed["action"], proposed["actor"]["kind"], proposed["actor"]["name"]),
                         ("proposed", "assistant", "Codex"))

    def test_confirm_applies_progress_status_steps_and_attachments_in_one_step(self):
        row = self.propose(progress="材料齐了", status="done", attachments=["C:/files/a.pdf"],
                           steps=[{"id": self.step["id"], "status": "done", "blocker": "暂无"}])
        feed = self.events()
        verification, card, entries = self.store.confirm_verification(row["id"], row["revision"])
        self.assertEqual(verification["state"], "confirmed")
        self.assertEqual(card["status"], "done")
        stored = self.store.get_card(self.card["id"])
        self.assertEqual(stored["revision"], self.card["revision"] + 1)
        self.assertTrue(stored["progress"][-1].endswith("[Codex] 材料齐了"))
        self.assertEqual(self.store.get_step(self.card["id"], self.step["id"])["status"], "done")
        self.assertEqual(self.store.read_projects_doc()["projects"][0]["attachments"], ["C:/files/a.pdf"])
        entry, = entries
        self.assertEqual((entry["entity"], entry["action"], entry["card_id"]), ("card", "updated", self.card["id"]))
        self.assertEqual((entry["actor"]["kind"], entry["actor"]["name"], entry["actor"]["dispatch_id"]),
                         ("assistant", "Codex", "DSP-1"))
        self.assertEqual((entry["verification_id"], entry["confirmed_by"], entry["session_id"]),
                         (row["id"], "user", "sess-7"))
        self.assertIn(entry["id"], [item["id"] for item in self.store.list_activity(card_id=self.card["id"])])
        self.assertEqual([(event["entity"], event["action"]) for event in iter_events(feed)], [("card", "updated")])
        with self.assertRaises(InvalidInput):  # 不能重复确认
            self.store.confirm_verification(row["id"], verification["revision"])

    def test_returning_keeps_the_card_and_records_the_reason_for_the_assistant(self):
        row = self.propose(status="done")
        cards = self.store.list_cards()
        returned, entry = self.store.return_verification(row["id"], row["revision"], "证据不足，请补充截图")
        self.assertEqual((returned["state"], returned["return_reason"]), ("returned", "证据不足，请补充截图"))
        self.assertEqual(self.store.list_cards(), cards)
        self.assertEqual(self.store.get_card(self.card["id"])["status"], "in_progress")
        self.assertEqual((entry["entity"], entry["action"], entry["reason"], entry["card_id"]),
                         ("verification", "returned", "证据不足，请补充截图", self.card["id"]))
        self.assertEqual(entry["actor"]["kind"], "user")
        seen = self.store.list_verifications(dispatch_id="DSP-1")
        self.assertEqual([(item["state"], item["return_reason"]) for item in seen], [("returned", "证据不足，请补充截图")])
        with self.assertRaises(InvalidInput):
            self.store.confirm_verification(row["id"], returned["revision"])
        with self.assertRaises(InvalidInput):
            self.store.return_verification(row["id"], returned["revision"], "再退一次")

    def test_invalid_reports_are_refused_up_front(self):
        for changes in ({}, {"status": "weird"}, {"steps": [{"id": "N-nope", "status": "done"}]},
                        {"steps": [{"id": self.step["id"], "status": "paused"}]}, {"name": "改名"},
                        {"progress": 5}):
            with self.subTest(changes=changes), self.assertRaises(InvalidInput):
                self.store.create_verification(self.card["id"], changes, CODEX)
        with self.assertRaises(NotFound):
            self.store.create_verification("missing", {"progress": "x"}, CODEX)
        with self.assertRaises(InvalidInput):
            self.store.create_verification(self.card["id"], {"progress": "x"}, USER)
        self.assertEqual(self.store.list_verifications(), [])

    def test_stale_revision_and_a_vanished_step_leave_the_item_pending(self):
        row = self.propose(steps=[{"id": self.step["id"], "status": "done"}])
        with self.assertRaises(RevisionConflict):
            self.store.confirm_verification(row["id"], row["revision"] + 1)
        self.store.delete_step(self.card["id"], self.step["id"], self.store.get_step(self.card["id"], self.step["id"])["revision"], USER)
        before = self.snapshot()
        with self.assertRaises(InvalidInput):
            self.store.confirm_verification(row["id"], row["revision"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.get_verification(row["id"])["state"], "pending")
        self.store.return_verification(row["id"], row["revision"], "步骤已删除")  # 仍可退回

    def test_a_closed_card_cannot_take_new_reports(self):
        row = self.propose()
        self.store.update_card(self.card["id"], {"status": "archived"}, self.store.get_card(self.card["id"])["revision"], USER)
        with self.assertRaises(InvalidInput):
            self.store.confirm_verification(row["id"], row["revision"])
        with self.assertRaises(InvalidInput):
            self.store.create_verification(self.card["id"], {"progress": "x"}, CODEX)

    def test_database_failure_rolls_back_confirm_and_return(self):
        for command in ("confirm", "return"):
            row = self.propose(progress=f"{command}-进展", status="done")
            before = self.snapshot()
            feed = self.events()
            original = store_db.Database.append_activity

            def failing(database, entry, _original=original):
                _original(database, entry)  # 动态已写入，随后失败：整个事务必须撤销
                raise sqlite3.OperationalError("disk I/O error")

            with patch.object(store_db.Database, "append_activity", failing):
                with self.assertRaises(Exception) as caught:
                    if command == "confirm":
                        self.store.confirm_verification(row["id"], row["revision"])
                    else:
                        self.store.return_verification(row["id"], row["revision"], "原因")
            self.assertEqual(caught.exception.write_state["failed_step"], "database")
            self.assertEqual(self.snapshot(), before, command)
            self.assertEqual(self.store.get_verification(row["id"])["state"], "pending")
            self.assertEqual(list(iter_events(feed)), [], "失败的事务不能发布 store_change")
            self.store.return_verification(row["id"], row["revision"], "清理")

    def test_a_database_made_before_verifications_existed_is_upgraded_on_open(self):
        card_id = self.card["id"]
        self.store.close()
        store_db.forget(Path(self.root) / store_db.DB_NAME)
        connection = sqlite3.connect(str(Path(self.root) / store_db.DB_NAME))
        connection.execute("DROP TABLE verifications")
        connection.commit()
        connection.close()
        reopened = Store(data_dir=Path(self.root), clock=lambda: NOW)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.list_verifications(), [])
        row, _ = reopened.create_verification(card_id, {"progress": "升级后可写"}, CODEX)
        self.assertEqual(reopened.get_verification(row["id"])["state"], "pending")
        self.assertIn("verifications", reopened.export_json())


def iter_events(feed):
    while not feed.empty():
        yield feed.get_nowait()


class VerificationApi(unittest.TestCase):
    def test_agent_writeback_becomes_a_verification_the_user_confirms_or_returns(self):
        with live_server() as (port, _data_dir, _scratch):
            base = f"http://127.0.0.1:{port}/"
            csrf = urllib.request.urlopen(base).read().decode("utf-8").split('name="workbench-csrf" content="')[1].split('"')[0]

            def call(path, body=None):
                request = urllib.request.Request(
                    base + path, data=None if body is None else json.dumps(body).encode(),
                    headers={"X-CSRF-Token": csrf, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(request) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            _, created = call("api/store/cards", {"op": "create", "fields": {"name": "论文初稿", "status": "in_progress"}})
            card = created["item"]
            _, step = call("api/store/steps", {"op": "create", "card_id": card["id"], "fields": {"text": "写第二章"}})
            step = step["item"]

            status, reported = call("api/projects/upsert", {
                "action": "update", "actor": "agent", "id": card["id"], "agent": "Codex", "session_id": "sess-9",
                "add_progress": "第二章写完", "status": "done", "node_updates": [{"id": step["id"], "status": "done"}]})
            self.assertEqual(status, 200, reported)
            self.assertTrue(reported["pending_verification"])
            self.assertNotIn("project", reported)
            status, refused = call("api/projects/upsert", {"action": "update", "actor": "agent", "id": card["id"],
                                                           "name": "偷偷改名"})
            self.assertEqual(status, 400, refused)
            status, refused = call("api/projects/upsert", {"action": "update", "actor": "agent", "id": card["id"],
                                                           "add_progress": "x", "node_updates": [{"id": "N-nope", "status": "done"}]})
            self.assertEqual(status, 400, refused)
            self.assertEqual(call(f"api/store/cards?id={card['id']}")[1]["item"]["status"], "in_progress")

            _, listing = call("api/inbox")
            self.assertEqual({row["type"]: row["count"] for row in listing["types"]},
                             {"candidate": 0, "verification": 1, "proposal": 0, "collection_scope": 0, "review": 0, "preference": 0, "learning_review": 0, "suggestion": 0})
            item, = listing["items"]
            self.assertEqual((item["type"], item["source"], item["card"]["id"]), ("verification", "Codex", card["id"]))
            self.assertEqual(item["verification"]["session_id"], "sess-9")
            self.assertEqual(call("api/inbox?type=candidate")[1]["items"], [])
            self.assertEqual(call("api/overview?refresh=0")[1]["candidate_count"], 1)
            overview = call("api/overview?refresh=0")[1]
            counts = {row["type"]: row["count"] for row in overview["inbox_types"]}
            self.assertEqual(counts["verification"], 1)
            self.assertEqual(sum(counts.values()), overview["candidate_count"])

            # 第二条被退回，卡片不变
            _, second = call("api/projects/upsert", {"action": "update", "actor": "agent", "id": card["id"],
                                                     "agent": "Codex", "add_progress": "顺手改了别的"})
            status, outcome = call("api/inbox/verifications", {"action": "return", "items": [
                {"id": second["verification"]["id"], "expected_revision": second["verification"]["revision"],
                 "reason": "与本卡无关"}]})
            self.assertEqual(status, 200, outcome)
            self.assertTrue(outcome["results"][0]["ok"])
            self.assertEqual(call(f"api/store/cards?id={card['id']}")[1]["item"]["status"], "in_progress")

            status, outcome = call("api/inbox/verifications", {"action": "confirm", "items": [
                {"id": item["id"], "expected_revision": item["verification"]["revision"]},
                {"id": "missing", "expected_revision": 1}]})
            self.assertEqual(status, 200, outcome)
            self.assertEqual([row["ok"] for row in outcome["results"]], [True, False])
            self.assertEqual(outcome["results"][0]["card"]["status"], "done")
            self.assertEqual(call("api/inbox/verifications", {"action": "bogus", "items": [{"id": "x"}]})[0], 400)
            done = call(f"api/store/cards?id={card['id']}")[1]["item"]
            self.assertEqual(done["status"], "done")
            self.assertTrue(done["progress"][-1].endswith("[Codex] 第二章写完"))
            self.assertEqual(call(f"api/store/steps?card_id={card['id']}&id={step['id']}")[1]["item"]["status"], "done")

            _, handled = call("api/inbox?state=handled&type=verification")
            self.assertEqual(sorted(row["state"] for row in handled["items"]), ["confirmed", "returned"])
            self.assertEqual(call("api/overview?refresh=0")[1]["candidate_count"], 0)

            _, feed = call(f"api/store/activity?card_id={card['id']}")
            kinds = [(row["entity"], row["action"], row["actor"]["kind"]) for row in feed["items"]]
            self.assertIn(("card", "updated", "assistant"), kinds)
            self.assertIn(("verification", "returned", "user"), kinds)
            self.assertIn(("verification", "proposed", "assistant"), kinds)
            confirmed = next(row for row in feed["items"] if row.get("verification_id") == item["id"])
            self.assertEqual((confirmed["actor"]["name"], confirmed["session_id"], confirmed["confirmed_by"]),
                             ("Codex", "sess-9", "user"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
