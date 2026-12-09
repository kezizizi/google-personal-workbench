"""Exercise the HTTP security boundary of the single public runtime."""

import base64
import sqlite3
from contextlib import ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import unittest

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {"WORKBENCH_MODE": "test", "WORKBENCH_PORT": os.environ.get("WORKBENCH_PORT", "")}):
    import server
    import attachment_routes  # noqa: E402
    from split_patch import patch_server, patch_server_multiple  # noqa: E402
    import store_fixtures  # noqa: E402
    import store_db  # noqa: E402


class SecurityHardeningTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(temp_directory()))
        self.root = root
        stack.enter_context(store_fixtures.isolated_store(root / "store"))
        store_fixtures.seed(projects={"projects": []})
        self.handoff = root / "handoff"
        self.uploads = root / "uploads"
        # A fixture React build keeps the static assertions independent of npm run build.
        static = root / "static"
        (static / "dist" / "assets").mkdir(parents=True)
        (static / "dist" / "index.html").write_text(
            '<!doctype html><html><head><script type="module" src="/dist/assets/index-fixture.js"></script>'
            '</head><body><div id="root"></div></body></html>', encoding="utf-8")
        (static / "dist" / "assets" / "index-fixture.js").write_text("export {};", encoding="utf-8")
        app = stack.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler))
        self.port = app.server_port
        stack.enter_context(patch_server_multiple(
            PORT=self.port, TEST_MODE=False,
            HANDOFF_DIR=self.handoff, MANUAL_UPLOADS_DIR=self.uploads, STATIC_DIR=static,
            get_gdrive_bin=lambda: None,
        ))
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(app.shutdown)

    def request(self, method, path, *, body=None, headers=None):
        # A rejected POST still carries a body the server never reads. Closing
        # that connection on Windows can race the 403 response and surface as
        # WSAECONNABORTED, so retry the read on a fresh connection.
        for attempt in range(3):
            conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
            try:
                conn.request(method, path, body=body, headers=headers or {})
                response = conn.getresponse()
                return response.status, response.headers, response.read()
            except (ConnectionAbortedError, ConnectionResetError):
                if attempt == 2:
                    raise
                time.sleep(0.05)
            finally:
                conn.close()

    def token(self):
        status, headers, html = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        match = re.search(rb'<meta name="workbench-csrf" content="([A-Za-z0-9_-]{43})">', html)
        self.assertIsNotNone(match)
        return match[1].decode("ascii")

    def post_headers(self):
        return {"Content-Type": "application/json", "X-CSRF-Token": self.token()}

    def test_trusted_local_on_get_and_post(self):
        headers = self.post_headers()
        for denied in (
            {"Host": "example.invalid"},
            {"Origin": "https://example.invalid"},
            {"Origin": f"http://localhost:{self.port}"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(denied=denied):
                self.assertEqual(self.request("GET", "/", headers=denied)[0], 403)
                self.assertEqual(self.request(
                    "POST", "/api/projects/upsert", body=b"{}", headers=headers | denied,
                )[0], 403)
        origin = f"http://127.0.0.1:{self.port}"
        self.assertEqual(self.request("GET", "/api/health", headers={"Origin": origin})[0], 200)

    def test_csrf_and_json_validation(self):
        headers = self.post_headers()
        path = "/api/unregistered"
        for invalid, status in (
            ({"Content-Type": "application/json"}, 403),
            (headers | {"X-CSRF-Token": "incorrect"}, 403),
            (headers | {"Content-Type": "text/plain"}, 415),
            ({"X-CSRF-Token": headers["X-CSRF-Token"]}, 415),
        ):
            with self.subTest(status=status):
                self.assertEqual(self.request("POST", path, body=b"{}", headers=invalid)[0], status)
        for body in (b"", b"{", b"[]"):
            self.assertEqual(self.request("POST", path, body=body, headers=headers)[0], 400)
        self.assertEqual(self.request("POST", path, body=b"{}", headers=headers)[0], 404)

    def test_both_wechat_collection_routes_enforce_admission(self):
        cfg = self.root / "wechat.json"
        cfg.write_text('{"enabled":false}', encoding="utf-8")
        headers = self.post_headers()
        with patch("onboarding.wechat_config_path", return_value=cfg):
            for path in ("/api/wechat/collect", "/api/collect/wechat"):
                status, _, body = self.request("POST", path, body=b'{"mode":"days","days":1}', headers=headers)
                self.assertEqual(status, 403)
                self.assertIn(b'"wechat_collect_disabled"', body)

    def test_oversized_bodies_and_attachment(self):
        headers = self.post_headers()
        for path, limit in (
            ("/api/projects/upsert", server.MAX_JSON_BODY_BYTES),
            ("/api/setup/messages", server.MAX_SETTINGS_BODY_BYTES),
        ):
            with self.subTest(path=path):
                oversized = headers | {"Content-Length": str(limit + 1)}
                self.assertEqual(self.request("POST", path, body=b"", headers=oversized)[0], 413)
        attachment = base64.b64encode(b"x" * (attachment_routes.MAX_ATTACHMENT_BYTES + 1)).decode("ascii")
        body = json.dumps({"filename": "fixture.txt", "content_base64": attachment}).encode()
        self.assertEqual(self.request("POST", "/api/attachments/upload", body=body, headers=headers)[0], 413)
        self.assertFalse(self.uploads.exists())

    def test_handoff_save_is_removed_and_invalid_card_ids_are_rejected(self):
        headers = self.post_headers()
        handoff = json.dumps({"project_id": "CARD-1", "content": "fixture"}).encode()
        self.assertEqual(self.request("POST", "/api/handoff/save", body=handoff, headers=headers)[0], 404)
        for value in ('bad"id', "a" * 81, False):
            with self.subTest(value=value):
                body = json.dumps({"action": "create", "id": value}).encode()
                self.assertEqual(self.request("POST", "/api/projects/upsert", body=body, headers=headers)[0], 400)
        self.assertFalse(self.handoff.exists())
        self.assertEqual(store_fixtures.cards(), [])


    def test_overview_get_is_read_only_and_reconcile_post_requires_csrf(self):
        store_fixtures.seed(projects={"projects": [{"id": "CARD-1", "name": "原题",
            "linked_source": {"kind": "event", "item_id": "E-1", "container_id": "C-1"}}]})
        saved = store_fixtures.projects()
        activity = len(store_fixtures.default_store().list_activity())
        event = {"id": "E-1", "cal_id": "C-1", "summary": "新题",
                 "raw_start": "2031-04-04", "updated": "2031-04-04T00:00:00Z"}
        with patch_server_multiple(
                            GOOGLE_CACHE={"calendar_fetch_status": {}}, google_available=lambda: True,
                            get_gcalendar_bin=lambda: "fixture", google_tasks_available=lambda: False,
                            get_cached_google_data=lambda: ([dict(event)], {"items": []}, [], time.time()),
                            run_remote_refresh=lambda **kwargs: self.fail("GET refreshed remote state")):
            status, _, raw = self.request("GET", "/api/overview?refresh=1")
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["reconciliation_pending"])
            self.assertEqual(json.loads(raw)["projects"][0]["name"], "新题")
            self.assertEqual(store_fixtures.projects(), saved)
            headers = self.post_headers()
            without_csrf = {key: value for key, value in headers.items() if key.lower() != "x-csrf-token"}
            status, _, _ = self.request("POST", "/api/overview/reconcile", body="{}", headers=without_csrf)
            self.assertEqual(status, 403)
            self.assertEqual(store_fixtures.projects(), saved)
            status, _, raw = self.request("POST", "/api/overview/reconcile", body="{}", headers=headers)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(raw)["reconciliation_pending"])
            self.assertEqual(store_fixtures.cards()[0]["name"], "新题")
            self.assertGreater(len(store_fixtures.default_store().list_activity()), activity)

    def test_attachment_upload_and_link_roll_back_on_card_write_error(self):
        store_fixtures.seed(projects={"projects": [{"id": "CARD-1", "attachments": []}]})
        project_before = store_fixtures.projects()
        activity_before = store_fixtures.default_store().list_activity()
        index = self.uploads / "_index.json"
        destination = self.uploads / "CARD-1" / "fixture.txt"
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"original")
        server.atomic_write_json(index, {"items": [{"filename": "fixture.txt", "local_path": str(destination)}]})
        index_before = json.loads(index.read_bytes())
        before = {path.relative_to(self.uploads) for path in self.uploads.rglob("*")}
        linked = self.uploads.parent / "linked.txt"
        linked.write_text("fixture", encoding="utf-8")
        real_write = server.atomic_write_json

        scenarios = (
            ("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}, "database"),
            ("/api/attachments/upload", {"filename": "new.txt", "content_base64": "bmV3"}, "database"),
            ("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}, index),
            ("/api/attachments/link-local", {"files": [{"local_path": str(linked)}]}, "database"),
        )
        headers = self.post_headers()
        for path, payload, blocked_file in scenarios:
            def fail_write(target, document):
                if target == blocked_file:
                    raise server.StateWriteError(target, 1, "fixture lock")
                real_write(target, document)

            def fail_database(*_args, **_kwargs):
                raise sqlite3.OperationalError("database is locked (simulated)")

            with self.subTest(path=path, filename=payload.get("filename")), \
                    patch_server("atomic_write_json", side_effect=fail_write), \
                    patch.object(store_db.Database, "save_documents",
                                 side_effect=fail_database if blocked_file == "database" else store_db.Database.save_documents,
                                 autospec=True), \
                    patch.object(server.LOGGER, "exception"):
                status, _, raw = self.request("POST", path, body=json.dumps({"project_id": "CARD-1", **payload}), headers=headers)
                self.assertEqual(status, 503)
                error = json.loads(raw)
                self.assertFalse(error["ok"])
                self.assertTrue(error["write_state"]["rollback"]["ok"])
                self.assertTrue(all(value == "previous" for value in error["write_state"]["persisted"].values()))
                self.assertEqual(store_fixtures.projects(), project_before)
                self.assertEqual(store_fixtures.default_store().list_activity(), activity_before)
                self.assertEqual(json.loads(index.read_bytes()), index_before)
                self.assertEqual(destination.read_bytes(), b"original")
                self.assertEqual({path.relative_to(self.uploads) for path in self.uploads.rglob("*")}, before)

    def test_attachment_writes_succeed_without_any_markdown_copy(self):
        store_fixtures.seed(projects={"projects": [{"id": "CARD-1", "attachments": []}]})
        linked = self.uploads.parent / "linked.txt"
        linked.write_bytes(b"link fixture")
        headers = self.post_headers()
        for route, payload in (("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}),
                               ("/api/attachments/link-local", {"files": [{"local_path": str(linked)}]})):
            with self.subTest(route=route):
                status, _, raw = self.request(
                    "POST", route, body=json.dumps({"project_id": "CARD-1", **payload}), headers=headers)
                self.assertEqual(status, 200)
                self.assertTrue(json.loads(raw)["ok"])
        self.assertEqual(len(store_fixtures.cards()[0]["attachments"]), 2)
        self.assertEqual((self.uploads / "CARD-1" / "fixture.txt").read_bytes(), b"new")
        self.assertEqual(sorted(path.name for path in (self.root / "store").rglob("*.md")), [])

    def test_schedule_and_card_write_is_one_transaction(self):
        store = store_fixtures.default_store()
        store_fixtures.seed(projects={"projects": [{"id": "CARD-1", "name": "旧"}]},
                            schedules=[{"id": "old", "kind": "event"}], store=store)
        before = (store_fixtures.projects(), store_fixtures.schedules())
        calls = []
        real = store_db.Database.append_activity

        def fail_second(database, entry):
            calls.append(entry["id"])
            if len(calls) == 2:
                raise sqlite3.OperationalError("disk full (simulated)")
            return real(database, entry)

        with patch.object(store_db.Database, "append_activity", fail_second):
            with self.assertRaises(OSError) as caught:
                server.write_schedule_and_projects([{"id": "new", "kind": "event"}],
                                                   {"projects": [{"id": "CARD-1", "name": "新"}]})
        details = caught.exception.write_state
        self.assertEqual(details["failed_step"], "database")
        self.assertTrue(details["rollback"]["ok"])
        self.assertEqual(details["persisted"], {"database": "previous"})
        self.assertEqual((store_fixtures.projects(), store_fixtures.schedules()), before)

    def test_mcp_write_tools_require_http_even_when_workbench_is_offline(self):
        import unittest.mock
        from urllib.error import URLError
        import workbench_mcp as mcp
        store_fixtures.seed(projects={"projects": [{"id": "CARD-1", "completed": [],
            "action_graph": {"nodes": [{"id": "N1", "text": "Fixture"}]}}]})
        before = store_fixtures.projects()
        for error in (ConnectionRefusedError(), URLError(ConnectionRefusedError())):
            opener = unittest.mock.Mock()
            opener.open.side_effect = error
            with patch.multiple(mcp, build_opener=lambda *args: opener):
                for name, args in (("patch_action_step", {"node_id": "N1", "status": "done"}),
                                   ("append_card_progress", {"progress": "fixture"})):
                    with self.subTest(name=name, error=type(error).__name__):
                        response = mcp.handle_rpc({"id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": {"project_id": "CARD-1", **args}}})
                        self.assertIn("CSRF", json.dumps(response, ensure_ascii=False))
                        self.assertEqual(store_fixtures.projects(), before)

    def test_security_headers_on_json_and_static_responses(self):
        script = "/dist/assets/index-fixture.js"
        for path, expected in (("/", 200), ("/index.html", 200), (script, 200),
                               ("/api/health", 200), ("/missing", 404)):
            with self.subTest(path=path):
                status, headers, _ = self.request("GET", path)
                self.assertEqual(status, expected)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(headers["X-Frame-Options"], "DENY")
                csp = headers["Content-Security-Policy"]
                self.assertIn("script-src 'self'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
                if path == script:
                    self.assertEqual(headers.get_content_type(), "text/javascript")


if __name__ == "__main__":
    unittest.main(verbosity=2)
