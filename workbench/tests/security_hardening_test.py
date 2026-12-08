"""Exercise the HTTP security boundary of the single public runtime."""

import base64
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


class SecurityHardeningTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(temp_directory()))
        self.projects = root / "projects.json"
        self.projects.write_text('{"projects":[]}', encoding="utf-8")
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
            PORT=self.port, TEST_MODE=False, PROJECTS_JSON=self.projects,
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
        cfg = self.projects.parent / "wechat.json"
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

    def test_rejects_invalid_handoff_and_card_ids(self):
        headers = self.post_headers()
        for path, field, ids, payload in (
            ("/api/handoff/save", "project_id", (r"..\evil", "a" * 65, 123), {"content": "fixture"}),
            ("/api/projects/upsert", "id", ('bad"id', "a" * 81, False), {"action": "create"}),
        ):
            for value in ids:
                with self.subTest(path=path, value=value):
                    body = json.dumps(payload | {field: value}).encode()
                    self.assertEqual(self.request("POST", path, body=body, headers=headers)[0], 400)
        self.assertFalse(self.handoff.exists())
        self.assertEqual(json.loads(self.projects.read_text(encoding="utf-8")), {"projects": []})


    def test_overview_get_is_read_only_and_reconcile_post_requires_csrf(self):
        server.atomic_write_json(self.projects, {"projects": [{"id": "CARD-1", "name": "原题",
            "linked_source": {"kind": "event", "item_id": "E-1", "container_id": "C-1"}}]})
        saved = self.projects.read_bytes()
        event = {"id": "E-1", "cal_id": "C-1", "summary": "新题",
                 "raw_start": "2031-04-04", "updated": "2031-04-04T00:00:00Z"}
        with patch_server_multiple(PROJECTS_MD=self.projects.with_suffix(".md"),
                            GOOGLE_CACHE={"calendar_fetch_status": {}}, google_available=lambda: True,
                            get_gcalendar_bin=lambda: "fixture", google_tasks_available=lambda: False,
                            get_cached_google_data=lambda: ([dict(event)], {"items": []}, [], time.time()),
                            run_remote_refresh=lambda **kwargs: self.fail("GET refreshed remote state")):
            status, _, raw = self.request("GET", "/api/overview?refresh=1")
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["reconciliation_pending"])
            self.assertEqual(json.loads(raw)["projects"][0]["name"], "新题")
            self.assertEqual(self.projects.read_bytes(), saved)
            headers = self.post_headers()
            without_csrf = {key: value for key, value in headers.items() if key.lower() != "x-csrf-token"}
            status, _, _ = self.request("POST", "/api/overview/reconcile", body="{}", headers=without_csrf)
            self.assertEqual(status, 403)
            self.assertEqual(self.projects.read_bytes(), saved)
            status, _, raw = self.request("POST", "/api/overview/reconcile", body="{}", headers=headers)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(raw)["reconciliation_pending"])
            self.assertEqual(json.loads(self.projects.read_bytes())["projects"][0]["name"], "新题")

    def test_attachment_upload_and_link_roll_back_on_card_write_error(self):
        server.atomic_write_json(self.projects, {"projects": [{"id": "CARD-1", "attachments": []}]})
        project_before = self.projects.read_bytes()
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
            ("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}, self.projects),
            ("/api/attachments/upload", {"filename": "new.txt", "content_base64": "bmV3"}, self.projects),
            ("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}, index),
            ("/api/attachments/link-local", {"files": [{"local_path": str(linked)}]}, self.projects),
        )
        headers = self.post_headers()
        for path, payload, blocked_file in scenarios:
            def fail_write(target, document):
                if target == blocked_file:
                    raise server.StateWriteError(target, 1, "fixture lock")
                real_write(target, document)

            with self.subTest(path=path, filename=payload.get("filename")), \
                    patch_server("atomic_write_json", side_effect=fail_write), \
                    patch.object(server.LOGGER, "exception"):
                status, _, raw = self.request("POST", path, body=json.dumps({"project_id": "CARD-1", **payload}), headers=headers)
                self.assertEqual(status, 503)
                error = json.loads(raw)
                self.assertFalse(error["ok"])
                self.assertTrue(error["write_state"]["rollback"]["ok"])
                self.assertTrue(all(value == "previous" for value in error["write_state"]["persisted"].values()))
                self.assertEqual(self.projects.read_bytes(), project_before)
                self.assertEqual(json.loads(index.read_bytes()), index_before)
                self.assertEqual(destination.read_bytes(), b"original")
                self.assertEqual({path.relative_to(self.uploads) for path in self.uploads.rglob("*")}, before)

    def test_attachment_writes_succeed_when_markdown_export_fails(self):
        server.atomic_write_json(self.projects, {"projects": [{"id": "CARD-1", "attachments": []}]})
        markdown = self.projects.with_suffix(".md")
        linked = self.uploads.parent / "linked.txt"
        linked.write_bytes(b"link fixture")
        uploaded = self.uploads / "CARD-1" / "fixture.txt"
        scenarios = (
            ("/api/attachments/upload", {"filename": "fixture.txt", "content_base64": "bmV3"}, uploaded),
            ("/api/attachments/link-local", {"files": [{"local_path": str(linked)}]}, linked),
        )
        headers = self.post_headers()
        real_write = server.atomic_write_text

        def fail_export(target, content):
            if target == markdown:
                raise server.StateWriteError(target, 1, "fixture lock")
            return real_write(target, content)

        with patch_server("PROJECTS_MD", markdown), \
                patch_server("atomic_write_text", side_effect=fail_export), \
                patch.object(server.LOGGER, "warning") as warn:
            for route, payload, destination in scenarios:
                with self.subTest(route=route):
                    status, _, raw = self.request(
                        "POST", route, body=json.dumps({"project_id": "CARD-1", **payload}), headers=headers)
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(raw)["ok"])
                    self.assertIn(str(destination), server.load_json(self.projects)["projects"][0]["attachments"])
                    ledger = server.load_json(self.uploads / "_index.json")["items"]
                    self.assertIn(str(destination), [row["local_path"] for row in ledger])
            self.assertEqual(warn.call_count, len(scenarios))
        self.assertEqual(uploaded.read_bytes(), b"new")

    def test_schedule_write_reports_failed_compensation(self):
        from unittest.mock import Mock
        current, previous = [{"id": "new"}], [{"id": "old"}]
        write_error = server.StateWriteError(self.projects, 1, "fixture card lock")
        rollback_error = server.StateWriteError(self.projects.with_name("schedule.json"), 1, "fixture schedule lock")
        with patch_server_multiple(render_projects_markdown=lambda doc: "", atomic_write_json=Mock(side_effect=write_error),
                            save_local_schedules=Mock(side_effect=[None, rollback_error])):
            with self.assertRaises(OSError) as caught:
                server.write_schedule_and_projects(current, previous, {"projects": []})
        details = caught.exception.write_state
        self.assertEqual(details["failed_step"], "projects")
        self.assertFalse(details["rollback"]["ok"])
        self.assertEqual(details["persisted"], {"schedules": "new", "projects": "previous", "markdown": "previous"})
        self.assertIs(caught.exception.__cause__, write_error)

    def test_mcp_write_tools_require_http_even_when_workbench_is_offline(self):
        import unittest.mock
        from urllib.error import URLError
        import workbench_mcp as mcp
        server.atomic_write_json(self.projects, {"projects": [{"id": "CARD-1", "completed": [],
            "action_graph": {"nodes": [{"id": "N1", "text": "Fixture"}]}}]})
        before = self.projects.read_bytes()
        for error in (ConnectionRefusedError(), URLError(ConnectionRefusedError())):
            opener = unittest.mock.Mock()
            opener.open.side_effect = error
            with patch.multiple(mcp, PROJECTS_JSON=self.projects, build_opener=lambda *args: opener):
                for name, args in (("patch_action_step", {"node_id": "N1", "status": "done"}),
                                   ("append_card_progress", {"progress": "fixture"})):
                    with self.subTest(name=name, error=type(error).__name__):
                        response = mcp.handle_rpc({"id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": {"project_id": "CARD-1", **args}}})
                        self.assertIn("CSRF", json.dumps(response, ensure_ascii=False))
                        self.assertEqual(self.projects.read_bytes(), before)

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
