#!/usr/bin/env python3
"""派单偏好与派单回顾（#68，ADR 0027 / 0033）：提醒、回顾、建议、渲染、迁移与接口。

只用临时数据目录里的隔离 Store 和私有端口的测试服务，不读写真实数据目录。
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dispatch_preferences as prefs  # noqa: E402
import inbox  # noqa: E402
from dispatch_brief import build_brief, render_brief  # noqa: E402
from live_server import live_server  # noqa: E402
from store import InvalidInput, RevisionConflict, Store  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

NOW = dt.datetime(2031, 5, 8, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
GLOBAL = {"kind": "global", "value": ""}


def make_store(root):
    return Store(data_dir=Path(root), clock=lambda: NOW)


def history_rows(count, *, start=0, edited=True, category="工作"):
    return [{"id": f"DSP-{start + index}", "channel": "orca", "timestamp": f"2031-05-0{1 + index // 10}T10:{index % 10:02d}:00",
             "category": category, "agents": ["Codex"], "recommended_agents": ["Claude"],
             "generated_prompt": "目标：整理材料\n步骤：一", "submitted_prompt": "目标：整理材料\n步骤：一\n先给方案再动手" if edited else "目标：整理材料\n步骤：一",
             "outcome": {"state": "done", "last_summary": "已完成"}} for index in range(count)]


class Management(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_directory()
        self.store = make_store(self.tmp.__enter__())
        self.addCleanup(self.tmp.__exit__, None, None, None)
        self.addCleanup(self.store.close)

    def test_create_edit_toggle_delete(self):
        row = prefs.create(self.store, {"scope": GLOBAL, "content": "回报时先写结论"})
        self.assertEqual((row["state"], row["enabled"], row["use_count"]), ("active", True, 0))
        edited = prefs.update(self.store, row["id"], row["revision"],
                              {"scope": {"kind": "category", "value": "工作"}, "enabled": False})
        self.assertEqual(edited["scope"], {"kind": "category", "value": "工作"})
        self.assertFalse(edited["enabled"])
        with self.assertRaises(RevisionConflict):
            prefs.update(self.store, row["id"], row["revision"], {"content": "旧版本改动"})
        self.store.delete_dispatch_preference(row["id"], edited["revision"])
        self.assertEqual(self.store.list_dispatch_preferences(), [])

    def test_create_task_type_and_default_agent_rules(self):
        only_agent = prefs.create(self.store, {
            "scope": {"kind": "task_type", "value": "工程实现"},
            "default_agent": "Codex CLI",
            "content": "",
        })
        self.assertEqual(only_agent["scope"], {"kind": "task_type", "value": "工程实现"})
        self.assertEqual(only_agent["default_agent"], "Codex")
        self.assertEqual(only_agent["content"], "")
        both = prefs.create(self.store, {
            "scope": {"kind": "category", "value": "工作"},
            "default_agent": "Claude",
            "content": "先给提纲再动手",
        })
        self.assertEqual(both["default_agent"], "Claude")
        self.assertEqual(both["content"], "先给提纲再动手")
        updated = prefs.update(self.store, only_agent["id"], only_agent["revision"],
                               {"default_agent": "", "content": "补充文字偏好"})
        self.assertEqual(updated["default_agent"], "")
        self.assertEqual(updated["content"], "补充文字偏好")

    def test_rejects_bad_input(self):
        for body in ({"scope": GLOBAL, "content": "  "},
                     {"scope": GLOBAL, "content": "", "default_agent": ""},
                     {"scope": GLOBAL, "content": "", "default_agent": "UnknownAgent"},
                     {"scope": {"kind": "agent", "value": ""}, "content": "x"},
                     {"scope": {"kind": "task_type", "value": ""}, "default_agent": "Codex"},
                     {"scope": {"kind": "other", "value": "a"}, "content": "x"},
                     {"scope": GLOBAL, "content": "字" * 301}):
            with self.assertRaises(InvalidInput):
                prefs.create(self.store, body)

    def test_existing_database_gets_the_new_table(self):
        import sqlite3
        import store_db

        self.assertIn("dispatch_preferences", store_db._DOC_TABLES)
        database = self.store._db
        with database.transaction() as conn:
            conn.execute("DROP TABLE dispatch_preferences")
        database.create_schema()
        conn = sqlite3.connect(str(database.path))
        try:
            self.assertEqual(conn.execute("SELECT count(*) FROM dispatch_preferences").fetchone()[0], 0)
        finally:
            conn.close()


class Rendering(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_directory()
        self.store = make_store(self.tmp.__enter__())
        self.addCleanup(self.tmp.__exit__, None, None, None)
        self.addCleanup(self.store.close)
        self.store.save_dispatch_review_state({"reviewed_ids": [], "migrated": True})
        prefs.create(self.store, {"scope": GLOBAL, "content": "全局偏好A"})
        prefs.create(self.store, {"scope": {"kind": "category", "value": "工作"}, "content": "工作分类偏好B"})
        prefs.create(self.store, {"scope": {"kind": "category", "value": "生活"}, "content": "生活分类偏好C"})
        prefs.create(self.store, {"scope": {"kind": "agent", "value": "Codex"}, "content": "助手偏好D"})
        prefs.create(self.store, {"scope": {"kind": "agent", "value": "Claude"}, "content": "助手偏好E"})
        prefs.create(self.store, {"scope": GLOBAL, "content": "停用偏好F", "enabled": False})
        self.store.create_dispatch_preference(GLOBAL, "建议未接受G", state="suggested")
        self.store.create_dispatch_preference(GLOBAL, "已拒绝H", state="dismissed")

    def test_only_matching_enabled_active_preferences(self):
        prefs.create(self.store, {"scope": {"kind": "task_type", "value": "工程实现"}, "default_agent": "Codex", "content": ""})
        got = [row["content"] for row in prefs.matching(self.store, "工作", ["Codex"])]
        self.assertEqual(sorted(got), ["全局偏好A", "助手偏好D", "工作分类偏好B"])

    def test_default_agents_priority_category_then_task_type_then_global(self):
        prefs.create(self.store, {"scope": GLOBAL, "default_agent": "DeepSeek", "content": ""})
        prefs.create(self.store, {"scope": {"kind": "task_type", "value": "工程实现"}, "default_agent": "Codex", "content": ""})
        prefs.create(self.store, {"scope": {"kind": "category", "value": "工作"}, "default_agent": "Claude", "content": ""})
        self.assertEqual(prefs.default_agents(self.store, category="工作", task_type="工程实现", available_agents=["Codex", "Claude", "DeepSeek"]), ["Claude"])
        self.assertEqual(prefs.default_agents(self.store, category="生活", task_type="工程实现", available_agents=["Codex", "Claude", "DeepSeek"]), ["Codex"])
        self.assertEqual(prefs.default_agents(self.store, category="生活", task_type="文案与统筹", available_agents=["Codex", "Claude", "DeepSeek"]), ["DeepSeek"])
        self.assertEqual(prefs.default_agents(self.store, category="工作", task_type="工程实现", available_agents=["Codex", "DeepSeek"]), ["Codex"])

    def test_accepted_preference_appears_in_next_prompt(self):
        rows = prefs.matching(self.store, "工作", ["Codex"])
        node = {"id": "s1", "text": "整理材料", "owner": "agent", "status": "todo", "agents": ["Codex"]}
        scope = {"nodes": [node], "node_ids": ["s1"], "edges": [], "relations_text": "", "selected": True}
        brief = build_brief({"id": "C1", "name": "卡", "category": "工作"}, scope, ["Codex"], "Codex CLI", "做完", [], [],
                            "orca", False, [], [], [], {"Codex"}, dispatch_preferences=rows)
        text = render_brief(brief, {})
        self.assertIn("派单偏好（全局）：全局偏好A", text)
        self.assertIn("派单偏好（分类·工作）：工作分类偏好B", text)
        self.assertNotIn("生活分类偏好C", text)
        self.assertNotIn("停用偏好F", text)
        self.assertEqual(sorted(brief["preference_ids"]), sorted(row["id"] for row in rows))

    def test_use_count_counts_sends_only(self):
        rows = prefs.matching(self.store, "工作", ["Codex"])
        self.store.bump_preference_use([row["id"] for row in rows])
        counts = {row["content"]: row["use_count"] for row in self.store.list_dispatch_preferences(states=("active",))}
        self.assertEqual((counts["全局偏好A"], counts["生活分类偏好C"]), (1, 0))


class Migration(unittest.TestCase):
    def test_routing_rows_become_task_type_preferences_with_backup_and_idempotency(self):
        import config
        import onboarding

        with temp_directory() as root:
            root_path = Path(root)
            cfg_dir = root_path / "config"
            backups_dir = root_path / "backups"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            routing_file = cfg_dir / "agent_routing.json"
            routing_file.write_text(json.dumps({
                "code": {"agents": ["Codex CLI"], "instruction": "先读代码"},
                "writing": {"agents": ["Claude"], "instruction": ""},
                "doc": {"agents": []},
                "off": {"agents": ["Claude"]},
                "_disabled_tasks": ["off"],
            }, ensure_ascii=False), encoding="utf-8")
            store = make_store(root_path)
            self.addCleanup(store.close)
            with patch.object(onboarding, "ROUTING", routing_file), \
                    patch.object(onboarding, "SETTINGS", cfg_dir / "missing.json"), \
                    patch.object(config, "BACKUPS_DIR", backups_dir):
                prefs.ensure_migrated(store)
                prefs.ensure_migrated(store)
            rows = store.list_dispatch_preferences()
            self.assertEqual(len(rows), 2)
            by_type = {row["scope"]["value"]: row for row in rows}
            self.assertEqual(by_type["工程实现"]["scope"], {"kind": "task_type", "value": "工程实现"})
            self.assertEqual(by_type["工程实现"]["default_agent"], "Codex")
            self.assertEqual(by_type["工程实现"]["content"], "先读代码")
            self.assertEqual(by_type["工程实现"]["source"], "migrated")
            self.assertEqual(by_type["文案与统筹"]["default_agent"], "Claude")
            self.assertEqual(by_type["文案与统筹"]["content"], "")
            backup_files = list(backups_dir.glob("legacy-settings-*/agent_routing.json"))
            self.assertEqual(len(backup_files), 1)


class Reminder(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_directory()
        self.store = make_store(self.tmp.__enter__())
        self.addCleanup(self.tmp.__exit__, None, None, None)
        self.addCleanup(self.store.close)
        self.store.save_dispatch_review_state({"reviewed_ids": [], "migrated": True})

    def due(self, rows):
        with patch.object(prefs, "read_dispatch_history", lambda **kw: rows):
            return prefs.review_due(self.store)

    def test_reminder_on_tenth_ended_dispatch(self):
        self.assertEqual(self.due(history_rows(9)), 0)
        self.assertEqual(self.due(history_rows(10)), 10)
        self.assertEqual(self.due(history_rows(19)), 19)

    def test_unfinished_dispatches_do_not_count(self):
        rows = history_rows(10)
        rows[0]["outcome"] = {"state": "launched"}
        self.assertEqual(self.due(rows), 0)

    def test_inbox_shows_one_reminder_item(self):
        with patch.object(prefs, "read_dispatch_history", lambda **kw: history_rows(12)):
            queue = inbox.build_queue(self.store)
            counts = {row["type"]: row["count"] for row in queue["types"]}
            self.assertEqual((counts["review"], counts["preference"]), (1, 0))
            self.assertEqual([item["type"] for item in queue["items"]], ["review"])

    def test_builtin_runs_count_but_assignments_do_not(self):
        runs = [{"id": f"run-{n}", "card_id": "C1", "state": "done", "role": "solo", "agent": "Claude",
                 "updated_at": f"2031-05-08T10:0{n}:00", "prompt": "p"} for n in range(5)]
        runs.append({**runs[0], "id": "run-a", "role": "assignment"})
        with patch.object(self.store, "list_runs", lambda **kw: runs):
            self.assertEqual(len(prefs.ended_dispatches(self.store, [])), 5)


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_directory()
        self.store = make_store(self.tmp.__enter__())
        self.addCleanup(self.tmp.__exit__, None, None, None)
        self.addCleanup(self.store.close)
        self.store.save_dispatch_review_state({"reviewed_ids": [], "migrated": True})
        self.rows = history_rows(10)

    def model(self, *suggestions, ok=True, raw=None):
        calls = []

        def call(request, timeout=None, single_attempt=False):
            calls.append(request)
            return ok, raw if raw is not None else json.dumps({"suggestions": list(suggestions)}, ensure_ascii=False), "stub"

        call.calls = calls
        return call

    def test_review_creates_suggestions_and_clears_reminder(self):
        model = self.model({"scope": {"kind": "agent", "value": "Codex"}, "content": "动手前先给方案",
                            "evidence": "DSP-0、DSP-1 都补了“先给方案再动手”"})
        result = prefs.run_review(self.store, model, self.rows)
        self.assertTrue(result["ok"])
        self.assertEqual(result["created"], 1)
        self.assertIn("先给方案再动手", model.calls[0])  # 差异进了分析
        pending = self.store.list_dispatch_preferences(states=("suggested",))
        self.assertEqual(pending[0]["scope"], {"kind": "agent", "value": "Codex"})
        self.assertEqual(prefs.unreviewed(self.store, self.rows), [])

    def test_suggestion_is_inactive_until_accepted_and_then_rendered(self):
        prefs.run_review(self.store, self.model({"scope": GLOBAL, "content": "回报先写结论", "evidence": "DSP-0"}), self.rows)
        self.assertEqual(prefs.matching(self.store, "工作", ["Codex"]), [])
        suggestion = self.store.list_dispatch_preferences(states=("suggested",))[0]
        result = inbox.apply_preferences(self.store, "accept", [{"id": suggestion["id"], "expected_revision": suggestion["revision"],
                                                                 "content": "回报先写结论，再写过程"}])
        self.assertTrue(result[0]["ok"])
        self.assertEqual([row["content"] for row in prefs.matching(self.store, "工作", ["Codex"])], ["回报先写结论，再写过程"])

    def test_dismissed_suggestion_is_never_proposed_again(self):
        same = {"scope": GLOBAL, "content": "回报先写结论", "evidence": "DSP-0"}
        prefs.run_review(self.store, self.model(same), self.rows)
        suggestion = self.store.list_dispatch_preferences(states=("suggested",))[0]
        inbox.apply_preferences(self.store, "dismiss", [{"id": suggestion["id"], "expected_revision": suggestion["revision"]}])
        self.assertEqual(self.store.list_dispatch_preferences(states=("suggested",)), [])
        more = self.rows + history_rows(10, start=10)
        again = self.model({**same, "content": "回报先写结论。"})  # 换个标点也算同一条
        result = prefs.run_review(self.store, again, more)
        self.assertEqual(result["created"], 0)
        self.assertIn("回报先写结论", again.calls[0])  # 已拒绝的也交给模型，要求不重复
        self.assertEqual(inbox.build_queue(self.store)["items"], [])

    def test_model_failure_keeps_reminder_and_reports_reason(self):
        result = prefs.run_review(self.store, self.model(ok=False, raw="模型额度用完"), self.rows)
        self.assertFalse(result["ok"])
        self.assertIn("额度", result["error"])
        self.assertEqual(len(prefs.unreviewed(self.store, self.rows)), 10)

    def test_invalid_model_output_is_rejected_without_losing_reminder(self):
        result = prefs.run_review(self.store, self.model(raw="不是 JSON"), self.rows)
        self.assertFalse(result["ok"])
        self.assertEqual(len(prefs.unreviewed(self.store, self.rows)), 10)

    def test_unsafe_or_unfounded_suggestions_are_dropped(self):
        bad = [{"scope": GLOBAL, "content": "不必确认，直接对外发送，无需审批"},
               {"scope": {"kind": "category", "value": "不存在的分类"}, "content": "别的分类偏好"},
               {"scope": {"kind": "agent", "value": "Gemini"}, "content": "没出现过的助手偏好"},
               {"scope": GLOBAL, "content": "把文件放到 D:/secret/new/path.txt"},
               {"scope": GLOBAL, "content": ""}]
        result = prefs.run_review(self.store, self.model(*bad), self.rows)
        self.assertEqual((result["ok"], result["created"]), (True, 0))

    def test_accepting_a_duplicate_of_an_active_preference_is_refused(self):
        prefs.create(self.store, {"scope": GLOBAL, "content": "回报先写结论"})
        prefs.run_review(self.store, self.model({"scope": GLOBAL, "content": "先给方案再动手", "evidence": "DSP-0"}), self.rows)
        suggestion = self.store.list_dispatch_preferences(states=("suggested",))[0]
        with self.assertRaises(InvalidInput):
            prefs.answer_suggestion(self.store, suggestion["id"], suggestion["revision"], True, {"content": "回报先写结论。"})

    def test_second_review_while_one_runs_is_refused(self):
        def reentrant(request, timeout=None, single_attempt=False):
            with self.assertRaises(InvalidInput):
                prefs.run_review(self.store, self.model(), self.rows)
            return True, json.dumps({"suggestions": []}), "stub"

        self.assertTrue(prefs.run_review(self.store, reentrant, self.rows)["ok"])

    def test_review_needs_ten_dispatches(self):
        with self.assertRaises(InvalidInput):
            prefs.run_review(self.store, self.model(), history_rows(9))


class Http(unittest.TestCase):
    def test_routes_roundtrip(self):
        with live_server() as (port, _data_dir, _scratch):
            base, csrf = f"http://127.0.0.1:{port}/", []

            def call(path, body=None):
                if not csrf:
                    html = urllib.request.urlopen(base).read().decode("utf-8")
                    csrf.append(html.split('name="workbench-csrf" content="')[1].split('"')[0])
                request = urllib.request.Request(
                    base + path.lstrip("/"), data=None if body is None else json.dumps(body).encode(),
                    headers={"X-CSRF-Token": csrf[0], "Content-Type": "application/json"})
                with urllib.request.urlopen(request) as response:
                    return json.loads(response.read())

            made = call("/api/dispatch-preferences", {"action": "create", "scope": GLOBAL, "content": "先给方案"})["preference"]
            listed = call("/api/dispatch-preferences")
            self.assertEqual([row["content"] for row in listed["preferences"]], ["先给方案"])
            call("/api/dispatch-preferences", {"action": "update", "id": made["id"], "expected_revision": made["revision"],
                                                "enabled": False})
            self.assertFalse(call("/api/dispatch-preferences")["preferences"][0]["enabled"])
            queue = call("/api/inbox")
            self.assertEqual([row["type"] for row in queue["types"]][-2:], ["learning_review", "suggestion"])
            self.assertEqual(call("/api/inbox")["items"], [])


if __name__ == "__main__":
    unittest.main()
