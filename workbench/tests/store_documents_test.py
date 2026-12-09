#!/usr/bin/env python3
"""Store 迁移期文档访问（#37）：读取、持锁编辑、复合写入回滚与路径跟随。

日程、导入、微信落地、手动同步模块不再自己打开卡片/日程/候选文件，也不再自己持有
全局状态锁，而是经 `Store.edit()` 读-改-写。这里直接验证这一层：
1. 读取语义与旧 load_* 一致（卡片缺失抛 FileNotFoundError，日程缺失为空，损坏抛 OSError）；
2. edit() 只对声明的文档持锁；候选流程只取候选锁，不取状态锁；
3. 未声明的文档不可访问；文档在第一次访问时才读取；
4. 日程+卡片复合写入在后一步失败时回滚前一步，并抛出带 write_state 的 CompoundStateWriteError；
5. workspace_store() 取此刻本模块可见的路径（测试可替换）。
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import local_schedules  # noqa: E402
import store as store_module  # noqa: E402
from config import STATE_LOCK  # noqa: E402
from import_sources import IMPORT_CANDIDATE_LOCK  # noqa: E402
from storage import StateWriteError  # noqa: E402
from store import Store  # noqa: E402


class StoreDocumentsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.store = Store(self.root)

    def write(self, path: Path, document) -> None:
        path.write_text(json.dumps(document), encoding="utf-8")

    def test_reads_match_the_legacy_loaders(self):
        with self.assertRaises(FileNotFoundError):
            self.store.read_projects_doc()
        self.assertEqual(self.store.read_schedule_items(), [])
        self.assertEqual(self.store.read_candidate_rows(), {})
        self.assertEqual(self.store.projects_stamp(), 0)
        self.write(self.store.projects_path, {"projects": [], "categories": [{"id": "a", "name": "甲"}]})
        self.assertEqual(self.store.read_categories(), [{"id": "a", "name": "甲"}])
        self.assertGreater(self.store.projects_stamp(), 0)
        self.write(self.store.schedules_path, {"items": ["not a dict"]})
        with self.assertRaises(OSError):
            self.store.read_schedule_items()

    def test_edit_and_card_context_read_the_same_migrated_graph(self):
        self.write(self.store.projects_path, {"projects": [
            {"id": "CARD-1", "next_actions": ["提交审核"], "blockers": ["旧卡点"],
             "action_graph": {"nodes": [
                 {"id": "done", "text": "提交审核", "status": "done", "blocker": "已解决"},
                 {"id": "active", "text": "归档", "blocker": "等待材料；等待确认"},
             ]}},
        ]})
        with self.store.edit(projects=True) as workspace:
            card, = workspace.projects["projects"]
            self.assertNotIn("next_actions", card)
            self.assertNotIn("blockers", card)
            self.assertEqual([node["id"] for node in card["action_graph"]["nodes"]], ["done", "active"])
        context = self.store.get_card_context("CARD-1")
        self.assertEqual(context["next_actions"], ["归档"])
        self.assertEqual(context["blockers"], ["等待材料", "等待确认"])

    def test_edit_holds_only_the_declared_locks(self):
        with self.store.edit(candidates=True):
            self.assertFalse(STATE_LOCK.locked())
            self.assertTrue(self.is_held(IMPORT_CANDIDATE_LOCK))
        with self.store.edit(schedules=True):
            self.assertTrue(STATE_LOCK.locked())
            self.assertFalse(self.is_held(IMPORT_CANDIDATE_LOCK))
        self.assertFalse(STATE_LOCK.locked())

    @staticmethod
    def is_held(lock) -> bool:
        """另一个线程拿不到该锁，说明当前线程持有它。"""
        result = []

        def probe():
            got = lock.acquire(timeout=0.2)
            result.append(got)
            if got:
                lock.release()

        thread = threading.Thread(target=probe)
        thread.start()
        thread.join()
        return not result[0]

    def test_documents_load_lazily_and_must_be_declared(self):
        with self.store.edit(projects=True, schedules=True) as ws:
            self.assertEqual(ws.schedules, [])  # 项目文件缺失不影响只碰日程的流程
            with self.assertRaises(FileNotFoundError):
                ws.projects
            with self.assertRaises(RuntimeError):
                ws.candidates

    def test_save_helpers_write_each_document(self):
        self.write(self.store.projects_path, {"projects": []})
        with self.store.edit(schedules=True, projects=True, candidates=True) as ws:
            ws.schedules.append({"id": "LS-1", "kind": "event"})
            ws.projects["projects"].append({"id": "CARD-1"})
            ws.candidates["c1"] = {"id": "c1"}
            ws.save_schedules_and_projects()
            ws.save_candidates()
        self.assertEqual(self.store.read_schedule_items(), [{"id": "LS-1", "kind": "event"}])
        self.assertEqual(self.store.read_projects_doc()["projects"], [{"id": "CARD-1"}])
        self.assertEqual(self.store.read_candidate_rows(), {"c1": {"id": "c1"}})
        self.assertTrue(self.store.projects_md.is_file())

    def test_compound_write_rolls_back_the_schedule_when_the_card_write_fails(self):
        self.write(self.store.projects_path, {"projects": []})
        self.write(self.store.schedules_path, {"version": "1.0", "items": [{"id": "old"}]})
        real = store_module.atomic_write_json

        def fail_projects(path, document):
            if Path(path) == self.store.projects_path:
                raise StateWriteError(path, 1, "fixture lock")
            real(path, document)

        with patch.object(store_module, "atomic_write_json", fail_projects):
            with self.assertRaises(OSError) as caught, self.store.edit(schedules=True, projects=True) as ws:
                ws.schedules = [{"id": "new"}]
                ws.save_schedules_and_projects()
        details = caught.exception.write_state
        self.assertEqual(details["failed_step"], "projects")
        self.assertTrue(details["rollback"]["ok"])
        self.assertEqual(self.store.read_schedule_items(), [{"id": "old"}])

    def test_extra_ledger_steps_commit_together_with_schedules(self):
        ledger = self.root / "ledger.json"
        with self.store.edit(schedules=True) as ws:
            ws.schedules.append({"id": "LS-2"})
            ws.save_schedules_with(("ledger", ledger, lambda: self.write(ledger, {"k": 1}), None))
        self.assertEqual(self.store.read_schedule_items(), [{"id": "LS-2"}])
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), {"k": 1})

    def test_workspace_store_follows_the_paths_the_module_sees(self):
        projects = self.root / "p.json"
        schedules = self.root / "s.json"
        with patch.object(local_schedules, "PROJECTS_JSON", projects), \
                patch.object(local_schedules, "PROJECTS_MD", self.root / "p.md"), \
                patch.object(local_schedules, "LOCAL_SCHEDULES_JSON", schedules):
            bound = local_schedules.workspace_store()
        self.assertEqual((bound.projects_path, bound.schedules_path), (projects, schedules))
        self.assertEqual(bound.candidates_path, self.root / "import_candidates.json")


if __name__ == "__main__":
    unittest.main()
