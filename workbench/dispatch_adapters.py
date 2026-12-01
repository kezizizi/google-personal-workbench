"""Pluggable DispatchAdapter layer: Local CLI, Orca, and Envelope/DeepLink."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agent_catalog import canonical_agent_name
from config import (
    ALLOWED_AGENTS,
    DATA_DIR,
    DISPATCH_LOGS_DIR,
    LOCAL_AGENTS,
    LOGGER,
    PROJECTS_JSON,
    TEST_MODE,
    workbench_now,
)
from dispatch_history import read_dispatch_history, record_dispatch_history
from orca_service import (
    get_orca_agent_compat,
    read_orca_dispatch,
    orca_dispatch_opt_in_error,
    send_orca_dispatch,
)
from storage import atomic_write_json, load_json

DISPATCH_RUNS_DIR = DISPATCH_LOGS_DIR / "runs"
DISPATCH_ENVELOPES_DIR = DATA_DIR / "runtime" / "dispatches"
_RUNS_LOCK = threading.Lock()
_IDEMPOTENCY_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}


def parse_dispatch_receipt(text: str) -> Dict[str, Any]:
    """Extract structured [回执｜...] fields from assistant output if present."""
    raw = str(text or "").strip()
    if not raw:
        return {}
    prog_m = re.search(r"-\s*本次进展[:：]\s*(.+)", raw)
    next_m = re.search(r"-\s*下一步[:：]\s*(.+)", raw)
    blk_m = re.search(r"-\s*卡点[:：]\s*(.+)", raw)
    out_m = re.search(r"-\s*产出正文[:：]\s*([\s\S]+)$", raw)
    if not (prog_m or next_m or blk_m):
        return {}
    return {
        "progress": prog_m.group(1).strip() if prog_m else "",
        "next_action": next_m.group(1).strip() if next_m else "",
        "blocker": blk_m.group(1).strip() if blk_m else "",
        "output_body": out_m.group(1).strip() if out_m else "",
    }


def _resolve_cli_binary(agent_name: str) -> Tuple[str, str]:
    """Return (command_name, resolved_path) for a local CLI agent."""
    from agent_catalog import AGENT_COMMANDS

    canon = canonical_agent_name(agent_name)
    candidates: List[str] = []
    for key, cmds in AGENT_COMMANDS.items():
        if canonical_agent_name(key) == canon:
            candidates.extend(cmds)
    for cmd in candidates:
        path = shutil.which(cmd) or (shutil.which(cmd + ".exe") if os.name == "nt" else None)
        if path:
            return cmd, path
    return (candidates[0] if candidates else canon.lower()), ""


def build_local_cli_command(
    agent_name: str, bin_path: str, workspace_dir: str, prompt: str, envelope_path: Path
) -> Tuple[List[str], Optional[str]]:
    """Build (argv, stdin_text) for headless local CLI execution."""
    canon = canonical_agent_name(agent_name)
    if canon == "Codex":
        return [bin_path, "exec", "--skip-git-repo-check", "-C", workspace_dir, "-"], prompt
    if canon == "Claude":
        return [bin_path, "-p", "--output-format", "text"], prompt
    if canon == "Gemini":
        return [bin_path, "--skip-trust", "-p", " ", "-o", "text"], prompt
    if canon == "Cursor":
        return [bin_path, "--print", f"Please read and execute the task in {envelope_path}"], None
    if canon == "Kimi":
        return [bin_path, "--print"], prompt
    return [bin_path], prompt


def _write_run_state(dispatch_id: str, payload: Dict[str, Any]) -> None:
    DISPATCH_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = DISPATCH_RUNS_DIR / f"{dispatch_id}.json"
    with _RUNS_LOCK:
        atomic_write_json(path, payload)


def _read_run_state(dispatch_id: str) -> Optional[Dict[str, Any]]:
    path = DISPATCH_RUNS_DIR / f"{dispatch_id}.json"
    if not path.is_file():
        return None
    try:
        with _RUNS_LOCK:
            return load_json(path)
    except Exception:
        return None


def _write_envelope(dispatch_id: str, prompt: str, workspace_dir: str = "") -> Path:
    DISPATCH_ENVELOPES_DIR.mkdir(parents=True, exist_ok=True)
    path = DISPATCH_ENVELOPES_DIR / f"{dispatch_id}.md"
    path.write_text(prompt, encoding="utf-8")
    return path


def probe_local_cli_agents() -> Dict[str, Any]:
    """Probe which execution agents have a usable local CLI on PATH."""
    agents: Dict[str, Any] = {}
    available: List[str] = []
    for name in ALLOWED_AGENTS:
        if name not in LOCAL_AGENTS:
            agents[name] = {"state": "unsupported", "command": "", "path": "", "reason": f"{name} 属于网页端助手，请使用复制任务包。"}
            continue
        cmd_name, bin_path = _resolve_cli_binary(name)
        if bin_path:
            agents[name] = {"state": "available", "command": cmd_name, "path": bin_path, "reason": f"已在 PATH 检测到 {cmd_name}。"}
            available.append(name)
        else:
            agents[name] = {
                "state": "not_installed",
                "command": cmd_name,
                "path": "",
                "reason": f"未在 PATH 检测到 {cmd_name}，安装并登录后即可免 Orca 直发。",
            }
    return {"ok": True, "adapter": "local_cli", "available": available, "agents": agents}


def _run_local_cli_worker(
    dispatch_id: str,
    cmd: List[str],
    stdin_text: Optional[str],
    workspace_dir: str,
    timeout: int = 300,
) -> None:
    started = workbench_now().isoformat(timespec="seconds")
    _write_run_state(dispatch_id, {
        "dispatch_id": dispatch_id, "adapter": "local_cli", "state": "running",
        "started_at": started, "finished_at": "", "exit_code": None, "output": "", "error": "",
    })
    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = subprocess.Popen(
            cmd,
            cwd=workspace_dir,
            stdin=subprocess.PIPE if stdin_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        try:
            out, err = proc.communicate(input=stdin_text, timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate(timeout=5)
            rc = 124
        combined = (out or "").strip() or (err or "").strip()
        state = "done" if rc == 0 else "failed"
        receipt = parse_dispatch_receipt(combined)
        _write_run_state(dispatch_id, {
            "dispatch_id": dispatch_id,
            "adapter": "local_cli",
            "state": state,
            "started_at": started,
            "finished_at": workbench_now().isoformat(timespec="seconds"),
            "exit_code": rc,
            "output": combined[:24000],
            "error": "" if rc == 0 else (err or f"exit code {rc}")[:500],
            "parsed_receipt": receipt,
        })
    except Exception as exc:
        LOGGER.warning("Local CLI dispatch %s failed: %s", dispatch_id, exc)
        _write_run_state(dispatch_id, {
            "dispatch_id": dispatch_id,
            "adapter": "local_cli",
            "state": "failed",
            "started_at": started,
            "finished_at": workbench_now().isoformat(timespec="seconds"),
            "exit_code": 1,
            "output": "",
            "error": str(exc)[:500],
        })


def send_local_cli_dispatch(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Launch a local CLI assistant directly without requiring Orca."""
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return 400, {"error": "prompt must be a non-empty string"}
    prompt = prompt.strip()
    agents = body.get("agents", [])
    if not isinstance(agents, list) or any(not isinstance(agent, str) for agent in agents):
        return 400, {"error": "agents must be a list of strings"}
    if TEST_MODE:
        return 403, {"error": "隔离测试实例禁用本机 CLI 派单"}

    lead = canonical_agent_name(str(body.get("lead_agent") or "").strip())
    requested = [canonical_agent_name(str(a).strip()) for a in agents if str(a).strip()]
    target = lead or (requested[0] if requested else "")
    if not target or target not in LOCAL_AGENTS:
        return 400, {"error": f"目标助手「{target or '未指定'}」不支持本机 CLI 直发，请改选本机助手或复制任务包。"}

    cmd_name, bin_path = _resolve_cli_binary(target)
    if not bin_path:
        return 400, {"error": f"未在 PATH 检测到 {target}（{cmd_name}），请先安装或改用复制任务包。"}

    pid = str(body.get("project_id") or "").strip()
    proj_meta: Dict[str, Any] = {}
    if pid:
        try:
            doc = load_json(PROJECTS_JSON)
            proj_meta = next((p for p in doc.get("projects", []) if p.get("id") == pid), {}) or {}
        except Exception:
            proj_meta = {}

    raw_ws = str(body.get("workspace_dir") or proj_meta.get("workspace_dir") or "").strip()
    if not raw_ws:
        return 400, {"error": "请先在卡片上设置工作区目录（workspace_dir）。"}
    ws_path = Path(raw_ws)
    if not ws_path.exists() or not ws_path.is_dir():
        return 400, {"error": f"工作区目录不存在或不可访问：{raw_ws}"}
    ws_dir = str(ws_path.resolve())

    dispatch_id = f"DSP-{int(time.time() * 1000) % 10000000}-{uuid.uuid4().hex[:4]}"
    envelope = _write_envelope(dispatch_id, prompt, ws_dir)
    cmd, stdin_text = build_local_cli_command(target, bin_path, ws_dir, prompt, envelope)

    rec = record_dispatch_history(
        {
            "id": dispatch_id,
            "project_id": pid,
            "project_name": body.get("project_name") or proj_meta.get("name", ""),
            "category": body.get("category") or proj_meta.get("category", ""),
            "channel": "local_cli",
            "group_id": dispatch_id,
            "group_name": f"本机 CLI · {cmd_name}",
            "agents": requested or [target],
            "lead_agent": target,
            "workspace_dir": ws_dir,
            "selected_skills": body.get("selected_skills") or [],
            "attachments": body.get("attachments") or proj_meta.get("attachments", []),
            "selected_node_ids": body.get("selected_node_ids") or [],
            "selected_node_texts": body.get("selected_node_texts") or [],
            "generated_prompt": body.get("generated_prompt") or "",
            "final_prompt": prompt,
            "source": "local_cli_send",
        }
    )

    _write_run_state(dispatch_id, {
        "dispatch_id": dispatch_id, "adapter": "local_cli", "state": "running",
        "started_at": workbench_now().isoformat(timespec="seconds"), "finished_at": "",
        "exit_code": None, "output": "", "error": "",
    })
    threading.Thread(
        target=_run_local_cli_worker,
        args=(dispatch_id, cmd, stdin_text, ws_dir),
        daemon=True,
    ).start()

    return 202, {
        "ok": True,
        "adapter": "local_cli",
        "dispatch_id": rec["id"],
        "agent": target,
        "command": cmd_name,
        "workspace_dir": ws_dir,
        "envelope_path": str(envelope),
        "state": "running",
    }


def build_deeplink_envelope(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Persist a workspace/runtime task envelope and return optional editor DeepLink."""
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return 400, {"error": "prompt must be a non-empty string"}
    prompt = prompt.strip()
    agents = body.get("agents", [])
    if not isinstance(agents, list) or any(not isinstance(agent, str) for agent in agents):
        return 400, {"error": "agents must be a list of strings"}
    dispatch_lists = {}
    for key in ("selected_node_ids", "selected_node_texts", "selected_skills", "attachments"):
        values = body.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            return 400, {"error": f"{key} must be a list of strings"}
        dispatch_lists[key] = values
    pid = str(body.get("project_id") or "").strip()
    ws_dir = str(body.get("workspace_dir") or "").strip()
    dispatch_id = f"DSP-{int(time.time() * 1000) % 10000000}-{uuid.uuid4().hex[:4]}"
    envelope = _write_envelope(dispatch_id, prompt, ws_dir)
    deeplink = ""
    lead = canonical_agent_name(str(body.get("lead_agent") or "").strip())
    if ws_dir and Path(ws_dir).is_dir():
        norm = Path(ws_dir).resolve().as_posix()
        if lead == "Cursor":
            deeplink = f"cursor://file/{norm}"
        elif lead in {"Antigravity", "Codex", "Claude"}:
            deeplink = f"vscode://file/{norm}"
    record_dispatch_history({
        "id": dispatch_id, "channel": "direct_chat", "project_id": pid,
        "project_name": body.get("project_name"), "category": body.get("category"),
        "agents": [canonical_agent_name(agent) for agent in agents],
        "lead_agent": lead, "workspace_dir": ws_dir, "final_prompt": prompt,
        "generated_prompt": body.get("generated_prompt"), "source": "deeplink_envelope",
        **dispatch_lists,
    })
    return 200, {
        "ok": True,
        "adapter": "deeplink_envelope",
        "dispatch_id": dispatch_id,
        "envelope_path": str(envelope),
        "deeplink": deeplink,
    }


def dispatch_unified(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Route a dispatch request through the selected DispatchAdapter with client_key idempotency."""
    channel = str(body.get("channel") or "local_cli").strip()
    client_key = str(body.get("client_key") or "").strip()
    cache_key = (channel, client_key)
    if client_key and cache_key in _IDEMPOTENCY_CACHE:
        if channel == "orca" and (error := orca_dispatch_opt_in_error()):
            return 400, {"error": error}
        cached = dict(_IDEMPOTENCY_CACHE[cache_key])
        cached["idempotent"] = True
        return 200, cached

    if channel == "orca":
        status, payload = send_orca_dispatch(body)
    elif channel == "local_cli":
        status, payload = send_local_cli_dispatch(body)
    elif channel in {"direct_chat", "deeplink"}:
        status, payload = build_deeplink_envelope(body)
    else:
        return 400, {"error": f"不支持的派单通道：{channel}"}

    if client_key and status in (200, 202) and payload.get("ok"):
        _IDEMPOTENCY_CACHE[cache_key] = dict(payload)
    return status, payload


def read_dispatch_status(project_id: str, dispatch_id: str) -> Tuple[int, Dict[str, Any]]:
    """Read unified execution status and parsed receipt for any DispatchAdapter."""
    rec = next(
        (row for row in read_dispatch_history(project_id=project_id, limit=None) if row.get("id") == dispatch_id),
        None,
    )
    if not rec:
        return 404, {"error": "找不到该派单记录。"}
    channel = rec.get("channel") or ""
    if channel == "orca":
        status, data = read_orca_dispatch(project_id, dispatch_id)
        if status == 200 and data.get("output"):
            data["parsed_receipt"] = parse_dispatch_receipt(data["output"])
        return status, data
    if channel == "local_cli":
        run = _read_run_state(dispatch_id)
        if not run:
            return 200, {"ok": True, "kind": "local_cli", "state": "unknown", "output": "", "warning": "未找到运行状态文件。"}
        return 200, {
            "ok": True,
            "kind": "local_cli",
            "state": run.get("state") or "unknown",
            "exit_code": run.get("exit_code"),
            "output": run.get("output") or "",
            "warning": run.get("error") or "",
            "parsed_receipt": run.get("parsed_receipt") or parse_dispatch_receipt(run.get("output") or ""),
        }
    return 200, {"ok": True, "kind": channel, "state": "manual", "output": "", "warning": ""}


def get_adapters_snapshot() -> Dict[str, Any]:
    """Return availability snapshot for all DispatchAdapters."""
    return {
        "ok": True,
        "local_cli": probe_local_cli_agents(),
        "orca": get_orca_agent_compat(),
        "direct_chat": {"ok": True, "adapter": "direct_chat"},
        "deeplink_envelope": {"ok": True, "adapter": "deeplink_envelope"},
    }
