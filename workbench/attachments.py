"""附件候选：微信附件与已绑定卡片（无 HTTP 依赖）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from config import PROJECTS_JSON, WECHAT_DIR
from storage import load_json


def attachment_bound_cards() -> Dict[str, List[str]]:
    """Map each registered local file path to the cards referencing it."""
    try:
        document = load_json(PROJECTS_JSON)
    except (OSError, ValueError):
        return {}
    mapping: Dict[str, List[str]] = {}
    for project in (document or {}).get("projects", []) or []:
        for ref in project.get("attachments") or []:
            mapping.setdefault(str(ref).strip(), []).append(str(project.get("id") or ""))
    return mapping


def wechat_attachment_candidates(search: str = "", limit: int = 300) -> Dict[str, Any]:
    """Registered WeChat originals, newest run first — for manual card binding."""
    bound = attachment_bound_cards()
    needle = search.strip().casefold()
    rows: List[Dict[str, Any]] = []
    seen: set = set()
    files = sorted(WECHAT_DIR.glob("*_attachments.json"), key=lambda item: item.name, reverse=True)[:30]
    for path in files:
        try:
            document = load_json(path)
        except (OSError, ValueError):
            continue
        window = (document or {}).get("window") or {}
        for record in (document or {}).get("records", []) or []:
            local = str(record.get("local_path") or "").strip()
            if not record.get("eligible") or not local or local in seen:
                continue
            seen.add(local)
            haystack = f"{record.get('filename', '')} {record.get('chat', '')}".casefold()
            if needle and needle not in haystack:
                continue
            rows.append({
                "filename": record.get("filename", ""),
                "local_path": local,
                "chat": record.get("chat", ""),
                "sender": record.get("sender", ""),
                "time": record.get("time", ""),
                "size_bytes": record.get("size_bytes"),
                "run": path.name.removesuffix("_attachments.json"),
                "window_end": window.get("end"),
                "bound_cards": bound.get(local, []),
                "exists": Path(local).is_file(),
            })
            if len(rows) >= limit:
                break
        if len(rows) >= limit:
            break
    return {"ok": True, "candidates": rows, "total": len(rows), "runs": len(files)}
