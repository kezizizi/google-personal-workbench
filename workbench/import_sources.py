"""导入候选存储、日程源匹配与进度回写（无 HTTP 依赖）。"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import urllib.parse
from difflib import SequenceMatcher

from config import (
    GTASKS_CLI,
    PROJECTS_JSON,
    PYTHON_EXE,
    STATE_LOCK,
    get_gcalendar_bin,
    google_tasks_available,
    run_cmd,
    uses_google_oauth,
    workbench_now,
)
from google_sync import (
    fetch_google_data,
    get_cached_google_data,
    patch_google_cache_item_update,
    save_remote_cache_to_disk,
)
from google_card_sync import shared_event_notes
from storage import atomic_write_json, load_json, parse_structured_notes
from onboarding import google_containers, settings as onboarding_settings
import wechat_auto_apply
from local_schedules import inject_local_schedules, load_local_schedules, load_schedule_requests


IMPORT_CANDIDATE_LOCK = threading.RLock()


IMPORT_CANDIDATE_FIELDS = ("summary", "kind", "mode", "category", "container_id",
                           "target_project_id", "target_source_id", "due_at", "start_at", "end_at", "date_type",
                           "location", "background", "goal")


def import_candidate_path():
    return PROJECTS_JSON.parent / "import_candidates.json"


def load_import_candidates():
    path = import_candidate_path()
    return load_json(path) if path.is_file() else {}


def register_import_candidates(items, source, batch, applied_keys=()):
    with IMPORT_CANDIDATE_LOCK:
        rows = load_import_candidates()
        registered = []
        for item in items:
            identity = [item.get("kind"), item.get("mode"), item.get("target_project_id"),
                        wechat_auto_apply.normalize_name(item.get("summary")),
                        item.get("due_at"), item.get("start_at"), item.get("end_at"), item.get("location"),
                        item.get("goal") if item.get("mode") == "append" else ""]
            evidence = str(item.get("evidence") or "").strip()
            if item.get("target_source_id"):
                identity.append(item["target_source_id"])
            references = item.get("evidence_refs") or []
            session = item.get("source_session") or ""
            origin = [source, item.get("source_day"), evidence] if evidence else [source, batch]
            if session:
                origin.append(session)
            candidate_id = hashlib.sha256(json.dumps([origin, identity], ensure_ascii=False).encode()).hexdigest()[:32]
            action_key = [*identity[:3], wechat_auto_apply.normalize_name(item.get("goal"))]
            if references and action_key[-1]:
                for existing in rows.values():
                    if (existing.get("source") == source and existing.get("source_session") == session
                            and existing.get("action_key") == action_key
                            and existing.get("target_source_id", "") == (item.get("target_source_id") or "")
                            and set(references).intersection(existing.get("evidence_refs") or [])
                            and all((item.get(field) or "") == existing.get(field, "") for field in
                                    ("start_at", "end_at", "due_at"))):
                        candidate_id = existing["id"]
                        break
            fields = {key: str(item.get(key) or "").strip() for key in IMPORT_CANDIDATE_FIELDS}
            row = rows.setdefault(candidate_id, {
                **fields, "id": candidate_id, "source": source, "evidence": evidence,
                "event_container_id": str(item.get("event_container_id") or ""),
                "task_container_id": str(item.get("task_container_id") or ""),
                "date_from_message": bool(item.get("date_from_message")),
                "source_day": item.get("source_day", ""),
                "source_session": session, "evidence_refs": references, "action_key": action_key,
                "review_reason": item.get("review_reason", ""),
                "needs_due_confirmation": bool(item.get("needs_due_confirmation")), "revision": 0,
                "state": "historical" if item.get("source_key") in applied_keys else "pending",
                "legacy_review": source == "微信" and "category" not in item,
            })
            registered.append(row)
        atomic_write_json(import_candidate_path(), rows)
        return registered


def import_remote_options(kind):
    containers = google_containers(onboarding_settings())
    if kind == "event":
        return [entry for entry in containers.get("calendars", []) if entry.get("writable", True)]
    return [entry for entry in containers.get("tasklists", []) if entry.get("writable", True)]


def import_source_inventory():
    events, tasks, _, _ = get_cached_google_data()
    if not get_gcalendar_bin():
        events = []
    if not google_tasks_available():
        tasks = {"items": []}
    inject_local_schedules(events, tasks)
    return {"event": events, "task": tasks.get("items", [])}


def import_source_key(kind, item_id, container_id, local):
    return json.dumps([kind, item_id, "local" if local else container_id], ensure_ascii=False, separators=(",", ":"))


def import_progress_targets(inventory=None, projects=None):
    inventory = import_source_inventory() if inventory is None else inventory
    projects = load_json(PROJECTS_JSON).get("projects", []) if projects is None else projects
    bound = {(ref.get("kind"), ref.get("item_id"), bool(ref.get("local")))
             for card in projects if card.get("status") not in {"archived", "deprecated"}
             if (ref := card.get("linked_source"))}
    return [{
        "key": import_source_key(kind, item["id"], item.get("cal_id") or item.get("list_id"), item.get("local")),
        "id": item["id"], "kind": kind, "summary": item["summary"],
        "date": item.get("raw_start") or item.get("due_date") or item.get("date") or "",
    } for kind, items in inventory.items() for item in items
        if item.get("id") and item.get("summary")
        and item.get("status") not in {"done", "archived", "completed", "deprecated", "cancelled"}
        and (kind, item["id"], bool(item.get("local"))) not in bound]


def import_source_progress_path():
    return PROJECTS_JSON.parent / "import_source_progress.json"


class GoogleProgressSyncError(ValueError):
    """Keep the original operation available for Google readback and retry."""


def sync_import_progress_notes(entry, *, remove=False, confirm_notes=False):
    kind, item_id, container = json.loads(entry["source_id"])
    field = "description" if kind == "event" else "notes"
    service = "calendar" if kind == "event" else "tasks"
    block = f"[进展]\n- {entry['line']}"
    native = uses_google_oauth()
    try:
        if native:
            from google_oauth import call
            parent, children = ("calendars", "events") if kind == "event" else ("lists", "tasks")
            path = f"/{parent}/{urllib.parse.quote(container, safe='')}/{children}/{urllib.parse.quote(item_id, safe='')}"
            source = call(service, "GET", path)
        else:
            events, tasks, warnings = fetch_google_data(force=True)
            if warnings:
                raise GoogleProgressSyncError("无法确认 Google 最新备注，请稍后重试")
            container_field = "cal_id" if kind == "event" else "list_id"
            source = next((item for item in (events if kind == "event" else tasks.get("items", []))
                           if item.get("id") == item_id and item.get(container_field) == container), {})
        if source.get("id") != item_id or source.get("deleted") or source.get("status") == "cancelled":
            raise GoogleProgressSyncError("Google 事项已不可用，请核对原事项")
        notes = source.get(field) or ""
        marker = f"- {entry['line']}"
        pattern = re.compile(r"(?m)^" + re.escape(marker) + r"(?=\r?$)")
        matches = list(pattern.finditer(notes)) if entry["line"] in parse_structured_notes(notes)["progress"] else []
        if remove and len(matches) > 1:
            raise GoogleProgressSyncError("Google 备注含有多条相同进展，请先核对")
        if remove and matches:
            start, end = matches[0].span()
            header = "[进展]\n"
            following = notes[end:].lstrip("\r\n")
            if notes[:start].endswith(header) and (not following or following.startswith("[")):
                start -= len(header)
                start -= 2 if notes[:start].endswith("\n\n") else 0
            elif notes[end:].startswith("\n"):
                end += 1
            updated = notes[:start] + notes[end:]
        elif not remove and not matches:
            if source.get("status") in {"done", "completed"}:
                raise GoogleProgressSyncError("Google 待办已完成，请核对进展目标")
            updated = notes + ("\n\n" if notes else "") + block
        else:
            updated = notes
        if updated != notes and kind == "event" and not confirm_notes and (
                shared_event_notes(source) or source.get("shared_notes")):
            raise GoogleProgressSyncError("此 Google 活动含参与者，确认后才能写入进展")
        if updated != notes and native:
            if not source.get("etag"):
                raise GoogleProgressSyncError("Google 未返回备注版本，请稍后重试")
            response = call(service, "PATCH", path, payload={field: updated}, if_match=source["etag"])
            if response.get("id") != item_id or (response.get(field) or "") != updated:
                raise GoogleProgressSyncError("Google 尚未确认进展变动，请查询原操作")
        elif updated != notes:
            if kind == "event":
                calendar = get_gcalendar_bin()
                if not calendar:
                    raise GoogleProgressSyncError("Google 日历未连接")
                command = [calendar, "mutate", "update", item_id, "--cal", container, "--description", updated]
            else:
                if not google_tasks_available():
                    raise GoogleProgressSyncError("Google Tasks 未连接")
                command = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container, "--task-id", item_id, "--notes", updated]
            code, _, _ = run_cmd(command, timeout=25)
            if code != 0:
                raise GoogleProgressSyncError("Google 尚未确认进展变动，请查询原操作")
        patch_google_cache_item_update(kind, item_id, notes=updated, container_id=container)
        save_remote_cache_to_disk()
        return updated
    except GoogleProgressSyncError:
        raise
    except (OSError, ValueError) as exc:
        raise GoogleProgressSyncError("无法确认 Google 进展同步，请查询或继续原操作") from exc


def load_import_source_progress():
    path = import_source_progress_path()
    entries = load_json(path) if path.is_file() else {}
    if not entries:
        return entries
    local_ids = {item.get("id") for item in load_local_schedules()}
    redirects = {
        import_source_key(record["kind"], record["local_id"], "", True):
        {"id": record["item_id"], "source_id": import_source_key(
            record["kind"], record["item_id"], record["container_id"], False),
         "sync_state": "remote_unknown", "locally_applied": True}
        for record in load_schedule_requests().values()
        if record.get("sync_state") == "synced" and record.get("kind") in {"task", "event"}
        and record.get("local_id") and record["local_id"] not in local_ids
        and record.get("item_id") and record.get("container_id")
    }
    return {operation: {**entry, **redirects.get(entry["source_id"], {})}
            for operation, entry in entries.items()}


def apply_import_source_progress(row, operation, *, confirm_notes=False):
    with STATE_LOCK:
        path = import_source_progress_path()
        entries = load_import_source_progress()
        result = entries.get(operation)
        if result is None:
            target = next((item for item in import_progress_targets() if item["key"] == row["target_source_id"]), None)
            if not target or not row["goal"]:
                raise ValueError("请选择仍未上板的日程或待办并填写进展")
            line = f"{workbench_now():%m-%d %H:%M:%S} {' '.join(row['goal'].split())}"
            used_lines = {entry["line"] for entry in entries.values() if entry["source_id"] == target["key"]}
            base, number = line, 2
            while line in used_lines:
                line = f"{base}（{number}）"
                number += 1
            result = {"kind": "append", "source_kind": target["kind"], "source_id": target["key"],
                      "id": target["id"], "line": line}
            if json.loads(result["source_id"])[2] != "local":
                result["sync_state"] = "remote_unknown"
            entries[operation] = result
            atomic_write_json(path, entries)
        if result.get("sync_state") == "remote_unknown":
            sync_import_progress_notes(result, confirm_notes=confirm_notes)
            result["sync_state"] = "synced"
            atomic_write_json(path, entries)
        return result


def import_titles_match(left, right):
    title, current = map(wechat_auto_apply.normalize_name, (left, right))
    return bool(title and (current == title or
                (min(len(title), len(current)) >= 5 and SequenceMatcher(None, title, current).ratio() >= 0.85)))


def import_source_matches(row, inventory=None):
    if row.get("mode") != "create" or row.get("kind") not in {"task", "event"}:
        return []
    kind = row["kind"]
    sources = import_source_inventory() if inventory is None else inventory

    return [{"id": item["id"], "kind": kind, "local": bool(item.get("local")),
             "container_id": item.get("cal_id") or item.get("list_id") or "",
             "summary": item["summary"],
             "goal": item.get("goal") or parse_structured_notes(item.get("notes") or item.get("description") or "")["goal"],
             "start_at": (item.get("raw_start") or "") if kind == "event" else "",
             "end_at": item.get("raw_end") or "",
             "due_at": (item.get("raw_start") or item.get("due_date") or "") if kind == "task" else "",
             "location": item.get("location") or ""}
            for item in sources[kind]
            if item.get("id") and item.get("status") not in {"done", "archived", "completed", "deprecated"}
            and import_titles_match(row["summary"], item.get("summary"))]
