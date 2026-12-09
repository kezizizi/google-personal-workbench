"""本地日程与卡片/日程状态写入（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from config import (
    effective_time_zone,
    LOGGER,
    PROJECTS_JSON,
    PROJECTS_MD,
    normalize_schedule_time,
    workbench_now,
)
from storage import (
    StateWriteError,
    atomic_write_json,
    parse_structured_notes,
)


LOCAL_SCHEDULES_JSON = PROJECTS_JSON.parent / "local_schedules.json"


def workspace_store():
    """本批模块使用的 Store，路径取自此刻本模块可见的（测试可替换的）路径常量。"""
    from store import Store

    return Store(projects_path=PROJECTS_JSON, projects_md=PROJECTS_MD, schedules_path=LOCAL_SCHEDULES_JSON,
                 candidates_path=PROJECTS_JSON.parent / "import_candidates.json")


def load_local_schedules() -> List[Dict[str, Any]]:
    return workspace_store().read_schedule_items()


def save_local_schedules(items: List[Dict[str, Any]]) -> None:
    """调用方已持有状态锁。"""
    workspace_store().save_schedule_items(items)


def normalize_local_schedule(item: Dict[str, Any]) -> None:
    start = str(item.get("start_at") or item.get("due_at") or item.get("deadline_at") or "")
    if item["kind"] == "task":
        raw_start = start.strip()
        if not raw_start:
            # 无截止日期的待办是合法状态（左栏归入「无截止日期 Tasks」）。
            # 只有真正写了一串日期却解析不了时才报错。
            item.update(start_at="", due_at="", deadline_at="", end_at="", location="")
            return
        if len(raw_start) > 10:
            normalized = _normalize_iso_datetime(raw_start)
            item.update(start_at=normalized, due_at=normalized, deadline_at=normalized[:16], end_at="", location="")
            return
        day = dt.date.fromisoformat(raw_start[:10]).isoformat()
        item.update(start_at=day, due_at=day, deadline_at=day, end_at="", location="")
        return
    start = _normalize_iso_datetime(start)
    end = _normalize_iso_datetime(str(item.get("end_at") or ""))
    start_time = dt.datetime.fromisoformat(start.replace("Z", "+00:00"))
    if end:
        end_time = dt.datetime.fromisoformat(end.replace("Z", "+00:00"))
        if end_time < start_time:
            raise ValueError("结束时间不能早于开始时间")
    item.update(start_at=start, due_at=start, deadline_at=start[:10], end_at=end)


def schedule_notes(item: Dict[str, Any]) -> str:
    if "notes" in item:
        return str(item["notes"] or "")
    return "\n".join(f"[{label}] {text}" for field, label in (("background", "背景"), ("goal", "目标"))
                     if (text := str(item.get(field) or "").strip()))


class CompoundStateWriteError(StateWriteError):
    def __init__(self, path, error, write_state):
        super().__init__(path, getattr(error, "attempts", 1), error,
                         getattr(error, "recovery_path", None))
        self.write_state = write_state


def _state_write_error_payload(exc):
    state = getattr(exc, "write_state", None)
    payload = {
        "ok": False,
        "error": ("状态写入未完整完成，请查看落盘状态" if state
                  else "状态文件被其他程序占用，本次改动尚未落盘"),
        "detail": str(exc.__cause__ if state else exc),
        "recovery_file": exc.recovery_path.name if exc.recovery_path else None,
    }
    if state:
        payload["write_state"] = state
    return payload


def _write_state_steps(steps, *, export=None):
    """Commit ordered writes with compensation for earlier successful steps."""
    successful = []
    persisted = {name: "previous" for name, *_ in steps}
    if export:
        persisted[export[0]] = "previous"
    for name, path, write, undo in steps:
        try:
            write()
        except OSError as error:
            rollback = {}
            for step, restore in reversed(successful):
                if restore is None:
                    continue
                try:
                    restore()
                except OSError as exc:
                    recovery = getattr(exc, "recovery_path", None)
                    rollback[step] = {"ok": False, "error": str(exc),
                                      "recovery_file": recovery.name if recovery else None}
                else:
                    persisted[step] = "previous"
                    rollback[step] = {"ok": True}
            raise CompoundStateWriteError(path, error, {
                "failed_step": name,
                "succeeded_steps": [step for step, _ in successful],
                "rollback": {"attempted": bool(rollback),
                             "ok": all(result["ok"] for result in rollback.values()),
                             "steps": rollback},
                "persisted": persisted,
            }) from error
        successful.append((name, undo))
        persisted[name] = "new"
    if export:
        try:
            export[2]()
        except OSError as exc:
            LOGGER.warning("Project Markdown export failed after state commit: %s", type(exc).__name__)


def _write_project_state(doc):
    """调用方已持有状态锁。"""
    workspace_store().write_project_state(doc)


def write_schedule_and_projects(
    items: List[Dict[str, Any]], previous_items: List[Dict[str, Any]], doc: Dict[str, Any],
) -> None:
    """调用方已持有状态锁。"""
    workspace_store().write_schedule_and_projects(items, previous_items, doc)


def _write_attachment_and_projects(idx_path, previous_index, items, doc, *, upload=None):
    store = workspace_store()
    index = {**(previous_index or {}), "items": items}

    def restore_index():
        if previous_index is None:
            idx_path.unlink(missing_ok=True)
        else:
            atomic_write_json(idx_path, previous_index)

    steps = [upload] if upload else []
    steps.append(("attachment_index", idx_path, lambda: atomic_write_json(idx_path, index), restore_index))
    if doc is not None:
        steps.append(store.projects_write_step(doc))
    store.write_steps(steps, export_projects=doc)


def detach_legacy_schedule(card: Dict[str, Any], items: List[Dict[str, Any]]) -> bool:
    legacy = card.get("local_schedule")
    if not isinstance(legacy, dict) or card.get("linked_source") or card.get("id") == "ONBOARDING-MEETING":
        return False
    sid = f"local:{card['id']}"
    item = next((item for item in items if item.get("id") == sid), None)
    if item is None:
        item = {**legacy, "id": sid, "kind": "task" if legacy.get("kind") == "task" else "event"}
        item.update({key: card.get(key, "") for key in ("name", "category", "status", "background", "goal", "deadline_at")})
        try:
            normalize_local_schedule(item)
        except ValueError:
            return False
        items.append(item)
    card["linked_source"] = {
        "kind": item["kind"], "item_id": sid, "container_id": "local", "source_name": "本地日程",
        "local": True, "due_at": item["due_at"], "end_at": item["end_at"], "location": item.get("location", ""),
    }
    return True




SCHEDULE_CREATE_LOCK = threading.Lock()


def schedule_local_id(client_key: str) -> str:
    return "LS-" + hashlib.sha256(client_key.encode()).hexdigest()[:24]


def _compute_event_time_fields(raw_start: str) -> Tuple[str, str, str]:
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
        local_dt = parsed.astimezone(effective_time_zone())
        date_key = local_dt.strftime("%Y-%m-%d")
        local_time_label = local_dt.strftime("%H:%M")
        sort_ts = local_dt.isoformat()
    except (ValueError, OverflowError):
        pass
    return date_key, local_time_label, sort_ts


def inject_local_schedules(events: List[Dict[str, Any]], tasks_data: Dict[str, Any], *,
                           today: Optional[dt.date] = None) -> None:
    """把独立持久化的本地日程并入左栏日历与待办，绝不创建事务卡。"""
    today = today or workbench_now().date()
    local_events: List[Dict[str, Any]] = []
    local_tasks: List[Dict[str, Any]] = []
    for schedule in load_local_schedules():
        if schedule.get("remote_deleted") or str(schedule.get("status") or "") in {"done", "archived", "deprecated"}:
            continue
        kind = str(schedule.get("kind") or "event")
        start_at = str(schedule.get("start_at") or "")
        end_at = str(schedule.get("end_at") or "")
        date = start_at[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start_at[:10]) else str(schedule.get("deadline_at") or "")[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            if kind != "task":
                continue
            # 待办允许没有截止日期：不丢条目，归入「无截止日期 Tasks」。
            date = ""
        if kind == "task":
            try:
                delta = (dt.date.fromisoformat(date) - today).days if date else None
            except ValueError:
                delta = None
            if delta is None:
                bucket = "no_due"
            elif delta < 0:
                bucket = "overdue"
            elif delta == 0:
                bucket = "today"
            elif delta <= 2:
                bucket = "next_48h"
            elif delta <= 7:
                bucket = "within_7d"
            else:
                bucket = "within_14d"
            local_tasks.append({
                "id": str(schedule.get("id") or ""), "kind": "task",
                "summary": str(schedule.get("name") or ""), "due_date": date,
                "raw_start": start_at,
                "bucket": bucket,
                "list_id": "local", "list_title": "本地日程", "color": "#1F5EFF",
                "notes": schedule_notes(schedule), "local": True,
                "goal": str(schedule.get("goal") or ""),
                "category": str(schedule.get("category") or ""), "status": str(schedule.get("status") or ""),
                "bound_project_id": None,
            })
        else:
            date, time_label, sort_ts = _compute_event_time_fields(start_at or date)
            local_events.append({
                "id": str(schedule.get("id") or ""), "kind": "event", "date": date,
                "time_label": time_label, "summary": str(schedule.get("name") or ""),
                "color": "#1F5EFF", "cal_name": "本地日程",
                "sort_ts": sort_ts, "raw_start": start_at, "raw_end": end_at,
                "location": str(schedule.get("location") or ""),
                "description": schedule_notes(schedule), "end_at": end_at,
                "goal": str(schedule.get("goal") or ""),
                "local": True, "source": "local", "bound_project_id": None,
                "category": str(schedule.get("category") or ""), "status": str(schedule.get("status") or ""),
            })
    events.extend(local_events)
    events.sort(key=lambda item: (item.get("date", ""), item.get("sort_ts", ""), item.get("time_label", "")))
    items = tasks_data.setdefault("items", [])
    items.extend(local_tasks)


def _normalize_iso_datetime(val: str) -> str:
    return normalize_schedule_time((val or "").strip())


def _upsert_local_schedule(body: Dict[str, Any]) -> tuple[int, Dict[str, Any]]:
    action = (body.get("action") or "create").strip()
    sid = (body.get("id") or "").strip()
    now = workbench_now().isoformat(timespec="seconds")
    with workspace_store().edit(schedules=True, projects=True) as ws:
        items = ws.schedules
        bound = None
        if action in {"update", "delete"}:
            doc = ws.projects
            bound = next((
                p for p in doc.get("projects", [])
                if p.get("status") not in {"archived", "deprecated"}
                and (p.get("linked_source") or {}).get("local")
                and p["linked_source"].get("item_id") == sid
            ), None)
            if bound and (action == "delete" or body.get("bound_project_id") != bound["id"]):
                return (409, {"error": "请在已绑定的卡片中编辑日程"})
            if not bound and body.get("bound_project_id"):
                return (409, {"error": "关联卡片已变化，请刷新后重试"})

        if action == "delete":
            if not sid:
                return (400, {"error": "缺少日程编号"})
            items = ws.schedules = [x for x in items if x.get("id") != sid]
            ws.save_schedules()
            return (200, {"ok": True, "id": sid, "items": items})

        if action == "create":
            name = (body.get("name") or "").strip()
            kind = (body.get("kind") or "event").strip()
            if not name or kind not in {"event", "task"}:
                return (400, {"error": "请输入名称并选择日程类型"})
            sid = sid or f"LS-{uuid.uuid4().hex[:10]}"
            if any(x.get("id") == sid for x in items):
                return (400, {"error": "本地日程已存在"})
            target = {"id": sid, "created_at": now}
            items.append(target)
        elif action == "update":
            target = next((x for x in items if x.get("id") == sid), None)
            if not target:
                return (404, {"error": "本地日程不存在"})
        else:
            return (400, {"error": "不支持此日程操作"})

        if bound and ("status" in body or ("kind" in body and body["kind"] != target.get("kind"))):
            return (400, {"error": "请在已绑定的卡片中管理状态"})
        for key in ("name", "category", "status", "background", "goal", "location", "start_at", "end_at", "deadline_at", "kind"):
            if key in body and body[key] is not None:
                target[key] = str(body[key]).strip() if isinstance(body[key], str) else body[key]
        if "notes" in body:
            target["notes"] = str(body.get("notes") or "")
            parsed = parse_structured_notes(target["notes"])
            target.update(background=parsed["background"], goal=parsed["goal"])
        elif "background" in body or "goal" in body:
            target.pop("notes", None)
        target["kind"] = str(target.get("kind") or "event")
        if target["kind"] not in {"event", "task"}:
            return (400, {"error": "请选择活动或待办"})
        target["name"] = str(target.get("name") or "").strip()
        if not target["name"]:
            return (400, {"error": "请输入事项名称"})
        if target["kind"] == "task" and "start_at" not in body:
            due = body.get("due_at", body.get("deadline_at"))
            if due is not None:
                target["start_at"] = due
        try:
            normalize_local_schedule(target)
        except ValueError:
            return (400, {"error": "请检查日期与时间"})
        target["updated_at"] = now
        if bound:
            for field in ("name", "category", "background", "goal"):
                if field in target:
                    bound[field] = target[field]
            source = bound["linked_source"]
            source.update(due_at=target["due_at"], end_at=target["end_at"],
                          location=target.get("location", ""))
            if target["kind"] == "task":
                bound["deadline_at"] = source["deadline_at"] = target["deadline_at"]
            if isinstance(bound.get("local_schedule"), dict):
                bound["local_schedule"].update(
                    start_at=target["start_at"], end_at=target["end_at"], location=source["location"])
            doc["updated_at"] = now
            ws.save_schedules_and_projects()
        else:
            ws.save_schedules()
    return (200, {"ok": True, "item": target, "items": items, "updated_projects": [bound] if bound else []})


def _complete_local_schedule_task(task_id: str) -> tuple[int, Dict[str, Any]]:
    now = workbench_now().isoformat(timespec="seconds")
    stamp = workbench_now().strftime("%m-%d %H:%M")
    updated_projects: List[Dict[str, Any]] = []
    with workspace_store().edit(schedules=True, projects=True) as ws:
        items = ws.schedules
        target = next((x for x in items if x.get("id") == task_id and x.get("kind") == "task"), None)
        if not target:
            return (404, {"error": "本地待办不存在"})
        already_done = target.get("status") == "done"
        if not already_done:
            target.update(status="done", completed_at=now, updated_at=now)
        doc = ws.projects
        for p in doc.get("projects", []):
            if p.get("status") in {"archived", "deprecated"}:
                continue
            ls = p.get("linked_source")
            if isinstance(ls, dict) and ls.get("local") and ls.get("kind") == "task" and ls.get("item_id") == task_id:
                if p.get("status") == "done":
                    continue
                p["status"] = "done"
                msg = f"{stamp} 已在左栏勾选完成本地日程"
                if msg not in p.setdefault("completed", []):
                    p["completed"].append(msg)
                updated_projects.append(json.loads(json.dumps(p, ensure_ascii=False)))
        if updated_projects:
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            ws.save_schedules_and_projects()
        elif not already_done:
            ws.save_schedules()

    return (200, {
        "ok": True,
        "updated_cards": [p["id"] for p in updated_projects],
        "updated_projects": updated_projects,
    })
