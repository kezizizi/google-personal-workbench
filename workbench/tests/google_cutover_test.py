"""v2 首次启动：迁移 → 捕获旧绑定 → 清理遗留字段 → 后台一次性 Google 导入（#51）。

只用仓库内脱敏夹具、临时数据目录和假的 Google 客户端，不连接 Google，不读写真实数据目录。
"""

from pathlib import Path
import json
import shutil
import sys
import unittest
from unittest.mock import patch

from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import google_cutover
import google_import
import google_oauth
from store import Store

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "legacy_google_data_dir"
BUNDLE = {"client_id": "fixture-client", "client_secret": "fixture-secret", "refresh_token": "fixture-refresh"}
LOCAL = sorted(["旧日历里的会", "纯本地日程"])
CALENDAR_ITEM = lambda id: {"id": id, "summary": id, "start": {"date": "2030-02-01"}, "end": {"date": "2030-02-02"}}  # noqa: E731


class FakeClient:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def list_items(self, service, path, params=None):
        self.calls.append((service, path))
        if self.fail:
            raise OSError("fixture network down")
        pages = {
            "/users/me/calendarList": [{"id": "cal-fixture", "summary": "夹具日历"}],
            "/users/@me/lists": [{"id": "tl-fixture", "title": "夹具任务"}],
            "/calendars/cal-fixture/events": [CALENDAR_ITEM("ev-bound"), CALENDAR_ITEM("ev-new")],
            "/lists/tl-fixture/tasks": [{"id": "task-bound", "title": "已绑定任务"},
                                       {"id": "task-new", "title": "新任务"}],
        }
        return pages[path]


def prepared(scratch):
    data_dir = Path(scratch)
    shutil.copytree(FIXTURE / "01_state", data_dir / "01_state")
    return data_dir


def titles(store):
    return sorted(row["title"] for row in store.list_calendar_entries())


class GoogleCutoverTest(unittest.TestCase):
    def authorized(self, client):
        return (patch.object(google_import, "TEST_MODE", False),
                patch.object(google_oauth, "saved_bundle", return_value=BUNDLE),
                patch.object(google_import, "saved_google_client", return_value=client))

    def run_import(self, store, data_dir, client):
        patches = self.authorized(client)
        with patches[0], patches[1], patches[2]:
            return google_cutover.run_pending_import(store, data_dir)

    def test_migration_captures_bindings_then_cleans_legacy_fields(self):
        with temp_directory() as scratch:
            store = Store(prepared(scratch))
            state = store.google_cutover()
            self.assertEqual(state["state"], "pending")
            self.assertEqual(sorted(map(tuple, state["bindings"])),
                             [("event", "cal-fixture", "ev-bound"), ("task", "tl-fixture", "task-bound")])
            card = {row["id"]: row for row in store.read_projects_doc()["projects"]}["CARD-gx0001"]
            self.assertEqual(card["linked_source"], {"kind": "task", "container_id": "tl-fixture",
                                                     "item_id": "task-bound", "due_at": "2026-12-18"})
            for key in google_cutover.CARD_KEYS:
                self.assertNotIn(key, card)
            self.assertEqual(card["revision"] if "revision" in card else 0, 0)
            schedule = {row["id"]: row for row in store.read_schedule_items()}["LS-gx0001"]
            for key in google_cutover.SCHEDULE_KEYS:
                self.assertNotIn(key, schedule)
            self.assertEqual(schedule["remote"]["item_id"], "ev-bound")
            self.assertEqual(schedule["revision"], 2)
            self.assertNotIn("deleted_projects", store.read_projects_doc())
            self.assertEqual(store.read_projects_doc()["updated_at"], "2026-11-02T10:00:00+08:00")
            store.close()

    def test_first_start_imports_once_with_legacy_dedup_and_not_again(self):
        with temp_directory() as scratch:
            data_dir = prepared(scratch)
            store = Store(data_dir)
            first = FakeClient()
            report = self.run_import(store, data_dir, first)
            self.assertEqual(report["errors"], [])
            self.assertEqual(titles(store), sorted(LOCAL + ["ev-new", "新任务"]))  # 旧绑定的两条被去重
            self.assertEqual(store.google_cutover()["state"], "imported")
            store.close()
            second_start = FakeClient()
            store = Store(data_dir)  # 第二次启动：不再迁移、不再清理、不再导入
            self.assertIsNone(self.run_import(store, data_dir, second_start))
            self.assertEqual(second_start.calls, [])
            self.assertEqual(titles(store), sorted(LOCAL + ["ev-new", "新任务"]))
            self.assertIsNone(google_cutover.start_pending_import(store, data_dir))
            # 设置页仍可手动重新导入，去重依据来自库里保存的绑定
            retry = FakeClient()
            patches = self.authorized(retry)
            with patches[0], patches[1], patches[2]:
                google_import.run_saved_google_import(store, data_dir,
                                                      legacy_bindings=google_cutover.bindings_of(store))
            self.assertEqual(titles(store), sorted(LOCAL + ["ev-new", "新任务"]))
            store.close()

    def test_no_authorization_skips_and_records(self):
        with temp_directory() as scratch:
            data_dir = prepared(scratch)
            store = Store(data_dir)
            with patch.object(google_import, "TEST_MODE", False), \
                    patch.object(google_oauth, "saved_bundle", return_value=None):
                self.assertIsNone(google_cutover.run_pending_import(store, data_dir))
            state = store.google_cutover()
            self.assertEqual((state["state"], state["reason"]), ("skipped", "no_authorization"))
            self.assertEqual(titles(store), LOCAL)
            store.close()

    def test_failure_does_not_raise_and_retry_still_dedups(self):
        with temp_directory() as scratch:
            data_dir = prepared(scratch)
            store = Store(data_dir)
            report = self.run_import(store, data_dir, FakeClient(fail=True))
            self.assertTrue(report["errors"])
            self.assertEqual(store.google_cutover()["state"], "failed")
            self.assertEqual(google_import.last_google_import(data_dir), report)
            store.close()
            store = Store(data_dir)
            self.assertIsNone(self.run_import(store, data_dir, FakeClient()))  # 不自动再导，等设置页重试
            patches = self.authorized(FakeClient())
            with patches[0], patches[1], patches[2]:
                retried = google_import.run_saved_google_import(
                    store, data_dir, legacy_bindings=google_cutover.bindings_of(store))
            self.assertEqual(retried["errors"], [])
            self.assertEqual(titles(store), sorted(LOCAL + ["ev-new", "新任务"]))
            store.close()

    def test_unexpected_exception_never_escapes(self):
        with temp_directory() as scratch:
            data_dir = prepared(scratch)
            store = Store(data_dir)
            with patch.object(google_cutover, "_has_authorization", return_value=True), \
                    patch.object(google_import, "run_saved_google_import", side_effect=RuntimeError("boom")):
                self.assertIsNone(google_cutover.run_pending_import(store, data_dir))
            self.assertEqual(store.google_cutover()["state"], "failed")
            store.close()

    def test_repeat_start_is_idempotent_and_fresh_install_has_nothing_to_import(self):
        with temp_directory() as scratch:
            data_dir = prepared(scratch)
            store = Store(data_dir)
            before = (store.read_projects_doc(), store.read_schedule_items(), store.google_cutover())
            store.close()
            store = Store(data_dir)
            self.assertEqual((store.read_projects_doc(), store.read_schedule_items(), store.google_cutover()), before)
            store.close()
        with temp_directory() as scratch:
            store = Store(Path(scratch))
            self.assertEqual(store.google_cutover()["state"], "not_applicable")
            self.assertIsNone(self.run_import(store, Path(scratch), FakeClient()))
            store.close()


if __name__ == "__main__":
    unittest.main()
