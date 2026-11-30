"""
Pachat 群列表动态同步、消息发送与派单提示词历史沉淀（本地 + Drive）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    ALLOWED_AGENTS,
    CACHE_LOCK,
    LOGGER,
    PROJECTS_JSON,
    TEST_MODE,
    get_node22_bin,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from dispatch_history import record_dispatch_history
from storage import load_json


CHANNEL = "pachat"
GROUPS_ROUTE = "/api/pachat/groups"
SEND_ROUTE = "/api/dispatch/pachat"
PAGE_SCRIPT = b'<script type="module" src="/pachat.js"></script>'
PACHAT_CACHE = {"fetched_at": 0.0, "groups": [], "warning": None}


def prompt_rules(lead_agent: str) -> Tuple[str, str, str]:
    return (
        "面向 Pachat 群聊派单",
        "- 群聊交接时请明确 @ 对应 Agent。",
        f"由 {lead_agent} 负责分工、汇总验收与最终写回。",
    )


def list_groups() -> Dict[str, Any]:
    if TEST_MODE:
        return {"groups": [], "warning": "测试实例禁用群聊连接"}
    groups, warning = fetch_pachat_groups()
    return {"groups": groups, "warning": warning}


def fetch_pachat_groups(force: bool = False) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    now = time.time()
    with CACHE_LOCK:
        if not force and (now - float(PACHAT_CACHE["fetched_at"])) < 300.0:
            return list(PACHAT_CACHE["groups"]), PACHAT_CACHE.get("warning")

    node_bin = get_node22_bin()
    pachat_mjs = Path.home() / ".pachat" / "pachat.mjs"
    token_file = Path.home() / ".pachat" / "antigravity.token"
    if not node_bin or not pachat_mjs.exists() or not token_file.exists():
        return [], "请检查本机群聊工具和授权"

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
                with CACHE_LOCK:
                    PACHAT_CACHE["fetched_at"] = time.time()
                    PACHAT_CACHE["groups"] = groups
                    PACHAT_CACHE["warning"] = None
                return groups, None
            except (ValueError, TypeError, AttributeError) as exc:
                last_err = str(exc)
                LOGGER.warning("Pachat groups parse error: %s", exc)
        else:
            last_err = (err or out).strip()[:80]

    LOGGER.warning("Pachat groups refresh failed: %s", last_err[:80])
    warn = "群聊列表暂时无法刷新"
    with CACHE_LOCK:
        prev = list(PACHAT_CACHE["groups"])
        PACHAT_CACHE["fetched_at"] = time.time()
        PACHAT_CACHE["warning"] = warn
    return prev, warn


def send_pachat_dispatch(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    if TEST_MODE:
        return 403, {"error": "测试实例禁用群聊发送"}
    groups, _ = fetch_pachat_groups(force=False)
    group_id = body.get("group_id")
    if not any(group["id"] == group_id for group in groups):
        return 400, {"error": "请选择已连接的群聊"}
    group_name = next((g["name"] for g in groups if g["id"] == group_id), group_id)
    agents = [a for a in (body.get("agents") or []) if a in ALLOWED_AGENTS]
    text = str(body.get("prompt") or "").strip()
    if not text:
        return 400, {"error": "提示词为空"}

    node_bin = get_node22_bin()
    if not node_bin:
        return 500, {"error": "未找到 Node.js"}

    pachat_mjs = str(Path.home() / ".pachat" / "pachat.mjs")
    token_file = str(Path.home() / ".pachat" / "antigravity.token")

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
    LOGGER.warning("Pachat send failed with exit code %s", rc)
    return 502, {"error": "群聊发送失败，请检查本机授权后重试"}
