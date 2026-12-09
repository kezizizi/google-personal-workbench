"""Launch, observe and interact with an assistant session process."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from agent_catalog import agent_option_args
from execution_directory import validate_workspace
from assistant_accounts import MANAGED_FLAGS
from config import LOGGER, PORT
from dispatch_adapters import (
    build_local_cli_command,
    structured_chat_command,
)
from session_process_identity import process_identity
import workbench_runtime


class SessionProcess:
    """Headless process lifecycle for a managed assistant session."""

    def _begin_turn(self, session, prompt, plan_mode, prompt_author=None):
        from session_manager import _PLAN_REQUEST, _now

        meta = session.meta
        self._workspace_path(session)
        session.prompt = f"{_PLAN_REQUEST} {prompt}" if plan_mode else prompt
        if "conversation" in meta:
            session.prompt = (f"工作台实例限定为 127.0.0.1:{PORT}。若需要工作台工具，只使用当前实例，"
                              "不要查询其他端口或读取其他工作台的数据目录。\n\n" + session.prompt)
        meta.update(state="running", plan_mode=bool(plan_mode), last_summary="",
                    started_at=_now(), finished_at=None, exit_code=None, error="",
                    turn_log_offset=session.log.stat().st_size)
        meta["turn_index"] += 1
        if meta["turn_index"] == 1 and "dispatch_record" in meta:
            meta["dispatch_record"]["final_prompt"] = session.prompt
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
        self._workspace_path(session)
        argv = meta["argv"]
        native_id = meta["native_session_id"]
        stdin = session.prompt
        if "conversation" in meta:
            if resume and not native_id:
                raise ValueError("Agent did not report a native session ID")
            plan_mode = bool(meta["plan_mode"])
            flags = agent_option_args(meta["agent"], meta.get("model"), meta.get("effort"))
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
                argv = [argv[0], *(meta.get("launch_args") or []),
                        "exec", "resume", "--skip-git-repo-check", "{native_session_id}", "-"]
            elif meta["agent"] == "Claude":
                flags = ["-p", "--output-format", "text"]
                argv = [argv[0], *(meta.get("launch_args") or []),
                        "--resume", "{native_session_id}", *flags]
            else:
                raise ValueError(f"Configure resume_argv for {meta['agent']}")
        elif meta["use_adapter"]:
            envelope = session.directory / "prompt.md"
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
            options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                       else {"start_new_session": True})
            process = subprocess.Popen(
                argv, cwd=meta["workspace_dir"], env=env,
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options,
            )
            run = _Run(process)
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
            workbench_runtime.spawn(f"session-reader-{meta['session_id'][:8]}", self._read_process, session, run)
        self._emit(session, "state", state="running")
        if stdin is not None:
            workbench_runtime.spawn(f"session-stdin-{meta['session_id'][:8]}", self._send_initial_input, session, run, stdin)

    def _send_initial_input(self, session, run, text):
        try:
            with run.process.stdin as stdin:
                stdin.write(text.encode("utf-8"))
        except (OSError, EOFError, ValueError) as exc:
            LOGGER.debug("Dispatch session %s input closed: %s", session.meta["session_id"], exc)

    def _read_process(self, session, run):
        error = ""
        process = run.process
        try:
            while chunk := process.stdout.read1(4096):
                with session.lock:
                    with session.log.open("ab") as log:
                        log.write(chunk)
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
                            error = error or "助手退出前未返回可读取的回复。"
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
        process.stdout.close()
        try:
            return process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._stop_run(session, run, "Timed-out headless dispatch process")
            return process.wait(timeout=2)

    def _observe(self, session):
        from session_manager import _NATIVE_ID, _chat_output, _clean_output, _clean_summary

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
        if session.meta["turn_index"] == 1 and "dispatch_record" in session.meta:
            session.meta["dispatch_record"]["outcome"] = {
                "state": state, "last_summary": session.meta.get("last_summary", ""), "error": final_error,
            }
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
        """Start another headless turn by resuming the native conversation."""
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
            if session.meta.get("mode") != "headless":
                raise ValueError("Only headless sessions can be continued")
            if run is not None and not run.finished.is_set():
                raise RuntimeError("Dispatch session is still processing its current turn")
            self._command(session, resume=True)
            if options is not None and "conversation" not in session.meta:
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
            self._launch(session, resume=True)
            return self._session_snapshot(session)
