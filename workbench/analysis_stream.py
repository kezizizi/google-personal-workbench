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

import workbench_runtime
from llm_protocol import provider_error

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

    def __init__(self, cause, reason=""):
        self.cause = cause
        self.reason = str(reason or CAUSE_TEXT.get(cause, "分析失败"))
        super().__init__(self.reason)


class _Collector:
    """Accumulates one provider's stream events into text and a finish state."""

    def __init__(self):
        self.text = []
        self.reasoning = False
        self.finish = ""
        self.done = False
        self.finished = False

    def check_error(self, event, message):
        if message:
            raise AnalysisFailure(PROVIDER, f"{CAUSE_TEXT[PROVIDER]}：{_clip(message)}")

    def feed(self, event):  # pragma: no cover - overridden
        raise NotImplementedError

    def feed_whole(self, event):
        self.feed(event)
        self.finished = True


def _clip(value, limit=300):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("\n", " ")[:limit]


def _error_message(error):
    if isinstance(error, dict):
        return error.get("message") or error.get("code") or json.dumps(error, ensure_ascii=False)
    return str(error) if error else ""


class _OpenAI(_Collector):
    def feed(self, event):
        self.check_error(event, _error_message(event.get("error")))
        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, list):
                content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
            if content:
                self.text.append(content)
            if delta.get("reasoning_content") or delta.get("reasoning"):
                self.reasoning = True
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
                self.finished = True

    def feed_whole(self, event):
        # A gateway that ignored stream:true answers with one plain body: message instead of delta.
        event = {**event, "choices": [{**choice, "delta": choice.get("message") or {},
                                       "finish_reason": choice.get("finish_reason") or "stop"}
                                      for choice in event.get("choices") or []]}
        self.feed(event)


class _Claude(_Collector):
    def feed(self, event):
        kind = event.get("type")
        if kind == "error":
            self.check_error(event, _error_message(event.get("error")) or "未知错误")
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                self.text.append(delta["text"])
            elif delta.get("type") == "thinking_delta":
                self.reasoning = True
        elif kind == "message_delta":
            reason = (event.get("delta") or {}).get("stop_reason")
            if reason:
                self.finish = reason
        elif kind == "message_stop":
            self.done = True
            self.finished = True

    def feed_whole(self, event):
        if event.get("type") == "message" or "content" in event:
            self.text.extend(block.get("text", "") for block in event.get("content") or []
                             if isinstance(block, dict) and block.get("type") == "text")
            self.finish = event.get("stop_reason") or ""
            self.finished = True
        else:
            self.feed(event)


class _Gemini(_Collector):
    def feed(self, event):
        self.check_error(event, _error_message(event.get("error")))
        block = (event.get("promptFeedback") or {}).get("blockReason")
        if block:
            self.finish = "SAFETY"
        for candidate in event.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                if part.get("thought"):
                    self.reasoning = True
                elif part.get("text"):
                    self.text.append(part["text"])
            if candidate.get("finishReason"):
                self.finished = True
                if candidate["finishReason"] != "STOP":
                    self.finish = candidate["finishReason"]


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


def _reader(opener, request, put, aborted, holder):
    try:
        with opener.open(request, timeout=_SOCKET_SLACK_SECONDS + holder["idle"]) as response:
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
    return AnalysisFailure(HTTP, detail)


def stream_text(protocol, endpoint, headers, payload, *, idle_seconds=DEFAULT_IDLE_SECONDS, cancel=None,
                on_event=None, opener=None):
    """Send one streaming request and return the full answer text, or raise AnalysisFailure.

    ``on_event`` receives ``"reasoning"`` or ``"text"`` as tokens arrive so the caller can show a stage.
    """
    from onboarding import provider_opener

    collector = PROTOCOLS[protocol]()
    opener = opener or provider_opener(endpoint)
    request = urllib.request.Request(endpoint, json.dumps(payload).encode(), headers=headers, method="POST")
    events = queue.Queue()
    aborted = threading.Event()
    holder = {"idle": idle_seconds, "response": None}
    try:
        workbench_runtime.spawn("analysis-stream", _reader, opener, request, events.put, aborted, holder)
    except RuntimeError:
        raise AnalysisFailure(CONNECTION, "工作台正在关闭，分析已停止") from None
    clock = workbench_runtime.clock()
    last_activity = clock.monotonic()
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise AnalysisFailure(CANCELLED)
            try:
                kind, value = events.get(timeout=_SLICE_SECONDS)
            except queue.Empty:
                if clock.monotonic() - last_activity > idle_seconds:
                    raise AnalysisFailure(IDLE, f"{CAUSE_TEXT[IDLE]}（超过 {int(idle_seconds)} 秒没有收到数据）") from None
                continue
            if kind == "http":
                raise _http_failure(*value)
            if kind == "error":
                raise AnalysisFailure(CONNECTION, _connection_reason(value))
            if kind == "end":
                if value and not collector.text and not collector.finished:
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
            before = len(collector.text), collector.reasoning
            collector.feed(event)
            if on_event is not None:
                if len(collector.text) > before[0]:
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
    answer = "".join(collector.text).strip()
    if not (collector.done or collector.finished or collector.finish):
        raise AnalysisFailure(CONNECTION, f"{CAUSE_TEXT[CONNECTION]}：模型的回答没有收完就断开了")
    if collector.finish in _TRUNCATED_FINISH:
        raise AnalysisFailure(TRUNCATED, f"{CAUSE_TEXT[TRUNCATED]}（{collector.finish}）")
    if collector.finish in _FILTERED_FINISH:
        raise AnalysisFailure(FILTERED, f"{CAUSE_TEXT[FILTERED]}（{collector.finish}）")
    if not answer:
        raise AnalysisFailure(EMPTY)
    return answer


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
