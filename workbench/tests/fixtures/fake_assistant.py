"""假助手：按真实 CLI 的事件形状输出 NDJSON，供内置执行器测试使用（不调用任何真实助手、模型或网络）。

用法：fake_assistant.py claude|codex [助手参数...]；行为由环境变量 FAKE_SCENARIO 决定：
  basic     一轮：思考、改文件、跑测试、结论
  hold      第一轮说完"开始"后等一条追加（Claude 经标准输入）再收尾；Codex 等同 basic
  slow      输出开场后一直睡眠，等被中断
  question  调用 ask_user 提问后结束
  fail      本轮失败（Claude 返回 is_error / Codex turn.failed）
FAKE_ASSISTANT_RECORD 指向的文件逐行记录每次启动的参数、工作目录与（Claude）MCP 配置内容。
"""

import json
import os
import re
import sys
import time

kind, args = sys.argv[1], sys.argv[2:]
scenario = os.environ.get("FAKE_SCENARIO", "basic")
MARKER = re.compile(r"\[\[(basic|hold|slow|question|fail)\]\]")


def pick(prompt):
    """提示词里的 [[场景]] 标记优先于环境变量，方便同一个服务里跑不同场景。"""
    global scenario
    if found := MARKER.search(prompt):
        scenario = found.group(1)


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


record = {"kind": kind, "argv": args, "cwd": os.getcwd()}
if "--tools=" in args or "--ignore-user-config" in args:
    record["empty_cwd"] = not os.listdir()
if "--mcp-config" in args:
    config = args[args.index("--mcp-config") + 1]
    if config.startswith("{"):
        record["mcp_config"] = json.loads(config)
    else:
        with open(config, encoding="utf-8") as handle:
            record["mcp_config"] = json.load(handle)
if os.environ.get("FAKE_ASSISTANT_RECORD"):
    with open(os.environ["FAKE_ASSISTANT_RECORD"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def claude_turn(prompt, session):
    if "--tools=" in args:
        emit({"type": "result", "is_error": False, "result": "claude fixture", "session_id": session})
        return
    pick(prompt)
    if scenario == "slow":
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "开始长任务"}]}})
        time.sleep(60)
    if scenario == "question":
        emit({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "q1", "name": "mcp__workbench__ask_user", "input": {"question": "用哪个分支？"}}]}})
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "已提问", "session_id": session})
        return
    if scenario == "fail":
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "出错了", "session_id": session})
        return
    emit({"type": "assistant", "message": {"content": [
        {"type": "thinking", "thinking": "先看看目录"},
        {"type": "text", "text": "收到：" + prompt[:30]},
        {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "src/app.py"}},
        {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pytest -q"}},
        {"type": "tool_use", "id": "t3", "name": "Read", "input": {"file_path": "README.md"}}]}})
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        {"type": "tool_result", "tool_use_id": "t2", "content": "3 passed"},
        {"type": "tool_result", "tool_use_id": "t3", "content": "readme"}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "完成：" + prompt[:30], "session_id": session})


def claude():
    session = args[args.index("--resume") + 1] if "--resume" in args else "claude-sess-1"
    first = sys.stdin.readline()
    if not first:
        return
    prompt = json.loads(first)["message"]["content"][0]["text"]
    pick(prompt)
    emit({"type": "system", "subtype": "init", "session_id": session, "permissionMode":
          "plan" if "plan" in args else "bypassPermissions", "tools": [], "model": "fake"})
    if scenario == "hold":
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "开始"}]}})
        extra = sys.stdin.readline()
        text = json.loads(extra)["message"]["content"][0]["text"] if extra else "(无追加)"
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "追加：" + text}]}})
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "收尾：" + text, "session_id": session})
    else:
        claude_turn(prompt, session)
    for line in sys.stdin:  # 同一进程里的后续轮次
        if line.strip():
            claude_turn(json.loads(line)["message"]["content"][0]["text"], session)


def codex():
    thread = args[args.index("resume") + 1] if "resume" in args and args.index("resume") + 1 < len(args) and not args[args.index("resume") + 1].startswith("-") else "codex-thread-1"
    prompt = sys.stdin.read()
    pick(prompt)
    emit({"type": "thread.started", "thread_id": thread})
    emit({"type": "turn.started"})
    if "--ignore-user-config" in args:
        emit({"type": "item.completed", "item": {"type": "agent_message", "text": "codex fixture"}})
        emit({"type": "turn.completed"})
        return
    if scenario == "slow":
        time.sleep(60)
    if scenario == "fail":
        emit({"type": "turn.failed", "error": {"message": "额度用完"}})
        sys.exit(1)
    emit({"type": "item.completed", "item": {"id": "i1", "type": "reasoning", "text": "想一想"}})
    if scenario == "question":
        emit({"type": "item.started", "item": {"id": "i2", "type": "mcp_tool_call", "server": "workbench", "tool": "ask_user",
                                               "arguments": {"question": "用哪个分支？"}, "status": "in_progress"}})
        emit({"type": "item.completed", "item": {"id": "i2", "type": "mcp_tool_call", "server": "workbench", "tool": "ask_user",
                                                 "arguments": {"question": "用哪个分支？"}, "status": "completed"}})
    else:
        emit({"type": "item.started", "item": {"id": "i3", "type": "command_execution", "command": "python -m pytest -q",
                                               "status": "in_progress"}})
        emit({"type": "item.completed", "item": {"id": "i3", "type": "command_execution", "command": "python -m pytest -q",
                                                 "aggregated_output": "2 passed", "exit_code": 0, "status": "completed"}})
        emit({"type": "item.completed", "item": {"id": "i4", "type": "file_change", "status": "completed",
                                                 "changes": [{"path": "src/app.py", "kind": "update"}]}})
    emit({"type": "item.completed", "item": {"id": "i5", "type": "agent_message", "text": "收到：" + prompt[:30]}})
    emit({"type": "turn.completed", "usage": {}})


claude() if kind == "claude" else codex()
