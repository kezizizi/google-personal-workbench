"""Exercise a fresh source checkout without workbench settings or external CLIs."""

import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]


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
    def test_unconfigured_source_checkout(self):
        with temp_directory(prefix="workbench-default-") as tmp:
            root = Path(tmp)
            checkout = root / "checkout"
            home = root / "home"
            home.mkdir()
            shutil.copytree(ROOT / "workbench", checkout / "workbench",
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            shutil.copytree(ROOT / "scripts", checkout / "scripts",
                            ignore=shutil.ignore_patterns("__pycache__", "wechat_config.json",
                                                          "GEMINI_DAILY_BRIEF_SOP.md"))
            before = set(checkout.rglob("*"))
            env = {key: value for key, value in os.environ.items()
                   if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
            # Use an empty search directory so host-installed tools stay out of the fixture.
            env.update(HOME=str(home), USERPROFILE=str(home), PATH=str(home))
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
                        "ok": True, "mode": "production", "profile": "portable",
                        "port": port, "port_source": "auto",
                    })
                    status, body = request(port, "/api/setup")
                    self.assertEqual(status, 200, body)
                    setup = json.loads(body)
                    self.assertIs(setup["google_linked"], False)
                    self.assertIs(setup["wechat_available"], False)
                    self.assertEqual(setup["settings"]["message_source"], "manual")
                    self.assertEqual(setup["settings"]["owner_name"], "\u7528\u6237")
                    self.assertFalse(setup["settings"].get("complete", False))
                    setup_text = body.decode("utf-8")
                    for forbidden in ("\u9ad8\u6893\u51ef", "Boss", "zhaoqing"):
                        self.assertNotIn(forbidden, setup_text)
                    data_dir = home / ".personal-workbench"
                    self.assertEqual(Path(setup["data"]), data_dir)
                    self.assertTrue((data_dir / "01_state/ACTIVE_PROJECTS.json").is_file())
                    status, body = request(port, "/")
                    self.assertEqual(status, 200)
                    self.assertIn(b'id="setup-screen"', body)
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
                    for forbidden in ("\u9ad8\u6893\u51ef", "Boss"):
                        self.assertNotIn(forbidden, prompt_text)
                    self.assertEqual(set(checkout.rglob("*")), before)
                finally:
                    server.terminate()
                    server.wait(timeout=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
