"""
Pachat 群列表动态同步、消息发送与派单提示词历史沉淀（本地 + Drive）。
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    ALLOWED_AGENTS,
    CACHE_LOCK,
    DISPATCH_LOGS_DIR,
    LOGGER,
    PACHAT_CACHE,
    PACHAT_GROUPS,
    PROJECTS_JSON,
    STATE_LOCK,
    get_node22_bin,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from google_sync import sync_dispatch_logs_to_drive_async
from storage import load_json


def get_cached_pachat_groups() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    with CACHE_LOCK:
        groups = list(PACHAT_CACHE.get("groups") or []) or list(PACHAT_GROUPS)
        warn = PACHAT_CACHE.get("warning")
    return groups, warn


def fetch_pachat_groups(force: bool = False) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    now = time.time()
    with CACHE_LOCK:
        if not force and (now - float(PACHAT_CACHE["fetched_at"])) < 300.0 and PACHAT_CACHE["groups"]:
            return list(PACHAT_CACHE["groups"]), PACHAT_CACHE.get("warning")

    node_bin = get_node22_bin()
    pachat_mjs = Path.home() / ".pachat" / "pachat.mjs"
    token_file = Path.home() / ".pachat" / "antigravity.token"
    if not node_bin or not pachat_mjs.exists() or not token_file.exists():
        return list(PACHAT_GROUPS), None

    last_err = ""
    for attempt in range(2):
        if attempt > 0:
            refresh_proxy_env_if_needed(force=True)
            time.sleep(0.8)
        rc, out, err = run_cmd(
            [node_bin, str(pachat_mjs), "--token-file", str(token_file), "groups", "--json"],
            timeout=15,
        )
        if rc == 0 and out.strip():
            try:
                json_end = out.rfind("}")
                parsed = json.loads(out[: json_end + 1]) if json_end != -1 else {}
                raw_groups = parsed.get("groups") or []
                groups: List[Dict[str, Any]] = []
                for g in raw_groups:
                    if not isinstance(g, dict) or g.get("oneOnOne") or not g.get("id"):
                        continue
                    groups.append({
                        "id": str(g["id"]),
                        "name": str(g.get("name") or g["id"]),
                        "memberCount": int(g.get("memberCount") or 0),
                    })
                if groups:
                    with CACHE_LOCK:
                        PACHAT_CACHE["fetched_at"] = time.time()
                        PACHAT_CACHE["groups"] = groups
                        PACHAT_CACHE["warning"] = None
                    return groups, None
            except Exception as exc:
                last_err = str(exc)
                LOGGER.warning("Pachat groups parse error: %s", exc)
        else:
            last_err = (err or out).strip()[:80]

    warn = f"Pachat 群列表同步失败，已用缓存: {last_err[:80]}"
    LOGGER.warning(warn)
    with CACHE_LOCK:
        prev = list(PACHAT_CACHE["groups"]) or list(PACHAT_GROUPS)
        PACHAT_CACHE["fetched_at"] = time.time()
        PACHAT_CACHE["warning"] = warn
    return prev, warn


def record_dispatch_history(entry: Dict[str, Any], sync_drive: bool = True) -> Dict[str, Any]:
    DISPATCH_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    gen_p = str(entry.get("generated_prompt") or "").strip()
    fin_p = str(entry.get("final_prompt") or "").strip()
    user_edited = bool(gen_p and fin_p and gen_p != fin_p)
    rec = {
        "id": entry.get("id") or f"DSP-{int(time.time() * 1000) % 10000000}",
        "timestamp": entry.get("timestamp") or now.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "project_id": str(entry.get("project_id") or "").strip(),
        "project_name": str(entry.get("project_name") or "").strip(),
        "category": str(entry.get("category") or "").strip(),
        "channel": str(entry.get("channel") or "pachat").strip(),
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
        for key in ("orca_outcome_kind", "orca_session_id", "orca_prompt_outcome"):
            rec[key] = entry.get(key) or ""

    jsonl_path = DISPATCH_LOGS_DIR / "dispatch_history.jsonl"
    month_md = DISPATCH_LOGS_DIR / f"{now.strftime('%Y-%m')}_dispatch_log.md"
    with STATE_LOCK:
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

    if sync_drive:
        sync_dispatch_logs_to_drive_async([jsonl_path, month_md])
    return rec


def read_dispatch_history(project_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    jsonl_path = DISPATCH_LOGS_DIR / "dispatch_history.jsonl"
    if not jsonl_path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if project_id and obj.get("project_id") != project_id:
                continue
            rows.append(obj)
        except json.JSONDecodeError:
            continue
    rows.reverse()
    return rows[:limit]


def send_pachat_dispatch(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    groups, _ = fetch_pachat_groups(force=False)
    group_id = body.get("group_id") or (groups[0]["id"] if groups else "")
    if not group_id:
        return 400, {"error": "请先配置 Pachat 群组"}
    group_name = next((g["name"] for g in groups if g["id"] == group_id), group_id)
    agents = [a for a in (body.get("agents") or []) if a in ALLOWED_AGENTS]
    text = (body.get("prompt") or "").strip()
    if not text:
        return 400, {"error": "prompt is required"}

    node_bin = get_node22_bin()
    if not node_bin:
        return 500, {"error": "未找到 Node.js"}

    pachat_mjs = str(Path.home() / ".pachat" / "pachat.mjs")
    token_file = str(Path.home() / ".pachat" / "antigravity.token")

    run_cmd([node_bin, pachat_mjs, "--token-file", token_file, "read", group_id, "--json"], timeout=25)

    cmd = [node_bin, pachat_mjs, "--token-file", token_file, "send", group_id, text, "--json"]
    for a in agents:
        cmd.extend(["--mention", a])
    rc, out, err = run_cmd(cmd, timeout=30)
    try:
        json_end = out.rfind("}")
        parsed = json.loads(out[: json_end + 1]) if json_end != -1 else {}
    except Exception:
        parsed = {}

    if parsed.get("sent"):
        pid = (body.get("project_id") or "").strip()
        proj_meta: Dict[str, Any] = {}
        if pid:
            try:
                doc = load_json(PROJECTS_JSON)
                proj_meta = next((p for p in doc.get("projects", []) if p.get("id") == pid), {}) or {}
            except Exception:
                proj_meta = {}
        rec = record_dispatch_history({
            "project_id": pid,
            "project_name": body.get("project_name") or proj_meta.get("name", ""),
            "category": body.get("category") or proj_meta.get("category", ""),
            "channel": "pachat",
            "group_id": group_id,
            "group_name": group_name,
            "agents": agents,
            "lead_agent": body.get("lead_agent") or (agents[0] if agents else ""),
            "workspace_dir": proj_meta.get("workspace_dir", ""),
            "selected_skills": body.get("selected_skills") or [],
            "attachments": body.get("attachments") or proj_meta.get("attachments", []),
            "selected_node_ids": body.get("selected_node_ids") or [],
            "selected_node_texts": body.get("selected_node_texts") or [],
            "generated_prompt": body.get("generated_prompt") or "",
            "final_prompt": text,
            "source": "pachat_send",
        })
        return 200, {
            "ok": True,
            "seq": parsed.get("seq"),
            "mentioned": parsed.get("mentioned", agents),
            "dispatch_id": rec["id"],
        }
    return 500, {"error": f"Pachat 发送失败 (rc={rc}): {(out + err).strip()[:240]}"}
