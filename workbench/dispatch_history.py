"""Local dispatch history and optional Drive synchronization."""
from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional

from config import DISPATCH_LOGS_DIR, workbench_now
from google_sync import sync_dispatch_logs_to_drive_async
from store import NotFound, Store
import workbench_runtime

_DISPATCH_LOG_LOCK = threading.Lock()


def is_local_only_dispatch(project_id: str) -> bool:
    if not project_id:
        return False
    try:
        return bool(Store().get_card_context(project_id).get("local_card_only"))
    except (NotFound, OSError, ValueError):
        return False


def record_dispatch_history(entry: Dict[str, Any], sync_drive: bool = True) -> Dict[str, Any]:
    DISPATCH_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    now = workbench_now()
    gen_p = str(entry.get("generated_prompt") or "").strip()
    fin_p = str(entry.get("final_prompt") or "").strip()
    user_edited = bool(gen_p and fin_p and gen_p != fin_p)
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
        "user_edited": user_edited,
        "source": str(entry.get("source") or "workbench").strip(),
    }
    if rec["channel"] == "orca":
        rec["orca"] = entry.get("orca") or {}

    local_only = is_local_only_dispatch(rec["project_id"])
    with _DISPATCH_LOG_LOCK:
        destination = DISPATCH_LOGS_DIR / "local-only" if local_only else DISPATCH_LOGS_DIR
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

    if sync_drive and not local_only:
        sync_dispatch_logs_to_drive_async([jsonl_path, month_md])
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
    return rows[:limit]
