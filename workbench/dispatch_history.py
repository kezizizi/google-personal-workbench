"""Local dispatch history."""
from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional

from config import DISPATCH_LOGS_DIR, workbench_now
from dispatch_grants import redact_grant_tokens
import workbench_runtime

_DISPATCH_LOG_LOCK = threading.Lock()


def record_dispatch_history(entry: Dict[str, Any]) -> Dict[str, Any]:
    entry = redact_grant_tokens(entry)
    DISPATCH_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    now = workbench_now()
    gen_p = str(entry.get("generated_prompt") or "")
    fin_p = str(entry.get("final_prompt") or "")
    user_edited = bool(gen_p and gen_p != entry.get("submitted_prompt", fin_p))
    rec = {
        "id": entry.get("id") or f"DSP-{int(workbench_runtime.clock().time() * 1000) % 10000000}",
        "timestamp": entry.get("timestamp") or now.isoformat(timespec="seconds"),
        "project_id": str(entry.get("project_id") or "").strip(),
        "project_name": str(entry.get("project_name") or "").strip(),
        "category": str(entry.get("category") or "").strip(),
        "channel": str(entry.get("channel") or "direct_chat").strip(),
        "group_id": str(entry.get("group_id") or "").strip(),
        "group_name": str(entry.get("group_name") or "").strip(),
        "agents": list(entry.get("agents") or []),
        "lead_agent": str(entry.get("lead_agent") or "").strip(),
        "workspace_dir": str(entry.get("workspace_dir") or "").strip(),
        "selected_skills": list(entry.get("selected_skills") or []),
        "attachments": list(entry.get("attachments") or []),
        "selected_node_ids": list(entry.get("selected_node_ids") or []),
        "selected_node_texts": list(entry.get("selected_node_texts") or []),
        "generated_prompt": gen_p,
        "final_prompt": fin_p,
        "submitted_prompt": entry.get("submitted_prompt", fin_p),
        "user_edited": user_edited,
        "source": str(entry.get("source") or "workbench").strip(),
        "brief": entry.get("brief") or {},
        "validation": entry.get("validation") or {},
        "recommended_agents": entry.get("recommended_agents") or [],
        "outcome": entry.get("outcome"),
    }
    if rec["channel"] == "orca":
        rec["orca"] = entry.get("orca") or {}
        transport = entry.get("transport_prompt")
        if transport and transport != fin_p:
            rec["transport_prompt"] = transport

    with _DISPATCH_LOG_LOCK:
        destination = DISPATCH_LOGS_DIR
        destination.mkdir(parents=True, exist_ok=True)
        jsonl_path = destination / "dispatch_history.jsonl"
        month_md = destination / f"{now.strftime('%Y-%m')}_dispatch_log.md"
        with jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if not month_md.exists():
            month_md.write_text(f"# 派单提示词沉淀日志（{now.strftime('%Y-%m')}）\n\n", encoding="utf-8")
        md_entry = (
            f"## {now.strftime('%m-%d %H:%M')}｜{rec['project_name'] or rec['project_id']}（`{rec['id']}`）\n"
            f"- **通道**：{rec['channel']}{(' · ' + rec['group_name']) if rec['group_name'] else ''}｜**Agent**：{', '.join(rec['agents']) or '未指定'}\n"
            f"- **工作区**：{rec['workspace_dir'] or '未设置'}｜**手改微调**：{'是（已改终稿）' if user_edited else '否（直接采用/纯手写）'}\n"
            f"- **Skills**：{', '.join(rec['selected_skills']) or '无'}\n\n"
            + (f"- **\u9009\u5b9a\u6b65\u9aa4**\uff1a{'; '.join(rec['selected_node_texts'])}\n" if rec["selected_node_texts"] else "")
            + f"### 发出终稿（`final_prompt`）\n```text\n{fin_p}\n```\n\n"
        )
        with month_md.open("a", encoding="utf-8") as mf:
            mf.write(md_entry)

    return rec


def read_dispatch_history(project_id: Optional[str] = None, limit: Optional[int] = 50) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for directory in (DISPATCH_LOGS_DIR, DISPATCH_LOGS_DIR / "local-only"):
        jsonl_path = directory / "dispatch_history.jsonl"
        if not jsonl_path.is_file():
            continue
        for line in jsonl_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and (not project_id or obj.get("project_id") == project_id):
                rows.append(obj)
    rows = sorted(reversed(rows), key=lambda row: str(row.get("timestamp") or ""), reverse=True)
    rows = rows[:limit]
    orca_rows = [row for row in rows if row.get("channel") == "orca" and row.get("project_id")]
    if orca_rows:
        from store import default_store

        events = default_store().list_activity(card_id=project_id, entity="dispatch", limit=None)
        ends = {(event["card_id"], event["entity_id"]): event
                for event in reversed(events) if event["action"] == "ended"}
        now = workbench_runtime.clock().time()
        for row in orca_rows:
            prior = row.get("outcome") or {}
            event = ends.get((row["project_id"], row.get("id")))
            if event:
                row["outcome"] = {
                    "state": "closed" if event["actor"]["kind"] == "user" else "done",
                    "last_summary": event.get("summary", ""),
                }
            elif prior.get("state") in {"launched", "unknown"}:
                expires_at = (row.get("orca") or {}).get("grant_expires_at")
                if isinstance(expires_at, (int, float)) and now >= expires_at:
                    row["outcome"] = {**prior, "state": "expired"}
    return rows


def draft_record(body):
    """Read the preview retained by the card workspace, including generated text."""
    brief = body.get("brief")
    brief = brief if isinstance(brief, dict) else {}
    validation = body.get("validation")
    generated = body.get("generated_prompt")
    return redact_grant_tokens({
        "brief": brief,
        "validation": validation if isinstance(validation, dict) else {},
        "recommended_agents": brief.get("recommended_agents") or [],
        "generated_prompt": generated if isinstance(generated, str) else "",
    })


def dispatch_records(project_id, sessions, coordination=None):
    from session_manager import SETTLED_STATES

    rows = read_dispatch_history(project_id=project_id, limit=None)
    if sessions is not None:
        for session in sessions.list_sessions(include_closed=True):
            if (not project_id or session.get("project_id") == project_id) and session.get("dispatch_record"):
                record = session["dispatch_record"]
                outcome = record.get("outcome")
                if outcome is None and session["state"] in SETTLED_STATES:
                    outcome = {key: session.get(key, "") for key in ("state", "last_summary", "error")}
                if coordination is not None and session.get("coordination_id"):
                    try:
                        job = coordination.get(session["coordination_id"])
                    except KeyError:
                        job = None
                    if job:
                        outcome = {"state": job["state"], "last_summary": job.get("summary", ""),
                                   "error": job.get("error", "")}
                rows.append({**record, "id": session["session_id"], "timestamp": session["created_at"],
                             "channel": "local_cli", "workspace_dir": session["workspace_dir"],
                             "project_id": session["project_id"], "project_name": session.get("project_name"),
                             "user_edited": record["generated_prompt"] != record.get("submitted_prompt"),
                             "outcome": outcome})
    return sorted(rows, key=lambda row: str(row.get("timestamp") or ""), reverse=True)


def latest_step_outcomes(rows, node_ids, verifications):
    results = []
    for node_id in node_ids:
        previous = next((row for row in rows if node_id in row.get("selected_node_ids", [])
                         and (row.get("outcome") or {}).get("state") in
                         {"done", "failed", "interrupted", "closed", "expired", "cancelled", "blocked",
                          "awaiting_review"}), None)
        if previous:
            outcome = previous["outcome"]
            reports = [item for item in verifications if previous["id"] in (item["session_id"], item["dispatch_id"])
                       and item["state"] != "returned"]
            blockers = [step["blocker"] for item in reports for step in item["changes"].get("steps", [])
                        if step["id"] == node_id and step.get("blocker")]
            failures = [row["outcome"].get("error") for row in rows
                        if node_id in row.get("selected_node_ids", []) and (row.get("outcome") or {}).get("error")]
            results.append({"step_id": node_id, "dispatch_id": previous["id"], "state": outcome["state"],
                            "summary": outcome.get("last_summary", ""), "blocker": "；".join(dict.fromkeys(blockers)),
                            "previous_error": failures[0] if failures else ""})
    return results
