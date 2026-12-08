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

    @unittest.skipUnless(os.name == "nt", "ConPTY cleanup is Windows-specific")
    def test_close_kills_live_tree_and_closes_pseudoconsole(self):
        from pty_backend import PtyProcess

        backend = Mock(pid=321)
        backend.exit_code.return_value = None
        backend.close_console = Mock()
        backend.close = Mock()
        with patch("pty_backend.terminate_windows_tree") as kill:
            PtyProcess(backend).close()
        kill.assert_called_once_with(321)
        backend.close_console.assert_called_once_with()
        backend.close.assert_called_once_with()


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
        from wave_orchestrator import WaveOrchestrator

        httpd = WorkbenchServer(("127.0.0.1", 0), WorkbenchHandler)
        httpd.dispatch_runtime = self.manager, WaveOrchestrator(self.manager, self.root)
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

    def test_headless_finish_keeps_native_id_and_final_receipt(self):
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
            time.sleep(0.3)
            running = self.manager.get_session(session_id)
            self.assertEqual(running["state"], "running")
            self.assertEqual(running["receipts"], {})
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

    def test_settled_outcome_waits_for_terminal_state_and_normalizes_artifacts(self):
        script = """
import sys, time
from pathlib import Path
print("Enter answer:", flush=True)
while not Path(sys.argv[1]).exists():
    time.sleep(0.02)
Path("out.txt").write_text("done")
print("finished")
"""
        release = self.root / "release"
        session = self.manager.start_session(
            "Example", self.workspace, argv=[PYTHON, "-u", "-c", script, str(release)],
        )
        session_id = session["session_id"]
        self.await_state(session_id, "waiting_input")
        # An advisory input-waiting snapshot is not a settled outcome.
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
        self.assertEqual([item["path"] for item in outcome["artifacts"]], ["out.txt"])
        self.assertEqual(outcome["artifacts"][0]["absolute_path"],
                         str(self.workspace / "out.txt"))
        # The stored snapshot stays raw; provenance lives only in the outcome.
        self.assertNotIn("absolute_path",
                         self.manager.get_session(session_id)["artifacts"][0])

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

    def test_quiet_headless_process_stays_running_then_interrupted(self):
        session = self.manager.start_session(
            "Example", self.workspace, mode="headless",
            argv=[PYTHON, "-u", "-c", "import time; print('ready'); time.sleep(60)"],
        )
        session_id = session["session_id"]
        meta_path = self.manager.root / session_id / "meta.json"
        before = meta_path.stat().st_mtime_ns
        from artifact_discovery import diff_workspace_artifacts as discover_artifacts
        with patch("session_manager.diff_workspace_artifacts", wraps=discover_artifacts) as discover:
            time.sleep(0.4)
            discover.assert_not_called()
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

    def test_session_receipt_reconciles_once_to_action_card(self):
        import dispatch_adapters

        projects = self.root / "projects.json"
        projects.write_text(json.dumps({"projects": [{
            "id": "P-RECEIPT", "name": "Receipt", "status": "in_progress",
            "action_graph": {"nodes": [{"id": "N1", "text": "Check", "status": "todo"}], "edges": []},
        }]}), encoding="utf-8")
        script = "print('[回执｜完成]'); print('- 本次进展：完成核查'); print('done')"
        with patch.multiple(
            dispatch_adapters, PROJECTS_JSON=projects,
            PROJECTS_MD=self.root / "projects.md",
            _RECEIPT_LEDGER_PATH=self.root / "receipt-ledger.json",
        ), patch.object(dispatch_adapters, "sync_projects_to_drive_async") as sync:
            session = self.manager.start_session(
                "Codex", self.workspace, mode="headless", argv=[PYTHON, "-u", "-c", script],
                project_id="P-RECEIPT", node_ids=["N1"],
            )
            self.await_state(session["session_id"], "done")
        card = json.loads(projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(card["status"], "needs_verification")
        self.assertEqual(sum("完成核查" in line for line in card["completed"]), 1)
        done = self.manager.get_session(session["session_id"])
        self.assertEqual(done["receipt_reconciliations"]["1"]["status"], "applied")
        sync.assert_called_once_with()

    def test_session_receipt_survives_interrupted_publication_once(self):
        import dispatch_adapters

        projects = self.root / "projects.json"
        ledger_path = self.root / "receipt-ledger.json"
        projects.write_text(json.dumps({"projects": [{
            "id": "P-CRASH", "name": "Receipt", "status": "in_progress",
        }]}), encoding="utf-8")
        receipt = {"progress": "完成核查", "next_action": "", "blocker": "", "output_body": ""}
        script = "print('[回执｜完成]'); print('- 本次进展：完成核查'); print('done')"
        real_write = dispatch_adapters.atomic_write_json
        ledger_writes = []

        def interrupted_ledger_write(path, data):
            if Path(path) == ledger_path:
                ledger_writes.append(dict(data))
                if len(ledger_writes) == 2:  # finalize after the card write
                    raise OSError("ledger finalize interrupted")
            return real_write(path, data)

        with patch.multiple(
            dispatch_adapters, PROJECTS_JSON=projects,
            PROJECTS_MD=self.root / "projects.md",
            _RECEIPT_LEDGER_PATH=ledger_path,
        ), patch.object(dispatch_adapters, "sync_projects_to_drive_async"), \
                patch.object(dispatch_adapters, "atomic_write_json", side_effect=interrupted_ledger_write):
            session = self.manager.start_session(
                "Codex", self.workspace, mode="headless", argv=[PYTHON, "-u", "-c", script],
                project_id="P-CRASH", node_ids=["N1"],
            )
            self.await_state(session["session_id"], "done")

        card = json.loads(projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(sum("完成核查" in line for line in card["completed"]), 1)
        done = self.manager.get_session(session["session_id"])
        # The card committed before the interruption, so the session must not
        # report the reconciliation as failed.
        self.assertEqual(done["receipt_reconciliations"]["1"]["status"], "applied")
        stranded = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(stranded["entries"], {})
        self.assertEqual(len(stranded["pending"]), 1)

        # A restart replays the same session turn: the stranded claim recovers
        # and the receipt is not applied a second time.
        with patch.multiple(
            dispatch_adapters, PROJECTS_JSON=projects,
            PROJECTS_MD=self.root / "projects.md",
            _RECEIPT_LEDGER_PATH=ledger_path,
        ):
            replay = dispatch_adapters.reconcile_dispatch_receipt(
                "P-CRASH", receipt, session_id=session["session_id"], turn_index=1, actor="Codex",
            )
        self.assertEqual(replay["status"], "skipped")
        self.assertIn("already", replay["reason"])
        recovered = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual(len(recovered["entries"]), 1)
        self.assertEqual(recovered["pending"], {})
        replay_card = json.loads(projects.read_text(encoding="utf-8"))["projects"][0]
        self.assertEqual(sum("完成核查" in line for line in replay_card["completed"]), 1)

    def test_failed_receipt_reconciliation_is_retried_after_restart(self):
        import session_manager

        applied = {"status": "applied", "reason": "", "ignored": [], "updated_nodes": []}
        script = "print('[回执｜完成]'); print('- 本次进展：完成核查')"
        with patch.object(session_manager, "reconcile_dispatch_receipt", return_value=applied):
            session = self.manager.start_session(
                "Codex", self.workspace, mode="headless", argv=[PYTHON, "-u", "-c", script],
                project_id="P-RETRY", node_ids=[],
            )
            self.await_state(session["session_id"], "done")
        record = self.manager._find(session["session_id"])
        with record.lock:
            record.meta["receipt_reconciliations"]["1"] = {
                "status": "failed", "reason": "card busy", "ignored": [], "updated_nodes": [],
            }

        retried = []

        def reconcile(project_id, receipt, **kwargs):
            retried.append((project_id, receipt.get("progress")))
            return dict(applied)

        with patch.object(session_manager, "reconcile_dispatch_receipt", side_effect=reconcile):
            self.manager._observe(record, artifacts=False)
        # The parsed receipt was already persisted, but the failed reconciliation
        # is retried rather than staying failed forever.
        self.assertEqual(retried, [("P-RETRY", "完成核查")])
        self.assertEqual(record.meta["receipt_reconciliations"]["1"]["status"], "applied")

    def test_reader_stop_failure_preserves_orphan_and_api_cancel_retries(self):
        from server import CSRF_TOKEN

        child = Mock(pid=4401)
        child.exit_code.return_value = None
        child.read.side_effect = [b"session_id: native-orphan\n", OSError("read failed")]
        child.terminate.side_effect = OSError("access denied")
        with patch("session_manager.PtyProcess.spawn", return_value=child), \
                patch("session_manager.process_identity", return_value="identity-4401"):
            session = self.manager.start_session(
                "Example", self.workspace, argv=[PYTHON],
                resume_argv=[PYTHON, "-u", "-c", "print('resumed')"],
            )
        session_id = session["session_id"]
        blocked = eventually(lambda: manager_session if (
            manager_session := self.manager.get_session(session_id)
        )["state"] == "interrupted" and manager_session.get("orphaned") else None)
        self.assertEqual((blocked["pid"], blocked["process_identity"]),
                         (4401, "identity-4401"))
        self.assertIn("manual", blocked["error"].lower())

        httpd = self.start_http_server()

        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            try:
                conn.request("POST", path, json.dumps(body), {
                    "X-CSRF-Token": CSRF_TOKEN, "Content-Type": "application/json",
                })
                with conn.getresponse() as response:
                    return response.status, json.loads(response.read())
            finally:
                conn.close()

        blocked_continue = post(f"/api/sessions/{session_id}/continue", {"prompt": "resume"})
        self.assertEqual(blocked_continue[0], 409, blocked_continue[1])
        self.assertEqual(blocked_continue[1]["code"], "conflict")
        preserved = self.manager.get_session(session_id)
        self.assertEqual((preserved["pid"], preserved["process_identity"]),
                         (4401, "identity-4401"))
        self.assertTrue(preserved["orphaned"])

        with patch("session_manager.stop_recovered_process") as stop:
            self.assertEqual(post(f"/api/sessions/{session_id}/cancel", {}),
                             (200, {"ok": True, "interrupted": True}))
        stop.assert_called_once_with(4401, "identity-4401")
        cleared = self.manager.get_session(session_id)
        self.assertIsNone(cleared["pid"])
        self.assertIsNone(cleared["process_identity"])
        self.assertFalse(cleared.get("orphaned", False))
        child.terminate.side_effect = None
        child.exit_code.return_value = 0
        eventually(lambda: self.manager.get_session(session_id)["finished_at"] is not None)

        self.assertEqual(post(f"/api/sessions/{session_id}/continue", {"prompt": "resume"})[0], 200)
        resumed = self.await_state(session_id, "done")
        self.assertIn("resumed", resumed["last_summary"])

    def test_collect_exit_timeout_preserves_orphan_pid(self):
        release = threading.Event()
        child = Mock(pid=4402)
        child.exit_code.return_value = None

        def read(size):
            release.wait(10)
            return b""

        child.read.side_effect = read
        child.terminate.side_effect = OSError("access denied")
        with patch("session_manager.PtyProcess.spawn", return_value=child), \
                patch("session_manager.process_identity", return_value="identity-4402"):
            session = self.manager.start_session("Example", self.workspace, argv=[PYTHON])
        session_id = session["session_id"]
        release.set()
        blocked = eventually(lambda: manager_session if (
            manager_session := self.manager.get_session(session_id)
        )["state"] == "interrupted" and manager_session.get("orphaned") else None, timeout=8)
        self.assertEqual(blocked["pid"], 4402)
        self.assertEqual(blocked["process_identity"], "identity-4402")
        self.assertIn("manual", blocked["error"].lower())
        with patch("session_manager.stop_recovered_process") as stop:
            self.assertTrue(self.manager.interrupt_session(session_id))
        stop.assert_called_once_with(4402, "identity-4402")
        self.assertIsNone(self.manager.get_session(session_id)["pid"])

    def test_termination_failure_keeps_pid_for_retry_and_marks_orphaned(self):
        from session_manager import SessionManager

        release = threading.Event()
        child = Mock(pid=4242)
        child.exit_code.return_value = None
        child.read.side_effect = lambda size: release.wait(10) or b""
        child.terminate.side_effect = OSError("access denied")
        manager = SessionManager(self.root, idle_after=60, allow_test_processes=True)
        self.addCleanup(manager.shutdown)
        with patch("session_manager.PtyProcess.spawn", return_value=child), \
                patch("session_manager.process_identity", return_value="identity-4242"):
            session = manager.start_session("Example", self.workspace, argv=[PYTHON])
        session_id = session["session_id"]
        with self.assertRaisesRegex(OSError, "access denied"):
            manager.interrupt_session(session_id)
        blocked = manager.get_session(session_id)
        self.assertEqual(blocked["state"], "interrupted")
        self.assertEqual(blocked["pid"], 4242)
        self.assertEqual(blocked["process_identity"], "identity-4242")
        self.assertTrue(blocked["orphaned"])
        self.assertIn("manual", blocked["error"].lower())

        child.terminate.side_effect = None
        self.assertTrue(manager.interrupt_session(session_id))
        child.exit_code.return_value = 0
        release.set()
        finished = eventually(lambda: manager.get_session(session_id)
                              if manager.get_session(session_id)["state"] == "interrupted"
                              and manager.get_session(session_id)["pid"] is None else None)
        self.assertFalse(finished.get("orphaned", False))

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
        from pty_backend import stop_recovered_process

        with patch("pty_backend.terminate_windows_tree") as kill:
            with self.assertRaisesRegex(ValueError, "manual"):
                stop_recovered_process(43210, None)
        kill.assert_not_called()

    def test_posix_recovered_process_refuses_unverifiable_current_identity(self):
        import pty_backend

        with patch.object(pty_backend.os, "name", "posix"), \
                patch.object(pty_backend, "process_identity", return_value=None), \
                patch.object(pty_backend.os, "killpg", create=True) as killpg:
            with self.assertRaisesRegex(ValueError, "(?i)manual"):
                pty_backend.stop_recovered_process(43211, "saved-identity")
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
        self.assertEqual(finished["artifacts"][0]["path"], "artifact.txt")


if __name__ == "__main__":
    unittest.main()
