"""日程源（Google 日历/任务）的创建、更新、删除与绑定对账。

create_schedule_once 与 apply_source_update 通过 responder.send_json 回报结果，调用方可以是 HTTP 处理器，也可以是导入候选的内存应答对象。"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from config import (
    CACHE_LOCK,
    GOOGLE_CACHE,
    GTASKS_CLI,
    LOGGER,
    PROJECTS_JSON,
    PYTHON_EXE,
    SOURCE_CATEGORY_MAP,
    STATE_LOCK,
    TEST_MODE,
    effective_time_zone,
    get_gcalendar_bin,
    google_sync_config_error,
    google_tasks_available,
    run_cmd,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    _compute_event_time_fields,
    _recompute_task_counts,
    patch_google_cache_item_update,
    project_google_schedule_write,
    save_remote_cache_to_disk,
    schedule_row_from_record,
    write_google_schedule,
)
from google_card_sync import NOTE_FIELDS, patch_note_fields, write_source_fields
from storage import (
    atomic_write_json,
    configured_source_category,
    get_categories,
    load_json,
    map_source_to_category,
    parse_structured_notes,
)
from action_graph import card_step_fields, update_card_blockers
from onboarding import google_containers, settings as onboarding_settings
from import_sources import (
    GoogleProgressSyncError,
    import_source_key,
    import_source_progress_path,
    load_import_source_progress,
    sync_import_progress_notes,
)
from local_schedules import (
    LOCAL_SCHEDULES_JSON,
    SCHEDULE_REQUESTS_JSON,
    _normalize_iso_datetime,
    _write_project_state,
    _write_state_steps,
    load_local_schedules,
    load_schedule_requests,
    normalize_local_schedule,
    save_local_schedules,
    save_schedule_requests,
    schedule_local_id,
    schedule_notes,
    schedule_write_request,
    write_schedule_and_projects,
)
from remote_refresh import trigger_remote_refresh_async
import workbench_runtime


def delete_google_source(kind: str, item_id: str, container_id: str) -> Tuple[int, str]:
    if TEST_MODE:
        return 403, "隔离预览禁止删除 Google 记录。"
    if error := google_sync_config_error():
        return 503, error
    if kind == "event":
        gcal_bin = get_gcalendar_bin()
        if not gcal_bin:
            return 409, "Google Calendar 未连接"
        cmd = [gcal_bin, "mutate", "delete", item_id, "--cal", container_id]
        failure = "Google Calendar 删除失败，卡片和本地状态均已保留。请核对 Google 记录。"
    else:
        if not google_tasks_available():
            return 409, "Google Tasks 未连接"
        cmd = [PYTHON_EXE, str(GTASKS_CLI), "delete", "--list", container_id, "--task-id", item_id]
        failure = "Google Tasks 删除失败，卡片和本地状态均已保留。请核对 Google 记录。"
    try:
        rc, out, err = run_cmd(cmd, timeout=30)
    except OSError as exc:
        LOGGER.warning("Google source delete command could not start: %s", type(exc).__name__)
        return 502, failure
    if rc != 0:
        # 404/410 means the Event/Task is already gone: treat the delete as
        # successful. Match only real HTTP status shapes so that IDs or
        # timestamps containing "404"/"410" are not misread as deleted.
        if re.search(
            r"(?:http\s*(?:error\s*)?(?:404|410)\b"
            r"|status[\"']?\s*[:=]\s*(?:404|410)\b"
            r"|failed\s*\((?:404|410)\))",
            f"{out} {err}", re.I,
        ):
            return 200, ""
        return 502, failure

    return 200, ""


def remove_cached_google_source(kind: str, item_id: str, container_id: str) -> None:
    with CACHE_LOCK:
        if kind == "event":
            deleted_ids = GOOGLE_CACHE.setdefault("deleted_calendar_ids", [])
            if item_id not in deleted_ids:
                deleted_ids.append(item_id)
            GOOGLE_CACHE["calendar_events"] = [
                row for row in GOOGLE_CACHE.get("calendar_events", [])
                if str(row.get("id") or "") != item_id or (row.get("cal_id") and row["cal_id"] != container_id)
            ]
        else:
            task_data = GOOGLE_CACHE.setdefault("tasks_data", {"counts": {}, "items": []})
            deleted = {tuple(row) for row in GOOGLE_CACHE.get("deleted_tasks", [])}
            deleted.add((container_id, item_id))
            GOOGLE_CACHE["deleted_tasks"] = sorted(deleted)
            task_data["items"] = [row for row in task_data.get("items", [])
                                   if (str(row.get("id") or ""), str(row.get("list_id") or "")) != (item_id, container_id)]
            task_data["counts"] = _recompute_task_counts(task_data["items"])
    save_remote_cache_to_disk()


def resolve_schedule_target(kind: str, category: str = "", container_name: str = "",
                            container_id: str = "") -> Optional[Dict[str, str]]:
    """Use an explicit Google destination or reverse the source-category mapping."""
    preferences = onboarding_settings()
    containers = google_containers(preferences)
    rows = (containers["calendars"] if kind == "event" else
            [{"id": row["id"], "name": row["title"]} for row in containers["tasklists"]])
    targets = [{"id": row["id"], "name": row["name"]} for row in rows]
    if container_id or container_name:
        key, value = ("id", container_id) if container_id else ("name", container_name)
        return next((row for row in targets if row[key] == value), None)

    mapping = preferences["google_source_category_map"]
    user_categories = [(row, configured_source_category(row["name"], mapping,
                                                         container_id=row["id"], kind=kind))
                       for row in targets]
    if category:
        for row, mapped in user_categories:
            if mapped == category:
                return row
        for row, mapped in user_categories:
            if not mapped and SOURCE_CATEGORY_MAP.get(row["name"]) == category:
                return row

    if uses_google_oauth():
        default_id = containers.get("default_calendar_id" if kind == "event" else "preferred_tasklist_id")
        default_name = "Personal Workbench" if kind == "event" else "首选清单"
        target = next((row for row in targets if row["id"] == default_id), None)
        if target:
            return target
        if kind == "task":
            return {"id": "@preferred", "name": default_name}
        return next((row for row in targets if row["name"] == default_name), None)
    fallbacks = ("个人安排", "个人生活") if kind == "event" else ("我的任务",)
    return next((row for name in fallbacks for row in targets if row["name"] == name),
                targets[0] if targets else None)


def project_confirmed_notes(card, previous, updated):
    before = parse_structured_notes(previous)
    after = parse_structured_notes(updated)
    source = card["linked_source"]
    pending = source.get("pending_fields") or {}
    for field, key in (("background", "background"), ("goal", "goal"), ("progress", "completed"),
                       ("blockers", "blockers")):
        if field in pending or before[field] == after[field]:
            continue
        value = after[field]
        if field == "progress":
            local = [line for line in (card.get(key) or []) if line not in before[field] and line not in value]
            value = value + local
            operations = card.get("import_progress") or {}
            for op, entry in list(operations.items()):
                if entry.get("line") in value:
                    entry["index"] = value.index(entry["line"])
                else:
                    operations.pop(op)
        if field == "blockers":
            update_card_blockers(card, value)
        else:
            card[key] = value
    source["last_remote_notes"] = patch_note_fields(
        updated, {field: before[field] for field in NOTE_FIELDS.keys() & pending.keys()})


def source_category_path():
    return PROJECTS_JSON.parent / "source_categories.json"


def project_source_categories(events, tasks, projects, categories, mapping):
    explicit = load_json(source_category_path()) if source_category_path().is_file() else {}
    valid = {category["id"] for category in categories}
    by_id = {card["id"]: card for card in projects}
    for kind, sources, id_field, name_field in (
        ("event", events, "cal_id", "cal_name"), ("task", tasks, "list_id", "list_title"),
    ):
        for source in sources:
            if not source.get("id"):
                continue
            local = source.get("local", False)
            container = source.get(id_field) or ""
            override = explicit.get(import_source_key(kind, source["id"], container, local))
            saved = source.get("category")
            category = override if override in valid else saved if saved in valid else ""
            if not category and not local:
                category = map_source_to_category(source.get(name_field) or "", categories, container_id=container,
                                                  kind=kind, fallback=False, mapping=mapping)
            source["category_override"] = override if override in valid else None
            bound = by_id.get(source.get("bound_project_id"))
            source["category"] = bound["category"] if bound and bound.get("category") in valid else category


def _mark_calendar_binding_deleted(projects, item_id: str, container_id: str, deleted: bool = True) -> bool:
    """Keep the card's source relation while recording a confirmed remote deletion."""
    changed = False
    stamp = workbench_now().isoformat(timespec="seconds")
    for project in projects:
        source = project.get("linked_source")
        if (not isinstance(source, dict) or source.get("local")
                or source.get("kind") != "event"
                or str(source.get("item_id") or "") != str(item_id)
                or str(source.get("container_id") or container_id) != str(container_id)):
            continue
        if deleted:
            if not source.get("calendar_event_deleted"):
                source["calendar_event_deleted"] = True
                source["calendar_event_deleted_at"] = stamp
                changed = True
        elif source.pop("calendar_event_deleted", None) is not None:
            source.pop("calendar_event_deleted_at", None)
            changed = True
    return changed


def _reconcile_calendar_binding_deletions(projects, events, calendar_fetch_status, now=None) -> bool:
    """Mark missing bindings only for calendars whose current event list succeeded."""
    now = now or workbench_now()
    event_map = {(str(event.get("cal_id") or ""), str(event.get("id"))): event for event in events
                 if event.get("id") and not event.get("local")}
    today = now.date()
    through = today + dt.timedelta(days=14)
    changed = False
    for project in projects:
        source = project.get("linked_source")
        if (not isinstance(source, dict) or source.get("local") or source.get("kind") != "event"
                or not source.get("item_id")):
            continue
        item_id = str(source.get("item_id"))
        container_id = str(source.get("container_id") or "")
        if (container_id, item_id) in event_map:
            if calendar_fetch_status.get(container_id) is not True:
                continue
            changed = _mark_calendar_binding_deleted(
                [project], item_id, container_id, deleted=False) or changed
            continue
        if calendar_fetch_status.get(container_id) is not True:
            continue
        try:
            due_raw = str(source.get("due_at") or "")
            event_day = dt.date.fromisoformat(_compute_event_time_fields(due_raw)[0])
        except ValueError:
            continue
        # google_sync currently asks Google for today through the next 14 days.
        # Outside that authoritative window an absent event ID is inconclusive.
        if today <= event_day <= through:
            changed = _mark_calendar_binding_deleted(
                [project], item_id, container_id, deleted=True) or changed
    return changed


def store_schedule_fallback(item: Dict[str, Any], client_key: str,
                            previous: Dict[str, Any], sync_state: str) -> Dict[str, Any]:
    """Retain the local Schedule Source until a Google write is acknowledged."""
    with STATE_LOCK:
        items = load_local_schedules()
        previous_items = [dict(item) for item in items]
        local_id = previous.get("local_id") or schedule_local_id(client_key)
        target = next((x for x in items if x.get("id") == local_id), None)
        if target is None:
            target = {"id": local_id, "created_at": workbench_now().isoformat(timespec="seconds")}
            items.append(target)
            target.update(item)
        target["google_retryable"] = sync_state == "pending_remote"
        ledger = load_schedule_requests()
        ledger[client_key] = {
            **previous,
            "kind": item["kind"], "name": item["name"], "local_id": local_id,
            "sync_state": sync_state,
        }
        _write_state_steps([
            ("schedules", LOCAL_SCHEDULES_JSON, lambda: save_local_schedules(items),
             lambda: save_local_schedules(previous_items)),
            ("schedule_requests", SCHEDULE_REQUESTS_JSON, lambda: save_schedule_requests(ledger), None),
        ])
        return target


def finish_schedule_fallback(record: Dict[str, Any]) -> None:
    local_id = record.get("local_id")
    if not local_id:
        return
    with STATE_LOCK:
        items = load_local_schedules()
        local = next((item for item in items if item.get("id") == local_id), None)
        if not local:
            return
        request = record.get("request") or {}
        # Preserve edits made to the local copy while the remote request ran.
        if (local.get("status") in {"done", "archived", "deprecated"} or
                any(local.get(key, "") != request.get(key, "")
                    for key in ("name", "kind", "category", "due_at", "end_at", "location")) or
                schedule_notes(local) != request.get("notes", "")):
            return
        remaining = [item for item in items if item.get("id") != local_id]
        doc = load_json(PROJECTS_JSON)
        bound = False
        for project in doc.get("projects", []):
            source = project.get("linked_source") or {}
            if source.get("item_id") == local_id and source.get("local"):
                source.update(local=False, item_id=record["item_id"], container_id=record["container_id"],
                              source_name=record["container_name"], due_at=record["due_at"],
                              end_at=record["end_at"], location=record["location"],
                              last_remote_notes=record["notes"], last_synced_at=workbench_runtime.clock().time())
                project.pop("local_schedule", None)
                bound = True
        if bound:
            write_schedule_and_projects(remaining, items, doc)
        else:
            save_local_schedules(remaining)
        entries = load_import_source_progress()
        key = import_source_key(record["kind"], record["item_id"], record["container_id"], False)
        pending = [entry for entry in entries.values()
                   if entry.get("locally_applied") and entry.get("sync_state") == "remote_unknown" and entry["source_id"] == key]
        for entry in pending:
            try:
                sync_import_progress_notes(entry)
            except GoogleProgressSyncError:
                continue
            entry["sync_state"] = "synced"
        if pending:
            atomic_write_json(import_source_progress_path(), entries)


def create_schedule_once(responder, body, item, client_key, ledger, retry_local_id):
    previous = ledger.get(client_key) or {}
    if previous.get("item_id"):
        finish_schedule_fallback(previous)
        responder.send_json(200, {"ok": True, "google": True, "idempotent": True,
                             "sync_state": "synced", "item": schedule_row_from_record(previous)})
        return
    if previous.get("sync_state") == "remote_unknown" or (
        previous.get("sync_state") == "pending_remote" and "request" not in previous and not retry_local_id
    ):
        responder.send_json(200, {"ok": True, "google": False, "sync_state": "remote_unknown", "retryable": False,
                             "warning": "Google 写入结果待核对，请先检查目标日历或任务清单"})
        return
    kind = item["kind"]
    if kind not in {"task", "event"}:
        responder.send_json(400, {"error": "请选择活动或待办"})
        return
    gcal_bin = get_gcalendar_bin() if kind == "event" else None
    remote_ready = google_tasks_available() if kind == "task" else bool(gcal_bin)
    if body.get("client_key") and not previous:
        sid = schedule_local_id(client_key)
        local = next((row for row in load_local_schedules() if row.get("id") == sid), None)
        if local:
            responder.send_json(200, {"ok": True, "item": local, "idempotent": True})
            return
        body = {**body, "id": sid}
    if not remote_ready:
        if previous or retry_local_id:
            responder.send_json(503, {"error": "请恢复对应的 Google 连接后重试"})
            return
        responder.handle_local_schedule_upsert({**body, "action": "create"})
        return
    if not item["name"]:
        responder.send_json(400, {"error": "请输入名称并选择日程类型"})
        return
    try:
        normalize_local_schedule(item)
    except ValueError:
        responder.send_json(400, {"error": "请检查日期与时间"})
        return
    item.setdefault("category", "")
    item.setdefault("location", "")
    pinned = previous.get("request")
    if pinned:
        container_id, container_name = pinned["container_id"], pinned["container_name"]
    else:
        container_id = "" if retry_local_id else str(body.get("container_id") or "").strip()
        container_name = "" if retry_local_id else str(body.get("container_name") or "").strip()
        target = resolve_schedule_target(kind, item["category"], container_name, container_id)
        if (retry_local_id and target and map_source_to_category(
                target["name"], get_categories(load_json(PROJECTS_JSON)),
                container_id=target["id"], kind=kind) != item["category"]):
            responder.send_json(409, {"error": "请先核对原分类对应的 Google 写入目标"})
            return
        if not target:
            responder.send_json(409 if container_id or container_name else 503,
                           {"error": "未找到可写入的 Google 目标，请检查同步配置后重试"})
            return
        container_id, container_name = target["id"], target["name"]

    if kind == "event":
        start_at, end_at = item["start_at"], item["end_at"]
        if not start_at or not end_at or end_at == start_at:
            responder.send_json(400, {"error": "结束时间须晚于开始时间"})
            return
        if (len(start_at) == 10) != (len(end_at) == 10):
            responder.send_json(400, {"error": "开始和结束须使用相同的时间格式"})
            return

    request = schedule_write_request(item, container_id, container_name)
    if "request" in previous and previous["request"] != request:
        responder.send_json(409, {"error": "日程或 Google 写入目标已变化，请先核对原记录"})
        return
    previous = {**previous, "request": request, "kind": kind, "name": item["name"],
                "created_at": workbench_now().isoformat(timespec="seconds")}
    if body.get("import_candidate") is True:
        previous["import_category"] = item["category"]
    staged = store_schedule_fallback(item, client_key, previous, "remote_unknown")
    previous["local_id"] = staged["id"]
    result = write_google_schedule(request)
    if result.sync_state != "synced":
        retryable = result.sync_state == "pending_remote"
        local_item = store_schedule_fallback(item, client_key, previous, result.sync_state) if retryable else staged
        LOGGER.warning("Google schedule write %s (kind=%s)", result.sync_state, kind)
        responder.send_json(200, {
            "ok": True, "google": False, "sync_state": result.sync_state,
            "retryable": retryable,
            "local_item": local_item,
            "warning": ("Google 拒绝写入，已保留本地记录，可重试同步" if retryable else
                        "已保留本地记录，请先核对 Google 写入结果"),
        })
        return

    with STATE_LOCK:
        ledger = load_schedule_requests()
        record = {
            **previous, **request, "item_id": result.item_id,
            "container_id": result.container_id, "container_name": result.container_name,
            "sync_state": "synced", "created_at": workbench_now().isoformat(timespec="seconds"),
        }
        ledger[client_key] = record
        save_schedule_requests(ledger)
    finish_schedule_fallback(record)
    row = project_google_schedule_write(record)
    responder.send_json(200, {"ok": True, "item": row, "google": True, "sync_state": "synced"})


def apply_source_update(responder, body: Dict[str, Any]) -> None:
    kind = (body.get("kind") or "").strip()
    item_id = (body.get("item_id") or "").strip()
    container_id = (body.get("container_id") or "").strip()
    if not kind or not item_id or not container_id:
        responder.send_json(400, {"error": "kind, item_id and container_id are required"})
        return
    title = (body.get("title") or body.get("summary") or "").strip()
    notes = body.get("notes") if body.get("notes") is not None else body.get("description")
    due_at = (body.get("due_at") or "").strip()
    has_task_due = kind == "task" and body.get("due_at") is not None
    category = str(body.get("category") or "").strip()
    if category and category not in {row["id"] for row in get_categories(load_json(PROJECTS_JSON))}:
        responder.send_json(400, {"error": "请选择有效的工作台分类"})
        return
    start_at = (body.get("start_at") or "").strip()
    end_at = (body.get("end_at") or "").strip()
    location = body.get("location")

    conditional = kind in {"task", "event"} and uses_google_oauth() and isinstance(body.get("base"), dict)
    if kind == "event" and notes is not None and not conditional and body.get("confirm_notes") is not True:
        responder.send_json(409, {"error": "请确认共享活动备注可见性。", "code": "shared_notes"})
        return
    category_only = kind in {"task", "event"} and "category" in body and not (
        title or notes is not None or has_task_due or start_at or end_at or location is not None)
    if category_only:
        pass
    elif conditional:
        edits = {"title": title or None, "notes": notes,
                 "due_at": due_at[:10] if has_task_due else None,
                 "start_at": _normalize_iso_datetime(start_at) if start_at else None,
                 "end_at": _normalize_iso_datetime(end_at) if end_at else None, "location": location}
        edits = {key: value for key, value in edits.items() if value is not None}
        try:
            if edits:
                _, applied, conflicts = write_source_fields(kind, item_id, container_id, edits, body["base"],
                                                            confirm_notes=body.get("confirm_notes") is True)
                if conflicts:
                    # Independently applied values still have to come back through the remote snapshot.
                    trigger_remote_refresh_async()
                    shared = any(row.get("reason") == "shared_notes" for row in conflicts.values())
                    responder.send_json(409, {"error": "请确认共享活动备注可见性。" if shared else "Google 已修改同一字段，请重新拉取核对。",
                                         "code": "shared_notes" if shared else "source_conflict", "conflicts": conflicts,
                                         "applied": applied})
                    return
        except (OSError, ValueError, KeyError):
            responder.send_json(502, {"error": "Google 未确认修改，请刷新后核对。"})
            return
    elif kind == "task":
        if not google_tasks_available():
            responder.send_json(409, {"error": "Google Tasks 未连接"})
            return
        cmd = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container_id, "--task-id", item_id]
        if title:
            cmd.extend(["--title", title])
        if has_task_due:
            cmd.extend(["--due", due_at[:10]])
        if notes is not None:
            cmd.extend(["--notes", str(notes)])
        rc, out, err = run_cmd(cmd, timeout=25)
        if rc != 0:
            responder.send_json(500, {"error": (err or out).strip()[:240]})
            return
    elif kind == "event":
        gcal_bin = get_gcalendar_bin()
        if not gcal_bin:
            responder.send_json(500, {"error": "gcalendar CLI not found"})
            return
        cmd = [gcal_bin, "mutate", "update", item_id, "--cal", container_id]
        if title:
            cmd.extend(["--summary", title])
        if notes is not None:
            cmd.extend(["--description", str(notes)])
        if location is not None:
            cmd.extend(["--location", str(location)])
        if start_at:
            s_val = _normalize_iso_datetime(start_at)
            cmd.extend(["--start", s_val])
        if end_at:
            e_val = _normalize_iso_datetime(end_at)
            cmd.extend(["--end", e_val])
        if len(start_at) == 10:
            cmd.append("--all-day")
        elif uses_google_oauth() and (zone := getattr(effective_time_zone(), "key", None)):
            cmd.extend(["--time-zone", zone])
        rc, out, err = run_cmd(cmd, timeout=25)
        if rc != 0:
            responder.send_json(500, {"error": (err or out).strip()[:240]})
            return
    else:
        responder.send_json(400, {"error": f"Unsupported kind: {kind}"})
        return

    updated_cards: List[str] = []
    updated_projects: List[Dict[str, Any]] = []
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        if "category" in body:
            category_path = source_category_path()
            overrides = load_json(category_path) if category_path.is_file() else {}
            key = import_source_key(kind, item_id, container_id, False)
            if category:
                overrides[key] = category
            else:
                overrides.pop(key, None)
            atomic_write_json(category_path, overrides)
        for p in doc.get("projects", []):
            ls = p.get("linked_source")
            if (isinstance(ls, dict) and not ls.get("local") and ls.get("kind") == kind
                    and ls.get("item_id") == item_id and ls.get("container_id", container_id) == container_id):
                if title:
                    p["name"] = title
                if category and p.get("status") not in {"archived", "deprecated"}:
                    p["category"] = category
                if notes is not None and conditional:
                    project_confirmed_notes(p, str(body["base"].get("notes") or ""), str(notes))
                elif notes is not None:
                    parsed = parse_structured_notes(str(notes))
                    if parsed["background"]:
                        p["background"] = parsed["background"]
                    if parsed["goal"]:
                        p["goal"] = parsed["goal"]
                    if parsed["progress"]:
                        p["completed"] = parsed["progress"]
                    if parsed["blockers"] and parsed["blockers"] != card_step_fields(p)["blockers"]:
                        update_card_blockers(p, parsed["blockers"])
                    if parsed.get("local_file_path"):
                        p["local_file_path"] = parsed["local_file_path"]
                    ls["last_remote_notes"] = str(notes)
                if start_at:
                    ls["due_at"] = _normalize_iso_datetime(start_at)
                elif has_task_due:
                    ls["due_at"] = due_at[:10]
                if end_at:
                    ls["end_at"] = _normalize_iso_datetime(end_at)
                if location is not None:
                    ls["location"] = str(location)
                ls["last_synced_at"] = workbench_runtime.clock().time()
                updated_cards.append(p["id"])
                updated_projects.append(json.loads(json.dumps(p, ensure_ascii=False)))
        if updated_cards:
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            _write_project_state(doc)
    patch_google_cache_item_update(
        kind,
        item_id,
        title=title or None,
        notes=str(notes) if notes is not None else None,
        due_at=due_at[:10] if has_task_due else None,
        start_at=_normalize_iso_datetime(start_at) if start_at else None,
        end_at=_normalize_iso_datetime(end_at) if end_at else None,
        location=str(location) if location is not None else None,
        container_id=container_id,
    )
    save_remote_cache_to_disk()
    responder.send_json(200, {"ok": True, "updated_cards": updated_cards, "updated_projects": updated_projects})
