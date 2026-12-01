"""Translate chat messages and function calls at provider boundaries."""

import json
import re


class ModelReply(str):
    """Text-compatible reply carrying the assistant's native tool turn."""

    def __new__(cls, text, *, message=None, tools_supported=True):
        reply = super().__new__(cls, text)
        reply.message = message or {"role": "assistant", "content": text}
        reply.tool_calls = reply.message.get("tool_calls") or []
        reply.tools_supported = tools_supported
        return reply


def tools_rejected(code, body):
    return code in {400, 404, 422, 501} and re.search(
        r"(tool|function.?call)", body, re.I
    ) and re.search(
        r"not support|unsupported|not available|not (allowed|enabled|permitted)|"
        r"unrecognized|unknown (field|parameter)|extra inputs|tool_choice.*(invalid|unsupported)", body, re.I
    )


def provider_error(code):
    return {
        401: "模型认证失败，请检查 API 密钥",
        403: "模型服务拒绝请求，请检查密钥权限或账户额度",
        404: "模型接口或模型名称不存在",
        408: "模型请求超时",
        429: "模型限流或额度不足",
    }.get(code, f"模型服务返回 HTTP {code}") + f"（HTTP {code}）"


def tool_rejection():
    return ModelReply("当前模型不支持工具调用", tools_supported=False)


def chat_messages(prompt, messages):
    return messages if messages is not None else [{"role": "user", "content": prompt}]


def openai_payload(model, prompt, messages, tools):
    payload = {"model": model, "messages": [
        {k: v for k, v in message.items() if not k.startswith("_")}
        for message in chat_messages(prompt, messages)
    ]}
    if tools:
        payload["tools"] = tools
    return payload


def openai_reply(data):
    choices = data.get("choices") or []
    message = (choices[0].get("message") or {}) if choices else {}
    output = message.get("content") or ""
    if isinstance(output, list):
        output = "".join(str(part.get("text") or "") for part in output if isinstance(part, dict))
    turn = {key: message[key] for key in ("tool_calls", "reasoning_content") if message.get(key)}
    if turn.get("tool_calls"):
        return ModelReply(str(output).strip(), message={"role": "assistant", "content": output or None, **turn})
    return ModelReply(str(output).strip())


def _tool_call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def _group_tool_result(messages, blocks_key, block):
    if not messages or messages[-1]["role"] != "user":
        messages.append({"role": "user", blocks_key: []})
    messages[-1][blocks_key].append(block)


def claude_payload(model, prompt, messages, tools):
    payload = {"model": model, "max_tokens": 4096, "messages": []}
    system = []
    turns = payload["messages"]
    for message in chat_messages(prompt, messages):
        role, content = message["role"], message.get("content")
        if role == "system":
            system.append(content)
        elif role == "tool":
            _group_tool_result(turns, "content", {
                "type": "tool_result", "tool_use_id": message["tool_call_id"], "content": content})
        else:
            turns.append({"role": role, "content": message.get("_claude_content") or [
                {"type": "text", "text": content}]})
    if system:
        payload["system"] = "\n\n".join(system)
    if tools:
        payload["tools"] = [
            {"name": spec["name"], "description": spec.get("description", ""),
             "input_schema": spec["parameters"]} for spec in (tool["function"] for tool in tools)]
    return payload


def claude_reply(data):
    blocks = data.get("content") or []
    text = "\n".join(block["text"] for block in blocks if block.get("type") == "text").strip()
    calls = [_tool_call(block["id"], block["name"], block["input"])
             for block in blocks if block.get("type") == "tool_use"]
    return ModelReply(text, message={
        "role": "assistant", "content": text, "tool_calls": calls, "_claude_content": blocks})


def gemini_payload(prompt, messages, tools):
    payload = {"contents": []}
    system = []
    calls = {}
    turns = payload["contents"]
    for message in chat_messages(prompt, messages):
        role, content = message["role"], message.get("content")
        if role == "system":
            system.append({"text": content})
        elif role == "tool":
            call = calls[message["tool_call_id"]]
            response = {"name": call["name"], "response": {"result": content}}
            if call.get("id"):
                response["id"] = call["id"]
            _group_tool_result(turns, "parts", {"functionResponse": response})
        else:
            parts = message.get("_gemini_parts") or [{"text": content}]
            raw_calls = [part["functionCall"] for part in parts if "functionCall" in part]
            calls.update((call["id"], raw) for call, raw in zip(message.get("tool_calls") or [], raw_calls))
            turns.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    if system:
        payload["systemInstruction"] = {"parts": system}
    if tools:
        payload["tools"] = [{"functionDeclarations": [
            {"name": spec["name"], "description": spec.get("description", ""),
             "parametersJsonSchema": spec["parameters"]} for spec in (tool["function"] for tool in tools)
        ]}]
    return payload


def gemini_reply(data, model):
    candidates = data.get("candidates") or []
    parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
    text = "\n".join(part["text"] for part in parts if part.get("text") and not part.get("thought")).strip()
    calls = [_tool_call(call.get("id") or f"gemini_{index}", call["name"], call.get("args", {}))
             for index, call in enumerate(part["functionCall"] for part in parts if "functionCall" in part)]
    return ModelReply(text, message={
        "role": "assistant", "content": text, "tool_calls": calls, "_gemini_parts": parts, "_gemini_model": model})
