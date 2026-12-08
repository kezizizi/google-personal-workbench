"""The root path serves only the React build, or a Chinese build hint when it is missing."""

from contextlib import ExitStack
from http.client import HTTPConnection
import os
from pathlib import Path
import re
import sys
import threading
import unittest
from unittest.mock import patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {"WORKBENCH_MODE": "test", "WORKBENCH_PORT": os.environ.get("WORKBENCH_PORT", "")}):
    import server
    from split_patch import patch_server_multiple  # noqa: E402

CSRF_META = re.compile(rb'<meta name="workbench-csrf" content="([A-Za-z0-9_-]{43})">')
LEGACY_FILES = ("index.html", "app.js", "styles.css", "onboarding.js", "onboarding.css",
                "icons.js", "time_zone.js", "action_canvas.js", "_icon-sheet.html")


class ReactEntryTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.static = Path(stack.enter_context(temp_directory())) / "static"
        self.static.mkdir()
        # Legacy files left next to the build (for example by an older install) must never be served.
        for name in LEGACY_FILES:
            (self.static / name).write_text("<html><head></head><body id=\"setup-screen\">legacy</body></html>",
                                            encoding="utf-8")
        app = stack.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler))
        self.port = app.server_port
        stack.enter_context(patch_server_multiple(PORT=self.port, STATIC_DIR=self.static))
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(app.shutdown)

    def get(self, path):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def build_react(self):
        dist = self.static / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text(
            '<!doctype html><html><head><script type="module" src="/dist/assets/index-abc.js"></script>'
            '</head><body><div id="root"></div></body></html>', encoding="utf-8")
        (dist / "assets" / "index-abc.js").write_text("export {};", encoding="utf-8")

    def test_missing_build_returns_chinese_hint_with_csrf(self):
        for path in ("/", "/index.html"):
            with self.subTest(path=path):
                status, headers, body = self.get(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get_content_type(), "text/html")
                self.assertEqual(headers["Cache-Control"], "no-store")
                text = body.decode("utf-8")
                self.assertIn("React 前端尚未构建", text)
                self.assertIn("npm ci", text)
                self.assertIn("npm run build", text)
                self.assertNotIn("setup-screen", text)
                self.assertNotIn("<script", text)
                # API clients still bootstrap their CSRF token from GET / on an unbuilt checkout.
                self.assertIsNotNone(CSRF_META.search(body))

    def test_legacy_files_are_never_served(self):
        for built in (False, True):
            if built:
                self.build_react()
            for name in LEGACY_FILES[1:]:
                with self.subTest(built=built, name=name):
                    self.assertEqual(self.get("/" + name)[0], 404)

    def test_react_build_is_served_at_root(self):
        self.build_react()
        for path in ("/", "/index.html"):
            with self.subTest(path=path):
                status, headers, body = self.get(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertIn(b'id="root"', body)
                self.assertNotIn(b"setup-screen", body)
                self.assertIsNotNone(CSRF_META.search(body))
        status, headers, body = self.get("/dist/assets/index-abc.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/javascript")
        self.assertEqual(body, b"export {};")
        for path in ("/missing", "/dist/missing.js", "/dist/../app.js", "/dist/%2e%2e/app.js"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0], 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
