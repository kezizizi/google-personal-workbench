"""概览构建与后台 Google 日程源对账（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import re
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Dict, List

from config import (
    ALLOWED_AGENTS,
    BRIEFS_DIR,
    CACHE_LOCK,
    DRIVE_ENABLED,
    DRIVE_SYNC_STATUS,
    GOOGLE_CACHE,
    GOOGLE_ENABLED,
    LIST_COLORS,
    LOGGER,
    PROJECTS_JSON,
    REMOTE_REFRESH_STATE,
    SOURCE_SYNC_STATUS,
    STATE_LOCK,
    SYNC_ERRORS,
    TEST_MODE,
    WECHAT_DIR,
    effective_time_zone,
    get_gcalendar_bin,
    get_gdrive_bin,
    google_available,
    google_sync_config_error,
    google_tasks_available,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    _compute_event_time_fields,
    drive_card_sync_enabled,
    fetch_missing_bound_sources,
    get_cached_google_data,
    retry_pending_card_sources,
    run_drive_card_sync,
)
from google_card_sync import NOTE_FIELDS
from llm_service import effective_model_label
from dispatch_adapters import get_adapters_snapshot
from workbench_mcp import mcp_client_config
from storage import (
    get_categories,
    load_all_attachments,
    load_json,
    load_local_skills,
    parse_structured_notes,
    prune_deleted_projects,
    read_latest_matching,
)
from action_graph import read_card_graph, update_card_blockers
from agent_catalog import assistant_to_agent_map, catalog_for_client
from onboarding import google_containers, settings as onboarding_settings
from google_oauth import linked as google_oauth_linked
import google_health
import onboarding
from import_sources import import_source_key, load_import_source_progress
from store import Store
from local_schedules import (
    _apply_remote_schedule,
    _write_project_state,
    inject_local_schedules,
    load_local_schedules,
    load_schedule_requests,
    save_local_schedules,
    schedule_source_fields,
    schedule_write_request,
)
from manual_sync import _manual_sync_timestamp, sync_bound_local_schedules
from remote_refresh import run_remote_refresh, sync_channel_status
from schedule_sources import (
    _reconcile_calendar_binding_deletions,
    project_confirmed_notes,
    project_source_categories,
)
from wechat_archive import wechat_collection_start
import workbench_runtime


_OVERVIEW_ADAPTERS = None


def overview_adapters():
    global _OVERVIEW_ADAPTERS
    if _OVERVIEW_ADAPTERS is None or workbench_runtime.clock().monotonic() - _OVERVIEW_ADAPTERS[0] >= 120:
        _OVERVIEW_ADAPTERS = (workbench_runtime.clock().monotonic(), get_adapters_snapshot())
    return _OVERVIEW_ADAPTERS[1]


def start_google_source_sync():
    if TEST_MODE:
        return

    def run():
        if uses_google_oauth() and (get_gcalendar_bin() or google_tasks_available()):
            try:
                retry_pending_card_sources()
                build_overview(force_refresh=True, persist_reconciliation=True)
                sync_bound_local_schedules()
            except (OSError, ValueError, KeyError):
                LOGGER.exception("Google Calendar/Tasks reconciliation failed")
        if drive_card_sync_enabled() and uses_google_oauth() and get_gdrive_bin():
            run_drive_card_sync()

    workbench_runtime.every("google-source-sync", 120, run)


def _google_updated_ts(value: Any) -> float:
    if not isinstance(value, str) or not value.strip():
        return 0.0
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def refresh_local_schedule_mirrors(typed_remote, deleted_tasks, deleted_events, projects):
    schedules = load_local_schedules()
    changed = False
    card_changed = False
    for row in schedules:
        mapping = row.get("remote") or {}
        if row.get("pending_delete") or (row.get("pending_push") and mapping.get("fields")):
            continue
        kind, container, item = row.get("kind"), mapping.get("container_id"), mapping.get("item_id")
        remote = typed_remote.get((kind, container, item))
        if remote and mapping.get("synced_at") and (not row.get("remote_primary") or not mapping.get("fields")):
            synced = _manual_sync_timestamp(mapping["synced_at"])
            newer_local = row.get("pending_push") or _manual_sync_timestamp(row.get("updated_at")) > synced
            if newer_local:
                mirror = dict(row)
                _apply_remote_schedule(mirror, remote)
                mapping["fields"] = schedule_source_fields(mirror, schedule_write_request(mirror, container, mapping.get("container_name", "")))
                row["pending_push"] = True
                row.pop("remote_conflict", None)
                if _manual_sync_timestamp(remote.get("updated")) > synced:
                    row["remote_conflict"] = {"fields": {"binding": {"google": mapping["fields"],
                        "workbench": schedule_source_fields(row, schedule_write_request(row, container, mapping.get("container_name", "")))}}}
            row["remote_primary"] = True
            changed = True
        if row.get("remote_primary") and remote:
            for card in projects:
                source = card.get("linked_source") or {}
                if not (source.get("local") and source.get("kind") == kind and source.get("item_id") == row["id"]):
                    continue
                source.update(local=False, item_id=item, container_id=container,
                              source_name=remote.get("cal_name") or remote.get("list_title") or "",
                              last_remote_notes=remote.get("description") or remote.get("notes") or "",
                              last_synced_at=_google_updated_ts(remote.get("updated")))
                card_changed = True
        if row.get("pending_push"):
            continue
        if not row.get("remote_primary"):
            continue
        if remote:
            before = dict(row)
            before_fields = mapping.get("fields")
            _apply_remote_schedule(row, remote)
            mapping["fields"] = schedule_source_fields(row, schedule_write_request(row, container, mapping.get("container_name", "")))
            changed = row != before or mapping["fields"] != before_fields or changed
        elif (container, item) in (deleted_tasks if kind == "task" else deleted_events) and not row.get("remote_deleted"):
            row["remote_deleted"] = True
            changed = True
    if changed:
        save_local_schedules(schedules)
    return card_changed


def build_overview(force_refresh: bool = False, local_only: bool = False, *,
                   persist_reconciliation: bool = False) -> Dict[str, Any]:
    warnings: List[str] = [google_sync_config_error()] if google_sync_config_error() else []
    has_google = google_available()
    if TEST_MODE:
        events: List[Dict[str, Any]] = []
        tasks_data: Dict[str, Any] = {"items": [], "lists": []}
        google_ts = 0.0
    elif persist_reconciliation and force_refresh:
        # Refreshes Calendar/Tasks only. Drive is never pulled automatically; it
        # changes only through an explicitly confirmed manual sync.
        warnings.extend(w for w in run_remote_refresh(include_drive=False, force=True) if w not in warnings)
        fetch_missing_bound_sources([
            dict(row["remote"], kind=row["kind"]) for row in load_local_schedules()
            if row.get("remote") and not row.get("remote_deleted")
        ])
        events, tasks_data, _, google_ts = get_cached_google_data()
    else:
        events, tasks_data, g_warnings, google_ts = get_cached_google_data()
        warnings.extend(g_warnings)

        # Remote reads happen only through explicit sync actions.

    # Google data is shown only when the corresponding service switch is on.
    if not get_gcalendar_bin():
        events = []
    if not google_tasks_available():
        tasks_data = {"items": [], "counts": {}}
    if not has_google:
        warnings, google_ts = [], 0.0
    for event in events:
        if event.get("raw_start"):
            event["date"], event["time_label"], event["sort_ts"] = _compute_event_time_fields(event["raw_start"])

    store = Store()
    proj_doc = None
    with STATE_LOCK if persist_reconciliation else nullcontext():
        inject_local_schedules(events, tasks_data)
        ev_map = {e["id"]: e for e in events if e.get("id") and not e.get("local")}
        task_map = {t["id"]: t for t in tasks_data.get("items", []) if t.get("id") and not t.get("local")}
        typed_remote = {
            (kind, row.get(container), row.get("id")): row
            for kind, container, items in (("event", "cal_id", events),
                                           ("task", "list_id", tasks_data.get("items", [])))
            for row in items if row.get("id") and not row.get("local")
        }
        for record in load_schedule_requests().values():
            if "import_category" not in record:
                continue
            remote = (ev_map if record.get("kind") == "event" else task_map).get(record.get("item_id"))
            if remote:
                remote["category"] = record["import_category"]
                remote["imported"] = True
                due_at = str(record.get("due_at") or "")
                if record.get("kind") == "task" and len(due_at) >= 16 and due_at[:10] == str(remote.get("due_date") or "")[:10]:
                    remote["raw_start"] = due_at
        if persist_reconciliation:
            proj_doc = load_json(PROJECTS_JSON)
            categories = get_categories(proj_doc)
            projects = proj_doc.get("projects", [])
            projects_updated_at = proj_doc.get("updated_at")
            deleted_projects = proj_doc.get("deleted_projects")
        else:
            categories = store.list_categories()
            projects = store.list_card_contexts()
            board_meta = store.get_board_meta()
            projects_updated_at = board_meta["updated_at"]
            deleted_projects = board_meta["deleted_projects"]

        with CACHE_LOCK:
            calendar_fetch_status = dict(GOOGLE_CACHE.get("calendar_fetch_status") or {})
            deleted_tasks = {tuple(row) for row in (GOOGLE_CACHE.get("deleted_tasks") or [])}
            deleted_bound_events = {tuple(row) for row in (GOOGLE_CACHE.get("deleted_bound_events") or [])}
        dirty = (persist_reconciliation and not TEST_MODE and uses_google_oauth()
                 and refresh_local_schedule_mirrors(typed_remote, deleted_tasks, deleted_bound_events, projects))
        if not TEST_MODE and (
            not has_google or not get_gcalendar_bin() or google_ts <= 0.0 or workbench_runtime.clock().time() - google_ts >= 180.0
        ):
            calendar_fetch_status = {}
        stamp = workbench_now().strftime("%m-%d %H:%M")

        def _note_once(project: Dict[str, Any], text: str) -> None:
            text = (text or "").strip()
            if not text:
                return
            done = project.setdefault("completed", [])
            if text not in done:
                done.append(text)

        def _resolve_text(local_value: Any, remote_value: Any, *, remote_newer: bool):
            local_text = str(local_value or "").strip()
            remote_text = str(remote_value or "").strip()
            if not remote_text:
                return local_text, ""
            if not local_text or local_text == remote_text:
                return remote_text, ""
            if remote_newer:
                return remote_text, local_text
            return local_text, remote_text

        for p in projects:
            ls = p.get("linked_source")
            if not isinstance(ls, dict) or ls.get("local") or p.get("status") in {"archived", "deprecated"}:
                continue
            kind = ls.get("kind")
            iid = ls.get("item_id")
            container = ls.get("container_id")
            src = typed_remote.get((kind, container, iid))
            if not container:
                src = ev_map.get(iid) if kind == "event" else task_map.get(iid)
            deleted = deleted_tasks if kind == "task" else deleted_bound_events
            if not src and (container, iid) in deleted and not ls.get("source_deleted"):
                ls["source_deleted"] = True
                dirty = True
            if not src:
                continue
            if ls.pop("source_deleted", None):
                dirty = True
            if kind == "event" and uses_google_oauth() and ls.pop("calendar_event_deleted", None):
                ls.pop("calendar_event_deleted_at", None)
                dirty = True
            pending = ls.get("pending_fields") or {}

            remote_due = (src.get("raw_start") or src.get("sort_ts")) if kind == "event" else src.get("due_date")
            remote_notes = (src.get("description") or "") if kind == "event" else (src.get("notes") or "")
            remote_loc = src.get("location", "") if kind == "event" else ""
            remote_src_name = src.get("cal_name", "") if kind == "event" else src.get("list_title", "")
            last_synced = float(ls.get("last_synced_at") or 0.0)
            remote_updated = _google_updated_ts(src.get("updated"))
            remote_newer = remote_updated > last_synced

            remote_summary = str(src.get("summary") or "").strip()
            if (remote_summary and remote_summary != "(无标题)"
                    and not ({"title", "summary"} & pending.keys())
                    and (remote_newer or not last_synced)
                    and remote_summary != p.get("name")):
                p["name"] = remote_summary
                dirty = True

            if kind == "task":
                due_day = str(remote_due or "")[:10]
                if ("due" not in pending and not uses_google_oauth()
                        and due_day != str(p.get("deadline_at") or "")):
                    p["deadline_at"] = due_day
                    dirty = True
            else:
                remote_end = str(src.get("raw_end") or "")
                if "end" not in pending and remote_end and remote_end != str(ls.get("end_at") or ""):
                    ls["end_at"] = remote_end
                    dirty = True

            if (
                remote_due != ls.get("due_at")
                or remote_loc != ls.get("location", "")
                or remote_src_name != ls.get("source_name", "")
            ):
                changes = {"source_name": remote_src_name}
                if not ({"due", "start"} & pending.keys()):
                    changes["due_at"] = remote_due
                if "location" not in pending:
                    changes["location"] = remote_loc
                for field, value in changes.items():
                    if ls.get(field) != value:
                        ls[field] = value
                        dirty = True

            if (kind == "task" and "status" not in pending and src.get("status") == "completed"
                    and not ls.get("reopen_remote_pending")):
                if p.get("status") not in {"done", "archived", "deprecated"}:
                    p["status"] = "done"
                    _note_once(p, f"{stamp} Google Tasks 已完成，自动标记完成")
                    dirty = True
                if not ls.get("remote_completed"):
                    ls["remote_completed"] = True
                    dirty = True
            elif (kind == "task" and "status" not in pending and src.get("status") == "needsAction" and remote_newer
                  and ls.get("remote_completed") and not ls.get("reopen_remote_pending")):
                ls["remote_completed"] = False
                if p.get("status") == "done":
                    p["status"] = "in_progress"
                dirty = True

            if (workbench_runtime.clock().time() - last_synced) < 20.0:
                continue
            if remote_notes != ls.get("last_remote_notes", ""):
                parsed = parse_structured_notes(remote_notes)
                previous = ls.get("last_remote_notes", "")
                if remote_newer and (uses_google_oauth() or re.search(r"(?m)^\s*\[(背景|目标|进展|卡点)\]", previous)):
                    project_confirmed_notes(p, previous, remote_notes)
                    dirty = True
                    continue
                if pending.keys() & NOTE_FIELDS.keys():
                    continue
                new_background, lost_background = _resolve_text(
                    p.get("background"), parsed["background"], remote_newer=remote_newer)
                if lost_background:
                    _note_once(p, f"{stamp} Google 端更新，覆盖前的背景：{lost_background}")
                if new_background != (p.get("background") or ""):
                    p["background"] = new_background
                    dirty = True
                new_goal, lost_goal = _resolve_text(
                    p.get("goal"), parsed["goal"], remote_newer=remote_newer)
                if lost_goal:
                    _note_once(p, f"{stamp} Google 端更新，覆盖前的目标：{lost_goal}")
                if new_goal != (p.get("goal") or ""):
                    p["goal"] = new_goal
                    dirty = True
                comp = p.setdefault("completed", [])
                for item in parsed["progress"]:
                    if item not in comp:
                        comp.append(item)
                        dirty = True
                local_blockers = [str(b).strip() for b in (p.get("blockers") or []) if str(b).strip()]
                remote_blockers = [str(b).strip() for b in (parsed["blockers"] or []) if str(b).strip()]
                if remote_blockers and remote_blockers != local_blockers:
                    if not local_blockers or remote_newer:
                        overwritten = "；".join(local_blockers)
                        if overwritten:
                            _note_once(p, f"{stamp} Google 端更新，覆盖前的卡点：{overwritten}")
                        update_card_blockers(p, remote_blockers)
                        dirty = True
                    else:
                        _note_once(p, f"{stamp} Google 端卡点已保留在 Google：{'；'.join(remote_blockers)}")
                if parsed.get("local_file_path") and not p.get("local_file_path"):
                    p["local_file_path"] = parsed["local_file_path"]
                    if not p.get("workspace_dir") and Path(parsed["local_file_path"]).is_dir():
                        p["workspace_dir"] = parsed["local_file_path"]
                    dirty = True
                ls["last_remote_notes"] = remote_notes
                dirty = True

        if not uses_google_oauth() and _reconcile_calendar_binding_deletions(
            projects, events, calendar_fetch_status, now=workbench_now()
        ):
            dirty = True

        if dirty and persist_reconciliation and proj_doc is not None:
            proj_doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            _write_project_state(proj_doc)
            projects_updated_at = proj_doc.get("updated_at")

    # Local project changes remain local until an explicit sync is confirmed.

    bound_map: Dict[tuple, str] = {}
    for p in projects:
        if p.get("status") in {"archived", "deprecated"}:
            continue
        ls = p.get("linked_source")
        if isinstance(ls, dict) and ls.get("kind") and ls.get("item_id"):
            bound_map[(ls["kind"], ls.get("container_id") if not ls.get("local") else None,
                       ls["item_id"], bool(ls.get("local")))] = p["id"]

    for e in events:
        local = bool(e.get("local"))
        e["bound_project_id"] = bound_map.get(("event", e.get("cal_id") if not local else None, e.get("id", ""), local))
    for t in tasks_data.get("items", []):
        local = bool(t.get("local"))
        t["bound_project_id"] = bound_map.get(("task", t.get("list_id") if not local else None, t.get("id", ""), local))
    preferences = onboarding_settings()
    project_source_categories(events, tasks_data.get("items", []), projects, categories,
                              preferences["google_source_category_map"])
    source_progress = {}
    for entry in load_import_source_progress().values():
        if not entry.get("sync_state") or entry.get("locally_applied") and entry.get("sync_state") != "synced":
            source_progress.setdefault(entry["source_id"], []).append(entry["line"])
    for kind, items in (("event", events), ("task", tasks_data.get("items", []))):
        for item in items:
            key = import_source_key(kind, item.get("id"), item.get("cal_id") or item.get("list_id"), item.get("local"))
            if key in source_progress and not item.get("bound_project_id"):
                item["import_progress"] = source_progress[key]

    tasks_fetch_ok = google_tasks_available() and (google_ts > 0.0) and (not any("Google Tasks" in w for w in warnings))
    out_projects: List[Dict[str, Any]] = []
    for p in projects:
        p_copy = dict(p)
        p_copy["action_graph"] = read_card_graph(p_copy)
        ls = p_copy.get("linked_source")
        if (
            tasks_fetch_ok
            and p_copy.get("status") not in {"done", "archived", "deprecated"}
            and isinstance(ls, dict)
            and not ls.get("local")
            and ls.get("kind") == "task"
            and ls.get("item_id")
            and ("task", ls.get("container_id"), ls["item_id"]) not in typed_remote
        ):
            p_copy["remote_missing"] = True
        out_projects.append(p_copy)

    with CACHE_LOCK:
        for msg in SYNC_ERRORS.values():
            if msg and msg not in warnings:
                warnings.append(msg)

    assistant_map = assistant_to_agent_map()
    assistant_agents = list(dict.fromkeys(
        assistant_map[key] for key in (preferences.get("tools") or []) if key in assistant_map))
    human_brief = read_latest_matching(BRIEFS_DIR, "*_human.md")
    today = workbench_now().date().isoformat()
    if human_brief and not human_brief["filename"].startswith(today):
        human_brief = None
    collection_start = wechat_collection_start()
    att_raw = read_latest_matching(WECHAT_DIR, "*_attachments.md")
    attachments = load_all_attachments()

    return {
        "updated_at": workbench_now().strftime("%Y-%m-%d %H:%M:%S"),
        "projects_updated_at": projects_updated_at,
        "deleted_project_ids": list(prune_deleted_projects(deleted_projects)),
        "reconciliation_pending": dirty and not persist_reconciliation,
        "categories": categories,
        "proposal_containers": {"event": list(LIST_COLORS), "task": list(LIST_COLORS)},
        "candidate_count": sum(row["state"] == "pending" for row in store.list_candidates()),
        "projects": out_projects,
        "assistant_agents": assistant_agents,
        "calendar_events": events,
        "google_containers": google_containers(preferences, cached_only=local_only or not persist_reconciliation),
        "google_source_category_map": preferences["google_source_category_map"],
        "skip_delete_remote_confirm": preferences["skip_delete_remote_confirm"],
        "drive_upload_attachments": preferences["drive_upload_attachments"],
        "drive_attachment_max_mb": preferences["drive_attachment_max_mb"],
        "tasks": tasks_data,
        "human_brief": human_brief,
        "brief_generation": (preferences.get("brief_generation") if human_brief
                             and human_brief["filename"] == f"{preferences.get('brief_last_success_date')}_human.md"
                             else None),
        "messages_mode": "auto" if (
            preferences.get("wechat")
            and preferences.get("frequency") != "manual"
        ) else "manual",
        "wechat_has_collected": bool(collection_start),
        "wechat_last_collected_at": collection_start,
        "wechat_last_schedule": preferences.get("wechat_last_schedule"),
        "wechat_filters": onboarding.wechat_filter_config(),
        "attachments_file": att_raw["filename"] if att_raw else None,
        "attachments": attachments,
        "skills": load_local_skills(),
        "agents": ALLOWED_AGENTS,
        "agent_catalog": catalog_for_client(),
        "model_configured": bool(effective_model_label()),
        # 运行时兼容矩阵：可用 / 不可用 / 无法确认 / 未接入，UI 与验收报告共用。
        "dispatch_adapters": overview_adapters(),
        "mcp_config": mcp_client_config(),
        "drive_sync": sync_channel_status(bool(get_gdrive_bin()),
                                          DRIVE_SYNC_STATUS, enabled=DRIVE_ENABLED),
        "test_mode": TEST_MODE,
        "google_connected": has_google,
        # 分服务连接能力：前端据此决定是否显示 Google 来源标签与「双向同步」，
        # 避免离线/未连接时用卡片上的旧关联元数据冒充已连接。
        "google_capabilities": {
            "enabled": GOOGLE_ENABLED,
            "state": "enabled" if GOOGLE_ENABLED else "disabled_by_user",
            "available": bool(GOOGLE_ENABLED and google_oauth_linked()),
            "linked": google_oauth_linked(),
            "calendar": bool(get_gcalendar_bin()),
            "tasks": google_tasks_available(),
            "drive": bool(get_gdrive_bin()),
        },
        "time_zone": getattr(effective_time_zone(), "key", None),
        "sync_meta": {
            "google_synced_at": google_ts,
            "google_stale": has_google and ((workbench_runtime.clock().time() - google_ts) >= 180.0),
            "remote_refreshing": has_google and not TEST_MODE and bool(REMOTE_REFRESH_STATE.get("refreshing")),
            "has_remote_cache": bool(google_ts > 0.0),
            "revision": int(REMOTE_REFRESH_STATE.get("revision") or 0),
            "source_sync": sync_channel_status(bool(get_gcalendar_bin() or google_tasks_available()),
                                                SOURCE_SYNC_STATUS, enabled=GOOGLE_ENABLED),
        },
        "google_health": google_health.snapshot(),
        "warnings": warnings,
    }
