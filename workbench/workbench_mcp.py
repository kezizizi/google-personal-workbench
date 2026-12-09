"""工作台 MCP 服务器（stdio JSON-RPC 2.0，纯标准库，ADR 0023）。

只是运行中工作台的薄客户端：工具表来自 workbench_tools（离线也能列出），调用经本机回环
POST /api/tools/call，凭派单授权令牌认证。令牌与端口由启动方通过环境变量带入。
工作台没运行时工具调用明确报错，不会直接写文件。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

WORKBENCH_DIR = Path(__file__).resolve().parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from workbench_tool_client import ClientError, call_tool  # noqa: E402
from workbench_tools import DISPATCH_SCOPES, SCOPE_ASSISTANT, mcp_tool_list, split_call_id  # noqa: E402


def _scopes():
    configured = [item for item in os.environ.get("WORKBENCH_TOOL_SCOPES", "").split(",") if item]
    return configured or DISPATCH_SCOPES


def _tools():
    scopes = _scopes()
    if scopes == [SCOPE_ASSISTANT]:
        # The parent registers the assistant tools. Keep this stdio process a loopback client.
        return json.loads(os.environ.get("WORKBENCH_MCP_TOOLS", "[]"))
    return mcp_tool_list(scopes)


def _error(msg_id, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_rpc(msg: Dict[str, Any], *, port=None, token=None) -> Dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
            "serverInfo": {"name": "personal-workbench", "version": "0.4.0"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _tools()}}
    if method == "tools/call":
        name = params.get("name")
        known = {tool["name"] for tool in _tools()}
        if name not in known:
            return _error(msg_id, -32601, f"Unknown tool: {name}")
        try:
            arguments, call_id = split_call_id(params.get("arguments") or {})
            result = call_tool(name, arguments, port=port, token=token, call_id=call_id)
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}}
        except Exception as exc:  # 工具失败作为 isError 结果交还给助手，而不是协议错误
            code = exc.code if isinstance(exc, ClientError) else "tool_error"
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                "isError": True, "content": [{"type": "text", "text": json.dumps(
                    {"error": str(exc), "code": code}, ensure_ascii=False)}]}}
    if msg_id is None:
        return None
    return _error(msg_id, -32601, f"Method not found: {method}")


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
        if not isinstance(req, dict):
            continue
        resp = handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
