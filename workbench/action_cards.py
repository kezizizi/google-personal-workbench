"""行动卡片的新建、更新、删除与取消上版（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from config import (
    PROJECTS_JSON,
    STATE_LOCK,
    TEST_MODE,
    get_gdrive_bin,
    owner_name,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    patch_google_cache_item_update,
    patch_google_cache_task_complete,
    sync_source_back_async,
)
from google_card_sync import stage_card_source_write
from storage import (
    format_structured_notes,
    get_categories,
    load_json,
    map_source_to_category,
    parse_structured_notes,
    record_project_deletion,
)
from action_graph import apply_card_graph_edit, create_card_graph, initialize_card_graph
from google_oauth import linked as google_oauth_linked
from import_sources import import_source_key, load_import_source_progress
from local_schedules import (
    _normalize_iso_datetime,
    _write_project_state,
    detach_legacy_schedule,
    load_local_schedules,
    normalize_local_schedule,
    schedule_notes,
    write_schedule_and_projects,
)
from schedule_sources import _mark_calendar_binding_deleted, delete_google_source, remove_cached_google_source
import workbench_runtime


def _upsert_project(body: Dict[str, Any], *, local_only: bool = False) -> tuple[int, Dict[str, Any]]:
    action = body.get("action", "update")
    if action == "create":
        pid = body["id"] if "id" in body else f"TASK-{uuid.uuid4().hex[:10]}"
        if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid):
            return (400, {"error": "Invalid project id."})
    else:
        pid = (body.get("id") or "").strip()
    actor = (body.get("actor") or "user").strip().lower()
    coerced_to_verify = False
    sync_source_target: Optional[Dict[str, Any]] = None
    sync_due_pending = False
    sync_time_pending = False
    sync_location_pending = False
    saved_project_copy: Optional[Dict[str, Any]] = None
    deleted_id: Optional[str] = None
    deleted_remote = None
    local_items = previous_local_items = None
    updated_at = ""
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        categories = get_categories(doc)
        doc["categories"] = categories
        projects = doc.setdefault("projects", [])

        if action == "create_from_source":
            if local_only:
                return (403, {"error": "请由用户在界面上执行上板"})
            kind = (body.get("kind") or "").strip()
            item_id = (body.get("item_id") or "").strip()
            container_id = (body.get("container_id") or "").strip()
            source_name = (body.get("source_name") or "").strip()
            summary = (body.get("summary") or "").strip()
            is_local = body.get("local") is True or container_id == "local"
            if kind not in {"event", "task"} or not item_id or not summary:
                return (400, {"error": "日程资料不完整"})

            existing = next(
                (
                    p for p in projects
                    if p.get("status") not in {"archived", "deprecated"}
                    and isinstance(p.get("linked_source"), dict)
                    and p["linked_source"].get("kind") == kind
                    and p["linked_source"].get("item_id") == item_id
                    and bool(p["linked_source"].get("local")) == is_local
                ),
                None,
            )
            if existing:
                return (200, {
                    "ok": True,
                    "id": existing["id"],
                    "already_exists": True,
                    "project": json.loads(json.dumps(existing, ensure_ascii=False)),
                })

            raw_notes = (body.get("notes") or "").strip()
            parsed = parse_structured_notes(raw_notes)
            pid = f"CARD-{uuid.uuid4().hex[:10]}"
            due_at = (body.get("due_at") or "").strip() or None
            end_at = (body.get("end_at") or "").strip() or None
            location = (body.get("location") or "").strip()
            local = None
            if is_local:
                local = next((item for item in load_local_schedules()
                              if item.get("id") == item_id and item.get("kind") == kind
                              and item.get("status") not in {"done", "archived", "deprecated"}), None)
                if local is None:
                    return (404, {"error": "本地日程已不可用"})
                body = local
                raw_notes = schedule_notes(local)
                parsed = parse_structured_notes(raw_notes)
                summary = local["name"]
                container_id, source_name = "local", "本地日程"
                due_at = local.get("start_at") or local.get("deadline_at")
                end_at = local.get("end_at")
                location = local.get("location") or ""
            lp_val = (body.get("workspace_dir") or body.get("local_file_path") or parsed.get("local_file_path") or "").strip()
            new_item = {
                "id": pid,
                "category": (body.get("category") or "").strip() or map_source_to_category(
                    source_name, categories, container_id=container_id, kind=kind),
                "name": summary,
                "status": (body.get("status") or "in_progress"),
                "background": str(body.get("background") or parsed["background"]),
                "goal": str(body.get("goal") or parsed["goal"]),
                "completed": parsed["progress"],
                "next_actions": [str(body.get("goal") or parsed["goal"])] if body.get("goal") or parsed["goal"] else [],
                "blockers": parsed["blockers"],
                "workspace_dir": (body.get("workspace_dir")
                                  or (lp_val if not TEST_MODE and lp_val and Path(lp_val).is_dir() else "")).strip(),
                "local_file_path": lp_val,
                "linked_source": {
                    "kind": kind,
                    "item_id": item_id,
                    "container_id": container_id,
                    "source_name": source_name,
                    "due_at": due_at,
                    "end_at": end_at,
                    "location": location,
                    "local": is_local,
                    "last_remote_notes": raw_notes,
                },
                "attachments": [],
                "owners": [owner_name(), "Antigravity"],
                "provenance": "本地日程" if is_local else f"{'Google 日历' if kind == 'event' else 'Google Tasks'}·{source_name}",
            }
            source_key = import_source_key(kind, item_id, container_id, is_local)
            for operation, entry in load_import_source_progress().items():
                if entry["source_id"] == source_key and (
                        entry.get("sync_state") != "remote_unknown" or entry.get("locally_applied")):
                    completed = new_item["completed"]
                    if entry["line"] not in completed:
                        completed.append(entry["line"])
                    new_item.setdefault("import_progress", {})[operation] = {
                        "index": completed.index(entry["line"]), "line": entry["line"],
                    }
            if kind == "task" and local is not None:
                new_item["deadline_at"] = due_at
                new_item["linked_source"]["deadline_at"] = due_at
            initialize_card_graph(new_item)
            projects.insert(0, new_item)
            saved_project_copy = json.loads(json.dumps(new_item, ensure_ascii=False))
        elif action == "create":
            existing = next((project for project in projects if project.get("id") == pid), None)
            if existing:
                return (200, {"ok": True, "id": pid, "project": existing})
            if isinstance(doc.get("deleted_projects"), dict):
                doc["deleted_projects"].pop(pid, None)
            ws_dir = str(body.get("workspace_dir") or "").strip()
            lp_val = str(body.get("local_file_path") or ws_dir).strip()
            new_item = {
                "id": pid,
                "category": body.get("category") or "workbench",
                "name": (body.get("name") or "未命名事务").strip(),
                "status": body.get("status") or "in_progress",
                "background": (body.get("background") or "").strip(),
                "goal": (body.get("goal") or "").strip(),
                "completed": [str(x).strip() for x in body.get("completed", []) if str(x).strip()],
                "next_actions": [str(x).strip() for x in body.get("next_actions", []) if str(x).strip()],
                "blockers": [str(x).strip() for x in body.get("blockers", []) if str(x).strip()],
                "workspace_dir": ws_dir,
                "local_file_path": lp_val,
                "linked_source": None,
                "attachments": [str(x).strip() for x in body.get("attachments", []) if str(x).strip()],
                "owners": body.get("owners") or [owner_name(), "Antigravity"],
                "provenance": body.get("provenance") or "Web 工作台新建",
                "deadline_at": str(body.get("deadline_at") or "")[:10],
            }
            if body.get("local_schedule") is True:
                date = new_item["deadline_at"]
                start = str(body.get("start_at") or date)
                end = str(body.get("end_at") or "")
                try:
                    dt.date.fromisoformat(date)
                    if start != date:
                        dt.datetime.fromisoformat(start)
                        if len(start) != 16 or not start.startswith(date + "T"):
                            raise ValueError("Invalid start time.")
                    if end:
                        dt.datetime.fromisoformat(end)
                        if len(end) != 16 or not end.startswith(date + "T"):
                            raise ValueError("Invalid end time.")
                except ValueError:
                    return (400, {"error": "日期与时间"})
                new_item["local_schedule"] = {
                    "kind": str(body.get("schedule_kind") or "event")[:20],
                    "start_at": start, "end_at": end, "location": ""}
                previous_local_items = load_local_schedules()
                local_items = [dict(item) for item in previous_local_items]
                if not detach_legacy_schedule(new_item, local_items):
                    local_items = None
            create_card_graph(new_item, body)
            projects.insert(0, new_item)
            saved_project_copy = json.loads(json.dumps(new_item, ensure_ascii=False))
        else:
            target = next((p for p in projects if p.get("id") == pid), None)
            if not target:
                if action == "delete":
                    record_project_deletion(doc, pid)
                    doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
                    _write_project_state(doc)
                    return (200, {"ok": True, "id": pid, "deleted_id": pid})
                return (404, {"error": f"Project not found: {pid}"})
            before = json.loads(json.dumps(target))
            previous_status = target.get("status")
            if action in {"dismiss_proposed", "delete", "unlink_source"}:
                if action == "delete":
                    source = target.get("linked_source") or {}
                    kind, item_id, container_id = (source.get(key) for key in ("kind", "item_id", "container_id"))
                    remote_bound = (
                        not local_only
                        and not (body.get("force_local_only") is True and body.get("delete_google_source") is not True)
                        and isinstance(source, dict) and not source.get("local")
                        and not source.get("calendar_event_deleted")
                        and kind in {"event", "task"} and item_id and container_id
                    )
                    if remote_bound:
                        if body.get("delete_google_source") is True and body.get("google_source") \
                                and body.get("google_source") != [kind, item_id, container_id]:
                            return (409, {"error": "卡片关联的 Google 来源已变化，请刷新后重试。"})
                        if kind == "task" and any(
                            project.get("id") != pid and
                            all((project.get("linked_source") or {}).get(key) == source[key]
                                for key in ("kind", "item_id", "container_id"))
                            for project in projects
                        ):
                            return (409, {"error": "该待办仍关联其他卡片，请先解除关联。"})
                        status_code, error = delete_google_source(kind, item_id, container_id)
                        if error and body.get("force_local_only") is not True:
                            return (502, {"error": error, "remote_delete_failed": True})
                        if not error:
                            if kind == "event":
                                _mark_calendar_binding_deleted(projects, item_id, container_id)
                            deleted_remote = kind, item_id, container_id
                projects[:] = [p for p in projects if p.get("id") != pid]
                deleted_id = pid
                if not target.get("local_card_only"):
                    record_project_deletion(doc, pid)
            else:
                if "name" in body and body["name"]:
                    target["name"] = body["name"].strip()
                if "status" in body and body["status"]:
                    req_status = str(body["status"]).strip()
                    if actor == "agent" and req_status in {"done", "archived"}:
                        req_status = "needs_verification"
                        coerced_to_verify = True
                    target["status"] = req_status
                    req_source = target.get("linked_source")
                    if (
                        isinstance(req_source, dict) and not req_source.get("local")
                        and req_source.get("kind") == "task"
                        and previous_status in {"done", "archived"}
                        and req_status not in {"done", "archived", "deprecated"}
                    ):
                        req_source["remote_completed"] = False
                        req_source["reopen_remote_pending"] = True
                if "category" in body and body["category"]:
                    target["category"] = body["category"]
                if "background" in body and body["background"] is not None:
                    target["background"] = str(body["background"]).strip()
                if "goal" in body and body["goal"] is not None:
                    target["goal"] = str(body["goal"]).strip()
                if "workspace_dir" in body and body["workspace_dir"] is not None:
                    ws_val = str(body["workspace_dir"]).strip()
                    target["workspace_dir"] = ws_val
                    if "local_file_path" not in body:
                        target["local_file_path"] = ws_val
                if "local_file_path" in body and body["local_file_path"] is not None:
                    target["local_file_path"] = str(body["local_file_path"]).strip()
                if "completed" in body and isinstance(body["completed"], list):
                    target["completed"] = [str(x).strip() for x in body["completed"] if str(x).strip()]
                try:
                    apply_card_graph_edit(target, body, strict=actor == "agent")
                except ValueError as exc:
                    return (400, {"error": str(exc)})
                if "attachments" in body and isinstance(body["attachments"], list):
                    target["attachments"] = [str(x).strip() for x in body["attachments"] if str(x).strip()]
                if "add_progress" in body and body.get("add_progress"):
                    stamp = workbench_now().strftime("%m-%d %H:%M")
                    target.setdefault("completed", []).append(f"{stamp} {body['add_progress'].strip()}")
                    if actor == "agent" and body.get("verify_progress") is True and target.get("status") not in {"done", "archived"}:
                        target["status"] = "needs_verification"
                if "deadline_at" in body:
                    target["deadline_at"] = str(body.get("deadline_at") or "").strip()[:10]
                if isinstance(target.get("linked_source"), dict) and (
                    not local_only or target["linked_source"].get("local")
                ):
                    ls = target["linked_source"]
                    if ls.get("kind") == "task":
                        if "due_at" in body:
                            ls["due_at"] = str(body.get("due_at") or "").strip()[:10]
                            sync_due_pending = True
                        if "deadline_at" in body:
                            ls["deadline_at"] = target.get("deadline_at", "")
                    elif ls.get("kind") == "event":
                        if "start_at" in body or "due_at" in body:
                            raw_s = str(body.get("start_at") if "start_at" in body else body.get("due_at") or "").strip()
                            norm_s = _normalize_iso_datetime(raw_s)
                            if norm_s:
                                ls["due_at"] = norm_s
                                sync_time_pending = True
                        if "end_at" in body:
                            raw_e = str(body.get("end_at") or "").strip()
                            norm_e = _normalize_iso_datetime(raw_e)
                            if norm_e:
                                ls["end_at"] = norm_e
                                sync_time_pending = True
                        if "location" in body and body["location"] is not None:
                            new_loc = str(body["location"]).strip()
                            if new_loc != ls.get("location", ""):
                                ls["location"] = new_loc
                                sync_location_pending = True
                    if not ls.get("local") and (uses_google_oauth() or google_oauth_linked()):
                        if stage_card_source_write(target, before, task_date=sync_due_pending,
                                                   event_time=sync_time_pending, event_location=sync_location_pending):
                            sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                    else:
                        eff_lp = (target.get("workspace_dir") or target.get("local_file_path") or "").strip()
                        ls["last_remote_notes"] = format_structured_notes(
                            target.get("background", ""),
                            target.get("goal", ""),
                            target.get("completed") or [],
                            target.get("blockers") or [],
                            local_file_path=eff_lp,
                            always_include_local_path=bool(eff_lp or "local_file_path" in target or "workspace_dir" in target),
                        )
                        ls["last_synced_at"] = workbench_runtime.clock().time()
                        complete_pending = (
                            ls.get("kind") == "task"
                            and target.get("status") in {"done", "archived"}
                            and not ls.get("remote_completed")
                        )
                        if complete_pending:
                            ls["remote_completed"] = True
                            ls["reopen_remote_pending"] = False
                        sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                        if complete_pending:
                            sync_source_target["linked_source"]["complete_remote_pending"] = True
                        if sync_due_pending:
                            sync_source_target["linked_source"]["sync_due_pending"] = True
                        if sync_time_pending:
                            sync_source_target["linked_source"]["sync_time_pending"] = True
                        if sync_location_pending:
                            sync_source_target["linked_source"]["sync_location_pending"] = True
                    if ls.get("local"):
                        sync_source_target = None
                        local_items = load_local_schedules()
                        local = next((item for item in local_items
                                      if item.get("id") == ls.get("item_id")
                                      and item.get("kind") == ls.get("kind")), None)
                        if local is None:
                            local_items = None
                        else:
                            previous_local_items = [dict(item) for item in local_items]
                            for key in ("name", "category", "background", "goal", "status"):
                                if key in body:
                                    local[key] = target.get(key, "")
                            if "background" in body or "goal" in body:
                                local.pop("notes", None)
                            if ls["kind"] == "task":
                                if "due_at" in body or ("deadline_at" in body and body["deadline_at"]):
                                    local["start_at"] = body.get("due_at") or body.get("deadline_at") or ""
                                if local.get("status") in {"done", "archived"}:
                                    local.setdefault("completed_at", workbench_now().isoformat(timespec="seconds"))
                                elif "status" in body:
                                    local.pop("completed_at", None)
                                    ls["remote_completed"] = False
                            else:
                                for field in ("start_at", "end_at", "location"):
                                    if field in body:
                                        local[field] = body[field]
                            try:
                                normalize_local_schedule(local)
                            except ValueError:
                                return (400, {"error": "请检查日程起止时间或截止日期"})
                            local["updated_at"] = workbench_now().isoformat(timespec="seconds")
                            ls.update(due_at=local["due_at"], end_at=local["end_at"],
                                      location=local.get("location", ""))
                            if isinstance(target.get("local_schedule"), dict):
                                target["local_schedule"].update(
                                    start_at=local["start_at"], end_at=local["end_at"], location=ls["location"])
                            if ls["kind"] == "task":
                                target["deadline_at"] = ls["deadline_at"] = local["deadline_at"]
                saved_project_copy = json.loads(json.dumps(target, ensure_ascii=False))

        updated_at = workbench_now().isoformat(timespec="seconds")
        doc["updated_at"] = updated_at
        if local_items is not None:
            write_schedule_and_projects(local_items, previous_local_items, doc)
        else:
            _write_project_state(doc)

    if deleted_remote:
        remove_cached_google_source(*deleted_remote)
    # Save attachments locally; Drive upload is an explicit sync action.
    if not local_only and not TEST_MODE and not uses_google_oauth() and isinstance(saved_project_copy, dict):
        ls_saved = saved_project_copy.get("linked_source")
        if isinstance(ls_saved, dict) and ls_saved.get("item_id") and not ls_saved.get("local"):
            if ls_saved.get("kind") == "task" and saved_project_copy.get("status") in {"done", "archived"}:
                patch_google_cache_task_complete(ls_saved["item_id"])
            else:
                patch_google_cache_item_update(
                    ls_saved.get("kind", ""),
                    ls_saved["item_id"],
                    title=saved_project_copy.get("name"),
                    notes=ls_saved.get("last_remote_notes"),
                    due_at=ls_saved.get("due_at") if sync_due_pending else None,
                    start_at=ls_saved.get("due_at") if sync_time_pending else None,
                    end_at=ls_saved.get("end_at") if sync_time_pending else None,
                    location=ls_saved.get("location") if sync_location_pending else None,
                )
    source_queued = bool(sync_source_target and sync_source_back_async(sync_source_target))
    resp_payload: Dict[str, Any] = {
        "ok": True,
        "id": pid,
        "projects_updated_at": updated_at,
        "drive_sync": "syncing" if get_gdrive_bin() else "disabled",
        "source_sync": "syncing" if source_queued else "idle",
    }
    if saved_project_copy is not None:
        resp_payload["project"] = saved_project_copy
    if deleted_id is not None:
        resp_payload["deleted_id"] = deleted_id
    if coerced_to_verify:
        resp_payload["coerced_to_needs_verification"] = True
        resp_payload["notice"] = "已设为待核验，请由用户确认完成"
    return (200, resp_payload)
