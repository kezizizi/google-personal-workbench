"""Shared paths and helpers for Google synchronization."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
import json
from typing import Any, Dict
from storage import read_state_bytes, render_projects_markdown


# Drive 上沿用的远端文件名。本地不再有这些文件：卡片与日程在 SQLite 里（store.py），
# 同步时按需从 Store 渲染出同名内容再上传。
PROJECTS_REMOTE_NAME = "ACTIVE_PROJECTS.json"
PROJECTS_MD_REMOTE_NAME = "ACTIVE_PROJECTS.md"
SCHEDULES_REMOTE_NAME = "local_schedules.json"


def workspace_store():
    """进程共用的默认 Store（延迟导入，避免与 store.py 的导入环）。"""
    from store import default_store

    return default_store()


def card_state_snapshot() -> Dict[str, bytes]:
    """Drive 同步要上传的三份内容（由 Store 渲染）；没有日程时不含日程文件。"""
    store = workspace_store()
    doc = store.read_projects_doc()
    items = store.read_schedule_items()
    files = {PROJECTS_REMOTE_NAME: json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"),
             PROJECTS_MD_REMOTE_NAME: render_projects_markdown(doc).encode("utf-8")}
    if items:
        files[SCHEDULES_REMOTE_NAME] = json.dumps({"version": "1.0", "items": items}, ensure_ascii=False,
                                                  indent=2).encode("utf-8")
    return files


def _bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_RETRYABLE_PATTERNS = (
    "quota", "403", "429", "500", "502", "503", "504",
    "timeout", "timed out", "tls", "eof", "connection", "reset", "network",
)


def _is_retryable_output(out: str, err: str) -> bool:
    combined = f"{err} {out}".lower()
    return any(k in combined for k in _RETRYABLE_PATTERNS)


def _file_sha256(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(read_state_bytes(path)).hexdigest()


def _iso_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    return 0.0
