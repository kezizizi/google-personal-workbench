"""内部工具命令（ADR 0023）：Orca 派单里的助手在自己的会话中运行它来调用工作台工具。

    python workbench_tool.py list
    python workbench_tool.py call <工具名> [--args '<JSON对象>'] [--call-id <编号>]

令牌与端口取自环境变量 WORKBENCH_GRANT_TOKEN / WORKBENCH_PORT，也可用 --token / --port 传入。
结果以 JSON 打印到标准输出；失败时在标准错误输出 JSON 错误并以非零状态退出。命令不弹窗、不改任何配置。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

WORKBENCH_DIR = Path(__file__).resolve().parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from workbench_tool_client import ClientError, call_tool  # noqa: E402
from workbench_tools import mcp_tool_list, split_call_id  # noqa: E402


def _write(stream, value) -> None:
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")
    stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def _print(value) -> None:
    _write(sys.stdout, value)


def _fail(code: str, message: str, exit_code: int) -> int:
    _write(sys.stderr, {"ok": False, "code": code, "error": message})
    return exit_code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="workbench_tool", description="调用个人工作台的工具")
    parser.add_argument("--token", help="派单授权令牌（缺省取 WORKBENCH_GRANT_TOKEN）")
    parser.add_argument("--port", type=int, help="工作台端口（缺省取 WORKBENCH_PORT）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="列出可用工具")
    call = sub.add_parser("call", help="调用一个工具")
    call.add_argument("name")
    call.add_argument("--args", default="{}", help="JSON 对象形式的参数")
    call.add_argument("--call-id", default="", help="调用编号；重试时带上同一个编号，只会生效一次")
    options = parser.parse_args(argv)
    if options.command == "list":
        _print({"tools": mcp_tool_list()})
        return 0
    try:
        arguments = json.loads(options.args)
        if not isinstance(arguments, dict):
            raise ValueError
    except ValueError:
        return _fail("invalid_arguments", "--args 必须是 JSON 对象", 2)
    try:
        arguments, inline_id = split_call_id(arguments)
        result = call_tool(options.name, arguments, port=options.port, token=options.token,
                           call_id=options.call_id or inline_id)
    except ClientError as exc:
        return _fail(exc.code, str(exc), 1)
    except Exception as exc:  # 参数形状错误等
        return _fail(getattr(exc, "code", "tool_error"), str(exc), 1)
    _print({"ok": True, "result": result})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
