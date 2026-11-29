"""Installation-local onboarding and dispatch preferences."""
import argparse
import base64
import ctypes
import datetime as dt
import io
import json
import os
import shutil
import sys
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from ctypes import wintypes
from pathlib import Path

from config import DATA_DIR, INSTALL_DIR, PORT, TEST_MODE, get_orca_bin
from storage import atomic_write_json, load_json

CONFIG = DATA_DIR / "config"
SETTINGS = CONFIG / "onboarding.json"
ROUTING = CONFIG / "agent_routing.json"
AI = {
    "Gemini": ("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", "x-goog-api-key"),
    "ChatGPT": ("https://api.openai.com/v1/models", "Authorization"),
    "OpenAI 兼容": ("https://api.openai.com/v1/models", "Authorization"),
    "Coding Plan": ("https://coding.dashscope.aliyuncs.com/apps/anthropic/v1/models", "Authorization"),
    "Claude": ("https://api.anthropic.com/v1/models?limit=1", "x-api-key"),
    "DeepSeek": ("https://api.deepseek.com/models", "Authorization"),
    "Kimi": ("https://api.moonshot.cn/v1/models", "Authorization"),
    "豆包": ("https://ark.cn-beijing.volces.com/api/v3/models", "Authorization"),
    "通义千问": ("https://dashscope.aliyuncs.com/compatible-mode/v1/models", "Authorization"),
    "智谱 GLM": ("https://open.bigmodel.cn/api/paas/v4/models", "Authorization"),
    "Grok": ("https://api.x.ai/v1/models", "Authorization"),
    "Ollama": ("http://127.0.0.1:11434/api/tags", ""),
    "LM Studio": ("http://127.0.0.1:1234/v1/models", "Authorization"),
    **dict.fromkeys(("Codex CLI", "Claude Code", "Antigravity", "Gemini CLI", "Cursor",
                     "Windsurf", "Trae", "OpenCode", "Cline/Roo"), ("", "")),
}
ROLES = {"code": "工程实现", "writing": "文案与统筹", "research": "检索与取证",
         "organize": "整理与批处理", "review": "审校与第二意见"}
PRESET = dict(zip(ROLES, ("Codex CLI", "Claude", "Gemini", "DeepSeek", "ChatGPT")))
CHAT_ENDPOINTS = {
    "ChatGPT": "https://api.openai.com/v1/chat/completions",
    "OpenAI 兼容": "https://api.openai.com/v1/chat/completions",
    "Coding Plan": "https://coding.dashscope.aliyuncs.com/v1/chat/completions",
    "Claude": "https://api.anthropic.com/v1/messages",
    "DeepSeek": "https://api.deepseek.com/v1/chat/completions",
    "Kimi": "https://api.moonshot.cn/v1/chat/completions",
    "豆包": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
    "通义千问": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    "智谱 GLM": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
    "Grok": "https://api.x.ai/v1/chat/completions",
    "LM Studio": "http://127.0.0.1:1234/v1/chat/completions",
    "Ollama": "http://127.0.0.1:11434/v1/chat/completions",
}
LOCK = threading.RLock()
COLLECT_LOCK = threading.Lock()


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def dpapi(raw, decrypt=False):
    if os.name != "nt":
        raise ValueError("密钥写入仅在 Windows 上可用。")
    buffer = ctypes.create_string_buffer(raw)
    data = Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not operation(ctypes.byref(data), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows DPAPI failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def settings():
    with LOCK:
        return load_json(SETTINGS) if SETTINGS.exists() else {}


def update_settings(**changes):
    with LOCK:
        value = settings()
        value.update(changes)
        atomic_write_json(SETTINGS, value)


def _vault():
    path = CONFIG / "credentials.dpapi.json"
    return path, load_json(path) if path.exists() else {}


def credential(provider):
    with LOCK:
        _, contents = _vault()
        sealed = contents.get(provider)
    return dpapi(base64.b64decode(sealed), decrypt=True).decode() if sealed else ""


def save_credential(provider, value):
    with LOCK:
        path, contents = _vault()
        if value:
            contents[provider] = base64.b64encode(dpapi(value.encode())).decode()
        else:
            contents.pop(provider, None)
        atomic_write_json(path, contents)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def custom_endpoint(value):
    endpoint = urlsplit(value.strip())
    if not value.strip():
        return ""
    loopback = endpoint.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or not (endpoint.scheme == "https" or endpoint.scheme == "http" and loopback)):
        raise ValueError("Invalid endpoint.")
    return endpoint.geturl().rstrip("/").removesuffix("/chat/completions")


def probe_provider(provider, value, endpoint=""):
    url, header = AI[provider]
    if endpoint:
        url = endpoint + "/models"
    if not url:
        raise ValueError("此工具使用本机客户端，请在客户端完成登录。")
    headers = {"anthropic-version": "2023-06-01"} if provider == "Claude" else {}
    if header and value:
        headers[header] = f"Bearer {value}" if header == "Authorization" else value
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            urllib.request.Request(url, headers=headers), timeout=8
        ) as response:
            return 200 <= response.status < 300
    except (OSError, ValueError):
        return False


def discover_wechat():
    return shutil.which("wechat-cli.exe") or shutil.which("wechat-cli")


def status():
    with LOCK:
        _, credentials = _vault()
        routing = load_json(ROUTING) if ROUTING.exists() else {}
        return {
            "settings": settings(), "catalog": {k: bool(v[0]) for k, v in AI.items()},
            "roles": ROLES, "preset": PRESET, "routing": routing,
            "keys": list(credentials), "wechat_available": bool(discover_wechat()),
            "orca_available": bool(get_orca_bin()), "orca_enabled": settings().get("orca", False),
            "demo_workspace": str(INSTALL_DIR / "demo-workspace"),
            "data": str(DATA_DIR), "python": ".".join(map(str, sys.version_info[:3])), "port": PORT,
            "proxy": bool(urllib.request.getproxies()),
        }


def save_step(step, body):
    if step == "messages":
        frequency = body.get("frequency")
        if frequency not in {"manual", "two_hours", "morning_evening"}:
            raise ValueError("请选择采集频率。")
        requested = body.get("wechat") is True
        cli = discover_wechat() if requested else None
        if cli:
            atomic_write_json(CONFIG / "wechat.json", {
                "wechat_cli": cli, "dynamic_groups": {"enabled": True},
                "dynamic_context": {"enabled": True},
            })
        update_settings(step=2, message_source="wechat" if requested else "manual",
                        wechat=bool(cli), frequency=frequency,
                        wechat_automation=bool(cli and body.get("automation") is True))
        return {"wechat": bool(cli), "fallback": requested and not cli}
    if step == "ai":
        selected = [name for name in AI if name in body.get("selected", [])]
        matrix = body.get("routing", {})
        routing = {}
        for kind in ROLES:
            row = matrix.get(kind, {})
            agent = row.get("agent", "")
            model = str(row.get("model", "")).strip()[:100]
            routing[kind] = {"agent": agent if agent in selected else "手动选择", "model": model}
        builtin = body.get("builtin_provider")
        builtin = builtin if builtin in selected and AI.get(builtin, ("", ""))[0] else ""
        model = str(body.get("builtin_model", "")).strip()[:100]
        changes = {}
        if "provider" in body and AI.get(body["provider"], ("", ""))[0]:
            changes["provider"] = body["provider"]
        if "custom_api" in body:
            changes["custom_api"] = custom_endpoint(body["custom_api"])
        with LOCK:
            if body.get("preserve_routes") is True and ROUTING.exists():
                previous = load_json(ROUTING)
                for kind in ROLES.keys() - matrix.keys():
                    if kind in previous:
                        routing[kind] = previous[kind]
            atomic_write_json(ROUTING, routing)
            update_settings(step=3, tools=selected, builtin_provider=builtin, builtin_model=model,
                            orca=bool(body.get("orca") is True and get_orca_bin()), **changes)
        return {}
    if step == "credential":
        provider, secret = body.get("provider"), body.get("key", "")
        if provider not in AI or not AI[provider][0] or not isinstance(secret, str):
            raise ValueError("请选择可测试的 API 服务。")
        if len(secret) > 4096 or any(not 32 < ord(char) < 127 for char in secret):
            raise ValueError("密钥格式无效。")
        if TEST_MODE:
            raise ValueError("隔离预览禁用真实服务连接。")
        if body.get("remove") is True:
            save_credential(provider, "")
            return {"saved": False}
        value = secret or credential(provider)
        endpoint = ""
        if provider in {"OpenAI 兼容", "Coding Plan"}:
            endpoint = custom_endpoint(body.get("custom_api", settings().get("custom_api", "")))
        connected = probe_provider(provider, value, endpoint) if endpoint else probe_provider(provider, value)
        if not connected:
            raise ValueError("连接失败。请检查密钥、账号权限和网络。")
        if secret:
            save_credential(provider, secret)
        if "custom_api" in body and provider in {"OpenAI 兼容", "Coding Plan"}:
            update_settings(custom_api=endpoint)
        return {"connected": True, "saved": bool(value)}
    if step == "schedule":
        mode = body.get("mode")
        if mode not in {"local", "google"}:
            raise ValueError("Invalid schedule mode.")
        update_settings(step=4, schedule_mode=mode)
        return {}
    if step == "complete":
        update_settings(step=4, complete=True)
        return {}
    if step == "demo":
        (INSTALL_DIR / "demo-workspace").mkdir(exist_ok=True)
        return {}
    raise ValueError("Unknown onboarding step.")


def routing_for(kind, scoped=False):
    if not ROUTING.exists():
        return ""
    selected = ROLES.get(kind)
    if not selected:
        return ""
    matrix = load_json(ROUTING)
    lines = []
    for role in (kind, "review") if kind != "review" and not scoped else (kind,):
        row = matrix.get(role, {})
        agent = row.get("agent")
        if agent and agent != "手动选择":
            model = row.get("model")
            lines.append(f"- {ROLES[role]}：{agent}" + (f"（{model}）" if model else ""))
    return "\n".join(lines)


def generate_for_provider(provider, model, prompt, timeout=55):
    if provider == "Gemini" and not TEST_MODE:
        from llm_service import _call_gemini_rest_with_model
        value = credential(provider)
        if value:
            return _call_gemini_rest_with_model(prompt, value, timeout, model_name=model,
                                               opener=urllib.request.build_opener(NoRedirect()).open)
    endpoint = CHAT_ENDPOINTS.get(provider)
    if provider in {"OpenAI 兼容", "Coding Plan"}:
        custom = settings().get("custom_api")
        if custom:
            endpoint = custom + "/chat/completions"
    if not model or not endpoint or TEST_MODE:
        return False, "请在分工矩阵中为该任务配置可用模型", ""
    value = credential(provider)
    if not value and provider not in {"Ollama", "LM Studio"}:
        return False, "该服务尚未配置 API 密钥", ""
    if provider != "Claude":
        from llm_service import call_openai_compatible
        return call_openai_compatible(prompt, endpoint.removesuffix("/chat/completions"),
                                      model, value, timeout)
    headers = {"Content-Type": "application/json", "x-api-key": value, "anthropic-version": "2023-06-01"}
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 4096}
    request = urllib.request.Request(endpoint, json.dumps(payload).encode(), headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            data = json.load(response)
        output = "\n".join(item["text"] for item in data["content"] if item.get("type") == "text")
        return bool(output), output or "模型未返回正文", f"{provider} · {model}"
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return False, "模型暂不可用", ""


def generate_for_route(kind, prompt):
    row = load_json(ROUTING).get(kind, {}) if ROUTING.exists() else {}
    return generate_for_provider(row.get("agent"), row.get("model"), prompt)


def collect_wechat():
    if TEST_MODE or not settings().get("wechat"):
        return 1, "", "微信采集未启用。"
    if not COLLECT_LOCK.acquire(blocking=False):
        return 1, "", "采集正在运行。"
    try:
        from scripts import wechat_collector as collector
        collector.INBOX_DIR = DATA_DIR / "inbox/wechat"
        collector.WATERMARK_PATH = collector.INBOX_DIR / "_watermark.json"
        collector.ATTACHMENTS_LEDGER_PATH = collector.INBOX_DIR / "_attachments_ledger.json"
        collector.LOCK_PATH = collector.INBOX_DIR / ".collector.lock"
        collector.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        output = io.StringIO()
        def capture(*args, **kwargs):
            kwargs.pop("file", None)
            print(*args, **kwargs, file=output)
        collector.print = capture
        try:
            result = collector._run_collection(argparse.Namespace(
                config=CONFIG / "wechat.json", hours=None, no_upload=True,
                no_advance=False, no_bind=True,
            ))
        finally:
            del collector.print
        return result, output.getvalue(), ""
    except (OSError, ValueError, KeyError):
        return 1, "", "采集失败。请检查本机微信采集工具配置。"
    finally:
        COLLECT_LOCK.release()


def run_scheduled_wechat(now, follow_up):
    value = settings()
    frequency = value.get("frequency")
    due = ((frequency == "two_hours" and now.hour % 2 == 0)
           or (frequency == "morning_evening" and now.hour in {9, 21}))
    slot = now.strftime("%Y-%m-%d %H")
    if not value.get("wechat") or not due or slot == value.get("wechat_schedule_slot"):
        return None
    code, output, _ = collect_wechat()
    if code == 0:
        update_settings(wechat_schedule_slot=slot)
        if value.get("wechat_automation"):
            follow_up(json.loads(output))
    return code


def start_wechat_schedule(follow_up):
    def run():
        from config import LOGGER
        sleep = threading.Event().wait
        while True:
            try:
                code = run_scheduled_wechat(dt.datetime.now(), follow_up)
                if code is not None:
                    LOGGER.info("Scheduled WeChat collection completed with status %s", code)
            except Exception as exc:
                LOGGER.warning("Scheduled WeChat pipeline failed: %s", type(exc).__name__)
            sleep(120)

    if not TEST_MODE:
        threading.Thread(target=run, name="wechat-schedule", daemon=True).start()
