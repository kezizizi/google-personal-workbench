"""Launch, observe and interact with an assistant session process."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from agent_catalog import agent_option_args
from artifact_discovery import diff_workspace_artifacts, take_workspace_snapshot, validate_workspace
from assistant_accounts import MANAGED_FLAGS
from config import LOGGER, PORT
from dispatch_adapters import (
    build_local_cli_command,
    structured_chat_command,
    parse_dispatch_receipt,
    reconcile_dispatch_receipt,
)
from pty_backend import PtyProcess, process_identity


class SessionProcess:
    """Process and terminal lifecycle for a managed assistant session."""

    def _begin_turn(self, session, prompt, plan_mode, prompt_author=None):
        from session_manager import _PLAN_REQUEST, _now

        meta = session.meta
        workspace = self._workspace_path(session)
        session.baseline = take_workspace_snapshot(workspace)
        session.prompt = f"{_PLAN_REQUEST} {prompt}" if plan_mode else prompt
        if "conversation" in meta:
            session.prompt = (f"工作台实例限定为 127.0.0.1:{PORT}。若需要工作台工具，只使用当前实例，"
                              "不要查询其他端口或读取其他工作台的数据目录。\n\n" + session.prompt)
        session.last_output = time.monotonic()
        meta.update(state="running", plan_mode=bool(plan_mode), last_summary="",
                    started_at=_now(), finished_at=None, exit_code=None, error="",
                    artifacts=[], turn_log_offset=session.log.stat().st_size)
        meta["turn_index"] += 1
        if "conversation" in meta:
            turn = {"turn": meta["turn_index"], "prompt": prompt, "reply": ""}
            if prompt_author:
                turn["prompt_author"] = prompt_author
            meta["conversation"].append(turn)
        self._save(session)

    @staticmethod
    def _workspace_path(session):
        workspace = Path(session.meta["workspace_dir"])
        if validate_workspace(workspace) != workspace:
            raise ValueError("Authorized workspace path has changed")
        return workspace

    def _command(self, session, resume):
        from session_manager import _native_argv

        meta = session.meta
        argv = meta["argv"]
        native_id = meta["native_session_id"]
        stdin = session.prompt
        if "conversation" in meta:
            if resume and not native_id:
                raise ValueError("Agent did not report a native session ID")
            plan_mode = bool(meta["plan_mode"])
            flags = agent_option_args(meta["agent"], meta.get("model"), meta.get("effort"), mode="headless")
            command = structured_chat_command(meta["agent"], argv[0], native_id if resume else None, flags,
                                              plan_mode=plan_mode, session_dir=session.directory)
            if meta["agent"] == "Antigravity":
                stdin = json.dumps({"event": "user", "message": {
                    "role": "user", "content": [{"type": "text", "text": stdin}],
                }}, ensure_ascii=False) + "\n"
            return _native_argv(command), stdin
        if resume:
            if not native_id:
                raise ValueError("Agent did not report a native session ID")
            if meta["resume_argv"]:
                argv = meta["resume_argv"]
            elif meta["agent"] == "Codex":
                if meta["mode"] == "headless":
                    action = ["exec", "resume", "--skip-git-repo-check", "{native_session_id}", "-"]
                else:
                    action = ["resume", "{native_session_id}", "{prompt}"]
                argv = [argv[0], *(meta.get("launch_args") or []), *action]
            elif meta["agent"] == "Claude":
                flags = ["-p", "--output-format", "text"] if meta["mode"] == "headless" else []
                argv = [argv[0], *(meta.get("launch_args") or []),
                        "--resume", "{native_session_id}", *flags]
            else:
                raise ValueError(f"Configure resume_argv for {meta['agent']}")
        elif meta["use_adapter"]:
            envelope = session.directory / "prompt.md"
            if meta["agent"] == "Cursor":
                envelope.write_text(session.prompt, encoding="utf-8")
            argv, stdin = build_local_cli_command(
                meta["agent"], argv[0], meta["workspace_dir"], session.prompt, envelope,
                model=meta.get("model", ""), effort=meta.get("effort", ""),
            )
        if meta["plan_mode"]:
            argv = [*argv, *meta["plan_args"]]
        if "{prompt}" in argv:
            stdin = None
        replacements = {"{prompt}": session.prompt, "{workspace_dir}": meta["workspace_dir"],
                        "{native_session_id}": native_id or ""}
        return _native_argv([replacements.get(arg, arg) for arg in argv]), stdin

    def _launch(self, session, *, resume):
        from session_manager import _Run, _load_dsh_credential_refs, _native_argv

        meta = session.meta
        try:
            argv, stdin = self._command(session, resume)
            account = meta.get("assistant_account", "")
            env = self.accounts.environment(meta["agent"], account, session.env)
            if meta["agent"] == "DeepSeek":
                # The chosen platform supplies the key its route reads.
                env = self.endpoints.environment(env)
            if meta["agent"] == "Codex" and account:
                command_length = len(_native_argv(meta["argv"][:1]))
                argv[command_length:command_length] = MANAGED_FLAGS
            env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
            if "conversation" in meta and meta["agent"] == "DeepSeek":
                _load_dsh_credential_refs(env)
            if meta["mode"] == "pty":
                process = PtyProcess.spawn(argv, meta["workspace_dir"], env)
                run = _Run(process, pty=True)
            else:
                options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                           else {"start_new_session": True})
                process = subprocess.Popen(
                    argv, cwd=meta["workspace_dir"], env=env,
                    stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options,
                )
                run = _Run(process, pty=False)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self._finish(session, "failed", error=str(exc))
            return
        session.run = run
        meta.update(pid=process.pid, process_identity=process_identity(process.pid))
        try:
            self._save(session)
        except OSError:
            run.interrupted = True
            run.stop()
            raise
        finally:
            threading.Thread(target=self._read_process, args=(session, run), daemon=True).start()
        self._emit(session, "state", state="running")
        threading.Thread(target=self._observe_idle, args=(session, run), daemon=True).start()
        if stdin is not None and (stdin or not run.pty):
            threading.Thread(target=self._send_initial_input, args=(session, run, stdin), daemon=True).start()

    def _await_pty_ready(self, session, run, timeout=6.0):
        """Wait for a freshly spawned TUI to paint and settle before typing.

        Input written before an interactive CLI installs its line editor can be
        swallowed during startup. We wait for output plus a short quiet period,
        and fall back to writing after two seconds for commands that print
        nothing while reading stdin.
        """
        from session_manager import _LOG_TAIL_SIZE

        started = time.monotonic()
        tail = self._read_tail(session, _LOG_TAIL_SIZE)[1]
        saw_output = bool(tail)
        while not run.finished.is_set() and run.exit_code() is None:
            now = time.monotonic()
            if now - started >= timeout:
                return
            if not saw_output and now - started >= 2.0:
                return
            if saw_output and now - session.last_output >= 0.25:
                return
            if not saw_output:
                saw_output = bool(self._read_tail(session, _LOG_TAIL_SIZE)[1])
            time.sleep(0.05)

    def _send_initial_input(self, session, run, text):
        from session_manager import _LOG_TAIL_SIZE

        try:
            with run.input_lock:
                if run.pty:
                    self._await_pty_ready(session, run)
                    with session.lock:
                        _, tail = self._read_tail(session, _LOG_TAIL_SIZE)
                    paste = tail.rfind(b"\x1b[?2004h") > tail.rfind(b"\x1b[?2004l")
                    run.process.write(self._terminal_prompt(text, paste))
                else:
                    with run.process.stdin as stdin:
                        stdin.write(text.encode("utf-8"))
        except (OSError, EOFError, ValueError) as exc:
            LOGGER.debug("Dispatch session %s input closed: %s", session.meta["session_id"], exc)

    @staticmethod
    def _terminal_prompt(text, bracketed_paste):
        data = text.rstrip("\r\n").encode("utf-8")
        if bracketed_paste and (b"\n" in data or b"\r" in data):
            data = b"\x1b[200~" + data + b"\x1b[201~"
        return data + (b"\r" if os.name == "nt" else b"\n")

    def _read_process(self, session, run):
        error = ""
        process = run.process
        read = process.read if run.pty else process.stdout.read1
        try:
            while chunk := read(4096):
                with session.lock:
                    with session.log.open("ab") as log:
                        offset = log.tell()
                        log.write(chunk)
                    session.last_output = time.monotonic()
                    self._emit(session, "output", offset=offset, data=chunk)
                    if session.meta["state"] in {"idle", "waiting_input"}:
                        session.meta["state"] = "running"
                        self._save(session)
                        self._emit(session, "state", state="running")
        except Exception as exc:
            error = str(exc)
            try:
                self._stop_run(session, run, "Failed dispatch read")
            except (OSError, subprocess.SubprocessError):
                LOGGER.exception("Cannot stop failed dispatch session")
        try:
            code = self._collect_exit(session, run)
        except (OSError, subprocess.SubprocessError) as exc:
            error = error or str(exc)
            code = None
        with session.lock:
            try:
                try:
                    self._observe(session)
                    if "conversation" in session.meta:
                        error = error or session.meta.get("chat_error", "")
                        if code == 0 and not run.interrupted and not session.meta["conversation"][-1]["reply"].strip():
                            error = error or "助手退出前未返回可读取的回复，请查看终端。"
                except Exception:
                    LOGGER.exception("Cannot read final output for dispatch session %s", session.meta["session_id"])
                state = "interrupted" if run.interrupted else "done" if code == 0 and not error else "failed"
                self._finish(session, state, code, error)
            except Exception:
                LOGGER.exception("Cannot finalize dispatch session %s", session.meta["session_id"])
            finally:
                run.finished.set()

    def _stop_run(self, session, run, context):
        """Stop a run, preserving its PID when termination needs manual cleanup."""
        try:
            run.stop()
        except (OSError, subprocess.SubprocessError) as exc:
            run.interrupted = True
            self._mark_orphaned(session, run, f"{context}: process could not be stopped ({exc})")
            raise

    def _mark_orphaned(self, session, run, reason):
        with session.lock:
            if session.run is not run:
                return
            pid = session.meta.get("pid")
            if pid is None:
                return
            message = f"{reason}; saved PID {pid} requires manual cleanup or a retry cancel"
            existing = str(session.meta.get("error") or "").strip()
            if "manual cleanup" not in existing.lower():
                session.meta["error"] = f"{message}; prior error: {existing}" if existing else message
            session.meta.update(state="interrupted", orphaned=True)
            self._save(session)
            self._emit(session, "state", state="interrupted")

    def _collect_exit(self, session, run):
        process = run.process
        if not run.pty:
            process.stdout.close()
            try:
                return process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._stop_run(session, run, "Timed-out headless dispatch process")
                return process.wait(timeout=2)
        deadline = time.monotonic() + 2
        try:
            while (code := process.exit_code()) is None:
                if time.monotonic() >= deadline:
                    self._stop_run(session, run, "PTY output closed before its process exited")
                    raise TimeoutError("PTY output closed before its process exited")
                time.sleep(0.02)
            return code
        finally:
            process.close()

    def _observe_idle(self, session, run):
        from session_manager import _ACTIVE, _WAITING

        while not run.finished.wait(min(self.idle_after / 2, 0.25)):
            with session.lock:
                if session.meta["state"] not in _ACTIVE or run.exit_code() is not None:
                    return
                # Idle is an advisory snapshot for interactive terminals only.
                # Headless work stays running without periodic snapshots or writes.
                if not run.pty:
                    continue
                if session.meta["state"] != "running" or time.monotonic() - session.last_output < self.idle_after:
                    continue
                try:
                    output = self._observe(session)
                    session.meta["state"] = "waiting_input" if _WAITING.search(output.rstrip()) else "idle"
                    self._save(session)
                    self._emit(session, "state", state=session.meta["state"])
                except Exception:
                    LOGGER.exception("Cannot observe dispatch session %s", session.meta["session_id"])

    def _observe(self, session, *, artifacts=True):
        from session_manager import _NATIVE_ID, _RECEIPT, _chat_output, _clean_output, _clean_summary

        meta = session.meta
        try:
            with session.log.open("rb") as log:
                log.seek(meta.get("turn_log_offset", 0))
                raw = log.read()
        except FileNotFoundError:
            raw = b""
        output = _clean_output(raw)
        if "conversation" in meta:
            output, native_id, chat_error, updates = _chat_output(raw, meta["agent"])
            if native_id:
                meta["native_session_id"] = native_id
            meta["conversation"][-1]["reply"] = output
            meta["conversation"][-1]["updates"] = updates
            meta["chat_error"] = chat_error
        if session.prompt.strip():
            prompt = session.prompt.replace("\r\n", "\n").rstrip("\n")
            echoed = re.compile(rf"(?m)^{re.escape(prompt)}\n")
            output = echoed.sub("", output, count=1)
        meta["last_summary"] = _clean_summary(output)[-2000:]
        native = [] if "conversation" in meta else list(_NATIVE_ID.finditer(output))
        if native:
            meta["native_session_id"] = native[-1][1]
        receipt = {}
        turn_key = str(meta.get("turn_index", 1))
        receipts = meta.setdefault("receipts", {})
        markers = list(_RECEIPT.finditer(output))
        for index in range(len(markers) - 1, -1, -1):
            end = markers[index + 1].start() if index + 1 < len(markers) else len(output)
            receipt = parse_dispatch_receipt(output[markers[index].end():end])
            if receipt:
                break
        receipt_changed = bool(receipt) and receipt != receipts.get(turn_key)
        if receipt_changed:
            receipts[turn_key] = receipt
        # A reconciliation that failed before the card write is retried on the
        # next observation, and after restart, even though the parsed receipt
        # itself has not changed, so a transient failure is never permanent.
        prior = (meta.get("receipt_reconciliations") or {}).get(turn_key)
        needs_reconcile = bool(receipt) and (
            receipt_changed or (prior or {}).get("status") == "failed"
        )
        if needs_reconcile and meta.get("project_id"):
            try:
                reconciliation = reconcile_dispatch_receipt(
                    meta["project_id"], receipt,
                    selected_node_ids=meta.get("node_ids") or (),
                    session_id=meta["session_id"], turn_index=meta.get("turn_index", 1),
                    actor=meta.get("agent") or "Agent",
                )
            except (OSError, ValueError, TypeError) as exc:
                reconciliation = {"status": "failed", "reason": str(exc),
                                  "ignored": [], "updated_nodes": []}
                LOGGER.exception("Cannot reconcile dispatch receipt for session %s", meta["session_id"])
            meta.setdefault("receipt_reconciliations", {})[turn_key] = reconciliation
        changes = meta.get("artifacts", [])
        if artifacts:
            try:
                changes = diff_workspace_artifacts(self._workspace_path(session), session.baseline)
            except (OSError, RuntimeError, ValueError) as exc:
                LOGGER.warning("Cannot discover dispatch artifacts for %s: %s", meta["session_id"], exc)
        changed = changes != meta.get("artifacts", [])
        meta["artifacts"] = changes
        self._save(session)
        if receipt_changed:
            self._emit(session, "receipt", receipt=receipt)
        if changed:
            self._emit(session, "artifacts", artifacts=changes)
        return output

    def _finish(self, session, state, code=None, error=""):
        from session_manager import _now

        if session.meta.get("closed"):
            # An explicit close wins over the final process state so a closed
            # session never reappears as running or failed in the board list.
            session.meta.update(state="closed", exit_code=code, finished_at=_now(),
                                pid=None, process_identity=None, orphaned=False)
            self._save(session)
            self._emit(session, "state", state="closed", exit_code=code)
            return
        orphaned = bool(session.meta.get("orphaned"))
        existing_error = str(session.meta.get("error") or "")
        final_error = (existing_error or error) if orphaned else error
        session.meta.update(state=state, exit_code=code, error=final_error, finished_at=_now())
        if orphaned:
            # Keep the saved PID and manual-cleanup error for a later cancel.
            session.meta["state"] = "interrupted"
            return self._save_orphaned(session)
        session.meta.update(pid=None, process_identity=None)
        self._save(session)
        self._emit(session, "state", state=state, exit_code=code)

    def _save_orphaned(self, session):
        session.meta["orphaned"] = True
        self._save(session)
        self._emit(session, "state", state=session.meta["state"], exit_code=session.meta.get("exit_code"))

    def continue_session(self, session_id, prompt, plan_mode=False, *, prompt_author=None, options=None):
        """Start another turn on a ready PTY or relaunch the native conversation."""
        from session_manager import _launch_admission

        self._check_launch_allowed()
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("A continuation requires a prompt")
        meta = self._find(session_id).meta
        agent = meta["agent"]
        needs_provider = self.needs_provider_read(agent, custom=not meta.get("use_adapter"))
        with _launch_admission(self, agent, needs_provider) as account:
            return self._continue_admitted(session_id, prompt, plan_mode, account,
                                           prompt_author=prompt_author, options=options)

    def _continue_admitted(self, session_id, prompt, plan_mode, account, *, prompt_author, options):
        from session_manager import _ACTIVE

        session = self._find(session_id)
        with session.lock:
            self._check_launch_allowed()
            if session.meta.get("closed") or session.meta.get("state") == "closed":
                raise RuntimeError("Dispatch session is closed")
            agent = session.meta["agent"]
            if session.meta.get("assistant_account", "") != account:
                raise ValueError("已切换全局账号，请确认历史内容后另开续聊")
            if session.meta.get("orphaned"):
                raise RuntimeError(
                    "Dispatch session has an orphaned process; retry cancel or clean up the "
                    "saved PID before continuing"
                )
            run = session.run
            if run is None and session.meta["state"] in _ACTIVE:
                raise RuntimeError("Previous dispatch process has not been cleared")
            live = run is not None and not run.finished.is_set()
            if live:
                if not run.pty or session.meta["state"] not in {"waiting_input", "idle"}:
                    raise RuntimeError("Dispatch session is still processing its current turn")
                if run.interrupted or run.exit_code() is not None:
                    raise RuntimeError("Dispatch session is still closing its current turn")
                self._observe(session)
            else:
                self._command(session, resume=True)
            if options is not None and ("conversation" not in session.meta or live):
                raise ValueError("当前会话无法更改模型")
            previous = session.meta.get("model"), session.meta.get("effort")
            model, effort = self.validate_options(
                agent, *(options if options is not None else previous),
                structured="conversation" in session.meta, custom=not session.meta.get("use_adapter"),
                cached=True,
            )
            session.meta.update(model=model, effort=effort)
            try:
                self._begin_turn(session, prompt, plan_mode, prompt_author)
            except BaseException:
                session.meta.update(model=previous[0], effort=previous[1])
                raise
            if live:
                self._emit(session, "state", state="running")
                threading.Thread(
                    target=self._send_initial_input, args=(session, run, session.prompt), daemon=True,
                ).start()
            else:
                self._launch(session, resume=True)
            return self._session_snapshot(session)

    @staticmethod
    def _needs_submit(data):
        """Treat multi-character plain text as a prompt that needs Enter.

        Single keystrokes and data that already carries a line ending stay raw
        so arrow keys and interactive terminal typing keep working.
        """
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        if not text or text.endswith(("\r", "\n")):
            return False
        if len(text) < 2 or any(ord(char) < 32 for char in text):
            return False
        return True

    @staticmethod
    def _enter_bytes():
        return b"\r" if os.name == "nt" else b"\n"

    def write_input(self, session_id, data, *, submit=None):
        """Send terminal input within the current turn.

        `submit=True` appends the platform Enter sequence after plain text so a
        one-shot prompt starts execution. With `submit=None`, multi-character
        plain text is auto-submitted; single keystrokes stay raw.
        """
        session = self._find(session_id)
        with session.lock:
            run = self._live_pty(session)
            if session.meta.get("closed"):
                raise RuntimeError("Dispatch session is closed")
        payload = data
        if submit is None:
            submit = self._needs_submit(data)
        if submit and not data.endswith((b"\r", b"\n")):
            payload = data + self._enter_bytes()
        return self._write_terminal_input(session, run, payload)

    def queue_input(self, session_id, data, disconnected):
        """Queue bounded WebSocket input without waiting on the terminal."""
        if len(data) > 64 * 1024:
            raise ValueError("Terminal input frame exceeds 64 KiB")
        session = self._find(session_id)
        with session.lock:
            run = self._live_pty(session)
            if run.terminal_inputs is None:
                run.terminal_inputs = queue.Queue(maxsize=16)
                threading.Thread(target=self._drain_terminal_input, args=(session, run), daemon=True).start()
            try:
                run.terminal_inputs.put_nowait((data, disconnected))
            except queue.Full:
                raise RuntimeError("Terminal input queue is full") from None

    def _drain_terminal_input(self, session, run):
        while not run.finished.is_set():
            try:
                data, disconnected = run.terminal_inputs.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                self._write_terminal_input(session, run, data, disconnected)
            except (OSError, ValueError, EOFError, RuntimeError, TypeError):
                LOGGER.debug("Queued terminal input could not be written", exc_info=True)

    def _write_terminal_input(self, session, run, data, disconnected=None):
        with run.input_lock:
            if disconnected is not None and disconnected.is_set():
                return 0
            with session.lock:
                if self._live_pty(session) is not run:
                    raise RuntimeError("Dispatch terminal changed before input could be written")
                session.last_output = time.monotonic()
                if session.meta["state"] != "running":
                    session.meta["state"] = "running"
                    self._save(session)
                    self._emit(session, "state", state="running")
            return run.process.write(data)

    def resize(self, session_id, cols, rows):
        session = self._find(session_id)
        with session.lock:
            self._live_pty(session).process.resize(cols, rows)

    def resolve_artifacts(self, session_id, paths):
        """Resolve selected, still-present artifacts for attachment to a card."""
        session = self._find(session_id)
        with session.lock:
            workspace = self._workspace_path(session)
            discovered = {artifact["path"] for artifact in session.meta["artifacts"]}
            resolved = []
            for name in paths:
                if name not in discovered:
                    raise ValueError(f"Artifact was not discovered in this session: {name}")
                path = workspace / name
                actual = path.resolve(strict=True)
                if actual != path or not actual.is_relative_to(workspace) or not actual.is_file():
                    raise ValueError(f"Artifact is no longer a regular workspace file: {name}")
                resolved.append(actual)
            return resolved
