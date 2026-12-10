"""Orca dispatch and command construction for managed headless sessions."""

from __future__ import annotations

import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import orca_dispatch
from agent_catalog import agent_option_args, canonical_agent_name
from config import ALLOWED_AGENTS, DATA_DIR, LOCAL_AGENTS, LOGGER, TEST_MODE, workbench_now
from dispatch_grants import GRANT_PLACEHOLDER, default_grants, redact_grant_tokens
from dispatch_history import draft_record, read_dispatch_history, record_dispatch_history
import workbench_runtime

DISPATCH_ENVELOPES_DIR = DATA_DIR / "runtime" / "dispatches"
_CACHE_LOCK = threading.Lock()
_ORCA_SEND_LOCK = threading.Lock()
_IDEMPOTENCY_CACHE: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_IDEMPOTENCY_TTL = 300.0
_IDEMPOTENCY_CACHE_LIMIT = 256


_FULL_ACCESS_FLAGS = {
    "Antigravity": ["--dangerously-skip-permissions"],
    "Codex": ["--dangerously-bypass-approvals-and-sandbox"],
    "DeepSeek": [],
}
_FULL_ACCESS_PATCH = ("- id: sandbox-policy\n  config:\n    mode: danger-full-access\n"
                      "    workspaceRoot: !!js process.cwd()\n"
                      "- id: approval\n  config:\n    policy: never\n")
_PLAN_ONLY_PATCH = ("- id: sandbox-policy\n  config:\n    mode: read-only\n"
                    "    workspaceRoot: !!js process.cwd()\n")


def _write_access_patch(directory: Path, plan_mode: bool) -> Path:
    """Write the DeepSeek headless sandbox overlay and return its path."""
    path = Path(directory) / ("plan-only.yml" if plan_mode else "full-access.yml")
    path.write_text(_PLAN_ONLY_PATCH if plan_mode else _FULL_ACCESS_PATCH, encoding="utf-8")
    return path


def structured_chat_command(agent, executable, native_id, flags, *, plan_mode, session_dir):
    """Build the native conversation command without shell interpolation.

    Workbench-launched headless sessions run with every tool available, matching
    an interactive harness, because headless mode cannot prompt for permission.
    ``plan_mode`` is the workbench's plan-first gate and keeps the assistant's
    own read-only sandbox until the plan is approved.
    """
    if agent == "Codex":
        command = [executable, "exec", *(["resume"] if native_id else []),
                   "--skip-git-repo-check", "--json", *flags]
        command.extend(["-c", 'sandbox_mode="read-only"'] if plan_mode else _FULL_ACCESS_FLAGS[agent])
        return [*command, *([native_id] if native_id else []), "-"]
    if agent == "Antigravity":
        command = [executable, "--input-format", "stream-json", "--output-format", "stream-json",
                   *flags, *_FULL_ACCESS_FLAGS[agent]]
        if plan_mode:
            command.extend(["--mode", "plan", "--sandbox"])
        if native_id:
            command.extend(["--conversation", native_id])
        return [*command, "--print", ""]
    if agent != "DeepSeek":
        raise ValueError("Unsupported structured chat agent")
    command = [executable, "--profile", "headless",
               "--patch", str(_write_access_patch(session_dir, plan_mode))]
    command.extend(["--json", *(["--session-id", native_id] if native_id else []), "--", "-"])
    return command


def _prune_idempotency(now=None):
    now = workbench_runtime.clock().monotonic() if now is None else now
    for key, (expires_at, _) in list(_IDEMPOTENCY_CACHE.items()):
        if expires_at <= now:
            _IDEMPOTENCY_CACHE.pop(key, None)
    while len(_IDEMPOTENCY_CACHE) >= _IDEMPOTENCY_CACHE_LIMIT:
        oldest = min(_IDEMPOTENCY_CACHE, key=lambda key: _IDEMPOTENCY_CACHE[key][0])
        _IDEMPOTENCY_CACHE.pop(oldest, None)


def _cached_dispatch(cache_key):
    with _CACHE_LOCK:
        _prune_idempotency()
        entry = _IDEMPOTENCY_CACHE.get(cache_key)
        if entry is None:
            return None
        payload = dict(entry[1])
    payload["idempotent"] = True
    return payload


def _cache_dispatch(cache_key, payload):
    with _CACHE_LOCK:
        _prune_idempotency()
        _IDEMPOTENCY_CACHE[cache_key] = (
            workbench_runtime.clock().monotonic() + _IDEMPOTENCY_TTL, dict(payload),
        )


def _resolve_cli_binary(agent_name: str, *, structured: bool = False, path: Optional[str] = None) -> Tuple[str, str]:
    """Return (command_name, resolved_path) for a local CLI agent."""
    from agent_catalog import AGENT_COMMANDS, AGENT_STRUCTURED_CHAT_COMMANDS

    canon = canonical_agent_name(agent_name)
    candidates: List[str] = []
    for key, cmds in AGENT_COMMANDS.items():
        if canonical_agent_name(key) == canon:
            candidates.extend(cmds)
    if structured:
        for key, cmds in AGENT_STRUCTURED_CHAT_COMMANDS.items():
            if canonical_agent_name(key) == canon:
                candidates = list(cmds)
                break
    if canon == "DeepSeek":
        candidates = ["dsh"]
    for cmd in candidates:
        resolved = shutil.which(cmd) if path is None else shutil.which(cmd, path=path)
        if not resolved and path is None and os.name == "nt":
            resolved = shutil.which(cmd + ".exe")
        if resolved:
            return cmd, resolved
    return (candidates[0] if candidates else canon.lower()), ""


def build_local_cli_command(
    agent_name: str, bin_path: str, workspace_dir: str, prompt: str, envelope_path: Path,
    *, model: str = "", effort: str = "",
) -> Tuple[List[str], Optional[str]]:
    """Build (argv, stdin_text) for headless local CLI execution.

    Model and effort flags are only added when the caller explicitly supplied
    them; an empty choice keeps the local CLI defaults untouched.
    """
    canon = canonical_agent_name(agent_name)
    model_flags = agent_option_args(canon, model, effort)
    if canon == "Codex":
        return [bin_path, "exec", "--skip-git-repo-check", "-C", workspace_dir,
                *_FULL_ACCESS_FLAGS[canon], *model_flags, "-"], prompt
    if canon == "Antigravity":
        return [bin_path, *_FULL_ACCESS_FLAGS[canon], *model_flags], prompt
    if canon == "Claude":
        return [bin_path, "-p", "--output-format", "text", *model_flags], prompt
    if canon == "DeepSeek":
        return [bin_path, "--profile", "headless",
                "--patch", str(_write_access_patch(envelope_path.parent, False)),
                *model_flags, "--", prompt], None
    return [bin_path, *model_flags], prompt


def _write_envelope(dispatch_id: str, prompt: str, workspace_dir: str = "") -> Path:
    DISPATCH_ENVELOPES_DIR.mkdir(parents=True, exist_ok=True)
    path = DISPATCH_ENVELOPES_DIR / f"{dispatch_id}.md"
    path.write_text(prompt, encoding="utf-8")
    return path


def probe_local_cli_agents() -> Dict[str, Any]:
    """Probe which execution agents have a usable local CLI on PATH."""
    agents: Dict[str, Any] = {}
    available: List[str] = []
    path = None
    if os.name == "nt":
        directories = dict.fromkeys(os.path.normcase(os.path.normpath(entry))
                                    for entry in os.get_exec_path() if entry)
        path = os.pathsep.join(entry for entry in directories if os.path.isdir(entry))
    for name in ALLOWED_AGENTS:
        if name not in LOCAL_AGENTS:
            agents[name] = {"state": "unsupported", "command": "", "path": "", "reason": f"{name} 不支持本机无界面会话。"}
            continue
        cmd_name, bin_path = _resolve_cli_binary(name, path=path) if path is not None else _resolve_cli_binary(name)
        if bin_path:
            agents[name] = {"state": "available", "command": cmd_name, "path": bin_path, "reason": f"已在 PATH 检测到 {cmd_name}。"}
            available.append(name)
        else:
            agents[name] = {
                "state": "not_installed",
                "command": cmd_name,
                "path": "",
            }
        from agent_catalog import agent_catalog_entry
        if agent_catalog_entry(name).get("structured_chat"):
            structured_name, structured_path = (_resolve_cli_binary(name, structured=True, path=path)
                                                 if path is not None else _resolve_cli_binary(name, structured=True))
            agents[name]["structured_chat_state"] = "available" if structured_path else "not_installed"
            agents[name]["structured_chat_command"] = structured_name
            agents[name]["structured_chat_path"] = structured_path
    return {"ok": True, "adapter": "local_cli", "available": available, "agents": agents}


def resolve_local_target(body: Dict[str, Any]) -> str:
    """Choose the lead assistant for Orca."""
    requested = resolve_local_agents(body)
    lead = canonical_agent_name(str(body.get("lead_agent") or "").strip())
    return lead or (requested[0] if requested else "")


def resolve_local_agents(body: Dict[str, Any]) -> list:
    """Canonical names of every assistant a local-CLI dispatch names."""
    agents = body.get("agents", [])
    if not isinstance(agents, list):
        agents = []
    return [canonical_agent_name(str(a).strip())
            for a in agents if isinstance(a, str) and str(a).strip()]


def _envelope_fields(body):
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    agents = body.get("agents", [])
    if not isinstance(agents, list) or any(not isinstance(agent, str) for agent in agents):
        raise ValueError("agents must be a list of strings")
    dispatch_lists = {}
    for key in ("selected_node_ids", "selected_node_texts", "selected_skills", "attachments"):
        values = body.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError(f"{key} must be a list of strings")
        dispatch_lists[key] = values
    return prompt, agents, dispatch_lists


def send_orca_dispatch(body: Dict[str, Any], sessions=None) -> Tuple[int, Dict[str, Any]]:
    if TEST_MODE:
        return 403, {"error": "隔离测试实例禁用 Orca 派单。"}
    from store import default_store

    try:
        prompt, agents, dispatch_lists = _envelope_fields(body)
        prompt = submitted_prompt = redact_grant_tokens(prompt)
        pid = str(body.get("project_id") or "").strip()
        if pid:
            from dispatch_brief import TOOLS_HEADING, orca_writeback

            writeback = orca_writeback()
            if "brief" in body:
                _, heading, sections = prompt.rpartition("\n\n" + TOOLS_HEADING + "\n")
                tools, _, _ = sections.partition("\n\n")
                if not heading or writeback not in tools or prompt.count(writeback) != 1:
                    raise ValueError("工具与回写说明已变化，请重新生成派单简报")
            elif writeback not in prompt:
                prompt += f"\n\n{TOOLS_HEADING}\n{writeback}"
        if "brief" in body:
            from dispatch_brief import missing_brief_fields
            card = default_store().get_card_workspace(body.get("project_id"))
            if not card or missing_brief_fields(card):
                raise ValueError("请先保存卡片目标和完成标准")
            selected = set(dispatch_lists["selected_node_ids"])
            nodes = [node for node in card["action_graph"]["nodes"] if not selected or node["id"] in selected]
            if selected and selected != {node["id"] for node in nodes}:
                raise ValueError("所选步骤已变化，请重新生成派单简报")
            dispatch_lists["selected_node_ids"] = [node["id"] for node in nodes]
            dispatch_lists["selected_node_texts"] = [node["text"] for node in nodes]
        target = resolve_local_target(body)
        if target not in orca_dispatch.AGENT_IDS:
            raise ValueError(f"请选择 Orca 支持的首发助手：{target or '未指定'}")
        focus = body.get("orca_focus", False)
        if not isinstance(focus, bool):
            raise ValueError("orca_focus 必须为布尔值。")
        selector = body.get("orca_worktree", "")
        workspace_dir = body.get("workspace_dir", "")
        if not isinstance(selector, str) or not isinstance(workspace_dir, str):
            raise ValueError("Orca 工作区和执行目录必须是字符串。")
        model, effort = orca_dispatch.validate_options(
            target, body.get("model"), body.get("effort"), sessions.accounts if sessions else None,
        )
        if orca_dispatch.AGENT_IDS[target] not in orca_dispatch.installed_agents():
            raise ValueError(f"{target} 未出现在 Orca 的已安装助手列表中。")
        workspace = orca_dispatch.resolve_workspace(selector, workspace_dir.strip())
        selector = workspace["selector"]
    except (ValueError, RuntimeError, OSError) as exc:
        return 400, {"error": str(exc)}

    dispatch_id = f"DSP-{int(workbench_runtime.clock().time() * 1000) % 10000000}-{uuid.uuid4().hex[:4]}"
    envelope = _write_envelope(dispatch_id, prompt, workspace["path"])
    result = {"dispatch_id": dispatch_id, "adapter": "orca", "agent": target,
              "workspace_dir": workspace["path"], "envelope_path": str(envelope)}
    grants = default_grants()
    token = grants.mint(dispatch_id, pid, dispatch_lists["selected_node_ids"], agent=target) if pid else ""
    expires_at = grants.lookup(token).expires_at if token else None
    sent_prompt = prompt.replace(writeback, writeback.replace(GRANT_PLACEHOLDER, token), 1) if token else prompt
    envelope_instruction = (f"读取后将工具与回写章节中的 {GRANT_PLACEHOLDER} 替换为 {token}。"
                            if token else "")
    transport_prompt = sent_prompt
    state = "launched"
    attempted_at = workbench_now().isoformat(timespec="microseconds")
    try:
        receipt, transport_prompt = orca_dispatch.launch(
            target, selector, model, effort, focus, sent_prompt, envelope, envelope_instruction=envelope_instruction,
        )
        result["orca_launch"] = redact_grant_tokens(receipt)
    except orca_dispatch.OrcaError as exc:
        transport_prompt = getattr(exc, "sent_prompt", sent_prompt)
        state = "failed" if exc.rejected else "unknown"
        if token and exc.rejected:
            grants.revoke(dispatch_id, "launch_rejected")
        detail = redact_grant_tokens(str(exc))
        result["error"] = detail if exc.rejected else f"{detail} 启动结果待确认，请先在 Orca 中检查。"
    try:
        record_dispatch_history({
            "id": dispatch_id, "channel": "orca", "project_id": pid, "timestamp": attempted_at,
            "project_name": body.get("project_name"), "category": body.get("category"),
            "agents": [canonical_agent_name(agent) for agent in agents] or [target],
            "lead_agent": target, "workspace_dir": workspace["path"], "final_prompt": prompt,
            "transport_prompt": redact_grant_tokens(transport_prompt),
            "submitted_prompt": submitted_prompt, "source": "orca_send", **draft_record(body),
            "outcome": {"state": state, "error": result.get("error", "")},
            "orca": {"worktree": selector, "agent_id": orca_dispatch.AGENT_IDS[target],
                     "model": model, "effort": effort, "focus": focus,
                     "launch": result.get("orca_launch"), "error": result.get("error", ""),
                     "grant_expires_at": expires_at},
            **dispatch_lists,
        })
    except OSError:
        LOGGER.warning("Cannot record Orca dispatch %s", dispatch_id)
        result["error"] = "派单历史写入失败，请根据 Orca 会话及本地信封核对本次发送。"
    else:
        _count_preference_use(body)
        if pid:
            # A fast assistant may have called back before the launch receipt was archived.
            default_store().changes.publish({"type": "store_change", "entity": "dispatch",
                                             "card_id": pid, "id": dispatch_id})
    result["ok"] = "error" not in result
    return (200 if result["ok"] else 400 if state == "failed" else 502), result


def _count_preference_use(body: Dict[str, Any]) -> None:
    """派单发出后，给本次简报里用到的派单偏好各记一次使用（预览不记）。"""
    brief = body.get("brief") if isinstance(body.get("brief"), dict) else {}
    ids = [item for item in brief.get("preference_ids") or [] if isinstance(item, str)]
    if ids:
        try:
            from store import default_store

            default_store().bump_preference_use(ids)
        except Exception:  # 计数失败不能影响已经发出的派单
            LOGGER.exception("Cannot count dispatch preference use")


def dispatch_unified(body: Dict[str, Any], sessions=None) -> Tuple[int, Dict[str, Any]]:
    """Launch an Orca dispatch once for a recent card-scoped client key."""
    if body.get("channel") != "orca":
        return 400, {"error": "派单发送接口仅支持 Orca。"}
    client_key = str(body.get("client_key") or "").strip()
    project_id = str(body.get("project_id") or "").strip()
    cache_key = (project_id, "orca", client_key)
    with _ORCA_SEND_LOCK:
        if client_key and (cached := _cached_dispatch(cache_key)):
            return (200 if cached["ok"] else 502), cached
        status, payload = send_orca_dispatch(body, sessions)
        if client_key and status in (200, 502):
            _cache_dispatch(cache_key, payload)
        return status, payload


def _dispatch_record(project_id: str, dispatch_id: str):
    return next(
        (row for row in read_dispatch_history(project_id=project_id, limit=None) if row.get("id") == dispatch_id),
        None,
    )


def end_orca_dispatch(project_id: str, dispatch_id: str) -> Tuple[int, Dict[str, Any]]:
    from store import Actor, NotFound, default_store

    grants = default_grants()
    with grants.dispatch_lock(dispatch_id):
        record = _dispatch_record(project_id, dispatch_id)
        if not record or record["channel"] != "orca":
            return 404, {"error": "找不到该卡片的 Orca 派单。"}
        state = _orca_state(record)
        if state in {"launched", "unknown"}:
            try:
                default_store().record_dispatch_event(
                    project_id, dispatch_id, "ended", Actor(kind="user", dispatch_id=dispatch_id))
            except NotFound as exc:
                return 404, {"error": str(exc)}
            state = "closed"
        elif state not in {"done", "closed", "expired"}:
            return 409, {"error": "该派单无法手动结束。"}
        grants.revoke(dispatch_id, "ended_by_user")
        return 200, {"ok": True, "state": state}


ANSWER_LIMIT = 2000


def answer_orca_dispatch(project_id: str, dispatch_id: str, text: str) -> Tuple[int, Dict[str, Any]]:
    """用户回答 Orca 里助手的提问：记入卡片动态（助手经回写通道的 read_card 读到 user_answers），不经过任何模型。"""
    from store import Actor, NotFound, default_store

    text = text.strip()
    if not text or len(text) > ANSWER_LIMIT:
        return 400, {"error": f"回答需要 1 到 {ANSWER_LIMIT} 个字。"}
    with default_grants().dispatch_lock(dispatch_id):
        record = _dispatch_record(project_id, dispatch_id)
        if not record or record["channel"] != "orca":
            return 404, {"error": "找不到该卡片的 Orca 派单。"}
        if _orca_state(record) not in {"launched", "unknown"}:
            return 409, {"error": "该派单已结束，回答无法送达助手。"}
        try:
            entry = default_store().record_dispatch_event(
                project_id, dispatch_id, "answered", Actor(kind="user", dispatch_id=dispatch_id, source="ui"),
                {"answer": text})
        except NotFound as exc:
            return 404, {"error": str(exc)}
    return 200, {"ok": True, "id": entry["id"]}


def read_dispatch_status(project_id: str, dispatch_id: str) -> Tuple[int, Dict[str, Any]]:
    """Read the recorded Orca outcome or identify a historical dispatch."""
    rec = _dispatch_record(project_id, dispatch_id)
    if not rec:
        return 404, {"error": "找不到该派单记录。"}
    channel = rec.get("channel") or ""
    if channel == "orca":
        from store import default_store

        orca = rec.get("orca") or {}
        outcome = rec.get("outcome") or {}
        state = _orca_state(rec)
        return 200, {"ok": True, "kind": channel, "state": state,
                     "orca_launch": orca.get("launch"), "output": outcome.get("last_summary", ""),
                     "pending_question": (default_store().pending_dispatch_question(project_id, dispatch_id)
                                          if state in {"launched", "unknown"} else ""),
                     "warning": "" if state in {"done", "closed"} else outcome.get("error", orca.get("error", ""))}
    return 200, {"ok": True, "kind": channel, "state": "manual", "output": "", "warning": ""}


def _orca_state(record):
    return (record.get("outcome") or {}).get("state") or (
        "launched" if (record.get("orca") or {}).get("launch") else "unknown")


def get_adapters_snapshot() -> Dict[str, Any]:
    """Return availability snapshot for all DispatchAdapters."""
    return {
        "ok": True,
        "local_cli": probe_local_cli_agents(),
    }
