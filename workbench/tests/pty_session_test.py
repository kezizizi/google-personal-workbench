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
# The requested test runner is a Windows launcher shim. A console child needs
# the interpreter itself so the launcher cannot redirect the child's PTY I/O.
PYTHON = str(Path(sys.base_prefix) / "python.exe") if os.name == "nt" else sys.executable


def eventually(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.02)
    raise AssertionError("Condition did not become true")


class ArtifactTests(unittest.TestCase):
    def test_protected_wechat_subtree_is_pruned_and_cannot_be_dispatched(self):
        from artifact_discovery import diff_workspace_artifacts, take_workspace_snapshot
        from session_manager import SessionManager

        with temp_directory() as root:
            protected = root / "02_INBOX" / "WeChat" / "restricted"
            guard = patch("config.WECHAT_PROTECTED_SUBTREES", (("restricted",),))
            guard.start()
            self.addCleanup(guard.stop)
            descendant = protected / "nested"
            descendant.mkdir(parents=True)
            (descendant / "private.txt").touch()
            (root / "public.txt").touch()
            list_children = Path.iterdir

            def iter_public(directory):
                self.assertNotEqual(directory, protected)
                return list_children(directory)

            with patch.object(Path, "iterdir", iter_public):
                self.assertEqual(list(take_workspace_snapshot(root)), ["public.txt"])
                manager = SessionManager(root, allow_test_processes=True)
                for workspace in (protected, descendant / ".." / "nested"):
                    with self.subTest(workspace=workspace):
                        for invoke in (
                            lambda: take_workspace_snapshot(workspace),
                            lambda: diff_workspace_artifacts(workspace, {}),
                            lambda: manager.start_session("Codex", workspace, argv=[PYTHON]),
                        ):
                            with self.assertRaises(ValueError):
                                invoke()

    def test_reports_new_and_modified_workspace_files(self):
        from artifact_discovery import diff_workspace_artifacts, take_workspace_snapshot

        with temp_directory() as temp:
            workspace = Path(temp)
            (workspace / "edit.txt").write_text("before")
            (workspace / "old.txt").touch()
            before = take_workspace_snapshot(workspace)
            (workspace / "edit.txt").write_text("after")
            (workspace / "new.txt").touch()
            (workspace / "old.txt").unlink()
            for name in (".git", "node_modules", "__pycache__", ".venv", ".agents"):
                (workspace / name).mkdir()
                (workspace / name / "ignored.txt").touch()
            result = diff_workspace_artifacts(workspace, before)
            self.assertEqual(
                [(item["path"], item["change"]) for item in result],
                [("edit.txt", "modified"), ("new.txt", "created")],
            )

    def test_directory_link_cannot_escape_workspace(self):
        from artifact_discovery import take_workspace_snapshot

        with temp_directory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            outside = root / "outside"
            workspace.mkdir()
            outside.mkdir()
            (outside / "private.txt").touch()
            (workspace / "local.txt").touch()
            link = workspace / "outside"
            if os.name == "nt":
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            else:
                link.symlink_to(outside, target_is_directory=True)
            self.assertEqual(list(take_workspace_snapshot(workspace)), ["local.txt"])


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


class PtyTests(unittest.TestCase):
    def test_native_pty_is_interactive_resizable_and_reports_exit(self):
        from pty_backend import PtyProcess

        script = """
import os, sys
assert sys.stdin.isatty() and sys.stdout.isatty()
print("PTY READY", flush=True)
line = input()
print("REPLY=" + line, flush=True)
print("COLS=" + str(os.get_terminal_size().columns), flush=True)
raise SystemExit(7)
"""
        with patch.dict(sys.modules, {"winpty": None}):
            proc = PtyProcess.spawn([PYTHON, "-u", "-c", script], ROOT, os.environ.copy())
        chunks = []
        reader = threading.Thread(target=lambda: chunks.extend(iter(proc.read, b"")), daemon=True)
        reader.start()
        try:
            self.assertTrue(proc.is_alive())
            eventually(lambda: b"PTY READY" in b"".join(chunks))
            proc.resize(100, 25)
            proc.write(b"example\r" if os.name == "nt" else b"example\n")
            reader.join(10)
            self.assertFalse(reader.is_alive())
            self.assertIn(b"REPLY=example", b"".join(chunks))
            self.assertIn(b"COLS=100", b"".join(chunks))
            self.assertEqual(eventually(lambda: proc.exit_code() == 7), True)
        finally:
            proc.terminate()
            reader.join(5)
            proc.close()

    @unittest.skipUnless(os.name == "nt", "optional backend is Windows-specific")
    def test_optional_winpty_fast_path(self):
        from pty_backend import PtyProcess

        child = Mock(pid=123, exitstatus=None)
        child.read.side_effect = ["世界", EOFError]
        winpty = Mock()
        winpty.PtyProcess.spawn.return_value = child
        with patch.dict(sys.modules, {"winpty": winpty}):
            proc = PtyProcess.spawn(["agent.exe"], ROOT, {}, cols=110, rows=30)
        winpty.PtyProcess.spawn.assert_called_once_with(
            ["agent.exe"], cwd=str(ROOT), env={}, dimensions=(30, 110),
        )
        self.assertEqual(proc.read(2) + proc.read(), "世界".encode())
        self.assertEqual(proc.read(), b"")
        proc.resize(90, 20)
        child.setwinsize.assert_called_once_with(20, 90)
        child.exitstatus = 0
        self.assertEqual(proc.exit_code(), 0)
        proc.close()

    @unittest.skipUnless(os.name == "nt", "taskkill is Windows-specific")
    def test_windows_termination_invokes_taskkill_for_tree(self):
        from pty_backend import PtyProcess

        child = Mock(pid=234, exitstatus=0)
        winpty = Mock()
        winpty.PtyProcess.spawn.return_value = child
        with patch.dict(sys.modules, {"winpty": winpty}), patch("pty_backend.subprocess.run") as run:
            proc = PtyProcess.spawn(["agent.exe"], ROOT, {})
            proc.terminate()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["taskkill", "/T", "/F", "/PID", "234"])


class SessionTests(unittest.TestCase):
    def setUp(self):
        from session_manager import SessionManager

        temporary = temp_directory()
        self.root = temporary.__enter__()
        self.addCleanup(temporary.__exit__, None, None, None)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.manager = SessionManager(self.root, idle_after=0.2, allow_test_processes=True)
        self.addCleanup(self.manager.shutdown)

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

    def start_http_server(self):
        from server import WorkbenchHandler, WorkbenchServer
        from wave_orchestrator import WaveOrchestrator

        httpd = WorkbenchServer(("127.0.0.1", 0), WorkbenchHandler)
        httpd.dispatch_runtime = self.manager, WaveOrchestrator(self.manager, self.root)
        for target, value in (("server.PORT", httpd.server_port), ("server.TEST_MODE", False)):
            patcher = patch(target, value)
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

    def test_websocket_disconnect_releases_handler_when_pty_stdin_stalls(self):
        writing, release, eof = threading.Event(), threading.Event(), threading.Event()

        def stalled_write(data):
            writing.set()
            release.wait(10)
            return len(data)

        def terminate():
            child.exit_code.return_value = 0
            release.set()
            eof.set()

        def read(size):
            eof.wait(10)
            return b""

        child = Mock(pid=None, write=stalled_write, terminate=terminate, read=read)
        child.exit_code.return_value = None
        with patch("session_manager.PtyProcess.spawn", return_value=child):
            session = self.manager.start_session("Example", self.workspace, argv=[PYTHON])
        httpd = self.start_http_server()
        self.addCleanup(terminate)
        with socket.create_connection(httpd.server_address, timeout=2) as client, client.makefile("rb") as wire:
            client.sendall((
                f"GET /ws/sessions/{session['session_id']} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{httpd.server_port}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
            ).encode("ascii"))
            self.assertIn(b" 101 ", wire.readline())
            while wire.readline() not in (b"\r\n", b""):
                pass
            client.sendall(masked_frame(1, b'{"type":"stdin","data":"input"}'))
            self.assertTrue(writing.wait(2))
            client.sendall(masked_frame(8, b"\x03\xe8"))
            self.assertEqual(wire.read(4), b"\x88\x02\x03\xe8")
            self.assertEqual(wire.read(1), b"")
            self.assertFalse(release.is_set())
        with closing(http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=2)) as conn:
            conn.request("GET", "/api/events/stream")
            with conn.getresponse() as stream:
                self.assertEqual(stream.status, 200)
                self.assertEqual(stream.read(len(b": connected\n\n")), b": connected\n\n")
                httpd.shutdown()
                stream.read()
                self.assertTrue(stream.isclosed())
        self.assertTrue(eof.is_set())
        self.assertEqual(self.await_state(session["session_id"], "interrupted")["exit_code"], 0)

    def test_headless_concurrency_replay_and_resume_with_receipts(self):
        script = """
import sys
from pathlib import Path
from time import sleep
prompt = sys.stdin.read()
sleep(0.35)
Path(sys.argv[1]).write_text(prompt, encoding="utf-8")
print('{"type":"thread.started","thread_id":"native-123"}')
print("\\x1b[32m[回执｜完成]\\x1b[0m")
print("- 本次进展：" + sys.argv[1])
if len(sys.argv) > 2:
    print("resumed=" + sys.argv[2])
"""
        with self.manager.subscribe_events() as events:
            first = self.manager.start_session("Codex", self.workspace, "first", mode="headless",
                argv=[PYTHON, "-u", "-c", script, "first.txt"],
                resume_argv=[PYTHON, "-u", "-c", script, "resume.txt", "{native_session_id}"])
            second = self.manager.start_session("Codex", self.workspace, "second", mode="headless",
                argv=[PYTHON, "-u", "-c", script, "second.txt"])
            first_id, second_id = first["session_id"], second["session_id"]
            self.assertNotEqual(first_id, second_id)
            first = self.await_state(first_id, "done")
            self.await_state(second_id, "done")
            self.assertEqual(first["native_session_id"], "native-123")
            self.assertEqual(first["receipts"]["1"]["progress"], "first.txt")
            self.assertNotIn("\x1b", first["last_summary"])
            self.assertEqual((self.workspace / "first.txt").read_text(), "first")
            self.assertEqual((self.workspace / "second.txt").read_text(), "second")
            offset, tail = self.manager.replay_log(first_id, 9)
            self.assertEqual(tail, self.manager.read_log_tail(first_id)[-9:])
            self.assertEqual(offset + len(tail), len(self.manager.read_log_tail(first_id)))
            self.manager.continue_session(first_id, "plan next", plan_mode=True)
            finished = self.await_state(first_id, "done")
            self.assertEqual(finished["turn_index"], 2)
            self.assertEqual(finished["receipts"]["2"]["progress"], "resume.txt")
            self.assertIn("resumed=native-123", finished["last_summary"])
            self.assertIn("wait for approval", (self.workspace / "resume.txt").read_text())
            queued = []
            while not events.empty():
                queued.append(events.get_nowait())
        self.assertEqual(
            [event["turn_index"] for event in queued if event["type"] == "receipt" and event["session_id"] == first_id],
            [1, 2],
        )
        self.assertTrue(any(event["type"] == "artifacts" and event["session_id"] == first_id for event in queued))
        persisted = self.manager.root / first_id / "meta.json"
        self.assertEqual(json.loads(persisted.read_text(encoding="utf-8")), finished)

    def test_turn_keeps_early_native_id_and_updates_partial_receipt(self):
        script = """
import time
from pathlib import Path
print("session_id: early-id")
print("[回执｜完成]")
print("- 本次进展：initial")
while not Path("finish").exists():
    time.sleep(0.02)
print("- 下一步：review")
print("x" * (150 * 1024))
"""
        session = self.manager.start_session(
            "Codex", self.workspace, mode="headless", argv=[PYTHON, "-u", "-c", script],
        )
        session_id = session["session_id"]
        try:
            partial = self.await_state(session_id, "idle")["receipts"]["1"]
            self.assertEqual(partial["progress"], "initial")
            self.assertEqual(partial["next_action"], "")
        finally:
            (self.workspace / "finish").touch()
        done = self.await_state(session_id, "done")
        self.assertEqual(done["native_session_id"], "early-id")
        self.assertEqual(done["receipts"]["1"]["next_action"], "review")
        log = self.manager.root / session_id / "pty.log"
        meta = json.loads(log.with_name("meta.json").read_text(encoding="utf-8"))
        meta.update(state="running", native_session_id=None, receipts={})
        log.with_name("meta.json").write_text(json.dumps(meta), encoding="utf-8")
        recovered = type(self.manager)(self.root).get_session(session_id)
        self.assertEqual(recovered["native_session_id"], "early-id")
        self.assertEqual(recovered["receipts"]["1"]["next_action"], "review")

    def test_live_pty_waiting_followup_and_artifact(self):
        script = """
from pathlib import Path
print("session_id: fake-terminal-id")
print("[回执｜完成]")
print("- 本次进展：ready")
print("Enter answer:")
answer = input()
Path("response.txt").write_text(answer, encoding="utf-8")
print("[回执｜完成]")
print("- 本次进展：answered")
"""
        session = self.manager.start_session(
            "Example", self.workspace, argv=[PYTHON, "-u", "-c", script],
        )
        session_id = session["session_id"]
        try:
            waiting = self.await_state(session_id, "waiting_input")
            self.assertEqual(waiting["native_session_id"], "fake-terminal-id")
            self.assertEqual(waiting["receipts"]["1"]["progress"], "ready")
            self.manager.resize(session_id, 110, 30)
            self.manager.continue_session(session_id, "answer")
            finished = self.await_state(session_id, "done")
            self.assertEqual(finished["receipts"]["2"]["progress"], "answered")
            self.assertEqual(finished["artifacts"][0]["path"], "response.txt")
            self.assertEqual((self.workspace / "response.txt").read_text(), "answer")
        finally:
            self.manager.interrupt_session(session_id)

    def test_quiet_process_is_idle_then_interrupted(self):
        session = self.manager.start_session(
            "Example", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "import time; print('ready'); time.sleep(60)"],
        )
        session_id = session["session_id"]
        try:
            self.await_state(session_id, "idle")
        finally:
            if os.name == "nt":
                # The restricted Windows test token denies taskkill's system
                # process enumeration. This child has no descendants.
                with patch("session_manager.terminate_windows_tree", side_effect=lambda pid: os.kill(pid, signal.SIGTERM)):
                    self.assertTrue(self.manager.interrupt_session(session_id))
            else:
                self.assertTrue(self.manager.interrupt_session(session_id))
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

    def test_restart_stops_saved_process_before_allowing_resume(self):
        from session_manager import SessionManager

        session = self.manager.start_session(
            "Codex", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "print('session_id: recover-id')"],
        )
        session_id = session["session_id"]
        meta = self.await_state(session_id, "done")
        options = {"start_new_session": True} if os.name != "nt" else {}
        with subprocess.Popen([PYTHON, "-c", "import time; time.sleep(60)"], **options) as child:
            try:
                meta.update(state="running", pid=child.pid)
                path = self.manager.root / session_id / "meta.json"
                path.write_text(json.dumps(meta), encoding="utf-8")
                with self.assertLogs("workbench", level="ERROR"), patch(
                    "session_manager.stop_recovered_process", side_effect=PermissionError,
                ):
                    blocked = SessionManager(self.root, allow_test_processes=True)
                with self.assertRaisesRegex(RuntimeError, "Previous dispatch process"):
                    blocked.continue_session(session_id, "too early")
                waiter = threading.Thread(target=child.wait, daemon=True)
                waiter.start()
                if os.name == "nt":
                    # The restricted test token cannot enumerate trees via taskkill.
                    with patch("pty_backend.terminate_windows_tree", side_effect=lambda pid: child.kill()) as kill:
                        recovered = SessionManager(self.root, allow_test_processes=True)
                    kill.assert_called_once_with(child.pid)
                else:
                    recovered = SessionManager(self.root, allow_test_processes=True)
                self.assertEqual(recovered.get_session(session_id)["state"], "interrupted")
                waiter.join(2)
                self.assertIsNotNone(child.returncode)
            finally:
                if child.poll() is None:
                    child.kill()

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
        self.assertEqual(finished["artifacts"][0]["path"], "artifact.txt")


if __name__ == "__main__":
    unittest.main()
