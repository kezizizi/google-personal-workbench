"""导入候选的登记与重复合并（无 HTTP 依赖）。确认与落地见 inbox.py、Store.confirm_candidate。
"""

from __future__ import annotations

import hashlib
import json
import threading
from difflib import SequenceMatcher

from storage import normalize_name
from local_schedules import workspace_store


IMPORT_CANDIDATE_LOCK = threading.RLock()


def source_text_of(value):
    """候选里的原文是换行连接的字符串；分析阶段给的是行列表。"""
    lines = value if isinstance(value, list) else str(value or "").splitlines()
    return "\n".join(line for line in lines if isinstance(line, str) and line.strip())


IMPORT_CANDIDATE_FIELDS = ("summary", "kind", "mode", "category",
                           "target_project_id", "target_source_id", "due_at", "start_at", "end_at", "date_type",
                           "location", "background", "goal")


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
                "source_text": source_text_of(item.get("source_text")),
                "source_text_unmatched": bool(item.get("source_text_unmatched")),
                "attachments": [path.strip() for path in item.get("attachments") or []
                                if isinstance(path, str) and path.strip()],
                "needs_due_confirmation": bool(item.get("needs_due_confirmation")), "revision": 0,
                "state": "historical" if item.get("source_key") in applied_keys else "pending",
                "legacy_review": source == "微信" and "category" not in item,
            })
            registered.append(row)
        ws.save_candidates()
        return registered


def import_titles_match(left, right):
    title, current = map(normalize_name, (left, right))
    return bool(title and (current == title or
                (min(len(title), len(current)) >= 5 and SequenceMatcher(None, title, current).ratio() >= 0.85)))
