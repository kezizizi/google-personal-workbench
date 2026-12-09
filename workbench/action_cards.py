"""行动卡片的新建、更新与删除（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any, Dict, Optional

from action_graph import apply_card_graph_edit, create_card_graph
from config import (
    TEST_MODE,
    owner_name,
    workbench_now,
)
from local_schedules import (
    detach_legacy_schedule,
    normalize_local_schedule,
)
from dispatch_history import read_dispatch_history
from store import Actor, Store, StoreError, default_store


_AGENT_UPDATE_KEYS = {"id", "action", "actor", "add_progress", "verify_progress", "status", "node_updates",
                      "attachments", "agent", "dispatch_id", "session_id"}


def _submit_agent_update(pid: str, body: Dict[str, Any]) -> tuple[int, Dict[str, Any]]:
    """外部助手经回写通道报告的进度、状态、卡点：不改卡，登记为收件箱里的待核验条目（ADR 0024）。"""
    unknown = sorted(set(body) - _AGENT_UPDATE_KEYS)
    if unknown:
        return (400, {"error": "助手回写只能提交进展、状态、步骤更新和附件，不支持：" + "、".join(unknown)})
    dispatch_id = str(body.get("dispatch_id") or "").strip()
    agent = str(body.get("agent") or "").strip()
    if dispatch_id:
        record = next((row for row in read_dispatch_history(limit=None) if row.get("id") == dispatch_id), None)
        if record is not None:
            if record.get("project_id") != pid:
                return (400, {"error": "该派单属于另一张行动卡"})
            agent = agent or str(record.get("lead_agent") or "").strip() or ", ".join(record.get("agents") or [])
    changes = {"progress": body.get("add_progress"), "status": body.get("status"),
               "steps": body.get("node_updates"), "attachments": body.get("attachments")}
    try:
        verification, _ = default_store().create_verification(
            pid, {key: value for key, value in changes.items() if value not in (None, "", [])},
            Actor(kind="assistant", name=agent or "未标识助手", dispatch_id=dispatch_id, source="projects/upsert"),
            session_id=str(body.get("session_id") or ""))
    except StoreError as exc:
        return (exc.status, exc.payload())
    return (200, {"ok": True, "id": pid, "pending_verification": True, "verification": verification,
                  "notice": "已提交待核验，用户在收件箱确认后才会改动卡片；退回的原因可通过派单上下文读取"})


def _upsert_project(body: Dict[str, Any], *, local_only: bool = False) -> tuple[int, Dict[str, Any]]:
    action = body.get("action", "update")
    if action not in {"create", "update", "delete", "dismiss_proposed"}:
        return (400, {"error": "不支持此卡片操作"})
    if action == "create":
        pid = body["id"] if "id" in body else f"TASK-{uuid.uuid4().hex[:10]}"
        if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid):
            return (400, {"error": "Invalid project id."})
    else:
        pid = (body.get("id") or "").strip()
    actor = (body.get("actor") or "user").strip().lower()
    if actor == "agent" and action == "update" and not local_only:
        return _submit_agent_update(pid, body)
    coerced_to_verify = False
    deleted_id: Optional[str] = None
    if actor == "agent":
        writer = Actor(kind="assistant", name="内置助手" if local_only else "未标识助手",
                       source="assistant" if local_only else "projects/upsert")
    else:
        writer = Actor(source="projects/upsert")
    with default_store().edit_card_workspace(writer) as edit:
        projects = edit.cards

        if action == "create":
            existing = edit.find_card(pid)
            if existing:
                return (200, {"ok": True, "id": pid, "project": Store.card_workspace_view(existing)})
            ws_dir = str(body.get("workspace_dir") or "").strip()
            lp_val = str(body.get("local_file_path") or ws_dir).strip()
            new_item = {
                "id": pid,
                "category": str(body.get("category") or ""),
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
                if body.get("category") is not None:  # 空字符串 = 未分类
                    target["category"] = str(body["category"])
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
