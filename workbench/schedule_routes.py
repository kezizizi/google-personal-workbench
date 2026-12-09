"""Local schedule and board mutation routes."""

import uuid
from typing import Any, Dict

from action_cards import _upsert_project
from config import workbench_now
from local_schedules import (
    SCHEDULE_CREATE_LOCK,
    _complete_local_schedule_task,
    _upsert_local_schedule,
    load_local_schedules,
    schedule_local_id,
    workspace_store,
)
from storage import get_categories


class ScheduleRoutes:
    def handle_category_upsert(self, body: Dict[str, Any]) -> None:
        action = body.get("action", "create")
        items = previous_items = None
        with workspace_store().edit(projects=True, schedules=True) as ws:
            doc = ws.projects
            cats = [dict(c) for c in get_categories(doc)]
            cid = (body.get("id") or "").strip()

            if action == "create":
                name = (body.get("name") or "").strip()
                if not name:
                    self.send_json(400, {"error": "分类名称不能为空"})
                    return
                if not cid:
                    cid = f"cat_{uuid.uuid4().hex[:10]}"
                if any(c["id"] == cid or c["name"] == name for c in cats):
                    self.send_json(400, {"error": "分类已存在"})
                    return
                cats.append({
                    "id": cid,
                    "name": name,
                    "color": (body.get("color") or "#475569").strip(),
                    "icon": (body.get("icon") or "").strip()[:32],
                })
            elif action == "rename":
                name = (body.get("name") or "").strip()
                target = next((c for c in cats if c["id"] == cid), None)
                if not target or not name:
                    self.send_json(400, {"error": "找不到分类或名称为空"})
                    return
                target["name"] = name
                if "icon" in body:
                    target["icon"] = (body.get("icon") or "").strip()[:32]
                if "color" in body:
                    target["color"] = (body.get("color") or "").strip()[:32]
            elif action == "delete":
                if len(cats) <= 1:
                    self.send_json(400, {"error": "至少保留一个分类"})
                    return
                cats = [c for c in cats if c["id"] != cid]
                fallback_cid = "workbench" if any(c["id"] == "workbench" for c in cats) else cats[0]["id"]
                for p in doc.get("projects", []):
                    if p.get("category") == cid:
                        p["category"] = fallback_cid
                previous_items = ws.schedules
                if any(item.get("category") == cid for item in previous_items):
                    items = [dict(item, category=fallback_cid) if item.get("category") == cid else item
                             for item in previous_items]
            else:
                self.send_json(400, {"error": f"Unsupported action: {action}"})
                return

            doc["categories"] = cats
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            if items is not None:
                ws.schedules = items
                ws.save_schedules_and_projects()
            else:
                ws.save_projects()

        self.send_json(200, {"ok": True, "categories": cats})

    def handle_schedule_create(self, body: Dict[str, Any]) -> None:
        client_key = str(body.get("client_key") or "").strip()[:100]
        with SCHEDULE_CREATE_LOCK:
            if client_key:
                sid = schedule_local_id(client_key)
                existing = next((row for row in load_local_schedules() if row.get("id") == sid), None)
                if existing:
                    self.send_json(200, {"ok": True, "item": existing, "idempotent": True})
                    return
                body = {**body, "id": sid}
            self.send_json(*_upsert_local_schedule({**body, "action": "create"}))

    def handle_local_schedule_upsert(self, body: Dict[str, Any]) -> None:
        self.send_json(*_upsert_local_schedule(body))

    def handle_project_upsert(self, body: Dict[str, Any]) -> None:
        self.send_json(*_upsert_project(body))

    def complete_local_schedule_task(self, task_id: str) -> None:
        self.send_json(*_complete_local_schedule_task(task_id))

    def handle_task_complete(self, body: Dict[str, Any]) -> None:
        list_id = body.get("list_id")
        task_id = body.get("task_id")
        reopen = body.get("reopen") is True
        if not list_id or not task_id:
            self.send_json(400, {"error": "list_id and task_id are required"})
            return
        if list_id != "local":
            self.send_json(400, {"error": "请选择本地待办"})
            return
        if reopen:
            self.send_json(*_upsert_local_schedule({"action": "update", "id": task_id, "status": "pending"}))
            return
        self.complete_local_schedule_task(str(task_id))
