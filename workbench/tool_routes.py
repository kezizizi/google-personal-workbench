"""POST /api/tools/call：派单授权令牌认证的工具调用入口（ADR 0023）。"""

from __future__ import annotations

from typing import Any, Dict

from dispatch_grants import default_grants
from standing_grants import default_standing_grants, looks_like_token
from workbench_tools import CALL_ID_LIMIT, ToolError


def bearer_token(headers) -> str:
    value = headers.get("Authorization", "")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class ToolRoutes:
    def handle_tool_call(self, body: Dict[str, Any]) -> None:
        name, call_id = body.get("name"), body.get("call_id", "")
        if not isinstance(name, str) or not isinstance(call_id, str) or len(call_id) > CALL_ID_LIMIT:
            self.send_json(400, {"ok": False, "code": "invalid_arguments", "error": "请求需要 name 与文字形式的 call_id"})
            return
        try:
            from model_sources import call_conversation_tool
            token = bearer_token(self.headers)
            arguments = body.get("arguments") or {}
            result, handled = call_conversation_tool(token, name, arguments, call_id)
            if not handled and looks_like_token(token):
                result = default_standing_grants().execute(token, name, arguments, call_id)
            elif not handled:
                result = default_grants().execute(token, name, arguments, call_id)
        except ToolError as exc:
            self.send_json(exc.status, {"ok": False, "code": exc.code, "error": str(exc)})
            return
        self.send_json(200, {"ok": True, "result": result})
