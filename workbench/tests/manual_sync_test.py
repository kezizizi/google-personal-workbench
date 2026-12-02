"""Manual sync preview, explicit confirmation, idempotency, and receipts."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
import config
import google_oauth
import google_sync


KEY = "a" * 64


class ManualSyncTest(unittest.TestCase):
    def _handler(self):
        handler = object.__new__(server.WorkbenchHandler)
        replies = []
        handler.send_json = lambda status, payload: replies.append((status, payload))
        return handler, replies

    def _confirm_push(self, handler, replies):
        handler.handle_manual_sync_preview({"direction": "push"})
        status, preview = replies.pop()
        self.assertEqual(status, 200)
        handler.handle_manual_sync_confirm({"direction": "push", "confirmed": True,
                                             "idempotency_key": preview["idempotency_key"]})
        status, payload = replies.pop()
        self.assertEqual(status, 200)
        return payload["receipt"]

    def test_ambiguous_acknowledgments_require_reconciliation_in_both_paths(self):
        for kind, ack, linked in (("event", "[]", False), ("task", '{"id":"   "}', False),
                                  ("event", '{"id":"other"}', True), ("task", "null", True)):
            with self.subTest(kind=kind, linked=linked), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                handler, replies = self._handler()
                target = {"id": "fixture-container", "name": "Fixture"}
                item = {"kind": kind, "name": "Direct", "start_at": "2032-03-04",
                        "end_at": "2032-03-05", "client_key": "direct"}
                local = {**item, "id": "LS-PUSH", "name": "Manual"}
                if linked:
                    local["remote"] = {"item_id": "original", "container_id": target["id"],
                                       "container_name": target["name"]}
                with (patch.object(server, "GOOGLE_ENABLED", True),
                      patch.object(server, "LOCAL_SCHEDULES_JSON", root / "local.json"),
                      patch.object(server, "SCHEDULE_REQUESTS_JSON", root / "requests.json"),
                      patch.object(server, "MANUAL_SYNC_RECEIPTS", root / "receipts.json"),
                      patch.object(server, "resolve_schedule_target", return_value=target),
                      patch.object(server, "get_gcalendar_bin", return_value="fixture-calendar"),
                      patch.object(server, "google_tasks_available", return_value=True),
                      patch.object(google_sync, "get_gcalendar_bin", return_value="fixture-calendar"),
                      patch.object(google_sync, "google_tasks_available", return_value=True),
                      patch.object(google_sync, "run_cmd", side_effect=[(0, "[]", ""), (0, ack, "")]) as adapter,
                      patch.object(google_sync, "patch_google_cache_item_add") as cache_add):
                    server.save_local_schedules([local])
                    handler.handle_schedule_create(item)
                    status, direct = replies.pop()
                    self.assertEqual(status, 200)
                    self.assertEqual(direct["sync_state"], "remote_unknown")
                    self.assertFalse(direct["retryable"])
                    handler.handle_schedule_create({"retry_local_id": direct["local_item"]["id"]})
                    self.assertEqual(replies.pop()[0], 409)
                    receipt = self._confirm_push(handler, replies)
                    outcomes = {row["id"]: row for row in receipt["items"]}
                    self.assertEqual(outcomes["LS-PUSH"]["state"], "failed")
                    self.assertEqual(outcomes["LS-PUSH"]["sync_state"], "remote_unknown")
                    self.assertEqual(outcomes[direct["local_item"]["id"]]["state"], "conflict")
                    saved = server.load_local_schedules()[0]
                    self.assertEqual(saved.get("remote"), local.get("remote"))
                    self.assertEqual(saved["google_write"]["container_id"], target["id"])
                    receipt = self._confirm_push(handler, replies)
                    self.assertEqual(receipt["counts"], {"conflict": 2})
                    self.assertEqual(adapter.call_count, 2)
                    cache_add.assert_not_called()

    def test_direct_retry_and_confirmed_push_use_the_same_adapter_contract(self):
        for kind in ("event", "task"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                handler, replies = self._handler()
                target = {"id": "fixture-container", "name": "Fixture"}
                item = {"kind": kind, "name": "Direct", "start_at": "2032-03-04T10:00",
                        "end_at": "2032-03-04T11:00", "client_key": "direct", "goal": "Goal"}
                service = "calendar" if kind == "event" else "tasks"
                container_id = target["id"] if kind == "event" else "canonical-list"
                container_name = target["name"] if kind == "event" else "Canonical list"
                cache = {}
                rejected = (1, "", "Google API request failed (400): INVALID_ARGUMENT")

                def ack(item_id):
                    return 0, json.dumps({"id": item_id, "list_id": container_id,
                                          "list_title": container_name}), ""

                kernel = {service: {"enabled": True}}
                projects = root / "projects.json"
                projects.write_text('{"projects":[]}', encoding="utf-8")
                with (patch.object(server, "GOOGLE_ENABLED", True),
                      patch.object(config, "GOOGLE_ENABLED", True),
                      patch.object(config, "GOOGLE_KERNEL_CONFIG", kernel),
                      patch.object(google_oauth, "linked", return_value=True),
                      patch.object(server, "PROJECTS_JSON", projects),
                      patch.object(server, "LOCAL_SCHEDULES_JSON", root / "local.json"),
                      patch.object(server, "SCHEDULE_REQUESTS_JSON", root / "requests.json"),
                      patch.object(server, "MANUAL_SYNC_RECEIPTS", root / "receipts.json"),
                      patch.object(server, "resolve_schedule_target", return_value=target),
                      patch.object(google_sync, "effective_time_zone", return_value=SimpleNamespace(key="Asia/Shanghai")),
                      patch.object(google_sync, "TEST_MODE", False),
                      patch.object(google_sync, "GOOGLE_CACHE", cache),
                      patch.object(google_sync, "save_remote_cache_to_disk"),
                      patch.object(google_sync, "run_cmd", side_effect=[
                          rejected, ack("direct-id"), rejected, rejected, ack("push-id"), ack("push-id"),
                      ]) as adapter):
                    handler.handle_schedule_create(item)
                    status, pending = replies.pop()
                    self.assertEqual(status, 200)
                    self.assertEqual(pending["sync_state"], "pending_remote")
                    self.assertTrue(pending["retryable"])
                    self.assertEqual(cache, {})
                    self.assertEqual(self._confirm_push(handler, replies)["counts"], {"conflict": 1})
                    adapter.assert_called_once()
                    handler.handle_schedule_create({"retry_local_id": pending["local_item"]["id"]})
                    status, direct = replies.pop()
                    self.assertEqual(status, 200)
                    self.assertEqual(direct["sync_state"], "synced")
                    self.assertEqual(direct["item"]["id"], "direct-id")
                    self.assertEqual(server.load_local_schedules(), [])
                    handler.handle_schedule_create(item)
                    self.assertEqual(replies.pop()[1]["item"], direct["item"])

                    local = {**item, "id": "LS-PUSH", "name": "Manual"}
                    server.save_local_schedules([local])
                    for _ in range(2):
                        failed = self._confirm_push(handler, replies)
                        self.assertEqual(failed["counts"], {"failed": 1})
                        self.assertEqual(failed["items"][0]["sync_state"], "pending_remote")
                    self.assertEqual(self._confirm_push(handler, replies)["counts"], {"created": 1})
                    saved = server.load_local_schedules()
                    self.assertEqual(saved[0]["remote"]["container_id"], container_id)
                    self.assertEqual(saved[0]["remote"]["container_name"], container_name)
                    saved[0]["name"] = "Edited"
                    saved[0]["goal"] = "New goal"
                    server.save_local_schedules(saved)
                    self.assertEqual(self._confirm_push(handler, replies)["counts"], {"updated": 1})

                    kernel[service]["enabled"] = False
                    handler.handle_schedule_create({**item, "client_key": "integration-off"})
                    status, offline = replies.pop()
                    self.assertEqual(status, 200)
                    self.assertNotIn("google", offline)
                    self.assertEqual(self._confirm_push(handler, replies)["counts"], {"failed": 2})
                    self.assertEqual(adapter.call_count, 6)

                    kernel[service]["enabled"] = True
                    with patch.object(server, "GOOGLE_ENABLED", False), patch.object(config, "GOOGLE_ENABLED", False):
                        handler.handle_schedule_create({**item, "client_key": "master-off"})
                        status, offline = replies.pop()
                        self.assertEqual(status, 200)
                        self.assertNotIn("google", offline)
                        handler.handle_manual_sync_preview({"direction": "push"})
                        self.assertEqual(replies.pop()[0], 409)
                        self.assertEqual(adapter.call_count, 6)

                rejected_cmd, direct_cmd, first_push, second_push, push_cmd, update_cmd = [
                    call.args[0] for call in adapter.call_args_list
                ]
                self.assertEqual(rejected_cmd, direct_cmd)
                self.assertEqual(first_push, push_cmd)
                self.assertEqual(second_push, push_cmd)
                if kind == "event":
                    self.assertEqual(push_cmd[:3], ["workbench-calendar", "mutate", "create"])
                    self.assertEqual(update_cmd[:4], ["workbench-calendar", "mutate", "update", "push-id"])
                    for cmd in (direct_cmd, push_cmd, update_cmd):
                        self.assertEqual(cmd[cmd.index("--time-zone") + 1], "Asia/Shanghai")
                    projected = cache["calendar_events"]
                    notes_field = "description"
                else:
                    self.assertEqual(push_cmd[2:5], ["add", "--list", target["id"]])
                    self.assertEqual(update_cmd[2:8], ["update", "--list", container_id, "--task-id", "push-id", "--title"])
                    for cmd in (direct_cmd, push_cmd, update_cmd):
                        self.assertIn("--existing-list", cmd)
                        self.assertEqual(cmd[cmd.index("--due") + 1], "2032-03-04")
                    projected = cache["tasks_data"]["items"]
                    notes_field = "notes"
                self.assertEqual({row["id"]: row["summary"] for row in projected},
                                 {"direct-id": "Direct", "push-id": "Edited"})
                self.assertIn("New goal", next(row[notes_field] for row in projected if row["id"] == "push-id"))

    def test_preview_confirm_and_replay_are_idempotent(self):
        handler, replies = self._handler()
        with tempfile.TemporaryDirectory() as temporary:
            receipts = Path(temporary) / "receipts.json"
            with (patch.object(server, "GOOGLE_ENABLED", True),
                  patch.object(server, "DRIVE_ENABLED", False),
                  patch.object(server, "MANUAL_SYNC_RECEIPTS", receipts),
                  patch.object(server, "load_local_schedules", return_value=[
                      {"id": "LOCAL-1", "name": "Fixture", "kind": "event", "updated_at": "2032-01-01"}]),
                  patch.object(server, "fetch_google_data", return_value=([], {"items": []}, [])),
                  patch.object(server, "run_remote_refresh", return_value=[]) as pull):
                handler.handle_manual_sync_preview({"direction": "pull"})
                preview = replies.pop()[1]
                self.assertTrue(preview["idempotency_key"])
                self.assertEqual(preview["conflicts"], [])
                body = {"direction": "pull", "confirmed": True,
                        "idempotency_key": preview["idempotency_key"]}
                handler.handle_manual_sync_confirm(body)
                first = replies.pop()[1]["receipt"]
                handler.handle_manual_sync_confirm(body)
                second = replies.pop()[1]
                self.assertEqual(first["state"], "completed")
                self.assertTrue(second["idempotent"])
                pull.assert_called_once_with(include_drive=False, force=True)

                handler.handle_manual_sync_confirm({**body, "confirmed": False})
                self.assertEqual(replies.pop()[0], 400)

    def test_push_reuses_the_local_row_and_never_self_calls_the_api(self):
        handler, replies = self._handler()
        stored = []
        local_row = {"id": "LS-1", "kind": "event", "name": "本机日程", "category": "work",
                     "start_at": "2032-03-04T09:00", "end_at": "2032-03-04T10:00",
                     "background": "", "goal": "", "updated_at": "2032-03-01T00:00:00+00:00"}
        conflicted_row = {**local_row, "id": "LS-2", "remote_conflict": {}}
        with tempfile.TemporaryDirectory() as temporary:
            with (patch.object(server, "GOOGLE_ENABLED", True),
                  patch.object(server, "DRIVE_ENABLED", False),
                  patch.object(server, "MANUAL_SYNC_RECEIPTS", Path(temporary) / "receipts.json"),
                  patch.object(server, "load_local_schedules", return_value=[dict(local_row), conflicted_row]),
                  patch.object(server, "save_local_schedules", side_effect=lambda items: stored.append(copy.deepcopy(items))),
                  patch.object(server, "get_gcalendar_bin", return_value="synthetic-gcalendar"),
                  patch.object(server, "google_tasks_available", return_value=False),
                  patch.object(server, "resolve_schedule_target",
                               return_value={"id": "cal-1", "name": "Fixtures"}),
                  patch.object(google_sync, "patch_google_cache_item_add") as cache_add,
                  patch.object(google_sync, "get_gcalendar_bin", return_value="synthetic-gcalendar"),
                  patch.object(google_sync, "run_cmd", return_value=(0, '{"id": "gcal-1"}', "")) as run_cmd,
                  patch("urllib.request.urlopen") as urlopen):
                handler.handle_manual_sync_preview({"direction": "push"})
                preview = replies.pop()[1]
                self.assertEqual(preview["remote_count"], 0)
                self.assertEqual(preview["create_count"], 1)
                self.assertEqual(preview["targets"], [
                    {"kind": "event", "id": "cal-1", "name": "Fixtures",
                     "count": 1, "item_ids": ["LS-1"]},
                ])
                self.assertEqual(preview["conflicts"], ["LS-2"])
                handler.handle_manual_sync_confirm({"direction": "push", "confirmed": True,
                                                    "idempotency_key": preview["idempotency_key"]})
                receipt = replies.pop()[1]["receipt"]
                urlopen.assert_not_called()
        self.assertEqual(receipt["counts"], {"created": 1, "conflict": 1})
        self.assertEqual(receipt["items"][0]["remote_id"], "gcal-1")
        command = run_cmd.call_args.args[0]
        run_cmd.assert_called_once()
        self.assertEqual(command[:3], ["synthetic-gcalendar", "mutate", "create"])
        self.assertEqual(command[command.index("--cal") + 1], "cal-1")
        self.assertTrue(cache_add.called)
        self.assertEqual(len(stored), 2)
        self.assertEqual(stored[0][0]["google_write"]["sync_state"], "remote_unknown")
        saved = stored[1][0]
        self.assertEqual(saved["id"], "LS-1")
        self.assertEqual(saved["remote"]["item_id"], "gcal-1")
        self.assertEqual(saved["remote"]["container_id"], "cal-1")

    def test_push_is_idempotent_and_updates_the_same_remote_item(self):
        handler, replies = self._handler()
        stored = []
        local_row = {"id": "LS-1", "kind": "event", "name": "本机日程", "category": "work",
                     "start_at": "2032-03-04T09:00", "end_at": "2032-03-04T10:00",
                     "remote": {"kind": "event", "item_id": "gcal-1", "container_id": "cal-1"},
                     "updated_at": "2032-03-01T00:00:00+00:00"}
        with tempfile.TemporaryDirectory() as temporary:
            with (patch.object(server, "GOOGLE_ENABLED", True),
                  patch.object(server, "MANUAL_SYNC_RECEIPTS", Path(temporary) / "receipts.json"),
                  patch.object(server, "load_local_schedules", return_value=[dict(local_row)]),
                  patch.object(server, "save_local_schedules", side_effect=lambda items: stored.append(copy.deepcopy(items))),
                  patch.object(server, "get_gcalendar_bin", return_value="synthetic-gcalendar"),
                  patch.object(google_sync, "patch_google_cache_item_add"),
                  patch.object(google_sync, "get_gcalendar_bin", return_value="synthetic-gcalendar"),
                  patch.object(google_sync, "run_cmd", return_value=(0, '{"id": "gcal-1"}', "")) as run_cmd):
                handler.handle_manual_sync_preview({"direction": "push"})
                preview = replies.pop()[1]
                self.assertEqual(preview["create_count"], 0)
                handler.handle_manual_sync_confirm({"direction": "push", "confirmed": True,
                                                    "idempotency_key": preview["idempotency_key"]})
                receipt = replies.pop()[1]["receipt"]
        self.assertEqual(receipt["counts"], {"updated": 1})
        command = run_cmd.call_args.args[0]
        self.assertEqual(command[:4], ["synthetic-gcalendar", "mutate", "update", "gcal-1"])
        self.assertEqual(stored[-1][0]["id"], "LS-1")

    def test_pull_applies_tombstone_and_updated_at_policy_without_overwrite(self):
        handler, replies = self._handler()
        stored = []
        rows = [
            {"id": "LS-A", "kind": "event", "name": "本地旧名", "start_at": "2032-01-01T09:00",
             "end_at": "2032-01-01T10:00", "updated_at": "2032-01-01T00:00:00+00:00",
             "remote": {"kind": "event", "item_id": "g-1", "container_id": "cal-1"}},
            {"id": "LS-B", "kind": "event", "name": "本地较新", "start_at": "2032-01-01T09:00",
             "end_at": "2032-01-01T10:00", "updated_at": "2032-06-01T00:00:00+00:00",
             "remote": {"kind": "event", "item_id": "g-2", "container_id": "cal-1"}},
            {"id": "LS-C", "kind": "event", "name": "无法判定", "start_at": "2032-01-01T09:00",
             "end_at": "2032-01-01T10:00", "updated_at": "2032-02-01T00:00:00+00:00",
             "remote": {"kind": "event", "item_id": "g-3", "container_id": "cal-1"}},
            {"id": "LS-D", "kind": "event", "name": "远端已删", "start_at": "2032-01-01T09:00",
             "end_at": "2032-01-01T10:00", "updated_at": "2032-01-01T00:00:00+00:00",
             "remote": {"kind": "event", "item_id": "g-4", "container_id": "cal-1"}},
        ]
        remote = [
            {"id": "g-1", "kind": "event", "summary": "远端新名",
             "raw_start": "2032-05-01T09:00", "raw_end": "2032-05-02T10:00",
             "updated": "2032-05-01T00:00:00+00:00"},
            {"id": "g-2", "kind": "event", "summary": "不应覆盖",
             "updated": "2032-01-01T00:00:00+00:00"},
            {"id": "g-3", "kind": "event", "summary": "待选远端",
             "updated": "2032-02-01T00:00:00+00:00"},
        ]
        with tempfile.TemporaryDirectory() as temporary:
            original_deleted = list(server.GOOGLE_CACHE.get("deleted_calendar_ids") or [])
            server.GOOGLE_CACHE["deleted_calendar_ids"] = ["g-4"]
            try:
                with (patch.object(server, "GOOGLE_ENABLED", True),
                      patch.object(server, "MANUAL_SYNC_RECEIPTS", Path(temporary) / "receipts.json"),
                      patch.object(server, "load_local_schedules", return_value=[dict(row) for row in rows]),
                      patch.object(server, "save_local_schedules", side_effect=stored.append),
                      patch.object(server, "fetch_google_data", return_value=(remote, {"items": []}, [])),
                      patch.object(server, "run_remote_refresh", return_value=[])):
                    handler.handle_manual_sync_preview({"direction": "pull"})
                    preview = replies.pop()[1]
                    self.assertEqual(sorted(preview["conflicts"]), ["LS-A", "LS-B", "LS-C"])
                    self.assertEqual(preview["time_range"], {
                        "start": "2032-05-01", "end": "2032-05-02", "count": 3,
                    })
                    handler.handle_manual_sync_confirm({"direction": "pull", "confirmed": True,
                                                        "idempotency_key": preview["idempotency_key"]})
                    receipt = replies.pop()[1]["receipt"]
            finally:
                server.GOOGLE_CACHE["deleted_calendar_ids"] = original_deleted
        self.assertEqual(receipt["state"], "partial")
        self.assertEqual(receipt["counts"].get("updated"), 1)
        self.assertEqual(receipt["counts"].get("local_newer"), 1)
        self.assertEqual(receipt["counts"].get("conflict"), 1)
        self.assertEqual(receipt["counts"].get("remote_deleted"), 1)
        self.assertEqual(len(stored), 1)
        by_id = {row["id"]: row for row in stored[0]}
        self.assertEqual(by_id["LS-A"]["name"], "远端新名")
        self.assertEqual(by_id["LS-B"]["name"], "本地较新")
        self.assertTrue(by_id["LS-B"]["pending_push"])
        self.assertIn("remote_conflict", by_id["LS-C"])
        self.assertEqual(by_id["LS-C"]["name"], "无法判定")
        self.assertTrue(by_id["LS-D"]["remote_deleted"])

    def test_cards_direction_requires_drive_and_reports_outcomes(self):
        handler, replies = self._handler()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            projects = root / "ACTIVE_PROJECTS.json"
            projects.write_text(json.dumps({"projects": [{"id": "CARD-1", "attachments": ["a", "b"]}]}),
                                encoding="utf-8")
            with (patch.object(server, "GOOGLE_ENABLED", True),
                  patch.object(server, "MANUAL_SYNC_RECEIPTS", root / "receipts.json"),
                  patch.object(server, "PROJECTS_JSON", projects),
                  patch.object(server, "HANDOFF_DIR", root / "handoff"),
                  patch.object(server, "DRIVE_ENABLED", False)):
                handler.handle_manual_sync_preview({"direction": "cards"})
                status, payload = replies.pop()
                self.assertEqual(status, 409)
                self.assertEqual(payload["code"], "drive_disabled")

            with (patch.object(server, "GOOGLE_ENABLED", True),
                  patch.object(server, "DRIVE_ENABLED", True),
                  patch.object(server, "MANUAL_SYNC_RECEIPTS", root / "receipts.json"),
                  patch.object(server, "PROJECTS_JSON", projects),
                  patch.object(server, "HANDOFF_DIR", root / "handoff"),
                  patch.object(server, "push_card_state_to_drive",
                               return_value=[{"id": "ACTIVE_PROJECTS.json", "state": "uploaded"}])):
                handler.handle_manual_sync_preview({"direction": "cards"})
                preview = replies.pop()[1]
                self.assertEqual(preview["cards"], {"projects": 1, "attachments": 2, "handoff": 0})
                handler.handle_manual_sync_confirm({"direction": "cards", "confirmed": True,
                                                    "idempotency_key": preview["idempotency_key"]})
                receipt = replies.pop()[1]["receipt"]
        self.assertEqual(receipt["direction"], "cards")
        self.assertEqual(receipt["state"], "completed")
        self.assertEqual(receipt["counts"], {"uploaded": 1})

    def test_receipt_store_is_capped(self):
        with tempfile.TemporaryDirectory() as temporary:
            receipts = Path(temporary) / "receipts.json"
            with patch.object(server, "MANUAL_SYNC_RECEIPTS", receipts):
                for index in range(server.MANUAL_SYNC_RECEIPT_LIMIT + 12):
                    server.save_manual_sync_receipt(
                        f"{index:064x}",
                        {"direction": "push", "state": "completed",
                         "completed_at": f"2032-01-01T00:{index % 60:02d}:{index // 60:02d}+00:00"})
                stored = json.loads(receipts.read_text(encoding="utf-8"))["receipts"]
                self.assertEqual(len(stored), server.MANUAL_SYNC_RECEIPT_LIMIT)
                recent = server.recent_manual_sync_receipts(5)
                self.assertEqual(len(recent), 5)
                self.assertTrue(all(item["idempotency_key"] in stored for item in recent))


if __name__ == "__main__":
    unittest.main(verbosity=2)
