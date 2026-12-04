"""Translate chat messages and function calls at provider boundaries."""

import json
import re
import uuid


class ModelReply(str):
    """Text-compatible reply carrying the assistant's native tool turn."""

    def __new__(cls, text, *, message=None, tools_supported=True, error_kind=""):
        reply = super().__new__(cls, text)
        reply.message = message or {"role": "assistant", "content": text}
        reply.tool_calls = reply.message.get("tool_calls") or []
        reply.tools_supported = tools_supported
        reply.error_kind = error_kind
        return reply


def tools_rejected(code, body):
    return code in {400, 404, 422, 501} and re.search(
        r"(tool|function.?call)", body, re.I
    ) and re.search(
        r"not support|unsupported|not available|not (allowed|enabled|permitted)|"
        r"unrecognized|unknown (field|parameter)|extra inputs|tool_choice.*(invalid|unsupported)", body, re.I
    )


_INVALID_KEY = re.compile(
    r"API_KEY_INVALID|invalid_api_key|API key not valid|invalid API key|missing API key|"
    r"incorrect API key|API key (?:is )?(?:invalid|missing)|API 密钥(?:无效|错误)",
    re.I,
)


def is_auth_failure(reply):
    if getattr(reply, "error_kind", "") == "auth":
        return True
    return bool(_INVALID_KEY.search(str(reply)) or re.search(
        r"(?:\bHTTP\s*|^\s*)(?:401|403)\b|尚未配置 API 密钥|(?:缺少|无效的?)\s*API\s*(?:密钥|Key)|"
        r"模型认证失败|请在设置中配置(?:可用的)?主力模型",
        str(reply), re.I,
    ))


def provider_error(code, body=""):
    bad_key = code == 400 and bool(_INVALID_KEY.search(body))
    text = {
        401: "模型认证失败，请检查 API 密钥",
        403: "模型服务拒绝请求，请检查密钥权限或账户额度",
        404: "模型接口或模型名称不存在",
        408: "模型请求超时",
        429: "模型限流或额度不足",
    }.get(code, "模型认证失败，请检查 API 密钥" if bad_key else "模型服务返回错误")
    return ModelReply(f"{text}（HTTP {code}）", error_kind="auth" if code in {401, 403} or bad_key else "")


def tool_rejection():
    return ModelReply("当前模型不支持工具调用", tools_supported=False)


def chat_messages(prompt, messages):
    return messages if messages is not None else [{"role": "user", "content": prompt}]


# 推理型模型默认会为每一片先想上几千个 token 再开口。照着格式抄候选这种活
# 不需要想：实测同一片内容，开着推理要 51~288 秒、隐藏推理 token 1156~4804，
# 关掉之后 0.6~12 秒、候选数量和字段质量不降。这个开关只给这类任务用。
NO_REASONING_FIELD = "reasoning_effort"
NO_REASONING_VALUE = "none"
# 只有明确说「不认识这个字段」才去掉重试；泛泛的 invalid_request / unsupported
# 可能是认证或别的错，照着重试等于白白多打一次请求，还把那错盖掉。
UNSUPPORTED_FIELD_HINTS = (
    "unknown parameter", "unknown field", "unrecognized parameter", "unrecognized field",
    "unsupported parameter", "unsupported field", "extra fields", "unexpected keyword",
    "未知参数", "不支持的参数", "无法识别的参数",
)


def rejects_request_field(body, field):
    """判断错误正文是不是在说「不认识这个字段」，用来决定要不要去掉它重试。"""
    text = str(body or "").lower()
    if field.lower() not in text:
        return False
    return any(hint in text for hint in UNSUPPORTED_FIELD_HINTS)


def openai_payload(model, prompt, messages, tools, no_reasoning=False):
    payload = {"model": model, "messages": [
        {k: v for k, v in message.items() if not k.startswith("_")}
        for message in chat_messages(prompt, messages)
    ]}
    if tools:
        payload["tools"] = tools
    if no_reasoning:
        payload[NO_REASONING_FIELD] = NO_REASONING_VALUE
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
    # Gemini may omit the wire ID. Use a unique internal ID for matching tool results.
    calls = [_tool_call(call.get("id") or f"gemini_{uuid.uuid4().hex}", call["name"], call.get("args", {}))
             for call in (part["functionCall"] for part in parts if "functionCall" in part)]
    return ModelReply(text, message={
        "role": "assistant", "content": text, "tool_calls": calls, "_gemini_parts": parts, "_gemini_model": model})
