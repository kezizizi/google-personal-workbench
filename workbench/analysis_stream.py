"""Stream one model answer for WeChat analysis and fail with a named cause (ADR-0032).

The request has no wall-clock limit. It ends when the model finishes, an error
arrives, nothing has been received for the idle window, or the user cancels.
Any ``data:`` event counts as activity, reasoning tokens included, so a model
that is still thinking is never mistaken for a stalled one. SSE comment lines
(``: keep-alive``) are not data and do not count.
"""

from __future__ import annotations

import json
import queue
import threading
import urllib.error
import urllib.request

import collect_deadline
import workbench_runtime
from llm_protocol import ModelReply, _tool_call, provider_error, tool_rejection, tools_rejected

CONNECTION, HTTP, PROVIDER, TRUNCATED, FILTERED = "connection", "http", "provider", "truncated", "filtered"
EMPTY, NOT_JSON, IDLE, CANCELLED, EVIDENCE, CONFIG = "empty", "not_json", "idle", "cancelled", "evidence", "config"

CAUSE_TEXT = {
    CONNECTION: "无法连接模型服务或连接中断",
    HTTP: "模型服务返回了错误",
    PROVIDER: "模型服务返回了错误信息",
    TRUNCATED: "模型的回答被输出长度上限截断",
    FILTERED: "模型的回答被内容过滤拦下",
    EMPTY: "模型没有返回任何内容",
    NOT_JSON: "模型的回答不是约定的 JSON 格式",
    IDLE: "模型长时间没有任何输出",
    CANCELLED: "已取消分析",
    EVIDENCE: "模型给出的候选都对不上归档里的原文",
    CONFIG: "没有可用的模型",
}

DEFAULT_IDLE_SECONDS = 300
_SLICE_SECONDS = 0.5
_TRUNCATED_FINISH = {"length", "max_tokens", "max_output_tokens", "MAX_TOKENS", "model_context_window_exceeded"}
_FILTERED_FINISH = {"content_filter", "refusal", "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
                    "IMAGE_SAFETY"}


class AnalysisFailure(Exception):
    """A named, user-facing reason why the analysis stopped."""

    def __init__(self, cause, reason="", *, reply=None, body=""):
        self.cause = cause
        self.reason = str(reason or CAUSE_TEXT.get(cause, "分析失败"))
        self.reply = reply
        self.body = body
        super().__init__(self.reason)


class _Collector:
    """Accumulates one provider's stream events into text, tool calls, and a finish state."""

    def __init__(self):
        self.text = []
        self.reasoning = False
        self.finish = ""
        self.done = False
        self.finished = False

    def has_activity(self):
        return bool(self.text)

    def check_error(self, event, message):
        if message:
            raise AnalysisFailure(PROVIDER, f"{CAUSE_TEXT[PROVIDER]}：{_clip(message)}")

    def feed(self, event):  # pragma: no cover - overridden
        raise NotImplementedError

    def feed_whole(self, event):
        self.feed(event)
        self.finished = True

    def to_reply(self, model=""):
        return ModelReply("".join(self.text).strip())


def _clip(value, limit=300):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("\n", " ")[:limit]


def _error_message(error):
    if isinstance(error, dict):
        return error.get("message") or error.get("code") or json.dumps(error, ensure_ascii=False)
    return str(error) if error else ""


class _OpenAI(_Collector):
    def __init__(self):
        super().__init__()
        self._tool_calls = {}
        self._reasoning = []

    def has_activity(self):
        return bool(self.text or self._tool_calls)

    def feed(self, event):
        self.check_error(event, _error_message(event.get("error")))
        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, list):
                content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
            if content:
                self.text.append(content)
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                self.reasoning = True
                if isinstance(reasoning, str):
                    self._reasoning.append(reasoning)
            for pos, raw_call in enumerate(delta.get("tool_calls") or []):
                if not isinstance(raw_call, dict):
                    continue
                idx = raw_call.get("index", pos)
                entry = self._tool_calls.setdefault(idx, {
                    "id": "", "type": "function", "function": {"name": "", "arguments": ""},
                })
                if raw_call.get("id"):
                    entry["id"] = str(raw_call["id"])
                if raw_call.get("type"):
                    entry["type"] = str(raw_call["type"])
                fn = raw_call.get("function") or {}
                if fn.get("name"):
                    entry["function"]["name"] += str(fn["name"])
                if fn.get("arguments") is not None:
                    entry["function"]["arguments"] += str(fn["arguments"])
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
                self.finished = True

    def feed_whole(self, event):
        # A gateway that ignored stream:true answers with one plain body: message instead of delta.
        event = {**event, "choices": [{**choice, "delta": choice.get("message") or {},
                                       "finish_reason": choice.get("finish_reason") or "stop"}
                                      for choice in event.get("choices") or []]}
        self.feed(event)
        self.finished = True

    def to_reply(self, model=""):
        answer = "".join(self.text).strip()
        if self._tool_calls:
            calls = [self._tool_calls[idx] for idx in sorted(self._tool_calls)]
            message = {"role": "assistant", "content": answer or None, "tool_calls": calls}
            if self._reasoning:
                message["reasoning_content"] = "".join(self._reasoning)
            return ModelReply(answer, message=message)
        return ModelReply(answer)


class _Claude(_Collector):
    def __init__(self):
        super().__init__()
        self._blocks = {}

    def has_activity(self):
        return bool(self.text or any(b.get("type") == "tool_use" for b in self._blocks.values()))

    def feed(self, event):
        kind = event.get("type")
        if kind == "error":
            self.check_error(event, _error_message(event.get("error")) or "未知错误")
        elif kind == "content_block_start":
            idx = event.get("index", len(self._blocks))
            block = event.get("content_block") or {}
            btype = block.get("type")
            if btype == "tool_use":
                self._blocks[idx] = {
                    "type": "tool_use",
                    "id": str(block.get("id") or ""),
                    "name": str(block.get("name") or ""),
                    "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    "_parts": [],
                }
            elif btype == "text":
                self._blocks[idx] = {"type": "text", "text": str(block.get("text") or "")}
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            idx = event.get("index")
            if delta.get("type") == "text_delta" and delta.get("text"):
                self.text.append(delta["text"])
                if idx in self._blocks and self._blocks[idx].get("type") == "text":
                    self._blocks[idx]["text"] += delta["text"]
            elif delta.get("type") == "thinking_delta":
                self.reasoning = True
            elif delta.get("type") == "input_json_delta" and idx in self._blocks:
                self._blocks[idx].setdefault("_parts", []).append(str(delta.get("partial_json") or ""))
        elif kind == "message_delta":
            reason = (event.get("delta") or {}).get("stop_reason")
            if reason:
                self.finish = reason
        elif kind == "message_stop":
            self.done = True
            self.finished = True

    def feed_whole(self, event):
        if event.get("type") == "message" or "content" in event:
            for idx, block in enumerate(event.get("content") or []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    txt = block.get("text", "")
                    if txt:
                        self.text.append(txt)
                    self._blocks[idx] = {"type": "text", "text": txt}
                elif block.get("type") == "tool_use":
                    self._blocks[idx] = {
                        "type": "tool_use",
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    }
            self.finish = event.get("stop_reason") or ""
            self.finished = True
        else:
            self.feed(event)

    def to_reply(self, model=""):
        answer = "".join(self.text).strip()
        blocks = []
        calls = []
        for idx in sorted(self._blocks):
            block = dict(self._blocks[idx])
            parts = block.pop("_parts", None)
            if block.get("type") == "tool_use":
                if parts:
                    raw = "".join(parts).strip()
                    if raw:
                        try:
                            parsed = json.loads(raw)
                            if isinstance(parsed, dict):
                                block["input"] = parsed
                        except json.JSONDecodeError:
                            pass
                calls.append(_tool_call(block["id"], block["name"], block.get("input") or {}))
            blocks.append(block)
        if calls:
            return ModelReply(answer, message={
                "role": "assistant", "content": answer, "tool_calls": calls, "_claude_content": blocks,
            })
        return ModelReply(answer)


class _Gemini(_Collector):
    def __init__(self):
        super().__init__()
        self._parts = []

    def has_activity(self):
        return bool(self.text or any("functionCall" in part for part in self._parts))

    def feed(self, event):
        self.check_error(event, _error_message(event.get("error")))
        block = (event.get("promptFeedback") or {}).get("blockReason")
        if block:
            self.finish = "SAFETY"
        for candidate in event.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("thought"):
                    self.reasoning = True
                else:
                    if part.get("text"):
                        self.text.append(part["text"])
                    if "functionCall" in part or part.get("text"):
                        self._parts.append(part)
            if candidate.get("finishReason"):
                self.finished = True
                if candidate["finishReason"] != "STOP":
                    self.finish = candidate["finishReason"]

    def to_reply(self, model=""):
        import uuid
        answer = "".join(self.text).strip()
        calls = []
        for part in self._parts:
            if "functionCall" in part:
                call = part["functionCall"]
                calls.append(_tool_call(call.get("id") or f"gemini_{uuid.uuid4().hex}", call["name"], call.get("args", {})))
        if calls:
            return ModelReply(answer, message={
                "role": "assistant", "content": answer, "tool_calls": calls,
                "_gemini_parts": self._parts, "_gemini_model": model,
            })
        return ModelReply(answer)


PROTOCOLS = {"openai": _OpenAI, "claude": _Claude, "gemini": _Gemini}


def _sse_events(response, put, aborted, plain=None):
    """Read the body line by line; hand every ``data:`` payload to ``put``."""
    for raw in response:
        if aborted.is_set():
            return
        line = raw.decode("utf-8", errors="replace").strip()
        if line.startswith("data:"):
            put(("data", line[5:].strip()))
        elif line and not line.startswith((":", "event:", "id:", "retry:")) and plain is not None and sum(map(len, plain)) < 1000000:
            plain.append(line)


def _open_request(opener, request, timeout):
    if isinstance(opener, urllib.request.OpenerDirector):
        return opener.open(request, timeout=timeout)
    return opener(request, timeout=timeout)


def _reader(opener, request, put, aborted, holder):
    try:
        with _open_request(opener, request, _SOCKET_SLACK_SECONDS + holder["idle"]) as response:
            holder["response"] = response
            if aborted.is_set():
                return
            plain = []
            _sse_events(response, put, aborted, plain)
        put(("end", "".join(plain)))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")
        except OSError:
            body = ""
        finally:
            exc.close()
        put(("http", (exc.code, body)))
    except BaseException as exc:  # noqa: BLE001 - reported to the caller as a connection failure
        put(("error", exc))


_SOCKET_SLACK_SECONDS = 30


def _http_failure(code, body):
    error = provider_error(code, body)
    detail = str(error)
    if code >= 500:
        detail = f"模型服务暂时异常（HTTP {code}）"
        error = ModelReply(detail, error_kind=error.error_kind)
    return AnalysisFailure(HTTP, detail, reply=error, body=body)


def stream_reply(protocol, endpoint, headers, payload, *, idle_seconds=DEFAULT_IDLE_SECONDS, cancel=None,
                 on_event=None, opener=None, has_tools=False, model=""):
    """Send one streaming request and return a ModelReply, or raise AnalysisFailure.

    ``on_event`` receives ``"reasoning"`` or ``"text"`` as tokens arrive so the caller can show a stage.
    """
    from onboarding import provider_opener

    collector = PROTOCOLS[protocol]()
    opener = opener or provider_opener(endpoint).open
    request = urllib.request.Request(endpoint, json.dumps(payload).encode(), headers=headers, method="POST")
    events = queue.Queue()
    aborted = threading.Event()
    holder = {"idle": idle_seconds, "response": None}
    try:
        workbench_runtime.spawn("analysis-stream", _reader, opener, request, events.put, aborted, holder)
    except RuntimeError:
        raise AnalysisFailure(CONNECTION, "工作台正在关闭，请求已停止") from None
    clock = workbench_runtime.clock()
    last_activity = clock.monotonic()
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise AnalysisFailure(CANCELLED)
            collect_deadline.checkpoint()
            try:
                kind, value = events.get(timeout=_SLICE_SECONDS)
            except queue.Empty:
                if clock.monotonic() - last_activity > idle_seconds:
                    raise AnalysisFailure(IDLE, f"{CAUSE_TEXT[IDLE]}（超过 {int(idle_seconds)} 秒没有收到数据）") from None
                continue
            if kind == "http":
                code, body = value
                if has_tools:
                    error = provider_error(code, body)
                    if not error.error_kind and tools_rejected(code, body):
                        return tool_rejection()
                raise _http_failure(code, body)
            if kind == "error":
                raise AnalysisFailure(CONNECTION, _connection_reason(value))
            if kind == "end":
                if value and not collector.has_activity() and not collector.finished:
                    try:
                        whole = json.loads(value)
                    except json.JSONDecodeError:
                        whole = None
                    if isinstance(whole, dict):
                        collector.feed_whole(whole)
                break
            if value == "[DONE]":
                collector.done = True
                break
            try:
                event = json.loads(value)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            last_activity = clock.monotonic()
            before = len(collector.text), collector.has_activity()
            collector.feed(event)
            if on_event is not None:
                if len(collector.text) > before[0] or (collector.has_activity() and not before[1]):
                    on_event("text")
                elif collector.reasoning:
                    on_event("reasoning")
            if collector.done:
                break
    finally:
        aborted.set()
        response = holder.get("response")
        if response is not None:
            # Closing waits for the reader's buffer lock, which a silent server holds; never block the caller on it.
            try:
                workbench_runtime.spawn("analysis-stream-close", _close_quietly, response)
            except RuntimeError:
                pass
    if not (collector.done or collector.finished or collector.finish):
        raise AnalysisFailure(CONNECTION, f"{CAUSE_TEXT[CONNECTION]}：模型的回答没有收完就断开了")
    if collector.finish in _TRUNCATED_FINISH:
        raise AnalysisFailure(TRUNCATED, f"{CAUSE_TEXT[TRUNCATED]}（{collector.finish}）")
    if collector.finish in _FILTERED_FINISH:
        raise AnalysisFailure(FILTERED, f"{CAUSE_TEXT[FILTERED]}（{collector.finish}）")
    reply = collector.to_reply(model)
    if not reply and not reply.tool_calls:
        raise AnalysisFailure(EMPTY)
    return reply


def stream_text(protocol, endpoint, headers, payload, *, idle_seconds=DEFAULT_IDLE_SECONDS, cancel=None,
                on_event=None, opener=None):
    """Send one streaming request and return the full answer text, or raise AnalysisFailure."""
    return str(stream_reply(
        protocol, endpoint, headers, payload,
        idle_seconds=idle_seconds, cancel=cancel, on_event=on_event, opener=opener,
    ))


def _close_quietly(response):
    try:
        response.close()
    except (OSError, ValueError):
        pass


def _connection_reason(exc):
    import socket
    import ssl

    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason if isinstance(exc.reason, BaseException) else exc
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "连接模型服务超时，请检查网络后重试"
    if isinstance(exc, ssl.SSLError):
        return "与模型服务建立安全连接失败，请检查网络或接口地址"
    if isinstance(exc, socket.gaierror):
        return "无法解析模型服务地址，请检查接口地址和网络"
    if isinstance(exc, ValueError):
        return "模型接口地址无效，请检查设置"
    return f"{CAUSE_TEXT[CONNECTION]}，请检查接口地址和网络"
