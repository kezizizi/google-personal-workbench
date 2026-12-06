"""
Google 日历 / Google Tasks / Google Drive 双向同步与缓存聚合服务。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import tempfile
import threading
import time
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import google_health
import google_oauth
from google_card_sync import NOTE_FIELDS, apply_card_source_write, google_item_path, patch_note_fields, shared_event_notes

from config import (
    CACHE_LOCK,
    DRIVE_ENABLED,
    GOOGLE_ENABLED,
    effective_time_zone,
    normalize_schedule_time,
    workbench_now,
    CALENDARS,
    DISPATCH_LOGS_DIR,
    HANDOFF_DIR,
    DRIVE_IDS,
    DRIVE_ROOT_NAME,
    DRIVE_SYNC_LOCK,
    DRIVE_SYNC_STATUS,
    GOOGLE_CACHE,
    google_sync_config_error,
    uses_google_oauth,
    GTASKS_CLI,
    LIST_COLORS,
    LOGGER,
    PROJECTS_JSON,
    PROJECTS_SAMPLE_JSON,
    PROJECTS_MD,
    PYTHON_EXE,
    REMOTE_CACHE_JSON,
    SOURCE_SYNC_LOCK,
    SOURCE_SYNC_STATUS,
    STATE_LOCK,
    SYNC_ERRORS,
    TEST_MODE,
    get_gcalendar_bin,
    get_gdrive_bin,
    google_available,
    google_tasks_available,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from storage import (
    atomic_write_json,
    atomic_write_text,
    format_structured_notes,
    load_json,
    load_all_attachments,
    merge_projects_docs,
    prune_deleted_projects,
    reconcile_drive_card_fields,
    read_state_bytes,
    render_projects_markdown,
)


_DRIVE_DEBOUNCE_LOCK = threading.Lock()
_DRIVE_SYNC_PENDING = False
_DRIVE_SYNC_GEN = 0
_LAST_UPLOADED_HASHES: Dict[tuple, str] = {}
_OAUTH_DRIVE_IDS: Dict[str, str] = {}
_OAUTH_DRIVE_CONTEXT = None
LOCAL_SCHEDULES_JSON = PROJECTS_JSON.parent / "local_schedules.json"


def drive_context(gdrive_bin):
    if gdrive_bin != "workbench-drive":
        return ("legacy", DRIVE_IDS.get("workbench_root")), DRIVE_IDS

    from google_oauth import AUTH_GENERATION
    from onboarding import settings

    global _OAUTH_DRIVE_CONTEXT
    root = settings()["google"]["drive"]
    context = ("oauth", root, AUTH_GENERATION)
    if _OAUTH_DRIVE_CONTEXT != context:
        _OAUTH_DRIVE_IDS.clear()
        _OAUTH_DRIVE_IDS["workbench_root"] = root
        _OAUTH_DRIVE_CONTEXT = context
    return context, _OAUTH_DRIVE_IDS

_GOOGLE_FETCH_LOCK = threading.Lock()
_GOOGLE_FETCH_EVENT: Optional[threading.Event] = None

_RETRYABLE_PATTERNS = (
    "quota", "403", "429", "500", "502", "503", "504",
    "timeout", "timed out", "tls", "eof", "connection", "reset", "network",
)


def _is_retryable_output(out: str, err: str) -> bool:
    combined = f"{err} {out}".lower()
    return any(k in combined for k in _RETRYABLE_PATTERNS)


def _file_sha256(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(read_state_bytes(path)).hexdigest()


def _iso_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    return 0.0


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_remote_cache_from_disk() -> None:
    if TEST_MODE or not REMOTE_CACHE_JSON.exists():
        return
    try:
        data = load_json(REMOTE_CACHE_JSON)
    except Exception as exc:
        LOGGER.warning("读取磁盘远端缓存失败: %s", exc)
        return
    if not isinstance(data, dict):
        return
    with CACHE_LOCK:
        g = data.get("google")
        if isinstance(g, dict):
            GOOGLE_CACHE["fetched_at"] = float(g.get("fetched_at") or 0.0)
            GOOGLE_CACHE["calendar_events"] = list(g.get("calendar_events") or [])
            status = g.get("calendar_fetch_status")
            GOOGLE_CACHE["calendar_fetch_status"] = (
                {str(key): value is True for key, value in status.items()}
                if isinstance(status, dict) else {}
            )
            deleted_ids = g.get("deleted_calendar_ids")
            GOOGLE_CACHE["deleted_calendar_ids"] = (
                list(dict.fromkeys(str(item) for item in deleted_ids if item))
                if isinstance(deleted_ids, list) else []
            )
            td = g.get("tasks_data")
            if isinstance(td, dict):
                items = _normalize_task_items(list(td.get("items") or []))
                GOOGLE_CACHE["tasks_data"] = {
                    "counts": _recompute_task_counts(items),
                    "items": items,
                }
            tokens = g.get("sync_tokens")
            GOOGLE_CACHE["deleted_tasks"] = [
                tuple(row) for row in (g.get("deleted_tasks") or [])
                if isinstance(row, (list, tuple)) and len(row) == 2 and all(isinstance(v, str) for v in row)
            ]
            if isinstance(tokens, dict):
                GOOGLE_CACHE["sync_tokens"] = {
                    "calendar": {str(k): str(v) for k, v in (tokens.get("calendar") or {}).items()
                                 if isinstance(v, str) and v},
                    "tasks": str(tokens.get("tasks") or ""),
                }
            GOOGLE_CACHE["warnings"] = list(g.get("warnings") or [])


def save_remote_cache_to_disk() -> None:
    if not google_available():
        return
    with CACHE_LOCK:
        snap = {
            "version": 1,
            "saved_at": time.time(),
            "google": {
                "fetched_at": float(GOOGLE_CACHE.get("fetched_at") or 0.0),
                "calendar_events": [dict(e) for e in (GOOGLE_CACHE.get("calendar_events") or [])],
                "calendar_fetch_status": dict(GOOGLE_CACHE.get("calendar_fetch_status") or {}),
                "deleted_calendar_ids": list(GOOGLE_CACHE.get("deleted_calendar_ids") or []),
                    "deleted_tasks": list(GOOGLE_CACHE.get("deleted_tasks") or []),
                "tasks_data": {
                    "counts": dict((GOOGLE_CACHE.get("tasks_data") or {}).get("counts") or {}),
                    "items": [dict(t) for t in ((GOOGLE_CACHE.get("tasks_data") or {}).get("items") or [])],
                },
                "sync_tokens": {
                    "calendar": dict((GOOGLE_CACHE.get("sync_tokens") or {}).get("calendar") or {}),
                    "tasks": str((GOOGLE_CACHE.get("sync_tokens") or {}).get("tasks") or ""),
                },
                "warnings": list(GOOGLE_CACHE.get("warnings") or []),
            },
        }
    try:
        atomic_write_json(REMOTE_CACHE_JSON, snap)
    except Exception as exc:
        LOGGER.warning("写入磁盘远端缓存失败: %s", exc)


def get_cached_google_data() -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str], float]:
    with CACHE_LOCK:
        events = [dict(e) for e in (GOOGLE_CACHE.get("calendar_events") or [])]
        raw_td = GOOGLE_CACHE.get("tasks_data") or {}
        tasks_data = {
            "counts": dict(raw_td.get("counts") or {}),
            "items": [dict(t) for t in (raw_td.get("items") or [])],
        }
        warnings = list(GOOGLE_CACHE.get("warnings") or [])
        fetched_at = float(GOOGLE_CACHE.get("fetched_at") or 0.0)
    return events, tasks_data, warnings, fetched_at


def _task_is_completed(task: Dict[str, Any]) -> bool:
    return isinstance(task, dict) and str(task.get("status") or "").strip().lower() in {"completed", "done"}


def _normalize_task_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep completed tasks for card reconciliation but out of active buckets."""
    normalized: List[Dict[str, Any]] = []
    for task in items:
        row = dict(task) if isinstance(task, dict) else task
        if isinstance(row, dict) and _task_is_completed(row):
            row["bucket"] = "completed"
        normalized.append(row)
    return normalized


def _recompute_task_counts(items: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {
        "overdue": 0,
        "today": 0,
        "next_48h": 0,
        "within_7d": 0,
        "within_14d": 0,
        "no_due": 0,
    }
    for t in items:
        if _task_is_completed(t):
            continue
        b = str(t.get("bucket") or "no_due")
        if b in {"completed", "done"}:
            continue
        counts[b] = counts.get(b, 0) + 1
    return counts


def _bucket_for_due_date(due_str: Optional[str]) -> Tuple[str, Optional[str]]:
    raw = (due_str or "").strip()
    if not raw:
        return "no_due", None
    date_part = raw[:10]
    try:
        due_date = dt.date.fromisoformat(date_part)
    except ValueError:
        return "no_due", None
    today = workbench_now().date()
    delta = (due_date - today).days
    if delta < 0:
        return "overdue", date_part
    if delta == 0:
        return "today", date_part
    if delta <= 2:
        return "next_48h", date_part
    if delta <= 7:
        return "within_7d", date_part
    return "within_14d", date_part


def _compute_event_time_fields(raw_start: str) -> Tuple[str, str, str]:
    s = (raw_start or "").strip()
    if not s:
        return "", "全天", ""
    if len(s) == 10:
        return s, "全天", s
    date_key = s[:10]
    local_time_label = "全天"
    sort_ts = date_key
    try:
        parsed = dt.datetime.fromisoformat(normalize_schedule_time(s))
        local_dt = parsed.astimezone(effective_time_zone())
        date_key = local_dt.strftime("%Y-%m-%d")
        local_time_label = local_dt.strftime("%H:%M")
        sort_ts = local_dt.isoformat()
    except Exception:
        pass
    return date_key, local_time_label, sort_ts


def patch_google_cache_task_complete(task_id: str) -> None:
    if TEST_MODE or not task_id:
        return
    with CACHE_LOCK:
        td = GOOGLE_CACHE.get("tasks_data") or {"counts": {}, "items": []}
        items = [t for t in (td.get("items") or []) if t.get("id") != task_id]
        td["items"] = items
        td["counts"] = _recompute_task_counts(items)
        GOOGLE_CACHE["tasks_data"] = td


def patch_google_cache_item_update(
    kind: str,
    item_id: str,
    title: Optional[str] = None,
    notes: Optional[str] = None,
    due_at: Optional[str] = None,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    location: Optional[str] = None,
    status: Optional[str] = None,
    *,
    container_id: Optional[str] = None,
) -> None:
    if TEST_MODE or not item_id:
        return
    with CACHE_LOCK:
        if kind == "event":
            events = GOOGLE_CACHE.get("calendar_events") or []
            changed = False
            for e in events:
                if e.get("id") == item_id and (container_id is None or e.get("cal_id") == container_id):
                    if title:
                        e["summary"] = title
                    if notes is not None:
                        e["description"] = str(notes)
                    if location is not None:
                        e["location"] = str(location)
                    eff_start = (start_at or due_at or "").strip()
                    if eff_start:
                        date_key, time_label, sort_ts = _compute_event_time_fields(eff_start)
                        e["raw_start"] = eff_start
                        e["date"] = date_key
                        e["time_label"] = time_label
                        e["sort_ts"] = sort_ts
                    if end_at:
                        e["raw_end"] = end_at.strip()
                    changed = True
            if changed:
                events.sort(key=lambda x: x.get("sort_ts") or "")
        elif kind == "task":
            td = GOOGLE_CACHE.get("tasks_data") or {"counts": {}, "items": []}
            items = td.get("items") or []
            changed = False
            for t in items:
                if t.get("id") == item_id and (container_id is None or t.get("list_id") == container_id):
                    if title:
                        t["summary"] = title
                    if notes is not None:
                        t["notes"] = str(notes)
                    if due_at is not None:
                        bucket, due_d = _bucket_for_due_date(due_at)
                        t["due_date"] = due_d
                        t["bucket"] = "completed" if t.get("status") == "completed" else bucket
                    if status:
                        t["status"] = status
                        if status != "completed":
                            t["completed_at"] = ""
                            t["bucket"] = _bucket_for_due_date(t.get("due_date"))[0]
                        else:
                            t["bucket"] = "completed"
                    changed = True
            if changed:
                td["counts"] = _recompute_task_counts(items)


def patch_google_cache_item_add(kind: str, item: Dict[str, Any], *, update: bool = False) -> None:
    if TEST_MODE or kind not in {"event", "task"} or not isinstance(item, dict) or not item.get("id"):
        return
    with CACHE_LOCK:
        row = dict(item, _added_at=time.time())
        if kind == "event":
            items = GOOGLE_CACHE.setdefault("calendar_events", [])
            container_field = "cal_id"
            if row.get("raw_start") and not row.get("time_label"):
                dk, tl, st = _compute_event_time_fields(str(row["raw_start"]))
                row["date"] = row.get("date") or dk
                row["time_label"] = tl
                row["sort_ts"] = row.get("sort_ts") or st
        else:
            td = GOOGLE_CACHE.setdefault("tasks_data", {"counts": {}, "items": []})
            items = td.setdefault("items", [])
            container_field = "list_id"
            bucket, due_d = _bucket_for_due_date(row.get("due_date"))
            row["bucket"] = "completed" if _task_is_completed(row) else (row.get("bucket") or bucket)
            if due_d is not None:
                row["due_date"] = due_d
        existing = next((entry for entry in items if entry.get("id") == row["id"]
                         and entry.get(container_field) == row.get(container_field)), None)
        if existing is None:
            items.append(row)
        elif update:
            row.pop("bound_project_id", None)
            existing.update(row)
        else:
            return
        if kind == "event":
            items.sort(key=lambda entry: entry.get("sort_ts") or "")
        else:
            td["counts"] = _recompute_task_counts(items)


@dataclass(frozen=True)
class GoogleScheduleWriteResult:
    sync_state: str
    item_id: str = ""
    container_id: str = ""
    container_name: str = ""
    error: str = ""


def _schedule_write_rejected(rc: int, err: str) -> bool:
    """Recognize evidence that the command could not apply the write."""
    if rc == 2 and "unrecognized arguments" in err:
        return True
    if rc == 1 and re.search(r"(?m)^unknown flag: --[\w-]+\s*$", err):
        return True
    if rc == 1 and err == "Google Tasks list unavailable.":
        return True
    return rc == 1 and bool(re.match(
        r"(?:ERROR: HTTP (?:400|401|403|404) (?:POST|PATCH)\b"
        r"|Google API request failed \((?:400|401|403|404)\)(?::|\s*$))", err.lstrip()))


def write_google_schedule(request: Dict[str, Any], *, remote_id: str = "",
                          timeout: int = 25) -> GoogleScheduleWriteResult:
    """Execute one Schedule Source write and decode the adapter acknowledgment."""
    kind = request["kind"]
    container_id, container_name = request["container_id"], request["container_name"]
    if kind == "event":
        calendar = get_gcalendar_bin()
        if not calendar:
            return GoogleScheduleWriteResult("pending_remote", error="Google 日历未启用")
        cmd = [calendar, "mutate", "update" if remote_id else "create"]
        if remote_id:
            cmd.append(remote_id)
        start = request["due_at"]
        cmd += ["--cal", container_id, "--summary", request["name"], "--start", start,
                "--end", request["end_at"], "--description", request["notes"],
                "--location", request["location"], "--json"]
        if len(start) == 10:
            cmd.append("--all-day")
        elif uses_google_oauth() and (zone := getattr(effective_time_zone(), "key", None)):
            cmd.extend(["--time-zone", zone])
    else:
        if not google_tasks_available():
            return GoogleScheduleWriteResult("pending_remote", error="Google Tasks 未启用")
        cmd = [PYTHON_EXE, str(GTASKS_CLI), "update" if remote_id else "add", "--list", container_id]
        if remote_id:
            cmd.extend(["--task-id", remote_id])
        cmd += ["--title", request["name"], "--due", str(request["due_at"]).strip()[:10],
                "--notes", request["notes"]]
        if uses_google_oauth():
            cmd.append("--existing-list")
    try:
        rc, out, err = run_cmd(cmd, timeout=timeout)
    except OSError:
        return GoogleScheduleWriteResult("remote_unknown", error="无法确认 Google 写入")
    if rc != 0:
        state = "pending_remote" if _schedule_write_rejected(rc, err) else "remote_unknown"
        return GoogleScheduleWriteResult(state, error=err.strip()[:160] or "Google 未确认写入")
    try:
        response = json.loads(out)
    except (TypeError, ValueError):
        response = None
    item_id = response.get("id") if isinstance(response, dict) else None
    if not isinstance(item_id, str) or not item_id.strip() or (remote_id and item_id.strip() != remote_id):
        return GoogleScheduleWriteResult("remote_unknown", error="Google 未确认写入")
    if kind == "task":
        list_id, list_title = response.get("list_id"), response.get("list_title")
        if isinstance(list_id, str) and list_id.strip():
            container_id = list_id.strip()
        if isinstance(list_title, str) and list_title.strip():
            container_name = list_title
    return GoogleScheduleWriteResult("synced", item_id.strip(), container_id, container_name)


def schedule_row_from_record(record: Dict[str, Any]) -> Dict[str, Any]:
    kind = record.get("kind")
    row = {"id": record.get("item_id"), "summary": record.get("name", ""), "kind": kind,
           "bound_project_id": None}
    if kind == "event":
        row.update(cal_id=record.get("container_id", ""), cal_name=record.get("container_name", ""),
                   raw_start=record.get("due_at", ""), raw_end=record.get("end_at", ""),
                   location=record.get("location", ""), description=record.get("notes", ""))
    else:
        row.update(list_id=record.get("container_id", ""), list_title=record.get("container_name", ""),
                   due_date=record.get("due_at", ""), notes=record.get("notes", ""))
        if record.get("status"):
            row["status"] = record["status"]
    return row


def project_google_schedule_write(record: Dict[str, Any], *, update: bool = False) -> Dict[str, Any]:
    row = schedule_row_from_record(record)
    try:
        patch_google_cache_item_add(record["kind"], row, update=update)
        save_remote_cache_to_disk()
    except (OSError, ValueError, KeyError):
        LOGGER.warning("Could not project the confirmed Google Schedule Source write into the cache")
    return row


def _drive_json(gdrive_bin: str, *args: str) -> Any:
    rc, out, err = run_cmd([gdrive_bin, *args, "--json"], timeout=35)
    if rc:
        raise RuntimeError((err or out).strip()[:120] or "Drive CLI 请求失败")
    return json.loads(out)


def _drive_child(gdrive_bin: str, parent: str, name: str, folder: bool) -> str:
    rows = _drive_json(gdrive_bin, "readonly", "ls", parent)
    if isinstance(rows, dict):
        rows = rows["files"]
    matches = [
        row["id"] for row in rows
        if row.get("name") == name and not row.get("trashed")
        and (row.get("mimeType") == "application/vnd.google-apps.folder") == folder
    ]
    if len(matches) > 1:
        raise RuntimeError(f"Drive 存在多个同名项目 {name}，请在配置中指定 ID")
    return matches[0] if matches else ""


def _drive_folder(gdrive_bin: str, key: str, parent: str, name: str, create: bool) -> str:
    _, ids = drive_context(gdrive_bin)
    folder = ids.get(key) or _drive_child(gdrive_bin, parent, name, folder=True)
    if not folder and create:
        folder = _drive_json(gdrive_bin, "mutate", "mkdir", name, "--parent", parent)["id"]
    if folder:
        ids[key] = folder
    return folder


def _drive_subfolder(gdrive_bin: str, key: str, name: str, create: bool = True) -> str:
    _, ids = drive_context(gdrive_bin)
    if ids.get(key):
        return ids[key]
    root = _drive_folder(gdrive_bin, "workbench_root", "root", DRIVE_ROOT_NAME, create)
    return _drive_folder(gdrive_bin, key, root, name, create) if root else ""


def _drive_project_id(gdrive_bin: str, name: str) -> str:
    _, ids = drive_context(gdrive_bin)
    if ids.get(name):
        return ids[name]
    parent = _drive_subfolder(gdrive_bin, "state_folder", "01_state", create=False)
    if not parent:
        return ""
    file_id = _drive_child(gdrive_bin, parent, name, folder=False)
    if file_id:
        ids[name] = file_id
    return file_id


def _upload_project_file(gdrive_bin: str, local_path: Path) -> Tuple[int, str, str]:
    name = local_path.name
    file_id = _drive_project_id(gdrive_bin, name)
    if file_id:
        return _update_drive_file_with_retry(gdrive_bin, file_id, local_path)
    parent = _drive_subfolder(gdrive_bin, "state_folder", "01_state")
    _, ids = drive_context(gdrive_bin)
    ids[name] = _drive_json(gdrive_bin, "mutate", "upload", str(local_path), "--parent", parent)["id"]
    return 0, "", ""


def _upload_shareable_state(gdrive_bin: str, path: Path) -> Tuple[int, str, str]:
    if path not in (PROJECTS_JSON, PROJECTS_MD):
        return _upload_project_file(gdrive_bin, path)
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        projects = doc.get("projects") or []
        doc["projects"] = [_shareable_card(card) for card in projects if not card.get("local_card_only")]
        content = render_projects_markdown(doc) if path == PROJECTS_MD else json.dumps(doc, ensure_ascii=False, indent=2)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        export = Path(directory) / path.name
        export.write_text(content, encoding="utf-8")
        return _upload_project_file(gdrive_bin, export)


def _shareable_card(card):
    local_fields = {"workspace_dir", "local_file_path", "local_schedule", "attachments", "drive_conflicts", "drive_resolutions",
                    "import_progress", "last_wechat_auto", "wechat_auto"}
    exported = {key: value for key, value in card.items() if key not in local_fields}
    cloud_files = [row for row in (card.get("drive_attachments") or []) if isinstance(row, dict) and row.get("file_id")]
    if cloud_files:
        by_ref = {row["local_ref"]: row for row in cloud_files if row.get("local_ref")}
        local_files = [by_ref[ref] for path in card.get("attachments") or [] if (ref := _attachment_ref(path)) in by_ref]
        known = {row["file_id"] for row in by_ref.values()}
        bindings = [row for row in card.get("attachment_bindings", []) if row.get("file_id") not in known]
        exported["attachment_bindings"] = [*bindings, *[
            {"file_id": row["file_id"], "name": row["name"]} for row in local_files
        ]]
        exported["drive_attachments"] = [{key: value for key, value in row.items() if key != "local_ref"} for row in cloud_files]
    source = exported.get("linked_source")
    if isinstance(source, dict):
        exported["linked_source"] = {key: value for key, value in source.items()
                                    if key not in {"last_remote_notes", "pending_fields", "write_error",
                                                   "write_conflicts", "reopen_remote_pending", "last_synced_at",
                                                   "remote_completed", "source_deleted", "calendar_event_deleted",
                                                   "calendar_event_deleted_at"}}
    return exported


def _attachment_ref(path):
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()


def apply_drive_attachment_bindings(card, bindings):
    refs = {row["file_id"]: row["local_ref"] for row in card.get("drive_attachments", [])
            if row.get("file_id") and row.get("local_ref")}
    paths = {_attachment_ref(path): path for path in card.get("attachments", [])}
    ordered = [paths[ref] for row in bindings if (ref := refs.get(row.get("file_id"))) in paths]
    owned_refs = set(refs.values())
    card["attachments"] = [*ordered, *(path for ref, path in paths.items() if ref not in owned_refs)]
    card["attachment_bindings"] = bindings


def reconcile_drive_cards(*, upload):
    """Merge before writing, and require a conditional write of the known Drive revision."""
    gdrive_bin = get_gdrive_bin()
    if TEST_MODE or not gdrive_bin or not uses_google_oauth():
        return {"state": "failed", "error": "卡片同步需要 Google Drive OAuth"}
    with DRIVE_SYNC_LOCK:
        file_id = _drive_project_id(gdrive_bin, PROJECTS_JSON.name)
        if not file_id:
            return {"state": "skipped", "error": "请先在手动同步中推送一次卡片状态"}
        path = "/files/" + quote(file_id, safe="")
        baseline_name = "drive-cards-" + hashlib.sha256(file_id.encode()).hexdigest()[:16] + ".json"
        baseline_path = PROJECTS_JSON.parent / baseline_name
        body, etag = google_oauth.call("drive", "GET", path, {"alt": "media"}, with_etag=True)
        remote = json.loads(body)
        if not isinstance(remote, dict) or not isinstance(remote.get("projects"), list):
            raise ValueError("Drive 卡片文件格式无效")
        old = load_json(baseline_path) if baseline_path.exists() else {}
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            merged, count = _merge_drive_card_snapshot(doc, remote, old)
            if merged != doc:
                atomic_write_json(PROJECTS_JSON, merged)
                atomic_write_text(PROJECTS_MD, render_projects_markdown(merged))
            if count:
                return {"state": "conflict", "error": f"{count} 个卡片字段需要确认"}
            shared = {key: merged.get(key, default) for key, default in
                      (("version", "2.0"), ("categories", []), ("deleted_projects", {}))}
            shared["projects"] = [_shareable_card(card) for card in merged["projects"] if not card.get("local_card_only")]
        if upload and shared != _drive_shareable_snapshot(remote):
            if not etag:
                return {"state": "failed", "error": "Drive 未返回文件版本，为保留远端修改已暂停推送"}
            with tempfile.TemporaryDirectory(dir=PROJECTS_JSON.parent) as directory:
                media = Path(directory) / PROJECTS_JSON.name
                media.write_text(json.dumps(shared, ensure_ascii=False, indent=2), encoding="utf-8")
                reply = google_oauth.call("drive", "PATCH", path, {"uploadType": "multipart"}, {},
                                          media=media, if_match=etag)
                if reply.get("id") != file_id:
                    return {"state": "failed", "error": "Drive 未确认卡片状态写入"}
            remote = shared
        atomic_write_json(baseline_path, _drive_shareable_snapshot(remote))
        return {"state": "synced"}


def _drive_shareable_snapshot(doc):
    return {"version": doc.get("version", "2.0"), "categories": doc.get("categories") or [],
            "deleted_projects": doc.get("deleted_projects") or {},
            "projects": [_shareable_card(card) for card in doc.get("projects", [])
                         if isinstance(card, dict) and card.get("id") and not card.get("local_card_only")]}


def _merge_drive_card_snapshot(local, remote, baseline):
    local_cards = {card["id"]: card for card in local.get("projects", [])}
    remote_cards = {card["id"]: card for card in _drive_shareable_snapshot(remote)["projects"]}
    bases = {card["id"]: card for card in baseline.get("projects", [])}
    remote_deleted = prune_deleted_projects(remote.get("deleted_projects"))
    local_deleted = prune_deleted_projects(local.get("deleted_projects"))
    deleted = dict(remote_deleted)
    for card_id, stamp in local_deleted.items():
        if _iso_timestamp(stamp) > _iso_timestamp(deleted.get(card_id)):
            deleted[card_id] = stamp
    projects = []
    count = 0
    for card_id in dict.fromkeys([*local_cards, *remote_cards]):
        card = local_cards.get(card_id)
        other = remote_cards.get(card_id)
        if card and card.get("local_card_only"):
            projects.append(card)
        elif card_id in deleted:
            copy_on_peer = card if card_id in remote_deleted else other
            edited = copy_on_peer and (
                _shareable_card(copy_on_peer) != bases.get(card_id)
                or (card_id in remote_deleted and any(copy_on_peer.get(key) for key in
                    ("workspace_dir", "local_file_path", "attachments")))
            )
            side = "google" if card_id in remote_deleted else "workbench"
            chosen = (local.get("drive_deletion_choices") or {}).get(card_id)
            if chosen == {"stamp": deleted[card_id], "keep": True} and copy_on_peer:
                deleted.pop(card_id)
                fields = dict(copy_on_peer)
                fields.pop("drive_conflicts", None)
                projects.append(fields)
            elif edited and chosen != {"stamp": deleted[card_id], "keep": False} and not (
                card_id in remote_deleted and card_id in local_deleted
            ):
                fields = dict(copy_on_peer)
                fields["drive_conflicts"] = {"deletion": {
                    "stamp": deleted[card_id], "deleted_by": side,
                    "google": "已删除" if side == "google" else "保留修改",
                    "workbench": "已删除" if side == "workbench" else "保留修改",
                }}
                if side == "google":
                    deleted.pop(card_id)
                projects.append(fields)
                count += 1
        elif card_id not in deleted:
            if card and other:
                visible = _shareable_card(card)
                fields, conflicts = reconcile_drive_card_fields(visible, other, bases.get(card_id, {}))
                resolutions = card.get("drive_resolutions") or {}
                conflicts = {key: value for key, value in conflicts.items() if resolutions.get(key) != value}
                fields.update({key: value for key, value in card.items() if key not in visible and key != "drive_conflicts"})
                link = fields.get("linked_source")
                local_link = card.get("linked_source")
                if (isinstance(link, dict) and isinstance(local_link, dict)
                        and all(link.get(key) == local_link.get(key) for key in ("kind", "container_id", "item_id", "local"))):
                    private_link = {key: value for key, value in local_link.items() if key not in visible["linked_source"]}
                    fields["linked_source"] = {**link, **private_link}
                refs = {row["file_id"]: row["local_ref"] for row in card.get("drive_attachments", [])
                        if row.get("file_id") and row.get("local_ref")}
                for row in fields.get("drive_attachments", []):
                    if row.get("file_id") in refs:
                        row["local_ref"] = refs[row["file_id"]]
                if fields.get("attachment_bindings") != visible.get("attachment_bindings") and refs:
                    apply_drive_attachment_bindings(fields, fields.get("attachment_bindings", []))
                if conflicts:
                    fields["drive_conflicts"] = conflicts
                count += len(conflicts)
                projects.append(fields)
            else:
                projects.append(card or other)
    categories = {row["id"]: row for row in remote.get("categories", []) if isinstance(row, dict) and row.get("id")}
    categories.update({row["id"]: row for row in local.get("categories", []) if isinstance(row, dict) and row.get("id")})
    return dict(local, projects=projects, categories=list(categories.values()), deleted_projects=deleted), count


def drive_card_sync_enabled():
    from onboarding import settings

    return DRIVE_ENABLED and settings().get("drive_card_sync") is True


def run_drive_card_sync(*, upload=True):
    try:
        if upload and drive_card_sync_enabled():
            with STATE_LOCK:
                cards = load_json(PROJECTS_JSON).get("projects", [])
            for card in cards:
                sync_card_attachments_to_drive_async(card)
        result = reconcile_drive_cards(upload=upload)
    except (OSError, RuntimeError, ValueError, KeyError):
        LOGGER.exception("Drive card state reconciliation failed")
        result = {"state": "failed", "error": "Drive 未确认同步，请稍后重试"}
    DRIVE_SYNC_STATUS.update(state={"synced": "synced", "skipped": "idle"}.get(result["state"], "error"),
                             last_message=result.get("error") or "卡片状态已与 Drive 核对")
    return result


def _update_drive_file_with_retry(gdrive_bin: str, file_id: str, local_path: Path, retries: int = 2) -> Tuple[int, str, str]:
    last_rc, last_out, last_err = 1, "", ""
    for attempt in range(retries + 1):
        rc, out, err = run_cmd([gdrive_bin, "mutate", "update", file_id, str(local_path)], timeout=60)
        if rc == 0:
            return rc, out, err
        last_rc, last_out, last_err = rc, out, err
        if attempt < retries and _is_retryable_output(out, err):
            refresh_proxy_env_if_needed(force=True)
            time.sleep(3 * (attempt + 1))
            continue
        break
    return last_rc, last_out, last_err


def sync_card_attachments(gdrive_bin: str) -> None:
    from onboarding import settings

    preferences = settings()
    if not preferences["drive_upload_attachments"]:
        return
    limit = preferences["drive_attachment_max_mb"] * 1024 * 1024
    projects = load_json(PROJECTS_JSON).get("projects", [])
    refs = {ref for project in projects if not project.get("local_card_only")
            for ref in (project.get("attachments") or []) if isinstance(ref, str)}
    if not refs:
        return

    candidates = {}
    for item in load_all_attachments():
        for key in ("att_id", "local_path", "filename"):
            value = item.get(key)
            if value in refs:
                candidates.setdefault(value, set()).add(item.get("local_path") or "")
    paths = {next(iter(matches)) for matches in candidates.values() if len(matches) == 1} - {""}
    folder = ""
    for path in sorted(map(Path, paths)):
        if not path.is_file() or path.stat().st_size > limit:
            continue
        digest = _file_sha256(path)
        if not digest:
            continue
        # Keep retries idempotent across process restarts.
        name = f"{digest[:24]}-{path.name}"[:180]
        if not folder:
            folder = _drive_subfolder(gdrive_bin, "attachments_folder", "Attachments")
        if _drive_child(gdrive_bin, folder, name, folder=False):
            continue
        with tempfile.TemporaryDirectory(dir=PROJECTS_JSON.parent) as temp:
            copy = Path(temp) / name
            with path.open("rb") as source, copy.open("wb") as target:
                remaining = int(limit) + 1
                while remaining and (chunk := source.read(min(1024 * 1024, remaining))):
                    target.write(chunk)
                    remaining -= len(chunk)
            if copy.stat().st_size <= limit and _file_sha256(copy) == digest:
                _drive_json(gdrive_bin, "mutate", "upload", str(copy), "--parent", folder)


def _project_attachment_paths(project: Dict[str, Any]) -> List[Path]:
    refs = {str(ref).strip() for ref in (project.get("attachments") or []) if str(ref).strip()}
    paths: Dict[str, Path] = {}
    if refs:
        for item in load_all_attachments():
            if not any(item.get(key) in refs for key in ("att_id", "local_path", "filename")):
                continue
            local_path = str(item.get("local_path") or "").strip()
            if local_path:
                paths[local_path] = Path(local_path)
        for ref in refs:
            candidate = Path(ref)
            if candidate.is_absolute() and candidate.is_file():
                paths[str(candidate)] = candidate
    return [paths[key] for key in sorted(paths)]


def _upload_card_attachments(gdrive_bin: str, project: Dict[str, Any], limit: float) -> List[Dict[str, str]]:
    """Upload a card's eligible local attachments to 06_attachments/<card_id>/.

    Returns the metadata rows for the files actually uploaded this round. The
    matched basename/sha256 rules keep retries idempotent.
    """
    if project.get("local_card_only"):
        return []
    paths = _project_attachment_paths(project)
    if not paths:
        return []
    card_id = str(project["id"])
    known = {
        str(item.get("sha256") or ""): item
        for item in (project.get("drive_attachments") or [])
        if isinstance(item, dict)
    }
    eligible: List[Tuple[Path, str]] = []
    digests_by_name: Dict[str, set] = {}
    for path in paths:
        try:
            if not path.is_file() or (limit and path.stat().st_size > limit):
                continue
        except OSError:
            continue
        digest = _file_sha256(path)
        if not digest:
            continue
        eligible.append((path, digest))
        digests_by_name.setdefault(path.name, set()).add(digest)
    # Two different local files sharing a basename must not overwrite each
    # other on Drive: give each a digest suffix.
    colliding = {name for name, digests in digests_by_name.items() if len(digests) > 1}
    uploaded: List[Dict[str, str]] = []
    for path, digest in eligible:
        if digest in known:
            existing = known[digest]
            ref = _attachment_ref(str(path))
            if not existing.get("local_ref"):
                existing = {**existing, "local_ref": ref}
                uploaded.append(existing)
                known[digest] = existing
            continue
        remote_name = path.name if path.name not in colliding else (
            f"{path.name[: -len(path.suffix)] if path.suffix else path.name}"
            f"_{digest[:8]}{path.suffix}"
        )
        args = ["mutate", "upload-attachment", card_id, str(path)]
        if remote_name != path.name:
            args.extend(["--name", remote_name])
        result = _drive_json(gdrive_bin, *args)
        if not isinstance(result, dict) or not result.get("id"):
            continue
        uploaded.append({
            "file_id": str(result.get("id") or ""),
            "name": str(result.get("name") or remote_name),
            "webViewLink": str(result.get("webViewLink") or ""),
            "sha256": digest,
            "local_ref": _attachment_ref(str(path)),
        })
        known[digest] = uploaded[-1]
    return uploaded


def _record_drive_attachments(card_id: str, uploaded: List[Dict[str, str]]) -> None:
    if not uploaded:
        return
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        target = next((p for p in (doc.get("projects") or []) if p.get("id") == card_id), None)
        if target is None:
            return
        merged = {
            str(item.get("sha256") or ""): dict(item)
            for item in (target.get("drive_attachments") or [])
            if isinstance(item, dict)
        }
        for item in uploaded:
            merged[item["sha256"]] = item
        target["drive_attachments"] = list(merged.values())
        doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
        atomic_write_json(PROJECTS_JSON, doc)


def sync_card_attachments_to_drive_async(project: Dict[str, Any]) -> bool:
    """Upload a card's local attachments to 06_attachments/<card_id>/ on Drive."""
    if TEST_MODE or not DRIVE_ENABLED or not isinstance(project, dict) or not project.get("id") or project.get("local_card_only"):
        return False
    from onboarding import settings

    preferences = settings()
    if not preferences.get("drive_upload_attachments"):
        return False
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return False
    limit = float(preferences.get("drive_attachment_max_mb") or 0) * 1024 * 1024
    paths = _project_attachment_paths(project)
    if not paths:
        return False
    card_id = str(project["id"])

    def _worker() -> None:
        try:
            with DRIVE_SYNC_LOCK:
                uploaded = _upload_card_attachments(gdrive_bin, project, limit)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            LOGGER.warning("卡片附件上传 Drive 失败: %s", str(exc)[:120])
            return
        if not uploaded:
            return
        try:
            _record_drive_attachments(card_id, uploaded)
        except (OSError, ValueError, KeyError) as exc:
            LOGGER.warning("卡片附件元数据写入失败: %s", str(exc)[:120])
            return
        sync_projects_to_drive_async()

    threading.Thread(target=_worker, daemon=True).start()
    return True


def sync_projects_to_drive_async(debounce_sec: float = 2.5) -> None:
    global _DRIVE_SYNC_PENDING, _DRIVE_SYNC_GEN
    if not DRIVE_ENABLED or not get_gdrive_bin() or uses_google_oauth():
        return
    DRIVE_SYNC_STATUS.update({"state": "syncing", "last_message": "等待防抖同步至 Google Drive..."})
    with _DRIVE_DEBOUNCE_LOCK:
        _DRIVE_SYNC_GEN += 1
        if _DRIVE_SYNC_PENDING:
            return
        _DRIVE_SYNC_PENDING = True

    def _worker() -> None:
        global _DRIVE_SYNC_PENDING
        try:
            while True:
                time.sleep(debounce_sec)
                with _DRIVE_DEBOUNCE_LOCK:
                    cur_gen = _DRIVE_SYNC_GEN
                with DRIVE_SYNC_LOCK:
                    gdrive_bin = get_gdrive_bin()
                    if not gdrive_bin:
                        DRIVE_SYNC_STATUS.update({
                            "state": "error",
                            "last_message": "未找到 gdrive CLI",
                        })
                        return

                    context, _ = drive_context(gdrive_bin)
                    json_key, md_key = (context, 'ACTIVE_PROJECTS.json'), (context, 'ACTIVE_PROJECTS.md')
                    local_key = (context, 'local_schedules.json')
                    json_hash = _file_sha256(PROJECTS_JSON)
                    md_hash = _file_sha256(PROJECTS_MD)
                    local_hash = _file_sha256(LOCAL_SCHEDULES_JSON)
                    need_json = bool(json_hash and _LAST_UPLOADED_HASHES.get(json_key) != json_hash)
                    need_md = bool(md_hash and _LAST_UPLOADED_HASHES.get(md_key) != md_hash)
                    need_local = bool(
                        local_hash and LOCAL_SCHEDULES_JSON.is_file()
                        and _LAST_UPLOADED_HASHES.get(local_key) != local_hash
                    )

                    if not need_json and not need_md and not need_local:
                        DRIVE_SYNC_STATUS.update({
                            "state": "synced",
                            "last_sync_at": dt.datetime.now().strftime("%H:%M:%S"),
                            "last_message": "已原位同步至 Drive",
                        })
                        with CACHE_LOCK:
                            SYNC_ERRORS.pop("drive", None)
                    else:
                        DRIVE_SYNC_STATUS.update({"state": "syncing", "last_message": "正在同步到 Google Drive..."})
                        rc1, out1, err1 = (0, "", "")
                        rc2, out2, err2 = (0, "", "")
                        rc3, out3, err3 = (0, "", "")
                        if need_json:
                            rc1, out1, err1 = _upload_shareable_state(
                                gdrive_bin, PROJECTS_JSON
                            )
                            if rc1 == 0:
                                _LAST_UPLOADED_HASHES[json_key] = json_hash
                        if need_md:
                            rc2, out2, err2 = _upload_shareable_state(
                                gdrive_bin, PROJECTS_MD
                            )
                            if rc2 == 0:
                                _LAST_UPLOADED_HASHES[md_key] = md_hash
                        if need_local:
                            rc3, out3, err3 = _upload_project_file(
                                gdrive_bin, LOCAL_SCHEDULES_JSON
                            )
                            if rc3 == 0:
                                _LAST_UPLOADED_HASHES[local_key] = local_hash

                        if rc1 == 0 and rc2 == 0 and rc3 == 0:
                            DRIVE_SYNC_STATUS.update({
                                "state": "synced",
                                "last_sync_at": dt.datetime.now().strftime("%H:%M:%S"),
                                "last_message": "已原位同步至 Drive",
                            })
                            with CACHE_LOCK:
                                SYNC_ERRORS.pop("drive", None)
                        else:
                            err_parts = []
                            if rc1 != 0:
                                err_parts.append(f"JSON: {(err1 or out1).strip()[:90]}")
                            if rc2 != 0:
                                err_parts.append(f"MD: {(err2 or out2).strip()[:90]}")
                            if rc3 != 0:
                                err_parts.append(f"LOCAL: {(err3 or out3).strip()[:90]}")
                            msg = f"Drive 同步失败: {' | '.join(err_parts)}"
                            DRIVE_SYNC_STATUS.update({
                                "state": "error",
                                "last_message": msg,
                            })
                            LOGGER.error(msg)
                            with CACHE_LOCK:
                                SYNC_ERRORS["drive"] = msg
                    sync_card_attachments(gdrive_bin)
                with _DRIVE_DEBOUNCE_LOCK:
                    if _DRIVE_SYNC_GEN == cur_gen:
                        _DRIVE_SYNC_PENDING = False
                        break
        except Exception as exc:
            msg = f"Drive 同步失败: {str(exc)[:120]}"
            DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
            LOGGER.warning(msg)
            with CACHE_LOCK:
                SYNC_ERRORS["drive"] = msg
            with _DRIVE_DEBOUNCE_LOCK:
                _DRIVE_SYNC_PENDING = False

    threading.Thread(target=_worker, daemon=True).start()


def _upload_handoff_file(gdrive_bin: str, fpath: Path) -> Tuple[int, str]:
    """Upload one 04_handoff/ file into the Drive handoff folder."""
    with DRIVE_SYNC_LOCK:
        folder_id = _drive_subfolder(gdrive_bin, "handoff_folder", "04_handoff")
        last_msg = ""
        for attempt in range(2):
            if attempt > 0:
                refresh_proxy_env_if_needed(force=True)
                time.sleep(1.5)
            rc_u, out_u, err_u = run_cmd(
                [gdrive_bin, "mutate", "upload", str(fpath), "--parent", folder_id],
                timeout=35,
            )
            if rc_u == 0:
                return 0, ""
            last_msg = (err_u or out_u).strip()[:120]
    return 1, last_msg


def sync_handoff_file_to_drive_async(fpath: Path) -> None:
    if TEST_MODE or not DRIVE_ENABLED or not fpath.exists() or "local-only" in fpath.parts:
        return

    def _worker() -> None:
        gdrive_bin = get_gdrive_bin()
        if not gdrive_bin:
            return
        try:
            rc_u, last_msg = _upload_handoff_file(gdrive_bin, fpath)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            LOGGER.warning("回填归档 Drive 目录获取失败: %s", exc)
            return
        if rc_u == 0:
            with CACHE_LOCK:
                SYNC_ERRORS.pop("handoff", None)
            return
        msg = f"回填归档 Drive 上传失败: {last_msg}"
        LOGGER.warning(msg)
        with CACHE_LOCK:
            SYNC_ERRORS["handoff"] = msg

    threading.Thread(target=_worker, daemon=True).start()


def push_card_state_to_drive(*, skip_card_json=False) -> List[Dict[str, Any]]:
    """Explicit, confirmed upload of local state to Drive.

    This is the only path that uploads state while Drive is on; it covers
    ``ACTIVE_PROJECTS.json`` / ``ACTIVE_PROJECTS.md``, ``local_schedules.json``,
    each card's attachments and every ``04_handoff/`` file. It is never called
    automatically — the manual-sync confirm handler invokes it after the user
    approves a preview. Returns one outcome row per pushed item.
    """
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return [{"id": "workbench-drive", "name": "Google Drive",
                 "state": "failed", "error": "Drive 未启用或未连接"}]
    outcomes: List[Dict[str, Any]] = []
    for path in (PROJECTS_JSON, PROJECTS_MD, LOCAL_SCHEDULES_JSON):
        if skip_card_json and path == PROJECTS_JSON:
            continue
        if not path.is_file():
            outcomes.append({"id": path.name, "name": path.name, "state": "skipped",
                             "error": "本地文件不存在"})
            continue
        try:
            rc, out, err = _upload_shareable_state(gdrive_bin, path)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            outcomes.append({"id": path.name, "name": path.name, "state": "failed",
                             "error": str(exc)[:160]})
            continue
        outcomes.append({"id": path.name, "name": path.name,
                         "state": "uploaded" if rc == 0 else "failed",
                         "error": "" if rc == 0 else (err or out).strip()[:160]})

    # Explicit push includes attachments even when the automatic upload toggle
    # is off; the toggle only governs background uploads.
    from onboarding import settings

    limit = float(settings().get("drive_attachment_max_mb") or 0) * 1024 * 1024
    try:
        projects = [p for p in (load_json(PROJECTS_JSON).get("projects") or []) if isinstance(p, dict)]
    except (OSError, ValueError):
        projects = []
    for project in projects:
        card_id = str(project.get("id") or "")
        if not card_id:
            continue
        try:
            with DRIVE_SYNC_LOCK:
                uploaded = _upload_card_attachments(gdrive_bin, project, limit)
            _record_drive_attachments(card_id, uploaded)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            outcomes.append({"id": f"attachment:{card_id}", "name": card_id, "state": "failed",
                             "error": str(exc)[:160]})
            continue
        if uploaded:
            outcomes.append({"id": f"attachment:{card_id}", "name": card_id, "state": "uploaded",
                             "count": len(uploaded)})

    if HANDOFF_DIR.exists():
        for path in sorted(HANDOFF_DIR.glob("*")):
            if not path.is_file():
                continue
            try:
                rc, _msg = _upload_handoff_file(gdrive_bin, path)
            except (RuntimeError, ValueError, KeyError, OSError) as exc:
                outcomes.append({"id": f"handoff:{path.name}", "name": path.name,
                                 "state": "failed", "error": str(exc)[:160]})
                continue
            outcomes.append({"id": f"handoff:{path.name}", "name": path.name,
                             "state": "uploaded" if rc == 0 else "failed", "error": ""})
    return outcomes


def drive_card_state_revision() -> List[Dict[str, str]]:
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        raise ValueError("Drive 未连接")
    revision = []
    with DRIVE_SYNC_LOCK:
        for path in (PROJECTS_JSON, LOCAL_SCHEDULES_JSON):
            file_id = _drive_project_id(gdrive_bin, path.name)
            if file_id:
                info = _drive_json(gdrive_bin, "readonly", "info", file_id)
                revision.append({"name": path.name, "id": file_id, "modified": info.get("modifiedTime") or ""})
    return revision


def sync_dispatch_logs_to_drive_async(files_to_sync: List[Path]) -> None:
    if TEST_MODE:
        return

    def _worker() -> None:
        gdrive_bin = get_gdrive_bin()
        if not gdrive_bin:
            return
        with DRIVE_SYNC_LOCK:
            ids_path = DISPATCH_LOGS_DIR / "_drive_ids.json"
            id_map: Dict[str, Any] = load_json(ids_path) if ids_path.exists() else {"folder_id": "", "files": {}}
            folder_id = str(id_map.get("folder_id") or "").strip()
            if not folder_id:
                try:
                    folder_id = _drive_subfolder(gdrive_bin, "dispatch_logs_folder", "05_dispatch_logs")
                except (RuntimeError, ValueError, KeyError, OSError) as exc:
                    LOGGER.warning("派单日志 Drive 目录获取失败: %s", exc)
                    return
                id_map["folder_id"] = folder_id

            file_ids: Dict[str, str] = id_map.setdefault("files", {})
            for fpath in files_to_sync:
                if not fpath.exists():
                    continue
                fname = fpath.name
                fid = file_ids.get(fname)
                if fid:
                    rc_u, out_u, err_u = run_cmd([gdrive_bin, "mutate", "update", fid, str(fpath)], timeout=35)
                    if rc_u != 0:
                        LOGGER.warning("Dispatch log Drive update failed (%s): %s", fname, (err_u or out_u)[:120])
                else:
                    rc_n, out_n, err_n = run_cmd(
                        [gdrive_bin, "mutate", "upload", str(fpath), "--parent", folder_id, "--json"],
                        timeout=35,
                    )
                    if rc_n == 0 and out_n.strip():
                        try:
                            new_fid = str((json.loads(out_n) or {}).get("id") or "")
                            if new_fid:
                                file_ids[fname] = new_fid
                        except Exception:
                            pass
                    else:
                        LOGGER.warning("Dispatch log Drive upload failed (%s): %s", fname, (err_n or out_n)[:120])
            atomic_write_json(ids_path, id_map)

    threading.Thread(target=_worker, daemon=True).start()


def _pull_projects_file_from_drive_if_newer() -> Optional[str]:
    if TEST_MODE:
        return None
    with _DRIVE_DEBOUNCE_LOCK:
        if _DRIVE_SYNC_PENDING:
            return None
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin or not PROJECTS_JSON.exists():
        return None

    try:
        with DRIVE_SYNC_LOCK:
            file_id = _drive_project_id(gdrive_bin, PROJECTS_JSON.name)
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        return f"Drive 文件发现失败: {exc}"
    if not file_id:
        return None

    rc, out, err_i = 1, "", ""
    for attempt in range(2):
        if attempt > 0:
            refresh_proxy_env_if_needed(force=True)
            time.sleep(1.5)
        rc, out, err_i = run_cmd([gdrive_bin, "readonly", "info", file_id, "--json"], timeout=15)
        if rc == 0 and out.strip():
            break
    if rc != 0 or not out.strip():
        msg = f"Drive 元信息获取失败: {(err_i or out).strip()[:120]}"
        LOGGER.warning(msg)
        DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
        return msg
    try:
        meta = json.loads(out)
        remote_mod = meta.get("modifiedTime")
        if not remote_mod:
            return None
        remote_ts = dt.datetime.fromisoformat(remote_mod.replace("Z", "+00:00")).timestamp()
        local_ts = PROJECTS_JSON.stat().st_mtime
        is_sample = PROJECTS_SAMPLE_JSON.is_file() and load_json(PROJECTS_JSON) == load_json(PROJECTS_SAMPLE_JSON)
        if not is_sample and remote_ts <= local_ts + 5.0:
            return None
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            rc_d, out_d, err_d = 1, "", ""
            for attempt in range(2):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    time.sleep(1.5)
                rc_d, out_d, err_d = run_cmd(
                    [gdrive_bin, "readonly", "download", file_id, "--out", str(tmp_path)],
                    timeout=30,
                )
                if rc_d == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                    break
            if rc_d != 0 or not tmp_path.exists():
                msg = f"Drive 拉取失败: {(err_d or out_d or '下载文件不存在').strip()[:120]}"
                LOGGER.warning(msg)
                DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
                return msg
            remote_doc = load_json(tmp_path)
            if not isinstance(remote_doc, dict) or not isinstance(remote_doc.get("projects"), list):
                raise ValueError("Drive 的卡片数据格式无效")
            remote_doc["projects"] = [_shareable_card(card) for card in remote_doc["projects"] if isinstance(card, dict)]
            with _DRIVE_DEBOUNCE_LOCK:
                if _DRIVE_SYNC_PENDING:
                    return None
            with STATE_LOCK:
                local_doc = load_json(PROJECTS_JSON)
                if is_sample and local_doc == load_json(PROJECTS_SAMPLE_JSON):
                    merged_doc = remote_doc
                else:
                    merged_doc = merge_projects_docs(local_doc, remote_doc, remote_ts, local_ts)
                atomic_write_json(PROJECTS_JSON, merged_doc)
                atomic_write_text(PROJECTS_MD, render_projects_markdown(merged_doc))
            DRIVE_SYNC_STATUS.update({
                "state": "synced",
                "last_sync_at": dt.datetime.now().strftime("%H:%M:%S"),
                "last_message": "已从 Drive 合并最新状态",
            })
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        msg = f"Drive 比对异常: {str(exc)[:80]}"
        LOGGER.warning(msg)
        DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
        return msg
    return None


def _merge_schedule_docs(local_doc: Dict[str, Any], remote_doc: Dict[str, Any],
                         remote_ts: float) -> Dict[str, Any]:
    remote_items = [dict(item) for item in (remote_doc.get("items") or []) if isinstance(item, dict)]
    merged: Dict[str, Dict[str, Any]] = {}
    remote_ids = set()
    for item in remote_items:
        item_id = str(item.get("id") or "")
        if item_id:
            merged[item_id] = item
            remote_ids.add(item_id)
    for item in (local_doc.get("items") or []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id or item_id in remote_ids:
            continue
        # Keep only local edits made after the remote snapshot; anything older
        # was either already exported or removed remotely.
        if _iso_timestamp(item.get("updated_at")) >= remote_ts:
            merged[item_id] = dict(item)
    return {
        "version": remote_doc.get("version") or local_doc.get("version") or "1.0",
        "items": list(merged.values()),
    }


def _pull_local_schedules_from_drive() -> Optional[str]:
    if TEST_MODE:
        return None
    with _DRIVE_DEBOUNCE_LOCK:
        if _DRIVE_SYNC_PENDING:
            return None
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return None
    try:
        with DRIVE_SYNC_LOCK:
            file_id = _drive_project_id(gdrive_bin, LOCAL_SCHEDULES_JSON.name)
    except (RuntimeError, ValueError, KeyError, OSError):
        return None
    if not file_id:
        return None

    rc, out, _err = 1, "", ""
    for attempt in range(2):
        if attempt > 0:
            refresh_proxy_env_if_needed(force=True)
            time.sleep(1.5)
        rc, out, _err = run_cmd([gdrive_bin, "readonly", "info", file_id, "--json"], timeout=15)
        if rc == 0 and out.strip():
            break
    if rc != 0 or not out.strip():
        return None
    try:
        remote_mod = json.loads(out).get("modifiedTime")
        if not remote_mod:
            return None
        remote_ts = dt.datetime.fromisoformat(remote_mod.replace("Z", "+00:00")).timestamp()
        local_ts = LOCAL_SCHEDULES_JSON.stat().st_mtime if LOCAL_SCHEDULES_JSON.is_file() else 0.0
        if remote_ts <= local_ts + 5.0:
            return None
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            rc_d, out_d, _err_d = 1, "", ""
            for attempt in range(2):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    time.sleep(1.5)
                rc_d, out_d, _err_d = run_cmd(
                    [gdrive_bin, "readonly", "download", file_id, "--out", str(tmp_path)],
                    timeout=30,
                )
                if rc_d == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                    break
            if rc_d != 0 or not tmp_path.exists():
                return f"Drive 本地日程拉取失败: {(_err_d or out_d).strip()[:120]}"
            remote_doc = load_json(tmp_path)
            if not isinstance(remote_doc, dict) or not isinstance(remote_doc.get("items"), list):
                raise ValueError("Drive 的本地日程数据格式无效")
            with _DRIVE_DEBOUNCE_LOCK:
                if _DRIVE_SYNC_PENDING:
                    return None
            with STATE_LOCK:
                local_doc = load_json(LOCAL_SCHEDULES_JSON) if LOCAL_SCHEDULES_JSON.is_file() else {}
                merged = _merge_schedule_docs(local_doc, remote_doc, remote_ts)
                atomic_write_json(LOCAL_SCHEDULES_JSON, merged)
            _LAST_UPLOADED_HASHES.pop((drive_context(gdrive_bin)[0], LOCAL_SCHEDULES_JSON.name), None)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        return f"Drive 本地日程比对异常: {str(exc)[:80]}"
    return None


def pull_projects_from_drive_if_newer() -> Optional[str]:
    errors = [
        _pull_projects_file_from_drive_if_newer(),
        _pull_local_schedules_from_drive(),
    ]
    return next((error for error in errors if error), None)


def _run_source_cmd_with_retry(cmd: List[str], timeout: int = 25, retries: int = 2) -> Tuple[int, str, str]:
    last_rc, last_out, last_err = 1, "", ""
    for attempt in range(retries + 1):
        rc, out, err = run_cmd(cmd, timeout=timeout)
        if rc == 0:
            return rc, out, err
        last_rc, last_out, last_err = rc, out, err
        if attempt < retries and _is_retryable_output(out, err):
            refresh_proxy_env_if_needed(force=True)
            time.sleep(1.5 * (attempt + 1))
            continue
        break
    return last_rc, last_out, last_err


def _clear_reopen_remote_pending(project_id: str) -> None:
    """Clear the persisted reopen flag once Google accepted the reopen.

    Without this the flag sticks forever and ``completed -> done`` projection
    in ``server.build_overview`` stays permanently suppressed.
    """
    if not project_id:
        return
    try:
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            target = next(
                (p for p in (doc.get("projects") or []) if p.get("id") == project_id),
                None,
            )
            ls = target.get("linked_source") if isinstance(target, dict) else None
            if not isinstance(ls, dict) or not ls.get("reopen_remote_pending"):
                return
            ls["reopen_remote_pending"] = False
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            atomic_write_json(PROJECTS_JSON, doc)
    except (OSError, ValueError, KeyError) as exc:
        LOGGER.warning("清除待办恢复标记失败: %s", str(exc)[:120])
        return


def google_source_available(service: str) -> bool:
    """Whether the current switches and schedule mode still allow Google sources."""
    from google_oauth import available
    return available(service)


def sync_source_back_async(project: Dict[str, Any]) -> bool:
    if TEST_MODE:
        return False
    ls = project.get("linked_source")
    if not isinstance(ls, dict) or ls.get("local"):
        return False
    kind = ls.get("kind")
    item_id = ls.get("item_id")
    container_id = ls.get("container_id")
    if not kind or not item_id or not container_id:
        return False
    if not google_source_available("task" if kind == "task" else "calendar"):
        return False
    if kind == "task" and not google_tasks_available():
        return False
    if kind == "event" and not get_gcalendar_bin():
        return False
    if "pending_fields" in ls:
        if not ls["pending_fields"] or not uses_google_oauth():
            return False
        return _queue_card_source_write(project["id"])

    title = (project.get("name") or "").strip()
    notes_text = format_structured_notes(
        project.get("background", ""),
        project.get("goal", ""),
        project.get("completed") or [],
        project.get("blockers") or [],
    )
    complete_remote = bool(ls.get("complete_remote_pending"))

    with CACHE_LOCK:
        SOURCE_SYNC_STATUS["pending"] = int(SOURCE_SYNC_STATUS.get("pending") or 0) + 1
        SOURCE_SYNC_STATUS["state"] = "syncing"
        SOURCE_SYNC_STATUS["last_message"] = f"正在同步「{title or item_id}」至 Google..."
        SOURCE_SYNC_STATUS["last_error"] = None

    def _worker() -> None:
        sync_err: Optional[str] = None
        try:
            with SOURCE_SYNC_LOCK:
                if kind == "event":
                    gcal_bin = get_gcalendar_bin()
                    if gcal_bin:
                        if not uses_google_oauth():
                            events, _, warnings = fetch_google_data(force=True)
                            remote = next((event for event in events if event.get("id") == item_id
                                           and event.get("cal_id") == container_id), None)
                            if warnings or not remote or remote.get("shared_notes"):
                                sync_err = "Google 活动备注需要核对可见性，请使用 OAuth 确认后写入"
                                return
                        cmd = [gcal_bin, "mutate", "update", item_id, "--cal", container_id, "--description", notes_text]
                        if title:
                            cmd.extend(["--summary", title])
                        if ls.get("sync_location_pending"):
                            cmd.extend(["--location", str(ls.get("location") or "")])
                        if ls.get("sync_time_pending"):
                            s_val = str(ls.get("due_at") or "").strip()
                            e_val = str(ls.get("end_at") or "").strip()
                            if s_val:
                                cmd.extend(["--start", s_val])
                            if e_val:
                                cmd.extend(["--end", e_val])
                            if s_val and len(s_val) == 10:
                                cmd.append("--all-day")
                            elif uses_google_oauth() and (zone := getattr(effective_time_zone(), "key", None)):
                                cmd.extend(["--time-zone", zone])
                        rc, out, err = _run_source_cmd_with_retry(cmd, timeout=25, retries=2)
                        if rc != 0:
                            sync_err = f"日历回写失败 · {title}"
                        else:
                            patch_google_cache_item_update(
                                "event",
                                item_id,
                                title=title or None,
                                notes=notes_text,
                                start_at=str(ls.get("due_at") or "") if ls.get("sync_time_pending") else None,
                                end_at=str(ls.get("end_at") or "") if ls.get("sync_time_pending") else None,
                                location=str(ls.get("location") or "") if ls.get("sync_location_pending") else None,
                            )
                elif kind == "task" and google_tasks_available():
                    cmd = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container_id, "--task-id", item_id, "--notes", notes_text]
                    if title:
                        cmd.extend(["--title", title])
                    if ls.get("sync_due_pending"):
                        cmd.extend(["--due", str(ls.get("due_at") or "").strip()[:10]])
                    rc, out, err = _run_source_cmd_with_retry(cmd, timeout=25, retries=2)
                    if rc != 0:
                        sync_err = f"待办回写失败 · {title}"
                    else:
                        patch_google_cache_item_update(
                            "task",
                            item_id,
                            title=title or None,
                            notes=notes_text,
                            due_at=str(ls.get("due_at") or "") if ls.get("sync_due_pending") else None,
                        )
                    if complete_remote:
                        rc2, out2, err2 = _run_source_cmd_with_retry(
                            [PYTHON_EXE, str(GTASKS_CLI), "complete", "--list", container_id, "--task-id", item_id],
                            timeout=25,
                            retries=2,
                        )
                        if rc2 != 0:
                            sync_err = f"待办完成状态同步失败 · {title}"
                        else:
                            patch_google_cache_task_complete(item_id)
                    elif ls.get("reopen_remote_pending"):
                        if not uses_google_oauth():
                            LOGGER.warning("当前 Google Tasks CLI 不支持重新打开已完成任务，跳过：%s", title or item_id)
                        else:
                            rc3, out3, err3 = _run_source_cmd_with_retry(
                                [PYTHON_EXE, str(GTASKS_CLI), "reopen", "--list", container_id,
                                 "--task-id", item_id],
                                timeout=25,
                                retries=2,
                            )
                            if rc3 != 0:
                                sync_err = f"待办恢复为未完成失败 · {title}"
                            else:
                                patch_google_cache_item_update("task", item_id, status="needsAction")
                                _clear_reopen_remote_pending(str(project.get("id") or ""))
        finally:
            with CACHE_LOCK:
                remaining = max(0, int(SOURCE_SYNC_STATUS.get("pending") or 1) - 1)
                SOURCE_SYNC_STATUS["pending"] = remaining
                if sync_err:
                    LOGGER.error(sync_err)
                    SYNC_ERRORS[f"source_{item_id}"] = sync_err
                    SOURCE_SYNC_STATUS["last_error"] = sync_err
                    SOURCE_SYNC_STATUS["last_message"] = sync_err
                    SOURCE_SYNC_STATUS["state"] = "error" if remaining == 0 else "syncing"
                else:
                    SYNC_ERRORS.pop(f"source_{item_id}", None)
                    if remaining == 0:
                        SOURCE_SYNC_STATUS["state"] = "synced"
                        SOURCE_SYNC_STATUS["last_sync_at"] = dt.datetime.now().strftime("%H:%M:%S")
                        SOURCE_SYNC_STATUS["last_message"] = f"已同步「{title or item_id}」至 Google"
                        SOURCE_SYNC_STATUS["last_error"] = None
            if not sync_err:
                save_remote_cache_to_disk()

    threading.Thread(target=_worker, daemon=True).start()
    return True


_QUEUED_CARD_WRITES: set[str] = set()


def _queue_card_source_write(card_id: str) -> bool:
    with CACHE_LOCK:
        if card_id in _QUEUED_CARD_WRITES:
            return True
        _QUEUED_CARD_WRITES.add(card_id)

    def worker():
        try:
            with SOURCE_SYNC_LOCK:
                with STATE_LOCK:
                    doc = load_json(PROJECTS_JSON)
                    card = next((card for card in doc.get("projects", []) if card.get("id") == card_id), None)
                    source = (card or {}).get("linked_source") or {}
                    pending = source.get("pending_fields") or {}
                    if not pending:
                        return
                try:
                    remote, acknowledged, conflicts = apply_card_source_write(source)
                except (OSError, ValueError, KeyError) as exc:
                    remote, acknowledged, conflicts = None, [], {}
                    failure = google_health.classify_error("tasks" if source["kind"] == "task" else "calendar", str(exc))["label"]
                else:
                    failure = ""
                with STATE_LOCK:
                    doc = load_json(PROJECTS_JSON)
                    card = next((card for card in doc.get("projects", []) if card.get("id") == card_id), None)
                    current = (card or {}).get("linked_source") or {}
                    if not all(current.get(k) == source.get(k) for k in ("kind", "item_id", "container_id")):
                        return
                    outstanding = current.get("pending_fields") or {}
                    for field in acknowledged:
                        if outstanding.get(field) == pending[field]:
                            outstanding.pop(field)
                        elif field in outstanding:
                            outstanding[field]["base"] = pending[field]["value"]
                    current["pending_fields"] = outstanding
                    current["write_conflicts"] = {field: conflict for field, conflict in conflicts.items()
                                                  if outstanding.get(field) == pending.get(field)}
                    current["write_error"] = failure
                    if remote is not None:
                        task = current["kind"] == "task"
                        notes = remote.get("notes" if task else "description") or ""
                        if any(field in NOTE_FIELDS for field in acknowledged):
                            current["last_remote_notes"] = patch_note_fields(
                                current.get("last_remote_notes") or "",
                                {field: pending[field]["value"] for field in acknowledged
                                 if field in NOTE_FIELDS})
                        if task and "status" in acknowledged:
                            current["remote_completed"] = remote.get("status") == "completed"
                            current["reopen_remote_pending"] = False
                    atomic_write_json(PROJECTS_JSON, doc)
                if remote is not None:
                    task = source["kind"] == "task"
                    def event_date(field):
                        date = remote.get(field) or {}
                        return date.get("dateTime") or date.get("date")

                    patch_google_cache_item_update(
                        source["kind"], source["item_id"], container_id=source["container_id"],
                        title=remote.get("title" if task else "summary"), notes=notes,
                        due_at=(remote.get("due") or "")[:10] if task else None,
                        start_at=event_date("start") if not task else None,
                        end_at=event_date("end") if not task else None,
                        location=remote.get("location", "") if not task else None,
                        status=remote.get("status"),
                    )
                    save_remote_cache_to_disk()
        except (OSError, ValueError, KeyError):
            LOGGER.exception("Could not persist Google write outcome for Action Card %s", card_id)
        finally:
            with CACHE_LOCK:
                _QUEUED_CARD_WRITES.discard(card_id)

    threading.Thread(target=worker, daemon=True).start()
    return True


def retry_pending_card_sources():
    with STATE_LOCK:
        cards = load_json(PROJECTS_JSON).get("projects", [])
    for card in cards:
        source = card.get("linked_source") or {}
        pending = source.get("pending_fields") or {}
        conflicts = source.get("write_conflicts") or {}
        if pending.keys() - conflicts.keys():
            sync_source_back_async(card)


def fetch_missing_bound_sources(local_sources=()):
    """Look up bound items outside display ranges before treating absence as deletion."""
    if TEST_MODE or not uses_google_oauth():
        return
    with STATE_LOCK:
        sources = [card["linked_source"] for card in load_json(PROJECTS_JSON).get("projects", [])
                   if card.get("linked_source") and card.get("status") != "deprecated"]
    sources.extend(local_sources)
    events, task_data, _, _ = get_cached_google_data()
    present = {("event", row.get("cal_id"), row.get("id")) for row in events}
    present.update(("task", row.get("list_id"), row.get("id")) for row in task_data.get("items", []))
    with CACHE_LOCK:
        calendars = dict(GOOGLE_CACHE.get("calendar_fetch_status") or {})
    lists = {row["id"] for row in google_oauth.list_tasklists(cached_only=True)} if google_tasks_available() else set()
    checked = set()
    for source in sources:
        key = (source.get("kind"), source.get("container_id"), source.get("item_id"))
        kind, container, item = key
        if (not all(key) or source.get("local") or key in present or key in checked
                or source.get("source_deleted")
                or (not calendars.get(container) if kind == "event" else container not in lists)
                or not google_source_available("task" if kind == "task" else "calendar")):
            continue
        service, path = google_item_path(source)
        checked.add(key)
        try:
            remote = google_oauth.call(service, "GET", path)
        except google_oauth.GoogleHTTPError as exc:
            if exc.code not in (404, 410):
                continue
            remote = {"deleted": True}
        except OSError:
            continue
        if remote.get("deleted") or remote.get("status") == "cancelled":
            with CACHE_LOCK:
                field = "deleted_tasks" if kind == "task" else "deleted_bound_events"
                deleted = {tuple(row) for row in GOOGLE_CACHE.get(field, [])}
                deleted.add((container, item))
                GOOGLE_CACHE[field] = sorted(deleted)
        elif remote.get("id") != item:
            continue
        elif kind == "task":
            due = (remote.get("due") or "")[:10]
            bucket, due = _bucket_for_due_date(due)
            patch_google_cache_item_add("task", {
                "kind": kind, "id": item, "list_id": container, "list_title": source.get("source_name", ""),
                "summary": remote.get("title") or "(无标题)", "due_date": due, "bucket": bucket,
                "notes": remote.get("notes") or "", "status": remote.get("status") or "needsAction",
                "updated": remote.get("updated") or "", "completed_at": remote.get("completed") or "",
            })
        else:
            start, end = remote.get("start") or {}, remote.get("end") or {}
            raw_start = start.get("dateTime") or start.get("date") or ""
            day, label, sort_ts = _compute_event_time_fields(raw_start)
            patch_google_cache_item_add("event", {
                "kind": kind, "id": item, "cal_id": container, "cal_name": source.get("source_name", ""),
                "summary": remote.get("summary") or "(无标题)", "date": day, "time_label": label, "sort_ts": sort_ts,
                "raw_start": raw_start, "raw_end": end.get("dateTime") or end.get("date") or "",
                "location": remote.get("location") or "", "description": remote.get("description") or "",
                "updated": remote.get("updated") or "", "htmlLink": remote.get("htmlLink") or "",
            })
    if checked:
        save_remote_cache_to_disk()


def fetch_google_data(force: bool = False) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str]]:
    global _GOOGLE_FETCH_EVENT
    if not GOOGLE_ENABLED or not (get_gcalendar_bin() or google_tasks_available()):
        return [], {"items": [], "lists": []}, ([error] if (error := google_sync_config_error()) else [])
    now = time.time()
    with CACHE_LOCK:
        prev_events = [dict(e) for e in GOOGLE_CACHE["calendar_events"]]
        prev_tasks = {
            "counts": dict(GOOGLE_CACHE["tasks_data"].get("counts") or {}),
            "items": [dict(t) for t in GOOGLE_CACHE["tasks_data"].get("items") or []],
        }
        if not force and (now - float(GOOGLE_CACHE["fetched_at"] or 0.0)) < 180.0:
            return prev_events, prev_tasks, list(GOOGLE_CACHE["warnings"])

    wait_ev: Optional[threading.Event] = None
    with _GOOGLE_FETCH_LOCK:
        if _GOOGLE_FETCH_EVENT is not None:
            wait_ev = _GOOGLE_FETCH_EVENT
        else:
            _GOOGLE_FETCH_EVENT = threading.Event()

    if wait_ev is not None:
        wait_ev.wait(timeout=45.0)
        events_snap, tasks_snap, warnings_snap, _ = get_cached_google_data()
        return events_snap, tasks_snap, warnings_snap

    try:
        refresh_proxy_env_if_needed(force=False)
        with CACHE_LOCK:
            prev_events = [dict(e) for e in GOOGLE_CACHE["calendar_events"]]
            prev_tasks = {
                "counts": dict(GOOGLE_CACHE["tasks_data"].get("counts") or {}),
                "items": [dict(t) for t in GOOGLE_CACHE["tasks_data"].get("items") or []],
            }

        warnings: List[str] = []
        events: List[Dict[str, Any]] = []
        calendar_fetch_status: Dict[str, bool] = {}
        # 每个渠道的原始错误先攒着，汇总阶段一次性判定成败，
        # 避免并发抓取时 record_ok 把别的渠道刚记下的失败清掉。
        health_details: Dict[str, str] = {}
        gcal_bin = get_gcalendar_bin()
        oauth = uses_google_oauth()

        today = workbench_now().date()
        start_rfc = normalize_schedule_time(f"{today.isoformat()}T00:00:00")
        end_rfc = normalize_schedule_time(f"{(today + dt.timedelta(days=14)).isoformat()}T23:59:59")

        with CACHE_LOCK:
            calendar_tokens = dict((GOOGLE_CACHE.get("sync_tokens") or {}).get("calendar") or {})
            tasks_token = str((GOOGLE_CACHE.get("sync_tokens") or {}).get("tasks") or "")
        next_tasks_token = tasks_token
        with CACHE_LOCK:
            deleted_tasks = {tuple(item) for item in (GOOGLE_CACHE.get("deleted_tasks") or [])}

        def _parse_event(e: Dict[str, Any], cal: Dict[str, str]) -> Dict[str, Any]:
            s_obj = e.get("start") or {}
            e_obj = e.get("end") or {}
            raw_start = s_obj.get("dateTime") or s_obj.get("date") or ""
            raw_end = e_obj.get("dateTime") or e_obj.get("date") or ""
            date_key, local_time_label, sort_ts = _compute_event_time_fields(raw_start)
            return {
                "kind": "event",
                "id": e.get("id"),
                "cal_id": cal["id"],
                "cal_name": cal["name"],
                "color": cal["color"],
                "summary": e.get("summary") or "(无标题)",
                "date": date_key,
                "time_label": local_time_label,
                "sort_ts": sort_ts,
                "raw_start": raw_start,
                "raw_end": raw_end,
                "location": e.get("location") or "",
                "description": e.get("description") or "",
                "shared_notes": shared_event_notes(e),
                "htmlLink": e.get("htmlLink") or "",
                "status": e.get("status") or "confirmed",
                "updated": e.get("updated") or "",
            }

        def _fetch_one_cal(cal: Dict[str, str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
            if not gcal_bin:
                return [], None
            cal_id = str(cal["id"])
            token = calendar_tokens.get(cal_id, "") if oauth else ""
            last_err = ""
            for attempt in range(3):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    time.sleep(0.5 * attempt)
                cmd = [gcal_bin, "readonly", "events", "--cal", cal["id"]]
                if oauth:
                    if token:
                        cmd.extend(["--sync-token", token])
                    else:
                        cmd.extend(["--start", start_rfc, "--end", end_rfc])
                    cmd.extend(["--max", "250", "--with-sync-token", "--json"])
                else:
                    cmd.extend(["--start", start_rfc, "--end", end_rfc, "--max", "50", "--json"])
                rc, out, err = run_cmd(cmd, timeout=30)
                if rc == 0:
                    try:
                        payload = json.loads(out or "[]")
                        rows: Any = payload
                        next_token = ""
                        if isinstance(payload, dict):
                            if payload.get("sync_token_expired"):
                                # The stored syncToken is no longer valid: drop it and
                                # refetch the rolling 14-day window.
                                calendar_tokens.pop(cal_id, None)
                                token = ""
                                last_err = "sync_token_expired"
                                continue
                            if any(payload.get(key) for key in ("nextPageToken", "next_page_token", "nextToken")):
                                raise ValueError("日历事件列表仍有未读取页面")
                            rows = payload.get("items", payload.get("events"))
                            next_token = str(payload.get("nextSyncToken") or "")
                        if not isinstance(rows, list) or any(
                            not isinstance(event, dict) or not event.get("id") for event in rows
                        ):
                            raise ValueError("event list has an invalid shape")
                        if not oauth and len(rows) >= 50:
                            raise ValueError("日历事件列表达到读取上限，无法确认完整性")
                    except (json.JSONDecodeError, ValueError):
                        last_err = "日历返回了无法确认完整性的事件列表"
                        continue
                    parsed_rows = [_parse_event(e, cal) for e in rows]
                    if oauth and token:
                        merged = {
                            str(e.get("id")): dict(e) for e in prev_events
                            if e.get("cal_id") == cal["id"] and e.get("id")
                        }
                        for event in rows:
                            event_id = str(event.get("id") or "")
                            if not event_id:
                                continue
                            if event.get("status") == "cancelled":
                                merged.pop(event_id, None)
                            else:
                                merged[event_id] = _parse_event(event, cal)
                        parsed_rows = sorted(merged.values(), key=lambda item: item.get("sort_ts") or "")
                    if oauth and next_token:
                        calendar_tokens[cal_id] = next_token
                    return parsed_rows, None
                last_err = (err or out).strip()[:80]

            cached_for_cal = [e for e in prev_events if e.get("cal_id") == cal["id"]]
            suffix = "（已沿用缓存）" if cached_for_cal else ""
            health_details.setdefault("calendar", last_err)
            diagnosed = google_health.classify_error("calendar", last_err)
            return cached_for_cal, f"{diagnosed['label']}：{cal['name']}{suffix}"

        def _fetch_tasks() -> Tuple[Dict[str, Any], Optional[str]]:
            nonlocal next_tasks_token
            if not google_tasks_available():
                return {"counts": {}, "items": []}, None
            last_err = ""
            started_at = _utc_now_iso()
            previous_token = next_tasks_token
            for attempt in range(2):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    time.sleep(0.5)
                cmd = [PYTHON_EXE, str(GTASKS_CLI), "upcoming", "--days", "14", "--include-no-due", "--json"]
                if oauth:
                    cmd.append("--show-completed")
                    if previous_token:
                        cmd.extend(["--updated-min", previous_token])
                rc, out, err = run_cmd(cmd, timeout=35)
                if rc == 0 and out.strip():
                    try:
                        raw_t = json.loads(out)
                        deleted = {(str(row.get("list_id") or ""), str(row.get("id") or ""))
                                   for row in raw_t.get("buckets", {}).get("deleted", []) if row.get("id")}
                        deleted_tasks.update(deleted)
                        flat_items: List[Dict[str, Any]] = []
                        for raw_bucket in ["overdue", "today", "next_48h", "within_14d", "within_7d", "no_due", "completed"]:
                            for t in raw_t.get("buckets", {}).get(raw_bucket, []):
                                ltitle = t.get("list_title") or "我的任务"
                                due_d = t.get("due_date")
                                bucket = raw_bucket
                                if raw_bucket == "within_14d" and due_d:
                                    try:
                                        delta = (dt.date.fromisoformat(due_d[:10]) - today).days
                                        bucket = "within_7d" if delta <= 7 else "within_14d"
                                    except Exception:
                                        pass
                                completed = t.get("status") == "completed"
                                flat_items.append({
                                    "kind": "task",
                                    "bucket": "completed" if completed else bucket,
                                    "id": t.get("id"),
                                    "list_id": t.get("list_id"),
                                    "list_title": ltitle,
                                    "color": LIST_COLORS.get(ltitle, "#475569"),
                                    "summary": t.get("title") or "(无标题)",
                                    "due_date": due_d,
                                    "notes": t.get("notes") or "",
                                    "status": t.get("status") or "needsAction",
                                    "updated": t.get("updated") or "",
                                    "completed_at": t.get("completed") or "",
                                })
                        if oauth and previous_token:
                            merged_tasks = {
                                (str(t.get("list_id") or ""), str(t.get("id"))): dict(t)
                                for t in prev_tasks.get("items") or []
                                if t.get("id") and not t.get("local")
                                and (str(t.get("list_id") or ""), str(t["id"])) not in deleted
                            }
                            for task in flat_items:
                                key = (str(task.get("list_id") or ""), str(task["id"]))
                                deleted_tasks.discard(key)
                                merged_tasks[key] = task
                            flat_items = list(merged_tasks.values())
                        counts = _recompute_task_counts(flat_items)
                        if oauth:
                            next_tasks_token = started_at
                        return {"counts": counts, "items": flat_items}, None
                    except json.JSONDecodeError as exc:
                        last_err = f"Tasks JSON 解析失败: {exc}"
                else:
                    last_err = (err or out).strip()[:120]
            health_details["tasks"] = last_err
            diagnosed = google_health.classify_error("tasks", last_err)
            suffix = "（已显示上次记录）" if prev_tasks.get("items") else ""
            return (prev_tasks if prev_tasks.get("items") else {"counts": {}, "items": []}), f"{diagnosed['label']}{suffix}"

        calendar_inventory_ok = True
        active_calendars = list(CALENDARS)
        if oauth and gcal_bin:
            from google_oauth import list_calendars

            try:
                active_calendars = list_calendars(refresh=force)
                # Keep the calendar inventory live instead of only seeding it
                # when the configured list is empty.
                CALENDARS[:] = active_calendars
            except (OSError, ValueError, KeyError) as exc:
                active_calendars = list_calendars(cached_only=True)
                calendar_inventory_ok = False
                health_details.setdefault("calendar", str(exc))
                diagnosed = google_health.classify_error("calendar", str(exc))
                warnings.append(f"{diagnosed['label']}（日历列表）")

        with ThreadPoolExecutor(max_workers=9) as pool:
            cal_futures = [pool.submit(_fetch_one_cal, cal) for cal in active_calendars] if gcal_bin else []
            tasks_future = pool.submit(_fetch_tasks)

            for cal, fut in zip(active_calendars, cal_futures):
                cal_rows, warn = fut.result()
                events.extend(cal_rows)
                if warn:
                    warnings.append(warn)
                calendar_fetch_status[str(cal["id"])] = bool(calendar_inventory_ok and not warn)

            tasks_data, t_warn = tasks_future.result()
            if t_warn:
                warnings.append(t_warn)

        if gcal_bin and (active_calendars or not calendar_inventory_ok):
            calendar_ok = calendar_inventory_ok and all(calendar_fetch_status.values())
            google_health.note("calendar", calendar_ok, health_details.get("calendar", ""))
        if google_tasks_available():
            google_health.note("tasks", not t_warn, health_details.get("tasks", ""))

        events.sort(key=lambda x: x["sort_ts"])

        with CACHE_LOCK:
            # A write may complete while the remote reads are in flight.
            deleted_ids = set(GOOGLE_CACHE.get("deleted_calendar_ids") or [])
            events = [event for event in events if str(event.get("id") or "") not in deleted_ids]
            event_ids = {e["id"] for e in events}
            events.extend(e for e in GOOGLE_CACHE["calendar_events"]
                          if e.get("_added_at", 0) >= now and e["id"] not in event_ids)
            events.sort(key=lambda e: e["sort_ts"])
            tasks = tasks_data.setdefault("items", [])
            task_ids = {t["id"] for t in tasks}
            tasks.extend(t for t in GOOGLE_CACHE["tasks_data"]["items"]
                         if t.get("_added_at", 0) >= now and t["id"] not in task_ids)
            tasks_data["counts"] = _recompute_task_counts(tasks)
            tasks_data["items"] = _normalize_task_items(tasks)
            GOOGLE_CACHE["fetched_at"] = time.time()
            GOOGLE_CACHE["calendar_events"] = events
            GOOGLE_CACHE["calendar_fetch_status"] = calendar_fetch_status
            GOOGLE_CACHE["tasks_data"] = tasks_data
            if oauth:
                GOOGLE_CACHE["sync_tokens"] = {
                    "calendar": {str(key): value for key, value in calendar_tokens.items() if value},
                    "tasks": next_tasks_token,
                }
            GOOGLE_CACHE["warnings"] = warnings
            GOOGLE_CACHE["deleted_tasks"] = sorted(deleted_tasks)

        return events, tasks_data, warnings
    finally:
        with _GOOGLE_FETCH_LOCK:
            ev = _GOOGLE_FETCH_EVENT
            _GOOGLE_FETCH_EVENT = None
            if ev is not None:
                ev.set()
