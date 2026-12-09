"""行动卡片的新建、更新、删除与取消上版（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from config import (
    TEST_MODE,
    owner_name,
    workbench_now,
)
from storage import (
    parse_structured_notes,
)
from action_graph import apply_card_graph_edit, create_card_graph, initialize_card_graph
from import_sources import import_source_key
from local_schedules import (
    detach_legacy_schedule,
    normalize_local_schedule,
    schedule_notes,
)
from store import Actor, Store, default_store


def _upsert_project(body: Dict[str, Any], *, local_only: bool = False) -> tuple[int, Dict[str, Any]]:
    action = body.get("action", "update")
    if action == "create":
        pid = body["id"] if "id" in body else f"TASK-{uuid.uuid4().hex[:10]}"
        if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid):
            return (400, {"error": "Invalid project id."})
    else:
        pid = (body.get("id") or "").strip()
    if action not in {"create", "create_from_source", "update", "delete", "dismiss_proposed"}:
        return (400, {"error": "不支持此卡片操作"})
    actor = (body.get("actor") or "user").strip().lower()
    coerced_to_verify = False
    deleted_id: Optional[str] = None
    if actor == "agent":
        writer = Actor(kind="assistant", name="内置助手" if local_only else "未标识助手",
                       source="assistant" if local_only else "projects/upsert")
    else:
        writer = Actor(source="projects/upsert")
    with default_store().edit_card_workspace(writer) as edit:
        projects = edit.cards

        if action == "create_from_source":
            if local_only:
                return (403, {"error": "请由用户在界面上执行上板"})
            kind = (body.get("kind") or "").strip()
            item_id = (body.get("item_id") or "").strip()
            container_id = (body.get("container_id") or "").strip()
            summary = (body.get("summary") or "").strip()
            is_local = body.get("local") is True or container_id == "local"
            if not is_local or kind not in {"event", "task"} or not item_id or not summary:
                return (400, {"error": "日程资料不完整"})

            existing = next(
                (
                    p for p in projects
                    if p.get("status") not in {"archived", "deprecated"}
                    and isinstance(p.get("linked_source"), dict)
                    and p["linked_source"].get("kind") == kind
                    and p["linked_source"].get("item_id") == item_id
                    and p["linked_source"].get("local")
                ),
                None,
            )
            if existing:
                return (200, {
                    "ok": True,
                    "id": existing["id"],
                    "already_exists": True,
                    "project": Store.card_workspace_view(existing),
                })

            local = next((item for item in edit.calendar_entries()
                          if item.get("id") == item_id and item.get("kind") == kind
                          and item.get("status") not in {"done", "archived", "deprecated"}), None)
            if local is None:
                return (404, {"error": "本地日程已不可用"})
            body = local
            parsed = parse_structured_notes(schedule_notes(local))
            pid = f"CARD-{uuid.uuid4().hex[:10]}"
            due_at = local.get("start_at") or local.get("deadline_at")
            lp_val = (body.get("workspace_dir") or body.get("local_file_path") or parsed.get("local_file_path") or "").strip()
            new_item = {
                "id": pid,
                "category": (body.get("category") or "").strip() or "workbench",
                "name": local["name"],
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
                    "container_id": "local",
                    "source_name": "本地日程",
                    "due_at": due_at,
                    "end_at": local.get("end_at"),
                    "location": local.get("location") or "",
                    "local": True,
                },
                "attachments": [],
                "owners": [owner_name(), "Antigravity"],
                "provenance": "本地日程",
            }
            source_key = import_source_key(kind, item_id)
            for operation, entry in edit.source_progress().items():
                if entry["source_id"] == source_key and (
                        entry.get("sync_state") != "remote_unknown" or entry.get("locally_applied")):
                    completed = new_item["completed"]
                    if entry["line"] not in completed:
                        completed.append(entry["line"])
                    new_item.setdefault("import_progress", {})[operation] = {
                        "index": completed.index(entry["line"]), "line": entry["line"],
                    }
            if kind == "task":
                new_item["deadline_at"] = due_at
                new_item["linked_source"]["deadline_at"] = due_at
            initialize_card_graph(new_item)
            edit.insert_card(new_item)
        elif action == "create":
            existing = edit.find_card(pid)
            if existing:
                return (200, {"ok": True, "id": pid, "project": Store.card_workspace_view(existing)})
            ws_dir = str(body.get("workspace_dir") or "").strip()
            lp_val = str(body.get("local_file_path") or ws_dir).strip()
            new_item = {
                "id": pid,
                "category": body.get("category") or "workbench",
                "name": (body.get("name") or "未命名事务").strip(),
                "status": body.get("status") or "in_progress",
                "background": (body.get("background") or "").strip(),
                "goal": (body.get("goal") or "").strip(),
                "completion_criteria": str(body.get("completion_criteria") or "").strip(),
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
                detach_legacy_schedule(new_item, edit.calendar_entries())
            create_card_graph(new_item, body)
            edit.insert_card(new_item)
        else:
            target = edit.find_card(pid)
            if not target:
                if action == "delete":
                    return (200, {"ok": True, "id": pid, "deleted_id": pid})
                return (404, {"error": f"Project not found: {pid}"})
            if action in {"dismiss_proposed", "delete"}:
                edit.remove_card(pid)
                deleted_id = pid
            else:
                if "name" in body and body["name"]:
                    target["name"] = body["name"].strip()
                if "status" in body and body["status"]:
                    req_status = str(body["status"]).strip()
                    if actor == "agent" and req_status in {"done", "archived"}:
                        req_status = "needs_verification"
                        coerced_to_verify = True
                    target["status"] = req_status
                if "category" in body and body["category"]:
                    target["category"] = body["category"]
                if "background" in body and body["background"] is not None:
                    target["background"] = str(body["background"]).strip()
                if "goal" in body and body["goal"] is not None:
                    target["goal"] = str(body["goal"]).strip()
                if "completion_criteria" in body and body["completion_criteria"] is not None:
                    target["completion_criteria"] = str(body["completion_criteria"]).strip()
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
                ls = target.get("linked_source")
                if isinstance(ls, dict) and ls.get("local"):
                    local = next((item for item in edit.calendar_entries()
                                  if item.get("id") == ls.get("item_id")
                                  and item.get("kind") == ls.get("kind")), None)
                    if local is not None:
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

        updated_at = edit.commit(pid, deleted=deleted_id is not None)
        saved_project_copy = edit.find_card(pid)

    resp_payload: Dict[str, Any] = {
        "ok": True,
        "id": pid,
        "projects_updated_at": updated_at,
    }
    if saved_project_copy is not None:
        resp_payload["project"] = Store.card_workspace_view(saved_project_copy)
    if deleted_id is not None:
        resp_payload["deleted_id"] = deleted_id
    if coerced_to_verify:
        resp_payload["coerced_to_needs_verification"] = True
        resp_payload["notice"] = "已设为待核验，请由用户确认完成"
    return (200, resp_payload)
