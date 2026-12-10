#!/usr/bin/env python3
"""学习建议（#67，ADR 0038）：从候选的确认/忽略记录、忽略原因和用户本人的消息生成
身份档案与采集范围的修改建议；建议带依据，接受才生效，拒绝后不再提出。

只用临时数据目录里的隔离 Store，档案与规则的写入都指向临时位置，不读写真实数据目录。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import identity_profile  # noqa: E402
import inbox  # noqa: E402
import learning_suggestions as learning  # noqa: E402
from store import Actor, InvalidInput, Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

NOW = dt.datetime(2031, 5, 8, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
MESSAGES = [{"role": "user", "content": "我是三年级二班的班主任，家委群里的事我都要看"},
            {"role": "assistant", "content": "好的"},
            {"role": "user", "content": "各种团购群的消息不用管"}]


def make_store(root):
    return Store(data_dir=Path(root), clock=lambda: NOW)


def seed(store, *, confirmed=3, ignored=3):
    """夹具历史：几条确认的、几条带原因忽略的候选。返回候选 id 列表。"""
    ids = []
    for index in range(confirmed):
        row, _ = store.create_candidate({"summary": f"家委群：周五交材料{index}", "kind": "task",
                                         "evidence": "家委群 张老师：周五前交材料"}, Actor(source="test"))
        store.confirm_candidate(row["id"], row["revision"], {"action": "card"})
        ids.append(row["id"])
    for index in range(ignored):
        row, _ = store.create_candidate({"summary": f"团购群：拼单{index}", "kind": "task",
                                         "evidence": "水果团购群：今日拼单"}, Actor(source="test"))
        store.ignore_candidate(row["id"], row["revision"], Actor(source="test"), "团购群，和我无关")
        ids.append(row["id"])
    return ids


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_directory()
        root = Path(self.tmp.__enter__())
        self.addCleanup(self.tmp.__exit__, None, None, None)
        self.store = make_store(root)
        self.addCleanup(self.store.close)
        self.profile_path = root / "identity_profile.json"
        self.rules = []
        for target, value in (("identity_profile._path", lambda: self.profile_path),
                              ("learning_suggestions.load_user_messages", lambda: [m["content"] for m in MESSAGES if m["role"] == "user"]),
                              ("learning_suggestions.current_rules", lambda: list(self.rules)),
                              ("learning_suggestions.write_rule", lambda rule: self.rules.append(rule))):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ids = seed(self.store)

    def model(self, *suggestions, ok=True, raw=None):
        calls = []

        def call(request, timeout=None, single_attempt=False):
            calls.append(request)
            return ok, raw if raw is not None else json.dumps({"suggestions": list(suggestions)}, ensure_ascii=False), "stub"

        call.calls = calls
        return call

    def refs(self):
        return {row["id"]: f"candidate:{row['id']}" for row in self.store.list_candidates()}

    def role_suggestion(self, **extra):
        message = "message:" + learning.message_ref(MESSAGES[0]["content"])
        return {"kind": "identity", "change": {"field": "roles", "value": "班主任"}, "reason": "你自己说过",
                "evidence": [message, f"candidate:{self.ids[0]}"], **extra}

    def scope_suggestion(self):
        return {"kind": "scope", "change": {"match": "keyword", "value": "团购", "scope": "group", "action": "exclude"},
                "reason": "三次忽略都因为团购群", "evidence": [f"candidate:{self.ids[3]}", f"candidate:{self.ids[4]}"]}


class IgnoreReason(Base):
    def test_reason_is_kept_and_cleared_on_restore(self):
        row = next(item for item in self.store.list_candidates() if item["state"] == "ignored")
        self.assertEqual(row["ignore_reason"], "团购群，和我无关")
        restored, _ = self.store.restore_candidate(row["id"], row["revision"], Actor(source="test"))
        self.assertEqual(restored["ignore_reason"], "")

    def test_inbox_ignore_accepts_optional_reason(self):
        row, _ = self.store.create_candidate({"summary": "另一条", "kind": "task"}, Actor(source="test"))
        result = inbox.apply_candidates(self.store, "ignore", [{"id": row["id"], "expected_revision": row["revision"],
                                                                 "reason": "重复提醒"}])
        self.assertEqual(result[0]["candidate"]["ignore_reason"], "重复提醒")


class Signals(Base):
    def test_reminder_counts_unanalysed_records_and_messages(self):
        self.assertEqual(learning.review_due(self.store), 8)  # 6 条处理过的候选 + 2 条本人消息
        self.assertEqual(inbox.build_queue(self.store, item_type="learning_review")["items"][0]["type"], "learning_review")

    def test_pending_candidates_are_not_signals(self):
        self.store.create_candidate({"summary": "还没处理", "kind": "task"}, Actor(source="test"))
        self.assertEqual(learning.review_due(self.store), 8)


class Review(Base):
    def test_fixture_history_yields_suggestions_with_evidence(self):
        result = learning.run_review(self.store, self.model(self.role_suggestion(), self.scope_suggestion()))
        self.assertEqual((result["ok"], result["created"]), (True, 2))
        rows = self.store.list_learning_suggestions(states=("suggested",))
        identity = next(row for row in rows if row["kind"] == "identity")
        self.assertEqual(identity["change"], {"field": "roles", "value": "班主任"})
        kinds = {item["kind"] for item in identity["evidence"]}
        self.assertEqual(kinds, {"message", "candidate"})
        self.assertTrue(all(item["text"] for item in identity["evidence"]))
        scope = next(row for row in rows if row["kind"] == "scope")
        self.assertIn("团购群，和我无关", json.dumps(scope["evidence"], ensure_ascii=False))

    def test_model_sees_reasons_and_user_messages(self):
        model = self.model()
        learning.run_review(self.store, model)
        self.assertIn("团购群，和我无关", model.calls[0])
        self.assertIn("三年级二班的班主任", model.calls[0])
        self.assertNotIn("好的", model.calls[0])  # 助手自己的话不是依据

    def test_suggestions_without_valid_evidence_are_dropped(self):
        bad = [{**self.role_suggestion(), "evidence": []},
               {**self.role_suggestion(), "evidence": ["candidate:不存在"]},
               {**self.role_suggestion(), "evidence": "candidate:x"},
               {"kind": "scope", "change": {"match": "bogus", "value": "x", "scope": "any", "action": "exclude"},
                "evidence": [f"candidate:{self.ids[3]}"]},
               {"kind": "other", "change": {}, "evidence": [f"candidate:{self.ids[3]}"]}]
        result = learning.run_review(self.store, self.model(*bad))
        self.assertEqual((result["ok"], result["created"]), (True, 0))

    def test_malformed_evidence_drops_only_that_suggestion(self):
        result = learning.run_review(self.store, self.model({**self.role_suggestion(), "evidence": [["candidate:x"]]},
                                                            self.scope_suggestion()))
        self.assertEqual((result["ok"], result["created"]), (True, 1))

    def test_pending_candidates_cannot_be_cited(self):
        row, _ = self.store.create_candidate({"summary": "待处理", "kind": "task"}, Actor(source="test"))
        result = learning.run_review(self.store, self.model({**self.role_suggestion(), "evidence": [f"candidate:{row['id']}"]}))
        self.assertEqual(result["created"], 0)

    def test_already_known_changes_are_not_suggested(self):
        state = identity_profile.confirmed()
        identity_profile.save({"names": [], "roles": ["班主任"], "organizations": [], "conversations": []}, state["revision"])
        self.rules.append({"match": "keyword", "value": "团购", "scope": "group", "action": "exclude"})
        result = learning.run_review(self.store, self.model(self.role_suggestion(), self.scope_suggestion()))
        self.assertEqual(result["created"], 0)

    def test_review_marks_records_so_reminder_goes_away(self):
        learning.run_review(self.store, self.model())
        self.assertEqual(learning.review_due(self.store), 0)

    def test_failure_keeps_reminder(self):
        result = learning.run_review(self.store, self.model(ok=False, raw="模型额度用完"))
        self.assertFalse(result["ok"])
        self.assertIn("额度", result["error"])
        self.assertEqual(learning.review_due(self.store), 8)
        self.assertFalse(learning.run_review(self.store, self.model(raw="不是 JSON"))["ok"])

    def test_review_needs_enough_signals(self):
        with patch.object(learning, "load_user_messages", lambda: []):
            self.store.save_learning_review_state({"reviewed_ids": [f"candidate:{i}" for i in self.ids[:4]]})
            with self.assertRaises(InvalidInput):
                learning.run_review(self.store, self.model())


class Answering(Base):
    def make(self, *raw):
        learning.run_review(self.store, self.model(*raw))
        return self.store.list_learning_suggestions(states=("suggested",))

    def test_nothing_changes_until_accepted(self):
        self.make(self.role_suggestion(), self.scope_suggestion())
        self.assertFalse(self.profile_path.exists())
        self.assertEqual(self.rules, [])

    def test_accepting_identity_uses_the_profile_save_path(self):
        row = next(item for item in self.make(self.role_suggestion()))
        result = inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": row["revision"]}])
        self.assertTrue(result[0]["ok"], result)
        state = identity_profile.confirmed()
        self.assertEqual(state["profile"]["roles"], ["班主任"])
        self.assertTrue(state["revision"])
        self.assertEqual(self.store.get_learning_suggestion(row["id"])["state"], "accepted")

    def test_accepting_with_edit_and_conversation_role(self):
        message = "message:" + learning.message_ref(MESSAGES[0]["content"])
        row = self.make({"kind": "identity", "change": {"field": "conversations", "conversation": "家委群", "role": "班主任"},
                         "evidence": [message]})[0]
        inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": row["revision"],
                                                        "change": {"field": "conversations", "conversation": "家委群",
                                                                   "role": "三年级二班班主任"}}])
        self.assertEqual(identity_profile.confirmed()["profile"]["conversations"],
                         [{"conversation": "家委群", "role": "三年级二班班主任"}])

    def test_accepting_scope_writes_one_rule(self):
        row = self.make(self.scope_suggestion())[0]
        inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": row["revision"]}])
        self.assertEqual(self.rules, [{"match": "keyword", "value": "团购", "scope": "group", "action": "exclude"}])

    def test_invalid_edit_is_refused_and_suggestion_stays(self):
        row = self.make(self.scope_suggestion())[0]
        result = inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": row["revision"],
                                                                 "change": {"match": "bogus", "value": "", "scope": "x", "action": "y"}}])
        self.assertFalse(result[0]["ok"])
        self.assertEqual(self.rules, [])
        self.assertEqual(self.store.get_learning_suggestion(row["id"])["state"], "suggested")

    def test_dismissed_suggestion_never_returns(self):
        row = self.make(self.role_suggestion())[0]
        inbox.apply_suggestions(self.store, "dismiss", [{"id": row["id"], "expected_revision": row["revision"]}])
        self.assertFalse(self.profile_path.exists())
        # 又来了新的处理记录，模型仍给出同一条（换了写法）
        seed(self.store, confirmed=2, ignored=4)
        again = self.model({**self.role_suggestion(), "change": {"field": "roles", "value": " 班主任 "}})
        self.assertEqual(learning.run_review(self.store, again)["created"], 0)
        self.assertIn("班主任", again.calls[0])  # 已拒绝的告诉模型，要求不重复
        self.assertEqual(inbox.build_queue(self.store, item_type="suggestion")["items"], [])

    def test_accepted_suggestion_is_not_proposed_again_after_manual_removal(self):
        row = self.make(self.role_suggestion())[0]
        inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": row["revision"]}])
        state = identity_profile.confirmed()
        identity_profile.save({**state["profile"], "roles": []}, state["revision"])
        seed(self.store, confirmed=1, ignored=5)
        self.assertEqual(learning.run_review(self.store, self.model(self.role_suggestion()))["created"], 0)

    def test_already_handled_cannot_be_answered_twice(self):
        row = self.make(self.role_suggestion())[0]
        inbox.apply_suggestions(self.store, "dismiss", [{"id": row["id"], "expected_revision": row["revision"]}])
        later = self.store.get_learning_suggestion(row["id"])
        result = inbox.apply_suggestions(self.store, "accept", [{"id": row["id"], "expected_revision": later["revision"]}])
        self.assertFalse(result[0]["ok"])
        self.assertFalse(self.profile_path.exists())

    def test_inbox_lists_pending_and_handled(self):
        row = self.make(self.role_suggestion(), self.scope_suggestion())[0]
        queue = inbox.build_queue(self.store)
        counts = {item["type"]: item["count"] for item in queue["types"]}
        self.assertEqual(counts["suggestion"], 2)
        item = next(entry for entry in queue["items"] if entry["type"] == "suggestion")
        self.assertTrue(item["suggestion"]["evidence"])
        inbox.apply_suggestions(self.store, "dismiss", [{"id": row["id"], "expected_revision": row["revision"]}])
        handled = inbox.build_queue(self.store, item_type="suggestion", state="handled")["items"]
        self.assertEqual([entry["id"] for entry in handled], [row["id"]])


if __name__ == "__main__":
    unittest.main()
