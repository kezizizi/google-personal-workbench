"""工作台工具的本机回环客户端（ADR 0023）：MCP 服务器和内部工具命令共用。

只做一件事：带着派单授权令牌向运行中的工作台发 POST /api/tools/call。不导入存储或配置，
不读写任何数据文件；工作台没有运行时明确报错，绝不绕过去直接写文件。
"""

from __future__ import annotations

import json
import os
import socket
import sys
import uuid
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ENV_PORT = "WORKBENCH_PORT"
ENV_TOKEN = "WORKBENCH_GRANT_TOKEN"
ENV_SCOPES = "WORKBENCH_TOOL_SCOPES"  # 逗号分隔的授权范围，决定 MCP 服务器列出哪些工具；缺省为通用派单范围
DEFAULT_PORT = 19065
OFFLINE_MESSAGE = ("工作台没有运行（无法连接 127.0.0.1:{port}）。工具调用只能经运行中的工作台生效，"
                   "不会直接写文件；请先启动工作台再重试。")


class ClientError(Exception):
    def __init__(self, message: str, code: str = "client_error"):
        super().__init__(message)
        self.code = code


def resolve_connection(port: Optional[int] = None, token: Optional[str] = None) -> tuple[int, str]:
    port = port or int(os.environ.get(ENV_PORT) or DEFAULT_PORT)
    token = token or os.environ.get(ENV_TOKEN, "")
    if not token:
        raise ClientError("缺少派单授权令牌：请设置 WORKBENCH_GRANT_TOKEN 或传入 --token", "invalid_grant")
    return port, token


def call_tool(name: str, arguments: Dict[str, Any], *, port: Optional[int] = None, token: Optional[str] = None,
              call_id: str = "", timeout: float = 30.0) -> Dict[str, Any]:
    """调用一个工作台工具，返回工具结果；失败抛 ClientError（code 为工作台给出的错误码）。

    调用编号缺省时自动生成并在传输重试时复用，所以一次连接中断后的重试也只会生效一次。
    """
    port, token = resolve_connection(port, token)
    call_id = call_id or uuid.uuid4().hex
    payload = json.dumps({"name": name, "arguments": arguments, "call_id": call_id}, ensure_ascii=False).encode("utf-8")
    opener = build_opener(ProxyHandler({}))
    last: Optional[Exception] = None
    for _ in range(2):
        request = Request(f"http://127.0.0.1:{port}/api/tools/call", data=payload, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        try:
            with opener.open(request, timeout=timeout) as response:
                body = json.load(response)
            return body.get("result")
        except HTTPError as exc:
            with exc:
                try:
                    body = json.load(exc)
                except ValueError:
                    body = {}
            raise ClientError(str(body.get("error") or f"工作台拒绝了调用：HTTP {exc.code}"),
                              str(body.get("code") or "http_error")) from exc
        except URLError as exc:
            if isinstance(exc.reason, (ConnectionRefusedError, socket.gaierror)):
                raise ClientError(OFFLINE_MESSAGE.format(port=port), "workbench_offline") from exc
            last = exc
        except (ConnectionError, TimeoutError, socket.timeout) as exc:
            if isinstance(exc, ConnectionRefusedError):
                raise ClientError(OFFLINE_MESSAGE.format(port=port), "workbench_offline") from exc
            last = exc
    raise ClientError(f"工作台没有及时响应：{last}", "workbench_unreachable")


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def _server_args(flag: str, script: str) -> List[str]:
    """打包版没有单独脚本，用主程序的 --mcp / --tool 开关；源码版直接指向脚本。"""
    if _frozen():
        return [flag]
    from pathlib import Path

    return [str(Path(__file__).resolve().with_name(script))]


def mcp_server_spec(token: str, port: int, scopes=None) -> Dict[str, Any]:
    """给助手启动命令临时带上的 MCP 服务器定义（不写进助手自己的配置文件）。

    scopes 只影响 MCP 服务器向助手列出哪些工具；真正的放行仍由工作台按令牌的授权范围判断。"""
    env = {ENV_PORT: str(port), ENV_TOKEN: token}
    if scopes:
        env[ENV_SCOPES] = ",".join(scopes)
    return {"command": sys.executable, "args": _server_args("--mcp", "workbench_mcp.py"), "env": env}


def tool_command(token: str, port: int) -> Dict[str, Any]:
    """内部工具命令的启动方式（Orca 派单里助手在自己的会话里运行）。"""
    return {"command": sys.executable, "args": _server_args("--tool", "workbench_tool.py"),
            "env": {ENV_PORT: str(port), ENV_TOKEN: token}}
