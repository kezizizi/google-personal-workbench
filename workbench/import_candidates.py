"""导入候选的接纳、重试、对账、撤回与持续推进（无 HTTP 依赖）。"""

from __future__ import annotations

import hashlib
import json

from config import (
    PROJECTS_JSON,
    STATE_LOCK,
    get_gcalendar_bin,
    google_tasks_available,
    normalize_schedule_time,
    uses_google_oauth,
    workbench_now,
)
from google_sync import fetch_google_data, project_google_schedule_write, sync_source_back_async
from google_card_sync import stage_card_source_write
from storage import atomic_write_json, get_categories, load_json
from action_graph import initialize_card_graph
from google_oauth import linked as google_oauth_linked
from import_sources import (
    GoogleProgressSyncError,
    IMPORT_CANDIDATE_FIELDS,
    IMPORT_CANDIDATE_LOCK,
    apply_import_source_progress,
    import_candidate_path,
    import_remote_options,
    import_source_matches,
    import_source_progress_path,
    load_import_candidates,
    load_import_source_progress,
    sync_import_progress_notes,
)
from local_schedules import (
    SCHEDULE_CREATE_LOCK,
    _upsert_local_schedule,
    _write_project_state,
    load_local_schedules,
    load_schedule_requests,
    normalize_local_schedule,
    save_schedule_requests,
    schedule_local_id,
    schedule_write_request,
)
from schedule_sources import (
    apply_source_update,
    create_schedule_once,
    delete_google_source,
    finish_schedule_fallback,
    remove_cached_google_source,
)


class ImportScheduleResponse:
    def send_json(self, status, payload):
        self.status, self.payload = status, payload

    def handle_local_schedule_upsert(self, body):
        self.send_json(*_upsert_local_schedule(body))


def update_candidate_source(source, fields):
    kind = source["kind"]
    if source["local"]:
        doc = load_json(PROJECTS_JSON)
        bound = next((card["id"] for card in doc.get("projects", [])
                      if (card.get("linked_source") or {}).get("item_id") == source["id"]), "")
        status, result = _upsert_local_schedule({
            **fields, "action": "update", "id": source["id"], "bound_project_id": bound,
            "start_at": fields["due_at"] if kind == "task" else fields["start_at"],
        })
    else:
        response = ImportScheduleResponse()
        payload = {**fields, "kind": kind, "item_id": source["id"], "container_id": source["container_id"]}
        apply_source_update(response, payload)
        status, result = response.status, response.payload
    if status != 200:
        raise ValueError(result.get("error") or "事项更新失败")


def accept_import_schedule(row, operation, automatic):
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
    remote_enabled = bool(get_gcalendar_bin()) if kind == "event" else google_tasks_available()
    with SCHEDULE_CREATE_LOCK:
        ledger = load_schedule_requests()
        previous = ledger.get(operation) or {}
        target_id = row.get("container_id") or ""
        target = next((entry for entry in import_remote_options(kind) if entry["id"] == target_id), None) if (
            remote_enabled and target_id and not previous) else None
        if not previous and not target:
            if remote_enabled and automatic:
                raise ValueError("Google 目标待确认")
            local_id = schedule_local_id(operation)
            local = next((entry for entry in load_local_schedules() if entry["id"] == local_id), None)
            if not local:
                status, result = _upsert_local_schedule({**item, "id": local_id, "action": "create"})
                if status != 200:
                    raise ValueError(result["error"])
            return {"id": local_id, "kind": kind, "local": True,
                    "sync_state": "target_required" if remote_enabled else "local"}
        response = ImportScheduleResponse()
        create_schedule_once(response, {
            **item, "client_key": operation, "container_id": target_id, "import_candidate": True,
        }, item, operation, ledger, "")
        if response.status != 200:
            raise ValueError(response.payload["error"])
        result = response.payload
        remote = bool(result.get("google"))
        return {"id": (result.get("item") or {}).get("id") if remote else schedule_local_id(operation),
                "kind": kind, "local": not remote, "sync_state": result.get("sync_state", "local")}


def retry_import_schedule(row):
    with SCHEDULE_CREATE_LOCK:
        operation = row["operation"]
        ledger = load_schedule_requests()
        previous = ledger.get(operation) or {}
        if previous.get("sync_state") == "remote_unknown":
            raise ValueError("请先核对 Google 写入结果")
        local_id = (previous.get("local_id") or row["result"]["id"])
        item = next((item for item in load_local_schedules() if item["id"] == local_id), None)
        if not item:
            raise ValueError("本地事项已变化，请刷新核对")
        if not previous:
            kind = row["result"]["kind"]
            target_id = row.get("container_id") or ""
            target = next((entry for entry in import_remote_options(kind) if entry["id"] == target_id), None)
            if not target:
                raise ValueError("请选择当前可写的 Google 目标")
            target_name = target.get("name") or target.get("title") or ""
            request = schedule_write_request(item, target["id"], target_name)
            previous = {"request": request, "local_id": local_id, "sync_state": "pending_remote",
                        "kind": kind, "name": item["name"], "import_category": item["category"]}
            ledger[operation] = previous
            save_schedule_requests(ledger)
        response = ImportScheduleResponse()
        create_schedule_once(response, {"import_candidate": True}, dict(item), operation, ledger, local_id)
        if response.status != 200:
            raise ValueError(response.payload["error"])
        payload = response.payload
        row["result"].update(sync_state=payload.get("sync_state", row["result"]["sync_state"]),
                             local=not payload.get("google"),
                             id=(payload.get("item") or {}).get("id") if payload.get("google") else local_id)


def reconcile_import_schedule(row):
    """A fresh read may identify the original write, but never sends it again."""
    with SCHEDULE_CREATE_LOCK:
        ledger = load_schedule_requests()
        operation = row["operation"]
        previous = ledger.get(operation) or {}
        if previous.get("sync_state") != "remote_unknown":
            raise ValueError("没有需要核对的 Google 写入")
        request = previous.get("request") or {}
        kind = previous["kind"]
        events, tasks, warnings = fetch_google_data(force=True)
        service = "Google Calendar" if kind == "event" else "Google Tasks"
        if any(service in warning for warning in warnings) or not request:
            raise ValueError("未能读取原 Google 目标，请稍后再核对")
        def matches(source):
            if source.get("summary") != request.get("name"):
                return False
            if kind == "task":
                return (source.get("list_id") == request.get("container_id") and
                        str(source.get("due_date") or "")[:10] == str(request.get("due_at") or "")[:10] and
                        str(source.get("notes") or "") == request.get("notes"))
            try:
                return (source.get("cal_id") == request.get("container_id") and
                        normalize_schedule_time(source.get("raw_start") or "") == request.get("due_at") and
                        normalize_schedule_time(source.get("raw_end") or "") == request.get("end_at") and
                        str(source.get("description") or "") == request.get("notes") and
                        str(source.get("location") or "") == request.get("location"))
            except ValueError:
                return False
        found = [source for source in (events if kind == "event" else tasks.get("items", []))
                 if source.get("id") and matches(source)]
        if len(found) != 1:
            raise ValueError("原目标没有唯一匹配，请在 Google 中核对，系统保留本地事项")
        record = {**previous, **request, "item_id": found[0]["id"], "sync_state": "synced"}
        with STATE_LOCK:
            ledger = load_schedule_requests()
            ledger[operation] = record
            save_schedule_requests(ledger)
        finish_schedule_fallback(record)
        project_google_schedule_write(record)
        row["result"].update(id=record["item_id"], local=False, sync_state="synced")


def apply_import_card(row, operation, ongoing):
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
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
                _write_project_state(doc)
            return {"id": pid, "kind": "ongoing", "snapshot": json.dumps(saved, sort_keys=True)}
        saved = next((card for card in projects if card["id"] == row["target_project_id"]
                      and card.get("status") not in {"done", "archived", "deprecated"}), None)
        if not saved or not row["goal"]:
            raise ValueError("请选择可追加的目标卡片并填写进展")
        before = json.loads(json.dumps(saved))
        operations = saved.setdefault("import_progress", {})
        if operation not in operations:
            progress = saved.setdefault("completed", [])
            line = f"{workbench_now():%m-%d %H:%M} {row['goal']}"
            operations[operation] = {"index": len(progress), "line": line}
            progress.append(line)
            if uses_google_oauth() or google_oauth_linked():
                stage_card_source_write(saved, before)
            _write_project_state(doc)
        result = {"id": saved["id"], "kind": "append", **operations[operation]}
    if isinstance(saved.get("linked_source"), dict) and (
            not uses_google_oauth() or saved["linked_source"].get("pending_fields")):
        sync_source_back_async(saved)
    return result


def change_import_candidate(candidate_id, action, edits, *, automatic=False, revision=None):
    with IMPORT_CANDIDATE_LOCK:
        rows = load_import_candidates()
        row = rows.get(candidate_id)
        if not row:
            raise ValueError("找不到候选卡")
        if automatic and (action not in {"accept", "append"} or edits):
            raise ValueError("自动化只能接纳日程待办或追加进展")
        if action == "reconcile_sync" and row["state"] == "applied" and row.get("result", {}).get("source_kind"):
            if revision is None or revision != row["revision"]:
                raise ValueError("候选已更新，请刷新后重试")
            with STATE_LOCK:
                entries = load_import_source_progress()
                entry = entries.get(row["operation"])
                if not entry or entry.get("sync_state") != "remote_unknown":
                    return row
                sync_import_progress_notes(entry, confirm_notes=edits.get("confirm_notes") is True)
                entry["sync_state"] = "synced"
                atomic_write_json(import_source_progress_path(), entries)
                row["result"] = entry
        elif action == "retry_sync" and row["state"] == "applied" and row.get("result", {}).get("sync_state") in {
            "target_required", "pending_remote",
        }:
            if revision is None or revision != row["revision"]:
                raise ValueError("候选已更新，请刷新后重试")
            if row.get("result", {}).get("sync_state") == "target_required":
                kind = row.get("kind")
                target_id = edits.get("container_id") if isinstance(edits, dict) else ""
                target = next((entry for entry in import_remote_options(kind)
                               if entry.get("id") == target_id and entry.get("writable", True)), None)
                if not target:
                    raise ValueError("请选择当前可写的 Google 目标")
                row["container_id"] = target["id"]
                row[f"{kind}_container_id"] = target["id"]
            retry_import_schedule(row)
        elif action == "reconcile_sync" and row["state"] == "applied" and row.get("result", {}).get("sync_state") == "remote_unknown":
            if revision is None or revision != row["revision"]:
                raise ValueError("候选已更新，请刷新后重试")
            reconcile_import_schedule(row)
        elif action == "restore" and row["state"] == "ignored":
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
                    atomic_write_json(import_candidate_path(), rows)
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
                    row["container_id"] = row.get(f"{row['kind']}_container_id", "")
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
                    categories = get_categories(load_json(PROJECTS_JSON))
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
                atomic_write_json(import_candidate_path(), rows)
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
                            result = accept_import_schedule(row, operation, automatic)
                        elif action == "append" and row.get("target_source_id") and not row["target_project_id"]:
                            result = apply_import_source_progress(row, operation, confirm_notes=not automatic and edits.get("confirm_notes") is True)
                        elif action == "append" and row.get("target_source_id"):
                            raise ValueError("请选择一个进展目标")
                        else:
                            result = apply_import_card(row, operation, action == "ongoing")
                except GoogleProgressSyncError:
                    raise
                except ValueError:
                    row.pop("operation", None)
                    row.pop("applying", None)
                    row.pop("applying_action", None)
                    row.pop("duplicate_resolution", None)
                    atomic_write_json(import_candidate_path(), rows)
                    raise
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
        atomic_write_json(import_candidate_path(), rows)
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
            record = load_schedule_requests().get(row["operation"]) or {}
            if record.get("sync_state") == "remote_unknown":
                raise ValueError("请先核对 Google 写入结果")
            item_id = record.get("item_id") or item_id
            with STATE_LOCK:
                doc = load_json(PROJECTS_JSON)
                if any((card.get("linked_source") or {}).get("item_id") == item_id
                       for card in doc.get("projects", [])):
                    raise ValueError("请先取消上板")
            if record.get("item_id"):
                if not confirmed:
                    raise ValueError("请确认撤回会移除本次创建的 Google 事项")
                code, error = delete_google_source(kind, item_id, record["container_id"])
                if code != 200:
                    if code == 502:
                        row["withdraw_pending"] = True
                    raise ValueError(error or "Google 删除结果待核对")
                remove_cached_google_source(kind, item_id, record["container_id"])
            local_id = record.get("local_id") or (item_id if result["local"] else "")
            if local_id:
                status, response = _upsert_local_schedule({"action": "delete", "id": local_id})
                if status != 200:
                    raise ValueError(response["error"])
        return
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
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
            before = json.loads(json.dumps(card))
            progress.pop(index)
            operations.pop(row["operation"], None)
            for entry in operations.values():
                if entry["index"] > index:
                    entry["index"] -= 1
        if source_progress:
            entries = load_import_source_progress()
            entry = entries.get(row["operation"])
            if entry and json.loads(entry["source_id"])[2] != "local":
                try:
                    notes = sync_import_progress_notes(entry, remove=True, confirm_notes=confirmed)
                except GoogleProgressSyncError:
                    row["withdraw_pending"] = True
                    raise
                if card and card.get("linked_source"):
                    card["linked_source"]["last_remote_notes"] = notes
        if card:
            if kind == "append" and not source_progress and (uses_google_oauth() or google_oauth_linked()):
                stage_card_source_write(card, before)
            _write_project_state(doc)
        if source_progress:
            if entries.pop(row["operation"], None) is not None:
                atomic_write_json(import_source_progress_path(), entries)
    if kind == "append" and card and card.get("linked_source"):
        if not result.get("source_kind") and (
                not uses_google_oauth() or card["linked_source"].get("pending_fields")):
            sync_source_back_async(card)
