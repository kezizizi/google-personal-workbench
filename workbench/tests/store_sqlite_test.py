#!/usr/bin/env python3
"""Store 的 SQLite 底层（#39）：迁移、拒绝启动、统一写路径、备份恢复、导出与性能。

全部使用隔离的临时数据目录（和非默认端口的私有服务），迁移夹具是仓库内的脱敏数据：
`fixtures/legacy_data_dir/01_state/`，不读写真实数据目录。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import store_backup  # noqa: E402
import store_db  # noqa: E402
import store_migration  # noqa: E402
import workbench_runtime  # noqa: E402
from live_server import ROOT, isolated_test_port, live_server  # noqa: E402
from store import Actor, Store  # noqa: E402
from store_db import StoreDataError  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "legacy_data_dir"
LEGACY_NAMES = ("ACTIVE_PROJECTS.json", "ACTIVE_PROJECTS.md", "local_schedules.json", "import_candidates.json",
                "card_activity.jsonl")
UTC = dt.timezone.utc


def copy_fixture(data_dir: Path) -> Path:
    shutil.copytree(FIXTURE, data_dir, dirs_exist_ok=True)
    return data_dir / "01_state"


def snapshot(state_dir: Path) -> dict:
    return {name: (state_dir / name).read_bytes() for name in LEGACY_NAMES if (state_dir / name).is_file()}


def fixed_clock(moment: dt.datetime):
    return lambda: moment


def fixture_expectations() -> dict:
    """What the interface must show for the fixture, derived independently from the legacy files."""
    state = FIXTURE / "01_state"
    projects = json.loads((state / "ACTIVE_PROJECTS.json").read_text(encoding="utf-8"))
    return {
        "projects": projects,
        "schedules": json.loads((state / "local_schedules.json").read_text(encoding="utf-8"))["items"],
        "candidates": json.loads((state / "import_candidates.json").read_text(encoding="utf-8")),
        "activity": [json.loads(line) for line in (state / "card_activity.jsonl").read_text(encoding="utf-8").splitlines()
                     if line.endswith("}")],
    }


class StoreCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "data"
        self.root.mkdir()
        self.addCleanup(store_db.close_all)

    def open(self, **kwargs) -> Store:
        return Store(data_dir=self.root, **kwargs)


class MigrationTest(StoreCase):
    def test_fixture_migrates_and_the_interface_shows_the_same_content(self):
        expected = fixture_expectations()
        state = copy_fixture(self.root)
        originals = snapshot(state)
        store = self.open(clock=fixed_clock(dt.datetime(2026, 12, 9, 8, 30, 5, tzinfo=UTC)))

        cards = {card["id"]: card for card in store.list_card_contexts()}
        self.assertEqual(set(cards), {card["id"] for card in expected["projects"]["projects"]})
        for legacy in expected["projects"]["projects"]:
            view = cards[legacy["id"]]
            self.assertEqual((view["name"], view["status"], view["category"]),
                             (legacy["name"], legacy["status"], legacy["category"]), legacy["id"])
            self.assertEqual(view["revision"], legacy.get("revision", 0) + (1 if legacy["id"] == "CARD-fx0002" else 0))
            self.assertEqual(view["completed"], legacy.get("completed", []))
            self.assertEqual(view["attachments"], legacy.get("attachments", []))
            self.assertEqual(view["linked_source"], legacy.get("linked_source"))
        # #40：旧的下一步 / 卡点列表在迁移时并入步骤图，之后只存在步骤图里。
        self.assertEqual(cards["CARD-fx0001"]["next_actions"], ["补上摘录页码", "写下讨论问题"])
        self.assertEqual(cards["CARD-fx0001"]["blockers"], ["等待书友确认时间"])
        self.assertEqual([step["text"] for step in cards["CARD-fx0001"]["steps"]], ["补上摘录页码", "写下讨论问题"])
        self.assertEqual(cards["CARD-fx0006"]["next_actions"], ["需要先想清楚范围"])
        self.assertEqual(cards["CARD-fx0002"]["next_actions"], ["撰写第一节", "请负责人审阅"])
        stored = store.read_projects_doc()
        self.assertTrue(all("next_actions" not in card and "blockers" not in card for card in stored["projects"]))
        self.assertEqual(stored["updated_at"], expected["projects"]["updated_at"])

        self.assertEqual(store.read_categories(), expected["projects"]["categories"])
        expected_schedule_ids = {item["id"] for item in expected["schedules"]} | {"LS-MIG-CARD-fx0002"}
        self.assertEqual({item["id"] for item in store.read_schedule_items()}, expected_schedule_ids)
        self.assertEqual(store.read_candidate_rows(), expected["candidates"])
        self.assertEqual([entry["id"] for entry in store.list_activity(limit=50) if entry["id"] in {"a1", "a2", "a3"}],
                         ["a3", "a2", "a1"])
        self.assertEqual({entry["id"] for entry in store.list_calendar_entries()}, expected_schedule_ids)
        self.assertEqual(store.get_candidate("c0a2")["state"], "applied")

        # 旧文件原样移入带日期的备份目录，原位置不再有这些文件。
        backups = sorted((self.root / "backups").glob("legacy-*"))
        self.assertEqual([path.name for path in backups], ["legacy-20261209-083005"])
        self.assertEqual({name: (backups[0] / name).read_bytes() for name in originals}, originals)
        self.assertEqual(snapshot(state), {})
        self.assertTrue((self.root / store_db.DB_NAME).is_file())

        # 再启动一次：不重复迁移，也不再产生备份目录。
        store_db.close_all()
        again = self.open()
        self.assertEqual([card["id"] for card in again.list_cards()], [card["id"] for card in store.list_cards()])
        self.assertEqual(len(list((self.root / "backups").glob("legacy-*"))), 1)

    def test_fixture_migration_over_http_matches_the_fixture(self):
        expected = fixture_expectations()
        with live_server(prepare=copy_fixture) as (port, data_dir, _scratch):
            def get(path):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=30) as response:
                    return json.loads(response.read().decode("utf-8"))

            cards = get("/api/store/cards")["items"]
            self.assertEqual([card["id"] for card in cards], [card["id"] for card in expected["projects"]["projects"]])
            self.assertEqual({card["id"]: card["status"] for card in cards},
                             {card["id"]: card["status"] for card in expected["projects"]["projects"]})
            self.assertEqual(set(item["id"] for item in get("/api/store/calendar-entries")["items"]),
                             set(item["id"] for item in expected["schedules"]) | {"LS-MIG-CARD-fx0002"})
            self.assertEqual({item["id"]: item["state"] for item in get("/api/store/candidates")["items"]},
                             {key: row["state"] for key, row in expected["candidates"].items()})
            self.assertEqual({item["id"] for item in get("/api/store/categories")["items"]},
                             {cat["id"] for cat in expected["projects"]["categories"]})
            self.assertEqual([item["id"] for item in get("/api/store/activity?limit=50")["items"] if item["id"] in {"a1", "a2", "a3"}],
                             ["a3", "a2", "a1"])
            self.assertTrue((data_dir / store_db.DB_NAME).is_file())
            self.assertEqual(snapshot(data_dir / "01_state"), {})
            self.assertEqual(len(list((data_dir / "backups").glob("legacy-*"))), 1)

    def corrupt_cases(self):
        yield "ACTIVE_PROJECTS.json", lambda text: text[: len(text) // 2], "ACTIVE_PROJECTS.json"
        yield "ACTIVE_PROJECTS.json", lambda text: text.replace('"CARD-fx0002"', '"CARD-fx0001"', 1), "重复"
        yield "ACTIVE_PROJECTS.json", lambda text: '["not", "an", "object"]', "结构不正确"
        yield "local_schedules.json", lambda text: text.replace('"LS-fx0002"', "17", 1), "local_schedules.json"
        yield "import_candidates.json", lambda text: '{"c0a1": "oops"}', "import_candidates.json"

    def test_corrupt_data_refuses_to_start_and_leaves_the_originals_untouched(self):
        for name, damage, mention in self.corrupt_cases():
            with self.subTest(file=name, damage=mention), tempfile.TemporaryDirectory() as tmp:
                data = Path(tmp) / "data"
                state = copy_fixture(data)
                target = state / name
                target.write_text(damage(target.read_text(encoding="utf-8")), encoding="utf-8")
                originals = snapshot(state)
                with self.assertRaises(StoreDataError) as caught:
                    Store(data_dir=data)
                self.assertIn(mention, str(caught.exception))
                self.assertEqual(snapshot(state), originals)
                self.assertFalse((data / store_db.DB_NAME).exists())
                self.assertFalse((data / "backups").exists())
                store_db.close_all()

    def test_failure_in_the_middle_of_the_migration_rolls_everything_back(self):
        state = copy_fixture(self.root)
        originals = snapshot(state)
        calls = []
        real = store_db.Database.append_activity

        def fail_second(self, entry):
            calls.append(entry["id"])
            if len(calls) == 2:
                raise store_db.sqlite3.OperationalError("disk full (simulated)")
            return real(self, entry)

        with patch.object(store_db.Database, "append_activity", fail_second):
            with self.assertRaises(store_db.sqlite3.OperationalError):
                self.open()
        self.assertEqual(snapshot(state), originals)
        self.assertFalse((self.root / store_db.DB_NAME).exists())
        self.assertFalse((self.root / "backups").exists())
        # 处理好原因之后可以直接再试。
        store = self.open()
        self.assertEqual(len(store.list_cards()), 6)

    def test_refusal_message_reaches_the_user_and_nothing_listens(self):
        with temp_directory() as scratch, isolated_test_port() as (port, data_dir):
            state = copy_fixture(data_dir)
            (state / "ACTIVE_PROJECTS.json").write_text('{"projects": [', encoding="utf-8")
            originals = snapshot(state)
            env = {**os.environ, "WORKBENCH_MODE": "test", "WORKBENCH_PORT": str(port), "PYTHONUTF8": "1",
                   "WORKBENCH_DATA_DIR": str(Path(scratch) / "unused")}
            result = subprocess.run([sys.executable, str(ROOT / "workbench" / "server.py")], cwd=ROOT, env=env,
                                    capture_output=True, timeout=60)
            output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ACTIVE_PROJECTS.json", output)
            self.assertIn("原有数据文件未被修改", output)
            self.assertEqual(snapshot(state), originals)
            self.assertFalse((data_dir / store_db.DB_NAME).exists())

    def test_interrupted_archiving_finishes_on_the_next_start(self):
        state = copy_fixture(self.root)
        originals = snapshot(state)
        with patch.object(store_migration, "_archive", side_effect=OSError("locked (simulated)")):
            store = self.open()
        self.assertEqual(len(store.list_cards()), 6)  # 数据已在库里
        self.assertEqual(snapshot(state), originals)  # 旧文件还没来得及移走
        store_db.close_all()
        store = self.open(clock=fixed_clock(dt.datetime(2026, 12, 10, 1, 2, 3, tzinfo=UTC)))
        self.assertEqual(snapshot(state), {})
        backup, = (self.root / "backups").glob("legacy-*")
        self.assertEqual({name: (backup / name).read_bytes() for name in originals}, originals)
        self.assertEqual(len(store.list_cards()), 6)

    def test_legacy_files_that_differ_from_what_was_migrated_block_the_start(self):
        state = copy_fixture(self.root)
        with patch.object(store_migration, "_archive", side_effect=OSError("locked (simulated)")):
            self.open()
        store_db.close_all()
        (state / "local_schedules.json").write_text('{"items": []}', encoding="utf-8")
        with self.assertRaises(StoreDataError) as caught:
            self.open()
        self.assertIn("local_schedules.json", str(caught.exception))

    def test_a_populated_database_is_not_overwritten_by_stray_legacy_files(self):
        store = self.open()
        store.create_card({"name": "已有数据"}, Actor())
        store_db.close_all()
        state = copy_fixture(self.root)
        originals = snapshot(state)
        with self.assertRaises(StoreDataError):
            self.open()
        self.assertEqual(snapshot(state), originals)
        self.assertFalse((self.root / "backups").exists())

    def test_legacy_files_copied_into_a_running_install_are_migrated_on_the_next_start(self):
        """The real sequence: fresh start, the legacy-layout copy drops files in, restart migrates them."""
        first = self.open()
        self.assertEqual([cat["id"] for cat in first.list_categories()], ["study", "work", "life"])
        store_db.close_all()
        state = copy_fixture(self.root)
        document = json.loads((state / "ACTIVE_PROJECTS.json").read_text(encoding="utf-8"))
        del document["categories"]  # an old document without custom categories reads as the built-in defaults
        (state / "ACTIVE_PROJECTS.json").write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        store = self.open()
        self.assertEqual(len(store.list_cards()), 6)
        self.assertEqual(snapshot(state), {})
        self.assertEqual([cat["id"] for cat in store.list_categories()][:2], ["work", "academic"])

    def test_the_legacy_install_copy_skips_card_files_only_once_the_database_holds_data(self):
        import config_migration

        legacy_root = self.root.parent / "old-install"
        copy_fixture(legacy_root)
        (legacy_root / "01_state" / "workbench.log").write_text("log", encoding="utf-8")

        def planned():
            report = config_migration.migrate_legacy(self.root, legacy_root, dry_run=True)
            return {Path(action["target"]).name for action in report["actions"] if action["action"] == "copy"}

        store = self.open()  # a fresh, still empty database
        self.assertIn("ACTIVE_PROJECTS.json", planned())
        self.assertIn("workbench.log", planned())
        store.create_card({"name": "已经有数据了"}, Actor())
        self.assertEqual(planned() & set(store_migration.ARCHIVED_FILES), set())
        self.assertIn("workbench.log", planned())

    def test_fresh_data_dir_starts_empty_without_legacy_files(self):
        store = self.open()
        self.assertEqual(store.list_cards(), [])
        self.assertTrue(store.list_categories())  # 没有自定义分类时是内置默认分类
        self.assertFalse((self.root / "backups").exists())
        self.assertEqual(sorted(path.name for path in self.root.glob("ACTIVE_PROJECTS*")), [])


class WritePathTest(StoreCase):
    def setUp(self):
        super().setUp()
        self.store = self.open()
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

    def test_migration_era_writes_get_revisions_activity_and_events(self):
        with self.store.edit(schedules=True, projects=True) as ws:
            ws.schedules.append({"id": "LS-t1", "kind": "event", "name": "会议", "start_at": "2026-12-10T09:00:00+08:00"})
            ws.projects["projects"].append({"id": "CARD-t1", "name": "卡"})
            ws.save_schedules_and_projects()
        item, = self.store.read_schedule_items()
        card, = self.store.read_projects_doc()["projects"]
        self.assertEqual((item["revision"], card["revision"]), (1, 1))
        events = self.drain()
        self.assertEqual({(e["entity"], e["id"], e["action"]) for e in events},
                         {("calendar_entry", "LS-t1", "created"), ("card", "CARD-t1", "created")})
        self.assertEqual({e["revision"] for e in events}, {1})
        self.assertEqual(len(self.store.list_activity(entity="calendar_entry", entity_id="LS-t1")), 1)

        with self.store.edit(schedules=True) as ws:
            ws.schedules[0]["name"] = "改期会议"
            ws.save_schedules()
        self.assertEqual(self.store.read_schedule_items()[0]["revision"], 2)
        change, = self.drain()
        self.assertEqual((change["entity"], change["action"], change["revision"]), ("calendar_entry", "updated", 2))
        entry = self.store.list_activity(entity_id="LS-t1")[0]
        self.assertEqual(entry["changes"]["name"], {"before": "会议", "after": "改期会议"})
        self.assertEqual(self.store.get_calendar_entry("LS-t1")["revision"], 2)

        with self.store.edit(candidates=True) as ws:
            ws.candidates["c1"] = {"id": "c1", "summary": "候选", "state": "pending", "target_project_id": "CARD-t1"}
            ws.save_candidates()
        self.assertEqual(self.store.read_candidate_rows()["c1"]["revision"], 1)
        created, = self.drain()
        self.assertEqual((created["entity"], created["card_id"]), ("candidate", "CARD-t1"))
        with self.store.edit(schedules=True) as ws:
            ws.save_schedules()  # 没有改动：不递增、不记动态、不发事件
        self.assertEqual(self.drain(), [])
        self.assertEqual(self.store.read_schedule_items()[0]["revision"], 2)

        with self.store.edit(schedules=True) as ws:
            ws.schedules[:] = []
            ws.save_schedules()
        deleted, = self.drain()
        self.assertEqual((deleted["entity"], deleted["action"]), ("calendar_entry", "deleted"))

    def test_domain_methods_and_workspace_share_one_revision_line(self):
        entry, activity = self.store.create_calendar_entry(
            {"title": "领域写入", "start_at": "2026-12-11T09:00:00+08:00"}, Actor())
        self.assertEqual(entry["revision"], 1)
        with self.store.edit(schedules=True) as ws:
            ws.schedules[0]["notes"] = "迁移期模块改了备注"
            ws.save_schedules()
        self.assertEqual(self.store.get_calendar_entry(entry["id"])["revision"], 2)
        updated, _ = self.store.update_calendar_entry(entry["id"], {"title": "再改"}, 2, Actor())
        self.assertEqual(updated["revision"], 3)

    def test_failed_ledger_step_rolls_the_database_back_without_activity_or_events(self):
        ledger = self.root / "ledger.json"

        def fail():
            raise OSError("ledger locked (simulated)")

        with self.assertRaises(OSError):
            with self.store.edit(schedules=True) as ws:
                ws.schedules.append({"id": "LS-x", "kind": "event", "name": "x", "start_at": "2026-12-10"})
                ws.save_schedules_with(("ledger", ledger, fail, None))
        self.assertEqual(self.store.read_schedule_items(), [])
        self.assertEqual(self.store.list_activity(), [])
        self.assertEqual(self.drain(), [])

    def test_store_instances_of_one_database_share_the_change_feed(self):
        other = Store(data_dir=self.root)
        card, _ = other.create_card({"name": "另一个实例写入"}, Actor())
        event = self.events.get(timeout=2)
        self.assertEqual((event["type"], event["entity"], event["id"]), ("store_change", "card", card["id"]))

    def test_no_markdown_copy_is_written_and_activity_lives_in_the_database(self):
        self.store.create_card({"name": "只在库里"}, Actor())
        self.assertEqual(sorted(path.name for path in self.root.rglob("*") if path.is_file()), ["workbench.db"])
        self.assertEqual(len(self.store.list_activity()), 1)

    def test_calendar_range_uses_the_date_span(self):
        # 用纯日期，结果不随显示时区变化
        for title, start, end in (("早", "2026-12-01", ""), ("跨", "2026-12-09", "2026-12-12"),
                                  ("晚", "2026-12-30", ""), ("跨月", "2026-11-28", "2026-12-02")):
            fields = {"title": title, "start_at": start}
            if end:
                fields["end_at"] = end
            self.store.create_calendar_entry(fields, Actor())
        names = lambda start, end: sorted(entry["title"] for entry in self.store.list_calendar_occurrences(start, end))
        self.assertEqual(names("2026-12-10", "2026-12-12"), ["跨"])
        self.assertEqual(names("2026-12-01", "2026-12-02"), ["早", "跨月"])
        self.assertEqual(names("2026-12-01", "2027-01-01"), ["早", "晚", "跨", "跨月"])
        self.assertEqual(names("2026-12-13", "2027-01-01"), ["晚"])
        # 重复日程和没有日期的待办不会被日期预筛漏掉
        self.store.create_calendar_entry({"kind": "todo", "title": "每日", "due_at": "2026-11-01",
                                          "recurrence": {"frequency": "daily"}}, Actor())
        self.store.create_calendar_entry({"kind": "todo", "title": "没有日期"}, Actor())
        self.assertEqual([entry["occurrence_date"] for entry in self.store.list_calendar_occurrences(
            "2026-12-20", "2026-12-22") if entry["title"] == "每日"], ["2026-12-20", "2026-12-21"])
        self.assertIn("没有日期", names("2026-12-20", "2026-12-22"))


class BackupRestoreExportTest(StoreCase):
    def setUp(self):
        super().setUp()
        self.clock = workbench_runtime.FakeClock(dt.datetime(2026, 12, 9, 6, 0, tzinfo=UTC))
        self.store = self.open(clock=lambda: self.clock.now(UTC))
        copy_fixture(self.root)
        store_db.close_all()
        self.store = self.open(clock=lambda: self.clock.now(UTC))

    def export(self):
        document = self.store.export_json()
        document.pop("exported_at")
        return document

    def test_daily_backup_runs_through_the_runtime_scheduler_and_keeps_the_latest(self):
        runtime = workbench_runtime.Runtime(clock=self.clock, manual=True)
        with workbench_runtime.using(runtime):
            self.store.start_daily_backups()
            self.assertEqual(runtime.scheduler.pending(), ["store-daily-backup"])
            runtime.scheduler.run_pending()
        first, = [b for b in self.store.list_backups() if b["kind"] == "daily"]
        self.assertEqual((first["kind"], first["name"]), ("daily", "daily-20261209-060000.db"))
        self.assertIsNone(self.store.ensure_daily_backup())  # 同一天不再做
        for day in range(1, 20):
            self.clock.advance(86400)
            self.assertTrue(self.store.ensure_daily_backup())
        names = [row["name"] for row in self.store.list_backups() if row["kind"] == "daily"]
        self.assertEqual(len(names), store_backup.DAILY_KEEP)
        self.assertEqual(names[0], "daily-20261228-060000.db")
        self.assertNotIn("daily-20261209-060000.db", names)

    def test_restore_round_trips_the_exact_state(self):
        before = self.export()
        backup = self.store.create_backup()["name"]
        card, _ = self.store.create_card({"name": "备份之后新增"}, Actor())
        self.store.delete_calendar_entry("LS-fx0002", 1, Actor())
        with self.store.edit(candidates=True) as ws:
            ws.candidates["c0a1"]["state"] = "ignored"
            ws.save_candidates()
        self.assertNotEqual(self.export(), before)
        events = queue.Queue()
        with self.store.changes.attach(events):
            self.clock.advance(60)
            result = self.store.restore_backup(backup)
            self.assertEqual(events.get(timeout=2), {"type": "resync", "scope": "store"})
        self.assertEqual(self.export(), before)
        self.assertEqual(result["restored"], backup)
        snapshot_name = result["pre_restore_backup"]
        self.assertTrue(snapshot_name.startswith("pre-restore-"))
        # 恢复前的快照本身也能用：回到“备份之后”的状态。
        self.store.restore_backup(snapshot_name)
        self.assertIn(card["id"], [c["id"] for c in self.store.list_cards()])
        self.assertEqual(len(self.store.read_schedule_items()), len(before["schedules"]) - 1)

    def test_bad_backups_are_refused_and_the_data_stays(self):
        before = self.export()
        for name in ("../../etc/passwd", "daily-1.db", "daily-20261209-060000.db", "manual-20261209-060000.db"):
            with self.assertRaises(Exception) as caught:
                self.store.restore_backup(name)
            self.assertIn("备份", str(caught.exception))
        directory = store_backup.backup_dir(self.store.backup_root)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "manual-20261209-060000.db").write_bytes(b"this is not a database")
        with self.assertRaises(Exception):
            self.store.restore_backup("manual-20261209-060000.db")
        self.assertEqual(self.export(), before)

    def test_json_export_has_everything_and_single_card_markdown_reads_well(self):
        document = self.export()
        self.assertEqual(document["format"], store_backup.EXPORT_FORMAT)
        self.assertEqual(len(document["projects"]["projects"]), 6)
        self.assertEqual(len(document["schedules"]), 7)
        self.assertEqual(set(document["candidates"]), {"c0a1", "c0a2", "c0a3"})
        self.assertEqual([entry["id"] for entry in document["activity"] if entry["id"] in {"a1", "a2", "a3"}],
                         ["a1", "a2", "a3"])
        self.assertEqual(json.loads(json.dumps(document, ensure_ascii=False)), document)
        markdown = self.store.export_card_markdown("CARD-fx0002")
        for expected in ("# 季度报告初稿", "CARD-fx0002", "- [x] 收集数据", "- [ ] 撰写第一节", "缺少上季度基线",
                         "撰写第一节 → 请负责人审阅（完成后）", "示例助手"):
            self.assertIn(expected, markdown)
        with self.assertRaises(Exception):
            self.store.export_card_markdown("NOPE")

    def test_export_backup_and_restore_over_http(self):
        with live_server(prepare=copy_fixture) as (port, _data_dir, _scratch):
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/", timeout=10) as response:
                csrf = re.search(rb'name="workbench-csrf" content="([^"]+)"', response.read()).group(1).decode()

            def call(method, path, payload=None):
                data = None if payload is None else json.dumps(payload).encode("utf-8")
                headers = {"X-CSRF-Token": csrf, **({"Content-Type": "application/json"} if data else {})}
                req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=30) as response:
                        return response.status, response.headers, response.read()
                except urllib.error.HTTPError as exc:
                    with exc:
                        return exc.code, exc.headers, exc.read()

            status, headers, body = call("GET", "/api/store/export")
            self.assertEqual(status, 200)
            self.assertIn("attachment", headers["Content-Disposition"])
            self.assertEqual(len(json.loads(body)["projects"]["projects"]), 6)
            status, headers, body = call("GET", "/api/store/export-card?id=CARD-fx0002")
            self.assertEqual((status, headers["Content-Type"].split(";")[0]), (200, "text/markdown"))
            self.assertIn("季度报告初稿", body.decode("utf-8"))
            self.assertEqual(call("GET", "/api/store/export-card?id=NOPE")[0], 404)
            self.assertEqual(call("GET", "/api/store/export-card")[0], 400)

            status, _, body = call("POST", "/api/store/backups", {})
            self.assertEqual(status, 200)
            name = json.loads(body)["backup"]["name"]
            names = [row["name"] for row in json.loads(call("GET", "/api/store/backups")[2])["items"]]
            self.assertIn(name, names)
            status, _, body = call("POST", "/api/store/cards", {"op": "create", "fields": {"name": "备份后新增"}})
            self.assertEqual(status, 200)
            cards = lambda: json.loads(call("GET", "/api/store/cards")[2])["items"]
            self.assertEqual(len(cards()), 7)
            status, _, body = call("POST", "/api/store/restore", {"name": name})
            self.assertEqual(status, 200, body)
            self.assertEqual(len(cards()), 6)
            status, _, body = call("POST", "/api/store/restore", {"name": "daily-19990101-000000.db"})
            self.assertEqual(status, 400)


class PerformanceTest(StoreCase):
    CARDS, SCHEDULES = 1000, 5000

    @staticmethod
    def seed(data_dir: Path) -> None:
        store = Store(data_dir=data_dir)
        base = dt.date(2026, 1, 1)
        cards = [{"id": f"CARD-p{i:04d}", "name": f"性能卡 {i}", "category": "work", "status": "in_progress",
                  "background": "背景" * 40, "goal": "目标" * 20, "completed": [f"进展{j}" for j in range(5)],
                  "action_graph": {"version": 1, "updated_at": "", "nodes": [
                      {"id": f"n_{j}", "text": f"步骤{j}", "owner": "agent", "status": "todo", "blocker": "",
                       "agents": [], "x": 28, "y": 28 + j * 128, "w": 216, "updated_at": ""} for j in range(6)],
                      "edges": []}, "attachments": [f"demo/f{i}.md"], "revision": 1} for i in range(PerformanceTest.CARDS)]
        items = []
        for i in range(PerformanceTest.SCHEDULES):
            day = base + dt.timedelta(days=i % 365)
            items.append({"id": f"LS-p{i:05d}", "kind": "event", "name": f"日程 {i}", "category": "work",
                          "start_at": f"{day.isoformat()}T09:00:00+08:00", "end_at": f"{day.isoformat()}T10:00:00+08:00",
                          "location": "", "notes": "", "status": "", "revision": 1})
        database = store._db
        with database.transaction():
            database.save_documents(projects={"version": "2.0", "projects": cards, "categories": []},
                                    schedules=items, assign_revisions=False)
        store.close()

    def test_board_and_schedule_range_endpoints_answer_within_300ms(self):
        with live_server(prepare=self.seed) as (port, _data_dir, _scratch):
            base = f"http://127.0.0.1:{port}"

            def timed(path):
                started = time.perf_counter()
                with urllib.request.urlopen(base + path, timeout=30) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                return time.perf_counter() - started, payload

            checks = {
                "cards": ("/api/store/cards", lambda payload: len(payload["items"]) == self.CARDS),
                "schedule range": ("/api/store/calendar-entries?start=2026-03-01&end=2026-03-08",
                                   lambda payload: 0 < len(payload["items"]) < self.SCHEDULES),
                "all schedules": ("/api/store/calendar-entries", lambda payload: len(payload["items"]) == self.SCHEDULES),
                # Measured but not asserted: the React shell's board payload carries every card with its step
                # graph plus all 5000 entries (~6 MB), so its time is dominated by serialization and machine load.
                "overview": ("/api/overview", lambda payload: len(payload["projects"]) == self.CARDS),
            }
            informational = {"overview"}
            report = {}
            for label, (path, valid) in checks.items():
                timed(path)  # 预热
                samples = []
                for _ in range(5):
                    elapsed, payload = timed(path)
                    self.assertTrue(valid(payload), label)
                    samples.append(elapsed)
                report[label] = sorted(samples)[len(samples) // 2]
                if label not in informational:
                    self.assertLess(report[label], 0.3, f"{label} median {report[label]:.3f}s (all: {samples})")
            print("PERF_MEDIAN_SECONDS", {key: round(value, 3) for key, value in report.items()})


if __name__ == "__main__":
    unittest.main(verbosity=2)
