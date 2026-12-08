#!/usr/bin/env python3
"""Permanent regression coverage for the unified Google sync runtime.

The suite is fully offline: every Google CLI/HTTP call, every Drive call and
every background thread is replaced with an in-process fake, and all state
files are redirected into a temporary directory.

Covered:
1. ``storage.py`` placeholder-free structured notes, deletion tombstones,
   90-day pruning, and Drive merge resurrection guards.
2. ``google_oauth.py`` Calendar ``syncToken`` / ``410`` handling, Tasks
   ``updatedMin`` + ``showCompleted``, and Drive attachment folders/uploads.
3. ``google_sync.py`` incremental Calendar/Tasks merge, attachment upload
   toggles/size limits/sha256 dedup, and ``local_schedules.json`` merging.
4. ``server.py`` overview reconciliation (name/end/deadline/completed and
   timestamp-based conflict preservation) plus card delete/unlink/reopen.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import sys
import time
import types
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError
from zoneinfo import ZoneInfoNotFoundError

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import google_health  # noqa: E402
import google_oauth  # noqa: E402
from google_card_sync import apply_card_source_write, patch_note_fields, stage_card_source_write, write_source_fields  # noqa: E402
import google_sync  # noqa: E402
import onboarding  # noqa: E402
import server  # noqa: E402
import google_health  # noqa: E402
import import_sources  # noqa: E402
import local_schedules  # noqa: E402
import overview  # noqa: E402
import schedule_sources  # noqa: E402
import storage  # noqa: E402
import wechat_auto_apply  # noqa: E402
from split_patch import patch_server, patch_server_multiple# noqa: E402
from scripts import gtasks_cli  # noqa: E402

UTC = dt.timezone.utc


class CardWriteTests(unittest.TestCase):
    def test_raw_shared_description_cannot_bypass_confirmation(self):
        with patch.object(google_oauth, "call", return_value={
            "id": "E", "etag": "v1", "attendees": [{"self": False}], "description": "old",
        }) as api:
            _, applied, conflicts = write_source_fields("event", "E", "C", {"notes": "new"}, {"notes": "old"})
        self.assertEqual(applied, [])
        self.assertEqual(conflicts["description"]["reason"], "shared_notes")
        api.assert_called_once()

    def test_patch_replaces_all_legacy_copies_of_a_note_section(self):
        note = "Original\n  [进展]\n- stale\n[目标] keep\n[进展]\n- also stale"
        self.assertEqual(patch_note_fields(note, {"progress": ["new"]}), "Original\n[进展]\n- new\n[目标] keep")

    def test_editing_background_replaces_the_freeform_prefix(self):
        note = "Old background\n\n[进展]\n- existing"
        patched = patch_note_fields(note, {"background": "Replacement"})
        self.assertEqual(storage.parse_structured_notes(patched)["background"], "Replacement")
        self.assertIn("[进展]\n- existing", patched)

    def test_category_edit_does_not_stage_any_remote_write(self):
        before = {"name": "Planning", "linked_source": {"kind": "event", "container_id": "C", "item_id": "E"}}
        card = {**before, "category": "work", "linked_source": dict(before["linked_source"])}
        self.assertFalse(stage_card_source_write(card, before))

    def test_conflicting_goal_preserves_google_text_and_independent_progress_syncs(self):
        raw = "Google introduction\n\n[目标] remote goal\n[进展]\n- old"
        source = {
            "kind": "event", "container_id": "C", "item_id": "E", "pending_fields": {
                "goal": {"base": "old goal", "value": "local goal"},
                "progress": {"base": ["old"], "value": ["old", "new"]},
            },
        }
        patched = "Google introduction\n\n[目标] remote goal\n[进展]\n- old\n- new"
        with patch.object(google_oauth, "call", side_effect=[
                {"id": "E", "etag": "v1", "description": raw},
                {"id": "E", "etag": "v2", "description": patched}]) as api:
            _, acknowledged, conflicts = apply_card_source_write(source)
        self.assertEqual(acknowledged, ["progress"])
        self.assertEqual(conflicts, {"goal": {"google": "remote goal", "workbench": "local goal"}})
        self.assertEqual(api.call_args, call("calendar", "PATCH", "/calendars/C/events/E",
                                           payload={"description": patched}, if_match="v1"))

    def test_readback_acknowledges_a_previously_submitted_update(self):
        source = {"kind": "task", "container_id": "L", "item_id": "T",
                  "pending_fields": {"status": {"base": "completed", "value": "needsAction"}}}
        with patch.object(google_oauth, "call", return_value={"id": "T", "status": "needsAction"}) as api:
            _, acknowledged, conflicts = apply_card_source_write(source)
        api.assert_called_once_with("tasks", "GET", "/lists/L/tasks/T")
        self.assertEqual((acknowledged, conflicts), (["status"], {}))

    def test_shared_event_requires_confirmation_before_writing_card_notes(self):
        source = {"kind": "event", "container_id": "C", "item_id": "E",
                  "pending_fields": {"goal": {"base": "", "value": "private card information"}}}
        with patch.object(google_oauth, "call", return_value={"id": "E", "attendees": [{"self": False}]}) as api:
            _, acknowledged, conflicts = apply_card_source_write(source)
        api.assert_called_once_with("calendar", "GET", "/calendars/C/events/E")
        self.assertEqual(acknowledged, [])
        self.assertEqual(conflicts["goal"]["reason"], "shared_notes")


class DriveFieldSyncTests(unittest.TestCase):
    def test_remote_deletion_keeps_unpublished_local_edits_until_choice(self):
        baseline = {"projects": [{"id": "P", "name": "Before"}]}
        local = {"projects": [{"id": "P", "name": "Local edit"}]}
        remote = {"projects": [], "deleted_projects": {"P": dt.datetime.now(UTC).isoformat()}}
        merged, count = google_sync._merge_drive_card_snapshot(local, remote, baseline)
        self.assertEqual(count, 1)
        self.assertEqual(merged["projects"][0]["name"], "Local edit")
        self.assertNotIn("P", merged["deleted_projects"])
        again, count = google_sync._merge_drive_card_snapshot(merged, remote, baseline)
        self.assertEqual(count, 1)
        self.assertEqual(again["projects"][0]["drive_conflicts"]["deletion"]["deleted_by"], "google")

    def test_independent_fields_merge_and_concurrent_goal_is_retained(self):
        baseline = {"projects": [{"id": "P", "name": "Before", "goal": "Initial", "background": "Old"}]}
        local = {"projects": [{"id": "P", "name": "Renamed", "goal": "Local", "background": "Old",
                               "workspace_dir": "C:/Private/Work"}]}
        remote = {"projects": [{"id": "P", "name": "Before", "goal": "Remote", "background": "New"}]}
        merged, count = google_sync._merge_drive_card_snapshot(local, remote, baseline)
        card = merged["projects"][0]
        self.assertEqual(count, 1)
        self.assertEqual((card["name"], card["goal"], card["background"]), ("Renamed", "Local", "New"))
        self.assertEqual(card["drive_conflicts"]["goal"]["google"], "Remote")
        self.assertEqual(card["workspace_dir"], "C:/Private/Work")
        self.assertNotIn("workspace_dir", google_sync._drive_shareable_snapshot(merged)["projects"][0])

    def test_missing_drive_version_never_submits_an_update(self):
        with temp_directory() as root:
            path = _write_json(root / "ACTIVE_PROJECTS.json", {"projects": [{"id": "P", "name": "Local"}]})
            with (
                patch.multiple(google_sync, TEST_MODE=False, PROJECTS_JSON=path, PROJECTS_MD=root / "cards.md",
                               get_gdrive_bin=lambda: "drive", uses_google_oauth=lambda: True),
                patch.object(google_sync, "_drive_project_id", return_value="file"),
                patch.object(google_oauth, "call", return_value=(b'{"projects":[]}', "")) as api,
            ):
                result = google_sync.reconcile_drive_cards(upload=True)
        self.assertEqual(result["state"], "failed")
        self.assertEqual([request.args[:2] for request in api.call_args_list], [("drive", "GET")])


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _http_error(code: int, body: bytes = b"{}") -> HTTPError:
    return HTTPError("https://example.invalid/", code, "error", {}, io.BytesIO(body))


class StructuredNotesTests(unittest.TestCase):
    PLACEHOLDERS = ("无补充背景", "推进完成该事项", "待启动")

    def test_empty_render_emits_no_placeholder(self):
        for background, goal, completed, blockers in (
            ("", "", [], []),
            ("   ", "  ", ["", " "], ["", " "]),
        ):
            notes = storage.format_structured_notes(background, goal, completed, blockers)
            self.assertEqual(notes, "")
            for placeholder in self.PLACEHOLDERS:
                self.assertNotIn(placeholder, notes)

    def test_render_parse_round_trip_never_leaks_placeholders(self):
        notes = storage.format_structured_notes(
            "背景正文", "目标正文", ["第一条进展", "第二条进展"], ["卡点一"], "")
        self.assertNotIn("本地文件路径", notes)
        parsed = storage.parse_structured_notes(notes)
        self.assertEqual(parsed["background"], "背景正文")
        self.assertEqual(parsed["goal"], "目标正文")
        self.assertEqual(parsed["progress"], ["第一条进展", "第二条进展"])
        self.assertEqual(parsed["blockers"], ["卡点一"])
        for placeholder in self.PLACEHOLDERS:
            self.assertNotIn(placeholder, json.dumps(parsed, ensure_ascii=False))

    def test_parse_drops_legacy_placeholders(self):
        legacy = "\n".join([
            "[背景] 无补充背景",
            "[目标] 推进完成该事项",
            "[进展]",
            "- 待启动",
            "[卡点]",
            "- 待启动",
        ])
        parsed = storage.parse_structured_notes(legacy)
        self.assertEqual(parsed, {
            "background": "", "goal": "", "progress": [], "blockers": [],
            "local_file_path": "",
        })

    def test_local_path_is_kept_only_when_present(self):
        notes = storage.format_structured_notes("", "", [], [], local_file_path="E:/tmp/x")
        self.assertEqual(notes, "本地文件路径：E:/tmp/x")
        self.assertEqual(storage.parse_structured_notes(notes)["local_file_path"], "E:/tmp/x")


class TombstoneTests(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    def test_record_and_prune_at_ninety_days(self):
        doc: dict = {}
        tombstones = storage.record_project_deletion(doc, "CARD-DEL", now=self.NOW)
        self.assertEqual(tombstones["CARD-DEL"], "2026-12-01T12:00:00+00:00")
        self.assertEqual(doc["deleted_projects"]["CARD-DEL"], "2026-12-01T12:00:00+00:00")

        kept = storage.prune_deleted_projects(
            doc["deleted_projects"], now=self.NOW + dt.timedelta(days=89))
        self.assertIn("CARD-DEL", kept)
        dropped = storage.prune_deleted_projects(
            doc["deleted_projects"], now=self.NOW + dt.timedelta(days=91))
        self.assertEqual(dropped, {})

    def test_invalid_tombstone_values_are_dropped(self):
        self.assertEqual(storage.prune_deleted_projects({"A": "not-a-date", "": "x"}), {})

    def test_merge_does_not_resurrect_deleted_card(self):
        now = self.NOW.isoformat(timespec="seconds")
        remote = {
            "categories": [{"id": "work", "name": "工作"}],
            "projects": [
                {"id": "CARD-DEL", "name": "远端又出现了", "status": "in_progress"},
                {"id": "CARD-KEEP", "name": "保留", "status": "in_progress"},
            ],
            "deleted_projects": {},
        }
        local = {"projects": [], "deleted_projects": {"CARD-DEL": now}}
        merged = storage.merge_projects_docs(local, remote, remote_ts=1000.0, local_ts=1000.0)
        self.assertEqual([p["id"] for p in merged["projects"]], ["CARD-KEEP"])
        self.assertIn("CARD-DEL", merged["deleted_projects"])

    def test_merge_keeps_newest_tombstone_from_either_side(self):
        now = dt.datetime.now(UTC)
        day = lambda n: (now - dt.timedelta(days=n)).isoformat(timespec="seconds")
        remote = {"projects": [], "deleted_projects": {"A": day(3), "B": day(2)}}
        local = {"projects": [], "deleted_projects": {"A": day(1), "C": day(4)}}
        merged = storage.merge_projects_docs(local, remote, remote_ts=1000.0, local_ts=1000.0)
        self.assertEqual(merged["deleted_projects"]["A"], day(1))
        self.assertIn("B", merged["deleted_projects"])
        self.assertIn("C", merged["deleted_projects"])

    def test_expired_tombstone_allows_remote_card_again(self):
        stale = (self.NOW - dt.timedelta(days=120)).isoformat(timespec="seconds")
        remote = {"projects": [{"id": "CARD-OLD", "name": "重新出现"}]}
        local = {"projects": [], "deleted_projects": {"CARD-OLD": stale}}
        merged = storage.merge_projects_docs(local, remote, remote_ts=1000.0, local_ts=1000.0)
        self.assertEqual([p["id"] for p in merged["projects"]], ["CARD-OLD"])
        self.assertNotIn("CARD-OLD", merged["deleted_projects"])


class CalendarOAuthTests(unittest.TestCase):
    def test_incremental_events_request_uses_sync_token_only(self):
        captured = {}

        def fake_call(service, method, path, params=None, **kwargs):
            captured.update(service=service, method=method, path=path, params=dict(params or {}))
            return {"items": [{"id": "e1"}], "nextSyncToken": "tok-2"}

        with patch.object(google_oauth, "call", side_effect=fake_call):
            result = google_oauth.calendar([
                "readonly", "events", "--cal", "cal1", "--with-sync-token",
                "--sync-token", "tok-1",
            ])
        self.assertEqual(captured["params"]["syncToken"], "tok-1")
        self.assertNotIn("timeMin", captured["params"])
        self.assertNotIn("timeMax", captured["params"])
        self.assertNotIn("singleEvents", captured["params"])
        self.assertEqual(result["nextSyncToken"], "tok-2")
        self.assertEqual([row["id"] for row in result["items"]], ["e1"])

    def test_calendar_410_returns_sync_token_expired_marker(self):
        error = google_oauth.GoogleHTTPError(_http_error(410, b'{"error":{"status":"GONE"}}'))
        with patch.object(google_oauth, "call", side_effect=error):
            result = google_oauth.calendar([
                "readonly", "events", "--cal", "cal1", "--with-sync-token",
                "--sync-token", "stale",
            ])
        self.assertEqual(result, {"sync_token_expired": True, "items": []})

    def test_non_410_error_is_not_swallowed(self):
        error = google_oauth.GoogleHTTPError(_http_error(403, b'{"error":{"status":"PERMISSION_DENIED"}}'))
        with patch.object(google_oauth, "call", side_effect=error):
            with self.assertRaises(google_oauth.GoogleHTTPError):
                google_oauth.calendar([
                    "readonly", "events", "--cal", "cal1", "--with-sync-token",
                    "--sync-token", "tok",
                ])


class TasksOAuthTests(unittest.TestCase):
    def test_upcoming_updated_min_requests_completed_and_hidden(self):
        captured = []

        def fake_list(service, path, params=None, field="items", token=None):
            captured.append(dict(params or {}))
            return []

        with patch.object(google_oauth, "list_tasklists",
                          return_value=[{"id": "L1", "title": "工作"}]), \
                patch.object(google_oauth, "list_items", side_effect=fake_list):
            result = google_oauth.tasks(["upcoming", "--updated-min", "2026-01-01T00:00:00Z"])

        self.assertEqual(result, {"buckets": {}})
        self.assertTrue(captured)
        params = captured[0]
        self.assertEqual(params["updatedMin"], "2026-01-01T00:00:00Z")
        self.assertEqual(params["showCompleted"], "true")
        self.assertEqual(params["showHidden"], "true")

    def test_upcoming_without_incremental_token_stays_lightweight(self):
        captured = []

        def fake_list(service, path, params=None, field="items", token=None):
            captured.append(dict(params or {}))
            return []

        with patch.object(google_oauth, "list_tasklists",
                          return_value=[{"id": "L1", "title": "工作"}]), \
                patch.object(google_oauth, "list_items", side_effect=fake_list):
            google_oauth.tasks(["upcoming"])
        self.assertEqual(captured[0]["showCompleted"], "false")
        self.assertNotIn("showHidden", captured[0])
        self.assertNotIn("updatedMin", captured[0])


class CompletedTaskTests(unittest.TestCase):
    def test_upcoming_keeps_completed_tasks_out_of_active_buckets(self):
        completed = {
            "id": "t-done", "title": "已完成的旧任务", "status": "completed",
            "due": "2020-01-01T00:00:00.000Z", "completed": "2020-01-02T00:00:00.000Z",
            "updated": "2020-01-02T00:00:00.000Z",
        }
        active = {
            "id": "t-open", "title": "仍未完成", "status": "needsAction",
            "due": "2020-01-01T00:00:00.000Z", "updated": "2020-01-02T00:00:00.000Z",
        }

        with patch.object(google_oauth, "list_tasklists",
                          return_value=[{"id": "L1", "title": "工作"}]), \
                patch.object(google_oauth, "list_items", return_value=[completed, active]):
            result = google_oauth.tasks(["upcoming", "--days", "14", "--show-completed"])

        self.assertEqual([row["id"] for row in result["buckets"]["completed"]], ["t-done"])
        self.assertEqual([row["id"] for row in result["buckets"]["overdue"]], ["t-open"])
        self.assertNotIn("t-done", result["buckets"]["overdue"])
        self.assertEqual(result["buckets"]["completed"][0]["status"], "completed")
        self.assertEqual(result["buckets"]["completed"][0]["completed"], "2020-01-02T00:00:00.000Z")
        self.assertEqual(result["buckets"]["completed"][0]["updated"], "2020-01-02T00:00:00.000Z")

    def test_recompute_and_cache_normalization_ignore_completed_tasks(self):
        items = [
            {"id": "done", "status": "completed", "bucket": "overdue"},
            {"id": "open", "status": "needsAction", "bucket": "today"},
            {"id": "old", "status": "needsAction", "bucket": "within_7d"},
        ]
        self.assertEqual(google_sync._recompute_task_counts(items),
                         {"overdue": 0, "today": 1, "next_48h": 0, "within_7d": 1,
                          "within_14d": 0, "no_due": 0})
        normalized = google_sync._normalize_task_items(items)
        self.assertEqual(normalized[0]["bucket"], "completed")

        with temp_directory() as root:
            cache_path = root / "remote_cache.json"
            cache_path.write_text(json.dumps({"google": {"tasks_data": {
                "counts": {"overdue": 1},
                "items": [{"id": "done", "status": "completed", "bucket": "overdue"}],
            }}}), encoding="utf-8")
            cache = {"tasks_data": {"counts": {}, "items": []}}
            with patch.object(google_sync, "REMOTE_CACHE_JSON", cache_path), \
                    patch.object(google_sync, "TEST_MODE", False), \
                    patch.object(google_sync, "GOOGLE_CACHE", cache):
                google_sync.load_remote_cache_from_disk()
            self.assertEqual(cache["tasks_data"]["items"][0]["bucket"], "completed")
            self.assertEqual(cache["tasks_data"]["counts"]["overdue"], 0)


class GtasksCliCompletedTests(unittest.TestCase):
    def test_upcoming_show_completed_uses_completed_bucket_and_reports_status(self):
        tasklist = {"id": "L1", "title": "工作"}
        tasks = [
            {"id": "done", "title": "旧任务", "status": "completed",
             "due": "2020-01-01T00:00:00.000Z", "completed": "2020-01-02T00:00:00.000Z",
             "updated": "2020-01-02T00:00:00.000Z"},
            {"id": "open", "title": "逾期任务", "status": "needsAction",
             "due": "2020-01-01T00:00:00.000Z", "updated": "2020-01-02T00:00:00.000Z"},
        ]
        output = io.StringIO()
        with patch.object(gtasks_cli, "get_valid_access_token", return_value="token"), \
                patch.object(gtasks_cli, "fetch_tasklists", return_value=[tasklist]), \
                patch.object(gtasks_cli, "_fetch_lists_tasks_parallel",
                             return_value=[(tasklist, tasks)]), \
                redirect_stdout(output):
            rc = gtasks_cli.cmd_upcoming(Path("."), 14, True, True, show_completed=True)
        self.assertEqual(rc, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual([row["id"] for row in payload["buckets"]["completed"]], ["done"])
        self.assertEqual([row["id"] for row in payload["buckets"]["overdue"]], ["open"])
        self.assertNotIn("done", [row["id"] for row in payload["buckets"]["overdue"]])
        row = payload["buckets"]["completed"][0]
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["completed"], "2020-01-02T00:00:00.000Z")
        self.assertEqual(row["updated"], "2020-01-02T00:00:00.000Z")


class OnboardingTimezoneTests(unittest.TestCase):
    def test_settings_exposes_saved_time_zone(self):
        with temp_directory() as root, \
                patch.object(onboarding, "SETTINGS", root / "onboarding.json"), \
                patch.object(onboarding, "WORKBENCH_CONFIG", {"time_zone": "Asia/Shanghai"}):
            self.assertEqual(onboarding.settings(include_env=False)["time_zone"], "Asia/Shanghai")

    def test_invalid_time_zone_returns_readable_value_error(self):
        with temp_directory() as root, \
                patch.object(onboarding, "SETTINGS", root / "onboarding.json"), \
                patch.object(onboarding, "WORKBENCH_CONFIG", {"time_zone": "auto"}):
            with self.assertRaisesRegex(ValueError, "请选择有效时区。"):
                onboarding.save_step("timezone", {"time_zone": "Mars/Olympus"})


class InstallationRequestErrorTests(unittest.TestCase):
    class Handler:
        sent = ()

        def send_json(self, code, body):
            self.sent = (code, body)

    def _handle(self, error):
        handler = self.Handler()
        with patch_server("save_step", side_effect=error):
            server.WorkbenchHandler.handle_installation_request(handler, "/api/setup/timezone", {})
        return handler.sent

    def test_value_error_is_returned_to_the_user(self):
        self.assertEqual(self._handle(ValueError("请选择有效时区。")),
                         (400, {"error": "请选择有效时区。"}))

    def test_zoneinfo_not_found_error_has_a_readable_message(self):
        self.assertEqual(self._handle(ZoneInfoNotFoundError("No time zone found with key Mars/Olympus")),
                         (400, {"error": "未知时区，请从下拉列表选择有效时区。"}))

    def test_empty_validation_message_falls_back(self):
        self.assertEqual(self._handle(ValueError("")),
                         (400, {"error": "操作失败。请核对配置、服务授权或网络连接。"}))


class DriveOAuthTests(unittest.TestCase):
    def test_ensure_attachment_folder_is_stable(self):
        with patch.object(google_oauth, "settings",
                          return_value={"google": {"drive": "ROOT-ID"}}), \
                patch.object(google_oauth, "ensure_drive_folder",
                             side_effect=["ATTACH-ROOT", "CARD-FOLDER"]) as ensure:
            folder = google_oauth.ensure_attachment_folder("CARD-1")
        self.assertEqual(folder, "CARD-FOLDER")
        self.assertEqual(ensure.call_args_list, [
            call("ROOT-ID", "06_attachments"),
            call("ATTACH-ROOT", "CARD-1"),
        ])

    def test_upload_attachment_creates_then_updates_same_name(self):
        with temp_directory() as tmp:
            path = Path(tmp) / "证据.txt"
            path.write_text("payload", encoding="utf-8")

            with patch.object(google_oauth, "ensure_attachment_folder", return_value="FOLDER"), \
                    patch.object(google_oauth, "drive_child", return_value=None), \
                    patch.object(google_oauth, "call", return_value={
                        "id": "NEW", "name": "证据.txt", "webViewLink": "https://drive/NEW",
                    }) as drive_call:
                created = google_oauth.upload_attachment("CARD-1", str(path))
            self.assertEqual(created, {
                "id": "NEW", "name": "证据.txt", "webViewLink": "https://drive/NEW"})
            args, kwargs = drive_call.call_args
            self.assertEqual(args[:3], ("drive", "POST", "/files"))
            self.assertEqual(args[3], {"uploadType": "multipart", "fields": "id,name,webViewLink"})
            self.assertEqual(args[4], {"name": "证据.txt", "parents": ["FOLDER"]})
            self.assertEqual(kwargs["media"], path)

            with patch.object(google_oauth, "ensure_attachment_folder", return_value="FOLDER"), \
                    patch.object(google_oauth, "drive_child",
                                 return_value={"id": "EXISTING", "name": "证据.txt"}), \
                    patch.object(google_oauth, "call", return_value={
                        "id": "EXISTING", "name": "证据.txt", "webViewLink": "https://drive/E",
                    }) as drive_call:
                updated = google_oauth.upload_attachment("CARD-1", str(path))
            self.assertEqual(updated["id"], "EXISTING")
            self.assertEqual(drive_call.call_args.args[:3], ("drive", "PATCH", "/files/EXISTING"))

    def test_upload_missing_file_is_rejected(self):
        with self.assertRaises(ValueError):
            google_oauth.upload_attachment("CARD-1", "E:/definitely/missing.bin")


class IncrementalFetchTests(unittest.TestCase):
    def setUp(self):
        google_health.forget_all()
        self.calendars = [{"id": "cal1", "name": "工作", "color": "#2563EB"}]

    def tearDown(self):
        google_health.forget_all()

    def _cache(self):
        return {
            "fetched_at": 0.0,
            "calendar_events": [
                {"id": "e1", "cal_id": "cal1", "cal_name": "工作", "summary": "旧事件",
                 "raw_start": "2026-12-01T09:00:00+08:00", "raw_end": "", "sort_ts": "",
                 "date": "2026-12-01", "time_label": "09:00", "status": "confirmed"},
                {"id": "e2", "cal_id": "cal1", "cal_name": "工作", "summary": "保持不变",
                 "raw_start": "2026-12-02T09:00:00+08:00", "raw_end": "", "sort_ts": "",
                 "date": "2026-12-02", "time_label": "09:00", "status": "confirmed"},
            ],
            "calendar_fetch_status": {},
            "deleted_calendar_ids": [],
            "tasks_data": {"counts": {}, "items": [
                {"id": "t1", "summary": "旧任务", "list_id": "L1", "list_title": "工作",
                 "due_date": "2026-12-03", "bucket": "within_14d", "status": "needsAction"},
                {"id": "t2", "summary": "未变化任务", "list_id": "L1", "list_title": "工作",
                 "due_date": "2026-12-04", "bucket": "within_14d", "status": "needsAction"},
            ]},
            "sync_tokens": {
                "calendar": {"cal1": "cal-token-1"},
                "tasks": "2026-01-01T00:00:00Z",
            },
            "warnings": [],
        }

    def _patches(self, cache, fake_run):
        return [
            patch.object(google_sync, "TEST_MODE", False),
            patch.object(google_sync, "GOOGLE_ENABLED", True),
            patch.object(google_sync, "GOOGLE_CACHE", cache),
            patch.object(google_sync, "CALENDARS", list(self.calendars)),
            patch.object(google_sync, "get_gcalendar_bin", return_value="workbench-calendar"),
            patch.object(google_sync, "google_tasks_available", return_value=True),
            patch.object(google_sync, "uses_google_oauth", return_value=True),
            patch.object(google_sync, "refresh_proxy_env_if_needed", return_value=None),
            patch.object(google_sync, "run_cmd", side_effect=fake_run),
            patch.object(google_oauth, "list_calendars", return_value=list(self.calendars)),
        ]

    def _run(self, cache, fake_run):
        patches = self._patches(cache, fake_run)
        for item in patches:
            item.start()
        try:
            return google_sync.fetch_google_data(force=True)
        finally:
            for item in reversed(patches):
                item.stop()

    def test_calendar_and_tasks_incremental_merge(self):
        commands = []

        def fake_run(cmd, *args, **kwargs):
            commands.append(list(cmd))
            if "upcoming" in cmd:
                return 0, json.dumps({"buckets": {"today": [{
                    "id": "t1", "list_id": "L1", "list_title": "工作", "title": "已更新任务",
                    "due_date": "2026-12-03", "status": "completed",
                    "updated": "2026-12-03T08:00:00Z", "completed": "2026-12-03T08:00:00Z",
                    "notes": "[背景] 远端",
                }]}}), ""
            return 0, json.dumps({
                "items": [{
                    "id": "e1", "summary": "增量更新", "status": "confirmed",
                    "updated": "2026-12-01T02:00:00Z",
                    "start": {"dateTime": "2026-12-01T09:00:00+08:00"},
                    "end": {"dateTime": "2026-12-01T10:00:00+08:00"},
                }],
                "nextSyncToken": "cal-token-2",
            }), ""

        cache = self._cache()
        events, tasks, warnings = self._run(cache, fake_run)

        self.assertEqual(warnings, [])
        by_id = {event["id"]: event for event in events}
        self.assertEqual(by_id["e1"]["summary"], "增量更新")
        self.assertEqual(by_id["e2"]["summary"], "保持不变")
        self.assertEqual(cache["sync_tokens"]["calendar"]["cal1"], "cal-token-2")

        cal_cmd = next(cmd for cmd in commands if "events" in cmd)
        self.assertIn("--sync-token", cal_cmd)
        self.assertIn("cal-token-1", cal_cmd)
        task_cmd = next(cmd for cmd in commands if "upcoming" in cmd)
        self.assertIn("--updated-min", task_cmd)
        self.assertIn("2026-01-01T00:00:00Z", task_cmd)
        self.assertIn("--show-completed", task_cmd)

        task_by_id = {task["id"]: task for task in tasks["items"]}
        self.assertEqual(task_by_id["t1"]["summary"], "已更新任务")
        self.assertEqual(task_by_id["t1"]["status"], "completed")
        self.assertEqual(task_by_id["t2"]["summary"], "未变化任务")
        self.assertTrue(cache["sync_tokens"]["tasks"])
        self.assertNotEqual(cache["sync_tokens"]["tasks"], "2026-01-01T00:00:00Z")

    def test_expired_sync_token_refetches_window_and_rotates_token(self):
        commands = []

        def fake_run(cmd, *args, **kwargs):
            commands.append(list(cmd))
            if "upcoming" in cmd:
                return 0, json.dumps({"buckets": {}}), ""
            if "--sync-token" in cmd:
                return 0, json.dumps({"sync_token_expired": True, "items": []}), ""
            return 0, json.dumps({
                "items": [{
                    "id": "e9", "summary": "全量回补", "status": "confirmed",
                    "updated": "2026-12-01T02:00:00Z",
                    "start": {"dateTime": "2026-12-01T09:00:00+08:00"},
                    "end": {"dateTime": "2026-12-01T10:00:00+08:00"},
                }],
                "nextSyncToken": "cal-token-3",
            }), ""

        cache = self._cache()
        events, _, warnings = self._run(cache, fake_run)

        self.assertEqual(warnings, [])
        self.assertEqual([event["id"] for event in events], ["e9"])
        self.assertEqual(cache["sync_tokens"]["calendar"]["cal1"], "cal-token-3")
        cal_calls = [cmd for cmd in commands if "events" in cmd]
        self.assertEqual(len(cal_calls), 2)
        self.assertIn("--sync-token", cal_calls[0])
        self.assertNotIn("--sync-token", cal_calls[1])


class AttachmentDriveTests(unittest.TestCase):
    class ImmediateThread:
        def __init__(self, target=None, daemon=None, **kwargs):
            self._target = target

        def start(self):
            self._target()

    def setUp(self):
        self.stack = []
        self.addCleanup(self._cleanup)
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())
        self.projects = _write_json(self.root / "ACTIVE_PROJECTS.json", {"projects": []})

    def _cleanup(self):
        for patcher in reversed(self.stack):
            patcher.stop()

    def _patch(self, obj, name, value=None, **kwargs):
        if value is not None:
            kwargs["new"] = value
        patcher = patch.object(obj, name, **kwargs)
        patcher.start()
        self.stack.append(patcher)
        return patcher

    def _settings(self, upload=True, max_mb=10):
        self._patch(onboarding, "settings", return_value={
            "drive_upload_attachments": upload, "drive_attachment_max_mb": max_mb})

    def _prepare(self, project, upload=True, max_mb=10):
        _write_json(self.projects, {"projects": [project]})
        self._patch(google_sync, "TEST_MODE", False)
        self._patch(google_sync, "DRIVE_ENABLED", True)
        self._patch(google_sync, "PROJECTS_JSON", self.projects)
        self._patch(google_sync, "get_gdrive_bin", return_value="workbench-drive")
        self._patch(google_sync, "load_all_attachments", return_value=[])
        self._patch(google_sync, "sync_projects_to_drive_async", return_value=None)
        self._patch(google_sync.threading, "Thread", self.ImmediateThread)
        self._settings(upload=upload, max_mb=max_mb)

    def test_toggle_off_skips_all_drive_work(self):
        path = self.root / "a.txt"
        path.write_text("x", encoding="utf-8")
        self._prepare({"id": "CARD-1", "attachments": [str(path)]}, upload=False)
        with patch.object(google_sync, "_drive_json") as drive:
            self.assertFalse(google_sync.sync_card_attachments_to_drive_async(
                {"id": "CARD-1", "attachments": [str(path)]}))
        drive.assert_not_called()

    def test_size_limit_skips_oversized_file(self):
        path = self.root / "big.bin"
        path.write_bytes(b"x" * (1024 * 1024 + 1))
        self._prepare({"id": "CARD-1", "attachments": [str(path)]}, max_mb=1)
        with patch.object(google_sync, "_drive_json") as drive:
            self.assertTrue(google_sync.sync_card_attachments_to_drive_async(
                {"id": "CARD-1", "attachments": [str(path)]}))
        drive.assert_not_called()

    def test_sha256_dedup_skips_already_uploaded_file(self):
        path = self.root / "a.txt"
        path.write_text("dedup", encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        project = {"id": "CARD-1", "attachments": [str(path)],
                   "drive_attachments": [{"file_id": "OLD", "name": "a.txt", "sha256": digest}]}
        self._prepare(project)
        with patch.object(google_sync, "_drive_json") as drive:
            self.assertTrue(google_sync.sync_card_attachments_to_drive_async(project))
        drive.assert_not_called()

    def test_successful_upload_records_sha256_metadata(self):
        path = self.root / "report.txt"
        path.write_text("drive me", encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        project = {"id": "CARD-9", "attachments": [str(path)]}
        self._prepare(project)
        with patch.object(google_sync, "_drive_json", return_value={
                "id": "DRIVE-1", "name": path.name, "webViewLink": "https://drive/1"}) as drive:
            self.assertTrue(google_sync.sync_card_attachments_to_drive_async(project))

        self.assertEqual(drive.call_args.args,
                         ("workbench-drive", "mutate", "upload-attachment", "CARD-9", str(path)))
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        rows = doc["projects"][0]["drive_attachments"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sha256"], digest)
        self.assertEqual(rows[0]["file_id"], "DRIVE-1")
        self.assertEqual(rows[0]["webViewLink"], "https://drive/1")

    def test_duplicate_basename_with_different_content_is_disambiguated(self):
        first = self.root / "one" / "report.txt"
        second = self.root / "two" / "report.txt"
        first.parent.mkdir(parents=True, exist_ok=True)
        second.parent.mkdir(parents=True, exist_ok=True)
        first.write_text("first payload", encoding="utf-8")
        second.write_text("second payload", encoding="utf-8")
        digests = {
            hashlib.sha256(first.read_bytes()).hexdigest(),
            hashlib.sha256(second.read_bytes()).hexdigest(),
        }
        project = {"id": "CARD-DUP", "attachments": [str(first), str(second)]}
        self._prepare(project)
        calls = []

        def fake_drive(_bin, *args):
            calls.append(args)
            remote = args[args.index("--name") + 1] if "--name" in args else Path(args[3]).name
            return {"id": f"ID-{len(calls)}", "name": remote, "webViewLink": ""}

        with patch.object(google_sync, "_drive_json", side_effect=fake_drive):
            self.assertTrue(google_sync.sync_card_attachments_to_drive_async(project))

        names = [
            args[args.index("--name") + 1] if "--name" in args else Path(args[3]).name
            for args in calls
        ]
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(set(names)), 2)
        for name in names:
            self.assertRegex(name, r"^report_[0-9a-f]{8}\.txt$")
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        rows = doc["projects"][0]["drive_attachments"]
        self.assertEqual({row["sha256"] for row in rows}, digests)
        self.assertEqual(len({row["name"] for row in rows}), 2)


class LocalSchedulesMergeTests(unittest.TestCase):
    def test_remote_wins_and_only_newer_local_edits_survive(self):
        remote_ts = dt.datetime(2026, 12, 1, 0, 0, tzinfo=UTC).timestamp()
        remote = {"version": "1.0", "items": [
            {"id": "LS-1", "name": "远端改名", "updated_at": "2026-12-01T01:00:00+00:00"},
        ]}
        local = {"version": "1.0", "items": [
            {"id": "LS-1", "name": "本地旧值", "updated_at": "2026-11-30T00:00:00+00:00"},
            {"id": "LS-NEW", "name": "远端快照后新增", "updated_at": "2026-12-02T00:00:00+00:00"},
            {"id": "LS-OLD", "name": "远端已删且未再改", "updated_at": "2026-11-01T00:00:00+00:00"},
        ]}
        merged = google_sync._merge_schedule_docs(local, remote, remote_ts)
        by_id = {item["id"]: item for item in merged["items"]}
        self.assertEqual(by_id["LS-1"]["name"], "远端改名")
        self.assertIn("LS-NEW", by_id)
        self.assertNotIn("LS-OLD", by_id)
        self.assertEqual(merged["version"], "1.0")

    def test_drive_pull_merges_remote_and_local_schedules(self):
        with temp_directory() as tmp:
            local_path = Path(tmp) / "local_schedules.json"
            now = dt.datetime.now(UTC)
            remote_ts = now - dt.timedelta(hours=1)
            os_style_ts = (now - dt.timedelta(hours=2)).timestamp()
            _write_json(local_path, {"version": "1.0", "items": [
                {"id": "LS-1", "name": "本地被覆盖", "updated_at": (now - dt.timedelta(hours=3)).isoformat()},
                {"id": "LS-LOCAL", "name": "本地刚改", "updated_at": (now - dt.timedelta(minutes=10)).isoformat()},
            ]})
            local_path.touch()
            import os
            os.utime(local_path, (os_style_ts, os_style_ts))
            remote = {"version": "1.0", "items": [
                {"id": "LS-1", "name": "Drive 版本", "updated_at": (now - dt.timedelta(hours=2)).isoformat()},
                {"id": "LS-REMOTE", "name": "Drive 新增", "updated_at": (now - dt.timedelta(hours=2)).isoformat()},
            ]}

            def fake_run(cmd, *args, **kwargs):
                if "info" in cmd:
                    return 0, json.dumps({"modifiedTime": remote_ts.isoformat().replace("+00:00", "Z")}), ""
                out_path = Path(cmd[cmd.index("--out") + 1])
                out_path.write_text(json.dumps(remote), encoding="utf-8")
                return 0, "", ""

            with patch.object(google_sync, "TEST_MODE", False), \
                    patch.object(google_sync, "LOCAL_SCHEDULES_JSON", local_path), \
                    patch.object(google_sync, "get_gdrive_bin", return_value="workbench-drive"), \
                    patch.object(google_sync, "_drive_project_id", return_value="FILE-ID"), \
                    patch.object(google_sync, "drive_context", return_value=(("oauth", "root"), {})), \
                    patch.object(google_sync, "run_cmd", side_effect=fake_run):
                error = google_sync._pull_local_schedules_from_drive()

            self.assertIsNone(error)
            merged = json.loads(local_path.read_text(encoding="utf-8"))
            by_id = {item["id"]: item for item in merged["items"]}
            self.assertEqual(by_id["LS-1"]["name"], "Drive 版本")
            self.assertIn("LS-REMOTE", by_id)
            self.assertEqual(by_id["LS-LOCAL"]["name"], "本地刚改")



class OverviewSyncTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())
        self.projects = self.root / "ACTIVE_PROJECTS.json"
        self.markdown = self.root / "ACTIVE_PROJECTS.md"
        self.google_ts = time.time()

    def _card(self, **overrides):
        card = {
            "id": "CARD-1", "category": "work", "name": "本地旧标题",
            "status": "in_progress", "background": "本地背景", "goal": "本地目标",
            "completed": [], "next_actions": [], "blockers": [],
            "linked_source": {
                "kind": "event", "item_id": "e1", "container_id": "cal1",
                "source_name": "工作", "due_at": "", "end_at": "",
                "last_remote_notes": "old", "last_synced_at": 1.0,
            },
        }
        card.update(overrides)
        return card

    def test_source_category_uses_workbench_ids_and_scopes_overrides_to_container(self):
        categories = [{"id": "work", "name": "工作"}, {"id": "study", "name": "学习"}]
        events = [
            {"id": "same", "cal_id": "first", "cal_name": "Google-only", "category": "obsolete"},
            {"id": "same", "cal_id": "second", "cal_name": "Google-only"},
            {"id": "unmapped", "cal_id": "other", "cal_name": "Other Calendar"},
        ]
        tasks = [{"id": "local", "local": True, "category": "work"}]
        with patch_server("PROJECTS_JSON", self.projects):
            _write_json(schedule_sources.source_category_path(), {
                import_sources.import_source_key("event", "same", "first", False): "study",
            })
            schedule_sources.project_source_categories(events, tasks, [], categories, {"event:second": "work"})
        self.assertEqual([row["category"] for row in events + tasks], ["study", "work", "", "work"])
        self.assertEqual(events[0]["cal_name"], "Google-only")
        self.assertIsNone(events[1]["category_override"])

    def test_pending_legacy_schedule_builds_a_baseline_without_losing_its_edit(self):
        path = self.root / "local_schedules.json"
        with patch_server("LOCAL_SCHEDULES_JSON", path):
            local_schedules.save_local_schedules([{
                "id": "local-1", "kind": "task", "name": "Pending local edit",
                "updated_at": "2031-04-05T00:00:00Z", "pending_push": True,
                "remote": {"item_id": "T", "container_id": "L", "synced_at": "2031-04-04T00:00:00Z"},
            }])
            overview.refresh_local_schedule_mirrors({("task", "L", "T"): {
                "summary": "Old title", "updated": "2031-04-04T00:00:00Z",
            }}, set(), set(), [])
            row = server.load_local_schedules()[0]
        self.assertTrue(row["remote_primary"])
        self.assertTrue(row["pending_push"])
        self.assertEqual(row["name"], "Pending local edit")
        self.assertEqual(row["remote"]["fields"]["title"], "Old title")

    def _run(self, card, event, task=None, *, reconcile=True):
        _write_json(self.projects, {"version": "2.0", "categories": [
            {"id": "work", "name": "工作", "color": "#2563EB"}], "projects": [card]})
        cache = {"calendar_fetch_status": {"cal1": True}}
        tasks = {"counts": {}, "items": [task] if task is not None else []}
        events = [] if event is None else [event]
        with patch_server_multiple(
            TEST_MODE=False,
            PROJECTS_JSON=self.projects,
            PROJECTS_MD=self.markdown,
            GOOGLE_CACHE=cache,
            run_remote_refresh=lambda **kwargs: self.fail("read-only overview refreshed remote state"),
            get_cached_google_data=lambda: (events, tasks, [], self.google_ts),
            google_available=lambda: True,
            google_sync_config_error=lambda: "",
            get_gcalendar_bin=lambda: "workbench-calendar",
            google_tasks_available=lambda: True,
            get_gdrive_bin=lambda: "workbench-drive",
            trigger_remote_refresh_async=lambda **kwargs: False,
            sync_projects_to_drive_async=lambda **kwargs: None,
            inject_local_schedules=lambda events, tasks_data: None,
            load_local_schedules=lambda: [],
            google_containers=lambda *args, **kwargs: {"calendars": [], "tasklists": []},
            read_latest_matching=lambda *args, **kwargs: None,
            load_all_attachments=lambda *args, **kwargs: [],
            load_local_skills=lambda *args, **kwargs: [],
            wechat_collection_start=lambda: "",
            onboarding_settings=lambda: {
                "tools": [], "google": {}, "google_source_category_map": {},
                "skip_delete_remote_confirm": False, "drive_upload_attachments": False,
                "drive_attachment_max_mb": 10,
            },
        ), patch.object(google_health, "snapshot", return_value={}), \
                patch.object(wechat_auto_apply, "latest_receipt", return_value=None):
            if reconcile:
                responses = []
                handler = types.SimpleNamespace(send_json=lambda status, payload: responses.append((status, payload)))
                server.WorkbenchHandler.handle_overview_reconcile(handler, {})
                self.assertEqual(responses[0][0], 200)
                return responses[0][1]
            return overview.build_overview(force_refresh=True)

    def test_overview_projects_reconciliation_without_persisting(self):
        event = {"id": "e1", "cal_id": "cal1", "summary": "远端更新",
                 "raw_start": "2031-04-04T09:00:00+08:00", "updated": "2031-04-04T00:00:00Z"}
        view = self._run(self._card(), event, reconcile=False)
        self.assertEqual(view["projects"][0]["name"], "远端更新")
        self.assertEqual(json.loads(self.projects.read_bytes())["projects"][0]["name"], "本地旧标题")
        self.assertFalse(self.markdown.exists())
        self.assertTrue(view["reconciliation_pending"])

    def test_event_updates_name_end_time_and_preserves_local_conflict(self):
        event = {
            "id": "e1", "cal_id": "cal1", "cal_name": "工作", "kind": "event",
            "summary": "远端新标题", "raw_start": "2026-12-01T09:00:00+08:00",
            "raw_end": "2026-12-01T10:30:00+08:00", "location": "会议室",
            "description": "[背景] 远端背景\n[目标] 远端目标", "status": "confirmed",
            "updated": "2026-12-01T02:00:00Z",
        }
        result = self._run(self._card(), event)
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]

        self.assertEqual(card["name"], "远端新标题")
        self.assertEqual(card["linked_source"]["end_at"], "2026-12-01T10:30:00+08:00")
        self.assertEqual(card["linked_source"]["location"], "会议室")
        self.assertEqual(card["background"], "远端背景")
        self.assertTrue(any("覆盖前的背景：本地背景" in item for item in card["completed"]))
        self.assertTrue(any("覆盖前的目标：本地目标" in item for item in card["completed"]))
        self.assertEqual(result["projects"][0]["id"], "CARD-1")

    def test_older_remote_event_does_not_overwrite_local_text(self):
        event = {
            "id": "e1", "cal_id": "cal1", "cal_name": "工作", "kind": "event",
            "summary": "不应覆盖", "raw_start": "2026-12-01T09:00:00+08:00",
            "raw_end": "", "description": "[背景] 远端背景\n[目标] 远端目标",
            "status": "confirmed", "updated": "2020-01-01T00:00:00Z",
        }
        card_in = self._card()
        card_in["linked_source"]["last_synced_at"] = time.time() - 3600.0
        self._run(card_in, event)
        card = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]

        self.assertEqual(card["name"], "本地旧标题")
        self.assertEqual(card["background"], "本地背景")
        self.assertEqual(card["goal"], "本地目标")
        self.assertTrue(any("覆盖前的背景：远端背景" in item for item in card["completed"]))
        self.assertTrue(any("覆盖前的目标：远端目标" in item for item in card["completed"]))

    def test_google_reopen_and_clear_notes_reach_the_linked_card(self):
        card = self._card(status="done", completed=["old entry"], linked_source={
            "kind": "task", "item_id": "t1", "container_id": "L1",
            "remote_completed": True, "last_synced_at": 1.0,
            "last_remote_notes": "[背景] 本地背景\n[目标] 本地目标\n[进展]\n- old entry",
        })
        view = self._run(card, None, {
            "id": "t1", "list_id": "L1", "summary": card["name"], "status": "needsAction",
            "notes": "", "updated": "2031-04-04T00:00:00Z",
        })
        updated = view["projects"][0]
        self.assertEqual(updated["status"], "in_progress")
        self.assertFalse(updated["linked_source"]["remote_completed"])
        self.assertEqual((updated["background"], updated["goal"], updated["completed"]), ("", "", []))

    def test_task_due_date_and_completed_status_projection(self):
        card = self._card(linked_source={
            "kind": "task", "item_id": "t1", "container_id": "L1",
            "source_name": "工作", "due_at": "", "last_remote_notes": "",
            "last_synced_at": 1.0,
        })
        task = {
            "id": "t1", "kind": "task", "summary": "远端任务标题",
            "list_id": "L1", "list_title": "工作", "due_date": "2026-12-05",
            "status": "completed", "updated": "2026-12-04T00:00:00Z",
            "notes": "", "completed_at": "2026-12-04T00:00:00Z",
        }
        self._run(card, None, task=task)
        saved = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]

        self.assertEqual(saved["name"], "远端任务标题")
        self.assertEqual(saved["deadline_at"], "2026-12-05")
        self.assertEqual(saved["status"], "done")
        self.assertTrue(saved["linked_source"]["remote_completed"])
        self.assertTrue(any("Google Tasks 已完成" in item for item in saved["completed"]))


class HandlerHarness(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())
        self.projects = self.root / "ACTIVE_PROJECTS.json"
        self.markdown = self.root / "ACTIVE_PROJECTS.md"

        self.stack = []
        for patcher in (
            patch_server("TEST_MODE", True),
            patch_server("PROJECTS_JSON", self.projects),
            patch_server("PROJECTS_MD", self.markdown),
            patch_server("load_local_schedules", return_value=[]),
            patch_server("sync_projects_to_drive_async", return_value=None),
            patch_server("sync_card_attachments_to_drive_async", return_value=False),
            patch_server("sync_source_back_async", return_value=False),
            patch_server("remove_cached_google_source", return_value=None),
            patch_server("get_gdrive_bin", return_value=None),
            patch_server("onboarding_settings", return_value={
                "drive_upload_attachments": False, "skip_delete_remote_confirm": False,
                "drive_attachment_max_mb": 10, "google_source_category_map": {},
            }),
        ):
            patcher.start()
            self.stack.append(patcher)
        self.addCleanup(self._stop)

    def _stop(self):
        for patcher in reversed(self.stack):
            patcher.stop()

    def _doc(self, *cards):
        _write_json(self.projects, {
            "version": "2.0",
            "categories": [{"id": "work", "name": "工作", "color": "#2563EB"}],
            "projects": list(cards),
        })

    def _handler(self):
        responses = []

        class Handler(server.WorkbenchHandler):
            def __init__(self):
                pass

            def send_json(self, status, payload):
                responses.append((status, payload))

        return Handler(), responses

    def _card(self, card_id="CARD-1", **overrides):
        card = {
            "id": card_id, "category": "work", "name": "卡片",
            "status": "in_progress", "completed": [], "next_actions": [], "blockers": [],
            "linked_source": {
                "kind": "event", "item_id": "e1", "container_id": "cal1",
                "source_name": "工作", "due_at": "", "end_at": "",
                "last_remote_notes": "", "last_synced_at": time.time(),
            },
        }
        card.update(overrides)
        return card


class ActionGraphFallbackTests(HandlerHarness):
    def test_invalid_graph_keeps_existing_nodes_and_layout_before_legacy_fallback(self):
        from action_graph import normalize_action_graph
        graph = normalize_action_graph({
            "nodes": [{"id": "draft", "text": "起草", "x": 140, "y": 88},
                      {"id": "review", "text": "审阅", "x": 425, "y": 160}],
            "edges": [{"id": "draft-review", "from": "draft", "to": "review", "style": "dashed"}],
        })
        self._doc(self._card(action_graph=graph, next_actions=["旧步骤"], blockers=["旧卡点"]))
        handler, responses = self._handler()
        for raw in (None, {}, {"nodes": []}, {"nodes": [{"text": " "}]}):
            with self.subTest(raw=raw):
                handler.handle_project_upsert({
                    "id": "CARD-1", "action_graph": raw,
                    "next_actions": [" ", "新步骤"], "blockers": ["\t", "新卡点"],
                })
                status, result = responses[-1]
                self.assertEqual(status, 200)
                self.assertEqual(result["project"]["action_graph"], graph)

    def test_upsert_recovers_legacy_steps_and_requires_explicit_clear(self):
        self._doc(self._card(next_actions=["示例步骤"], blockers=["示例卡点"]))
        handler, responses = self._handler()
        for raw in ({"nodes": [{"id": "bad"}]}, {"nodes": []}, {"nodes": [], "allow_empty_graph": "true"}):
            with self.subTest(raw=raw):
                handler.handle_project_upsert({
                    "id": "CARD-1", "action_graph": raw, "next_actions": [" "], "blockers": ["\t"],
                })
                status, result = responses[-1]
                self.assertEqual(status, 200)
                self.assertEqual(result["project"]["next_actions"], ["示例步骤"])
                self.assertEqual(result["project"]["blockers"], ["示例卡点"])
        handler.handle_project_upsert({"id": "CARD-1", "action_graph": {"nodes": []}, "allow_empty_graph": True})
        card = responses[-1][1]["project"]
        self.assertEqual((card["next_actions"], card["blockers"], card["action_graph"]["nodes"]), ([], [], []))
        self.assertNotIn("allow_empty_graph", card["action_graph"])

    def test_invalid_graph_without_existing_nodes_uses_incoming_legacy_fields(self):
        self._doc(self._card(next_actions=["旧步骤"], blockers=["旧卡点"]))
        handler, responses = self._handler()
        handler.handle_project_upsert({
            "id": "CARD-1", "action_graph": {"nodes": [{"text": " "}]},
            "next_actions": [" ", " 新步骤 "], "blockers": ["\t", " 新卡点 "],
        })
        status, result = responses[-1]
        self.assertEqual(status, 200)
        self.assertEqual(result["project"]["next_actions"], ["新步骤"])
        self.assertEqual(result["project"]["blockers"], ["新卡点"])

    def test_create_with_empty_next_actions_keeps_blocker_as_one_todo_step(self):
        self._doc()
        handler, responses = self._handler()
        handler.handle_project_upsert({
            "action": "create", "id": "CARD-NEW", "name": "新卡",
            "next_actions": [], "blockers": ["need approval"],
        })
        status, result = responses[-1]
        self.assertEqual(status, 200)
        card = result["project"]
        nodes = card["action_graph"]["nodes"]
        self.assertEqual(len(nodes), 1)
        self.assertEqual(
            (nodes[0]["text"], nodes[0]["status"], nodes[0]["blocker"]),
            ("need approval", "todo", "need approval"),
        )
        self.assertEqual(card["next_actions"], ["need approval"])
        self.assertEqual(card["blockers"], ["need approval"])
        self.assertEqual(card["action_graph"]["updated_at"], "")
        self.assertEqual(nodes[0]["updated_at"], "")

    def test_normalize_accepts_legacy_keywords_and_graph_clear_flag(self):
        from action_graph import normalize_action_graph
        graph = normalize_action_graph({"nodes": [None, {"text": " "}, {"text": 123}]},
                                       legacy_next=["示例步骤"], legacy_blockers=["示例卡点"])
        self.assertEqual(graph["nodes"][0]["text"], "示例步骤")
        self.assertEqual(graph["nodes"][0]["blocker"], "示例卡点")
        empty = normalize_action_graph({"nodes": [], "allow_empty_graph": True}, ["示例步骤"], ["示例卡点"])
        self.assertEqual(empty["nodes"], [])
        self.assertNotIn("allow_empty_graph", empty)


class ActionGraphCardInterfaceTests(unittest.TestCase):
    """Interface-level coverage for the card graph mutation/projection seam."""

    @staticmethod
    def _graph():
        return {
            "version": 1,
            "nodes": [
                {"id": "N1", "text": "已完成步骤", "owner": "agent", "status": "done",
                 "blocker": "", "x": 28, "y": 28, "w": 216},
                {"id": "N2", "text": "继续推进", "owner": "agent", "status": "todo",
                 "blocker": "等待输入", "x": 284, "y": 28, "w": 216},
            ],
            "edges": [{"id": "E1", "from": "N1", "to": "N2", "style": "arrow", "label": ""}],
        }

    def test_store_card_graph_keeps_projected_lists_consistent(self):
        from action_graph import read_card_graph, store_card_graph
        card = {"action_graph": self._graph(),
                "next_actions": ["旧步骤"], "blockers": ["旧卡点"]}
        graph = read_card_graph(card)
        store_card_graph(card, graph)
        self.assertEqual(card["next_actions"], ["继续推进"])
        self.assertEqual(card["blockers"], ["等待输入"])
        self.assertIs(card["action_graph"], graph)

    def test_edit_explicit_clear_is_not_refilled_from_legacy_lists(self):
        from action_graph import apply_card_graph_edit
        card = {"action_graph": self._graph(),
                "next_actions": ["旧步骤"], "blockers": ["旧卡点"]}
        apply_card_graph_edit(card, {"action_graph": {"nodes": []}, "allow_empty_graph": True})
        self.assertEqual(card["action_graph"]["nodes"], [])
        self.assertEqual((card["next_actions"], card["blockers"]), ([], []))
        self.assertNotIn("allow_empty_graph", card["action_graph"])

    def test_edit_unreadable_graph_prefers_existing_then_incoming_legacy(self):
        from action_graph import apply_card_graph_edit
        existing = self._graph()
        card = {"action_graph": existing, "next_actions": ["旧步骤"], "blockers": ["旧卡点"]}
        apply_card_graph_edit(card, {"action_graph": {"nodes": []},
                                     "next_actions": ["新步骤"], "blockers": ["新卡点"]})
        self.assertEqual([n["id"] for n in card["action_graph"]["nodes"]], ["N1", "N2"])
        self.assertEqual(card["next_actions"], ["继续推进"])

        card = {"next_actions": ["旧步骤"], "blockers": ["旧卡点"]}
        apply_card_graph_edit(card, {"action_graph": {"nodes": [{"text": " "}]},
                                     "next_actions": ["新步骤"], "blockers": ["新卡点"]})
        self.assertEqual([n["text"] for n in card["action_graph"]["nodes"]], ["新步骤"])
        self.assertEqual(card["blockers"], ["新卡点"])

    def test_handoff_append_projects_card_lists(self):
        from action_graph import append_handoff_to_card
        card = {"action_graph": self._graph(),
                "next_actions": ["旧步骤"], "blockers": ["旧卡点"]}
        append_handoff_to_card(card, "复核交付", "补充资料")
        texts = [n["text"] for n in card["action_graph"]["nodes"]]
        self.assertIn("复核交付", texts)
        self.assertIn("复核交付", card["next_actions"])
        self.assertIn("补充资料", card["blockers"])

    def test_scoped_patch_updates_only_selected_steps_and_never_adds_nodes(self):
        from action_graph import patch_scoped_graph
        graph = self._graph()
        result = patch_scoped_graph(graph, blocker="补充资料", next_action="复核",
                                    selected_ids=["N2"])
        self.assertTrue(result["touched"])
        self.assertEqual(result["ignored"], ["next_action"])
        self.assertEqual(result["updated_nodes"], ["N2"])
        nodes = {n["id"]: n for n in result["graph"]["nodes"]}
        self.assertEqual(set(nodes), {"N1", "N2"})
        self.assertEqual(result["graph"]["edges"],
                         [{"id": "E1", "from": "N1", "to": "N2", "style": "arrow", "label": ""}])
        self.assertEqual(nodes["N1"]["blocker"], "")
        self.assertEqual(nodes["N2"]["blocker"], "等待输入；补充资料")



class CardDeleteAndUnlinkTests(HandlerHarness):
    def test_unlink_source_keeps_remote_and_records_tombstone(self):
        self._doc(self._card())
        handler, responses = self._handler()
        with patch_server("delete_google_source") as remote_delete:
            handler.handle_project_upsert({"action": "unlink_source", "id": "CARD-1"})

        status, payload = responses[-1]
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted_id"], "CARD-1")
        remote_delete.assert_not_called()
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertEqual(doc["projects"], [])
        self.assertIn("CARD-1", doc["deleted_projects"])

    def test_remote_delete_failure_keeps_card_and_returns_502(self):
        self._doc(self._card())
        handler, responses = self._handler()
        error = "Google Calendar 删除失败，卡片和本地状态均已保留。"
        with patch_server("delete_google_source", return_value=(502, error)) as remote_delete:
            handler.handle_project_upsert({
                "action": "delete", "id": "CARD-1", "delete_google_source": True,
                "google_source": ["event", "e1", "cal1"],
            })

        status, payload = responses[-1]
        self.assertEqual(status, 502)
        self.assertTrue(payload["remote_delete_failed"])
        self.assertEqual(payload["error"], error)
        remote_delete.assert_called_once_with("event", "e1", "cal1")
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertEqual([row["id"] for row in doc["projects"]], ["CARD-1"])
        self.assertNotIn("CARD-1", doc.get("deleted_projects") or {})

    def test_force_local_only_deletes_locally_after_remote_failure(self):
        self._doc(self._card())
        handler, responses = self._handler()
        with patch_server("delete_google_source",
                          return_value=(502, "remote failed")) as remote_delete:
            handler.handle_project_upsert({
                "action": "delete", "id": "CARD-1", "delete_google_source": True,
                "google_source": ["event", "e1", "cal1"], "force_local_only": True,
            })

        status, payload = responses[-1]
        self.assertEqual(status, 200)
        self.assertEqual(payload["deleted_id"], "CARD-1")
        remote_delete.assert_called_once()
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertEqual(doc["projects"], [])
        self.assertIn("CARD-1", doc["deleted_projects"])

    def test_remote_first_delete_removes_card_after_success(self):
        self._doc(self._card())
        handler, responses = self._handler()
        with patch_server("delete_google_source", return_value=(200, "")) as remote_delete:
            handler.handle_project_upsert({
                "action": "delete", "id": "CARD-1", "delete_google_source": True,
                "google_source": ["event", "e1", "cal1"],
            })

        status, _ = responses[-1]
        self.assertEqual(status, 200)
        remote_delete.assert_called_once_with("event", "e1", "cal1")
        doc = json.loads(self.projects.read_text(encoding="utf-8"))
        self.assertEqual(doc["projects"], [])
        self.assertIn("CARD-1", doc["deleted_projects"])


class DeleteGoogleSourceTests(unittest.TestCase):
    def _delete(self, rc, out, err):
        with patch_server("TEST_MODE", False), \
                patch_server("google_sync_config_error", return_value=""), \
                patch_server("get_gcalendar_bin", return_value="workbench-calendar"), \
                patch_server("run_cmd", return_value=(rc, out, err)):
            return schedule_sources.delete_google_source("event", "e1", "cal1")

    def test_404_and_410_are_treated_as_already_deleted(self):
        for code in ("404", "410"):
            with self.subTest(code=code):
                status, error = self._delete(1, "", f"HTTP {code}: not found")
                self.assertEqual((status, error), (200, ""))

    def test_other_failures_are_502(self):
        status, error = self._delete(1, "", "HTTP 500: backend error")
        self.assertEqual(status, 502)
        self.assertIn("删除失败", error)

    def test_google_api_failed_404_is_already_deleted(self):
        status, error = self._delete(1, "", "Google API request failed (404): NOT_FOUND")
        self.assertEqual((status, error), (200, ""))

    def test_id_containing_404_is_not_treated_as_deleted(self):
        status, error = self._delete(1, "", "Google Tasks delete failed for task-404-abc: backend error")
        self.assertEqual(status, 502)
        self.assertIn("删除失败", error)

    def test_timestamp_containing_404_or_410_is_not_treated_as_deleted(self):
        for detail in (
            "update at 2026-04-10T04:10:44Z failed for item 410-2",
            "item 404-page could not be removed",
        ):
            with self.subTest(detail=detail):
                status, error = self._delete(1, "", detail)
                self.assertEqual(status, 502)
                self.assertIn("删除失败", error)

    def test_success_is_200(self):
        self.assertEqual(self._delete(0, "", ""), (200, ""))


class TaskReopenTests(HandlerHarness):
    def test_reopening_a_done_task_sets_reopen_pending(self):
        card = self._card(status="done")
        card["linked_source"].update(kind="task", item_id="t1", container_id="L1",
                                     remote_completed=True)
        self._doc(card)
        handler, responses = self._handler()
        handler.handle_project_upsert({"action": "update", "id": "CARD-1", "status": "in_progress"})

        status, payload = responses[-1]
        self.assertEqual(status, 200)
        saved = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(saved["status"], "in_progress")
        self.assertFalse(saved["linked_source"]["remote_completed"])
        self.assertTrue(saved["linked_source"]["reopen_remote_pending"])
        self.assertEqual(payload["project"]["status"], "in_progress")

    def test_normal_update_does_not_set_reopen_pending(self):
        card = self._card(status="in_progress")
        card["linked_source"].update(kind="task", item_id="t1", container_id="L1")
        self._doc(card)
        handler, _ = self._handler()
        handler.handle_project_upsert({"action": "update", "id": "CARD-1", "name": "新名字"})

        saved = json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(saved["name"], "新名字")
        self.assertNotIn("reopen_remote_pending", saved["linked_source"])


class SourceBackReopenTests(unittest.TestCase):
    class ImmediateThread:
        def __init__(self, target=None, daemon=None, **kwargs):
            self._target = target

        def start(self):
            self._target()

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(temp_directory())
        self.projects = self.root / "ACTIVE_PROJECTS.json"
        self.markdown = self.root / "ACTIVE_PROJECTS.md"

    def _card(self):
        return {
            "id": "CARD-REOPEN", "name": "恢复卡片", "status": "in_progress",
            "background": "", "goal": "", "completed": [], "blockers": [],
            "linked_source": {
                "kind": "task", "item_id": "t1", "container_id": "L1",
                "remote_completed": False, "reopen_remote_pending": True,
                "last_remote_notes": "", "last_synced_at": time.time(),
            },
        }

    def _run(self, run_cmd_side_effect):
        card = self._card()
        _write_json(self.projects, {"projects": [card]})
        with patch.object(google_sync, "TEST_MODE", False), \
                patch.object(google_sync, "PROJECTS_JSON", self.projects), \
                patch.object(google_sync, "PROJECTS_MD", self.markdown), \
                patch.object(google_sync, "PYTHON_EXE", "python"), \
                patch.object(google_sync, "GTASKS_CLI", self.root / "gtasks_cli.py"), \
                patch.object(google_sync, "google_source_available", return_value=True), \
                patch.object(google_sync, "google_tasks_available", return_value=True), \
                patch.object(google_sync, "uses_google_oauth", return_value=True), \
                patch.object(google_sync, "get_gcalendar_bin", return_value=None), \
                patch.object(google_sync, "run_cmd", side_effect=run_cmd_side_effect), \
                patch.object(google_sync, "patch_google_cache_item_update"), \
                patch.object(google_sync, "save_remote_cache_to_disk"), \
                patch.object(google_sync, "sync_projects_to_drive_async"), \
                patch.object(google_sync.threading, "Thread", self.ImmediateThread):
            started = google_sync.sync_source_back_async(card)
        return started, json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]

    def test_reopen_success_clears_reopen_remote_pending(self):
        commands = []

        def fake_run(cmd, *args, **kwargs):
            commands.append(list(cmd))
            return 0, "", ""

        started, saved = self._run(fake_run)
        self.assertTrue(started)
        self.assertTrue(any("reopen" in cmd for cmd in commands), commands)
        self.assertFalse(saved["linked_source"]["reopen_remote_pending"])

    def test_reopen_failure_keeps_reopen_remote_pending(self):
        def fake_run(cmd, *args, **kwargs):
            return (1, "", "reopen rejected") if "reopen" in cmd else (0, "", "")

        started, saved = self._run(fake_run)
        self.assertTrue(started)
        self.assertTrue(saved["linked_source"]["reopen_remote_pending"])

    def test_oauth_pending_write_survives_failure_and_reads_back_on_retry(self):
        card = self._card()
        card["linked_source"]["pending_fields"] = {"status": {"base": "completed", "value": "needsAction"}}
        _write_json(self.projects, {"projects": [card]})
        with (
            patch.multiple(google_sync, TEST_MODE=False, PROJECTS_JSON=self.projects,
                           google_source_available=lambda _: True, uses_google_oauth=lambda: True,
                           google_tasks_available=lambda: True, save_remote_cache_to_disk=lambda: None),
            patch.object(google_sync.threading, "Thread", self.ImmediateThread),
            patch.object(google_sync, "patch_google_cache_item_update"),
            patch.object(google_oauth, "call", side_effect=[
                {"id": "t1", "status": "completed", "etag": "v1"},
                TimeoutError(),
                {"id": "t1", "status": "needsAction", "etag": "v2"},
            ]) as api,
        ):
            self.assertTrue(google_sync.sync_source_back_async(card))
            disk = json.loads(self.projects.read_bytes())["projects"][0]["linked_source"]
            self.assertIn("status", disk["pending_fields"])
            self.assertTrue(disk["write_error"])
            google_sync.retry_pending_card_sources()
        disk = json.loads(self.projects.read_bytes())["projects"][0]["linked_source"]
        self.assertEqual(disk["pending_fields"], {})
        self.assertEqual(disk["write_error"], "")
        self.assertFalse(disk["remote_completed"])
        self.assertEqual([entry.args[1] for entry in api.call_args_list], ["GET", "PATCH", "GET"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
