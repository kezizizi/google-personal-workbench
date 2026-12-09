"""本地日程、日程源、分类、待办完成与卡片写入的 HTTP 处理。"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List

from config import (
    GTASKS_CLI,
    LOGGER,
    PROJECTS_JSON,
    PROJECTS_MD,
    PYTHON_EXE,
    STATE_LOCK,
    TEST_MODE,
    google_sync_config_error,
    google_tasks_available,
    run_cmd,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    apply_drive_attachment_bindings,
    patch_google_cache_item_update,
    save_remote_cache_to_disk,
    sync_source_back_async,
)
from google_card_sync import NOTE_FIELDS, patch_note_fields
from storage import atomic_write_json, atomic_write_text, get_categories, load_json, render_projects_markdown
from action_graph import apply_card_graph_edit, update_card_blockers
from action_cards import _upsert_project
from local_schedules import (
    SCHEDULE_CREATE_LOCK,
    _apply_remote_schedule,
    _complete_local_schedule_task,
    _upsert_local_schedule,
    _write_project_state,
    load_local_schedules,
    load_schedule_requests,
    save_local_schedules,
    schedule_notes,
    schedule_source_fields,
    schedule_write_request,
    write_schedule_and_projects,
)
from schedule_sources import (
    _mark_calendar_binding_deleted,
    apply_source_update,
    create_schedule_once,
    delete_google_source,
    remove_cached_google_source,
)
import workbench_runtime


class ScheduleRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_source_conflict(self, body: Dict[str, Any]) -> None:
        choice, field = body.get("choice"), body.get("field")
        if choice not in ("google", "workbench") or not isinstance(field, str):
            self.send_json(400, {"error": "请选择保留哪一端的修改"})
            return
        if body.get("channel") == "local_schedule":
            with STATE_LOCK:
                rows = load_local_schedules()
                row = next((row for row in rows if row.get("id") == body.get("id")), None)
                conflict = (row or {}).get("remote_conflict")
                if not conflict or conflict != body.get("conflict"):
                    self.send_json(409, {"error": "日程冲突已经变化，请刷新后重试"})
                    return
                mapping = row.get("remote") or {}
                baseline = dict(mapping.get("fields") or {})
                desired = schedule_source_fields(row, schedule_write_request(
                    row, mapping.get("container_id", ""), mapping.get("container_name", "")))
                selected = dict(desired)
                names = {"summary": "title", "description": "notes", "due": "due_at", "start": "start_at", "end": "end_at"}
                for key, values in conflict.get("fields", {}).items():
                    if key == "binding" and isinstance(values.get("google"), dict):
                        baseline.update(values["google"])
                        for name, value in values["google"].items():
                            if desired.get(name) == values.get("workbench", {}).get(name):
                                selected[name] = value
                    elif key != "binding":
                        name = names.get(key, key)
                        baseline[name] = values["google"]
                        if desired.get(name) == values["workbench"]:
                            selected[name] = values["google"]
                if not baseline or not mapping.get("item_id"):
                    self.send_json(409, {"error": "尚未收到可核对的 Google 版本"})
                    return
                mapping["fields"] = baseline
                if choice == "google":
                    _apply_remote_schedule(row, {
                        "summary": selected.get("title"), "start_at": selected.get("start_at"), "end_at": selected.get("end_at"),
                        "due_date": selected.get("due_at"), "status": selected.get("status"),
                        "location": selected.get("location"), "notes": selected.get("notes"), "description": selected.get("notes"),
                    })
                    if selected == baseline:
                        row.pop("pending_push", None)
                elif body.get("confirm_notes") is True:
                    row["confirmed_notes"] = schedule_notes(row)
                row.pop("remote_conflict", None)
                row.pop("google_write", None)
                save_local_schedules(rows)
            self.send_json(200, {"ok": True})
            return
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            card = next((card for card in doc.get("projects", []) if card.get("id") == body.get("id")), None)
            if body.get("channel") == "drive":
                conflicts = (card or {}).get("drive_conflicts") or {}
                conflict = conflicts.get(field)
                if not conflict or conflict != body.get("conflict"):
                    self.send_json(409, {"error": "Drive 冲突已经变化，请刷新后重试"})
                    return
                if field == "deletion":
                    keep = choice != conflict["deleted_by"]
                    doc.setdefault("drive_deletion_choices", {})[card["id"]] = {"stamp": conflict["stamp"], "keep": keep}
                    if keep:
                        card.pop("drive_conflicts", None)
                    else:
                        doc["projects"].remove(card)
                        doc.setdefault("deleted_projects", {})[card["id"]] = conflict["stamp"]
                    _write_project_state(doc)
                    self.send_json(200, {"ok": True})
                    return
                if choice == "google":
                    if field == "attachment_bindings":
                        apply_drive_attachment_bindings(card, conflict.get("google") or [])
                    elif field in {"next_actions", "blockers"}:
                        apply_card_graph_edit(card, {field: conflict.get("google") or []})
                    elif conflict.get("google_missing"):
                        card.pop(field, None)
                    else:
                        card[field] = conflict["google"]
                else:
                    card.setdefault("drive_resolutions", {})[field] = conflict
                conflicts.pop(field)
                if not conflicts:
                    card.pop("drive_conflicts", None)
                _write_project_state(doc)
                self.send_json(200, {"ok": True})
                return
            source = (card or {}).get("linked_source") or {}
            conflict = (source.get("write_conflicts") or {}).get(field)
            pending = (source.get("pending_fields") or {}).get(field)
            if not conflict or not pending or conflict != body.get("conflict"):
                self.send_json(409, {"error": "冲突已经变化，请刷新后重试"})
                return
            google_value = conflict["google"]
            if choice == "workbench":
                pending["base"] = google_value
                if conflict.get("reason") == "shared_notes":
                    pending["confirmed_value"] = pending["value"]
            else:
                if field == "blockers":
                    update_card_blockers(card, google_value)
                elif field in {"title", "summary", "background", "goal", "progress"}:
                    key = {"title": "name", "summary": "name", "progress": "completed"}.get(field, field)
                    card[key] = google_value
                elif field == "status":
                    card["status"] = "done" if google_value == "completed" else "in_progress"
                    source["remote_completed"] = google_value == "completed"
                    source["reopen_remote_pending"] = False
                else:
                    source[{"start": "due_at", "end": "end_at", "due": "due_at"}.get(field, field)] = google_value
                source["pending_fields"].pop(field)
                if field in NOTE_FIELDS:
                    source["last_remote_notes"] = patch_note_fields(source.get("last_remote_notes") or "",
                                                                  {field: google_value})
            source["write_conflicts"].pop(field)
            _write_project_state(doc)
        if source["pending_fields"]:
            sync_source_back_async(card)
        self.send_json(200, {"ok": True})

    def handle_category_upsert(self, body: Dict[str, Any]) -> None:
        action = body.get("action", "create")
        items = previous_items = None
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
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
                previous_items = load_local_schedules()
                if any(item.get("category") == cid for item in previous_items):
                    items = [dict(item, category=fallback_cid) if item.get("category") == cid else item
                             for item in previous_items]
            else:
                self.send_json(400, {"error": f"Unsupported action: {action}"})
                return

            doc["categories"] = cats
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            if items is not None:
                write_schedule_and_projects(items, previous_items, doc)
            else:
                _write_project_state(doc)

        self.send_json(200, {"ok": True, "categories": cats})

    def handle_schedule_create(self, body: Dict[str, Any]) -> None:
        item = {key: str(body.get(key) or "").strip()
                for key in ("kind", "name", "start_at", "end_at", "deadline_at", "background", "goal", "location")}
        item["category"] = str(body.get("category") or "").strip()
        retry_local_id = str(body.get("retry_local_id") or "").strip()
        client_key = str(body.get("client_key") or "").strip()[:100] or f"anon-{uuid.uuid4().hex[:10]}"
        with SCHEDULE_CREATE_LOCK:
            ledger = load_schedule_requests()
            if retry_local_id:
                client_key = next((key for key, record in ledger.items() if record.get("local_id") == retry_local_id), "")
                previous = ledger.get(client_key) or {}
                local = next((row for row in load_local_schedules() if row.get("id") == retry_local_id), None)
                # Operator recovery for pre-ledger writes after establishing that
                # the original command was rejected before it could create anything.
                legacy_rejected = (
                    body.get("confirm_legacy_rejection") is True
                    and previous.get("sync_state") == "pending_remote" and "request" not in previous
                    and local and previous.get("kind") == local.get("kind")
                    and previous.get("name") == local.get("name")
                )
                if not previous.get("item_id") and (not local or previous.get("sync_state") != "pending_remote"
                        or not (local.get("google_retryable") or legacy_rejected)
                        or local.get("status") in {"done", "archived", "deprecated"}):
                    self.send_json(409, {"error": "请先核实 Google 上的原写入结果"})
                    return
                item = dict(local or {})
            elif ledger.get(client_key, {}).get("sync_state") == "pending_remote":
                local_id = ledger[client_key].get("local_id")
                local = next((row for row in load_local_schedules() if row.get("id") == local_id), None)
                if not local or local.get("status") in {"done", "archived", "deprecated"}:
                    self.send_json(409, {"error": "本地日程已变化，请刷新后核对"})
                    return
                # Retry the persisted row. The pinned request below rejects edits to it.
                item = dict(local)
            create_schedule_once(self, body, item, client_key, ledger, retry_local_id)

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
        if list_id == "local":
            if reopen:
                _, result = _upsert_local_schedule({"action": "update", "id": task_id, "status": "pending"})
                self.send_json(200 if result.get("ok") else 409, result)
                return
            self.complete_local_schedule_task(str(task_id))
            return
        if TEST_MODE or google_sync_config_error():
            self.send_json(403 if TEST_MODE else 503, {
                "error": google_sync_config_error() or "隔离测试实例禁用远端任务操作"})
            return
        if not google_tasks_available():
            self.send_json(409, {"error": "Google Tasks 未连接"})
            return
        if reopen and not uses_google_oauth():
            self.send_json(409, {"error": "恢复 Google 待办需要通过 OAuth 连接"})
            return
        action = "reopen" if reopen else "complete"
        rc, out, err = run_cmd([PYTHON_EXE, str(GTASKS_CLI), action, "--list", list_id, "--task-id", task_id], timeout=25)
        if rc != 0:
            self.send_json(500, {"error": (err or out).strip()})
            return

        updated_cards: List[str] = []
        updated_projects: List[Dict[str, Any]] = []
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            stamp = workbench_now().strftime("%m-%d %H:%M")
            for p in doc.get("projects", []):
                if p.get("status") in {"archived", "deprecated"}:
                    continue
                ls = p.get("linked_source")
                if (isinstance(ls, dict) and not ls.get("local") and ls.get("kind") == "task"
                        and ls.get("item_id") == task_id and ls.get("container_id") == list_id):
                    p["status"] = "in_progress" if reopen else "done"
                    ls["remote_completed"] = not reopen
                    ls["reopen_remote_pending"] = False
                    (ls.get("pending_fields") or {}).pop("status", None)
                    (ls.get("write_conflicts") or {}).pop("status", None)
                    ls["last_synced_at"] = workbench_runtime.clock().time()
                    msg = f"{stamp} 已恢复 Google 待办" if reopen else f"{stamp} 已在左栏勾选完成 Google Task"
                    if msg not in p.setdefault("completed", []):
                        p["completed"].append(msg)
                    updated_cards.append(p["id"])
                    updated_projects.append(json.loads(json.dumps(p, ensure_ascii=False)))
            if updated_cards:
                doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
                _write_project_state(doc)


        patch_google_cache_item_update("task", str(task_id), status="needsAction" if reopen else "completed",
                                       container_id=str(list_id))
        save_remote_cache_to_disk()
        self.send_json(200, {"ok": True, "updated_cards": updated_cards, "updated_projects": updated_projects})

    def handle_source_update(self, body: Dict[str, Any]) -> None:
        apply_source_update(self, body)

    def handle_source_delete(self, body: Dict[str, Any]) -> None:
        kind = str(body.get("kind") or "").strip()
        item_id = str(body.get("item_id") or "").strip()
        container_id = str(body.get("container_id") or "").strip()
        local = body.get("local") is True
        if not item_id or kind not in {"event", "task"} or (not local and not container_id):
            self.send_json(400, {"error": "日程或待办信息不完整，请刷新后重试。"})
            return

        if local:
            self.handle_local_schedule_upsert({"action": "delete", "id": item_id,
                                               "bound_project_id": body.get("bound_project_id")})
            return
        if TEST_MODE:
            self.send_json(403, {"error": "隔离预览禁止删除 Google 记录。"})
            return
        if google_sync_config_error():
            self.send_json(503, {"error": google_sync_config_error()})
            return

        # Calendar 日程允许删除，但保留卡片与来源关系并显示删除提示；Tasks
        # 继续遵守原来的绑定约束，避免改变任务卡完成/归档语义。
        doc = load_json(PROJECTS_JSON)
        bound = [p for p in doc.get("projects", [])
                 if isinstance(p.get("linked_source"), dict)
                 and not p["linked_source"].get("local")
                 and p["linked_source"].get("kind") == kind
                 and str(p["linked_source"].get("item_id") or "") == item_id
                 and str(p["linked_source"].get("container_id") or container_id) == container_id]
        if bound and kind != "event" and not (uses_google_oauth() and body.get("keep_card") is True):
            self.send_json(409, {"error": "请先在已绑定的卡片中解除日程关联，再删除来源记录。"})
            return

        status_code, error = delete_google_source(kind, item_id, container_id)
        if error:
            self.send_json(status_code, {"error": error})
            return

        if bound:
            try:
                with STATE_LOCK:
                    current = load_json(PROJECTS_JSON)
                    projects = current.get("projects", [])
                    changed = False
                    if kind == "event":
                        changed = _mark_calendar_binding_deleted(projects, item_id, container_id)
                    else:
                        bound_ids = {p["id"] for p in bound}
                        for project in projects:
                            source = project.get("linked_source") or {}
                            if project["id"] in bound_ids and (source.get("kind"), source.get("container_id"), source.get("item_id")) == (kind, container_id, item_id):
                                source["source_deleted"] = True
                                changed = True
                    if changed:
                        current["updated_at"] = workbench_now().isoformat(timespec="seconds")
                        atomic_write_json(PROJECTS_JSON, current)
                        atomic_write_text(PROJECTS_MD, render_projects_markdown(current))
            except OSError as exc:
                LOGGER.error("Google Calendar deletion succeeded but card warning could not be saved: %s",
                             type(exc).__name__)
                self.send_json(500, {"error": "Google 日程已删除，但关联卡片提示未能保存；请刷新同步状态后重试。"})
                return

        remove_cached_google_source(kind, item_id, container_id)
        self.send_json(200, {"ok": True, "kind": kind, "id": item_id, "remote_deleted": True})
