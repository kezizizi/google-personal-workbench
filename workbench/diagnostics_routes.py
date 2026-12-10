"""Read-only, redacted timelines keyed by an existing run or dispatch ID."""
import re
import sqlite3
from datetime import datetime
from urllib.parse import parse_qs

import wechat_collect_runtime
from dispatch_history import read_dispatch_history
from store import default_store
from store_db import StoreDataError
from wechat_diagnostics import redact_log

_RUN_FIELDS = (
    "id", "agent", "state", "role", "card_id", "parent_run_id", "created_at", "updated_at", "finished_at",
    "exit_code", "error", "conclusion",
)


def _event_order(row):
    try:
        when = datetime.fromisoformat(row["at"]).timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        when = 0
    return when, row.get("seq", 0)


def dispatch_diagnostics(store, dispatch_id):
    runs = store.list_runs(dispatch_id=dispatch_id, limit=None)
    activity = store.list_activity(dispatch_id=dispatch_id, limit=None)
    history = read_dispatch_history(dispatch_id=dispatch_id, limit=None, resolve_orca_outcome=False)
    if not (runs or activity or history):
        return None
    events = [
        {**event, "source_run_id": run["id"], "dispatch_id": dispatch_id}
        for run in runs for event in store.list_agent_events(run["id"], limit=None)
    ]
    events.extend({"kind": "activity", "at": row["at"], "dispatch_id": dispatch_id, "activity": row}
                  for row in reversed(activity))
    for row in history:
        kind = "orca_launch" if row.get("channel") == "orca" else "dispatch_recorded"
        events.append({"kind": kind, "at": row.get("timestamp") or "", "dispatch_id": dispatch_id,
                       "outcome": row.get("outcome"), "receipt": row})
    events.sort(key=_event_order)
    return redact_log({"runs": [{key: run[key] for key in _RUN_FIELDS if key in run} for run in runs],
                       "events": events})


class DiagnosticsRoutes:
    def handle_diagnostics(self, parsed):
        query = parse_qs(parsed.query)
        kind = query.get("kind", [""])[0]
        identifier = query.get("id", [""])[0]
        pattern = {"dispatch": r"[A-Za-z0-9_-]{1,128}", "collection": r"[0-9a-f]{32}"}.get(kind)
        if not pattern or not re.fullmatch(pattern, identifier):
            self.send_json(400, {"error": "请输入有效的派单编号或采集轮次编号。"})
            return
        try:
            result = (dispatch_diagnostics(default_store(), identifier) if kind == "dispatch"
                      else wechat_collect_runtime.diagnostics(identifier))
        except (OSError, sqlite3.Error, StoreDataError):
            self.send_json(503, {"error": "暂时无法读取诊断记录，请稍后重试。"})
            return
        if result is None:
            self.send_json(404, {"error": "找不到该编号的记录。"})
            return
        self.send_json(200, {"kind": kind, "id": identifier, **result})
