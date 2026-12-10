"""助手连接的 HTTP 处理（ADR 0039）：读取各助手的连接状态，以及用户点击后的安装/更新/移除/撤销令牌。"""

from __future__ import annotations

from typing import Any, Dict

import assistant_connections as connections
from config import LOGGER


class ConnectionRoutes:
    def handle_assistant_connections(self) -> None:
        try:
            self.send_json(200, connections.overview())
        except connections.AssistantConnectionError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except OSError:
            LOGGER.exception("Unable to read assistant connections")
            self.send_json(500, {"error": "暂时无法读取助手的连接状态"})

    def handle_assistant_connection_action(self, body: Dict[str, Any]) -> None:
        agent, action = body.get("agent"), body.get("action")
        if not isinstance(agent, str) or not isinstance(action, str):
            self.send_json(400, {"error": "请指明助手和操作"})
            return
        # 写助手的配置文件必须是用户明确确认过的一次点击；缺省或不是 true 一律不写。
        if action in {"install", "regenerate", "remove", "remove_legacy"} and body.get("confirm") is not True:
            self.send_json(400, {"error": "需要用户确认后才会修改助手的配置文件"})
            return
        try:
            result = connections.perform(agent, action, regenerate=body.get("regenerate") is True)
        except connections.AssistantConnectionError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except OSError:
            LOGGER.exception("Assistant connection action failed: %s %s", agent, action)
            self.send_json(500, {"error": "写入助手的配置文件失败，请确认文件没有被占用"})
        else:
            self.send_json(200, {"ok": True, **result})
