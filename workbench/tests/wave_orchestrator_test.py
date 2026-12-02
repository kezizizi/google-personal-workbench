"""Wave lifecycle and local dispatch transport contracts."""

import base64
import json
import os
import signal
import socket
import threading
import unittest
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from unittest.mock import patch

if __package__:
    from .pty_session_test import PYTHON, eventually, masked_frame
    from .workspace_temp import temp_directory
else:
    from pty_session_test import PYTHON, eventually, masked_frame
    from workspace_temp import temp_directory


class WaveTest(unittest.TestCase):
    def test_steward_reviews_artifacts_before_manual_advance(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        worker = (
            "import sys; from pathlib import Path; prompt=sys.stdin.read(); "
            "name='first' if 'first' in prompt else 'second'; "
            "Path(name + '.txt').write_text(prompt); print(name + ' outcome')"
        )
        steward = (
            "import sys; import json; prompt=json.loads(sys.stdin.read().split('\\n', 1)[1]); "
            "print('reviewed ' + ','.join(a['path'] for w in prompt['workers'] for a in w['artifacts']))"
        )
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, allow_test_processes=True)
            launch = manager.start_session

            def synthetic(agent, path, prompt, **kwargs):
                script = steward if agent == "Claude" else worker
                return launch(agent, path, prompt, **kwargs, argv=[PYTHON, "-u", "-c", script])

            with patch.object(manager, "start_session", side_effect=synthetic), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "first"}],
                    [{"agent": "Codex", "title": "second"}],
                ], steward_agent="Claude")["wave_id"]
                outcome = eventually(lambda: self.awaiting(waves, wave_id, 0))
                stage = outcome["stages"][0]
                self.assertIn("first outcome", stage["worker_results"][0]["last_summary"])
                self.assertEqual(stage["steward_result"]["last_summary"], "reviewed first.txt")
                self.assertFalse((workspace / "second.txt").exists())
                self.assertEqual(json.loads((waves.root / f"{wave_id}.json").read_text(encoding="utf-8")), outcome)
                waves.advance_wave(wave_id)
                eventually(lambda: self.awaiting(waves, wave_id, 1))
                self.assertEqual(waves.advance_wave(wave_id)["state"], "done")

    @staticmethod
    def awaiting(waves, wave_id, current_stage):
        wave = waves.get_wave(wave_id)
        return wave if wave["state"] == "awaiting_user" and wave["current_stage"] == current_stage else None

    def test_concurrent_workers_auto_advance_then_cancel(self):
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        script = """
from pathlib import Path
import sys, time
task = sys.stdin.read().splitlines()[0]
if task in {"left", "right"}:
    Path(task).touch()
    peer = Path("right" if task == "left" else "left")
    while not peer.exists():
        time.sleep(0.02)
    print("parallel " + task)
elif task == "long":
    print("running", flush=True)
    time.sleep(60)
else:
    print("handoff")
"""
        with temp_directory() as root:
            workspace = root / "workspace"
            workspace.mkdir()
            manager = SessionManager(root, idle_after=20, allow_test_processes=True)
            launch = manager.start_session
            with patch.object(manager, "start_session", side_effect=lambda *a, **kw: launch(
                *a, **kw, argv=[PYTHON, "-u", "-c", script],
            )), WaveOrchestrator(manager, root) as waves:
                wave_id = waves.create_wave(workspace, [
                    [{"agent": "Codex", "title": "left"}, {"agent": "Codex", "title": "right"}],
                    [{"agent": "Codex", "title": "long"}],
                ], steward_agent="Claude", auto_continue=True)["wave_id"]
                wave = eventually(lambda: self.started_stage(waves, wave_id, 1))
                session_id = wave["stages"][1]["worker_session_ids"][0]
                try:
                    self.assertEqual(
                        [result["last_summary"] for result in wave["stages"][0]["worker_results"]],
                        ["parallel left", "parallel right"],
                    )
                    self.assertEqual(wave["stages"][0]["steward_result"]["last_summary"], "handoff")
                finally:
                    # The restricted Windows test token denies taskkill enumeration.
                    with patch("session_manager.terminate_windows_tree",
                               side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                        self.assertEqual(waves.cancel_wave(wave_id)["state"], "cancelled")
                eventually(lambda: manager.get_session(session_id)["state"] == "interrupted")
                self.assertIsNone(waves.get_wave(wave_id)["stages"][1]["steward_session_id"])

    @staticmethod
    def started_stage(waves, wave_id, stage):
        wave = waves.get_wave(wave_id)
        return wave if wave["current_stage"] == stage and wave["stages"][stage]["worker_session_ids"] else None


class DispatchTransportTest(unittest.TestCase):
    def setUp(self):
        import server
        from session_manager import SessionManager
        from wave_orchestrator import WaveOrchestrator

        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(temp_directory())
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.projects = root / "projects.json"
        self.projects.write_text(json.dumps({"projects": [{
            "id": "P1", "name": "Transport", "workspace_dir": str(self.workspace),
            "action_graph": {"nodes": [
                {"id": "N1", "text": "Selected task", "owner": "agent"},
                {"id": "N2", "text": "Unselected task", "owner": "agent"},
            ], "edges": []},
        }]}), encoding="utf-8")
        self.manager = SessionManager(root, allow_test_processes=True)
        self.waves = stack.enter_context(WaveOrchestrator(self.manager, root))
        app = stack.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), server.WorkbenchHandler))
        app.dispatch_runtime = self.manager, self.waves
        self.port = app.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        self.headers = {"Content-Type": "application/json", "X-CSRF-Token": server.CSRF_TOKEN}
        stack.enter_context(patch.multiple(
            server, PORT=self.port, TEST_MODE=False, PROJECTS_JSON=self.projects,
            PROJECTS_MD=root / "projects.md", sync_projects_to_drive_async=lambda: None,
        ))
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(app.shutdown)
        launch = self.manager.start_session
        pty_script = """
from pathlib import Path
import os
print("ready", flush=True)
answer = input()
Path("result.txt").write_text(answer)
print(f"answer={answer}; cols={os.get_terminal_size().columns}", flush=True)
"""
        headless_script = "import sys; print(sys.stdin.read().splitlines()[0])"
        stack.enter_context(patch.object(self.manager, "start_session", side_effect=lambda *a, **kw: launch(
            *a, **kw, argv=[PYTHON, "-u", "-c", headless_script if kw["mode"] == "headless" else pty_script],
        )))

    def request(self, path, body=None, headers=None):
        with self.connection() as conn:
            conn.request("GET" if body is None else "POST", path,
                         json.dumps(body) if body is not None and headers is None else None,
                         self.headers if headers is None else headers)
            with conn.getresponse() as response:
                return response.status, json.loads(response.read())

    @contextmanager
    def connection(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def websocket(self, path, *, origin=None, status=101):
        with socket.create_connection(("127.0.0.1", self.port), timeout=6) as sock, sock.makefile("rb") as reader:
            request = (
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Origin: {origin or self.origin}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
            )
            sock.sendall(request.encode("ascii"))
            self.assertEqual(int(reader.readline().split()[1]), status)
            while reader.readline() not in (b"\r\n", b""):
                pass
            try:
                yield sock, reader
            finally:
                if status == 101:
                    sock.sendall(masked_frame(8, b"\x03\xe8"))

    @staticmethod
    def ws_event(reader, match):
        while True:
            first, size = reader.read(2)
            if size in (126, 127):
                size = int.from_bytes(reader.read(2 if size == 126 else 8), "big")
            payload = reader.read(size)
            if first == 0x81 and match(event := json.loads(payload)):
                return event

    def test_sessions_rest_and_websocket_replay_input_resize_attach(self):
        self.assertEqual(self.request("/api/sessions", {}, {"Content-Type": "application/json"})[0], 403)
        status, session = self.request("/api/sessions", {"project_id": "P1", "agent": "Codex"})
        self.assertEqual(status, 201)
        sid = session["session_id"]
        path = f"/api/sessions/{sid}"
        self.assertEqual(self.request("/api/sessions")[1]["sessions"][0]["session_id"], sid)
        self.assertEqual(self.request(path)[1]["project_id"], "P1")
        self.assertEqual(self.request(path + "/resize", {"cols": True, "rows": 24})[0], 400)
        self.assertEqual(self.request(path + "/resize", {"cols": 90, "rows": 24})[0], 200)
        self.assertEqual(self.request(path + "/continue", {"prompt": ""})[0], 400)
        self.assertEqual(self.request(path + "/input", {"data": "r"})[1]["bytes_written"], 1)
        eventually(lambda: b"ready" in self.manager.read_log_tail(sid))
        ws = f"/ws/sessions/{sid}?replay=1"
        with self.websocket(ws, origin="https://example.invalid", status=403):
            pass
        with self.websocket(ws) as (sock, reader):
            replay = self.ws_event(reader, lambda e: e["type"] == "pty_output")
            self.assertTrue(replay["replay"])
            self.assertIn(b"ready", base64.b64decode(replay["data"]))
            for obj in ({"type": "resize", "cols": 105, "rows": 25},
                        {"type": "stdin", "data": "est\r" if os.name == "nt" else "est\n"}):
                sock.sendall(masked_frame(1, json.dumps(obj).encode()))
            artifact = self.ws_event(reader, lambda e: e["type"] == "artifacts_found")
            self.assertEqual(artifact["artifacts"][0]["path"], "result.txt")
            self.ws_event(reader, lambda e: e["type"] == "state_change" and e["state"] == "done")
        self.assertIn("answer=rest; cols=105", self.request(path)[1]["last_summary"])
        attach = path + "/artifacts/attach"
        self.assertEqual(self.request(attach, {"paths": ["../projects.json"]})[0], 400)
        status, linked = self.request(attach, {"paths": ["result.txt"]})
        self.assertEqual(status, 200, linked)
        self.assertEqual(linked["added"], [str(self.workspace / "result.txt")])
        self.assertEqual(self.request(attach, {"paths": ["result.txt"]})[1]["added"], [])
        self.assertEqual(json.loads(self.projects.read_text(encoding="utf-8"))["projects"][0]["attachments"],
                         linked["added"])
        self.assertEqual(self.request(path + "/cancel", {})[1]["interrupted"], False)

    def test_wave_rest_global_websocket_and_sse_emit_live_state(self):
        with self.websocket("/ws/events") as (_, reader), self.connection() as stream:
            stream.request("GET", "/api/events/stream")
            with stream.getresponse() as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.getheader("Content-Type").startswith("text/event-stream"))
                self.assertEqual(response.readline(), b": connected\n")
                self.assertEqual(self.request("/api/waves", {
                    "project_id": "P1", "steward_agent": "Claude",
                    "stages": [[{"title": "invalid", "agent": "Codex", "node_ids": ["N1", "missing"]}]],
                })[0], 400)
                status, wave = self.request("/api/waves", {
                    "project_id": "P1", "steward_agent": "Claude",
                    "stages": [[{"title": "implement", "agent": "Codex", "node_ids": ["N1"]}]],
                })
                self.assertEqual(status, 201)
                wave_id = wave["wave_id"]
                self.assertEqual(self.ws_event(reader, lambda e: e["type"] == "wave_state_change")["wave_id"], wave_id)
                while (line := response.readline()) != b"event: wave_state_change\n":
                    self.assertTrue(line)
                self.assertEqual(json.loads(response.readline().removeprefix(b"data: "))["wave_id"], wave_id)
                self.ws_event(reader, lambda e: e["type"] == "state_change" and e["state"] == "done")
        path = f"/api/waves/{wave_id}"
        eventually(lambda: self.request(path)[1]["state"] == "awaiting_user")
        prompt = self.request(path)[1]["stages"][0]["tasks"][0]["prompt"]
        self.assertIn("Selected task", prompt)
        self.assertNotIn("Unselected task", prompt)
        self.assertEqual(self.request("/api/waves")[1]["waves"][0]["wave_id"], wave_id)
        self.assertEqual(self.request(path + "/advance", {})[1]["state"], "done")
        self.assertEqual(self.request(path + "/advance", {})[0], 409)
        self.assertEqual(self.request(path + "/cancel", {})[0], 409)
        self.assertEqual(self.request("/api/waves/missing")[0], 404)


if __name__ == "__main__":
    unittest.main()
