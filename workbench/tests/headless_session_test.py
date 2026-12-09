"""Dispatch session backend contracts using synthetic local processes."""

import base64
import http.client
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

if __package__:
    from .workspace_temp import temp_directory
else:
    from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ROOT = Path(__file__).resolve().parents[2]
# Launch the interpreter directly so its stdout and stdin are the test pipes.
PYTHON = str(Path(sys.base_prefix) / "python.exe") if os.name == "nt" else sys.executable


def eventually(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.02)
    raise AssertionError("Condition did not become true")


def masked_frame(opcode, payload, *, fin=True):
    mask = b"work"
    first = opcode | (0x80 if fin else 0)
    size = len(payload)
    if size < 126:
        header = bytes([first, 0x80 | size])
    elif size < 65536:
        header = bytes([first, 0xFE]) + size.to_bytes(2, "big")
    else:
        header = bytes([first, 0xFF]) + size.to_bytes(8, "big")
    return header + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))


class WebSocketTests(unittest.TestCase):
    def setUp(self):
        from ws_protocol import accept_websocket

        self.accept = accept_websocket
        self.handler = Mock(
            command="GET", request_version="HTTP/1.1",
            headers={"Host": "localhost", "Connection": "keep-alive, UpGrAdE",
                     "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
                     "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="},
        )

    def test_upgrade_preserves_buffered_frames_and_rfc_accept_key(self):
        from ws_protocol import recv_frame

        self.handler.rfile = io.BytesIO(masked_frame(1, b"buffered"))
        connection = self.accept(self.handler)
        self.handler.send_response.assert_called_once_with(101)
        self.handler.send_header.assert_any_call("Sec-WebSocket-Accept", "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        self.assertTrue(self.handler.close_connection)
        self.assertEqual(recv_frame(connection), (1, b"buffered"))

    def test_upgrade_rejects_bad_key_and_advertises_supported_version(self):
        self.handler.headers["Sec-WebSocket-Version"] = "12"
        self.assertIsNone(self.accept(self.handler))
        self.handler.send_response.assert_called_once_with(426)
        self.handler.send_header.assert_any_call("Sec-WebSocket-Version", "13")
        self.handler.headers["Sec-WebSocket-Key"] = base64.b64encode(b"too short").decode()
        self.assertIsNone(self.accept(self.handler))
        self.handler.send_error.assert_called_once_with(400, "Invalid WebSocket upgrade")

    def test_fragments_with_interleaved_ping_and_close(self):
        from ws_protocol import recv_frame

        server, client = socket.socketpair()
        with server, client:
            client.settimeout(2)
            server.settimeout(2)
            client.sendall(
                masked_frame(1, b"hello ", fin=False) + masked_frame(9, b"hi")
                + masked_frame(0, "世界".encode()) + masked_frame(8, b"\x03\xe8")
            )
            self.assertEqual(recv_frame(server), (1, "hello 世界".encode()))
            self.assertEqual(client.recv(4), b"\x8a\x02hi")
            self.assertEqual(recv_frame(server), (8, b"\x03\xe8"))
            self.assertEqual(client.recv(4), b"\x88\x02\x03\xe8")
            self.assertEqual(client.recv(1), b"")

    def test_unmasked_client_frame_gets_protocol_close(self):
        from ws_protocol import WebSocketError, recv_frame

        server, client = socket.socketpair()
        with server, client:
            client.settimeout(2)
            client.sendall(b"\x81\x00")
            with self.assertRaises(WebSocketError):
                recv_frame(server)
            self.assertEqual(client.recv(4), b"\x88\x02\x03\xea")

    def test_extended_lengths_and_json(self):
        from ws_protocol import recv_frame, send_frame, send_json

        server, client = socket.socketpair()
        with server, client:
            for length in (126, 65536):
                payload = b"x" * length
                frame = masked_frame(2, payload)
                writer = threading.Thread(target=client.sendall, args=(frame,))
                writer.start()
                self.assertEqual(recv_frame(server), (2, payload))
                writer.join(2)
                receiver = client.makefile("rb")
                with receiver:
                    writer = threading.Thread(target=send_frame, args=(server, 2, payload))
                    writer.start()
                    length_header = b"\x82\x7e\x00\x7e" if length == 126 else b"\x82\x7f\x00\x00\x00\x00\x00\x01\x00\x00"
                    self.assertEqual(receiver.read(len(length_header)), length_header)
                    self.assertEqual(receiver.read(length), payload)
                    writer.join(2)
            send_json(server, {"ok": True})
            self.assertEqual(client.recv(64), b'\x81\x0b{"ok":true}')


class SessionTests(unittest.TestCase):
    def setUp(self):
        from session_manager import SessionManager

        temporary = temp_directory()
        self.root = temporary.__enter__()
        self.addCleanup(temporary.__exit__, None, None, None)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.manager = SessionManager(self.root, allow_test_processes=True)
        self.addCleanup(self.manager.shutdown)

    def enterContext(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def await_state(self, session_id, state):
        def matching():
            session = self.manager.get_session(session_id)
            return session if session["state"] == state else None
        try:
            return eventually(matching)
        except AssertionError:
            self.fail(f"Expected {state}, got {self.manager.get_session(session_id)}"
                      f"\n{self.manager.read_log_tail(session_id)!r}")

    def test_headless_codex_resume_skips_git_repo_check(self):
        launch = subprocess.Popen

        def run_command(argv, **options):
            self.assertEqual(argv, [PYTHON, "exec", "resume", "--skip-git-repo-check", "native-123", "-"])
            self.assertEqual(Path(options["cwd"]), self.workspace)
            if os.name == "nt":
                self.assertTrue(options["creationflags"] & subprocess.CREATE_NO_WINDOW)
            return launch([PYTHON, "-c", "import sys; print('got: ' + sys.stdin.read())"], **options)

        session = self.manager.start_session(
            "Codex", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "print('session_id: native-123')"],
        )
        session_id = session["session_id"]
        self.await_state(session_id, "done")
        with patch("session_manager.subprocess.Popen", side_effect=run_command):
            self.manager.continue_session(session_id, "resume prompt")
        self.assertEqual(self.await_state(session_id, "done")["last_summary"], "got: resume prompt")

    def test_antigravity_card_chat_resumes_its_native_conversation(self):
        launch = subprocess.Popen
        sent = []

        def run_command(argv, **options):
            self.assertEqual(argv[0], PYTHON)
            self.assertIn("--dangerously-skip-permissions", argv)
            self.assertNotIn("--sandbox", argv)
            self.assertEqual(argv[argv.index("--input-format") + 1], "stream-json")
            self.assertEqual(argv[argv.index("--output-format") + 1], "stream-json")
            if sent:
                self.assertEqual(argv[argv.index("--conversation") + 1], "agy-native")
            sent.append(argv)
            script = r"""import json, sys
message = json.loads(sys.stdin.buffer.readline())
assert message['event'] == 'user'
text = message['message']['content'][0]['text'].split('\n\n')[-1]
print(json.dumps({'event': 'init', 'conversation_id': 'agy-native'}))
print(json.dumps({'event': 'step_update', 'step_update': {
    'step_type': 'thinking', 'text_delta': 'private reasoning'}}))
print(json.dumps({'event': 'step_update', 'step_update': {
    'step_type': 'agent_response', 'text_delta': 'checking the '}}))
print(json.dumps({'event': 'step_update', 'step_update': {
    'step_type': 'agent_response', 'text_delta': 'selected assistant'}}))
if text == 'timeout':
    result = {'status': 'SUCCESS', 'response': '', 'finished_reason': 'print_timeout'}
else:
    print(json.dumps({'event': 'step_update', 'step_update': {
        'step_type': 'agent_response', 'text_delta': text}}))
    result = {'status': 'SUCCESS', 'response': text}
print(json.dumps({'event': 'result', 'result': result}))
"""
            return launch([PYTHON, "-c", script], **options)

        with patch("session_manager.subprocess.Popen", side_effect=run_command):
            session = self.manager.start_session(
                "Antigravity", self.workspace, mode="headless", argv=[PYTHON],
                conversation=True, prompt="remember this",
            )
            session_id = session["session_id"]
            self.assertEqual(self.await_state(session_id, "done")["native_session_id"], "agy-native")
            self.manager.continue_session(session_id, "follow-up")
            self.await_state(session_id, "done")
            self.assertEqual(
                [turn["reply"] for turn in self.manager.get_conversation(session_id)],
                ["remember this", "follow-up"],
            )
            self.assertEqual(
                self.manager.get_conversation(session_id)[-1]["updates"],
                ["checking the selected assistant"],
            )
            self.manager.continue_session(session_id, "timeout")
            self.assertIn("超时", self.await_state(session_id, "failed")["error"])

    def test_antigravity_plan_first_launch_keeps_the_read_only_gate(self):
        launch = subprocess.Popen
        seen = []

        def run_command(argv, **options):
            seen.append(argv)
            script = ("import json\n"
                      "import sys\n"
                      "sys.stdin.read()\n"
                      "print(json.dumps({'event': 'init', 'conversation_id': 'agy-plan'}))\n"
                      "print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'planned'}}))\n")
            return launch([PYTHON, "-c", script], **options)

        with patch("session_manager.subprocess.Popen", side_effect=run_command):
            session = self.manager.start_session(
                "Antigravity", self.workspace, mode="headless", argv=[PYTHON],
                conversation=True, prompt="plan this", plan_mode=True,
            )
            self.assertEqual(self.await_state(session["session_id"], "done")["last_summary"], "planned")
        argv = seen[0]
        self.assertIn("--dangerously-skip-permissions", argv)
        self.assertEqual("plan", argv[argv.index("--mode") + 1])
        self.assertIn("--sandbox", argv)

    def start_http_server(self):
        from server import WorkbenchHandler, WorkbenchServer
        from split_patch import patch_server

        httpd = WorkbenchServer(("127.0.0.1", 0), WorkbenchHandler)
        httpd.dispatch_runtime = self.manager
        for name, value in (("PORT", httpd.server_port), ("TEST_MODE", False)):
            patcher = patch_server(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            httpd.shutdown()
            httpd.server_close()
            thread.join(2)

        self.addCleanup(cleanup)
        return httpd

    def test_removed_http_routes_and_pty_mode(self):
        from server import CSRF_TOKEN

        httpd = self.start_http_server()
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
        self.addCleanup(conn.close)
        headers = {"X-CSRF-Token": CSRF_TOKEN, "Content-Type": "application/json"}
        for method, path in (
            ("GET", "/api/waves"),
            ("POST", "/api/waves"),
            ("POST", "/api/dispatch/log"),
            ("POST", "/api/sessions/old/input"),
            ("POST", "/api/sessions/old/resize"),
            ("POST", "/api/sessions/old/artifacts/attach"),
            ("GET", "/ws/sessions/old"),
        ):
            with self.subTest(method=method, path=path):
                conn.request(method, path, "{}" if method == "POST" else None, headers)
                with conn.getresponse() as response:
                    self.assertEqual(response.status, 404)
                    response.read()
        conn.request("POST", "/api/sessions", json.dumps({
            "agent": "Codex", "workspace_dir": str(self.workspace), "mode": "pty",
        }), headers)
        with conn.getresponse() as response:
            self.assertEqual(response.status, 400)
            self.assertIn("Only headless sessions are supported", json.loads(response.read())["error"])
        self.assertFalse(self.manager.list_sessions())

    def test_post_session_rejects_protected_wechat_subtree(self):
        from server import CSRF_TOKEN

        httpd = self.start_http_server()
        protected = self.workspace / "02_inbox" / "wechat" / "restricted"
        guard = patch("config.WECHAT_PROTECTED_SUBTREES", (("restricted",),))
        guard.start()
        self.addCleanup(guard.stop)
        protected.mkdir(parents=True)
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=2)
        self.addCleanup(conn.close)
        with patch.object(self.manager, "start_session", return_value={}) as launch:
            conn.request("POST", "/api/sessions", json.dumps({
                "agent": "Codex", "workspace_dir": str(protected),
            }), {"X-CSRF-Token": CSRF_TOKEN, "Content-Type": "application/json"})
            self.assertEqual(conn.getresponse().status, 400)
            launch.assert_not_called()

    def test_dispatch_history_preserves_generated_and_sent_text_with_outcome(self):
        from dispatch_history import dispatch_records

        record = {"generated_prompt": "original preview", "submitted_prompt": "edited request",
                  "brief": {"goal": "Inspect fixture"}, "recommended_agents": ["Codex"],
                  "agents": ["Codex"], "validation": {"task_wording": "accepted"}, "selected_node_ids": ["N1"]}
        session = self.manager.start_session(
            "Codex", self.workspace, record["submitted_prompt"], project_id="FIXTURE",
            argv=[PYTHON, "-c", "import sys; print(sys.stdin.read()); print('Recorded finding')"],
            node_ids=["N1"], dispatch_record=record,
        )
        self.await_state(session["session_id"], "done")
        (saved,) = dispatch_records("FIXTURE", self.manager)
        self.assertEqual(saved["generated_prompt"], "original preview")
        self.assertEqual(saved["final_prompt"], "edited request")
        self.assertTrue(saved["user_edited"])
        self.assertEqual(saved["brief"], record["brief"])
        self.assertEqual(saved["recommended_agents"], ["Codex"])
        self.assertIn("Recorded finding", saved["outcome"]["last_summary"])


    def test_headless_settles_without_publishing_receipts_or_scanning_artifacts(self):
        script = """
import sys, time
from pathlib import Path
print("Enter answer:", flush=True)
while not Path(sys.argv[1]).exists():
    time.sleep(0.02)
Path("out.txt").write_text("done")
print("[回执｜卡片ID：P1｜Agent：Example]")
print("- 本次进展：fixture output")
print("finished")
"""
        release = self.root / "release"
        session = self.manager.start_session(
            "Example", self.workspace, argv=[PYTHON, "-u", "-c", script, str(release)],
        )
        session_id = session["session_id"]
        eventually(lambda: b"Enter answer:" in self.manager.read_log_tail(session_id))
        self.assertEqual(self.manager.get_session(session_id)["state"], "running")
        self.assertIsNone(self.manager.get_settled_outcome(session_id))
        release.touch()
        self.await_state(session_id, "done")
        outcome = self.manager.get_settled_outcome(session_id)
        self.assertEqual(outcome["session_id"], session_id)
        self.assertEqual(outcome["state"], "done")
        self.assertEqual(outcome["workspace_dir"], str(self.workspace))
        self.assertEqual(outcome["source_workspace_dir"], str(self.workspace))
        self.assertIsNone(outcome["worktree_dir"])
        self.assertEqual(outcome["merge_status"], "not_isolated")
        self.assertEqual(outcome["artifacts"], [])
        self.assertNotIn("artifacts", self.manager.get_session(session_id))
        self.assertNotIn("receipts", self.manager.get_session(session_id))
        self.assertTrue((self.workspace / "out.txt").is_file())

    def test_settled_outcome_derives_worktree_merge_status(self):
        from session_manager import settled_outcome

        snapshot = {
            "session_id": "s1", "agent": "Codex", "state": "done", "last_summary": "",
            "receipts": {}, "error": "", "workspace_dir": str(self.workspace),
            "isolate_worktree": True, "artifacts": [],
        }
        self.assertEqual(settled_outcome(snapshot)["merge_status"], "no_changes")
        artifact = {"path": "a.txt", "change": "created", "size": 1, "mtime_ns": 0}
        pending = settled_outcome({**snapshot, "artifacts": [artifact]})
        self.assertEqual(pending["merge_status"], "pending_merge")
        self.assertEqual(pending["worktree_dir"], str(self.workspace))
        self.assertEqual(pending["artifacts"][0]["absolute_path"],
                         str(self.workspace / "a.txt"))
        self.assertEqual(
            settled_outcome({**snapshot, "isolate_worktree": False})["merge_status"],
            "not_isolated",
        )
        self.assertIsNone(settled_outcome({**snapshot, "state": "idle"}))
        self.assertIsNone(settled_outcome({**snapshot, "state": "running"}))

    def test_unstarted_outcome_reports_launch_failure(self):
        outcome = self.manager.unstarted_outcome("Codex", str(self.workspace), "boom")
        self.assertIsNone(outcome["session_id"])
        self.assertEqual(outcome["state"], "failed")
        self.assertEqual(outcome["artifacts"], [])
        self.assertEqual(outcome["merge_status"], "not_started")
        self.assertIn("boom", outcome["error"])


    def test_quiet_headless_process_stays_running_then_interrupted(self):
        session = self.manager.start_session(
            "Example", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "import time; print('ready'); time.sleep(60)"],
        )
        session_id = session["session_id"]
        meta_path = self.manager.root / session_id / "meta.json"
        before = meta_path.stat().st_mtime_ns
        time.sleep(0.4)
        self.assertEqual(meta_path.stat().st_mtime_ns, before)
        self.assertEqual(self.manager.get_session(session_id)["state"], "running")
        try:
            if os.name == "nt":
                # The restricted Windows test token denies taskkill's system
                # process enumeration. This child has no descendants.
                with patch("session_manager.terminate_windows_tree", side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                    self.assertTrue(self.manager.interrupt_session(session_id))
            else:
                self.assertTrue(self.manager.interrupt_session(session_id))
        finally:
            self.await_state(session_id, "interrupted")
        self.assertFalse(self.manager.interrupt_session(session_id))


    def test_nonzero_exit_and_restart_recovery(self):
        from session_manager import SessionManager

        session = self.manager.start_session(
            "Example", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "print('session_id: stale-id'); raise SystemExit(3)"],
        )
        session_id = session["session_id"]
        failed = self.await_state(session_id, "failed")
        self.assertEqual(failed["exit_code"], 3)
        path = self.manager.root / session_id / "meta.json"
        failed.update(state="running", finished_at=None, exit_code=None)
        path.write_text(json.dumps(failed), encoding="utf-8")
        recovered = SessionManager(self.root)
        self.assertEqual(recovered.get_session(session_id)["state"], "interrupted")
        self.assertEqual(recovered.get_session(session_id)["native_session_id"], "stale-id")
        self.assertIn(b"stale-id", recovered.read_log_tail(session_id))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["state"], "interrupted")

    def test_recovery_observe_failure_forces_interrupted_on_disk(self):
        from session_manager import SessionManager

        session = self.manager.start_session(
            "Codex", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "print('recover me')"],
        )
        session_id = session["session_id"]
        meta = self.await_state(session_id, "done")
        meta.update(state="running", pid=None, process_identity=None)
        path = self.manager.root / session_id / "meta.json"
        path.write_text(json.dumps(meta), encoding="utf-8")
        with patch.object(SessionManager, "_observe", side_effect=RuntimeError("observe boom")):
            recovered = SessionManager(self.root, allow_test_processes=True)
        saved = recovered.get_session(session_id)
        self.assertEqual(saved["state"], "interrupted")
        self.assertIsNone(saved["pid"])
        self.assertIn("observe boom", saved["error"])
        self.assertIn("recovery", saved["error"].lower())
        persisted = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["state"], "interrupted")
        self.assertIsNone(persisted["pid"])

    def test_restart_recovery_failure_does_not_stay_running(self):
        from session_manager import SessionManager

        session = self.manager.start_session(
            "Codex", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "print('session_id: recover-id')"],
        )
        session_id = session["session_id"]
        meta = self.await_state(session_id, "done")
        options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                   else {"start_new_session": True})
        with subprocess.Popen([PYTHON, "-c", "import time; time.sleep(60)"], **options) as child:
            try:
                meta.update(state="running", pid=child.pid, process_identity=None)
                path = self.manager.root / session_id / "meta.json"
                path.write_text(json.dumps(meta), encoding="utf-8")
                with self.assertLogs("workbench", level="ERROR"), patch(
                    "session_manager.stop_recovered_process", side_effect=PermissionError,
                ):
                    recovered = SessionManager(self.root, allow_test_processes=True)
                blocked = recovered.get_session(session_id)
                self.assertEqual(blocked["state"], "interrupted")
                self.assertIsNone(blocked["pid"])
                self.assertIsNone(blocked["process_identity"])
                self.assertIn("manual", blocked["error"].lower())
                self.assertIsNone(child.poll())
            finally:
                if child.poll() is None:
                    child.kill()

    def test_recovered_process_without_identity_is_not_killed(self):
        from session_process_identity import stop_recovered_process

        with patch("session_process_identity.terminate_windows_tree") as kill:
            with self.assertRaisesRegex(ValueError, "manual"):
                stop_recovered_process(43210, None)
        kill.assert_not_called()

    def test_posix_recovered_process_refuses_unverifiable_current_identity(self):
        import session_process_identity

        with patch.object(session_process_identity.os, "name", "posix"), \
                patch.object(session_process_identity, "process_identity", return_value=None), \
                patch.object(session_process_identity.os, "killpg", create=True) as killpg:
            with self.assertRaisesRegex(ValueError, "(?i)manual"):
                session_process_identity.stop_recovered_process(43211, "saved-identity")
        killpg.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "git is required for an isolated worktree")
    def test_detached_worktree_is_session_specific(self):
        def git(*args):
            return subprocess.run(["git", "-C", str(self.workspace), *args], check=True, capture_output=True)

        git("init")
        git("-c", "user.name=Session Test", "-c", "user.email=session@example.invalid",
            "commit", "--allow-empty", "-m", "initial")
        session = self.manager.start_session(
            "Example", self.workspace, mode="headless", isolate_worktree=True,
            argv=[PYTHON, "-u", "-c", "from pathlib import Path; Path('artifact.txt').touch()"],
        )
        session_id = session["session_id"]
        finished = self.await_state(session_id, "done")
        target = self.workspace / ".agents" / "worktrees" / f"wb-{session_id}"
        self.assertEqual(Path(finished["workspace_dir"]), target)
        self.assertTrue((target / "artifact.txt").is_file())
        self.assertFalse((self.workspace / "artifact.txt").exists())
        self.assertNotIn("artifacts", finished)


if __name__ == "__main__":
    unittest.main()
