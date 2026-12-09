"""把各助手的逐行 JSON 输出转成统一的助手事件（Agent Event，ADR 0022）。

助手状态只来自结构化事件，从不解析终端文字。每个厂商一个解析器，输入一行文本，输出零到多个统一事件：

    session        助手报告了自己的会话编号（native_id），用于恢复
    turn_started   一轮开始
    thinking       思考
    message        助手发给用户的话
    tool_call      调用工具（tool、summary、call_id）
    tool_result    工具返回（call_id、ok、text）
    file_change    改动文件（paths、action）
    test           跑了测试（command、ok、text）
    question       向用户提问（text）
    turn_ended     一轮结束（ok、text；conclusion 即助手的最终结论）
    error          出错（text）

纯函数式：解析器只持有"工具调用编号到类别"的小表，用来把工具结果对回测试命令，不做任何输入输出。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

TEXT_LIMIT = 4000
RESULT_LIMIT = 600
SUMMARY_LIMIT = 300

_TEST_COMMAND = re.compile(
    r"(?i)(?:\bpytest\b|\bunittest\b|\bnpm\s+(?:run\s+)?test\b|\bpnpm\s+(?:run\s+)?test\b|\byarn\s+test\b"
    r"|\bvitest\b|\bjest\b|\bcargo\s+test\b|\bgo\s+test\b|\bdotnet\s+test\b|\bmvn\s+test\b"
    r"|\bgradle(?:w)?\s+test\b|\brun_all\.py\b|_test\.py\b)")
_CLAUDE_FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_CLAUDE_FILE_ACTIONS = {"Write": "write", "Edit": "edit", "MultiEdit": "edit", "NotebookEdit": "edit"}
SUPPORTED_AGENTS = ("Claude", "Codex", "Antigravity", "DeepSeek")


def _clip(value: Any, limit: int = TEXT_LIMIT) -> str:
    text = value if isinstance(value, str) else ("" if value is None else json.dumps(value, ensure_ascii=False))
    return text if len(text) <= limit else text[:limit] + "…"


def is_test_command(command: str) -> bool:
    return bool(_TEST_COMMAND.search(command or ""))


def is_question_tool(name: str) -> bool:
    return str(name or "").split("__")[-1].split(".")[-1] == "ask_user"


def _blocks_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    return ""


class EventParser:
    """一个运行里一个助手的有状态解析器；`feed(line)` 返回这一行产生的统一事件。"""

    def __init__(self, agent: str, *, response_limit: int = TEXT_LIMIT) -> None:
        if agent not in SUPPORTED_AGENTS:
            raise ValueError(f"内置执行器暂不支持 {agent}")
        self.agent = agent
        self.response_limit = response_limit
        self._calls: Dict[str, Dict[str, Any]] = {}
        self._last_message = ""

    def feed(self, line: str) -> List[Dict[str, Any]]:
        line = line.strip()
        if not line:
            return []
        try:
            raw = json.loads(line)
        except ValueError:
            return []  # 不是 JSON：不当作状态来源
        if not isinstance(raw, dict):
            return []
        parsers = {"Claude": self._claude, "Codex": self._codex,
                   "Antigravity": self._agy, "DeepSeek": self._dsh}
        return parsers[self.agent](raw)

    def _dsh(self, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = raw.get("type")
        if kind == "session":
            return [{"kind": "session", "native_id": str(raw.get("sessionId") or "")}]
        if kind == "status" and raw.get("phase") == "turn_start":
            return [{"kind": "turn_started"}]
        if kind in ("thinking", "text"):
            return [{"kind": "message" if kind == "text" else kind, "text": _clip(raw.get("text"))}]
        if kind == "tool_call":
            return self._structured_call(raw.get("callId"), raw.get("tool"), raw.get("input"))
        if kind == "tool_result":
            return [{"kind": "tool_result", "call_id": str(raw.get("callId") or ""),
                     "ok": raw.get("status") == "completed", "text": _clip(raw.get("result") or raw.get("error"), RESULT_LIMIT)}]
        if kind == "error":
            return [{"kind": "error", "text": _clip(raw.get("message"))}]
        if kind == "final":
            reason = raw.get("reason")
            reason = reason if isinstance(reason, dict) else {}
            error = reason.get("error")
            if isinstance(error, dict):
                text = ": ".join(str(error[key]) for key in ("code", "message") if error.get(key))
                return [{"kind": "turn_ended", "ok": False, "text": _clip(text)}]
            return [{"kind": "turn_ended", "ok": reason.get("kind") not in ("error", "cancelled", "aborted"),
                     "text": _clip(raw.get("text") or reason.get("kind"))}]
        return []

    def _agy(self, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        result = raw.get("result")
        if raw.get("id") == 3 and isinstance(result, dict):
            reason = result.get("stopReason")
            self._calls.clear()
            return [{"kind": "turn_ended", "ok": reason == "end_turn",
                     "text": self._last_message if reason == "end_turn" else _clip(reason or "ACP 缺少结束原因")}]
        params = raw.get("params")
        update = params.get("update") if isinstance(params, dict) else None
        if raw.get("method") != "session/update" or not isinstance(update, dict):
            return []
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            content = update.get("content")
            text = content.get("text") if isinstance(content, dict) and content.get("type") == "text" else None
            if not isinstance(text, str) or not text:
                return []
            if kind == "agent_message_chunk":
                if len(self._last_message) <= TEXT_LIMIT:
                    self._last_message = _clip(self._last_message + text)
                return [{"kind": "message", "text": _clip(text)}]
            return [{"kind": "thinking", "text": _clip(text)}]
        if kind not in ("tool_call", "tool_call_update"):
            return []
        call_id = str(update.get("toolCallId") or "")
        events = []
        if kind == "tool_call" and call_id not in self._calls:
            self._calls[call_id] = {}
            events.extend(self._structured_call(call_id, update.get("title"), update.get("rawInput")))
        status = update.get("status")
        if status in ("completed", "failed"):
            events.append({"kind": "tool_result", "call_id": call_id, "ok": status == "completed",
                           "text": _clip(update.get("rawOutput") or update.get("content"), RESULT_LIMIT)})
        return events

    @staticmethod
    def _structured_call(call_id: Any, name: Any, args: Any) -> List[Dict[str, Any]]:
        tool = str(name or "")
        call_id = str(call_id or "")
        if is_question_tool(tool):
            args = args if isinstance(args, dict) else {}
            return [{"kind": "question", "call_id": call_id, "text": _clip(args.get("question") or args.get("text"))}]
        return [{"kind": "tool_call", "call_id": call_id, "tool": tool, "summary": _clip(args, SUMMARY_LIMIT)}]

    # ------------------------------------------------------------ Claude Code

    def _claude(self, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = raw.get("type")
        if kind == "system" and raw.get("subtype") == "init":
            events = [{"kind": "session", "native_id": str(raw.get("session_id") or ""),
                       "text": str(raw.get("permissionMode") or ""), "model": str(raw.get("model") or "")}]
            return events + [{"kind": "turn_started"}]
        if kind == "assistant":
            return self._claude_assistant(raw.get("message") or {})
        if kind == "user":
            return self._claude_results(raw.get("message") or {})
        if kind == "result":
            ok = not raw.get("is_error")
            event = {"kind": "turn_ended", "ok": ok, "text": _clip(raw.get("result"), self.response_limit),
                     "native_id": str(raw.get("session_id") or "")}
            if not ok and raw.get("subtype"):
                event["reason"] = str(raw["subtype"])
            return [event]
        return []

    def _claude_assistant(self, message: Dict[str, Any]) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        content = message.get("content")
        if isinstance(content, str):
            return [{"kind": "message", "text": _clip(content)}] if content.strip() else []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and str(block.get("text") or "").strip():
                events.append({"kind": "message", "text": _clip(block["text"])})
            elif kind == "thinking" and str(block.get("thinking") or "").strip():
                events.append({"kind": "thinking", "text": _clip(block["thinking"])})
            elif kind == "tool_use":
                events.extend(self._claude_tool_use(block))
        return events

    def _claude_tool_use(self, block: Dict[str, Any]) -> List[Dict[str, Any]]:
        name, call_id = str(block.get("name") or ""), str(block.get("id") or "")
        args = block.get("input") if isinstance(block.get("input"), dict) else {}
        if is_question_tool(name):
            self._calls[call_id] = {"kind": "question"}
            return [{"kind": "question", "text": _clip(args.get("question") or args.get("text")), "call_id": call_id}]
        if name in _CLAUDE_FILE_TOOLS:
            path = str(args.get("file_path") or args.get("notebook_path") or args.get("path") or "")
            self._calls[call_id] = {"kind": "file"}
            return [{"kind": "file_change", "paths": [path] if path else [], "action": _CLAUDE_FILE_ACTIONS[name],
                     "tool": name, "call_id": call_id}]
        command = str(args.get("command") or "")
        if name == "Bash" and is_test_command(command):
            self._calls[call_id] = {"kind": "test", "command": command}
            return [{"kind": "tool_call", "tool": name, "summary": _clip(command, SUMMARY_LIMIT),
                     "call_id": call_id, "is_test": True}]
        self._calls[call_id] = {"kind": "tool"}
        summary = command or str(args.get("file_path") or args.get("pattern") or args.get("path")
                                 or args.get("url") or args.get("description") or "")
        return [{"kind": "tool_call", "tool": name, "summary": _clip(summary, SUMMARY_LIMIT), "call_id": call_id}]

    def _claude_results(self, message: Dict[str, Any]) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            call_id = str(block.get("tool_use_id") or "")
            ok = not block.get("is_error")
            text = _clip(_blocks_text(block.get("content")), RESULT_LIMIT)
            meta = self._calls.pop(call_id, {})
            if meta.get("kind") == "test":
                events.append({"kind": "test", "command": _clip(meta["command"], SUMMARY_LIMIT), "ok": ok,
                               "text": text, "call_id": call_id})
            elif meta.get("kind") not in {"file", "question"} or not ok:
                events.append({"kind": "tool_result", "call_id": call_id, "ok": ok, "text": text})
        return events

    # ------------------------------------------------------------ Codex

    def _codex(self, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = raw.get("type")
        if kind == "thread.started":
            return [{"kind": "session", "native_id": str(raw.get("thread_id") or "")}]
        if kind == "turn.started":
            return [{"kind": "turn_started"}]
        if kind == "turn.completed":
            return [{"kind": "turn_ended", "ok": True, "text": self._last_message}]
        if kind == "turn.failed":
            error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
            return [{"kind": "turn_ended", "ok": False, "text": _clip(error.get("message") or "本轮失败")}]
        if kind == "error":
            return [{"kind": "error", "text": _clip(raw.get("message"))}]
        if kind in {"item.started", "item.updated", "item.completed"} and isinstance(raw.get("item"), dict):
            return self._codex_item(kind.split(".")[1], raw["item"])
        return []

    def _codex_item(self, phase: str, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind, call_id = item.get("type"), str(item.get("id") or "")
        if kind == "reasoning":
            text = str(item.get("text") or "").strip()
            return [{"kind": "thinking", "text": _clip(text)}] if phase == "completed" and text else []
        if kind == "agent_message":
            text = str(item.get("text") or "").strip()
            if phase == "completed" and text:
                self._last_message = _clip(text, self.response_limit)
                return [{"kind": "message", "text": _clip(text)}]
            return []
        if kind == "error":
            return [{"kind": "error", "text": _clip(item.get("message"))}] if phase == "completed" else []
        if kind == "file_change":
            if phase != "completed":
                return []
            changes = [c for c in item.get("changes") or [] if isinstance(c, dict) and c.get("path")]
            actions = {str(c.get("kind") or "") for c in changes}
            action = (actions.pop() if len(actions) == 1 else "edit") or "edit"
            return [{"kind": "file_change", "paths": [str(c["path"]) for c in changes], "action": action,
                     "tool": "apply_patch", "call_id": call_id, "ok": item.get("status") != "failed"}]
        if kind == "command_execution":
            return self._codex_command(phase, item, call_id)
        if kind == "mcp_tool_call":
            return self._codex_mcp(phase, item, call_id)
        if kind == "web_search" and phase == "started":
            return [{"kind": "tool_call", "tool": "web_search", "summary": _clip(item.get("query"), SUMMARY_LIMIT),
                     "call_id": call_id}]
        return []

    def _codex_command(self, phase: str, item: Dict[str, Any], call_id: str) -> List[Dict[str, Any]]:
        command = str(item.get("command") or "")
        test = is_test_command(command)
        events: List[Dict[str, Any]] = []
        if call_id not in self._calls:
            self._calls[call_id] = {"kind": "test" if test else "tool"}
            events.append({"kind": "tool_call", "tool": "shell", "summary": _clip(command, SUMMARY_LIMIT),
                           "call_id": call_id, **({"is_test": True} if test else {})})
        if phase == "completed":
            self._calls.pop(call_id, None)
            ok = item.get("exit_code") in (0, None) and item.get("status") != "failed"
            text = _clip(item.get("aggregated_output"), RESULT_LIMIT)
            events.append({"kind": "test", "command": _clip(command, SUMMARY_LIMIT), "ok": ok, "text": text,
                           "call_id": call_id} if test else
                          {"kind": "tool_result", "call_id": call_id, "ok": ok, "text": text})
        return events

    def _codex_mcp(self, phase: str, item: Dict[str, Any], call_id: str) -> List[Dict[str, Any]]:
        tool = str(item.get("tool") or "")
        name = f"{item.get('server')}.{tool}" if item.get("server") else tool
        args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        events: List[Dict[str, Any]] = []
        if call_id not in self._calls:
            self._calls[call_id] = {"kind": "mcp"}
            if is_question_tool(tool):
                events.append({"kind": "question", "text": _clip(args.get("question") or args.get("text")),
                               "call_id": call_id})
            else:
                events.append({"kind": "tool_call", "tool": name,
                               "summary": _clip(json.dumps(args, ensure_ascii=False) if args else "", SUMMARY_LIMIT),
                               "call_id": call_id})
        if phase == "completed":
            self._calls.pop(call_id, None)
            if not is_question_tool(tool) or item.get("status") == "failed":
                result = item.get("result") or item.get("error")
                events.append({"kind": "tool_result", "call_id": call_id, "ok": item.get("status") != "failed",
                               "text": _clip(result, RESULT_LIMIT)})
        return events
