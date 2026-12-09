#!/usr/bin/env python3
"""Store 迁移期文档访问（#37，#39 换成 SQLite 后）：读取、持锁编辑与保存。

日程、导入、微信落地、手动同步模块不再自己打开卡片/日程/候选文件，也不再自己持有
全局状态锁，而是经 `Store.edit()` 读-改-写。这里直接验证这一层：
1. 空库的读取语义（没有卡片/日程/候选，只有内置默认分类）；
2. edit() 只对声明的文档持锁；候选流程只取候选锁，不取状态锁；
3. 未声明的文档不可访问；文档在第一次访问时才读取；
4. 保存把三份文档各自落库，并让 edit() 与领域方法读到同一份步骤图；
5. workspace_store() 是进程共用的默认 Store，随配置里的数据库路径变化。
"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_schedules  # noqa: E402
import store_db  # noqa: E402
import store_fixtures  # noqa: E402
from config import STATE_LOCK  # noqa: E402
from import_sources import IMPORT_CANDIDATE_LOCK  # noqa: E402
from store import Store  # noqa: E402


class StoreDocumentsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.store = Store(self.root)
        self.addCleanup(store_db.close_all)

    def test_reads_of_an_empty_store(self):
        self.assertEqual(self.store.read_projects_doc()["projects"], [])
        self.assertEqual(self.store.read_schedule_items(), [])
        self.assertEqual(self.store.read_candidate_rows(), {})
        self.assertEqual(self.store.projects_stamp(), 0)
        self.assertTrue(self.store.read_categories())  # 内置默认分类
        store_fixtures.seed(projects={"projects": [], "categories": [{"id": "a", "name": "甲"}]}, store=self.store)
        self.assertEqual(self.store.read_categories(), [{"id": "a", "name": "甲"}])

    def test_edit_and_card_context_read_the_same_step_graph(self):
        store_fixtures.seed(projects={"projects": [
            {"id": "CARD-1", "action_graph": {"nodes": [
                {"id": "done", "text": "提交审核", "status": "done", "blocker": "已解决"},
                {"id": "active", "text": "归档", "blocker": "等待材料；等待确认"},
            ]}},
        ]}, store=self.store)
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
            self.assertEqual(ws._docs, {})  # 还没有读任何文档
            self.assertEqual(ws.schedules, [])
            self.assertEqual(set(ws._docs), {"schedules"})
            with self.assertRaises(RuntimeError):
                ws.candidates

    def test_save_helpers_write_each_document(self):
        with self.store.edit(schedules=True, projects=True, candidates=True) as ws:
            ws.schedules.append({"id": "LS-1", "kind": "event"})
            ws.projects["projects"].append({"id": "CARD-1"})
            ws.candidates["c1"] = {"id": "c1"}
            ws.save_schedules_and_projects()
            ws.save_candidates()
        self.assertEqual(self.store.read_schedule_items(), [{"id": "LS-1", "kind": "event", "revision": 1}])
        self.assertEqual(self.store.read_projects_doc()["projects"], [{"id": "CARD-1", "revision": 1}])
        self.assertEqual(self.store.read_candidate_rows(), {"c1": {"id": "c1", "revision": 1}})
        self.assertEqual(sorted(path.name for path in self.root.rglob("*") if path.is_file()), ["workbench.db"])

    def test_workspace_store_is_the_shared_default_store(self):
        store_fixtures_root = self.root / "shared"
        with store_fixtures.isolated_store(store_fixtures_root) as default:
            self.assertIs(local_schedules.workspace_store(), default)
            self.assertEqual(default.db_path, store_fixtures_root / "workbench.db")
            self.assertEqual(default.state_dir, store_fixtures_root / "01_state")


if __name__ == "__main__":
    unittest.main()
