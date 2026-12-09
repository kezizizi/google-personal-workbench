"""手动同步：预览快照、推送/拉取与回执（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from config import (
    CACHE_LOCK,
    DATA_DIR,
    DRIVE_ENABLED,
    GOOGLE_CACHE,
    HANDOFF_DIR,
    PROJECTS_JSON,
    STATE_LOCK,
    TEST_MODE,
    get_gcalendar_bin,
    google_tasks_available,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    GoogleScheduleWriteResult,
    drive_card_state_revision,
    fetch_google_data,
    project_google_schedule_write,
    write_google_schedule,
)
from google_card_sync import stage_card_source_write, write_source_fields
from storage import atomic_write_json, load_json, parse_structured_notes
from local_schedules import (
    SCHEDULE_CREATE_LOCK,
    _apply_remote_schedule,
    load_local_schedules,
    load_schedule_requests,
    normalize_local_schedule,
    save_local_schedules,
    schedule_source_fields,
    schedule_write_request,
    write_schedule_and_projects,
)
from schedule_sources import delete_google_source, remove_cached_google_source, resolve_schedule_target


MANUAL_SYNC_RECEIPTS = DATA_DIR / "01_state" / "manual_sync_receipts.json"


MANUAL_SYNC_RECEIPT_LIMIT = 50


MANUAL_SYNC_DIRECTIONS = {"push": "推送本机日程", "pull": "拉取 Google 日程", "cards": "推送卡片状态",
                          "cards_pull": "从 Drive 拉取卡片状态"}


MANUAL_SYNC_ACTIVE_EXCLUDED = {"done", "archived", "deprecated"}


MANUAL_SYNC_LOCK = threading.Lock()


def load_manual_sync_receipts() -> Dict[str, Any]:
    if not MANUAL_SYNC_RECEIPTS.is_file():
        return {}
    try:
        doc = load_json(MANUAL_SYNC_RECEIPTS)
    except (OSError, ValueError):
        return {}
    entries = doc.get("receipts") if isinstance(doc, dict) else None
    return entries if isinstance(entries, dict) else {}


def save_manual_sync_receipt(key: str, receipt: Dict[str, Any]) -> None:
    """Persist a receipt and cap the store so it cannot grow without bound."""
    with STATE_LOCK:
        entries = load_manual_sync_receipts()
        entries[key] = receipt
        if len(entries) > MANUAL_SYNC_RECEIPT_LIMIT:
            ordered = sorted(entries.items(),
                             key=lambda item: str(item[1].get("completed_at") or ""), reverse=True)
            entries = dict(ordered[:MANUAL_SYNC_RECEIPT_LIMIT])
        atomic_write_json(MANUAL_SYNC_RECEIPTS, {"version": "1.0", "receipts": entries})


def recent_manual_sync_receipts(limit: int = 10) -> List[Dict[str, Any]]:
    entries = load_manual_sync_receipts()
    ordered = sorted(entries.items(),
                     key=lambda item: str(item[1].get("completed_at") or ""), reverse=True)
    bounded = max(1, min(int(limit or 10), MANUAL_SYNC_RECEIPT_LIMIT))
    return [{**receipt, "idempotency_key": key} for key, receipt in ordered[:bounded]]


def _manual_sync_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def _active_local_schedules() -> List[Dict[str, Any]]:
    return [row for row in load_local_schedules()
            if isinstance(row, dict) and row.get("status") not in MANUAL_SYNC_ACTIVE_EXCLUDED]


def _local_schedule_brief(row: Dict[str, Any],
                          target: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    remote = row.get("remote") if isinstance(row.get("remote"), dict) else {}
    brief = {"id": row.get("id"), "name": row.get("name"), "kind": row.get("kind"),
             "updated_at": row.get("updated_at") or row.get("created_at"),
             "remote_id": str(remote.get("item_id") or "")}
    if target is not None:
        brief["target"] = target
    return brief


def _schedule_target(row: Dict[str, Any]) -> Dict[str, str]:
    """Resolve the calendar/task list a push would write into, without network."""
    remote = row.get("remote") if isinstance(row.get("remote"), dict) else {}
    kind = str(row.get("kind") or "event")
    if remote.get("container_id"):
        return {"id": str(remote["container_id"]),
                "name": str(remote.get("container_name") or "")}
    target = resolve_schedule_target(kind, str(row.get("category") or ""),
                                     "", "")
    if target:
        return {"id": str(target.get("id") or ""), "name": str(target.get("name") or "")}
    return {"id": str(remote.get("container_id") or ""),
            "name": str(remote.get("container_name") or "")}


def _push_targets(briefs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggregate per-row destination containers for the push preview."""
    grouped: Dict[tuple, Dict[str, Any]] = {}
    for row in briefs:
        target = row.get("target") if isinstance(row.get("target"), dict) else {}
        kind = str(row.get("kind") or "event")
        key = (kind, str(target.get("id") or ""), str(target.get("name") or ""))
        entry = grouped.setdefault(key, {"kind": kind, "id": key[1], "name": key[2],
                                         "count": 0, "item_ids": []})
        entry["count"] += 1
        entry["item_ids"].append(str(row.get("id") or ""))
    return list(grouped.values())


def _push_conflicts(local: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Local rows that need reconciliation or belong to the direct write ledger."""
    direct_writes = {entry["local_id"]: entry for entry in load_schedule_requests().values()
                     if isinstance(entry, dict) and entry.get("local_id")}
    rows: List[Dict[str, Any]] = []
    for row in local:
        marker = row.get("remote_conflict")
        remote = row.get("remote") if isinstance(row.get("remote"), dict) else {}
        direct = direct_writes.get(row.get("id")) or {}
        manual = row.get("google_write") if isinstance(row.get("google_write"), dict) else {}
        write_state = direct.get("sync_state") or manual.get("sync_state")
        if direct or write_state == "remote_unknown":
            rows.append({"id": str(row.get("id") or ""), "name": row.get("name"),
                         "remote_id": str(direct.get("item_id") or manual.get("item_id") or remote.get("item_id") or ""),
                         "local_updated_at": row.get("updated_at") or row.get("created_at") or "",
                         "remote_updated_at": "",
                         "resolution": "remote_unknown" if write_state == "remote_unknown" else "direct_write"})
        elif isinstance(marker, dict):
            remote_side = marker.get("remote") if isinstance(marker.get("remote"), dict) else {}
            rows.append({"id": str(row.get("id") or ""), "name": row.get("name"),
                         "remote_id": str(remote_side.get("id") or remote.get("item_id") or ""),
                         "local_updated_at": row.get("updated_at") or row.get("created_at") or "",
                         "remote_updated_at": remote_side.get("updated_at") or "",
                         "resolution": "pending_user_choice"})
        elif row.get("remote_deleted") is True:
            rows.append({"id": str(row.get("id") or ""), "name": row.get("name"),
                         "remote_id": str(remote.get("item_id") or ""),
                         "local_updated_at": row.get("updated_at") or row.get("created_at") or "",
                         "remote_updated_at": "", "resolution": "remote_deleted"})
        elif row.get("remote_missing") is True:
            rows.append({"id": str(row.get("id") or ""), "name": row.get("name"),
                         "remote_id": str(remote.get("item_id") or ""),
                         "local_updated_at": row.get("updated_at") or row.get("created_at") or "",
                         "remote_updated_at": "", "resolution": "remote_missing"})
    return rows


def _pull_time_range(remote: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Earliest/latest date covered by the remote rows a pull would merge."""
    dates: List[str] = []
    for item in remote:
        for key in ("raw_start", "start_at", "raw_end", "end_at", "due_date", "deadline_at", "date"):
            text = str(item.get(key) or "").strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]):
                dates.append(text[:10])
    dates.sort()
    return {"start": dates[0] if dates else "", "end": dates[-1] if dates else "",
            "count": len(remote)}


def _remote_schedule_items() -> Tuple[List[Dict[str, Any]], List[str]]:
    events, task_data, warnings = fetch_google_data(force=True)
    return [*events, *(task_data.get("items") or [])], list(warnings)


def _schedule_conflicts(local: List[Dict[str, Any]],
                        remote: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pair each local row with the remote item it mirrors.

    A pushed row keeps its local id and stores the Google item under
    ``remote.item_id``; a pulled row may carry the remote id directly. Comparing
    raw id sets misses both cases, so the link is resolved explicitly here.
    """
    remote_by_id = {str(item.get("id")): item for item in remote if item.get("id")}
    conflicts = []
    for row in local:
        remote_row = row.get("remote") if isinstance(row.get("remote"), dict) else {}
        remote_id = str(remote_row.get("item_id") or row.get("id") or "")
        other = remote_by_id.get(remote_id)
        if other is None:
            continue
        local_ts = _manual_sync_timestamp(row.get("updated_at") or row.get("created_at"))
        remote_ts = _manual_sync_timestamp(other.get("updated") or other.get("updated_at"))
        if local_ts > remote_ts:
            resolution = "local_newer"
        elif remote_ts > local_ts:
            resolution = "remote_newer"
        else:
            resolution = "ambiguous"
        conflicts.append({"id": str(row.get("id")), "remote_id": remote_id,
                          "name": row.get("name"),
                          "local_updated_at": row.get("updated_at") or row.get("created_at") or "",
                          "remote_updated_at": other.get("updated") or other.get("updated_at") or "",
                          "resolution": resolution})
    return conflicts


def _card_push_snapshot() -> Dict[str, int]:
    try:
        projects = [p for p in (load_json(PROJECTS_JSON).get("projects") or [])
                    if isinstance(p, dict) and p.get("status") not in {"archived", "deprecated"}]
    except (OSError, ValueError):
        projects = []
    handoff = len([p for p in HANDOFF_DIR.glob("*") if p.is_file()]) if HANDOFF_DIR.exists() else 0
    return {"projects": len(projects),
            "attachments": sum(len(p.get("attachments") or []) for p in projects),
            "handoff": handoff}


def build_manual_sync_snapshot(direction: str, local=None, remote_data=None) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Shared preview/confirm payload so both sides derive the same key."""
    if direction in {"cards", "cards_pull"}:
        if not DRIVE_ENABLED:
            return None, {"error": "Drive 已关闭，卡片状态同步不可用。", "code": "drive_disabled"}
        snapshot = {"direction": direction, "local": [], "remote_count": 0,
                    "conflicts": [], "cards": _card_push_snapshot()}
        if direction == "cards_pull":
            try:
                snapshot["remote_revision"] = drive_card_state_revision()
            except (OSError, RuntimeError, ValueError, KeyError):
                return None, {"error": "无法读取 Drive 卡片状态。", "code": "google_failed"}
            snapshot["remote_count"] = len(snapshot["remote_revision"])
            snapshot["local_revision"] = (PROJECTS_JSON.stat().st_mtime_ns if PROJECTS_JSON.exists() else 0)
        return snapshot, None
    local = _active_local_schedules() if local is None else local
    if direction == "push":
        local = [row for row in local if not row.get("remote_primary") or row.get("pending_push")]
        conflicts = _push_conflicts(local)
        conflict_ids = {row["id"] for row in conflicts}
        briefs = [_local_schedule_brief(row, _schedule_target(row)) for row in local
                  if row["id"] not in conflict_ids]
        writable = [row for row in briefs if row["target"]["id"]]
        return {"direction": "push", "local": briefs, "remote_count": 0,
                "targets": _push_targets(writable),
                "create_count": sum(not row["remote_id"] for row in writable),
                "update_count": sum(bool(row["remote_id"]) for row in writable),
                "local_revision": manual_sync_key(local),
                "conflicts": [row["id"] for row in conflicts],
                "conflict_detail": conflicts}, None
    remote, warnings = _remote_schedule_items() if remote_data is None else remote_data
    if warnings:
        return None, {"error": "Google 拉取失败，请稍后重试。", "code": "google_failed",
                      "warnings": warnings}
    conflicts = _schedule_conflicts(local, remote)
    return {"direction": "pull",
            "local": [_local_schedule_brief(row) for row in local],
            "remote_count": len(remote),
            "targets": [],
            "time_range": _pull_time_range(remote),
            "local_revision": manual_sync_key(local),
            "remote_revision": manual_sync_key(sorted(manual_sync_key(item) for item in remote)),
            "conflicts": [row["id"] for row in conflicts],
            "conflict_detail": conflicts}, None


def manual_sync_key(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sync_bound_local_schedules():
    with SCHEDULE_CREATE_LOCK:
        for row in load_local_schedules():
            mapping = row.get("remote") or {}
            if row.get("pending_delete") and mapping.get("item_id") and mapping.get("container_id"):
                kind, item, container = row["kind"], mapping["item_id"], mapping["container_id"]
                _, error = delete_google_source(kind, item, container)
                if not error:
                    with STATE_LOCK:
                        items = load_local_schedules()
                        save_local_schedules([item for item in items if item.get("id") != row["id"] or not item.get("pending_delete")])
                    remove_cached_google_source(kind, item, container)
                continue
            if (not row.get("remote_primary") or not row.get("pending_push")
                    or row.get("remote_conflict") or row.get("remote_deleted")):
                continue
            target = _schedule_target(row)
            push_local_schedule_row(dict(row), "bound:" + row["id"], target)


def push_local_schedule_row(row: Dict[str, Any], key: str,
                            target: Dict[str, str]) -> Dict[str, Any]:
    """Push a confirmed local row and keep its identity when recording the link."""
    local_id = str(row.get("id") or "")
    kind = str(row.get("kind") or "event")
    name = str(row.get("name") or "").strip()
    outcome = {"id": local_id, "name": name}
    if not name:
        return {**outcome, "state": "skipped", "error": "名称为空"}
    original = dict(row)
    try:
        normalize_local_schedule(row)
    except (ValueError, KeyError):
        return {**outcome, "state": "failed", "error": "日期或时间无效"}
    if kind == "event" and not get_gcalendar_bin():
        return {**outcome, "state": "failed", "error": "Google 日历未启用"}
    if kind == "task" and not google_tasks_available():
        return {**outcome, "state": "failed", "error": "Google Tasks 未启用"}
    if not target["id"]:
        return {**outcome, "state": "failed", "error": "未找到可写入的 Google 目标"}

    mapping = row.get("remote") if isinstance(row.get("remote"), dict) else {}
    remote_id = str(mapping.get("item_id") or "")
    request = schedule_write_request(row, target["id"], target["name"])
    write = {"sync_state": "remote_unknown", "item_id": remote_id, "idempotency_key": key,
             "container_id": target["id"], "container_name": target["name"]}
    staged = {**original, "google_write": write}
    with STATE_LOCK:
        items = load_local_schedules()
        local = next((x for x in items if x.get("id") == local_id), None)
        if local != original:
            return {**outcome, "state": "failed", "error": "本地日程已变化"}
        local["google_write"] = write
        save_local_schedules(items)

    desired = schedule_source_fields(row, request)
    baseline = mapping.get("fields")
    conflicts = {}
    if remote_id and uses_google_oauth() and not TEST_MODE and not isinstance(baseline, dict):
        conflicts = {"binding": {"google": "等待核对远端版本", "workbench": desired}}
        result = GoogleScheduleWriteResult("pending_remote", error="先拉取 Google 事项以建立同步基线")
    elif remote_id and uses_google_oauth() and isinstance(baseline, dict):
        edits = {field: value for field, value in desired.items() if value != baseline.get(field)}
        try:
            if edits:
                _, _, conflicts = write_source_fields(kind, remote_id, target["id"], edits, baseline,
                    confirm_notes="notes" in edits and row.get("confirmed_notes") == edits["notes"])
        except (OSError, ValueError, KeyError):
            result = GoogleScheduleWriteResult("remote_unknown", error="Google 未确认本地事项更新")
        else:
            result = (GoogleScheduleWriteResult("pending_remote", error="Google 同字段已有修改")
                      if conflicts else GoogleScheduleWriteResult("synced", remote_id, target["id"], target["name"]))
    else:
        result = write_google_schedule(request, remote_id=remote_id, timeout=30)
    with STATE_LOCK:
        items = load_local_schedules()
        local = next((x for x in items if x.get("id") == local_id), None)
        if result.sync_state != "synced":
            if local is not None and result.sync_state != write["sync_state"]:
                local["google_write"] = {**write, "sync_state": result.sync_state}
                if conflicts:
                    local["remote_conflict"] = {"fields": conflicts, "detected_at": workbench_now().isoformat()}
                save_local_schedules(items)
            return {**outcome, "state": "failed", "sync_state": result.sync_state, "error": result.error}
        if local is None:
            return {**outcome, "state": "failed", "error": "本地日程已变化"}
        edited = local != staged
        now = workbench_now().isoformat(timespec="seconds")
        local["remote"] = {"kind": kind, "item_id": result.item_id, "container_id": result.container_id,
                           "container_name": result.container_name, "synced_at": now,
                           "idempotency_key": key}
        if not TEST_MODE and uses_google_oauth():
            local["remote"]["fields"] = desired
            local["remote_primary"] = True
        for marker in ("remote_conflict", "remote_missing", "remote_deleted", "pending_push", "google_write"):
            local.pop(marker, None)
        if not edited:
            local.pop("confirmed_notes", None)
        if edited:
            local["pending_push"] = True
        else:
            local["updated_at"] = now
        if not TEST_MODE and uses_google_oauth() and not edited:
            doc = load_json(PROJECTS_JSON)
            linked = [
                card for card in doc.get("projects", [])
                if (card.get("linked_source") or {}).get("local")
                and card["linked_source"].get("kind") == kind
                and card["linked_source"].get("item_id") == local_id
            ]
            for card in linked:
                source = card["linked_source"]
                before = json.loads(json.dumps(card))
                source.update(local=False, item_id=result.item_id, container_id=result.container_id,
                              source_name=result.container_name, last_remote_notes=request["notes"],
                              due_at=request["due_at"], end_at=request["end_at"], location=request["location"])
                parsed = parse_structured_notes(request["notes"])
                before.update(background=parsed["background"], goal=parsed["goal"],
                              completed=parsed["progress"], blockers=parsed["blockers"])
                stage_card_source_write(card, before)
            if linked:
                doc["updated_at"] = now
                write_schedule_and_projects(items, [dict(x) if x is not local else staged for x in items], doc)
            else:
                save_local_schedules(items)
        else:
            save_local_schedules(items)
    project_google_schedule_write({**request, "item_id": result.item_id, "container_id": result.container_id,
                                   "container_name": result.container_name,
                                   "status": desired.get("status") if isinstance(baseline, dict) else None},
                                  update=bool(remote_id))
    return {**outcome, "remote_id": result.item_id, "state": "updated" if remote_id else "created"}


def merge_pulled_schedules(remote_items: List[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
    """Merge a Google pull into local_schedules.json under the conflict policy.

    Tombstones win first; otherwise the row with the newest ``updated_at`` wins.
    When neither side can be proven newer both are kept: the local row stays
    untouched and the remote candidate is stored under ``remote_conflict`` so
    the user can choose. Nothing is ever silently overwritten.
    """
    remote_by_id = {str(item.get("id")): item for item in remote_items if item.get("id")}
    with CACHE_LOCK:
        deleted = {str(item) for item in GOOGLE_CACHE.get("deleted_calendar_ids") or []}
    outcomes: List[Dict[str, Any]] = []
    now = workbench_now().isoformat(timespec="seconds")
    with STATE_LOCK:
        items = load_local_schedules()
        changed = False
        for row in items:
            if not isinstance(row, dict):
                continue
            mapping = row.get("remote") if isinstance(row.get("remote"), dict) else {}
            remote_id = str(mapping.get("item_id") or "")
            if not remote_id:
                continue
            local_id = str(row.get("id") or "")
            if row.get("remote_primary") and row.get("pending_push"):
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "local_newer", "error": "本地修改等待 Google 逐字段核对"})
                continue
            if remote_id in deleted:
                row["remote_deleted"] = True
                row["updated_at"] = now
                changed = True
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "remote_deleted", "error": "远端已删除，本地保留待选择"})
                continue
            other = remote_by_id.get(remote_id)
            if other is None:
                row["remote_missing"] = True
                row["updated_at"] = now
                changed = True
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "skipped", "error": "远端已不存在，本地保留"})
                continue
            local_ts = _manual_sync_timestamp(row.get("updated_at") or row.get("created_at"))
            remote_ts = _manual_sync_timestamp(other.get("updated") or other.get("updated_at"))
            if local_ts > remote_ts:
                row["pending_push"] = True
                changed = True
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "local_newer"})
            elif remote_ts > local_ts:
                _apply_remote_schedule(row, other)
                row["updated_at"] = now
                for marker in ("remote_conflict", "remote_missing", "remote_deleted"):
                    row.pop(marker, None)
                changed = True
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "updated"})
            else:
                row["remote_conflict"] = {
                    "remote": {"id": remote_id,
                               "name": other.get("summary") or other.get("name"),
                               "updated_at": other.get("updated") or other.get("updated_at")},
                    "detected_at": now, "idempotency_key": key,
                }
                changed = True
                outcomes.append({"id": local_id, "name": row.get("name"), "remote_id": remote_id,
                                 "state": "conflict", "error": "两侧更新时间相同，已保留双方待选择"})
        if changed:
            save_local_schedules(items)
    return outcomes


def build_manual_sync_receipt(direction: str, outcomes: List[Dict[str, Any]],
                              warnings: List[str]) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for row in outcomes:
        state = str(row.get("state") or "unknown")
        counts[state] = counts.get(state, 0) + 1
    failures = counts.get("failed", 0)
    partial = failures or counts.get("conflict") or counts.get("remote_deleted") or counts.get("local_newer")
    return {"direction": direction, "label": MANUAL_SYNC_DIRECTIONS.get(direction, direction),
            "state": "failed" if failures and failures == len(outcomes)
                     else "partial" if partial else "completed",
            "total": len(outcomes), "counts": counts, "items": outcomes,
            "warnings": [str(item) for item in (warnings or [])],
            "completed_at": workbench_now().isoformat(timespec="seconds")}
