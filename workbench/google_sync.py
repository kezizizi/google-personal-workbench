"""
Google 日历 / Google Tasks / Google Drive 双向同步与缓存聚合服务。
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
import google_health
import google_oauth
from google_card_sync import google_item_path, shared_event_notes
from config import (
    CACHE_LOCK,
    DRIVE_ENABLED,
    GOOGLE_ENABLED,
    effective_time_zone,
    normalize_schedule_time,
    workbench_now,
    CALENDARS,
    GOOGLE_CACHE,
    google_sync_config_error,
    uses_google_oauth,
    GTASKS_CLI,
    LIST_COLORS,
    LOGGER,
    PYTHON_EXE,
    REMOTE_CACHE_JSON,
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
from storage import atomic_write_json, load_json
from google_drive_cards import (
    _DRIVE_DEBOUNCE_LOCK,
    _LAST_UPLOADED_HASHES,
    _OAUTH_DRIVE_IDS,
    _attachment_ref,
    _drive_child,
    _drive_folder,
    _drive_json,
    _drive_project_id,
    _drive_shareable_snapshot,
    _drive_subfolder,
    _merge_drive_card_snapshot,
    _project_attachment_paths,
    _record_drive_attachments,
    _shareable_card,
    _update_drive_file_with_retry,
    _upload_card_attachments,
    _upload_project_file,
    _upload_shareable_state,
    apply_drive_attachment_bindings,
    drive_card_sync_enabled,
    drive_context,
    reconcile_drive_cards,
    run_drive_card_sync,
    sync_card_attachments,
    sync_card_attachments_to_drive_async,
    sync_projects_to_drive_async,
)
from google_sync_support import (
    _RETRYABLE_PATTERNS,
    _file_sha256,
    _is_retryable_output,
    _iso_timestamp,
    workspace_store,
)
from google_drive_transfer import (
    _merge_schedule_docs,
    _pull_local_schedules_from_drive,
    _pull_projects_file_from_drive_if_newer,
    _upload_handoff_file,
    drive_card_state_revision,
    pull_projects_from_drive_if_newer,
    push_card_state_to_drive,
    sync_dispatch_logs_to_drive_async,
)
from google_source_write import (
    _QUEUED_CARD_WRITES,
    _clear_reopen_remote_pending,
    _queue_card_source_write,
    _run_source_cmd_with_retry,
    google_source_available,
    retry_pending_card_sources,
    sync_source_back_async,
)
import workbench_runtime


_GOOGLE_FETCH_LOCK = threading.Lock()
_GOOGLE_FETCH_EVENT: Optional[threading.Event] = None


def _utc_now_iso() -> str:
    return workbench_runtime.clock().now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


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
            "saved_at": workbench_runtime.clock().time(),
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


def _compute_event_time_fields(raw_start: str, zone=None) -> Tuple[str, str, str]:
    """`zone` 让批量调用方只读一次时区设置。"""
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
        local_dt = parsed.astimezone(zone or effective_time_zone())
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
        row = dict(item, _added_at=workbench_runtime.clock().time())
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



def fetch_missing_bound_sources(local_sources=()):
    """Look up bound items outside display ranges before treating absence as deletion."""
    if TEST_MODE or not uses_google_oauth():
        return
    with STATE_LOCK:
        sources = [card["linked_source"] for card in workspace_store().read_projects_doc().get("projects", [])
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
    now = workbench_runtime.clock().time()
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
                    workbench_runtime.clock().sleep(0.5 * attempt)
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
                    workbench_runtime.clock().sleep(0.5)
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
            GOOGLE_CACHE["fetched_at"] = workbench_runtime.clock().time()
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
