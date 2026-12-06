"""Pluggable DispatchAdapter layer: Local CLI and Envelope/DeepLink."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import config
import drive_layout
import orca_dispatch

from agent_catalog import agent_option_args, canonical_agent_name, resolve_agent_options
from config import (
    ALLOWED_AGENTS,
    DATA_DIR,
    DISPATCH_LOGS_DIR,
    LOCAL_AGENTS,
    LOGGER,
    PROJECTS_JSON,
    PROJECTS_MD,
    STATE_LOCK,
    TEST_MODE,
    workbench_now,
)
from action_graph import (
    patch_scoped_graph,
    read_card_graph,
    store_card_graph,
)
from dispatch_history import is_local_only_dispatch, read_dispatch_history, record_dispatch_history
from google_card_sync import stage_card_source_write
from google_oauth import linked as google_oauth_linked
from google_sync import sync_projects_to_drive_async, sync_source_back_async, uses_google_oauth
from pty_backend import terminate_windows_tree
from receipt_publication import (
    PUBLICATION_LOCK,
    claim_receipt,
    commit_receipt,
    load_receipt_ledger,
    receipt_identity,
    receipt_is_claimed,
    receipt_keys_recorded_in_doc,
    record_receipt_in_doc,
    recover_stranded_claims,
    release_receipt,
    save_receipt_ledger,
)
from storage import atomic_write_json, atomic_write_text, load_json, render_projects_markdown

DISPATCH_RUNS_DIR = DISPATCH_LOGS_DIR / "runs"
DISPATCH_ENVELOPES_DIR = DATA_DIR / "runtime" / "dispatches"
_RUNS_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_ORCA_SEND_LOCK = threading.Lock()
_IDEMPOTENCY_CACHE: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_IDEMPOTENCY_TTL = 300.0
_IDEMPOTENCY_CACHE_LIMIT = 256
_RECEIPT_LEDGER_PATH = DATA_DIR / "runtime" / "receipt_reconciliation.json"
_RECEIPT_LOCK = PUBLICATION_LOCK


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


def _receipt_digest(receipt: Dict[str, Any]) -> str:
    raw = json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _receipt_ledger(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Load the ledger, reconciling claims stranded by an interruption.

    A stranded claim is promoted to applied only when the card write that
    records its identity actually landed in ``projects.json``; otherwise it is
    dropped so the receipt is retried instead of being permanently lost.
    """
    ledger = load_receipt_ledger(_RECEIPT_LEDGER_PATH)
    return recover_stranded_claims(
        ledger,
        _RECEIPT_LEDGER_PATH,
        applied_keys=receipt_keys_recorded_in_doc(doc),
        write_json=atomic_write_json,
    )


def reconcile_dispatch_receipt(
    project_id: str,
    receipt: Dict[str, Any],
    *,
    selected_node_ids=(),
    session_id: str = "",
    turn_index: int = 1,
    actor: str = "Agent",
) -> Dict[str, Any]:
    """Project one receipt onto its card and scoped graph at most once.

    The durable receipt identity is ``(session_id, turn_index, receipt_hash)``.
    :mod:`receipt_publication` claims that identity before the card write and
    finalizes it afterwards, under ``PUBLICATION_LOCK`` and ``STATE_LOCK``, so
    an interruption at the publication seam cannot apply the same receipt
    twice. The Markdown overview is a derived export: a failure writing it is
    logged and never fails a reconciliation whose card is already committed.
    """
    if not project_id:
        return {"status": "skipped", "reason": "project_id is required",
                "ignored": [], "updated_nodes": []}
    if not isinstance(receipt, dict) or not receipt:
        return {"status": "skipped", "reason": "no structured receipt",
                "ignored": [], "updated_nodes": []}
    digest = _receipt_digest(receipt)
    ledger_key = receipt_identity(session_id, turn_index, digest)
    result = {"status": "skipped", "reason": "", "ignored": [], "updated_nodes": []}
    sync_target = None
    with _RECEIPT_LOCK:
        with STATE_LOCK:
            # The card is loaded first because it carries the identities that
            # recovery uses to confirm whether a stranded claim was applied.
            try:
                doc = load_json(PROJECTS_JSON) if PROJECTS_JSON.exists() else {"projects": []}
            except (OSError, ValueError, TypeError) as exc:
                return {"status": "failed", "reason": str(exc),
                        "ignored": [], "updated_nodes": []}
            ledger = _receipt_ledger(doc)
            if receipt_is_claimed(ledger, ledger_key):
                return {"status": "skipped", "reason": "receipt already applied",
                        "ignored": [], "updated_nodes": []}
            target = next((p for p in doc.get("projects", []) if p.get("id") == project_id), None)
            if target is None:
                return {"status": "skipped", "reason": "Action Card not found",
                        "ignored": [], "updated_nodes": []}
            progress = str(receipt.get("progress") or "").strip()
            before = json.loads(json.dumps(target))
            next_action = str(receipt.get("next_action") or "").strip()
            blocker = str(receipt.get("blocker") or "").strip()
            selected = {str(node_id) for node_id in selected_node_ids or ()}
            graph = {}
            touched = False
            updated_nodes = []
            ignored = []
            try:
                patch = patch_scoped_graph(
                    read_card_graph(target),
                    blocker=blocker,
                    next_action=next_action,
                    selected_ids=selected,
                )
                graph = patch["graph"]
                touched = patch["touched"]
                updated_nodes = patch["updated_nodes"]
                ignored = patch["ignored"]
                progress_applied = False
                if progress and progress not in {"无", "暂无"}:
                    entry = f"[{actor}] {progress}"
                    completed = target.setdefault("completed", [])
                    if not any(str(line).endswith(entry) for line in completed):
                        completed.append(f"{workbench_now().strftime('%m-%d %H:%M')} {entry}")
                        progress_applied = True
                if not progress_applied and not touched:
                    reason = "no applicable receipt fields for the selected scope"
                    if ignored:
                        reason += f" (ignored: {', '.join(ignored)})"
                    return {"status": "skipped", "reason": reason,
                            "ignored": ignored, "updated_nodes": []}
                if target.get("status") in {"in_progress", "pending", "blocked", "needs_decision"}:
                    target["status"] = "needs_verification"
                if touched:
                    store_card_graph(target, graph)
                if (target.get("linked_source") and (uses_google_oauth() or google_oauth_linked())
                        and stage_card_source_write(target, before)):
                    sync_target = json.loads(json.dumps(target))
                doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
                # Claim the durable identity before the card write, then record
                # it inside the same card payload: a crash between the two is
                # recovered from that record instead of dropping the receipt.
                claimed_at = workbench_now().isoformat(timespec="seconds")
                claim_receipt(ledger, ledger_key, claimed_at)
                try:
                    save_receipt_ledger(ledger, _RECEIPT_LEDGER_PATH, write_json=atomic_write_json)
                    record_receipt_in_doc(doc, ledger_key, claimed_at)
                    atomic_write_json(PROJECTS_JSON, doc)
                except (OSError, ValueError, TypeError) as exc:
                    release_receipt(ledger, ledger_key)
                    try:
                        save_receipt_ledger(ledger, _RECEIPT_LEDGER_PATH, write_json=atomic_write_json)
                    except (OSError, ValueError, TypeError):
                        # The on-disk claim stays pending; recovery drops it
                        # because the card never recorded the identity.
                        LOGGER.warning("Cannot release receipt claim %s after a failed card write", ledger_key)
                    return {"status": "failed", "reason": str(exc),
                            "ignored": ignored, "updated_nodes": updated_nodes}
            except Exception as exc:
                # ADR 0007: every reconciliation attempt reports applied,
                # skipped, or failed instead of leaking an unexpected error.
                return {"status": "failed", "reason": str(exc),
                        "ignored": ignored, "updated_nodes": updated_nodes}
            commit_receipt(ledger, ledger_key, workbench_now().isoformat(timespec="seconds"))
            try:
                save_receipt_ledger(ledger, _RECEIPT_LEDGER_PATH, write_json=atomic_write_json)
            except (OSError, ValueError, TypeError) as exc:
                # The card and the pre-committed claim are already durable, so the
                # receipt stays applied; recovery finalizes the claim on next load.
                LOGGER.warning("Receipt %s committed to the card but the ledger finalize failed: %s",
                               ledger_key, exc)
            result = {
                "status": "applied",
                "reason": ("ignored: " + ", ".join(ignored)) if ignored else "",
                "ignored": ignored,
                "updated_nodes": list(dict.fromkeys(updated_nodes)),
            }
            try:
                atomic_write_text(PROJECTS_MD, render_projects_markdown(doc))
            except (OSError, ValueError, TypeError) as exc:
                # Derived export only: never fail a card that is already committed.
                LOGGER.warning("Derived Markdown export failed after receipt commit: %s", exc)
    if sync_target:
        sync_source_back_async(sync_target)
    try:
        sync_projects_to_drive_async()
    except Exception as exc:
        LOGGER.warning("Receipt synced locally but Drive debounce failed: %s", exc)
        result["reason"] = (result["reason"] + "; " if result["reason"] else "") + f"drive sync failed: {exc}"
    return result


def _prune_idempotency(now=None):
    now = time.monotonic() if now is None else now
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
            time.monotonic() + _IDEMPOTENCY_TTL, dict(payload),
        )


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
    model_flags = agent_option_args(canon, model, effort, mode="headless")
    if canon == "Codex":
        return [bin_path, "exec", "--skip-git-repo-check", "-C", workspace_dir,
                *_FULL_ACCESS_FLAGS[canon], *model_flags, "-"], prompt
    if canon == "Antigravity":
        return [bin_path, *_FULL_ACCESS_FLAGS[canon], *model_flags], prompt
    if canon == "Claude":
        return [bin_path, "-p", "--output-format", "text", *model_flags], prompt
    if canon == "Gemini":
        return [bin_path, "--skip-trust", "-p", " ", "-o", "text", *model_flags], prompt
    if canon == "Cursor":
        return [bin_path, "--print", f"Please read and execute the task in {envelope_path}"], None
    if canon == "Kimi":
        return [bin_path, "--print", *model_flags], prompt
    if canon == "DeepSeek":
        return [bin_path, "--profile", "headless",
                "--patch", str(_write_access_patch(envelope_path.parent, False)),
                *model_flags, "--", prompt], None
    return [bin_path, *model_flags], prompt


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


def _write_envelope(dispatch_id: str, prompt: str, workspace_dir: str = "", *, project_id: str = "") -> Path:
    DISPATCH_ENVELOPES_DIR.mkdir(parents=True, exist_ok=True)
    path = DISPATCH_ENVELOPES_DIR / f"{dispatch_id}.md"
    path.write_text(prompt, encoding="utf-8")
    if config.GOOGLE_ENABLED and config.DRIVE_ENABLED and not config.TEST_MODE:
        try:
            if not is_local_only_dispatch(project_id) and drive_layout.google_oauth.available("drive"):
                drive_layout.upload(path, "dispatch_logs")
        except Exception as exc:
            LOGGER.warning("Dispatch envelope %s could not be uploaded: %s", dispatch_id, exc)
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
            agents[name] = {"state": "unsupported", "command": "", "path": "", "reason": f"{name} 属于网页端助手，请使用复制任务包。"}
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


def _terminate_cli_tree(proc):
    """Kill a timed-out CLI process together with everything it spawned."""
    if os.name == "nt":
        terminate_windows_tree(proc.pid)
    else:
        os.killpg(proc.pid, signal.SIGKILL)


def _run_local_cli_worker(
    dispatch_id: str,
    cmd: List[str],
    stdin_text: Optional[str],
    workspace_dir: str,
    timeout: int = 300,
    *,
    project_id: str = "",
    node_ids=(),
    actor: str = "Agent",
    environment=None,
    run=None,
) -> None:
    started = workbench_now().isoformat(timespec="seconds")
    _write_run_state(dispatch_id, {
        "dispatch_id": dispatch_id, "adapter": "local_cli", "state": "running",
        "started_at": started, "finished_at": "", "exit_code": None, "output": "", "error": "",
    })
    try:
        env = os.environ.copy() if environment is None else environment.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                   else {"start_new_session": True})
        with (run.lock if run else nullcontext()):
            if run and run.interrupted:
                return
            proc = subprocess.Popen(
                cmd, cwd=workspace_dir, env=env,
                stdin=subprocess.PIPE if stdin_text is not None else None,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", **options,
            )
            if run:
                run.process = proc
        try:
            out, err = proc.communicate(input=stdin_text, timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            try:
                _terminate_cli_tree(proc)
            except (OSError, subprocess.SubprocessError) as exc:
                LOGGER.warning("Cannot terminate timed-out local CLI tree %s: %s", dispatch_id, exc)
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    out, err = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    for stream in (proc.stdout, proc.stderr):
                        try:
                            stream.close()
                        except (AttributeError, OSError, ValueError):
                            pass
                    out, err = "", "timed-out process tree did not exit"
            rc = 124
        combined = (out or "").strip() or (err or "").strip()
        state = "interrupted" if run and run.interrupted else "done" if rc == 0 else "failed"
        receipt = parse_dispatch_receipt(combined)
        reconciliation = {"status": "skipped", "reason": "no structured receipt",
                          "ignored": [], "updated_nodes": []}
        if receipt and project_id and state != "interrupted":
            try:
                reconciliation = reconcile_dispatch_receipt(
                    project_id, receipt, selected_node_ids=node_ids,
                    session_id=dispatch_id, turn_index=1, actor=actor,
                )
            except (OSError, ValueError, TypeError) as exc:
                reconciliation = {"status": "failed", "reason": str(exc),
                                  "ignored": [], "updated_nodes": []}
                LOGGER.exception("Cannot reconcile receipt for local CLI dispatch %s", dispatch_id)
        elif receipt:
            reconciliation = {"status": "skipped", "reason": "no project_id",
                              "ignored": [], "updated_nodes": []}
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
            "receipt_reconciliation": reconciliation,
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
    finally:
        if run:
            try:
                if run.interrupted and run.process is None:
                    _write_run_state(dispatch_id, {
                        "dispatch_id": dispatch_id, "adapter": "local_cli", "state": "interrupted",
                        "started_at": started, "finished_at": workbench_now().isoformat(timespec="seconds"),
                        "output": "", "error": "",
                    })
            finally:
                run.finished.set()


def resolve_local_target(body: Dict[str, Any]) -> str:
    """Name the assistant a local-CLI dispatch would run, without side effects."""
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


def _apply_managed_account(cmd, agent, account):
    """Point a Codex command at a Workbench-managed home, and nothing else.

    ``MANAGED_FLAGS`` switches Codex to a file credential store and the openai
    provider. Those flags are Codex-specific: handing them to another assistant
    would rewrite how that assistant authenticates, so every other agent's
    command comes back untouched.
    """
    if agent != "Codex" or not account:
        return cmd
    from assistant_accounts import MANAGED_FLAGS
    from session_manager import _native_argv

    return _native_argv([cmd[0], *MANAGED_FLAGS, *cmd[1:]])


def send_local_cli_dispatch(body: Dict[str, Any], sessions=None) -> Tuple[int, Dict[str, Any]]:
    """Launch a local CLI assistant directly."""
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return 400, {"error": "prompt must be a non-empty string"}
    prompt = prompt.strip()
    agents = body.get("agents", [])
    if not isinstance(agents, list) or any(not isinstance(agent, str) for agent in agents):
        return 400, {"error": "agents must be a list of strings"}
    if TEST_MODE:
        return 403, {"error": "隔离测试实例禁用本机 CLI 派单"}

    target = resolve_local_target(body)
    if not target or target not in LOCAL_AGENTS:
        return 400, {"error": f"目标助手「{target or '未指定'}」不支持本机 CLI 直发，请改选本机助手或复制任务包。"}
    requested = resolve_local_agents(body)

    try:
        validate = sessions.validate_options_cached if sessions else resolve_agent_options
        model, effort = validate(target, body.get("model"), body.get("effort"))
    except (ValueError, RuntimeError) as exc:
        return 400, {"error": str(exc)}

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
    envelope = _write_envelope(dispatch_id, prompt, ws_dir, project_id=pid)
    cmd, stdin_text = build_local_cli_command(target, bin_path, ws_dir, prompt, envelope, model=model, effort=effort)
    run = environment = None
    if sessions:
        account = sessions.accounts.active(target)
        try:
            cmd = _apply_managed_account(cmd, target, account)
        except (ValueError, OSError) as exc:
            return 400, {"error": str(exc)}
        if target == "Codex" and account:
            environment = sessions.accounts.environment(target, account)
        elif target == "DeepSeek":
            environment = sessions.endpoints.environment(environment)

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
    if sessions and sessions.switchable(target):
        # Every assistant whose account or endpoint a switch can change has to be
        # in the stop set, DeepSeek included.
        runs = sessions.accounts.runs
        for key in list(runs):
            if runs[key].finished.is_set():
                del runs[key]
        run = SimpleNamespace(lock=threading.Lock(), process=None, interrupted=False,
                              finished=threading.Event(), terminate=_terminate_cli_tree, agent=target)
        runs[dispatch_id] = run
    threading.Thread(
        target=_run_local_cli_worker,
        args=(dispatch_id, cmd, stdin_text, ws_dir),
        kwargs={
            "project_id": rec.get("project_id") or "",
            "node_ids": rec.get("selected_node_ids") or (),
            "actor": target,
            "environment": environment,
            "run": run,
        },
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
    try:
        prompt, agents, dispatch_lists = _envelope_fields(body)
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

    pid = str(body.get("project_id") or "").strip()
    dispatch_id = f"DSP-{int(time.time() * 1000) % 10000000}-{uuid.uuid4().hex[:4]}"
    envelope = _write_envelope(dispatch_id, prompt, workspace["path"], project_id=pid)
    result = {"dispatch_id": dispatch_id, "adapter": "orca", "agent": target,
              "workspace_dir": workspace["path"], "envelope_path": str(envelope)}
    try:
        result["orca_launch"] = orca_dispatch.launch(target, selector, model, effort, focus, prompt, envelope)
    except orca_dispatch.OrcaError as exc:
        if exc.rejected:
            return 400, {"error": str(exc)}
        result["error"] = f"{exc} 启动结果待确认，请先在 Orca 中检查。"
    try:
        record_dispatch_history({
            "id": dispatch_id, "channel": "orca", "project_id": pid,
            "project_name": body.get("project_name"), "category": body.get("category"),
            "agents": [canonical_agent_name(agent) for agent in agents] or [target],
            "lead_agent": target, "workspace_dir": workspace["path"], "final_prompt": prompt,
            "generated_prompt": body.get("generated_prompt"), "source": "orca_send",
            "orca": {"worktree": selector, "agent_id": orca_dispatch.AGENT_IDS[target],
                     "model": model, "effort": effort, "focus": focus,
                     "launch": result.get("orca_launch"), "error": result.get("error", "")},
            **dispatch_lists,
        })
    except OSError:
        LOGGER.exception("Cannot record Orca dispatch %s", dispatch_id)
        result["error"] = "派单历史写入失败，请根据 Orca 会话及本地信封核对本次发送。"
    result["ok"] = "error" not in result
    return (200 if result["ok"] else 502), result


def build_deeplink_envelope(body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """Persist a workspace/runtime task envelope and return optional editor DeepLink."""
    try:
        prompt, agents, dispatch_lists = _envelope_fields(body)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    pid = str(body.get("project_id") or "").strip()
    ws_dir = str(body.get("workspace_dir") or "").strip()
    dispatch_id = f"DSP-{int(time.time() * 1000) % 10000000}-{uuid.uuid4().hex[:4]}"
    envelope = _write_envelope(dispatch_id, prompt, ws_dir, project_id=pid)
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


def dispatch_unified(body: Dict[str, Any], sessions=None) -> Tuple[int, Dict[str, Any]]:
    """Route a dispatch request through the selected DispatchAdapter with client_key idempotency."""
    channel = str(body.get("channel") or "local_cli").strip()
    client_key = str(body.get("client_key") or "").strip()
    project_id = str(body.get("project_id") or "").strip()
    cache_key = (project_id, channel, client_key)
    if channel == "orca":
        with _ORCA_SEND_LOCK:
            if client_key and (cached := _cached_dispatch(cache_key)):
                return (200 if cached["ok"] else 502), cached
            status, payload = send_orca_dispatch(body, sessions)
            if client_key and status in (200, 502):
                _cache_dispatch(cache_key, payload)
            return status, payload
    if client_key and (cached := _cached_dispatch(cache_key)):
        return 200, cached

    if channel == "local_cli":
        target = resolve_local_target(body) if sessions else ""
        if sessions and target in LOCAL_AGENTS:
            with sessions.launch_admission(target, needs_provider=sessions.needs_provider_read(target)):
                status, payload = send_local_cli_dispatch(body, sessions)
        else:
            status, payload = send_local_cli_dispatch(body, sessions)
    elif channel in {"direct_chat", "deeplink"}:
        status, payload = build_deeplink_envelope(body)
    else:
        return 400, {"error": f"不支持的派单通道：{channel}"}

    if client_key and status in (200, 202) and payload.get("ok"):
        _cache_dispatch(cache_key, payload)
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
    if channel == "orca":
        orca = rec.get("orca") or {}
        launch = orca.get("launch")
        return 200, {"ok": True, "kind": channel, "state": "launched" if launch else "unknown",
                     "orca_launch": launch, "output": "", "warning": orca.get("error", "")}
    return 200, {"ok": True, "kind": channel, "state": "manual", "output": "", "warning": ""}


def get_adapters_snapshot() -> Dict[str, Any]:
    """Return availability snapshot for all DispatchAdapters."""
    return {
        "ok": True,
        "local_cli": probe_local_cli_agents(),
        "direct_chat": {"ok": True, "adapter": "direct_chat"},
        "deeplink_envelope": {"ok": True, "adapter": "deeplink_envelope"},
    }
