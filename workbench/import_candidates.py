"""导入候选的接纳、重试、对账、撤回与持续推进（无 HTTP 依赖）。"""

from __future__ import annotations

import hashlib
import json

from config import (
    workbench_now,
)
from storage import atomic_write_json
from action_graph import initialize_card_graph
from import_sources import (
    IMPORT_CANDIDATE_FIELDS,
    apply_import_source_progress,
    import_source_matches,
    import_source_progress_path,
    load_import_source_progress,
)
from local_schedules import (
    SCHEDULE_CREATE_LOCK,
    _upsert_local_schedule,
    load_local_schedules,
    workspace_store,
    normalize_local_schedule,
    schedule_local_id,
)


def update_candidate_source(source, fields):
    kind = source["kind"]
    if not source["local"]:
        raise ValueError("原事项不在本地")
    doc = workspace_store().read_projects_doc()
    bound = next((card["id"] for card in doc.get("projects", [])
                  if (card.get("linked_source") or {}).get("item_id") == source["id"]), "")
    status, result = _upsert_local_schedule({
        **fields, "action": "update", "id": source["id"], "bound_project_id": bound,
        "start_at": fields["due_at"] if kind == "task" else fields["start_at"],
    })
    if status != 200:
        raise ValueError(result.get("error") or "事项更新失败")


def accept_import_schedule(row, operation):
    kind = row["kind"]
    if kind not in {"event", "task"}:
        raise ValueError("请选择活动或待办")
    if kind == "task" and row.get("needs_due_confirmation"):
        raise ValueError("请补充截止日期或确认无截止日期")
    item = {"kind": kind, "name": row["summary"], "category": row["category"],
            "start_at": row["start_at"] if kind == "event" else row["due_at"],
            "end_at": row["end_at"] if kind == "event" else "",
            "location": row["location"], "background": row["background"], "goal": row["goal"]}
    try:
        normalize_local_schedule(item)
    except (ValueError, TypeError):
        raise ValueError("请核对日期和时间") from None
    if kind == "event" and (not item["end_at"] or item["end_at"] <= item["start_at"] or
                            (len(item["end_at"]) == 10) != (len(item["start_at"]) == 10)):
        raise ValueError("请填写有效的活动开始和结束时间")
    with SCHEDULE_CREATE_LOCK:
        local_id = schedule_local_id(operation)
        if not any(entry["id"] == local_id for entry in load_local_schedules()):
            status, result = _upsert_local_schedule({**item, "id": local_id, "action": "create"})
            if status != 200:
                raise ValueError(result["error"])
    return {"id": local_id, "kind": kind, "local": True}


def apply_import_card(row, operation, ongoing):
    with workspace_store().edit(projects=True) as ws:
        doc = ws.projects
        projects = doc.setdefault("projects", [])
        if ongoing:
            pid = "CARD-" + hashlib.sha256(operation.encode()).hexdigest()[:16]
            saved = next((card for card in projects if card["id"] == pid), None)
            if not saved:
                saved = {"id": pid, "name": row["summary"], "category": row["category"],
                         "background": row["background"], "goal": row["goal"], "status": "in_progress",
                         "local_card_only": True, "completed": [], "blockers": [], "next_actions": [],
                         "provenance": "持续推进", "linked_source": None}
                initialize_card_graph(saved)
                projects.insert(0, saved)
                ws.save_projects()
            return {"id": pid, "kind": "ongoing", "snapshot": json.dumps(saved, sort_keys=True)}
        saved = next((card for card in projects if card["id"] == row["target_project_id"]
                      and card.get("status") not in {"done", "archived", "deprecated"}), None)
        if not saved or not row["goal"]:
            raise ValueError("请选择可追加的目标卡片并填写进展")
        operations = saved.setdefault("import_progress", {})
        if operation not in operations:
            progress = saved.setdefault("completed", [])
            line = f"{workbench_now():%m-%d %H:%M} {row['goal']}"
            operations[operation] = {"index": len(progress), "line": line}
            progress.append(line)
            ws.save_projects()
        result = {"id": saved["id"], "kind": "append", **operations[operation]}
    return result


def change_import_candidate(candidate_id, action, edits, *, automatic=False, revision=None):
    with workspace_store().edit(candidates=True) as ws:
        rows = ws.candidates
        row = rows.get(candidate_id)
        if not row:
            raise ValueError("找不到候选卡")
        if automatic and (action not in {"accept", "append"} or edits):
            raise ValueError("自动化只能接纳日程待办或追加进展")
        if action == "restore" and row["state"] == "ignored":
            if revision is None or revision != row["revision"]:
                raise ValueError("候选已更新，请刷新后重试")
            row["state"] = "pending"
        elif action == "withdraw" and row["state"] == "applied":
            if revision is None or revision != row["revision"]:
                raise ValueError("候选已更新，请刷新后重试")
            try:
                withdraw_import_candidate(row, edits.get("confirmed") is True)
            except ValueError:
                if row.get("withdraw_pending"):
                    ws.save_candidates()
                raise
            row.setdefault("history", []).append({
                "action": "withdraw", "result": {key: value for key, value in row["result"].items()
                                                  if key != "snapshot"},
                "at": workbench_now().isoformat(timespec="seconds"),
            })
            row.pop("result", None)
            row.pop("operation", None)
            row.pop("withdraw_pending", None)
            row["state"] = "pending"
        elif row["state"] != "pending":
            return row
        elif revision is None or revision != row["revision"]:
            raise ValueError("候选已更新，请刷新后重试")
        elif row.get("applying") and action != row.get("applying_action"):
            raise ValueError("请先查询或继续上一项操作")
        elif action == "ignore":
            row["state"] = "ignored"
        elif action in {"edit", "accept", "append", "ongoing"}:
            if not row.get("operation"):
                previous_kind = row["kind"]
                for field in IMPORT_CANDIDATE_FIELDS:
                    if field in edits and isinstance(edits[field], str):
                        row[field] = edits[field].strip()
                if previous_kind != row["kind"]:
                    if row["kind"] == "task" and not row["due_at"]:
                        row["needs_due_confirmation"] = True
                if any(key in edits for key in ("mode", "kind", "target_project_id", "target_source_id")):
                    row["review_reason"] = ""
                if row["mode"] != "append":
                    row["target_project_id"] = row["target_source_id"] = ""
                row["manual_only"] = bool(edits) or row.get("manual_only", False)
                if "due_at" in edits:
                    row["date_from_message"] = False
                    row["needs_due_confirmation"] = False
            if action != "edit":
                if not row["summary"]:
                    raise ValueError("请填写标题")
                if (action == "append") != (row["mode"] == "append"):
                    raise ValueError("请使用与候选类型对应的操作")
                if (action == "ongoing") != (row["mode"] == "ongoing"):
                    raise ValueError("请先由用户选择持续推进")
                if action != "append":
                    categories = workspace_store().read_categories()
                    if row["category"] not in {category["id"] for category in categories}:
                        if automatic:
                            raise ValueError("工作台分类待确认")
                        row["category"] = categories[0]["id"]
                operation = row.setdefault("operation", f"import-{candidate_id}-{row['revision']}")
                choice = edits.get("duplicate_choice")
                chosen_source = None
                if action == "accept" and not row.get("applying"):
                    matches = import_source_matches(row)
                    if matches and (automatic or choice not in {"associate", "update", "create"}):
                        row.pop("operation", None)
                        raise ValueError("发现同名事项，请确认关联、更新或另建")
                    if choice in {"associate", "update"}:
                        chosen_source = next((entry for entry in matches if entry["id"] == edits.get("match_id")), None)
                        if not chosen_source:
                            row.pop("operation", None)
                            raise ValueError("已有事项已变化，请刷新后核对")
                        row["duplicate_resolution"] = {"choice": choice, "source": chosen_source}
                row["applying"] = True
                row["applying_action"] = action
                ws.save_candidates()
                try:
                    resolution = row.get("duplicate_resolution")
                    if resolution:
                        source = resolution["source"]
                        fields = {field: row[field] for field in ("start_at", "end_at", "due_at", "location")}
                        if resolution["choice"] == "update":
                            update_candidate_source(source, fields)
                        result = {"id": source["id"], "kind": source["kind"], "local": source["local"],
                                  "existing": resolution["choice"], "before": source, "after": fields}
                    else:
                        if action == "accept":
                            result = accept_import_schedule(row, operation)
                        elif action == "append" and row.get("target_source_id") and not row["target_project_id"]:
                            result = apply_import_source_progress(row, operation)
                        elif action == "append" and row.get("target_source_id"):
                            raise ValueError("请选择一个进展目标")
                        else:
                            result = apply_import_card(row, operation, action == "ongoing")
                except ValueError:
                    row.pop("operation", None)
                    row.pop("applying", None)
                    row.pop("applying_action", None)
                    row.pop("duplicate_resolution", None)
                    ws.save_candidates()
                row["result"] = result
                row["state"] = "applied"
                row.setdefault("history", []).append({
                    "action": action, "id": result["id"], "at": workbench_now().isoformat(timespec="seconds"),
                })
                row.pop("applying", None)
                row.pop("applying_action", None)
                row.pop("duplicate_resolution", None)
        else:
            raise ValueError("当前状态不支持该操作")
        row["revision"] += 1
        ws.save_candidates()
        return row


def withdraw_import_candidate(row, confirmed):
    result = row["result"]
    kind, item_id = result["kind"], result["id"]
    if result.get("existing"):
        if result["existing"] == "update":
            current = next((item for item in import_source_matches(row) if item["id"] == item_id), None)
            fields = ("due_at",) if kind == "task" else ("start_at", "end_at", "location")
            if not current or any(current[field].replace("T", " ")[:16] !=
                                  result["after"][field].replace("T", " ")[:16] for field in fields):
                raise ValueError("事项已有后续修改，请核对差异后手动恢复")
            update_candidate_source(current, {field: result["before"][field]
                                               for field in ("start_at", "end_at", "due_at", "location")})
        return
    if kind in {"event", "task"}:
        with SCHEDULE_CREATE_LOCK:
            doc = workspace_store().read_projects_doc()
            if any((card.get("linked_source") or {}).get("item_id") == item_id
                   for card in doc.get("projects", [])):
                raise ValueError("请先取消上板")
            if not result.get("local"):
                raise ValueError("原事项不在本地")
            status, response = _upsert_local_schedule({"action": "delete", "id": item_id})
            if status != 200:
                raise ValueError(response["error"])
        return
    with workspace_store().edit(projects=True) as ws:
        doc = ws.projects
        projects = doc.get("projects", [])
        source_progress = result.get("source_kind")
        card = next((project for project in projects if
                     (row["operation"] in (project.get("import_progress") or {}) if source_progress
                      else project["id"] == item_id)), None)
        if card and kind == "ongoing":
            if json.dumps(card, sort_keys=True) != result["snapshot"] and not confirmed:
                raise ValueError("持续推进卡已有修改，请查看卡片后确认移除")
            projects.remove(card)
        elif card:
            progress = card.get("completed", [])
            operations = card.get("import_progress") or {}
            entry = operations.get(row["operation"]) or result
            index = entry["index"]
            if index >= len(progress) or progress[index] != entry["line"]:
                raise ValueError("进展已有修改，请核对原进展后处理")
            progress.pop(index)
            operations.pop(row["operation"], None)
            for entry in operations.values():
                if entry["index"] > index:
                    entry["index"] -= 1
        if card:
            ws.save_projects()
        if source_progress:
            entries = load_import_source_progress()
            if entries.pop(row["operation"], None) is not None:
                atomic_write_json(import_source_progress_path(), entries)
