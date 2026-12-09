"""Built-in pure-stdlib MCP Server (stdio JSON-RPC 2.0) for Personal Workbench.

Allows MCP-capable assistants (Codex, Claude Code, Antigravity, DeepSeek Harness)
to pull scoped dispatch context and write back card/step updates without
handling HTTP or CSRF tokens themselves.
"""

from __future__ import annotations

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, ProxyHandler, build_opener
import sys
from pathlib import Path
from typing import Any, Dict, List

WORKBENCH_DIR = Path(__file__).resolve().parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from config import COMPILED, DATA_DIR, FROZEN, PORT, RUNTIME_PROFILE  # noqa: E402
from dispatch_history import read_dispatch_history
from llm_service import build_scoped_dispatch_context  # noqa: E402
from store import NotFound, Store  # noqa: E402

TOOLS = [
    {
        "name": "list_action_cards",
        "description": "List active Action Cards from Personal Workbench. "
                       "单个行动步骤标题应控制在 60 字以内，优先使用精炼动宾短语，前端节点将按文字量自动伸缩。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_done": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "get_dispatch_context",
        "description": "Fetch a Dispatch record and its target Action Card by dispatch_id. "
                       "Also returns this dispatch's verification items (待核验) with their state; "
                       "a returned item carries return_reason, which you should read and address.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dispatch_id": {"type": "string"},
            },
            "required": ["dispatch_id"],
        },
    },
    {
        "name": "patch_action_step",
        "description": "Report a single Action Graph step status/blocker. The card is NOT changed directly: "
                       "the report becomes a verification item the user confirms or returns in the Inbox. "
                       "单个行动步骤标题应控制在 60 字以内，优先使用精炼动宾短语，前端节点将按文字量自动伸缩。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "node_id": {"type": "string"},
                "dispatch_id": {"type": "string"},
                "session_id": {"type": "string"},
                "agent": {"type": "string"},
                "status": {"type": "string", "enum": ["todo", "in_progress", "done"]},
                "blocker": {"type": "string"},
            },
            "required": ["project_id", "node_id"],
        },
    },
    {
        "name": "append_card_progress",
        "description": "Report a progress line for an Action Card. The card is NOT changed directly: "
                       "the report becomes a verification item the user confirms or returns in the Inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "progress": {"type": "string"},
                "agent": {"type": "string"},
                "dispatch_id": {"type": "string"},
                "session_id": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "in_progress", "blocked", "needs_verification", "done"]},
            },
            "required": ["project_id", "progress"],
        },
    },
]


def _tool_list_action_cards(args: Dict[str, Any]) -> Dict[str, Any]:
    include_done = bool(args.get("include_done"))
    cards = []
    for p in Store().list_card_contexts():
        st = p.get("status", "")
        if not include_done and st in {"done", "archived", "deprecated"}:
            continue
        cards.append({
            "id": p.get("id", ""),
            "name": p.get("name", ""),
            "status": st,
            "goal": p.get("goal", ""),
            "workspace_dir": p.get("workspace_dir", ""),
            "next_actions": p["next_actions"],
            "blockers": p["blockers"],
        })
    return {"cards": cards}


def _tool_get_dispatch_context(args: Dict[str, Any]) -> Dict[str, Any]:
    did = str(args.get("dispatch_id") or "").strip()
    rec = _find_dispatch(did)
    try:
        card = Store().get_card_context(str(rec.get("project_id") or ""))
    except NotFound:
        card = None
    if card is not None and rec.get("selected_node_ids"):
        card, _, error = build_scoped_dispatch_context(card, rec["selected_node_ids"])
        if error:
            raise ValueError(error)
    verifications = Store().list_verifications(dispatch_id=did)
    return {"dispatch": rec, "card": card, "verifications": verifications}


def _find_dispatch(dispatch_id: str) -> Dict[str, Any]:
    rec = next((r for r in read_dispatch_history(limit=None) if r.get("id") == dispatch_id), None)
    if not rec:
        raise ValueError(f"Dispatch not found: {dispatch_id}")
    return rec


def _open_workbench(opener, request, *, timeout):
    try:
        return opener.open(request, timeout=timeout)
    except (ConnectionRefusedError, URLError) as exc:
        if isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
            raise ValueError("工作台服务未启动或拒绝连接，禁止绕过 CSRF 直接写入。") from exc
        raise


def _submitted(response: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    verification = response.get("verification") or {}
    return {"ok": True, "pending_verification": True, "verification_id": verification.get("id", ""),
            "message": "已提交待核验：卡片尚未改动，用户在收件箱确认后才生效，被退回时原因会出现在 get_dispatch_context 里。",
            **extra}


def _http_upsert(fields: Dict[str, Any]) -> Dict[str, Any]:
    base = f"http://127.0.0.1:{PORT}"
    opener = build_opener(ProxyHandler({}))
    with _open_workbench(opener, base + "/api/health", timeout=3) as response:
        health = json.load(response)
    if health.get("ok") is not True or health.get("profile") != RUNTIME_PROFILE or health.get("port") != PORT:
        raise ValueError("Workbench health response does not match this MCP instance")
    with _open_workbench(opener, base + "/", timeout=3) as response:
        token = re.search(rb'<meta name="workbench-csrf" content="([^"]+)">', response.read())
    if token is None:
        raise ValueError("Workbench CSRF token missing")
    request = Request(
        base + "/api/projects/upsert",
        data=json.dumps({"action": "update", "actor": "agent", **fields}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-CSRF-Token": token[1].decode("ascii")},
        method="POST",
    )
    try:
        with _open_workbench(opener, request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            error = json.load(exc).get("error")
        raise ValueError(error or f"Workbench write failed: HTTP {exc.code}") from exc


def _origin(args: Dict[str, Any], dispatch_id: str) -> Dict[str, Any]:
    """回写来自谁：助手名、派单、来源会话（待核验条目和卡片动态里显示）。"""
    origin = {key: str(args[key]).strip() for key in ("agent", "session_id") if str(args.get(key) or "").strip()}
    if dispatch_id:
        origin["dispatch_id"] = dispatch_id
    return origin


def _tool_patch_action_step(args: Dict[str, Any]) -> Dict[str, Any]:
    pid = str(args.get("project_id") or "").strip()
    nid = str(args.get("node_id") or "").strip()
    dispatch_id = str(args.get("dispatch_id") or "").strip()
    if dispatch_id:
        rec = _find_dispatch(dispatch_id)
        if rec.get("project_id") != pid:
            raise ValueError("Dispatch belongs to a different Action Card")
        if rec.get("selected_node_ids") and nid not in rec["selected_node_ids"]:
            raise ValueError(f"Node is outside the dispatch scope: {nid}")
    update = {"id": nid, **{key: args[key] for key in ("status", "blocker") if key in args}}
    response = _http_upsert({"id": pid, "node_updates": [update], **_origin(args, dispatch_id)})
    return _submitted(response, project_id=pid, node_id=nid)


def _tool_append_card_progress(args: Dict[str, Any]) -> Dict[str, Any]:
    pid = str(args.get("project_id") or "").strip()
    prog = str(args.get("progress") or "").strip()
    if not prog:
        raise ValueError("progress is required")
    fields = {"id": pid, "add_progress": prog, **_origin(args, str(args.get("dispatch_id") or "").strip())}
    if args.get("status"):
        fields["status"] = args["status"]
    return _submitted(_http_upsert(fields), project_id=pid)


def handle_rpc(msg: Dict[str, Any]) -> Dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "personal-workbench", "version": "0.3.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        handlers = {
            "list_action_cards": _tool_list_action_cards,
            "get_dispatch_context": _tool_get_dispatch_context,
            "patch_action_step": _tool_patch_action_step,
            "append_card_progress": _tool_append_card_progress,
        }
        fn = handlers.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
        try:
            res = fn(args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def mcp_client_config() -> Dict[str, Any]:
    return {
        "mcpServers": {
            "personal-workbench": {
                "command": sys.executable,
                "args": ["--mcp"] if FROZEN or COMPILED else [str(Path(__file__).resolve())],
                "env": {
                    "WORKBENCH_DATA_DIR": str(DATA_DIR),
                    "WORKBENCH_PORT": str(PORT),
                },
            }
        }
    }


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
