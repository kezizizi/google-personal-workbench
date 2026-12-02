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
with patch.dict(os.environ, {"WORKBENCH_MODE": "test", "WORKBENCH_PORT": ""}):
    import server


class SecurityHardeningTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(temp_directory()))
        self.projects = root / "projects.json"
        self.projects.write_text('{"projects":[]}', encoding="utf-8")
        self.handoff = root / "handoff"
        self.uploads = root / "uploads"
        app = stack.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler))
        self.port = app.server_port
        stack.enter_context(patch.multiple(
            server, PORT=self.port, TEST_MODE=False, PROJECTS_JSON=self.projects,
            HANDOFF_DIR=self.handoff, MANUAL_UPLOADS_DIR=self.uploads,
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
        attachment = base64.b64encode(b"x" * (server.MAX_ATTACHMENT_BYTES + 1)).decode("ascii")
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

    def test_security_headers_on_json_and_static_responses(self):
        for path, expected in (("/", 200), ("/index.html", 200), ("/app.js", 200),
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
                if path == "/app.js":
                    self.assertEqual(headers.get_content_type(), "text/javascript")


if __name__ == "__main__":
    unittest.main(verbosity=2)
