"""Built-in pure-stdlib MCP Server (stdio JSON-RPC 2.0) for Personal Workbench.

Allows MCP-capable assistants (Cursor, VS Code, Claude Code, Codex, Antigravity)
to pull scoped dispatch context and write back card/step updates without
needing raw HTTP endpoints or browser CSRF tokens.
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

from action_graph import apply_node_updates, project_graph_to_legacy_fields  # noqa: E402
from config import (COMPILED, DATA_DIR, FROZEN, PORT, PROJECTS_JSON, PROJECTS_MD,
                    STATE_LOCK, WORKBENCH_PROFILE, workbench_now)  # noqa: E402
from dispatch_history import read_dispatch_history
from llm_service import build_scoped_dispatch_context  # noqa: E402
from storage import atomic_write_json, atomic_write_text, load_json, render_projects_markdown  # noqa: E402

TOOLS = [
    {
        "name": "list_action_cards",
        "description": "List active Action Cards from Personal Workbench.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_done": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "get_dispatch_context",
        "description": "Fetch a Dispatch record and its target Action Card by dispatch_id.",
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
        "description": "Update a single Action Graph step status/blocker without altering unselected steps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "node_id": {"type": "string"},
                "dispatch_id": {"type": "string"},
                "status": {"type": "string", "enum": ["todo", "in_progress", "done"]},
                "blocker": {"type": "string"},
            },
            "required": ["project_id", "node_id"],
        },
    },
    {
        "name": "append_card_progress",
        "description": "Append a progress line to an Action Card and mark it needs_verification.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "progress": {"type": "string"},
                "agent": {"type": "string"},
            },
            "required": ["project_id", "progress"],
        },
    },
]


def _tool_list_action_cards(args: Dict[str, Any]) -> Dict[str, Any]:
    include_done = bool(args.get("include_done"))
    doc = load_json(PROJECTS_JSON) if PROJECTS_JSON.exists() else {"projects": []}
    cards = []
    for p in doc.get("projects", []):
        st = p.get("status", "")
        if not include_done and st in {"done", "archived", "deprecated"}:
            continue
        cards.append({
            "id": p.get("id", ""),
            "name": p.get("name", ""),
            "status": st,
            "goal": p.get("goal", ""),
            "workspace_dir": p.get("workspace_dir", ""),
            "next_actions": p.get("next_actions", []),
            "blockers": p.get("blockers", []),
        })
    return {"cards": cards}


def _tool_get_dispatch_context(args: Dict[str, Any]) -> Dict[str, Any]:
    did = str(args.get("dispatch_id") or "").strip()
    rec = _find_dispatch(did)
    doc = load_json(PROJECTS_JSON) if PROJECTS_JSON.exists() else {"projects": []}
    card = next((p for p in doc.get("projects", []) if p.get("id") == rec.get("project_id")), None)
    if card is not None and rec.get("selected_node_ids"):
        card, _, error = build_scoped_dispatch_context(card, rec["selected_node_ids"])
        if error:
            raise ValueError(error)
    return {"dispatch": rec, "card": card}


def _find_dispatch(dispatch_id: str) -> Dict[str, Any]:
    rec = next((r for r in read_dispatch_history(limit=None) if r.get("id") == dispatch_id), None)
    if not rec:
        raise ValueError(f"Dispatch not found: {dispatch_id}")
    return rec


def _http_upsert(fields: Dict[str, Any]) -> Dict[str, Any] | None:
    """Return None only when the local server refuses the initial connection."""
    base = f"http://127.0.0.1:{PORT}"
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(base + "/api/health", timeout=3) as response:
            health = json.load(response)
    except URLError as exc:
        if isinstance(exc.reason, ConnectionRefusedError):
            return None
        raise
    if health.get("ok") is not True or health.get("profile") != WORKBENCH_PROFILE or health.get("port") != PORT:
        raise ValueError("Workbench health response does not match this MCP instance")
    with opener.open(base + "/", timeout=3) as response:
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
        with opener.open(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            error = json.load(exc).get("error")
        raise ValueError(error or f"Workbench write failed: HTTP {exc.code}") from exc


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
    result = {"ok": True, "project_id": pid, "node_id": nid}
    if _http_upsert({"id": pid, "node_updates": [update]}) is not None:
        return result
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        card = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
        if not card:
            raise ValueError(f"Action Card not found: {pid}")
        graph = apply_node_updates(
            card.get("action_graph"),
            [update],
            strict=True,
            fallback_next=card.get("next_actions"),
            fallback_blockers=card.get("blockers"),
        )
        card["action_graph"] = graph
        card["next_actions"], card["blockers"] = project_graph_to_legacy_fields(graph)
        doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
        atomic_write_json(PROJECTS_JSON, doc)
        atomic_write_text(PROJECTS_MD, render_projects_markdown(doc))
    return result


def _tool_append_card_progress(args: Dict[str, Any]) -> Dict[str, Any]:
    pid = str(args.get("project_id") or "").strip()
    prog = str(args.get("progress") or "").strip()
    agent = str(args.get("agent") or "Agent").strip()
    if not prog:
        raise ValueError("progress is required")
    line = f"[{agent}] {prog}"
    response = _http_upsert({"id": pid, "add_progress": line, "verify_progress": True})
    if response is not None:
        return {"ok": True, "project_id": pid, "status": response["project"]["status"]}
    with STATE_LOCK:
        doc = load_json(PROJECTS_JSON)
        card = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
        if not card:
            raise ValueError(f"Action Card not found: {pid}")
        stamp = workbench_now().strftime("%m-%d %H:%M")
        card.setdefault("completed", []).append(f"{stamp} {line}")
        if card.get("status") not in {"done", "archived"}:
            card["status"] = "needs_verification"
        doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
        atomic_write_json(PROJECTS_JSON, doc)
        atomic_write_text(PROJECTS_MD, render_projects_markdown(doc))
    return {"ok": True, "project_id": pid, "status": card["status"]}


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
                    "WORKBENCH_PROFILE": WORKBENCH_PROFILE,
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
