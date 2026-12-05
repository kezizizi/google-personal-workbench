"""Persistent local Dispatch Sessions and their live process events."""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path

from agent_catalog import (
    CHAT_AGENTS,
    agent_option_args,
    canonical_agent_name,
    pty_metadata,
    resolve_agent_options,
)
from artifact_discovery import diff_workspace_artifacts, take_workspace_snapshot, validate_workspace
from assistant_accounts import AssistantAccounts, MANAGED_FLAGS
from endpoint_profiles import EndpointProfiles
from config import DATA_DIR, LOGGER, PORT, TEST_MODE, workbench_now
from dispatch_adapters import (
    _resolve_cli_binary,
    build_local_cli_command,
    structured_chat_command,
    parse_dispatch_receipt,
    reconcile_dispatch_receipt,
)
from pty_backend import PtyProcess, process_identity, stop_recovered_process, terminate_windows_tree
from storage import atomic_write_json, load_json


_ACTIVE = {"running", "idle", "waiting_input"}
# Terminal session states. `idle` is advisory and never appears here.
SETTLED_STATES = frozenset({"done", "failed", "cancelled", "interrupted", "closed"})
_LOG_TAIL_SIZE = 128 * 1024
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_ANSI = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[PX^_][^\x1b]*\x1b\\|[@-_])"
)
# Box-drawing frames and repeated bottom hint rows are TUI chrome, not a
# user-readable session summary.
_BOX_DRAWING = re.compile(r"[\u2500-\u257f]")
_TUI_HINT = re.compile(
    r"(?i)(?:"
    r"(?:press|按|输入)\s*(?:esc|ctrl|enter|tab|shift)"
    r"|(?:esc|ctrl\+[a-z]|shift\+tab|enter|return|tab)[^\n]{0,24}\bto\b"
    r"|for\s+(?:shortcuts|more|help|commands|options)"
    r"|to\s+(?:quit|exit|interrupt|cancel|toggle|expand|navigate|submit|send|switch|close|scroll|pause)"
    r"|^\s*[?/]\s*(?:for|help|shortcuts)\b"
    r"|(?:enter|return|⏎|↵)[^\n]{0,20}(?:send|submit|newline)"
    r")"
)
_WAITING = re.compile(
    r"(?:\[(?:y/n|yes/no)\]|\((?:y/n|yes/no)\)|press\s+enter\b[^\n]*"
    r"|(?:waiting for input|input required|approval required)"
    r"|(?:enter|type|provide)\b[^\n]*:)[\s?：:>]*\Z",
    re.IGNORECASE,
)
_NATIVE_ID = re.compile(
    r"""(?mi)(?:^\s*(?:native[ _-])?session[ _-]?id\s*[:=]\s*["']?"""
    r"""|"(?:native_session_id|session_id|thread_id)"\s*:\s*")"""
    r"""([\w][\w.-]{0,127})(?=["'\s,}]|$)""",
    re.ASCII,
)
_RECEIPT = re.compile(r"(?m)^\s*\[回执[｜|][^\]\n]*\][^\n]*\n")
_PLAN_REQUEST = "Stay in plan mode. Propose a plan and wait for approval before taking actions."
_NPM_TARGET = re.compile(r'"%dp0%[\\/]?(node_modules[\\/][^"\r\n]+\.(?:exe|js|cjs|mjs))"\s+%\*', re.I)


def _now():
    return workbench_now().isoformat(timespec="milliseconds")


def _clean_output(data):
    text = _ANSI.sub("", data.decode("utf-8", errors="replace")).replace("\r\n", "\n")
    return "".join(char for char in text.replace("\r", "\n") if char >= " " or char in "\n\t")


def _antigravity_chat_output(raw):
    native_id = ""
    final = ""
    error = ""
    progress = ""
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("event") == "init":
            candidate = event.get("conversation_id")
            if isinstance(candidate, str) and re.fullmatch(r"[\w][\w.-]{0,127}", candidate, re.ASCII):
                native_id = candidate
        elif event.get("event") == "step_update" and isinstance(step := event.get("step_update"), dict):
            if step.get("step_type") == "agent_response" and isinstance(step.get("text_delta"), str):
                progress += step["text_delta"]
        elif event.get("event") == "result" and isinstance(result := event.get("result"), dict):
            if result.get("finished_reason") == "print_timeout":
                error = "Antigravity 回复超时，请查看终端后重试。"
            elif result.get("status") != "SUCCESS":
                error = str(result.get("error") or "Antigravity 会话未完成。")[-1000:]
            elif isinstance(result.get("response"), str):
                final = result["response"]
    if final and progress.endswith(final):
        progress = progress[:-len(final)]
    progress = progress.strip()
    return final, native_id, error, [progress] if progress else []


def _chat_output(raw, agent=""):
    if agent == "Antigravity":
        return _antigravity_chat_output(raw)
    completed = []
    deltas = []
    final = ""
    native_id = ""
    error = ""
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                completed.append(item["text"])
        elif kind in {"final", "text"} and isinstance(event.get("text"), str):
            if kind == "final":
                final = event["text"]
            else:
                deltas.append(event["text"])
        elif kind in {"thread.started", "session"}:
            candidate = event.get("thread_id") if kind == "thread.started" else event.get("sessionId")
            if isinstance(candidate, str) and re.fullmatch(r"[\w][\w.-]{0,127}", candidate, re.ASCII):
                native_id = candidate
        elif kind == "turn.failed" or (kind == "status" and event.get("phase") == "turn_end"):
            reason = event.get("reason")
            details = (reason.get("error") if isinstance(reason, dict) and reason.get("kind") == "error"
                       else event.get("error"))
            if isinstance(details, dict) and isinstance(details.get("message"), str):
                error = details["message"][-1000:]
    if completed:
        return completed[-1], native_id, error, completed[:-1]
    return final or "".join(deltas), native_id, error, []


def _load_dsh_credential_refs(env):
    missing = {name for name in ("BOHRIUM_API_KEY", "DEEPSEEK_API_KEY") if not env.get(name)}
    if not missing:
        return
    root = Path(env.get("DSH_HOME") or Path.home() / ".dsh")
    try:
        lines = (root / ".credentials.yaml").read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return
    in_refs = False
    for line in lines:
        if line.strip() == "refs:" and not line.startswith((" ", "\t")):
            in_refs = True
        elif in_refs and line.strip() and not line.startswith((" ", "\t", "#")):
            break
        elif in_refs:
            entry = re.fullmatch(r"\s{2,}([A-Z0-9_]+)\s*:\s*(\S+)\s*", line)
            if entry and entry[1] in missing:
                env[entry[1]] = entry[2]


def _clean_summary(output):
    """Turn raw PTY bytes into a readable summary without TUI chrome noise.

    ANSI is already removed by `_clean_output`; this pass additionally drops
    box-drawing frames, collapses repeated blank lines, removes a repeated
    bottom hint row (``esc to interrupt``, ``? for shortcuts`` and similar) and
    de-duplicates immediately repeated repaint lines.
    """
    lines = []
    for raw_line in _BOX_DRAWING.sub("", _ANSI.sub("", output)).split("\n"):
        line = raw_line.rstrip()
        line = "".join(char for char in line if char >= " " or char == "\t")
        lines.append(line)
    hint_counts = Counter(
        line.strip() for line in lines if line.strip() and _TUI_HINT.search(line)
    )
    cleaned = []
    previous_blank = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if cleaned and not previous_blank:
                cleaned.append("")
            previous_blank = True
            continue
        if _TUI_HINT.search(stripped) and hint_counts[stripped] > 1:
            continue
        if cleaned and cleaned[-1] == line:
            continue
        cleaned.append(line)
        previous_blank = False
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    return "\n".join(cleaned)


def _native_argv(argv):
    """Run npm's Windows shim target directly, keeping prompt text out of cmd.exe."""
    binary = Path(argv[0])
    if os.name != "nt" or binary.suffix.lower() not in {".cmd", ".bat"}:
        return argv
    match = _NPM_TARGET.search(binary.read_text(encoding="utf-8", errors="replace"))
    if not match:
        raise ValueError(f"Unsupported CLI shim: {binary.name}. Install a native executable or npm CLI.")
    target = (binary.parent / match[1]).resolve(strict=True)
    if target.suffix.lower() == ".exe":
        return [str(target), *argv[1:]]
    node = binary.with_name("node.exe")
    runtime = str(node) if node.is_file() else shutil.which("node.exe")
    if not runtime:
        raise FileNotFoundError("Node.js is required for the installed CLI")
    return [runtime, str(target), *argv[1:]]


def _assistant_command(agent):
    _, executable = _resolve_cli_binary(agent, structured=True)
    if not executable:
        raise FileNotFoundError(f"{agent} CLI 未安装")
    return _native_argv([executable])


def _account_admission(method):
    @wraps(method)
    def admitted(self, *args, **kwargs):
        with self.accounts.lock:
            return method(self, *args, **kwargs)
    return admitted


_ADMISSION_ATTEMPTS = 5

# Assistants whose launch options are checked against the active account rather
# than the Agent Catalog. Their reading is what must happen before admission.
_ACCOUNT_AGENTS = {"Codex", "Antigravity"}
# Assistants whose account or endpoint a switch can change. DeepSeek is here for
# its endpoint profile, which the adapter reads no account for.
_SWITCHABLE_AGENTS = {"Codex", "Antigravity", "DeepSeek"}


@contextmanager
def _launch_admission(manager, agent, needs_provider=True):
    """Hold admission for one launch without probing a provider inside it.

    The lock serializes a launch against an account switch. Deciding *what* the
    active account may run needs a provider reading, and that reading can block
    for seconds, so it happens before the lock. The account is re-read once the
    lock is held: a switch that landed in between sends us back to re-read the
    new account rather than validating inside the lock.
    """
    accounts = manager.accounts
    for _ in range(_ADMISSION_ATTEMPTS):
        with accounts.lock:
            account = accounts.active(agent)
        if needs_provider:
            accounts.warm(agent, account)
        accounts.lock.acquire()
        if accounts.active(agent) == account:
            try:
                yield account
            finally:
                accounts.lock.release()
            return
        accounts.lock.release()
    raise RuntimeError("账号正在切换，请稍后重试")


@dataclass
class DispatchSession:
    """Persisted session metadata and its process state in this manager."""

    directory: Path
    meta: dict
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    run: _Run | None = field(default=None, repr=False)
    baseline: dict = field(default_factory=dict, repr=False)
    env: dict | None = field(default=None, repr=False)
    prompt: str = field(default="", repr=False)
    last_output: float = field(default_factory=time.monotonic, repr=False)

    @property
    def log(self):
        return self.directory / "pty.log"


@dataclass
class _Run:
    process: PtyProcess | subprocess.Popen
    pty: bool
    interrupted: bool = False
    finished: threading.Event = field(default_factory=threading.Event)
    input_lock: threading.Lock = field(default_factory=threading.Lock)
    terminal_inputs: queue.Queue | None = None

    def exit_code(self):
        return self.process.exit_code() if self.pty else self.process.poll()

    def stop(self):
        if self.pty:
            self.process.terminate()
        elif os.name != "nt":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            try:
                terminate_windows_tree(self.process.pid)
            except (OSError, subprocess.SubprocessError):
                if self.process.poll() is None:
                    raise


def settled_outcome(session):
    """Interpret one settled Dispatch Session state as a worker or Steward outcome.

    Return None while the session is still active, so an advisory `idle`
    state can never pass for completion. Absolute artifact paths and the
    worktree merge status are derived here, beside the session that recorded
    the provenance, rather than rebuilt by each caller.
    """
    if session["state"] not in SETTLED_STATES:
        return None
    workspace = Path(session["workspace_dir"]).resolve(strict=False)
    artifacts = []
    for artifact in session.get("artifacts") or []:
        item = dict(artifact)
        if item.get("path") and not item.get("absolute_path"):
            item["absolute_path"] = str((workspace / item["path"]).resolve(strict=False))
        artifacts.append(item)
    isolated = bool(session.get("isolate_worktree"))
    return {
        **{key: session[key] for key in ("session_id", "agent", "state", "last_summary",
                                         "receipts", "error", "workspace_dir")},
        "artifacts": artifacts,
        "source_workspace_dir": session.get("source_workspace_dir") or str(workspace),
        "worktree_dir": str(workspace) if isolated else None,
        "merge_status": ("pending_merge" if artifacts else "no_changes") if isolated else "not_isolated",
    }


class SessionManager:
    """Own the sessions for one installation data directory.

    Use a single manager per directory. The HTTP caller supplies an authorized
    workspace and trusted executable configuration.
    """

    def __init__(self, data_dir=None, *, idle_after=2.0, allow_test_processes=False):
        if idle_after <= 0:
            raise ValueError("idle_after must be positive")
        self.root = Path(DATA_DIR if data_dir is None else data_dir) / "runtime" / "sessions"
        self.idle_after = idle_after
        self._allow_test_processes = allow_test_processes
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._sessions = {}
        self._subscribers = []
        self.accounts = AssistantAccounts(self.root.parent.parent, _assistant_command)
        self.endpoints = EndpointProfiles(self.root.parent.parent)
        self._recover()

    def needs_provider_read(self, agent, *, custom=False):
        """Whether launching this assistant consults the active account.

        This is deliberately the same predicate `validate_options` switches on,
        so a launch that will not read the provider never pays for a reading.
        """
        return not custom and agent in _ACCOUNT_AGENTS and not TEST_MODE

    def switchable(self, agent, *, custom=False):
        """Whether changing this assistant's account or endpoint must stop it.

        Wider than `needs_provider_read`: DeepSeek has no account to read, but its
        endpoint can still change under a running dispatch, so its direct runs
        belong in the stop set too.
        """
        return not custom and agent in _SWITCHABLE_AGENTS and not TEST_MODE

    def launch_admission(self, agent, *, needs_provider=True):
        """Admission for one launch; provider state is read before the lock."""
        return _launch_admission(self, agent, needs_provider)

    def validate_options_cached(self, agent, model, effort, *, structured=False):
        """Validate against a reading already taken for the active account."""
        return self.validate_options(agent, model, effort, structured=structured, cached=True)

    def validate_options(self, agent, model, effort, *, structured=False, custom=False, cached=False):
        if self.needs_provider_read(agent, custom=custom):
            model, effort = str(model or "").strip(), str(effort or "").strip()
            account = self.accounts.active(agent)
            if cached:
                self.accounts.validate_cached(agent, account, model, effort)
            else:
                self.accounts.validate(agent, account, model, effort)
            return model, effort
        return resolve_agent_options(agent, model, effort, structured=structured)

    # The switch reads the target account while holding admission on purpose:
    # the affected runs must be frozen before the target is verified, or a run
    # admitted in between would escape the stop set. Unlike a launch, this probe
    # is the switch itself, so it belongs inside the lock.
    @_account_admission
    def switch_account(self, agent, account, confirmed=None):
        self._check_launch_allowed()
        agent = canonical_agent_name(agent)
        if agent not in _ACCOUNT_AGENTS:
            raise ValueError(f"{agent} 不支持切换账号")
        if account not in self.accounts.saved_accounts(agent):
            raise KeyError(account)
        affected = [[row["session_id"], row["turn_index"]]
                    for row in self.list_sessions()
                    if row["agent"] == agent and (row["state"] in _ACTIVE or row.get("orphaned"))]
        affected.extend([key, 0] for key in self.accounts.direct_runs(agent))
        before = self.accounts.active(agent)
        slot = self.accounts.antigravity_slot() if agent == "Antigravity" else None
        # The confirmation is bound to the native slot too: a login that changed
        # since the user looked must be re-read, not overwritten. The source is
        # carried so the confirmation can name the store it is about to write.
        preview = {"agent": agent, "active": before, "account": account, "affected": affected,
                   "slot_digest": slot["digest"] if slot else "",
                   "slot_source": slot["source"] if slot else ""}
        if confirmed != preview:
            return {"switched": False, **preview}
        if before != account:
            if agent == "Codex":
                status = self.accounts.status("Codex", account, refresh=True)
                if not status.get("identity"):
                    raise ValueError("请先完成目标账号的 Codex 浏览器登录")
                identity = status["identity"]
            else:
                identity = ""
            for session_id, turn in affected:
                if turn == 0:
                    self.accounts.stop_direct_run(session_id)
                else:
                    self.stop_session_for_retry(session_id)
            if agent == "Codex":
                self.accounts.activate(account, identity)
            else:
                self.accounts.antigravity_activate(account, preview["slot_digest"])
                # The reading belonged to the login that just left the slot.
                self.accounts.cache.pop(("Antigravity", ""), None)
            self.accounts.set_active(agent, account)
        return {"switched": True, **preview, "active": account}

    # Switching the platform DeepSeek is billed to uses the same contract as
    # switching an account: same freeze, same stop set, same confirmation shape.
    @_account_admission
    def switch_endpoint(self, profile, confirmed=None):
        self._check_launch_allowed()
        if profile not in self.endpoints.profiles():
            raise KeyError(profile)
        # A platform the adapter cannot route to would leave every later dispatch
        # with no working provider, so it cannot become the active one at all.
        if not self.endpoints.executable(profile):
            raise ValueError("该平台未接入本机执行，不能设为生效平台")
        affected = [[row["session_id"], row["turn_index"]]
                    for row in self.list_sessions()
                    if row["agent"] == "DeepSeek" and (row["state"] in _ACTIVE or row.get("orphaned"))]
        affected.extend([key, 0] for key in self.accounts.direct_runs("DeepSeek"))
        before = self.endpoints.active()
        preview = {"agent": "DeepSeek", "active": before, "account": profile,
                   "affected": affected, "slot_digest": "", "slot_source": ""}
        if confirmed != preview:
            return {"switched": False, **preview}
        if before != profile:
            for session_id, turn in affected:
                if turn == 0:
                    self.accounts.stop_direct_run(session_id)
                else:
                    self.stop_session_for_retry(session_id)
            self.endpoints.set_active(profile)
        return {"switched": True, **preview, "active": profile}

    def _recover(self):
        for folder in self.root.glob("*/meta.json"):
            directory = folder.parent
            session_id = directory.name
            meta = None
            try:
                if not _SESSION_ID.fullmatch(session_id) or directory.resolve() != self.root.resolve() / session_id:
                    continue
                meta = load_json(folder)
                if meta.get("session_id") != session_id:
                    continue
                meta.setdefault("turn_index", 1)
                session = DispatchSession(directory, meta)
                if meta.get("state") in _ACTIVE:
                    try:
                        if meta.get("pid") is not None:
                            stop_recovered_process(meta["pid"], meta.get("process_identity"))
                    except (OSError, ValueError, subprocess.SubprocessError):
                        LOGGER.exception("Cannot stop recovered dispatch session %s", session_id)
                        saved_pid = meta.get("pid")
                        meta.update(
                            state="interrupted",
                            error=f"Previous dispatch process could not be stopped (PID {saved_pid}); "
                                  "manual cleanup is required",
                            pid=None, process_identity=None, orphaned=False,
                            finished_at=_now(),
                        )
                        self._save(session)
                    else:
                        self._observe(session, artifacts=False)
                        self._finish(session, "interrupted", error="Workbench restarted")
                self._sessions[session_id] = session
            except Exception as exc:
                LOGGER.exception("Cannot recover dispatch session %s: %s", session_id, exc)
                if isinstance(meta, dict):
                    self._force_recovery_interrupted(folder, meta, exc)
                    try:
                        self._sessions[session_id] = DispatchSession(directory, meta)
                    except Exception:
                        LOGGER.exception("Cannot index interrupted recovery session %s", session_id)

    @staticmethod
    def _force_recovery_interrupted(folder, meta, exc):
        """Persist a non-running recovery result even when normal finalization fails."""
        meta.update(
            state="interrupted",
            error=f"Recovery failed: {exc}; manual cleanup is required",
            pid=None, process_identity=None, orphaned=False,
            finished_at=_now(),
        )
        try:
            atomic_write_json(folder, meta)
        except Exception:
            LOGGER.exception("Cannot persist interrupted recovery state for %s", folder.parent.name)

    def _find(self, session_id):
        with self._lock:
            return self._sessions[session_id]

    def get_session(self, session_id):
        session = self._find(session_id)
        with session.lock:
            return self._session_snapshot(session)

    @staticmethod
    def _session_snapshot(session):
        meta = {key: value for key, value in session.meta.items() if key not in {"conversation", "scope_context"}}
        if "conversation" in session.meta:
            meta["structured_chat"] = True
        return copy.deepcopy(meta)

    def get_scope_context(self, session_id):
        session = self._find(session_id)
        with session.lock:
            return session.meta.get("scope_context")

    def get_settled_outcome(self, session_id):
        """Return a terminal worker/Steward outcome, or None while it runs.

        `idle` is advisory, so a caller waits for a settled state instead of
        reading raw Dispatch Session state.
        """
        return settled_outcome(self.get_session(session_id))

    @staticmethod
    def unstarted_outcome(agent, workspace_dir, error):
        """Describe a worker whose session never launched."""
        return {
            "session_id": None, "agent": agent, "state": "failed", "last_summary": "",
            "artifacts": [], "receipts": {}, "error": error,
            "workspace_dir": workspace_dir, "source_workspace_dir": workspace_dir,
            "worktree_dir": None, "merge_status": "not_started",
        }

    def list_sessions(self, *, include_closed=False, states=None):
        allowed = {str(state) for state in (states or ()) if state}
        with self._lock:
            ids = tuple(self._sessions)
        sessions = []
        for session_id in ids:
            meta = self.get_session(session_id)
            closed = meta.get("closed") is True or meta.get("state") == "closed"
            if closed and not include_closed and "closed" not in allowed:
                continue
            if allowed and meta.get("state") not in allowed:
                continue
            sessions.append(meta)
        return sessions

    def _save(self, session):
        session.meta["updated_at"] = _now()
        atomic_write_json(session.directory / "meta.json", session.meta)

    @contextmanager
    def subscribe_events(self, session_id=None, *, event_types=None):
        """Yield a thread-safe event queue, optionally filtered to one session.

        Subscribe before replaying output. Output events carry their starting
        byte offset so clients can discard overlap with the replay.
        """
        if session_id is not None:
            self._find(session_id)
        events = queue.Queue(maxsize=512)
        subscription = (session_id, event_types, events)
        with self._lock:
            self._subscribers.append(subscription)
        try:
            yield events
        finally:
            with self._lock:
                self._subscribers.remove(subscription)

    def _emit(self, session, kind, **payload):
        session_id = session.meta["session_id"]
        event = {"type": kind, "session_id": session_id,
                 "turn_index": session.meta["turn_index"], **payload}
        with self._lock:
            for target, event_types, events in self._subscribers:
                if (target is not None and target != session_id) or (event_types is not None and kind not in event_types):
                    continue
                if events.full():
                    while True:
                        try:
                            events.get_nowait()
                        except queue.Empty:
                            break
                    events.put_nowait({"type": "resync", "session_id": target})
                events.put_nowait(copy.deepcopy(event))

    @staticmethod
    def _read_tail(session, max_bytes, start=0):
        try:
            with session.log.open("rb") as log:
                end = log.seek(0, os.SEEK_END)
                offset = min(end, max(start, end - max_bytes))
                log.seek(offset)
                return offset, log.read(end - offset)
        except FileNotFoundError:
            return 0, b""

    def replay_log(self, session_id, max_bytes=65536):
        """Return (starting byte offset, raw bytes) for a reconnecting client."""
        if max_bytes < 0:
            raise ValueError("max_bytes must be nonnegative")
        session = self._find(session_id)
        with session.lock:
            return self._read_tail(session, max_bytes)

    def read_log_tail(self, session_id, max_bytes=65536):
        return self.replay_log(session_id, max_bytes)[1]

    def get_conversation(self, session_id):
        session = self._find(session_id)
        with session.lock:
            turns = copy.deepcopy(session.meta.get("conversation", []))
            if turns and session.meta["state"] in _ACTIVE:
                _, current = self._read_tail(session, 128 * 1024, session.meta.get("turn_log_offset", 0))
                turns[-1]["reply"], _, _, turns[-1]["updates"] = _chat_output(current, session.meta["agent"])
            return turns

    @property
    def stopping(self):
        return self._closed.is_set()

    def _check_launch_allowed(self):
        if self._closed.is_set():
            raise RuntimeError("Dispatch is shutting down")
        if TEST_MODE and not self._allow_test_processes:
            raise PermissionError("Test mode disables local CLI dispatch")

    @staticmethod
    def _isolate(workspace, session_id):
        parent = workspace / ".agents" / "worktrees"
        if parent.resolve() != parent:
            raise ValueError("Worktree parent must be inside the authorized workspace")
        parent.mkdir(parents=True, exist_ok=True)
        target = parent / f"wb-{session_id}"
        try:
            subprocess.run(
                ["git", "-C", str(workspace), "worktree", "add", "--detach", str(target), "HEAD"],
                check=True, capture_output=True, timeout=60,
            )
        except subprocess.SubprocessError as exc:
            raise ValueError("无法建立独立 Git 工作树，请检查仓库和提交状态。") from exc
        return target.resolve(strict=True)

    def start_session(self, agent, workspace_dir, prompt="", *, argv=None, mode="pty",
                      isolate_worktree=False, resume_argv=None, plan_mode=False,
                      plan_args=(), env=None, project_id=None, node_ids=(),
                      model=None, effort=None, conversation=False, coordination_id=None,
                      project_name=None, prompt_author=None, scope_context=None):
        """Start turn 1 and return a snapshot of its session metadata.

        Explicit argv templates may use entire-argument markers {prompt},
        {workspace_dir} and {native_session_id}. Otherwise prompts go to stdin.
        plan_args are optional trusted CLI flags for launches in plan mode.
        model/effort are optional explicit choices; empty values keep the local
        assistant configuration untouched.
        """
        self._check_launch_allowed()
        if mode not in {"pty", "headless"}:
            raise ValueError("mode must be pty or headless")
        for args in (argv, resume_argv, plan_args):
            if args is not None and (not isinstance(args, (list, tuple))
                                     or any(not isinstance(arg, str) for arg in args)):
                raise ValueError("Use string argument vectors for executable configuration")
        if not isinstance(prompt, str):
            raise ValueError("Prompt must be text")
        workspace = validate_workspace(workspace_dir)
        agent = canonical_agent_name(agent)
        if conversation and (mode != "headless" or agent not in CHAT_AGENTS):
            raise ValueError("此助手不支持卡内会话")
        needs_provider = self.needs_provider_read(agent, custom=argv is not None)
        with _launch_admission(self, agent, needs_provider) as account:
            model, effort = self.validate_options(agent, model, effort, structured=conversation,
                                                  custom=argv is not None, cached=True)
            session_id = uuid.uuid4().hex
            session_dir = self.root / session_id
            launch_args = []
            if argv is None:
                command, resume_args = pty_metadata(agent)
                executable = shutil.which(command[0]) if command and mode == "pty" else None
                if not executable:
                    _, executable = _resolve_cli_binary(agent, structured=conversation)
                if not executable:
                    if conversation:
                        raise ValueError(f"找不到 {agent} 的本地程序，请检查安装。")
                    raise FileNotFoundError(f"No executable for {agent}")
                argv = [executable]
                use_adapter = mode == "headless"
                if mode == "pty":
                    launch_args = agent_option_args(agent, model, effort, mode="pty")
                    inserted_flags = False
                    for arg in command[1:]:
                        if arg == "{prompt}" and not inserted_flags:
                            argv.extend(launch_args)
                            inserted_flags = True
                        if arg == "{prompt}" and not (prompt or plan_mode):
                            continue
                        argv.append(arg)
                    if not inserted_flags:
                        argv.extend(launch_args)
                    if resume_args and resume_argv is None:
                        resume_argv = [executable, *launch_args, *resume_args]
            else:
                if not argv:
                    raise ValueError("argv must contain an executable")
                use_adapter = False
            active_workspace = self._isolate(workspace, session_id) if isolate_worktree else workspace
            session = DispatchSession(session_dir, {
                "session_id": session_id, "agent": agent, "mode": mode,
                "workspace_dir": str(active_workspace), "source_workspace_dir": str(workspace),
                "project_id": project_id, "node_ids": list(node_ids),
                "isolate_worktree": isolate_worktree, "state": "running",
                "turn_index": 0, "created_at": _now(), "native_session_id": None,
                "receipts": {}, "artifacts": [], "argv": list(argv),
                "resume_argv": list(resume_argv or ()), "plan_args": list(plan_args),
                "launch_args": list(launch_args), "model": model, "effort": effort,
                "assistant_account": account,
                "closed": False, "use_adapter": use_adapter, "last_summary": "",
                "turn_log_offset": 0,
            }, env=None if env is None else dict(env))
            if conversation:
                session.meta["conversation"] = []
                session.meta.update(scope_context=scope_context)
            if coordination_id:
                session.meta["coordination_id"] = coordination_id
            if project_name:
                session.meta["project_name"] = project_name
            with session.lock:
                with self._lock:
                    self._check_launch_allowed()
                    self._sessions[session_id] = session
                try:
                    session_dir.mkdir(parents=True, exist_ok=False)
                    session.log.touch()
                    self._begin_turn(session, prompt, plan_mode, prompt_author)
                except BaseException:
                    with self._lock:
                        self._sessions.pop(session_id)
                    raise
                self._launch(session, resume=False)
                return self._session_snapshot(session)

    def _begin_turn(self, session, prompt, plan_mode, prompt_author=None):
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

    @staticmethod
    def _live_pty(session):
        run = session.run
        if run is None or not run.pty or run.interrupted or run.finished.is_set() or run.exit_code() is not None:
            raise RuntimeError("Dispatch session has no live terminal")
        return run

    def close_session(self, session_id):
        """Terminate a session's live PTY and hide it from the active board.

        The closed state is terminal and idempotent. A process that cannot be
        stopped keeps its saved PID/orphan marker so cancel can retry, but the
        session still leaves the default `GET /api/sessions` listing.
        """
        session = self._find(session_id)
        with session.lock:
            if session.meta.get("closed") and session.meta.get("state") == "closed":
                return copy.deepcopy(session.meta)
            run = session.run
            orphan_pid = (session.meta.get("pid")
                          if session.meta.get("orphaned") and session.meta.get("pid") else None)
            orphan_identity = session.meta.get("process_identity")
        if orphan_pid is not None:
            stop_recovered_process(orphan_pid, orphan_identity)
        if run is not None and not run.finished.is_set() and run.exit_code() is None:
            run.interrupted = True
            self._stop_run(session, run, "Close could not stop the dispatch process")
        with session.lock:
            session.meta.update(state="closed", closed=True, finished_at=_now(),
                                pid=None, process_identity=None, orphaned=False)
            self._save(session)
            self._emit(session, "state", state="closed")
            return copy.deepcopy(session.meta)

    def interrupt_session(self, session_id):
        session = self._find(session_id)
        with session.lock:
            run = session.run
            orphan_pid = (session.meta.get("pid")
                          if session.meta.get("orphaned") and session.meta.get("pid") else None)
            orphan_identity = session.meta.get("process_identity")
            if orphan_pid is None:
                if run is None or run.finished.is_set():
                    return False
                run.interrupted = True
        if orphan_pid is not None:
            if run is not None:
                run.interrupted = True
            try:
                stop_recovered_process(orphan_pid, orphan_identity)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                with session.lock:
                    session.meta.update(
                        state="interrupted", orphaned=True,
                        error=f"Orphaned dispatch PID {orphan_pid} could not be stopped ({exc}); "
                              "manual cleanup is required",
                    )
                    self._save(session)
                    self._emit(session, "state", state="interrupted")
                raise
            with session.lock:
                if session.meta.get("pid") == orphan_pid:
                    session.meta.update(pid=None, process_identity=None, orphaned=False,
                                        state="interrupted")
                    self._save(session)
                    self._emit(session, "state", state="interrupted")
            return True
        try:
            self._stop_run(session, run, "Cancel could not stop the dispatch process")
        except (OSError, subprocess.SubprocessError):
            raise
        with session.lock:
            if session.run is run and not run.finished.is_set():
                session.meta["orphaned"] = False
        return True

    def stop_session_for_retry(self, session_id):
        """Stop a live/orphaned session and wait until it is safe to relaunch."""
        session = self._find(session_id)
        with session.lock:
            active = session.meta.get("state") in _ACTIVE
            orphaned = bool(session.meta.get("orphaned") and session.meta.get("pid"))
            if not active and not orphaned:
                return False
        self.interrupt_session(session_id)
        deadline = time.monotonic() + 5
        while True:
            session = self.get_session(session_id)
            if session.get("state") not in _ACTIVE and not (
                session.get("orphaned") and session.get("pid")
            ):
                return True
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Dispatch session {session_id} did not stop for retry")
            time.sleep(0.05)

    def shutdown(self):
        """Prevent new turns, interrupt live runs, and wait for finalization."""
        with self._lock:
            self._closed.set()
            sessions = tuple(self._sessions.values())
        pending = []
        for session in sessions:
            with session.lock:
                run = session.run
            if run is None or run.finished.is_set():
                continue
            try:
                self.interrupt_session(session.meta["session_id"])
            except (OSError, subprocess.SubprocessError):
                LOGGER.exception("Cannot stop dispatch session %s during shutdown", session.meta["session_id"])
            pending.append((session, run))
        deadline = time.monotonic() + 5
        for session, run in pending:
            if not run.finished.wait(max(0, deadline - time.monotonic())):
                LOGGER.warning("Timed out draining dispatch session %s", session.meta["session_id"])
