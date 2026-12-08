"""Exercise a fresh source checkout without workbench settings or external CLIs."""

import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import unittest

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
PERSONAL_IDENTIFIER = re.compile(
    r"(?i)\b(?:wxid_[a-z0-9_-]{3,}|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})\b"
)


def request(port, path, payload=None, csrf_token=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        method = "POST" if payload is not None else "GET"
        body = json.dumps(payload) if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if csrf_token:
            headers["X-CSRF-Token"] = csrf_token
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


class DefaultProfile(unittest.TestCase):
    def test_unconfigured_checkout_without_react_build(self):
        self.check_unconfigured_checkout(react_built=False)

    def test_unconfigured_checkout_with_react_build(self):
        if not (ROOT / "workbench/static/dist/index.html").is_file():
            self.skipTest("Run npm run build to exercise the React entry point")
        self.check_unconfigured_checkout(react_built=True)

    def check_unconfigured_checkout(self, react_built):
        with temp_directory(prefix="workbench-default-") as tmp:
            root = Path(tmp)
            checkout = root / "checkout"
            home = root / "home"
            home.mkdir()
            ignored = ["__pycache__", "tests"]
            if not react_built:
                ignored.append("dist")
            shutil.copytree(ROOT / "workbench", checkout / "workbench",
                            ignore=shutil.ignore_patterns(*ignored))
            shutil.copytree(ROOT / "scripts", checkout / "scripts",
                            ignore=shutil.ignore_patterns("__pycache__", "wechat_config.json"))
            before = set(checkout.rglob("*"))
            env = {key: value for key, value in os.environ.items()
                   if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
            # Use an empty search directory so host-installed tools stay out of the fixture.
            env.update(HOME=str(home), USERPROFILE=str(home), PATH=str(home))
            # Keep acceptance fixtures away from the protected production port.
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                env["WORKBENCH_PORT"] = str(reservation.getsockname()[1])
            log = root / "server.log"
            with log.open("wb") as output, subprocess.Popen(
                [sys.executable, "workbench/server.py"], cwd=checkout,
                env=env, stdout=output, stderr=subprocess.STDOUT,
            ) as server:
                try:
                    deadline = time.monotonic() + 25
                    while True:
                        startup = log.read_bytes()
                        match = re.search(rb"running at http://127\.0\.0\.1:(\d+)/", startup)
                        if match:
                            break
                        if server.poll() is not None or time.monotonic() >= deadline:
                            self.fail(f"Server did not start: {startup!r}")
                        time.sleep(0.05)
                    port = int(match[1])
                    status, body = request(port, "/api/health")
                    self.assertEqual(status, 200, body)
                    self.assertEqual(json.loads(body), {
                        "ok": True, "mode": "production", "profile": "public",
                        "port": port, "port_source": "env",
                        "google": {"enabled": False, "available": False, "state": "disabled_by_user"},
                        "drive": {"enabled": False, "available": False, "state": "disabled_by_user"},
                    })
                    status, body = request(port, "/api/setup")
                    self.assertEqual(status, 200, body)
                    setup = json.loads(body)
                    self.assertIs(setup["google_linked"], False)
                    self.assertIs(setup["wechat_available"], False)
                    self.assertEqual(setup["settings"]["message_source"], "manual")
                    self.assertEqual(setup["settings"]["owner_name"], "")
                    self.assertFalse(setup["settings"].get("complete", False))
                    self.assertNotRegex(body.decode("utf-8"), PERSONAL_IDENTIFIER)
                    data_dir = home / ".personal-workbench"
                    self.assertEqual(Path(setup["data"]), data_dir)
                    self.assertTrue((data_dir / "01_state/ACTIVE_PROJECTS.json").is_file())
                    status, body = request(port, "/")
                    self.assertEqual(status, 200)
                    if react_built:
                        self.assertIn(b'id="root"', body)
                        self.assertNotIn(b'id="setup-screen"', body)
                        asset = re.search(rb'<script type="module"[^>]+src="(/dist/[^"]+\.js)"', body)
                        self.assertIsNotNone(asset, body)
                        asset_status, asset_body = request(port, asset[1].decode("ascii"))
                        self.assertEqual(asset_status, 200)
                        self.assertTrue(asset_body)
                    else:
                        # Without a build the root explains how to build React; there is no legacy UI.
                        hint = body.decode("utf-8")
                        self.assertIn("React 前端尚未构建", hint)
                        self.assertIn("npm ci", hint)
                        self.assertIn("npm run build", hint)
                        self.assertNotIn("setup-screen", hint)
                    csrf_match = re.search(rb'<meta name="workbench-csrf" content="([^"]+)"', body)
                    self.assertIsNotNone(csrf_match)
                    csrf = csrf_match[1].decode("ascii")
                    status, body = request(port, "/api/setup/messages",
                                           {"wechat": False, "frequency": "manual"}, csrf_token=csrf)
                    self.assertEqual(status, 200, body)
                    self.assertFalse(json.loads(body)["wechat"])
                    status, body = request(port, "/api/projects/upsert",
                                           {"action": "create", "id": "DEMO", "title": "\u793a\u4f8b\u4efb\u52a1", "category": "\u5de5\u4f5c"},
                                           csrf_token=csrf)
                    self.assertEqual(status, 200, body)
                    status, body = request(port, "/api/llm/generate-prompt",
                                           {"project_id": "DEMO", "agents": ["Claude"]},
                                           csrf_token=csrf)
                    self.assertEqual(status, 200, body)
                    prompt_text = body.decode("utf-8")
                    self.assertNotRegex(prompt_text, PERSONAL_IDENTIFIER)
                    self.assertNotIn("Boss", prompt_text)
                    self.assertEqual(set(checkout.rglob("*")), before)
                finally:
                    server.terminate()
                    server.wait(timeout=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
