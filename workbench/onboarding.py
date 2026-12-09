"""Installation-local onboarding and dispatch preferences."""
import argparse
import base64
import ctypes
import datetime as dt
import hashlib
import http.client
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from urllib.parse import urlsplit
from ctypes import wintypes
from pathlib import Path
from agent_catalog import (
    AGENT_COMMANDS,
    SELECTABLE_ASSISTANTS,
    SETTINGS_KEY_ALIASES as ASSISTANT_ALIASES,
    assistant_to_agent_map,
)
from config import (
    BASE_DIR,
    CALENDARS,
    TASK_LISTS,
    DATA_DIR,
    DRIVE_ENABLED,
    GOOGLE_ENABLED,
    WORKBENCH_CONFIG,
    GOOGLE_KERNEL_CONFIG,
    INSTALL_DIR,
    PORT,
    PACKAGED_INSTALL,
    TEST_MODE,
    WECHAT_DIR,
    SCRIPTS_DIR,
    effective_time_zone,
)
from collect_deadline import bounded_lock, checkpoint
from config import _expand_path, normalize_wechat_schedule
from process_tree import run_process_tree
from storage import atomic_write_json, load_json
import wechat_collect_runtime as collect_runtime
from wechat_diagnostics import configured_private_values, redact_error
from onboarding_preferences import (
    dispatch_routing_preferences,
    generate_for_provider,
    routing_all,
    routing_for,
    save_step,
)

CONFIG = DATA_DIR / "config"
SETTINGS = CONFIG / "onboarding.json"
ROUTING = CONFIG / "agent_routing.json"
DEMO_WORKSPACE = (INSTALL_DIR if PACKAGED_INSTALL else DATA_DIR) / "demo-workspace"


def normalize_assistant_keys(keys):
    """把助手键归一成规范标识并去重（保持顺序，忽略非字符串与空值）。"""
    out = []
    for key in keys if isinstance(keys, (list, tuple)) else []:
        text = key.strip() if isinstance(key, str) else ""
        if not text:
            continue
        canon = ASSISTANT_ALIASES.get(text, text)
        if canon not in out:
            out.append(canon)
    return out
AI = {
    "Gemini": ("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", "x-goog-api-key"),
    "ChatGPT": ("https://api.openai.com/v1/models", "Authorization"),
    "OpenAI 兼容": ("https://api.openai.com/v1/models", "Authorization"),
    "Claude": ("https://api.anthropic.com/v1/models?limit=1", "x-api-key"),
    "DeepSeek": ("https://api.deepseek.com/models", "Authorization"),
    "Kimi": ("https://api.moonshot.cn/v1/models", "Authorization"),
    "豆包": ("https://ark.cn-beijing.volces.com/api/v3/models", "Authorization"),
    "通义千问": ("https://dashscope.aliyuncs.com/compatible-mode/v1/models", "Authorization"),
    "智谱 GLM": ("https://open.bigmodel.cn/api/paas/v4/models", "Authorization"),
    "Grok": ("https://api.x.ai/v1/models", "Authorization"),
    "Ollama": ("http://127.0.0.1:11434/api/tags", ""),
    "LM Studio": ("http://127.0.0.1:1234/v1/models", "Authorization"),
}
# 本机执行助手的凭据条目与 Agent Catalog 同源：它们不用 API 密钥，只标记本机客户端。
# Claude/DeepSeek 同时也是模型服务，已有条目保留其接口地址。
AI.update({key: AI.get(key, ("", "")) for key in SELECTABLE_ASSISTANTS})
ROLES = {"code": "工程实现", "writing": "文案与统筹", "research": "检索与取证",
         "organize": "整理与批处理", "review": "审校与第二意见"}
PRESET = dict(zip(ROLES, ("Codex CLI", "Claude", "Antigravity", "DeepSeek", "Claude")))
CHAT_ENDPOINTS = {
    "ChatGPT": "https://api.openai.com/v1/chat/completions",
    "OpenAI 兼容": "https://api.openai.com/v1/chat/completions",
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
GOOGLE_PREFERENCE_KEYS = ("drive_upload_attachments", "drive_attachment_max_mb", "drive_card_sync",
                          "skip_delete_remote_confirm", "google_source_category_map",
                          "google_enabled", "drive_enabled")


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


def settings(*, include_env=True):
    with bounded_lock(LOCK):
        defaults = {"brief_mode": "daily", "brief_time": "09:00", "owner_name": "",
                    "message_source": "manual",
                    "drive_upload_attachments": False, "drive_attachment_max_mb": 10, "drive_card_sync": False,
                    "skip_delete_remote_confirm": False, "google_source_category_map": {}}
        if SETTINGS.exists():
            value = load_json(SETTINGS)
        else:
            value = {}
        result = {**defaults, **value}
        for key in ("brief_mode", "brief_time", "owner_name", "time_zone"):
            if key not in value:
                result[key] = WORKBENCH_CONFIG.get(key, "auto" if key == "time_zone" else "")
        result["google_enabled"] = GOOGLE_ENABLED
        result["drive_enabled"] = DRIVE_ENABLED
        result.pop("orca", None)  # Retire the setting when reading older profiles.
        result.pop("wechat_automation", None)  # Retire auto-apply setting (ADR-0024).
        configured_owner = os.environ.get("WORKBENCH_OWNER", "").strip() if include_env else ""
        saved_owner = result["owner_name"]
        result["owner_name"] = configured_owner or (
            saved_owner.strip() if isinstance(saved_owner, str) else "")
        if isinstance(result.get("tools"), list):
            result["tools"] = normalize_assistant_keys(result["tools"])
        if result.get("brief_mode") not in {"daily", "wechat", "off"}:
            result["brief_mode"] = "daily"
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(result.get("brief_time") or "")):
            result["brief_time"] = "09:00"
        for key in ("drive_upload_attachments", "skip_delete_remote_confirm", "drive_card_sync"):
            result[key] = result[key] is True
        limit = result["drive_attachment_max_mb"]
        result["drive_attachment_max_mb"] = attachment_limit(limit) if valid_attachment_limit(limit) else 10
        mapping = result["google_source_category_map"]
        result["google_source_category_map"] = (
            {key: value for key, value in mapping.items() if isinstance(value, str)}
            if isinstance(mapping, dict) else {})
        return result


def valid_attachment_limit(value):
    return type(value) in {int, float} and (type(value) is int or math.isfinite(value))


def attachment_limit(value):
    return min(100, max(1, value))


def update_settings(**changes):
    with bounded_lock(LOCK):
        if "tools" in changes:
            changes["tools"] = normalize_assistant_keys(changes["tools"])
        value = settings(include_env=False)
        value.update(changes)
        atomic_write_json(SETTINGS, value)
        public_config = dict(WORKBENCH_CONFIG)
        for key in ("owner_name", "brief_mode", "brief_time", "time_zone"):
            if key in changes:
                public_config[key] = str(changes[key])
        if public_config != WORKBENCH_CONFIG:
            from config import save_config
            saved = save_config(DATA_DIR, "workbench.json", public_config)
            WORKBENCH_CONFIG.clear()
            WORKBENCH_CONFIG.update(saved)


def _use_dpapi() -> bool:
    return os.name == "nt"


def _vault():
    filename = "credentials.dpapi.json" if _use_dpapi() else "credentials.local.json"
    path = CONFIG / filename
    return path, load_json(path) if path.exists() else {}


def credential_names():
    with LOCK:
        return _vault()[1].keys()


def credential(provider):
    with LOCK:
        _, contents = _vault()
        sealed = contents.get(provider)
    if not sealed:
        return ""
    if _use_dpapi():
        return dpapi(base64.b64decode(sealed), decrypt=True).decode()
    if isinstance(sealed, str) and sealed.startswith("b64:"):
        return base64.b64decode(sealed[4:]).decode("utf-8")
    return str(sealed)


def save_credential(provider, value):
    with LOCK:
        path, contents = _vault()
        if value:
            if _use_dpapi():
                contents[provider] = base64.b64encode(dpapi(value.encode())).decode()
            else:
                contents[provider] = "b64:" + base64.b64encode(value.encode("utf-8")).decode("ascii")
        else:
            contents.pop(provider, None)
        atomic_write_json(path, contents)
        if not _use_dpapi() and path.exists():
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass


# --- 私用主力模型迁移（只在本机私用档位手动执行） ---------------------------
# 旧的私用配置保存在环境变量 / HKCU\Environment 里，新设置页 section#settings-panel-model
# 把接口地址、模型名写进 01_state/preferences/settings.json，把密钥用 DPAPI 密封进
# 01_state/preferences/credentials.dpapi.json。迁移只搬运这三项，且幂等：
# 目标已有有效配置时原样保留。
PRIVATE_MODEL_LEGACY_VARS = {
    "custom_api": ("OPENAI_BASE_URL", "WORKBENCH_OPENAI_BASE_URL"),
    "model": ("OPENAI_MODEL", "WORKBENCH_OPENAI_MODEL"),
    "key": ("OPENAI_API_KEY", "WORKBENCH_OPENAI_API_KEY"),
    "gemini_model": ("WORKBENCH_GEMINI_MODEL",),
    "gemini_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "coding_plan_key": ("CODING_PLAN_KEY", "WORKBENCH_CODING_PLAN_KEY"),
}
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_BOHRIUM_BASE = "https://open.bohrium.com/openapi/model-gateway/v1"
DEFAULT_BOHRIUM_MODEL = "deepseek-v4.1-flash-1017"
LOCAL_MODEL_PROVIDERS = {"Ollama", "LM Studio"}


def _legacy_model_lookup(names):
    from llm_service import _get_env_or_hkcu

    return (_get_env_or_hkcu(tuple(names)) or "").strip()


def _key_fingerprint(value):
    """Non-reversible audit fingerprint so reports never echo key material."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:10] if value else ""


def plan_private_model_migration(lookup=None, current=None, stored_keys=None):
    """Decide the private main-model target without writing anything.

    Returns a dict shaped for both the CLI report and tests. The raw key is kept
    under the private "_key" field only; callers must strip it before printing.
    """
    lookup = lookup or _legacy_model_lookup
    current = settings() if current is None else current
    provider = str(current.get("builtin_provider") or "").strip()
    model = str(current.get("builtin_model") or "").strip()
    keys = set(credential_names() if stored_keys is None else stored_keys)
    base = {
        "target_settings": str(SETTINGS),
        "target_credentials": str(SETTINGS.parent / "credentials.dpapi.json"),
    }
    if provider and model and (provider in keys or model_key_optional(provider, current.get("custom_api"))):
        return {**base, "state": "already_configured", "write": False,
                "provider": provider, "model": model,
                "custom_api": str(current.get("custom_api") or ""), "key_fingerprint": ""}
    legacy = {field: lookup(names) for field, names in PRIVATE_MODEL_LEGACY_VARS.items()}
    sources = {field: bool(value) for field, value in legacy.items() if field != "key"}
    if legacy["model"]:
        return {**base, "state": "migrate", "write": True, "provider": "OpenAI 兼容",
                "model": legacy["model"], "custom_api": legacy["custom_api"],
                "_key": legacy["key"], "key_fingerprint": _key_fingerprint(legacy["key"]),
                "sources": sources}
    if legacy["gemini_key"]:
        return {**base, "state": "migrate", "write": True, "provider": "Gemini",
                "model": legacy["gemini_model"] or DEFAULT_GEMINI_MODEL, "custom_api": "",
                "_key": legacy["gemini_key"], "key_fingerprint": _key_fingerprint(legacy["gemini_key"]),
                "sources": sources}
    if legacy["coding_plan_key"]:
        return {**base, "state": "migrate", "write": True, "provider": "OpenAI 兼容",
                "model": DEFAULT_BOHRIUM_MODEL, "custom_api": DEFAULT_BOHRIUM_BASE,
                "_key": legacy["coding_plan_key"],
                "key_fingerprint": _key_fingerprint(legacy["coding_plan_key"]), "sources": sources}
    return {**base, "state": "no_legacy", "write": False, "sources": sources,
            "key_fingerprint": ""}


def migrate_private_model(*, dry_run=False, lookup=None):
    """One-time migration of a legacy ambient model config into the settings page.

    The single public runtime reads model configuration only from the settings
    page and the credential vault, so a pre-0.3 install that kept its model in
    environment variables or HKCU\\Environment can import it here exactly once.
    Isolated previews never touch private credentials. The raw key is written
    through DPAPI and is never returned, logged or printed — reports carry only
    a fingerprint.
    """
    if TEST_MODE:
        return {"ok": False, "state": "unsupported_mode",
                "error": "隔离预览不读写凭据"}
    plan = plan_private_model_migration(lookup)
    report = {key: value for key, value in plan.items() if key != "_key"}
    if not plan["write"]:
        report.update(ok=True, applied=False)
        return report
    if dry_run:
        report.update(ok=True, applied=False, dry_run=True)
        return report
    if plan["_key"]:
        save_credential(plan["provider"], plan["_key"])
    update_settings(builtin_provider=plan["provider"], builtin_model=plan["model"],
                    provider=plan["provider"], custom_api=plan["custom_api"])
    report.update(ok=True, applied=True, dry_run=False)
    return report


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


def model_key_optional(provider, endpoint=""):
    if not endpoint:
        return provider in LOCAL_MODEL_PROVIDERS
    return urlsplit(endpoint).hostname in {"localhost", "127.0.0.1", "::1"}


class _WaitForModel:
    def connect(self):
        super().connect()
        # The TCP/TLS connection is bounded by the caller. Once connected,
        # reasoning may take an arbitrary time before response headers arrive.
        self.sock.settimeout(None)


class _ModelHTTPConnection(_WaitForModel, http.client.HTTPConnection):
    pass


class _ModelHTTPSConnection(_WaitForModel, http.client.HTTPSConnection):
    pass


class _ModelHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_ModelHTTPConnection, request)


class _ModelHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_ModelHTTPSConnection, request, context=self._context)


def provider_opener(url, *, wait_for_model=False):
    handlers = [NoRedirect()]
    if model_key_optional(None, url):
        handlers.append(urllib.request.ProxyHandler({}))
    if wait_for_model:
        handlers.extend((_ModelHTTPHandler(), _ModelHTTPSHandler()))
    return urllib.request.build_opener(*handlers)


def probe_provider(provider, value, endpoint=""):
    url, header = AI[provider]
    if endpoint:
        endpoint = custom_endpoint(endpoint)
        url = endpoint + "/models"
        if provider == "Ollama" and not endpoint.endswith("/v1"):
            url = endpoint + "/api/tags"
    if not url:
        raise ValueError("此工具使用本机客户端，请在客户端完成登录。")
    if not value and not model_key_optional(provider, endpoint):
        return False
    headers = {"anthropic-version": "2023-06-01"} if provider == "Claude" else {}
    if header and value:
        headers[header] = f"Bearer {value}" if header == "Authorization" else value
    try:
        with provider_opener(url).open(
            urllib.request.Request(url, headers=headers), timeout=8
        ) as response:
            return 200 <= response.status < 300
    except (OSError, ValueError):
        return False


def discover_wechat():
    candidates = [os.environ.get("WECHAT_CLI_PATH", ""), settings().get("wechat_cli_path", "")]
    for cfg_path in (CONFIG / "wechat.json",):
        try:
            document = load_json(cfg_path)
            value = document.get("cli_path", document.get("wechat_cli", ""))
            if value:
                candidates.append(_expand_path(value, DATA_DIR))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return shutil.which("wechat-cli.exe") or shutil.which("wechat-cli")


def wechat_config_path():
    return CONFIG / "wechat.json"


def _parse_csv_list(raw):
    if isinstance(raw, list):
        items = [str(item).strip() for item in raw]
    elif isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,，\n]+", raw)]
    else:
        items = []
    return list(dict.fromkeys(item for item in items if item))


def wechat_filter_config():
    cfg_path = wechat_config_path()
    try:
        doc = load_json(cfg_path) if cfg_path.is_file() else {}
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    dyn_groups = doc.get("dynamic_groups") if isinstance(doc.get("dynamic_groups"), dict) else {}
    dyn_ctx = doc.get("dynamic_context") if isinstance(doc.get("dynamic_context"), dict) else {}
    from wechat_drive import archive_folder
    from wechat_rules import effective_rules
    folder = archive_folder(doc)
    if isinstance(doc.get("sources"), dict):
        sources = {"groups": doc["sources"].get("groups", True) is True,
                   "private": doc["sources"].get("private", True) is True}
    else:
        # A file written before the sources switch keeps its historical defaults.
        sources = {"groups": bool(dyn_groups.get("enabled", False)),
                   "private": bool(dyn_ctx.get("enabled", True))}
    return {
        "dynamic_groups": bool(dyn_groups.get("enabled", True)),
        "dynamic_context": bool(dyn_ctx.get("enabled", True)),
        "sources": sources,
        "rules": effective_rules(doc),
        "exclude_group_keywords": _parse_csv_list(dyn_groups.get("exclude_group_keywords")),
        "sessions": _parse_csv_list(doc.get("sessions")),
        "dynamic_only": doc.get("dynamic_only") is True,
        "drive_archive_enabled": doc.get("drive_archive_enabled") is True,
        "drive_archive_folder": folder,
        "session_rules": doc.get("session_rules", {}),
        "legacy_archive_names": [row["chat"] for row in doc.get("isolated_sessions", [])
                                 if isinstance(row, dict) and isinstance(row.get("chat"), str)],
        "scheduled_auto_bind": bool(settings().get("scheduled_auto_bind", False)),
    }


def wechat_schedule_config():
    """Resolve the effective collection cadence for this installation.

    New schedule keys in settings win; a schedule stored only in wechat.json is
    used next; otherwise legacy frequency/custom_* values are mapped.
    """
    preferences = settings()
    cfg_path = wechat_config_path()
    try:
        document = load_json(cfg_path) if cfg_path.is_file() else {}
    except (OSError, ValueError):
        document = {}
    if not isinstance(document, dict):
        document = {}
    if str(preferences.get("wechat_schedule_mode") or "").strip():
        return normalize_wechat_schedule({
            "schedule_mode": preferences.get("wechat_schedule_mode"),
            "interval_hours": (preferences.get("wechat_interval_hours")
                               or preferences.get("interval_hours")),
            "fixed_times": (preferences.get("wechat_fixed_times")
                            or preferences.get("fixed_times")),
        })
    if str(document.get("schedule_mode") or "").strip():
        return normalize_wechat_schedule(document)
    if preferences.get("frequency") or document.get("frequency"):
        return normalize_wechat_schedule(preferences if preferences.get("frequency") else document)
    return normalize_wechat_schedule(document or preferences)


def _legacy_schedule_fields(schedule):
    """Mirror a new schedule onto the legacy frequency fields for old UIs."""
    if schedule["schedule_mode"] == "manual":
        return {"frequency": "manual", "custom_mode": "hours", "custom_hours": 0, "custom_times": []}
    if schedule["schedule_mode"] == "interval":
        hours = int(schedule["interval_hours"])
        if hours == 2:
            return {"frequency": "two_hours", "custom_mode": "hours",
                    "custom_hours": 2, "custom_times": []}
        return {"frequency": "custom", "custom_mode": "hours",
                "custom_hours": hours, "custom_times": []}
    times = list(schedule["fixed_times"])
    if times == ["09:00", "21:00"]:
        return {"frequency": "morning_evening", "custom_mode": "times",
                "custom_hours": 0, "custom_times": [9, 21]}
    return {"frequency": "custom", "custom_mode": "times", "custom_hours": 0,
            "custom_times": sorted({int(item[:2]) for item in times})}


def _schedule_from_messages_body(body):
    """Validate `POST /api/setup/messages` schedule fields and legacy fallbacks."""
    source = {}
    if "schedule_mode" in body:
        source = {
            "schedule_mode": body.get("schedule_mode"),
            "interval_hours": body.get("interval_hours"),
            "fixed_times": body.get("fixed_times"),
        }
    else:
        source = {
            "frequency": body.get("frequency"),
            "custom_mode": body.get("custom_mode"),
            "custom_hours": body.get("custom_hours"),
            "custom_times": body.get("custom_times"),
        }
    try:
        return normalize_wechat_schedule(source, strict=True)
    except ValueError as exc:
        message = str(exc)
        if "interval_hours" in message:
            raise ValueError("采集间隔需为 1 到 24 的整数小时。") from None
        if "fixed_times" in message:
            raise ValueError("定点采集时间需使用 HH:MM 格式。") from None
        if "schedule_mode" in message or "frequency" in message:
            raise ValueError("请选择有效的采集周期。") from None
        raise


def save_wechat_filters(body, cli_path=None, schedule=None):
    cfg_path = wechat_config_path()
    try:
        doc = load_json(cfg_path) if cfg_path.is_file() else {}
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if cli_path:
        doc["cli_path"] = cli_path
    elif not doc.get("cli_path", doc.get("wechat_cli")):
        found = discover_wechat()
        if found:
            doc["cli_path"] = found
    resolved_schedule = schedule
    if resolved_schedule is None and not doc.get("schedule_mode") and not doc.get("frequency"):
        preferences = settings()
        resolved_schedule = normalize_wechat_schedule(
            preferences if preferences.get("frequency") else doc,
        )
    if resolved_schedule is not None:
        doc.update(normalize_wechat_schedule(resolved_schedule))
    dyn_groups = dict(doc.get("dynamic_groups") or {}) if isinstance(doc.get("dynamic_groups"), dict) else {}
    dyn_ctx = dict(doc.get("dynamic_context") or {}) if isinstance(doc.get("dynamic_context"), dict) else {}
    if "dynamic_groups" in body:
        dyn_groups["enabled"] = body["dynamic_groups"] is True
    else:
        dyn_groups.setdefault("enabled", True)
    if "exclude_group_keywords" in body:
        dyn_groups["exclude_group_keywords"] = _parse_csv_list(body.get("exclude_group_keywords"))
    if "dynamic_context" in body:
        dyn_ctx["enabled"] = body["dynamic_context"] is True
    else:
        dyn_ctx.setdefault("enabled", True)
    if "sessions" in body:
        doc["sessions"] = _parse_csv_list(body.get("sessions"))
    if "dynamic_only" in body:
        doc["dynamic_only"] = body["dynamic_only"] is True
    if "drive_archive_enabled" in body:
        doc["drive_archive_enabled"] = body["drive_archive_enabled"] is True
    if "session_rules" in body:
        from config import wechat_session_rules
        doc["session_rules"] = wechat_session_rules(body["session_rules"])
    if "rules" in body:
        from wechat_rules import normalize_rules
        doc["rules"] = normalize_rules(body["rules"])
    if "sources" in body:
        sources = body["sources"] if isinstance(body["sources"], dict) else {}
        doc["sources"] = {"groups": sources.get("groups", True) is True,
                          "private": sources.get("private", True) is True}
    if "wechat" in body:
        doc["enabled"] = body["wechat"] is True and bool(cli_path)
    doc["dynamic_groups"] = dyn_groups
    doc["dynamic_context"] = dyn_ctx
    atomic_write_json(cfg_path, doc)


def ensure_drive_layout():
    """Create the standard Personal_Workbench tree once Drive is connected."""
    if not GOOGLE_KERNEL_CONFIG.get("enabled") or not GOOGLE_KERNEL_CONFIG.get("drive", {}).get("enabled"):
        return {"ok": False, "reason": "drive_disabled"}
    try:
        import drive_layout
        return drive_layout.ensure_layout()
    except Exception as exc:  # noqa: BLE001 - 连接成功但目录没建好时仍要让用户进得去
        logging.getLogger(__name__).warning("Drive layout setup failed: %s", exc)
        return {"ok": False, "reason": "layout_failed"}


def configure_wechat_drive(body=None):
    """Point the WeChat archive at the standard Drive location for this installation."""
    from wechat_drive import resolve_archive_folder

    path = wechat_config_path()
    document = load_json(path) if path.is_file() else {}
    folder = resolve_archive_folder(document)
    folders = dict(document.get("drive_folders") or document.get("drive_ids") or {})
    folders["root"] = folder["root"]
    folders["wechat_inbox"] = folder["id"]
    atomic_write_json(path, {**document, "drive_folders": folders})
    return folder


def _wechat_cli_env():
    """Return the canonical wechat-cli environment from scripts/wechat_collector.py.

    wechat-cli ships in its own Python venv. When workbench itself is launched by
    a uv shim, PYTHONHOME/PYTHONPATH point at the workbench interpreter and make
    the external tool mix standard-library versions ("SRE module mismatch").
    The collector owns the single env builder so standalone and in-process paths
    cannot drift apart.
    """
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from scripts.wechat_collector import build_wechat_cli_env
    return build_wechat_cli_env()


def _summarize_wechat_failure(raw, limit=240):
    return redact_error(raw, private=configured_private_values(wechat_config_path()), limit=limit)


def probe_wechat_runtime(cli_path=None):
    """Verify not just that wechat-cli exists on disk, but that it can read local WeChat sessions."""
    cli = cli_path or discover_wechat()
    if not cli or not Path(cli).is_file():
        return {"available": False, "ready": False, "tool": "",
                "reason": "未找到 wechat-cli 工具；可先使用「粘贴文本」建卡，或在安装工具后重试。"}
    try:
        proc = run_process_tree(
            [cli, "sessions", "--limit", "1", "--format", "json"],
            timeout=6, env=_wechat_cli_env(),
        )
    except subprocess.TimeoutExpired:
        return {"available": True, "ready": False, "tool": cli,
                "reason": "wechat-cli 响应超时，请确认本机微信已登录并处于运行状态。"}
    except OSError as exc:
        return {"available": True, "ready": False, "tool": cli,
                "reason": f"无法启动 wechat-cli（{_summarize_wechat_failure(exc)}）。"}
    if proc.returncode != 0:
        detail = _summarize_wechat_failure(proc.stderr or proc.stdout or "")
        return {"available": True, "ready": False, "tool": cli,
                "reason": f"检测到工具，但当前无法读取微信会话：{detail or f'退出码 {proc.returncode}'}"}
    try:
        items = json.loads(proc.stdout or "[]")
        if isinstance(items, list):
            return {"available": True, "ready": True, "tool": cli,
                    "reason": "已连接到本机微信，可正常读取会话。"}
    except ValueError:
        pass
    return {"available": True, "ready": False, "tool": cli,
            "reason": "wechat-cli 返回了不可识别的会话格式，请检查微信版本兼容性。"}


def detect_agents():
    """Report local CLI agents found on PATH without launching them."""
    found = []
    for label, commands in AGENT_COMMANDS.items():
        for command in commands:
            path = shutil.which(command) or shutil.which(command + ".exe")
            if path:
                found.append({"label": label, "command": command, "path": path})
                break
    return {"installed": found}


def install_wechat_collector(dry_run=False):
    """Run the bundled installer and surface its final JSON status."""
    current = discover_wechat()
    if current and not dry_run:
        return {"state": "ready", "message": "微信采集工具已就绪", "tool": current}
    script = Path(os.environ.get("WORKBENCH_INSTALL_SCRIPT")
                  or SCRIPTS_DIR / "install_wechat_collector.ps1")
    if os.name != "nt":
        return {"state": "unsupported", "message": "本机自动安装仅在 Windows 上可用", "tool": ""}
    if not script.is_file():
        return {"state": "missing", "message": "未找到安装脚本", "tool": ""}
    command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(script), "-Json"]
    if dry_run:
        command.append("-DryRun")
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=240)
    except (OSError, subprocess.TimeoutExpired):
        return {"state": "error", "message": "安装脚本执行失败", "tool": ""}
    payload = {}
    for line in reversed((result.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
    state = str(payload.get("state") or ("ready" if result.returncode == 0 else "error"))[:32]
    message = str(payload.get("message") or ("安装完成" if state == "ready" else "安装未完成"))[:120]
    tool = str(payload.get("tool") or "")
    if tool and Path(tool).is_file():
        update_settings(wechat_cli_path=tool)
        save_wechat_filters({}, cli_path=tool)
    return {"state": state, "message": message, "tool": tool}


def install_skill(target_root="", overwrite=False):
    """Copy the bundled generic workbench-ops skill; optionally overwrite when requested."""
    source = BASE_DIR / "skills" / "workbench-ops"
    if not (source / "SKILL.md").is_file():
        return {"state": "missing", "message": "未找到内置工作台技能", "target": ""}
    configured = (target_root or os.environ.get("WORKBENCH_SKILL_ROOT", "")).strip()
    if configured:
        root = Path(configured).expanduser()
        if not root.is_absolute():
            raise ValueError("Invalid skill target.")
    else:
        candidates = [Path.home() / ".agents" / "skills", Path.home() / ".claude" / "skills",
                      Path.home() / ".codex" / "skills"]
        root = next((folder for folder in candidates if folder.is_dir()), candidates[0])
    target = root / "workbench-ops"
    if target.exists() and not overwrite:
        return {"state": "exists", "message": "已存在同名技能，未覆盖", "target": str(target)}
    try:
        for item in source.rglob("*"):
            if item.is_file():
                destination = target / item.relative_to(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, destination)
    except OSError:
        return {"state": "error", "message": "技能安装失败", "target": str(target)}
    return {"state": "ready", "message": "工作台技能已覆盖升级" if overwrite else "工作台技能已安装", "target": str(target)}


def google_containers(preferences=None, *, cached_only=False):
    from google_oauth import available, list_calendars, list_tasklists

    calendar_on, tasks_on = available("calendar"), available("tasks")
    if not (calendar_on or tasks_on):
        return {"calendars": [dict(row) for row in CALENDARS],
                "tasklists": [{"id": ident, "title": name} for name, ident in TASK_LISTS.items()]}

    choices = (settings() if preferences is None else preferences).get("google") or {}

    def inventory(read, fallback):
        try:
            rows = read(cached_only=cached_only)
        except (OSError, ValueError, KeyError):
            rows = read(cached_only=True)
        return rows or fallback

    calendar_id, tasklist_id = choices.get("calendar"), choices.get("tasks")
    calendars = inventory(list_calendars, [{"id": calendar_id, "name": "Personal Workbench",
                                            "color": "#0284C7"}] if calendar_id else []) if calendar_on else []
    tasklists = inventory(list_tasklists, [{"id": tasklist_id, "title": "首选清单"}] if tasklist_id else []) if tasks_on else []
    return {"calendars": calendars, "tasklists": tasklists,
            "default_calendar_id": calendar_id, "preferred_tasklist_id": tasklist_id}


def status():
    from google_oauth import bundle_token_status, linked
    from llm_service import effective_model_label

    with LOCK:
        _, credentials = _vault()
        routing = load_json(ROUTING) if ROUTING.exists() else {}
        preferences = settings()
        result = {
            "settings": preferences, "catalog": {k: bool(v[0]) for k, v in AI.items()},
            "assistants_catalog": SELECTABLE_ASSISTANTS,
            "agent_aliases": assistant_to_agent_map(),
            "model_label": effective_model_label(),
            "google_linked": linked(preferences, credentials),
            "google_has_client": "google:bundle" in credentials and bundle_token_status()["has_client_creds"],
            "time_zone": getattr(effective_time_zone(preferences), "key", None),
            "roles": ROLES, "preset": PRESET, "routing": routing,
            "keys": list(credentials), "wechat_available": bool(discover_wechat()),
            "wechat_filters": wechat_filter_config(),
            "wechat_schedule": wechat_schedule_config(),
            "wechat_last_schedule": preferences.get("wechat_last_schedule"),
            "demo_workspace": str(DEMO_WORKSPACE),
            "data": str(DATA_DIR), "python": ".".join(map(str, sys.version_info[:3])), "port": PORT,
            "proxy": bool(urllib.request.getproxies()),
        }
    result.update({key: preferences[key] for key in GOOGLE_PREFERENCE_KEYS},
                  google_containers=google_containers(preferences))
    return result


def collect_wechat(*, hours=None, since_last=False, no_advance=False,
                   allow_in_test=False, trigger="manual", follow_up=None, on_result=None, run_id=None):
    """Run the in-process collector with this installation's configuration."""
    cfg_path = wechat_config_path()

    def collect(cli_path):
        # Starting workbench/server.py directly omits the repo root from sys.path.
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        from scripts import wechat_collector as collector

        collector.configure_paths(WECHAT_DIR)
        return collector.capture_collection(argparse.Namespace(
            config=cfg_path, cli_path=cli_path, hours=hours, since_last=since_last,
            no_upload=not DRIVE_ENABLED, no_advance=no_advance,
            public_drive=True,
        ))

    try:
        return collect_runtime.run_collection(
            trigger, cfg_path, WECHAT_DIR, settings(), collect,
            disabled=TEST_MODE and not allow_in_test, follow_up=follow_up, on_result=on_result,
            run_id=run_id,
        )
    except Exception as exc:  # noqa: BLE001 - 采集失败必须回结构化中文原因
        return collect_runtime.CollectionResult(1, error=f"采集失败：{_summarize_wechat_failure(exc)}")


def run_scheduled_wechat(now, follow_up):
    value = settings()
    schedule = wechat_schedule_config()
    mode = schedule["schedule_mode"]
    if mode == "interval":
        hours = int(schedule["interval_hours"])
        due = hours > 0 and now.hour % hours == 0
    elif mode == "fixed_times":
        due = now.strftime("%H:%M") in schedule["fixed_times"]
    else:
        due = False
    slot = (now.strftime("%Y-%m-%d %H:%M") if mode == "fixed_times"
            else now.strftime("%Y-%m-%d %H"))
    # 用户可见的 wechat 总开关必须先于采集配置生效：概览在 wechat=false 时报 manual，
    # 定时器就不能仍按 wechat.json 自动采集（例如采集工具被移除后遗留的 enabled=true）。
    if not value.get("wechat") or not due or slot == value.get("wechat_schedule_slot"):
        return None
    cfg = wechat_config_path()
    try:
        document = load_json(cfg) if cfg.is_file() else {}
    except (OSError, ValueError):
        document = {}
    if not isinstance(document, dict) or not collect_runtime.collection_enabled(document, value):
        return None
    reported = False

    def report(result):
        nonlocal reported
        reported = True
        _report_scheduled_wechat(now, slot, result)

    result = collect_wechat(trigger="scheduled", follow_up=follow_up,
                            on_result=report)
    if not reported or result.code == 124:
        report(result)
    return result.code


def _report_scheduled_wechat(now, slot, result):
    payload = result.summary
    error = result.error if result.code != 0 and not payload else ""
    reason = _summarize_wechat_failure(payload.get("error") or error)
    if result.code != 0 and not reason and result.errors_count:
        reason = f"有 {result.errors_count} 个会话采集失败"
    checkpoint()
    last_attempt = {
        "at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "code": result.code,
        "total_messages": result.total_messages,
        "errors_count": result.errors_count,
        "error": reason or "",
    }
    # A busy collector can free the slot before the scheduled window closes.
    # A finished attempt already produced its receipt, even when it failed.
    if result.code == 3:
        update_settings(wechat_last_schedule=last_attempt)
    else:
        update_settings(wechat_last_schedule=last_attempt, wechat_schedule_slot=slot)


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
            # Fixed-time slots are minute-precise; a 120-second poll can skip
            # the whole minute, so check three times per minute instead.
            sleep(20)

    if not TEST_MODE:
        threading.Thread(target=run, name="wechat-schedule", daemon=True).start()
