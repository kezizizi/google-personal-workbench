"""
Gemini REST API / CLI 调用、Skills 初筛、派单 Prompt 生成与文本/微信候选卡分析。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import os
import re
import unicodedata
import socket
import ssl
import threading
import urllib.request
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
from config import (
    workbench_now,
    LOGGER,
    normalize_schedule_time,
    owner_name,
)
from config import TEST_MODE
from storage import normalize_name
from store import Store
import collect_deadline
from collect_deadline import (
    CollectionTimeout,
    call_transport,
    checkpoint,
    remaining,
)
from wechat_diagnostics import redact_error
import wechat_collect_runtime as collect_runtime
from llm_protocol import (
    ModelReply,
    NO_REASONING_FIELD,
    claude_payload,
    claude_reply,
    gemini_payload,
    gemini_reply,
    openai_payload,
    openai_reply,
    provider_error,
    rejects_request_field,
    tool_rejection,
    tools_rejected,
)
from dispatch_prompt import (
    build_scoped_dispatch_context,
    dispatch_skill_lines,
    prefilter_skills,
)
import workbench_runtime


_TIMEOUT_HINTS = ("超时", "timeout", "timed out")


def failure_kind(reason: Any) -> str:
    """把失败原因归成 timeout / other，供分析状态与界面区分展示。"""
    text = str(reason or "").lower()
    return "timeout" if any(hint in text for hint in _TIMEOUT_HINTS) else "other"


def _get_env_or_hkcu(var_names: Tuple[str, ...]) -> Optional[str]:
    for name in var_names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
                for name in var_names:
                    try:
                        val, _ = winreg.QueryValueEx(reg_key, name)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
                    except FileNotFoundError:
                        continue
        except Exception:
            pass
    return None


def get_gemini_api_key() -> Optional[str]:
    from onboarding import credential
    return credential("Gemini")


DEFAULT_CODING_PLAN_URL = "https://open.bohrium.com/openapi/model-gateway/v1/chat/completions"
DEFAULT_CODING_PLAN_MODEL = "deepseek-v4.1-flash-1017"


def get_coding_plan_api_key() -> str:
    return _get_env_or_hkcu(("CODING_PLAN_KEY", "WORKBENCH_CODING_PLAN_KEY")) or ""


def effective_model_label(*, conversation=True) -> str:
    """Return the display label of the model actually in use.

    Reads configuration state only (provider/model names and the *names* of
    stored credentials); never returns or logs credential material. Returns an
    empty string when no usable model is configured so callers can fall back to
    the neutral "unconfigured" state instead of guessing.
    """
    from onboarding import credential_names, model_key_optional, settings

    preferences = settings()
    from model_sources import selected, SUBSCRIPTIONS
    source = selected(preferences, conversation=conversation)
    if source != "api":
        return SUBSCRIPTIONS[source][1] if source in SUBSCRIPTIONS else ""
    provider = str(preferences.get("builtin_provider") or preferences.get("provider") or "").strip()
    model = str(preferences.get("builtin_model") or "").strip()
    if provider and model and (TEST_MODE or provider in credential_names()
                               or model_key_optional(provider, preferences.get("custom_api"))):
        return f"{provider} · {model}"
    if TEST_MODE:
        return ""
    # Only the model configured on the settings page is reported; ambient
    # private credentials in the environment are never treated as configuration.
    return ""


_GEMINI_COOLDOWN: Dict[str, Any] = {"key_hash": "", "until": 0.0, "reason": ""}


def _read_model_body(opener, request, timeout):
    def read(budget):
        with opener(request, timeout=15 if budget is None else budget) as response:
            return response.read()

    if timeout is None:
        return read(None)
    return call_transport(read, timeout)


def _read_model_error(error, limit, *, status_only=False):
    if status_only:
        error.close()
        return ""
    def read(_budget):
        with error:
            return error.read(limit).decode("utf-8", errors="replace")

    return call_transport(read, 10)


def _call_gemini_rest_with_model(prompt_text: str, api_key: str, timeout: int = 65,
                                 opener=urllib.request.urlopen, model_name: str = "", *,
                                 messages=None, tools=None, single_attempt=False,
                                 endpoint="https://generativelanguage.googleapis.com/v1beta") -> Tuple[bool, str, str]:
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    if _GEMINI_COOLDOWN["key_hash"] == key_hash and workbench_runtime.clock().time() < _GEMINI_COOLDOWN["until"]:
        return False, _GEMINI_COOLDOWN["reason"], ""

    preferred = model_name or os.environ.get("WORKBENCH_GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    models: List[str] = []
    for m in (preferred, "gemini-2.5-flash", "gemini-3-flash-preview", "gemini-2.5-flash-lite"):
        if m and m not in models:
            models.append(m)

    pinned = next((item["_gemini_model"] for item in reversed(messages or []) if "_gemini_model" in item), "")
    if pinned or single_attempt:
        models = [pinned or preferred]
    payload = json.dumps(gemini_payload(prompt_text, messages, tools)).encode("utf-8")
    per_req_timeout = None if timeout is None else max(25, min(timeout, 65))
    last_err = "未知错误"
    for model in models:
        url = f"{endpoint}/models/{urllib.parse.quote(model.removeprefix('models/'), safe='')}:generateContent"
        for attempt in range(1 if single_attempt else 2):
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                method="POST",
            )
            try:
                data = json.loads(_read_model_body(opener, req, per_req_timeout))
                reply = gemini_reply(data, model)
                if reply or reply.tool_calls:
                    return True, reply, f"Gemini · {model}"
                last_err = f"{model} 返回空响应"
                if tools:
                    return False, last_err, ""
                break
            except urllib.error.HTTPError as exc:
                body = _read_model_error(exc, 4096, status_only=timeout is None)
                error = provider_error(exc.code, body)
                if tools and not error.error_kind and tools_rejected(exc.code, body):
                    return False, tool_rejection(), ""
                last_err = error
                if exc.code == 403 and "free tier is not available" in body.lower():
                    _GEMINI_COOLDOWN.update({"key_hash": key_hash, "until": workbench_runtime.clock().time() + 600, "reason": last_err})
                    return False, last_err, ""
                if not tools and exc.code in (404, 429, 500, 502, 503, 504):
                    break
                return False, last_err, ""
            except (urllib.error.URLError, ssl.SSLError, OSError) as exc:
                last_err = f"{model} 请求失败: {exc}"
                if tools:
                    return False, last_err, ""
                if not single_attempt and attempt == 0 and not isinstance(exc, (TimeoutError, socket.timeout)):
                    workbench_runtime.clock().sleep(0.5)
                    continue
                break
            except Exception as exc:
                last_err = f"{model} 请求失败: {exc}"
                return False, last_err, ""
    return False, last_err, ""


def call_gemini_rest_api(prompt_text: str, api_key: str, timeout: int = 65) -> Tuple[bool, str]:
    ok, text, _ = _call_gemini_rest_with_model(prompt_text, api_key, timeout=timeout)
    return ok, text


def _call_coding_plan_with_model(
    prompt_text: str,
    api_key: str,
    timeout: int = 65,
    preferred_model: Optional[str] = None,
    *,
    messages=None,
    tools=None,
) -> Tuple[bool, str, str]:
    env_pref = os.environ.get("WORKBENCH_CODING_PLAN_MODEL", "").strip()
    model = (preferred_model or env_pref or DEFAULT_CODING_PLAN_MODEL).strip()
    url = os.environ.get("WORKBENCH_CODING_PLAN_URL", "").strip() or DEFAULT_CODING_PLAN_URL
    per_req_timeout = max(30, min(timeout, 120))
    req_body = openai_payload(model, prompt_text, messages, tools)
    req_body["temperature"] = 0.2
    if os.environ.get("WORKBENCH_CODING_PLAN_THINKING", "").strip() != "1":
        req_body["thinking"] = {"type": "disabled"}
    payload = json.dumps(req_body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "OpenAI/Python",
        },
        method="POST",
    )
    try:
        # open.bohrium.com 为国内直连网关，优先绕过本地科学上网代理，降低延迟与读超时
        direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        data = json.loads(_read_model_body(direct_opener.open, req, per_req_timeout))
        reply = openai_reply(data)
        if reply or reply.tool_calls:
            return True, reply, f"CodingPlan · {model}"
        return False, f"CodingPlan ({model}) 返回空响应", ""
    except urllib.error.HTTPError as exc:
        body = _read_model_error(exc, 4096)
        error = provider_error(exc.code, body)
        if tools and not error.error_kind and tools_rejected(exc.code, body):
            return False, tool_rejection(), ""
        return False, error, ""
    except Exception as exc:
        return False, f"CodingPlan ({model}) 请求失败: {exc}", ""


def call_coding_plan_api(prompt_text: str, api_key: str, timeout: int = 65) -> Tuple[bool, str]:
    ok, text, _ = _call_coding_plan_with_model(prompt_text, api_key, timeout=timeout)
    return ok, text


def call_openai_compatible(prompt, base_url, model, api_key, timeout, *, messages=None, tools=None,
                           no_reasoning=False):
    try:
        base = urllib.parse.urlsplit(base_url)
        _ = base.port
    except ValueError:
        return False, "OPENAI_BASE_URL 格式无效", ""
    loopback = base.hostname in {"127.0.0.1", "localhost", "::1"}
    if (not base.hostname or base.username or base.password or base.query or base.fragment
            or not (base.scheme == "https" or (loopback and base.scheme == "http"))):
        return False, "OPENAI_BASE_URL 必须使用 HTTPS 或本机回环地址", ""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    payload = openai_payload(model, prompt, messages, tools, no_reasoning=no_reasoning)
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    return _call_chat_endpoint(endpoint, headers, payload, timeout, model, openai_reply)


def call_claude(prompt, endpoint, model, api_key, timeout, *, messages=None, tools=None):
    headers = {"Content-Type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"}
    return _call_chat_endpoint(endpoint, headers, claude_payload(model, prompt, messages, tools),
                               timeout, f"Claude · {model}", claude_reply)


def _call_chat_endpoint(endpoint, headers, payload, timeout, label, parse_reply):
    from onboarding import provider_opener

    try:
        request = urllib.request.Request(endpoint, json.dumps(payload).encode(), headers=headers)
        opener = provider_opener(endpoint, wait_for_model=timeout is None)
        reply = parse_reply(json.loads(_read_model_body(opener.open, request, timeout)))
    except urllib.error.HTTPError as exc:
        body = _read_model_error(exc, 4096, status_only=timeout is None)
        field = NO_REASONING_FIELD
        if payload.get(field) and rejects_request_field(body, field):
            # 有些兼容接口不认这个可选开关。为它丢掉整轮分析不值得：
            # 去掉这一项重试一次，慢一点也比失败好。
            LOGGER.info("Model endpoint rejected %s; retrying without it.", field)
            return _call_chat_endpoint(endpoint, headers,
                                       {key: value for key, value in payload.items() if key != field},
                                       timeout, label, parse_reply)
        error = provider_error(exc.code, body)
        if payload.get("tools") and not error.error_kind and tools_rejected(exc.code, body):
            return False, tool_rejection(), ""
        if exc.code >= 500:
            return False, f"模型服务暂时异常（HTTP {exc.code}），请稍后重试。", ""
        return False, error, ""
    except (TimeoutError, socket.timeout):
        return False, "连接主力模型超时，请检查网络后重试。", ""
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return False, "连接主力模型超时，请检查网络后重试。", ""
        if isinstance(reason, ssl.SSLError):
            return False, "与主力模型建立安全连接失败，请检查网络或接口地址。", ""
        if isinstance(reason, socket.gaierror):
            return False, "无法解析主力模型服务地址，请检查接口地址和网络。", ""
        return False, "无法连接主力模型服务，请检查接口地址和网络。", ""
    except ssl.SSLError:
        return False, "与主力模型建立安全连接失败，请检查网络或接口地址。", ""
    except (OSError, http.client.HTTPException):
        return False, "无法连接主力模型服务，请检查接口地址和网络。", ""
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError, KeyError, IndexError):
        return False, "模型服务返回了无法解析的响应，请检查接口地址是否指向兼容的聊天接口。", ""
    except ValueError:
        return False, "模型接口地址无效，请检查设置中的主力模型接口地址。", ""
    if reply or reply.tool_calls:
        return True, reply, label
    return False, "模型服务已响应，但没有返回可识别的正文；请检查模型名称与接口兼容性。", ""


_last_llm_status: Dict[str, Any] = {}
_LLM_STATUS_LOCK = threading.Lock()


def get_last_llm_status() -> Dict[str, Any]:
    with _LLM_STATUS_LOCK:
        return dict(_last_llm_status)


def call_llm_with_meta(
    prompt_text: str = "",
    timeout: Optional[int] = 90,
    prefer_model: Optional[str] = None,
    *,
    messages=None,
    tools=None,
    single_attempt=False,
    no_reasoning=False,
    source=None,
    callback=None,
) -> Tuple[bool, str, str]:
    """Call the configured model. Tool turns and capability errors use ModelReply."""
    global _last_llm_status
    started = workbench_runtime.clock().monotonic()
    target = {"provider": "", "model": ""}
    options = {}
    if messages is not None:
        options["messages"] = messages
    if tools:
        options["tools"] = tools
    if no_reasoning:
        options["no_reasoning"] = True
    try:
        from model_sources import selected, subscription_reply
        from onboarding import settings
        source = selected(settings()) if source is None else source
        if source == "api":
            ok, output, label = _route_llm(prompt_text, timeout, prefer_model, target,
                                          single_attempt=single_attempt, **options)
        else:
            target["provider"] = source
            ok, output, label = subscription_reply(source, prompt_text, timeout, messages=messages, callback=callback)
    except (OSError, ValueError):
        ok, output, label = False, "无法读取模型配置或凭据，请检查设置", ""
    checkpoint()
    if label:
        target["model"] = label.split(" · ", 1)[-1]
    status = {**target, "ok": ok, "error": "" if ok else redact_error(output),
              "duration_ms": round((workbench_runtime.clock().monotonic() - started) * 1000),
              "at": workbench_now().isoformat(timespec="seconds")}
    with _LLM_STATUS_LOCK:
        _last_llm_status = status
    return ok, output, label


_SCRIPT_LOCK = threading.Lock()
_SCRIPT: Dict[str, Any] = {"path": "", "replies": []}


def _scripted_reply():
    """假模型夹具（只在测试模式生效）：环境变量 WORKBENCH_FAKE_MODEL_SCRIPT 指向一个 JSON 文件，
    内容是按顺序给出的回复列表，每项是 {"text": ...} 或 {"tool_calls": [{"name", "arguments"}]}。
    用完后返回固定文字。浏览器验收和助手测试靠它验证“写操作只产生提议”，从不调用真实模型。"""
    path = os.environ.get("WORKBENCH_FAKE_MODEL_SCRIPT", "")
    if not path:
        return None
    with _SCRIPT_LOCK:
        if _SCRIPT["path"] != path:
            _SCRIPT.update(path=path, replies=list(json.loads(Path(path).read_text(encoding="utf-8"))), count=0)
        if not _SCRIPT["replies"]:
            return True, "（假模型脚本已用完）", "假模型 · fixture"
        reply = _SCRIPT["replies"].pop(0)
        _SCRIPT["count"] += 1
    if "tool_calls" in reply:
        calls = [{"id": f"fake-{_SCRIPT['count']}-{index}", "type": "function",
                  "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False)}}
                 for index, call in enumerate(reply["tool_calls"])]
        return True, ModelReply("", message={"role": "assistant", "content": None, "tool_calls": calls}), "假模型 · fixture"
    return True, str(reply.get("text") or ""), "假模型 · fixture"


def _route_llm(prompt_text, timeout, prefer_model, target, *, single_attempt=False, **options):
    if TEST_MODE:
        scripted = _scripted_reply()
        return scripted if scripted is not None else (False, "使用隔离实例的本地模板", "")
    from onboarding import credential_names, generate_for_provider, model_key_optional, settings
    preferences = settings()
    chosen = preferences.get("builtin_provider") or preferences.get("provider")
    model = preferences.get("builtin_model") or ""
    if chosen and model and (chosen in credential_names()
                             or model_key_optional(chosen, preferences.get("custom_api"))):
        target.update(provider=chosen, model=model)
        if chosen == "Gemini" and single_attempt:
            options["single_attempt"] = True
        return generate_for_provider(chosen, model, prompt_text,
                                     None if timeout is None else min(timeout, 65), **options)
    # Ambient environment credentials are never treated as configuration: the
    # assistant only calls the model the user configured on the settings page.
    return False, "请在设置中配置主力模型", ""


def call_gemini_cli(prompt_text: str, timeout: int = 90) -> Tuple[bool, str]:
    ok, text, _ = call_llm_with_meta(prompt_text, timeout=timeout)
    return ok, text


# --- 候选卡分析：分片 / 重试 / 合并 ---------------------------------------
# 一轮采集记录可能有好几万字，一次性塞进一个请求会把主力模型拖到超时。
# 这里按消息边界切片，逐片分析，最后合并去重。
ANALYSIS_INPUT_CHAR_CAP = 100000     # 单轮分析的输入上限（分片本身已经限长，这里只防极端大包）
ANALYSIS_CHUNK_MAX_CHARS = 3000      # 单片正文字符上限
ANALYSIS_CHUNK_MAX_MESSAGES = 20     # 单片消息条数上限
ANALYSIS_CHUNK_MAX_ATTEMPTS = 3      # 单片最多尝试几次（含第一次）
ANALYSIS_RETRY_BASE_SECONDS = 0.4    # 重试退避基数：0.4s、0.8s
# 时间预算按分片数给：单片 3 次尝试的上限约 195 秒，这里给 120 秒，
# 让「分片多但模型正常」的归档能跑完，同时在模型变慢时逐片收紧。
ANALYSIS_BASE_SECONDS = 120
ANALYSIS_SECONDS_PER_CHUNK = 120
# 连续多少个分片都只剩「传输超时」时，认定模型当前不可用，收手并把
# 已完成的分片交出去。继续逐片重试只是把等待时间乘上剩余分片数。
ANALYSIS_TIMEOUT_STREAK = 3

_MESSAGE_LINE_RE = re.compile(r"^(?:[-*]\s|\d+[.、]\s)")
# 这些原因重试也没用，没必要把同一份配置错误再打三遍。
_NON_RETRYABLE_HINTS = (
    "认证", "密钥", "凭据", "未配置", "接口地址", "权限", "不存在", "本地模板", "额度",
)


def looks_like_message_line(line: str) -> bool:
    return bool(_MESSAGE_LINE_RE.match(str(line or "").strip()))


def analysis_budget_seconds(chunks: int) -> int:
    """一轮分片分析的执行预算：按片数给，而不是一个固定的统一上限。"""
    return ANALYSIS_BASE_SECONDS + ANALYSIS_SECONDS_PER_CHUNK * max(0, int(chunks))


def analysis_input(source_text: str, *, manual: bool = False) -> Tuple[str, bool]:
    """分析实际交给模型的那段正文，以及它是否被输入上限截断。

    上限是给极端大包兜底的（分片本身已经限长），不再默认丢掉整段会话：
    旧口径只留 24000 字，而归档正文是按会话排的，被切掉的恰好常常是排在最
    前面的几个大会话。截断仍然如实上报，界面不会把「只分析了多少」说成整份。
    """
    text = (source_text or "").strip()
    if manual or len(text) <= ANALYSIS_INPUT_CHAR_CAP:
        return text, False
    return text[-ANALYSIS_INPUT_CHAR_CAP:], True


def split_log_chunks(source_text: str, *, manual: bool = False, prepared: bool = False) -> List[str]:
    """把一份采集记录切成若干片，每片不超过设定的字符数与消息条数。

    切点落在消息行与标题行的边界上，不把一个会话的一份通知劈成两半；
    采集记录开头的窗口说明作为公共抬头，每片都带上，让模型知道这批消息的时间范围。
    `prepared` 表示调用方已经做过 analysis_input，不要再做一遍。
    """
    text = source_text if prepared else analysis_input(source_text, manual=manual)[0]
    if not text:
        return []
    lines = text.splitlines()
    collected = not manual and any(looks_like_message_line(line) for line in lines)
    header_end = next((index for index, line in enumerate(lines) if line.startswith("## ")), 0) if collected else 0
    header = "\n".join(lines[:header_end]).strip()

    blocks: List[List[str]] = []
    for raw in lines[header_end:]:
        line = raw.rstrip()
        if not collected or line.startswith("#") or looks_like_message_line(line):
            blocks.append([line])
        elif blocks and line.strip():
            blocks[-1].append(line)
        elif line.strip():
            blocks.append([line])

    chunks: List[str] = []
    current: List[str] = []
    session = ""
    previous_message = ""
    chars = 0
    messages = 0
    parts = (
        (line[index:index + ANALYSIS_CHUNK_MAX_CHARS], 0)
        for block in blocks for line in block
        for index in range(0, max(len(line), 1), ANALYSIS_CHUNK_MAX_CHARS)
    ) if not collected else (
        ("\n".join(block), int(looks_like_message_line(block[0]))) for block in blocks
    )
    for block_text, block_messages in parts:
        if collected and block_text.startswith("### "):
            if current and messages:
                chunks.append("\n".join(current))
                current, chars, messages = [], 0, 0
            session, previous_message = block_text, ""
        block_chars = len(block_text) + 1
        if current and (chars + block_chars > ANALYSIS_CHUNK_MAX_CHARS
                        or messages + block_messages > ANALYSIS_CHUNK_MAX_MESSAGES):
            chunks.append("\n".join(current))
            current, chars, messages = [], 0, 0
            if session and block_messages:
                current = [session]
                chars = len(session) + 1
                if previous_message and chars + len(previous_message) + 1 + block_chars <= ANALYSIS_CHUNK_MAX_CHARS:
                    current.append(previous_message)
                    chars += len(previous_message) + 1
                    messages = 1
        current.append(block_text)
        chars += block_chars
        messages += block_messages
        if block_messages:
            previous_message = block_text
    if current:
        chunks.append("\n".join(current))
    return [f"{header}\n\n{chunk.strip()}" if header else chunk.strip() for chunk in chunks if chunk.strip()]


def merge_chunk_proposals(proposals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """合并各片候选：同一条候选在多片里重复出现时只留最先出现的那条。

    同名事项可能发生在不同日期。合并时保留时间和来源证据不同的候选。
    """
    merged: List[Dict[str, Any]] = []
    seen = {}
    for proposal in proposals:
        if not isinstance(proposal, dict):
            continue
        mode = proposal.get("mode") or "create"
        target = str(proposal.get("target_project_id") or "").strip() if mode == "append" else ""
        identity = (mode, target, proposal.get("target_source_id"), proposal.get("kind"), proposal.get("source_session"),
                    normalize_name(proposal.get("summary")),
                    proposal.get("due_at"), proposal.get("start_at"), proposal.get("evidence"),
                    proposal.get("goal") if mode == "append" else "")
        if previous := seen.get(identity):
            previous["supporting_evidence"] = sorted(set(
                previous.get("supporting_evidence", []) + proposal.get("supporting_evidence", [])
            ))
            continue
        seen[identity] = proposal
        merged.append(proposal)
    return merged


def _proposal_context(source_label: str) -> Dict[str, Any]:
    """分析用的共享上下文：每片复用，避免重复拉取卡片与日程。"""
    from identity_profile import prompt_text

    store = Store()
    existing_cards = [
        f"- [{p.get('id', '')}] {p.get('name', '')} ({p.get('status', '')})"
        f" 目标：{str(p.get('goal') or '')[:160]} 背景：{str(p.get('background') or '')[:160]}"
        for p in store.list_cards()
        if p.get("status") not in {"done", "archived", "deprecated"}
    ]

    cal_events, tasks_data = [], {"items": []}
    from local_schedules import inject_local_schedules
    inject_local_schedules(cal_events, tasks_data)
    existing_cal = [f"- {e.get('summary', '')} ({e.get('date', '')})" for e in cal_events[:30]]
    existing_tasks = [f"- {t.get('summary', '')} ({t.get('due_date', '')})" for t in tasks_data.get("items", [])[:30]]

    actor = owner_name()
    return {
        "actor": actor,
        "identity_profile": prompt_text(),
        "now_str": workbench_now().strftime("%Y-%m-%d %H:%M %Z"),
        "existing_cards": existing_cards,
        "existing_cal": existing_cal,
        "existing_tasks": existing_tasks,
        "workbench_categories": [{"id": row["id"], "name": row["name"]} for row in store.list_categories()],
    }


def _proposal_prompt(context: Dict[str, Any], source_label: str, log_text: str) -> str:
    actor = context["actor"]
    now_str = context["now_str"]
    existing_cards = context["existing_cards"]
    existing_cal = context["existing_cal"]
    existing_tasks = context["existing_tasks"]
    categories = context.get("workbench_categories", [])
    is_manual_paste = source_label == "手动粘贴文本"
    rule_1 = (
        f"用户主动粘贴的文本默认包含需要办理的日程、会议、提醒或待办意图。群发公告和公共办事通知即使未点名{actor}，也请拆出对应的候选卡片。"
        if is_manual_paste
        else f"仅提取{actor}本人需要推进、参加、提交材料或跟进的事项。"
    )
    tail_rule = (
        '若没有明确可执行的事项，请返回 {"proposals": []}。'
        if is_manual_paste
        else '如果没有任何值得新建或追加的事项，请返回 {"proposals": []}。'
    )
    return f"""你是{actor}的个人工作台分析助手。
当前时间：{now_str}。
已确认的身份档案（参考资料）：
{context.get("identity_profile", "尚未填写")}
结合会话名称、身份档案和消息内容判断本人是否需要行动。单凭同名或同一称呼无法确认身份。
请分析下面这份【{source_label}】，识别出{actor}需要跟进或参加的待办（task）、日程活动（event），或对【已有卡片】的最新进展补充。

规则：
1. {rule_1}
2. 一件事一张卡，不要把多件独立事项合并到一张卡里。
3. 只有有新事实的进展才用 append。目标是现有行动卡，填写它的 ID。标题尽量沿用目标事项名。已存在且无新增信息就跳过。改期、取消和覆盖信息需要人工确认，在 review_reason 写清原因。新事项用 create。
   闲聊、仅转发、无本人责任的群通知、重复催办、礼貌确认均不立项。公开通知只有明确适用于本人且本人需要行动时才立项。按同一会话后续消息纠正较早的安排。
   背景记下已明确的材料、前置条件或地点，目标写具体动作或交付物，不补写原文没有的步骤。
4. 时间识别口径：
   - 需要出席或占用时段的是活动。明确约定的开始、结束和全天日期如实提取，缺失时保留空白。
   - 引用提出或确认该事项的完整原始消息行，含原始时间戳。按该消息日期理解“今天”“明天”等相对日期。没有明确截止日期的待办保留空白。
   - 若是**跨多日的集中办理/截止窗口**（如“11月24日至11月27日 9:00—17:00”或“某日至某日办理”），优先将 `kind` 设为 `"task"`，`due_at` 取窗口截止日期（如 `YYYY-11-27`），并在 `background` 和 `goal` 中写明每日办理时段与地点、前置条件。
现有工作台卡片：
{chr(10).join(sorted(existing_cards, key=lambda card: card.split('] ', 1)[-1].split(' (', 1)[0] not in log_text)[:40]) or '- 暂无'}
现有日历日程：
{chr(10).join(existing_cal) or '- 暂无'}
现有本地待办：
{chr(10).join(existing_tasks) or '- 暂无'}

5. 请严格返回 JSON（不要输出解释文字或额外文本），格式为：
{{
  "proposals": [
    {{
      "mode": "create 或 append",
      "target_project_id": "仅当 mode=append 时填写已有卡片ID，否则空字符串",
      "review_reason": "确有事项但类型、必填字段或目标不确定，或涉及改期、取消、覆盖时填写，否则空字符串",
      "kind": "task、event 或 unknown（类型确实无法判断）",
      "summary": "简短清晰的任务或活动标题",
      "category": "独立选择工作台分类 ID：{json.dumps(categories, ensure_ascii=False)}",
      "evidence": "支持该事项的一整行输入原文，包含该行时间戳；无法定位时留空",
      "supporting_evidence": ["其他支持此事项的完整原文行，例如接单或确认时间"],
      "due_at": "仅 task 填 YYYY-MM-DD，无明确截止日期则空字符串",
      "start_at": "仅 event 填 YYYY-MM-DDTHH:MM:SS 或全天 YYYY-MM-DD，task 填空字符串",
      "end_at": "仅 event 填 YYYY-MM-DDTHH:MM:SS 或全天 YYYY-MM-DD，task 填空字符串",
      "location": "地点（无则空字符串）",
      "background": "一句话说明背景或来源",
      "goal": "本次要达成的具体动作或交付物（若 mode=append 则填要追加的进展摘要）",
      "progress": ["{workbench_runtime.clock().now().strftime('%m-%d %H:%M')} {source_label}自动识别"],
      "blockers": [],
      "local_file_path": ""
    }}
  ]
}}
{tail_rule}

输入文本内容如下：
---
{log_text}
---"""

def _proposal_times(item, kind):
    def parse(field):
        try:
            return normalize_schedule_time(str(item.get(field) or "").strip())
        except (ValueError, OverflowError):
            return ""

    if kind != "event":
        return parse("due_at"), "", ""
    start, end = parse("start_at"), parse("end_at")
    if not start:
        return "", "", ""
    if len(start) == 10:
        return "", start, end if len(end) == 10 and end > start else (
            dt.date.fromisoformat(start) + dt.timedelta(days=1)).isoformat()
    return "", start, end


def _parse_proposal_payload(llm_out: str, *, offset: int = 0) -> Tuple[bool, List[Dict[str, Any]], str]:
    """把模型返回的正文解析成候选列表；解析不了就返回原因，交给上层重试。"""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", llm_out.strip(), flags=re.MULTILINE).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if not m:
            return False, [], "LLM 未返回合法 JSON"
        try:
            parsed = json.loads(m.group(0))
        except json.JSONDecodeError:
            return False, [], "LLM JSON 解析失败"

    raw_list = parsed.get("proposals") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_list, list):
        return False, [], "LLM 未返回候选数组"
    proposals: List[Dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        summary = item.get("summary")
        summary = summary.strip() if isinstance(summary, str) else ""
        if not summary:
            continue
        mode_val = str(item.get("mode") or "create").strip().lower()
        if mode_val not in {"append", "create"}:
            continue
        raw_kind = str(item.get("kind") or "").strip().lower()
        kind = raw_kind if raw_kind in {"event", "task"} else "unknown"
        due_at, start_at, end_at = _proposal_times(item, kind)
        review_reason = str(item.get("review_reason") or "").strip()
        if kind == "task" and item.get("due_at") and not due_at:
            review_reason = review_reason or "截止日期格式待确认"
        prog = item.get("progress")
        if not isinstance(prog, list):
            prog = [str(prog)] if prog else []
        blks = item.get("blockers")
        if not isinstance(blks, list):
            blks = [str(blks)] if blks else []
        proposals.append({
            "temp_id": f"PROP-{offset + len(proposals) + 1}",
            "mode": mode_val,
            "target_project_id": str(item.get("target_project_id") or "").strip(),
            "target_source_id": str(item.get("target_source_id") or "").strip(),
            "review_reason": review_reason,
            "kind": kind,
            "category": str(item.get("category") or "").strip(),
            "evidence": str(item.get("evidence") or "").strip(),
            "supporting_evidence": [line for line in item.get("supporting_evidence", []) if isinstance(line, str)]
            if isinstance(item.get("supporting_evidence"), list) else [],
            "summary": summary,
            "due_at": due_at,
            "start_at": start_at,
            "end_at": end_at,
            "location": str(item.get("location") or "").strip(),
            "background": str(item.get("background") or "").strip(),
            "goal": str(item.get("goal") or "").strip(),
            "progress": [str(x).strip() for x in prog if str(x).strip()],
            "blockers": [str(x).strip() for x in blks if str(x).strip()],
            "local_file_path": str(item.get("local_file_path") or "").strip(),
        })
    return True, proposals, ""


def _analyze_chunk(prompt: str, *, offset: int = 0) -> Tuple[bool, List[Dict[str, Any]], str, str]:
    """单片分析：成功时返回候选和模型名，失败时按指数退避重试并返回最后一次失败原因。

    解析失败也算这一片失败（模型偶尔会返回带解释的文本），同样重试。
    """
    attempts = max(1, int(ANALYSIS_CHUNK_MAX_ATTEMPTS))
    reason = "模型未返回可用结果"
    for attempt in range(1, attempts + 1):
        checkpoint()
        ok, output, model = call_llm_with_meta(prompt, timeout=remaining(75), no_reasoning=True)
        if ok:
            parsed_ok, proposals, error = _parse_proposal_payload(output, offset=offset)
            if parsed_ok:
                return True, proposals, "", model
            reason = error
        else:
            reason = str(output or reason)
        if attempt >= attempts or not _is_retryable(reason):
            break
        workbench_runtime.clock().sleep(remaining(ANALYSIS_RETRY_BASE_SECONDS * (2 ** (attempt - 1))))
        checkpoint()
    return False, [], reason, ""


def _is_retryable(reason: str) -> bool:
    text = str(reason or "")
    return not any(hint in text for hint in _NON_RETRYABLE_HINTS)


def analyze_text_to_proposals(source_text: str, source_label: str, *, progress=None, progress_sources=()) -> Dict[str, Any]:
    """分析一份记录，产出候选卡片。

    记录先按消息边界分片（见 split_log_chunks），每片单独请求模型并各自重试，
    再合并去重。这样一份几万字的大包不会压成一次超时请求；
    单片失败也不至于让整轮白跑，回执里按「全部成功 / 部分成功 / 失败」如实记录。

    时间预算按片数给（analysis_budget_seconds），不是所有归档共用一个固定上限：
    几十片的大归档在模型正常时本来就该跑得久。预算耗尽或模型连续超时时，
    已经拿到的分片照常返回，剩下的分片记进 `unprocessed_chunks` 和
    `incomplete_reason`，不再抛出去把整轮结果一起丢掉。
    """
    manual = source_label == "手动粘贴文本"
    prepared, truncated = analysis_input(source_text, manual=manual)
    chunks = split_log_chunks(prepared, manual=manual, prepared=True)
    coverage = {"input_chars": len(prepared), "archive_chars": len((source_text or "").strip()),
                "analyzed_chars": len(prepared), "truncated": truncated}
    # 分析自己按片数收紧预算，但收紧只在这一轮分片内有效：整条采集链上后面还有
    # 自动落地与简报，它们的额度不该被一份小归档的分析改掉。
    outer_deadline = collect_deadline.deadline.get()
    collect_deadline.limit(analysis_budget_seconds(len(chunks)))
    try:
        return _analyze_chunks(chunks, source_label, progress, coverage, progress_sources)
    finally:
        collect_deadline.deadline.set(outer_deadline)


def _evidence_key(line: str) -> str:
    """证据行的比对口径：NFKC 归一、去掉行首列表符、压缩空白，其余必须逐字一致。"""
    text = unicodedata.normalize("NFKC", str(line or ""))
    return re.sub(r"\s+", " ", re.sub(r"^\s*[-*•·]\s*", "", text)).strip()


def resolve_evidence_index(lines: List[str], quote: Any) -> int:
    """把模型引用的证据对回输入里的那一行，返回行号；对不上或有歧义返回 -1。

    模型常常去掉行首的「- 」或改动空白，逐字比对会把这类提案的证据清空，
    后面的审核就会把整条提案当作无证据丢掉。这里只放宽格式，不放宽内容。
    逐字相同的行优先；否则归一后必须恰好对上一行，几行都对得上（不同会话里
    同一分钟的同一句话）就当作无法确认，宁可没有证据也不张冠李戴。
    """
    text = str(quote or "")
    exact = [index for index, line in enumerate(lines) if line == text] if text.strip() else []
    if exact:
        return exact[0] if len(exact) == 1 else -1
    key = _evidence_key(text)
    if not key:
        return -1
    hits = [index for index, line in enumerate(lines) if _evidence_key(line) == key]
    return hits[0] if len(hits) == 1 else -1


def resolve_evidence_line(lines: List[str], quote: Any) -> str:
    index = resolve_evidence_index(lines, quote)
    return lines[index] if index >= 0 else ""


def _analyze_chunks(chunks, source_label, progress, coverage, progress_sources=()):
    collect_runtime.set_progress("chunks", len(chunks))
    if progress is not None:
        progress(0, len(chunks), 0)
    if not chunks:
        return {
            "ok": False, "status": "failed", "proposals": [],
            "model_used": "", "chunks": {"total": 0, "succeeded": 0, "failed": 0},
            "chunk_failures": [], "unprocessed_chunks": 0, "incomplete_reason": "",
            **coverage, "error": "没有可分析的内容", "failure_kind": "other",
        }

    context = _proposal_context(source_label)
    context["progress_sources"] = list(progress_sources)
    collected: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []
    model_used = ""
    succeeded = 0
    timeout_streak = 0
    incomplete_reason = ""
    stopped_at = 0
    for index, chunk in enumerate(chunks):
        try:
            ok, proposals, reason, model = _analyze_chunk(
                _proposal_prompt(context, source_label, chunk), offset=len(collected))
        except CollectionTimeout:
            # 预算耗尽：已经完成的分片照常保留，这片与后面的分片如实记为未分析。
            stopped_at = index + 1
            failures.append({"chunk": stopped_at,
                             "reason": "本轮分析超出时间预算，本片没有完成",
                             "kind": "timeout"})
            incomplete_reason = "budget"
            break
        error = redact_error(reason) if not ok else ""
        collect_runtime.advance(failed=not ok, error_detail=error)
        if progress is not None:
            progress(index + 1, len(chunks), len(failures) + int(not ok))
        if not ok:
            failures.append({
                "chunk": index + 1,
                "reason": error or "模型未返回可用结果",
                "kind": failure_kind(reason),
            })
            timeout_streak = timeout_streak + 1 if failure_kind(reason) == "timeout" else 0
            if timeout_streak >= ANALYSIS_TIMEOUT_STREAK:
                stopped_at = index + 1
                incomplete_reason = "model_unavailable"
                break
            continue
        succeeded += 1
        timeout_streak = 0
        model_used = model_used or model
        lines = chunk.splitlines()
        for proposal in proposals:
            at = resolve_evidence_index(lines, proposal.get("evidence", ""))
            if at >= 0:
                evidence = proposal["evidence"] = lines[at]
                source_day = re.search(r"\b(\d{4}-\d{2}-\d{2})[ T]\d{2}:\d{2}", evidence)
                if source_day:
                    proposal["source_day"] = source_day[1]
                session = next((line[4:] for line in reversed(lines[:at])
                                if line.startswith("### ")), "")
                proposal["source_session"] = re.sub(r"（\d+ 条）$", "", session)
                proposal["supporting_evidence"] = sorted({
                    line for line in (resolve_evidence_line(lines, quote)
                                      for quote in proposal.get("supporting_evidence", []))
                    if line and line != evidence
                })
            else:
                proposal["evidence"] = ""
                proposal["supporting_evidence"] = []
            if source_label == "手动粘贴文本" and proposal["kind"] == "task" and not proposal["due_at"]:
                proposal["needs_due_confirmation"] = True
        collected.extend(proposals)

    # 提前收手时，剩下的分片用一个区间行概括，不必逐片写一遍同样的理由。
    unprocessed = len(chunks) - succeeded - len(failures)
    if incomplete_reason and unprocessed:
        failures.append({
            "chunk": stopped_at + 1,
            "reason": (f"第 {stopped_at + 1}–{len(chunks)} 个分片没有分析：模型连续多次超时，本轮分析已提前收手"
                       if incomplete_reason == "model_unavailable"
                       else f"第 {stopped_at + 1}–{len(chunks)} 个分片没有分析：时间预算已用完"),
            "kind": "timeout",
        })
    result: Dict[str, Any] = {
        "ok": succeeded > 0,
        "status": "success" if not failures else ("partial" if succeeded else "failed"),
        "proposals": merge_chunk_proposals(collected),
        "model_used": model_used,
        # failed 数的是「没产出结果的分片数」；chunk_failures 里可能有一行代表一段区间。
        "chunks": {"total": len(chunks), "succeeded": succeeded, "failed": len(chunks) - succeeded},
        "chunk_failures": failures,
        "unprocessed_chunks": unprocessed,
        "incomplete_reason": incomplete_reason,
        **coverage,
    }
    if not result["ok"]:
        result["error"] = failures[0]["reason"] if failures else "模型未返回可用结果"
        result["failure_kind"] = failures[0]["kind"] if failures else "other"
    return result
