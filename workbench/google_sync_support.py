"""Shared paths and helpers for Google synchronization."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any
from config import PROJECTS_JSON
from storage import read_state_bytes


LOCAL_SCHEDULES_JSON = PROJECTS_JSON.parent / "local_schedules.json"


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
