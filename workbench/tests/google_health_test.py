#!/usr/bin/env python3
"""v0.2.5 回归：状态写入韧性 + Google 链路诊断分级。

覆盖：
1. classify_error 把 invalid_grant / 配额 / 限流 / 权限 / 代理 / 网络 分级正确
2. note / record_ok / snapshot 的渠道状态语义
3. tasks_token_status 读本地 token.json 的新鲜度
4. atomic_write_json 的退避重试、最终失败留恢复副本且不残留 .tmp
5. cleanup_stale_tmp_files 清理残留临时件与过期恢复副本
"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import google_health  # noqa: E402
import google_oauth  # noqa: E402
import storage  # noqa: E402
import workbench_runtime  # noqa: E402


class OAuthTests(unittest.TestCase):
    def test_google_patch_transmits_if_match(self):
        with patch.object(google_oauth, "available", return_value=True), \
                patch.object(google_oauth, "_request_body", return_value=b'{"id":"item"}') as transport:
            google_oauth.call("tasks", "PATCH", "/lists/list/tasks/item",
                              token="fixture", payload={"notes": "progress"}, if_match='"version"')
        request, _ = transport.call_args.args
        self.assertEqual(request.get_header("If-match"), '"version"')
        self.assertEqual(json.loads(request.data), {"notes": "progress"})

    def test_calendar_delete_uses_selected_calendar(self):
        with patch.object(google_oauth, "call", return_value={}) as call:
            google_oauth.calendar(["mutate", "delete", "event/id", "--cal", "calendar/id"])
        call.assert_called_once_with("calendar", "DELETE", "/calendars/calendar%2Fid/events/event%2Fid")

    def test_task_reopen_uses_needs_action(self):
        with (
            patch.object(google_oauth, "list_tasklists", return_value=[{"id": "list-id", "title": "Work"}], create=True),
            patch.object(google_oauth, "list_items", return_value=[{"id": "list-id", "title": "Work"}]),
            patch.object(google_oauth, "call", return_value={}) as call,
        ):
            google_oauth.tasks(["reopen", "--list", "list-id", "--task-id", "task-id"])
        call.assert_called_once_with("tasks", "PATCH", "/lists/list-id/tasks/task-id",
                                     payload={"status": "needsAction"})

    def test_bundle_token_age_warns_from_day_five(self):
        now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
        bundle = {"client_id": "fixture.apps.googleusercontent.com", "client_secret": "fixture-secret",
                  "refresh_token": "fixture-token"}
        with patch.object(google_oauth, "workbench_now", return_value=now):
            for authorized_at, age, expiring in (
                ("2026-11-26T12:00:00Z", 4.5, False),
                ("2026-11-26T00:00:00+00:00", 5.0, True),
                (None, None, False),
            ):
                with self.subTest(authorized_at=authorized_at), patch.object(
                    google_oauth, "credential", return_value=json.dumps(dict(bundle, authorized_at=authorized_at))
                ):
                    self.assertEqual(google_oauth.bundle_token_status(), {
                        "present": True, "has_client_creds": True, "has_refresh_token": True,
                        "authorized_at": authorized_at, "age_days": age, "expiring_soon": expiring,
                        "in_app_reauth": True,
                    })

    def test_begin_reuses_saved_desktop_client(self):
        client_id = "fixture.apps.googleusercontent.com"
        bundle = json.dumps({"client_id": client_id, "client_secret": "fixture-secret"})
        with patch.object(google_oauth, "TEST_MODE", False), \
                patch.object(google_oauth, "GOOGLE_ENABLED", True), \
                patch.object(google_oauth, "AUTH_GENERATION", 0), \
                patch.dict(google_oauth.PENDING, clear=True), \
                patch.object(google_oauth, "credential", return_value=bundle):
            result = google_oauth.begin({"enabled": True, "reuse_saved": True})
        self.assertIn(f"client_id={client_id}", result["url"])
        self.assertIn("prompt=consent", result["url"])
        self.assertNotIn("fixture-secret", result["url"])

    def test_successful_reauth_updates_authorization_time(self):
        client_id = "fixture.apps.googleusercontent.com"
        bundle = json.dumps({"client_id": client_id, "client_secret": "fixture-secret",
                             "refresh_token": "old-token", "authorized_at": "2026-11-24T00:00:00Z"})
        now = dt.datetime(2026, 12, 1, 8, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        with (
            patch.object(google_oauth, "TEST_MODE", False),
            patch.object(google_oauth, "GOOGLE_ENABLED", True),
            patch.object(google_oauth, "AUTH_GENERATION", 0),
            patch.dict(google_oauth.PENDING, clear=True),
            patch.dict(google_oauth.TOKENS, clear=True),
            patch.object(google_oauth, "credential", return_value=bundle),
            patch.object(google_oauth, "workbench_now", return_value=now),
            patch.object(google_oauth, "form", return_value={"refresh_token": "new-token", "access_token": "access"}),
            patch.object(google_oauth, "list_items", return_value=[{"id": "tasks"}]),
            patch.object(google_oauth, "ensure_calendar", return_value="calendar"),
            patch.object(google_oauth, "ensure_drive", return_value="drive"),
            patch.object(google_oauth, "update_settings"),
            patch.object(google_oauth, "update_google_flags"),
            patch.object(google_oauth, "save_credential") as save,
        ):
            result = google_oauth.begin({"enabled": True})
            query = parse_qs(urlsplit(result["url"]).query)
            self.assertTrue(google_oauth.finish({"state": query["state"], "code": ["fixture"]}))
        key, value = save.call_args.args
        self.assertEqual(key, "google:bundle")
        self.assertEqual(json.loads(value), {
            "client_id": client_id, "client_secret": "fixture-secret",
            "refresh_token": "new-token", "authorized_at": "2026-12-01T00:00:00+00:00",
        })

    def test_finish_records_revoked_token_for_invalid_grant(self):
        google_health.forget_all()
        self.addCleanup(google_health.forget_all)
        client_id = "fixture.apps.googleusercontent.com"
        bundle = json.dumps({"client_id": client_id, "client_secret": "fixture-secret"})
        error = HTTPError(
            "https://oauth2.googleapis.com/token", 400, "Bad Request", {},
            io.BytesIO(b'{"error":"invalid_grant","error_description":"Token has expired or revoked."}'))
        with (
            patch.object(google_oauth, "TEST_MODE", False),
            patch.object(google_oauth, "GOOGLE_ENABLED", True),
            patch.object(google_oauth, "AUTH_GENERATION", 0),
            patch.dict(google_oauth.PENDING, clear=True),
            patch.object(google_oauth, "credential", return_value=bundle),
            patch.object(google_oauth, "form", side_effect=google_oauth.GoogleHTTPError(error)),
        ):
            result = google_oauth.begin({"enabled": True})
            query = parse_qs(urlsplit(result["url"]).query)
            self.assertFalse(google_oauth.finish({"state": query["state"], "code": ["fixture"]}))
        self.assertEqual(google_health.snapshot()["channels"]["calendar"]["code"], "auth_revoked")

    def test_adapter_preserves_google_refresh_error(self):
        error = HTTPError("https://oauth2.googleapis.com/token", 400, "Bad Request", {},
                          io.BytesIO(b'{"error":"invalid_grant","error_description":"Token has expired or revoked."}'))
        with patch.object(google_oauth, "GOOGLE_ENABLED", True), \
                patch.object(google_oauth, "available", return_value=True), \
                patch.dict(google_oauth.TOKENS, clear=True), \
                patch.object(google_oauth, "credential", return_value=json.dumps({
                    "client_id": "fixture.apps.googleusercontent.com", "client_secret": "fixture-secret",
                    "refresh_token": "fixture-token",
                })), \
                patch("urllib.request.OpenerDirector.open", side_effect=error):
            code, _, detail = google_oauth.run_adapter(["workbench-calendar", "calendar", "create", "--cal", "primary"])
        self.assertEqual(code, 1)
        self.assertIn("invalid_grant", detail)
        self.assertIn("expired or revoked", detail)
        self.assertEqual(google_health.classify_error("calendar", detail)["code"], "auth_revoked")


class ClassifyTests(unittest.TestCase):
    def test_invalid_grant_is_reauth(self):
        got = google_health.classify_error("tasks", 'HTTP 400 {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}')
        self.assertEqual(got["code"], "auth_revoked")
        self.assertIn("重新授权", got["hint"])
        self.assertIn("auth login", got["action"])
        self.assertIn("Google Tasks", got["label"])

    def test_quota(self):
        got = google_health.classify_error("drive", "Error 403: Quota exceeded for quota metric 'Queries'")
        self.assertEqual(got["code"], "quota")

    def test_rate_limited(self):
        self.assertEqual(google_health.classify_error("tasks", "429 Too Many Requests")["code"], "rate_limited")

    def test_permission(self):
        got = google_health.classify_error("calendar", "403 forbidden: insufficient permission")
        self.assertEqual(got["code"], "permission")

    def test_proxy(self):
        got = google_health.classify_error("tasks", "ProxyError: connection refused 127.0.0.1:7897")
        self.assertEqual(got["code"], "proxy")

    def test_network(self):
        got = google_health.classify_error("calendar", "getaddrinfo failed to resolve")
        self.assertEqual(got["code"], "network")

    def test_unknown_keeps_detail(self):
        got = google_health.classify_error("tasks", "something odd happened")
        self.assertEqual(got["code"], "unknown")
        self.assertEqual(got["detail"], "something odd happened")


class ChannelStateTests(unittest.TestCase):
    def setUp(self):
        google_health.forget_all()

    def tearDown(self):
        google_health.forget_all()

    def test_note_failure_then_ok_clears(self):
        google_health.note("tasks", False, "invalid_grant")
        snap = google_health.snapshot()
        self.assertEqual(snap["channels"]["tasks"]["code"], "auth_revoked")
        self.assertTrue(snap["actionable"])
        google_health.note("tasks", True)
        self.assertNotIn("tasks", google_health.snapshot()["channels"])

    def test_note_without_detail_keeps_previous(self):
        google_health.note("calendar", False, "timed out")
        google_health.note("calendar", False, "")
        self.assertEqual(google_health.snapshot()["channels"]["calendar"]["code"], "network")

    def test_snapshot_shape(self):
        snap = google_health.snapshot()
        for key in ("channels", "actionable", "tasks_token", "bundle_token", "expiring_soon", "checked_at"):
            self.assertIn(key, snap)

    def test_snapshot_warns_about_token_age_until_revoked(self):
        bundle = json.dumps({"client_id": "fixture.apps.googleusercontent.com", "client_secret": "fixture-secret",
                             "refresh_token": "fixture-token", "authorized_at": "2026-11-26T00:00:00Z"})
        with patch.object(google_oauth, "credential", return_value=bundle), \
                patch.object(google_oauth, "workbench_now", return_value=dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)):
            self.assertIn("In Production", google_health.snapshot()["expiring_soon"]["hint"])
            google_health.record_error("calendar", "invalid_grant")
            snap = google_health.snapshot()
        self.assertIsNone(snap["expiring_soon"])
        self.assertEqual(snap["actionable"][0]["action"], "/api/setup/google")


class TokenStatusTests(unittest.TestCase):
    def test_missing_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = google_health.tasks_token_status(Path(tmp))
            self.assertFalse(got["present"])
            self.assertFalse(got["access_token_valid"])

    def test_valid_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = time.time()
            (Path(tmp) / "token.json").write_text(json.dumps({
                "access_token": "a",
                "refresh_token": "r",
                "expires_at": now + 3600,
                "updated_at": "2026-11-30T17:34:19+00:00",
            }), encoding="utf-8")
            got = google_health.tasks_token_status(Path(tmp))
            self.assertTrue(got["present"])
            self.assertTrue(got["has_refresh_token"])
            self.assertTrue(got["access_token_valid"])
            self.assertIsNotNone(got["age_days"])

    def test_expired_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "token.json").write_text(json.dumps({
                "access_token": "a", "expires_at": time.time() - 10,
            }), encoding="utf-8")
            got = google_health.tasks_token_status(Path(tmp))
            self.assertFalse(got["access_token_valid"])
            self.assertFalse(got["has_refresh_token"])


class AtomicWriteTests(unittest.TestCase):
    def test_success_leaves_no_temp_or_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "STATE.json"
            storage.atomic_write_json(target, {"a": 1})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1})
            leftovers = [p.name for p in Path(tmp).iterdir() if p.name != "STATE.json"]
            self.assertEqual(leftovers, [])

    def test_retries_transient_permission_error(self):
        real_replace = storage.os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("[WinError 5] 拒绝访问。")
            return real_replace(src, dst)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "STATE.json"
            with patch.object(storage.os, "replace", side_effect=flaky), \
                 patch.object(storage.time, "sleep", return_value=None):
                storage.atomic_write_json(target, {"b": 2})
            self.assertEqual(calls["n"], 3)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"b": 2})

    def test_persistent_failure_keeps_recovery_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "STATE.json"
            with patch.object(storage.os, "replace", side_effect=PermissionError("[WinError 5] 拒绝访问。")), \
                 patch.object(storage.time, "sleep", return_value=None):
                with self.assertRaises(storage.StateWriteError) as ctx:
                    storage.atomic_write_json(target, {"c": 3})
            err = ctx.exception
            self.assertEqual(err.attempts, len(storage._REPLACE_BACKOFF_SECONDS))
            self.assertIsNotNone(err.recovery_path)
            self.assertTrue(err.recovery_path.is_file())
            self.assertEqual(json.loads(err.recovery_path.read_text(encoding="utf-8")), {"c": 3})
            temps = [p.name for p in Path(tmp).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(temps, [])

    def test_load_json_survives_transient_lock(self):
        real_open = storage._open_shared_reader
        calls = {"n": 0}

        def flaky_open(path, mode="r"):
            calls["n"] += 1
            if calls["n"] == 1:
                raise PermissionError("[WinError 32] 另一个程序正在使用此文件")
            return real_open(path, mode)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "STATE.json"
            target.write_text(json.dumps({"d": 4}), encoding="utf-8")
            with patch.object(storage, "_open_shared_reader", flaky_open), \
                 patch.object(storage.time, "sleep", return_value=None):
                self.assertEqual(storage.load_json(target), {"d": 4})
        self.assertEqual(calls["n"], 2)


class FetchIntegrationTests(unittest.TestCase):
    """跑到 fetch_google_data 这一层，确认 warning 与 google_health 是同一份诊断结果。"""

    def setUp(self):
        google_health.forget_all()
        import google_sync
        self.gs = google_sync

    def tearDown(self):
        google_health.forget_all()

    def _fetch(self, run_cmd_side_effect):
        with patch.object(self.gs, "GOOGLE_ENABLED", True), \
             patch.object(self.gs, "run_cmd", side_effect=run_cmd_side_effect), \
             patch.object(self.gs, "get_gcalendar_bin", return_value=None), \
             patch.object(self.gs, "google_tasks_available", return_value=True), \
             patch.object(self.gs, "refresh_proxy_env_if_needed", return_value=None), \
             patch.object(workbench_runtime.clock(), "sleep", return_value=None):
            return self.gs.fetch_google_data(force=True)

    def test_revoked_token_yields_reauth_warning(self):
        def fake_run(cmd, *args, **kwargs):
            return 1, "", 'HTTP 400 POST https://oauth2.googleapis.com/token: {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}'

        _, _, warnings = self._fetch(fake_run)
        self.assertTrue(any(w.startswith("Google Tasks") and "授权已失效" in w for w in warnings), warnings)
        with patch.object(google_oauth, "bundle_token_status", return_value=None), \
                patch.object(google_oauth, "credential_names", return_value=()):
            snap = google_health.snapshot()
        self.assertEqual(snap["channels"]["tasks"]["code"], "auth_revoked")
        self.assertTrue(any(item["code"] == "auth_revoked" for item in snap["actionable"]))
        self.assertIn("auth login", snap["actionable"][0]["action"])

    def test_successful_read_clears_channel(self):
        google_health.note("tasks", False, "invalid_grant")
        payload = json.dumps({"buckets": {"today": []}, "counts": {}})

        def fake_run(cmd, *args, **kwargs):
            return 0, payload, ""

        _, _, warnings = self._fetch(fake_run)
        self.assertEqual(warnings, [])
        self.assertNotIn("tasks", google_health.snapshot()["channels"])


class CleanupTests(unittest.TestCase):
    def test_removes_temps_and_aged_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            fresh_tmp = state_dir / ".STATE.json.1.2.tmp"
            fresh_tmp.write_text("{}", encoding="utf-8")
            old_recovery = state_dir / "STATE.json.recovery.json"
            old_recovery.write_text("{}", encoding="utf-8")
            fresh_recovery = state_dir / "OTHER.json.recovery.json"
            fresh_recovery.write_text("{}", encoding="utf-8")
            stale = time.time() - 9 * 24 * 3600
            old_recovery.touch()
            import os
            os.utime(old_recovery, (stale, stale))
            with patch.object(config, "PROJECTS_JSON", state_dir / "STATE.json"):
                removed = config.cleanup_stale_tmp_files()
            self.assertEqual(removed, 2)
            self.assertFalse(fresh_tmp.exists())
            self.assertFalse(old_recovery.exists())
            self.assertTrue(fresh_recovery.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
