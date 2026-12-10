"""Admit, execute, and journal WeChat collection and its follow-up."""
from __future__ import annotations

import datetime as dt
import copy
import errno
import json
import logging
import os
import re
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from collect_deadline import CollectionTimeout, TIMEOUT_DETAIL, TIMEOUT_ERROR_CODE, checkpoint, deadline
from config import DATA_DIR, RUNTIME_DIR, WECHAT_DIR
from config import _expand_path, resolve_wechat_child
from storage import atomic_write_json, load_json, safe_wechat_file
import wechat_rules
from wechat_diagnostics import configured_private_values, private_values, redact_error, redact_log
import workbench_runtime

STAGES = {
    "prepare": ("Preparation failed", 120),
    "discover": ("Session discovery failed", 300),
    "history": ("Message collection failed", 300),
    "archive": ("Archive write failed", 300),
    "attachments": ("Attachment collection failed", 300),
    "isolated": ("Isolated collection failed", 300),
    "binding": ("Attachment binding failed", 900),
    "watermark": ("Watermark write failed", 120),
    "analysis": ("Automatic analysis failed", 900),
    "brief": ("Brief generation failed", 900),
}
RUN_TIMEOUT_SECONDS = 1800
TRIGGERS = {"manual", "scheduled", "cli"}
TERMINAL = {"success", "partial", "failed", "interrupted"}
UNITS = {"sessions", "chunks", "batches", "items"}  # chunks：旧版分片分析写下的历史记录仍要能读
INTERRUPTED = "Collection ended before recording a result"
_CURRENT = ContextVar("wechat_collection", default=None)
_ACTIVE_RUN_IDS: set[str] = set()
_COLLECT_LOCK = threading.Lock()
ADMISSION_ERRORS = {
    2: ("wechat_cli_unavailable", "未配置有效的 wechat-cli 路径。"),
    3: ("wechat_collect_busy", "已有微信采集正在运行，请稍后重试。"),
    4: ("wechat_collect_disabled", "微信采集未启用。"),
}


def collection_enabled(document, preferences):
    return document.get("enabled", preferences.get("wechat")) is True


def off_model_rules(config_path):
    """不该进模型的会话名，以及归档这一层判断不了的规则条数。

    采集时「仅归档」和「不采集」的会话都不进普通归档；但改造之前采集的归档
    里仍然带着它们，而分析只看文件路径、不看内容。名单取
    `wechat_rules.effective_rules` —— 会话规则唯一的真相来源。

    归档正文里只有会话名、没有用户名，所以只有按名字写的规则能在这一层判断。
    按 ID 或关键词写的规则数出来交给调用方如实上报，而不是假装挡住了。
    """
    try:
        document = load_json(config_path) if Path(config_path).is_file() else {}
    except (OSError, ValueError):
        return set(), 0
    try:
        rules = wechat_rules.effective_rules(document)
    except ValueError:
        return set(), 0
    off_model = [rule for rule in rules if rule.get("action") in ("archive_only", "exclude")]
    labels = {rule["value"].strip().casefold() for rule in off_model
              if rule.get("match") == "name" and rule.get("value", "").strip()}
    return labels, sum(1 for rule in off_model if rule.get("match") != "name")


def _admit(config_path, preferences):
    try:
        document = load_json(config_path) if config_path.is_file() else {}
        if not isinstance(document, dict):
            return 2, None
        if not collection_enabled(document, preferences):
            return 4, None
        value = document.get("cli_path", document.get("wechat_cli"))
        if isinstance(value, str) and value.strip():
            cli = Path(_expand_path(value, DATA_DIR))
            executable = (cli.suffix.casefold() in {".exe", ".com", ".cmd", ".bat"}
                          if os.name == "nt" else os.access(cli, os.X_OK))
            if executable and cli.is_file():
                return 0, str(cli)
    except (OSError, ValueError, RuntimeError):
        pass
    return 2, None


class ArchiveLockError(Exception):
    """The archive lock could not be opened or acquired."""


def acquire_archive_lock(inbox):
    """Return an exclusively locked file, or None on contention."""
    resolve_wechat_child(inbox, ".collector.lock")
    inbox.mkdir(parents=True, exist_ok=True)
    lock = (inbox / ".collector.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lock.close()
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            return None
        raise
    return lock


@dataclass
class CollectionResult:
    code: int
    output: str = ""
    error: str = ""
    rejected: bool = False
    payload: object = field(init=False, default=None)
    parsed: bool = field(init=False, default=False)
    follow_up: object = field(init=False, default=None)

    def __post_init__(self):
        try:
            self.payload = json.loads(self.output)
        except ValueError:
            return
        self.parsed = True

    @property
    def summary(self):
        return self.payload if isinstance(self.payload, dict) else {}

    @property
    def total_messages(self):
        try:
            return int(self.summary.get("total_messages") or 0)
        except (ValueError, TypeError, OverflowError):
            return 0

    @property
    def errors_count(self):
        count = self.summary.get("errors_count")
        if isinstance(count, int):
            return count
        errors = self.summary.get("errors")
        return len(errors) if isinstance(errors, list) else 0

    @property
    def partial(self):
        return self.code == 1 and self.total_messages > 0

    @property
    def usable(self):
        return self.code == 0 or self.partial

    def run_follow_up(self, trigger, callback):
        if callback is None:
            return
        if trigger in {"manual", "scheduled"} and self.usable:
            if self.parsed:
                self.follow_up = callback({
                    **self.summary, **({"collection_partial": True} if self.partial else {}),
                })
            else:
                complete("failed")


def _rejected(code):
    return CollectionResult(code, error=ADMISSION_ERRORS[code][1], rejected=True)


def run_collection(trigger, config_path, inbox, preferences, collect, *,
                   disabled=False, follow_up=None, on_result=None, run_id=None):
    """Run the collector and any callbacks under the same lock and deadline.

    The collector receives the admitted CLI path and returns (code, stdout, stderr).
    on_result receives the interpreted result after follow-up, for admitted runs.
    """
    if disabled:
        return _rejected(4)
    admission, cli_path = _admit(config_path, preferences)
    if admission:
        return _rejected(admission)
    if not _COLLECT_LOCK.acquire(blocking=False):
        return _rejected(3)
    try:
        try:
            lock = acquire_archive_lock(inbox)
        except (OSError, ValueError) as exc:
            raise ArchiveLockError(str(exc)) from exc
        if lock is None:
            return _rejected(3)
        with lock, track(trigger, private=configured_private_values(config_path), run_id=run_id):
            result = CollectionResult(*collect(cli_path))
            if result.usable:
                mark_usable()
            if result.code != 0:
                fail_if_unreported(result.summary.get("error") or result.error
                                   or f"采集程序退出，退出码 {result.code}。")
            result.run_follow_up(trigger, follow_up)
            if on_result is not None:
                on_result(result)
        return result
    except CollectionTimeout:
        return CollectionResult(124, error=TIMEOUT_DETAIL)
    finally:
        _COLLECT_LOCK.release()


def process_start(pid: int):
    """Return an identity, an empty string for a dead process, or None if unknown."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        handle = kernel.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            return "" if ctypes.get_last_error() == 87 else None
        try:
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return ""
            times = [wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
                return f"{times[0].dwHighDateTime}:{times[0].dwLowDateTime}"
            return None
        finally:
            kernel.CloseHandle(handle)
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as stream:
                fields = stream.read().rsplit(")", 1)[1].split()
            if fields[0] in {"Z", "X"}:
                return ""
        except FileNotFoundError:
            return ""
        except (OSError, IndexError):
            return None
        try:
            with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as stream:
                return f"{stream.read().strip()}:{fields[19]}"
        except (OSError, IndexError):
            return None
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "state=", "-o", "lstart="],
            capture_output=True, text=True, timeout=2, env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    fields = result.stdout.strip().split(maxsplit=1)
    if result.returncode == 1 and not fields:
        return ""
    if len(fields) == 2 and result.returncode == 0:
        return "" if fields[0].startswith("Z") else fields[1]
    return None


class _Run:
    def __init__(self, trigger, run_id=None):
        now = workbench_runtime.clock().time()
        run_id = run_id or uuid.uuid4().hex
        self.path = RUNTIME_DIR / "wechat-collect" / f"{run_id}.json"
        self.usable = False
        self.stage_failed = False
        self.data = {
            "run_id": run_id, "trigger": trigger, "state": "running", "pid": os.getpid(),
            "process_start": process_start(os.getpid()), "started_at": now,
            "last_progress_at": now, "finished_at": None, "stages": [], "artifact_paths": [], "events": [],
        }

    def save(self):
        atomic_write_json(self.path, self.data)

    def event(self, kind, **details):
        self.data["events"].append({
            "run_id": self.data["run_id"], "kind": kind,
            "at": _timestamp(workbench_runtime.clock().time()), **copy.deepcopy(details),
        })

    @property
    def stage(self):
        return self.data["stages"][-1]

    def end_stage(self, state=None):
        if state == "failed" or self.stage["state"] == "running":
            self.stage["state"] = state or ("partial" if self.stage_failed else "success")
            self.event("stage_finished", **self.stage)


@contextmanager
def track(trigger, *, private=(), run_id=None):
    """Journal an admitted run. The caller holds the OS lock until this exits."""
    for path, saved in _records():
        try:
            if saved["state"] != "running":
                continue
            # Owning the shared lock also recovers a failed terminal write in this process.
            _mark_interrupted(saved)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        atomic_write_json(path, saved)
    run = _Run(trigger, run_id)
    token = _CURRENT.set(run)
    run_id = run.data["run_id"]
    _ACTIVE_RUN_IDS.add(run_id)
    budget = deadline.set(workbench_runtime.clock().monotonic() + RUN_TIMEOUT_SECONDS)
    privacy = private_values.set(private)
    try:
        run.event("collection_started", trigger=trigger)
        begin("prepare")
        yield
        checkpoint()
    except CollectionTimeout:
        if run.data["stages"]:
            run.stage.update(state="interrupted", error_code=TIMEOUT_ERROR_CODE, error_detail=TIMEOUT_DETAIL)
            run.event("stage_finished", **run.stage)
        run.data.update(state="interrupted", error_code=TIMEOUT_ERROR_CODE, error_detail=TIMEOUT_DETAIL)
        raise
    except BaseException as exc:
        if run.data["stages"]:
            _stage_error(run, exc)
            run.end_stage("failed")
        raise
    finally:
        deadline.reset(budget)
        try:
            run.end_stage()
            failed = next((row for row in reversed(run.data["stages"])
                           if row["state"] in {"partial", "failed"}), None)
            if failed and run.data["state"] != "interrupted":
                specific = next((row for row in reversed(run.data["stages"])
                                 if row.get("error_detail")), failed)
                run.data.update(error_code=specific.get("error_code"),
                                error_detail=specific.get("error_detail"))
            if run.data["state"] != "interrupted":
                run.data["state"] = ("partial" if run.usable else "failed") if failed else "success"
            run.data["finished_at"] = workbench_runtime.clock().time()
            run.event("collection_finished", **{
                key: run.data[key] for key in ("state", "error_code", "error_detail", "outcomes")
                if key in run.data
            })
            try:
                run.save()
            except OSError as exc:
                logging.getLogger(__name__).warning("WeChat collection %s status write failed: %s",
                                                   run_id, redact_error(exc))
        finally:
            _ACTIVE_RUN_IDS.remove(run_id)
            _CURRENT.reset(token)
            private_values.reset(privacy)


def begin(stage, *, unit=None, total=None):
    checkpoint()
    run = _CURRENT.get()
    if run is None:
        return
    if run.data["stages"]:
        run.end_stage()
    run.stage_failed = False
    now = workbench_runtime.clock().time()
    run.data["stages"].append({
        "stage": stage, "state": "running", "started_at": now,
        "progress": ({"unit": unit, "total": total, "completed": 0, "failed": 0}
                     if unit is not None else None),
    })
    run.data["last_progress_at"] = now
    run.event("stage_started", **run.stage)
    run.save()


def _stage_error(run, detail=None):
    stage = run.stage
    stage["error_code"] = f"{stage['stage']}_failed"
    if detail and (clean := redact_error(detail)):
        stage["error_detail"] = clean


def advance(*, failed=False, error_detail=None):
    checkpoint()
    run = _CURRENT.get()
    if run is None:
        return
    progress = run.stage["progress"]
    if progress is not None:
        progress["completed"] += 1
        progress["failed"] += int(failed)
    if failed:
        run.stage_failed = True
        _stage_error(run, error_detail)
    run.data["last_progress_at"] = workbench_runtime.clock().time()
    run.event("stage_progress", **run.stage)
    run.save()


def set_progress(unit, total):
    checkpoint()
    run = _CURRENT.get()
    if run is not None:
        run.stage["progress"] = {"unit": unit, "total": total, "completed": 0, "failed": 0}
        run.data["last_progress_at"] = workbench_runtime.clock().time()
        run.event("stage_progress", **run.stage)
        run.save()


def heartbeat():
    checkpoint()
    run = _CURRENT.get()
    if run is not None:
        run.data["last_progress_at"] = workbench_runtime.clock().time()
        run.save()


def complete(state="success", *, error_detail=None):
    checkpoint()
    run = _CURRENT.get()
    if run is None:
        return
    if state in {"partial", "failed"}:
        _stage_error(run, error_detail)
    run.end_stage("partial" if state == "success" and run.stage_failed else state)
    run.data["last_progress_at"] = workbench_runtime.clock().time()
    run.save()


def skip(stage, *, reason=None):
    """Start and immediately close a stage as skipped without failing the run."""
    run = _CURRENT.get()
    if run is None:
        begin(stage)
        return
    if run.stage["stage"] != stage or run.stage["state"] != "running":
        begin(stage)
    if reason:
        run.stage["skip_reason"] = redact_error(reason)
    complete("skipped")


def mark_usable():
    checkpoint()
    run = _CURRENT.get()
    if run is not None:
        run.usable = True


def current_run_id():
    """Return this run's 32-hex ID, or None outside an admitted run."""
    run = _CURRENT.get()
    return run.data["run_id"] if run is not None else None


def archive_stamp(end):
    """Minute-precision archive name; two runs in the same minute get a suffix."""
    return f"{end:%Y-%m-%d_%H%M}"


def _artifact_paths(record):
    paths = record.get("artifact_paths")
    if not isinstance(paths, list):
        return []
    allowed = re.compile(
        r"\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?"
        r"(?:_wechat_raw\.(?:md|json)|_attachments\.md|_wechat_raw_proposals\.json)"
    )
    return list(dict.fromkeys(
        path for path in paths if isinstance(path, str) and allowed.fullmatch(path)
        and safe_wechat_file(WECHAT_DIR / path, WECHAT_DIR)
    ))


def record_artifacts(*paths):
    checkpoint()
    run = _CURRENT.get()
    if run is not None:
        for path in paths:
            try:
                relative = Path(path).relative_to(WECHAT_DIR)
            except ValueError:
                continue
            run.data["artifact_paths"].append(relative.as_posix())
        run.data["artifact_paths"] = _artifact_paths(run.data)
        run.event("artifacts_recorded", artifact_paths=run.data["artifact_paths"])
        try:
            run.save()
        except OSError as exc:
            logging.getLogger(__name__).warning("WeChat collection %s artifact record failed: %s",
                                               run.data["run_id"], redact_error(exc))


def record_outcomes(**outcomes):
    checkpoint()
    run = _CURRENT.get()
    if run is not None:
        run.data["outcomes"] = redact_log(outcomes)


def fail_if_unreported(error_detail=None):
    checkpoint()
    run = _CURRENT.get()
    if run is not None and not run.stage_failed and not any(row["state"] in {"failed", "partial"}
                                  for row in run.data["stages"]):
        complete("failed", error_detail=error_detail)


def _record(path):
    if not re.fullmatch(r"[0-9a-f]{32}", path.stem) or path.is_symlink():
        return None
    try:
        record = load_json(path)
        if (record["run_id"] == path.stem and record["trigger"] in TRIGGERS
                and record["state"] in TERMINAL | {"running"} and record["stages"]):
            return record
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _records():
    for path in (RUNTIME_DIR / "wechat-collect").glob("*.json"):
        if (record := _record(path)) is not None:
            yield path, record


def _interrupted(record):
    pid = record["pid"]
    if type(pid) is not int or not 0 < pid < 2**32:
        return True
    if pid == os.getpid() and record["run_id"] not in _ACTIVE_RUN_IDS:
        return True
    current = process_start(pid)
    return current == "" or (current is not None and record["process_start"] not in (None, current))


def _mark_interrupted(record):
    stage = record["stages"][-1]
    if stage["state"] == "running":
        stage["state"] = "interrupted"
    record.update(state="interrupted", finished_at=record["last_progress_at"])
    if isinstance(events := record.get("events"), list):
        events.append({"kind": "collection_finished", "run_id": record["run_id"],
                       "state": "interrupted", "at": _timestamp(record["finished_at"])})


def _timestamp(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat(timespec="milliseconds")


def _error_fields(row, private):
    codes = {f"{stage}_failed" for stage in STAGES} | {TIMEOUT_ERROR_CODE}
    code = row.get("error_code")
    return {"error_code": code if isinstance(code, str) and code in codes else None,
            "error_detail": redact_error(row.get("error_detail"), private=private) or None}


def _public_run(record, now, private):
    state = record["state"]
    stages = []
    for row in record["stages"]:
        name, result = row["stage"], row["state"]
        if name not in STAGES or result not in TERMINAL | {"running", "skipped"}:
            raise ValueError("Invalid WeChat collection stage")
        progress = row["progress"]
        if progress is not None:
            if progress["unit"] not in UNITS:
                raise ValueError("Invalid WeChat collection progress unit")
            counts = {key: progress[key] for key in ("completed", "total", "failed")}
            if any(type(value) is not int or value < 0 for value in counts.values()):
                raise ValueError("Invalid WeChat collection counts")
            progress = {"unit": progress["unit"], **counts}
        stages.append({"stage": name, "state": result, "started_at": _timestamp(row["started_at"]),
                       "progress": progress, "skip_reason": redact_error(row.get("skip_reason") or "", private=private),
                       **_error_fields(row, private)})
    last = stages[-1]
    if state == "running" and now - record["last_progress_at"] >= STAGES[last["stage"]][1]:
        state = "stalled"
    errors = [STAGES[row["stage"]][0] for row in stages if row["state"] in {"partial", "failed"}]
    error = INTERRUPTED if state == "interrupted" else "; ".join(dict.fromkeys(errors))[:240]
    fields = _error_fields(record, private)
    if not fields["error_detail"] and state in {"partial", "failed"}:
        specific = next((row for row in reversed(stages) if row["error_detail"]), None)
        if specific:
            fields = {key: specific[key] for key in fields}
    finished = record.get("finished_at") if state in TERMINAL else None
    if finished is None and state in TERMINAL:
        finished = record["last_progress_at"]
    end = now if finished is None else finished
    return {
        "run_id": record["run_id"], "trigger": record["trigger"], "state": state,
        "stage": last["stage"], "started_at": _timestamp(record["started_at"]),
        "stage_started_at": last["started_at"], "last_progress_at": _timestamp(record["last_progress_at"]),
        "elapsed_seconds": int(max(0, end - record["started_at"])),
        "finished_at": _timestamp(finished) if finished is not None else None,
        "artifact_paths": _artifact_paths(record),
        "outcomes": record.get("outcomes"),
        "progress": last["progress"], "stages": stages, "error": fields["error_detail"] or error or None,
        **fields,
    }


def _read_run(path, record, now, private):
    if record["state"] == "running" and _interrupted(record):
        if record["pid"] == os.getpid():
            # A terminal write may have landed after our first read.
            record = load_json(path)
        if record["state"] == "running":
            _mark_interrupted(record)
    return _public_run(record, now, private), record


def diagnostics(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        return None
    path = RUNTIME_DIR / "wechat-collect" / f"{run_id}.json"
    record = _record(path)
    if record is None:
        return None
    private = configured_private_values(DATA_DIR / "config" / "wechat.json")
    try:
        run, record = _read_run(path, record, workbench_runtime.clock().time(), private)
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, OSError):
        return None
    events = record.get("events")
    if not isinstance(events, list) or not events:
        events = [{"kind": "stage_snapshot", "at": stage["started_at"], **stage}
                  for stage in run["stages"]]
    return redact_log({"run": run, "events": [
        {**event, "run_id": run_id} for event in events if isinstance(event, dict)
    ]}, private=private)


def status(limit=10):
    now = workbench_runtime.clock().time()
    active, recent = [], []
    private = configured_private_values(DATA_DIR / "config" / "wechat.json")
    for path, record in _records():
        try:
            public, record = _read_run(path, record, now, private)
            group = active if public["state"] in {"running", "stalled"} else recent
            group.append((record["started_at"], record["run_id"], public))
        except (KeyError, TypeError, ValueError, IndexError, OverflowError, OSError):
            continue
    active.sort(reverse=True)
    recent.sort(reverse=True)
    return {"ok": True, "active_runs": [row[2] for row in active],
            "last_run": recent[0][2] if recent else None,
            "recent_runs": [row[2] for row in recent[:limit]]}
