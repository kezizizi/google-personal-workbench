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
from evidence_lines import (  # noqa: F401  (re-exported: tests and callers import them from here)
    _evidence_key, merge_source_lines, resolve_evidence_index, resolve_evidence_line, resolve_source_lines,
)
from store import Store
import collect_deadline
from collect_deadline import call_transport, checkpoint
from wechat_diagnostics import redact_error
import wechat_collect_runtime as collect_runtime
from llm_protocol import (
    ModelReply,
    claude_payload,
    claude_reply,
    gemini_payload,
    gemini_reply,
    openai_payload,
    openai_reply,
    provider_error,
    tool_rejection,
    tools_rejected,
)
from dispatch_prompt import (
    build_scoped_dispatch_context,
    dispatch_skill_lines,
    prefilter_skills,
)
import workbench_runtime
import analysis_stream
from analysis_stream import AnalysisFailure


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


def call_openai_compatible(prompt, base_url, model, api_key, timeout, *, messages=None, tools=None):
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
    payload = openai_payload(model, prompt, messages, tools)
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


# --- 候选卡分析：整批读取、分批、失败即停（ADR-0032）-----------------------
# 一轮归档按会话分组，整份一次发给模型；装不下时按完整会话分批，单个会话本身
# 超限才在消息边界切开。没有单次请求时限，也没有重试：失败就带着原因停下。
ANALYSIS_IDLE_SECONDS = analysis_stream.DEFAULT_IDLE_SECONDS
ANALYSIS_CLAUDE_MAX_OUTPUT = 16000          # Claude 必须显式给输出上限；整批回答不能被默认的 4096 截断
ANALYSIS_PROMPT_OVERHEAD_TOKENS = 6000      # 规则、已有卡片与日程占用
ANALYSIS_DEFAULT_CONTEXT_TOKENS = 64000     # 不认识的模型按保守值算
ANALYSIS_LOCAL_CONTEXT_TOKENS = 16000       # 本机模型（Ollama、LM Studio）的默认上下文通常很小
# 按模型名关键字估计上下文窗口（token）。保守取值，只用来决定一次请求装多少字。
_CONTEXT_TOKENS = (
    (("gemini",), 1000000),
    (("gpt-4.1",), 1000000),
    (("claude", "sonnet", "opus", "haiku"), 200000),
    (("gpt-5", "gpt-4", "o3", "o4", "codex", "deepseek", "kimi", "moonshot", "qwen", "glm", "doubao"), 128000),
)

_MESSAGE_LINE_RE = re.compile(r"^(?:[-*]\s|\d+[.、]\s)")


def looks_like_message_line(line: str) -> bool:
    return bool(_MESSAGE_LINE_RE.match(str(line or "").strip()))


def model_context_tokens(model_name: str) -> int:
    name = str(model_name or "").lower()
    if name.startswith(("ollama:", "lm studio:")):
        return ANALYSIS_LOCAL_CONTEXT_TOKENS
    for keys, tokens in _CONTEXT_TOKENS:
        if any(key in name for key in keys):
            return tokens
    return ANALYSIS_DEFAULT_CONTEXT_TOKENS


def analysis_budget_chars(model_name: str = "") -> int:
    """一次请求最多装多少字归档：上下文窗口减去回答空间和提示词本身；按一字约一个 token 保守折算。"""
    window = model_context_tokens(model_name)
    return max(4000, window - min(window // 4, 16000) - ANALYSIS_PROMPT_OVERHEAD_TOKENS)


def _message_blocks(lines: List[str]) -> List[str]:
    """把会话正文切成消息块：一条消息行连同它后面的回复、续行为一块。"""
    blocks: List[List[str]] = []
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if looks_like_message_line(line) or not blocks:
            blocks.append([line])
        else:
            blocks[-1].append(line)
    return ["\n".join(block) for block in blocks]


def _split_conversation(heading: str, body: List[str], limit: int) -> List[str]:
    """一个会话装不进预算时，在消息边界切成几部分；每部分带会话标题，后续部分再带上一条消息。"""
    blocks = _message_blocks(body)
    parts: List[str] = []
    current: List[str] = []
    size = 0
    previous = ""
    for block in blocks:
        prefix = [heading] if heading else []
        if len(block) + len(heading) + 2 > limit:       # 单条消息自己就超限：只能按字数硬切
            pieces = [block[i:i + max(limit - len(heading) - 2, 1)]
                      for i in range(0, len(block), max(limit - len(heading) - 2, 1))]
        else:
            pieces = [block]
        for piece in pieces:
            if current and size + len(piece) + 1 > limit:
                parts.append("\n".join(current))
                current = prefix + ([previous] if previous and len(previous) + len(piece) + len(heading) + 3 <= limit else [])
                size = sum(len(row) + 1 for row in current)
            if not current:
                current = list(prefix)
                size = sum(len(row) + 1 for row in current)
            current.append(piece)
            size += len(piece) + 1
            previous = piece if looks_like_message_line(piece) else previous
    if current:
        parts.append("\n".join(current))
    return parts


def split_run_batches(source_text: str, budget_chars: int) -> List[str]:
    """把一轮归档切成批：每批带同一个抬头，装尽量多的完整会话。

    会话（`### ` 标题起到下一个标题止）不会被拆开，只有单个会话自己超过预算时才在消息
    边界切开。手动粘贴的文本没有会话标题，当作一个会话。
    """
    text = (source_text or "").strip()
    if not text:
        return []
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.startswith("### ")), None)
    header_lines = lines[:first] if first is not None else []
    header = "\n".join(header_lines).strip()
    if len(header) > budget_chars // 4:
        header = header[:budget_chars // 4]
    sections: List[Tuple[str, List[str]]] = []
    if first is None:
        sections.append(("", lines))
    else:
        for line in lines[first:]:
            if line.startswith("### "):
                sections.append((line, []))
            else:
                sections[-1][1].append(line)
    room = max(budget_chars - len(header) - 2, 1)
    units: List[str] = []
    for heading, body in sections:
        whole = "\n".join(([heading] if heading else []) + [row.rstrip() for row in body]).strip()
        units.extend([whole] if len(whole) <= room else _split_conversation(heading, body, room))
    batches: List[str] = []
    current: List[str] = []
    size = 0
    for unit in units:
        if current and size + len(unit) + 1 > room:
            batches.append("\n".join(current))
            current, size = [], 0
        current.append(unit)
        size += len(unit) + 1
    if current:
        batches.append("\n".join(current))
    return [f"{header}\n\n{batch}" if header else batch for batch in batches]


def merge_batch_proposals(found: List[Dict[str, Any]], new: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把后一批的候选并进已有候选：同一事项合成一条，证据合并；日期不同的同名事项分开保留。"""
    merged = list(found)
    for proposal in new:
        if not isinstance(proposal, dict):
            continue
        mode = proposal.get("mode") or "create"
        target = str(proposal.get("target_project_id") or "") if mode == "append" else ""
        same = next((other for other in merged
                     if (other.get("mode") or "create") == mode
                     and (str(other.get("target_project_id") or "") if mode == "append" else "") == target
                     and other.get("kind") == proposal.get("kind")
                     and normalize_name(other.get("summary")) == normalize_name(proposal.get("summary"))
                     and all(not other.get(f) or not proposal.get(f) or other[f] == proposal[f]
                             for f in ("due_at", "start_at"))), None)
        if same is None:
            merged.append(proposal)
            continue
        same["supporting_evidence"] = sorted({
            line for line in (same.get("supporting_evidence", []) + proposal.get("supporting_evidence", [])
                              + [proposal.get("evidence", "")]) if line and line != same.get("evidence")})
        same["source_text"] = merge_source_lines(same.get("source_text", []), proposal.get("source_text", []))
        same["source_text_unmatched"] = not same["source_text"]
        for field in ("due_at", "start_at", "end_at", "location"):
            same[field] = same.get(field) or proposal.get(field, "")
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


def _proposal_prompt(context: Dict[str, Any], source_label: str, log_text: str, found=()) -> str:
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
    found_block = (
        "前面的批次已经找到以下候选。同一事项不要重复输出；这批消息里若有它的新进展（改期、确认、补充），"
        "输出一条 summary 与之完全相同的候选，并在 evidence 里引用这批里的原文行：" + chr(10)
        + chr(10).join(found) + chr(10) + chr(10) if found else "")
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
2. 一件事一张卡，不要把多件独立事项合并到一张卡里；同一件事在多个会话里出现时合成一张，把各会话里相关的原文行放进 supporting_evidence。
3. 只有有新事实的进展才用 append。目标是现有行动卡，填写它的 ID。标题尽量沿用目标事项名。已存在且无新增信息就跳过。改期、取消和覆盖信息需要人工确认，在 review_reason 写清原因。新事项用 create。
   闲聊、仅转发、无本人责任的群通知、重复催办、礼貌确认均不立项。公开通知只有明确适用于本人且本人需要行动时才立项。按同一会话后续消息纠正较早的安排。
   背景记下已明确的材料、前置条件或地点，目标写具体动作或交付物，不补写原文没有的步骤。
   凡是他人（老师、领导、组织通知、同学）对{actor}提出的要求、任务、反馈、安排，background、goal、progress 里必须逐字保留原话，不要概括、不要改写；可以在原话前加一句极短的概括做标题。
   source_text 必填：支撑该事项的原始消息行（含发言人、时间、原文，附件行 `[文件] 名称` 也保留），按时间顺序，包含同一话题下相关的后续澄清与回复；每行必须与输入逐字一致，不得改写、合并或编造。
4. 时间识别口径：
   - 需要出席或占用时段的是活动。明确约定的开始、结束和全天日期如实提取，缺失时保留空白。
   - 引用提出或确认该事项的完整原始消息行，含原始时间戳。按该消息日期理解“今天”“明天”等相对日期。没有明确截止日期的待办保留空白。
   - 若是**跨多日的集中办理/截止窗口**（如“11月24日至11月27日 9:00—17:00”或“某日至某日办理”），优先将 `kind` 设为 `"task"`，`due_at` 取窗口截止日期（如 `YYYY-11-27`），并在 `background` 和 `goal` 中写明每日办理时段与地点、前置条件。
{found_block}现有工作台卡片：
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
      "source_text": ["支撑该事项的原始消息行（含发言人、时间、原文），按时间顺序，含相关后续澄清与回复；逐字照抄输入"],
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
            "source_text": [line for line in item.get("source_text", []) if isinstance(line, str)]
            if isinstance(item.get("source_text"), list) else [],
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


def _analysis_target():
    """配置好的主力模型的流式请求目标；没配好就带着原因停下。测试里只在补丁或假模型脚本下可用。"""
    from onboarding import CHAT_ENDPOINTS, credential, custom_endpoint, model_key_optional, settings
    if TEST_MODE:
        raise AnalysisFailure(analysis_stream.CONFIG, "使用隔离实例的本地模板")
    prefs = settings()
    provider = prefs.get("builtin_provider") or prefs.get("provider")
    model = prefs.get("builtin_model") or ""
    if not provider or not model or (provider not in CHAT_ENDPOINTS and provider != "Gemini"):
        raise AnalysisFailure(analysis_stream.CONFIG, "请在设置中配置主力模型")
    custom = custom_endpoint(prefs.get("custom_api") or "")
    key = credential(provider)
    if not key and not model_key_optional(provider, custom):
        raise AnalysisFailure(analysis_stream.CONFIG, "该服务尚未配置 API 密钥")
    if provider == "Gemini":
        base = custom or "https://generativelanguage.googleapis.com/v1beta"
        name = urllib.parse.quote(model.removeprefix("models/"), safe="")
        return {"protocol": "gemini", "model": model, "label": f"Gemini · {model}",
                "endpoint": f"{base}/models/{name}:streamGenerateContent?alt=sse",
                "headers": {"Content-Type": "application/json", "x-goog-api-key": key},
                "payload": lambda prompt: gemini_payload(prompt, None, None)}
    if provider == "Claude":
        def claude(prompt):
            return {**claude_payload(model, prompt, None, None), "max_tokens": ANALYSIS_CLAUDE_MAX_OUTPUT, "stream": True}
        return {"protocol": "claude", "model": model, "label": f"Claude · {model}",
                "endpoint": custom + "/messages" if custom else CHAT_ENDPOINTS[provider],
                "headers": {"Content-Type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"},
                "payload": claude}
    base = custom or CHAT_ENDPOINTS[provider].removesuffix("/chat/completions")
    if custom and provider == "Ollama" and not custom.endswith("/v1"):
        base += "/v1"
    endpoint = base.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})}
    # 推理开关保持模型默认：不传 reasoning_effort，也不传 thinking（ADR-0032）。
    return {"protocol": "openai", "model": model, "label": model, "endpoint": endpoint, "headers": headers,
            "payload": lambda prompt: {**openai_payload(model, prompt, None, None), "stream": True}}


ANALYSIS_SUBSCRIPTION_SECONDS = 3600     # 订阅助手不能流式读取，沿用它们自己的限制


def call_analysis_model(prompt, *, idle_seconds=None, cancel=None, on_stage=None):
    """一次整批请求：返回（回答正文, 模型名），失败抛出带原因的 AnalysisFailure。"""
    idle_seconds = ANALYSIS_IDLE_SECONDS if idle_seconds is None else idle_seconds
    from model_sources import SUBSCRIPTIONS, selected, subscription_reply
    from onboarding import settings
    source = selected(settings())
    if source in SUBSCRIPTIONS:
        if cancel is not None and cancel.is_set():
            raise AnalysisFailure(analysis_stream.CANCELLED)
        # 订阅助手的调用不能中途打断：放到后台线程里等，用户取消时立刻放手（它自己的限制到点会结束）。
        box = {}
        finished = threading.Event()

        def work():
            try:
                box["reply"] = subscription_reply(source, prompt, ANALYSIS_SUBSCRIPTION_SECONDS)
            finally:
                finished.set()

        try:
            workbench_runtime.spawn("analysis-subscription", work)
        except RuntimeError:
            raise AnalysisFailure(analysis_stream.CONNECTION, "工作台正在关闭，分析已停止") from None
        while not finished.wait(0.5):
            if cancel is not None and cancel.is_set():
                raise AnalysisFailure(analysis_stream.CANCELLED)
        ok, output, label = box.get("reply") or (False, "订阅助手没有返回结果", "")
        if not ok:
            raise AnalysisFailure(analysis_stream.PROVIDER, redact_error(output))
        if not str(output).strip():
            raise AnalysisFailure(analysis_stream.EMPTY)
        return str(output).strip(), label
    if TEST_MODE and os.environ.get("WORKBENCH_FAKE_MODEL_SCRIPT"):
        scripted = _scripted_reply()
        return str(scripted[1]), scripted[2]
    target = _analysis_target()
    if on_stage:
        on_stage("sending")
    text = analysis_stream.stream_text(
        target["protocol"], target["endpoint"], target["headers"], target["payload"](prompt),
        idle_seconds=idle_seconds, cancel=cancel, on_event=lambda kind: on_stage and on_stage(
            "writing" if kind == "text" else "thinking"))
    return text, target["label"]


def _configured_model_name():
    try:
        from model_sources import SUBSCRIPTIONS, selected
        from onboarding import settings
        prefs = settings()
        source = selected(prefs)
        if source in SUBSCRIPTIONS:
            return SUBSCRIPTIONS[source][1]
        provider = str(prefs.get("builtin_provider") or prefs.get("provider") or "")
        model = str(prefs.get("builtin_model") or "")
        return f"{provider}:{model}" if provider in {"Ollama", "LM Studio"} else model
    except (OSError, ValueError, KeyError):
        return ""


def analyze_text_to_proposals(source_text: str, source_label: str, *, progress=None, progress_sources=(),
                              cancel=None, budget_chars=None, idle_seconds=None) -> Dict[str, Any]:
    """分析一份记录，产出候选卡片（ADR-0032）。

    整轮归档一次发给模型（装不下时按完整会话分批、顺序执行），不关思考（沿用模型默认），
    没有总时限和单次时限；第一次出问题就带着原因停下，不重试、不留部分结果。
    `progress(stage, batch, batches)` 报告当前阶段；`cancel` 是用户取消的事件。
    """
    text = (source_text or "").strip()
    coverage = {"input_chars": len(text), "archive_chars": len(text), "analyzed_chars": len(text),
                "truncated": False}
    # 分析不占用整条采集链的时限：期间摘掉它，结束后把分析花掉的时间补回去，
    # 自动落地与简报仍然拿到原有的额度。
    outer = collect_deadline.deadline.get()
    started = workbench_runtime.clock().monotonic()
    collect_deadline.deadline.set(None)
    try:
        return _analyze_run(text, source_label, progress, coverage, cancel,
                            budget_chars, idle_seconds)
    finally:
        if outer is not None:
            collect_deadline.deadline.set(outer + workbench_runtime.clock().monotonic() - started)


def _analysis_failure(failure, batches, succeeded, coverage):
    return {
        "ok": False, "status": "cancelled" if failure.cause == analysis_stream.CANCELLED else "failed",
        "proposals": [], "model_used": "",
        "batches": {"total": batches, "succeeded": succeeded},
        "error": redact_error(failure.reason), "failure_cause": failure.cause,
        "failure_kind": "timeout" if failure.cause == analysis_stream.IDLE else "other",
        **coverage,
    }


def _found_lines(found):
    return [f"- {row.get('summary', '')}（{row.get('start_at') or row.get('due_at') or '无日期'}）"
            f" 目标：{str(row.get('goal') or '')[:80]}" for row in found]


def _analyze_run(text, source_label, progress, coverage, cancel, budget_chars, idle_seconds):
    budget = budget_chars or analysis_budget_chars(_configured_model_name())
    batches = split_run_batches(text, budget)
    collect_runtime.set_progress("batches", len(batches))
    if not batches:
        return _analysis_failure(AnalysisFailure(analysis_stream.EMPTY, "没有可分析的内容"), 0, 0, coverage)
    context = _proposal_context(source_label)
    found: List[Dict[str, Any]] = []
    model_used = ""

    beat = [0.0]

    def report(stage, index):
        if progress is not None:
            progress(stage, index, len(batches))
        now = workbench_runtime.clock().monotonic()
        if now - beat[0] >= 20:        # 长时间思考期间让采集记录知道分析还活着，不被判为停滞
            beat[0] = now
            collect_runtime.heartbeat()

    for index, batch in enumerate(batches, 1):
        report("preparing", index)
        prompt = _proposal_prompt(context, source_label, batch, found=_found_lines(found) if index > 1 else ())
        try:
            output, model = call_analysis_model(prompt, idle_seconds=idle_seconds, cancel=cancel,
                                                on_stage=lambda stage, i=index: report(stage, i))
            report("reviewing", index)
            parsed, proposals, error = _parse_proposal_payload(output, offset=len(found))
            if not parsed:
                raise AnalysisFailure(analysis_stream.NOT_JSON,
                                      f"{analysis_stream.CAUSE_TEXT[analysis_stream.NOT_JSON]}（{error}）")
        except AnalysisFailure as failure:
            collect_runtime.advance(failed=True, error_detail=redact_error(failure.reason))
            return _analysis_failure(failure, len(batches), index - 1, coverage)
        collect_runtime.advance()
        model_used = model_used or model
        _attach_evidence(proposals, batch.splitlines(), source_label)
        found = merge_batch_proposals(found, proposals)
    return {
        "ok": True, "status": "success", "proposals": found, "model_used": model_used,
        "batches": {"total": len(batches), "succeeded": len(batches)}, **coverage,
    }


def _attach_evidence(proposals, lines, source_label):
    for proposal in proposals:
        at = resolve_evidence_index(lines, proposal.get("evidence", ""))
        if at >= 0:
            evidence = proposal["evidence"] = lines[at]
            source_day = re.search(r"\b(\d{4}-\d{2}-\d{2})[ T]\d{2}:\d{2}", evidence)
            if source_day:
                proposal["source_day"] = source_day[1]
            session = next((line[4:] for line in reversed(lines[:at]) if line.startswith("### ")), "")
            proposal["source_session"] = re.sub(r"（\d+ 条）$", "", session)
            proposal["supporting_evidence"] = sorted({
                line for line in (resolve_evidence_line(lines, quote)
                                  for quote in proposal.get("supporting_evidence", []))
                if line and line != evidence
            })
        else:
            proposal["evidence"] = ""
            proposal["supporting_evidence"] = []
        # 原文只保留归档里真实存在的行（ADR 0042）；全部对不上时退回只有 evidence，并标记。
        proposal["source_text"] = resolve_source_lines(lines, proposal.get("source_text"))
        proposal["source_text_unmatched"] = not proposal["source_text"]
        if source_label == "手动粘贴文本" and proposal["kind"] == "task" and not proposal["due_at"]:
            proposal["needs_due_confirmation"] = True
