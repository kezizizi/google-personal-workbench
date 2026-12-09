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


class ScheduleRoutes:
    def handle_category_upsert(self, body: Dict[str, Any]) -> None:
        action = body.get("action", "create")
        if action == "delete":
            self._delete_category(str(body.get("id") or "").strip(), body.get("delete_entries") is True)
            return
        with workspace_store().edit(projects=True, schedules=True) as ws:
            doc = ws.projects
            cats = [dict(c) for c in doc.get("categories") or []]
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
            else:
                self.send_json(400, {"error": f"Unsupported action: {action}"})
                return

            doc["categories"] = cats
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            ws.save_projects()

        if action == "create":
            workspace_store().forget_deleted_category_name(str(body.get("name") or "").strip())
        self.send_json(200, {"ok": True, "categories": cats})

    def _delete_category(self, category_id: str, delete_entries: bool = False) -> None:
        """删除分类：其下卡片和日程转入“未分类”，全部在 Store 的一个事务里（ADR-0030）。"""
        from store import Actor, StoreError
        from store_routes import store_runtime
        store = store_runtime(self.server)
        try:
            current = store.get_category(category_id)
            store.delete_category(category_id, current["revision"], Actor(kind="user", source="ui"),
                                 delete_entries=delete_entries)
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "categories": store.list_categories()})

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
