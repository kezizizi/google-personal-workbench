"""假助手：按真实 CLI 的事件形状输出 NDJSON，供内置执行器测试使用（不调用任何真实助手、模型或网络）。

用法：fake_assistant.py claude|codex|antigravity|deepseek [助手参数...]；行为由环境变量 FAKE_SCENARIO 决定：
  basic     一轮：思考、改文件、跑测试、结论
  hold      第一轮说完"开始"后等一条追加（Claude 经标准输入）再收尾；Codex 等同 basic
  slow      输出开场后一直睡眠，等被中断
  question  调用 ask_user 提问后结束
  fail      本轮失败（Claude 返回 is_error / Codex turn.failed）
  lead      （仅 Claude）作为主导：按提示词里的 FAKE_PLAN=[[助手, 分工指令], ...]（缺省两个）经 MCP 配置里的令牌
            向运行中的工作台调用 start_assignment，再 read_assignments（等待）并汇总结果；
            提示词带 FAKE_EXTRA 时多启动一个以验证上限；分工指令里带 [[场景]] 标记即可决定分工助手的行为
  nest      作为分工：尝试调用 start_assignment 与 end_dispatch，把工作台的拒绝原因写进消息
FAKE_ASSISTANT_RECORD 指向的文件逐行记录每次启动的参数、工作目录与（Claude）MCP 配置内容。
FAKE_ASSISTANT_GATE 可让 AGY 或 dsh 的第一轮等待文件出现后收尾。
"""

import json
import os
import re
import sys
import time
from pathlib import Path

kind, args = sys.argv[1], sys.argv[2:]
scenario = os.environ.get("FAKE_SCENARIO", "basic")
MARKER = re.compile(r"\[\[(basic|hold|slow|question|fail|lead|nest)\]\]")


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


def save_record(**details):
    if path := os.environ.get("FAKE_ASSISTANT_RECORD"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({**record, **details}, ensure_ascii=False) + "\n")


def tool(name, arguments):
    """经 MCP 配置里的令牌向运行中的工作台调用工具；返回结果或 {"error", "code"}。"""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    import workbench_tool_client as client

    env = record["mcp_config"]["mcpServers"]["workbench"]["env"]
    try:
        return client.call_tool(name, arguments, port=int(env["WORKBENCH_PORT"]), token=env["WORKBENCH_GRANT_TOKEN"])
    except client.ClientError as exc:
        return {"error": str(exc), "code": exc.code}


def call_event(name, arguments, result):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "w-" + name, "name": "mcp__workbench__" + name, "input": arguments}]}}


def lead_turn(prompt, session):
    found = re.search(r"FAKE_PLAN=(\[.*\])", prompt)
    plan = json.loads(found.group(1)) if found else [["Codex", "整理资料 [[basic]]"], ["Claude", "核验结果 [[basic]]"]]
    started = []
    for agent, instruction in plan:
        result = tool("start_assignment", {"agent": agent, "instruction": instruction})
        emit(call_event("start_assignment", {"agent": agent, "instruction": instruction}, result))
        started.append(result)
    if "FAKE_EXTRA" in prompt:
        extra = tool("start_assignment", {"agent": "Codex", "instruction": "超出上限 [[basic]]"})
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "额外分工：" + json.dumps(extra, ensure_ascii=False)}]}})
    outcome = tool("read_assignments", {"wait_seconds": 15})
    emit(call_event("read_assignments", {"wait_seconds": 15}, outcome))
    lines = [f"{row['agent']}:{row['state']}:{row['result']}" for row in (outcome.get("assignments") or [])]
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "汇总：" + " | ".join(lines),
          "session_id": session})


def nest_turn(session):
    attempts = {name: tool(name, args) for name, args in
                (("start_assignment", {"agent": "Codex", "instruction": "嵌套"}), ("end_dispatch", {}))}
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "嵌套尝试：" + json.dumps(attempts, ensure_ascii=False)}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "分工完成", "session_id": session})


def claude_turn(prompt, session):
    if "--tools=" in args:
        emit({"type": "result", "is_error": False, "result": "claude fixture", "session_id": session})
        return
    pick(prompt)
    if scenario == "lead":
        return lead_turn(prompt, session)
    if scenario == "nest":
        return nest_turn(session)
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
    save_record()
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
    save_record()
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


def wait_at_gate(resumed):
    if not resumed and (gate := os.environ.get("FAKE_ASSISTANT_GATE")):
        while not Path(gate).exists():
            time.sleep(0.03)


def deepseek():
    assert args[:3] == ["--profile", "headless", "--patch"] and args[-2:] == ["--", "-"]
    patch = json.loads(Path(args[3]).read_text(encoding="utf-8"))[0]["insert"][0]
    assert patch["name"] == "@deepseek-ai/dsh-mcp-client"
    assert patch["config"]["transport"] == "stdio"
    prompt = sys.stdin.read()
    resumed = "--session-id" in args
    session = args[args.index("--session-id") + 1] if resumed else "dsh-session"
    save_record(server=patch["config"], prompt=prompt)
    emit({"type": "session", "sessionId": session, "cwd": os.getcwd()})
    emit({"type": "status", "phase": "turn_start", "turn": 1})
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    wait_at_gate(resumed)
    reason = {"kind": "completed"}
    text = "完成"
    if scenario == "fail":
        reason = {"kind": "error", "error": {"code": "MISSING_CREDENTIAL", "message": "provider credential missing"}}
        text = ""
    else:
        emit({"type": "thinking", "text": "想一想"})
        emit({"type": "tool_call", "callId": "t1", "tool": "read_file", "input": {"path": "README.md"}})
        emit({"type": "tool_result", "callId": "t1", "status": "completed", "result": "readme"})
        emit({"type": "text", "text": text})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1})
    emit({"type": "status", "phase": "turn_end", "turn": 1, "reason": reason})
    emit({"type": "final", "sessionId": session, "reason": reason, "text": text})
    sys.exit(1 if scenario == "fail" else 0)


def antigravity():
    def request(method):
        req = json.loads(sys.stdin.readline())
        assert req["method"] == method
        return req

    def result(req, **fields):
        emit({"jsonrpc": "2.0", "id": req["id"], "result": fields})

    def update(update_kind, **fields):
        emit({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": "agy-session", "update": {"sessionUpdate": update_kind, **fields},
        }})

    assert args[:2] == ["acp", "--stdio"]
    init = request("initialize")
    assert init["params"]["protocolVersion"] == 1
    result(init, protocolVersion=1)
    setup = json.loads(sys.stdin.readline())
    method, params = setup["method"], setup["params"]
    assert method in ("session/new", "session/load")
    assert params["mcpServers"][0]["name"] == "workbench"
    resumed = method == "session/load"
    if resumed:
        assert params["sessionId"] == "agy-session"
        update("agent_message_chunk", content={"type": "text", "text": "历史消息"})
    result(setup, sessionId="agy-session", modes={"currentModeId": "default", "availableModes": [{"id": "plan"}]})
    mode = None
    if "--sandbox" in args:
        set_mode = request("session/set_mode")
        mode = set_mode["params"]["modeId"]
        result(set_mode)
    prompt = request("session/prompt")
    assert prompt["params"]["sessionId"] == "agy-session"
    if "--sandbox" in args:
        emit({"jsonrpc": "2.0", "id": 40, "method": "session/request_permission",
              "params": {"sessionId": "agy-session", "toolCall": {"toolCallId": "t1"},
                         "options": [{"optionId": "allow", "kind": "allow_once", "name": "Allow"}]}})
        permission = json.loads(sys.stdin.readline())
        assert permission["id"] == 40 and permission["result"]["outcome"] == {"outcome": "cancelled"}
    save_record(method=method, mode=mode, session=params, prompt=prompt["params"]["prompt"][0]["text"])
    update("agent_thought_chunk", content={"type": "text", "text": "想一想"})
    update("tool_call", toolCallId="t1", status="pending", title="Read README.md", kind="read")
    update("tool_call_update", toolCallId="t1", status="completed", rawOutput="readme")
    update("agent_message_chunk", content={"type": "text", "text": "完"})
    wait_at_gate(resumed)
    update("agent_message_chunk", content={"type": "text", "text": "成"})
    result(prompt, stopReason="end_turn")
    assert sys.stdin.read() == ""


{"claude": claude, "codex": codex, "antigravity": antigravity, "deepseek": deepseek}[kind]()
