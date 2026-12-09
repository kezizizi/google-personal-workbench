"""导入候选存储、日程源匹配与进度回写（无 HTTP 依赖）。"""

from __future__ import annotations

import hashlib
import json
import threading
from difflib import SequenceMatcher

from config import (
    PROJECTS_JSON,
    STATE_LOCK,
    workbench_now,
)
from storage import atomic_write_json, load_json, normalize_name, parse_structured_notes
from local_schedules import inject_local_schedules, workspace_store


IMPORT_CANDIDATE_LOCK = threading.RLock()


IMPORT_CANDIDATE_FIELDS = ("summary", "kind", "mode", "category",
                           "target_project_id", "target_source_id", "due_at", "start_at", "end_at", "date_type",
                           "location", "background", "goal")


def import_candidate_path():
    return PROJECTS_JSON.parent / "import_candidates.json"


def load_import_candidates():
    return workspace_store().read_candidate_rows()


def register_import_candidates(items, source, batch, applied_keys=()):
    with workspace_store().edit(candidates=True) as ws:
        rows = ws.candidates
        registered = []
        for item in items:
            identity = [item.get("kind"), item.get("mode"), item.get("target_project_id"),
                        normalize_name(item.get("summary")),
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
            action_key = [*identity[:3], normalize_name(item.get("goal"))]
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
                "date_from_message": bool(item.get("date_from_message")),
                "source_day": item.get("source_day", ""),
                "source_session": session, "evidence_refs": references, "action_key": action_key,
                "review_reason": item.get("review_reason", ""),
                "needs_due_confirmation": bool(item.get("needs_due_confirmation")), "revision": 0,
                "state": "historical" if item.get("source_key") in applied_keys else "pending",
                "legacy_review": source == "微信" and "category" not in item,
            })
            registered.append(row)
        ws.save_candidates()
        return registered


def import_source_inventory():
    events, tasks = [], {"items": []}
    inject_local_schedules(events, tasks)
    return {"event": events, "task": tasks.get("items", [])}


def import_source_key(kind, item_id):
    return json.dumps([kind, item_id, "local"], ensure_ascii=False, separators=(",", ":"))


def import_progress_targets(inventory=None, projects=None):
    inventory = import_source_inventory() if inventory is None else inventory
    projects = workspace_store().read_projects_doc().get("projects", []) if projects is None else projects
    bound = {(ref.get("kind"), ref.get("item_id"), bool(ref.get("local")))
             for card in projects if card.get("status") not in {"archived", "deprecated"}
             if (ref := card.get("linked_source"))}
    return [{
        "key": import_source_key(kind, item["id"]),
        "id": item["id"], "kind": kind, "summary": item["summary"],
        "date": item.get("raw_start") or item.get("due_date") or item.get("date") or "",
    } for kind, items in inventory.items() for item in items
        if item.get("id") and item.get("summary")
        and item.get("status") not in {"done", "archived", "completed", "deprecated", "cancelled"}
        and (kind, item["id"], bool(item.get("local"))) not in bound]


def import_source_progress_path():
    return PROJECTS_JSON.parent / "import_source_progress.json"


def load_import_source_progress():
    path = import_source_progress_path()
    return load_json(path) if path.is_file() else {}


def apply_import_source_progress(row, operation):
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
            entries[operation] = result
            atomic_write_json(path, entries)
        return result


def import_titles_match(left, right):
    title, current = map(normalize_name, (left, right))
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
