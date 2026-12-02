"""Installation-local onboarding and dispatch preferences."""
import argparse
import base64
import ctypes
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from ctypes import wintypes
from pathlib import Path

from agent_catalog import (
    AGENT_COMMANDS,
    PUBLIC_ASSISTANTS,
    SELECTABLE_ASSISTANTS,
    SETTINGS_KEY_ALIASES as ASSISTANT_ALIASES,
    assistant_to_agent_map,
)
from config import (BASE_DIR, CALENDARS, TASK_LISTS, PORTABLE, DATA_DIR, GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR,
                    GOOGLE_ENABLED, INSTALL_DIR, PORT, PORTABLE_INSTALL, SOURCE_CATEGORY_MAP, TEST_MODE,
                    WECHAT_COLLECTOR, WECHAT_DIR, SCRIPTS_DIR, effective_time_zone, get_gcalendar_bin, get_gdrive_bin,
                    get_orca_bin, google_sync_config_error, google_tasks_available, named_time_zone)
from storage import atomic_write_json, load_json

CONFIG = DATA_DIR / ("config" if PORTABLE else "01_state/preferences")
SETTINGS = CONFIG / ("onboarding.json" if PORTABLE else "settings.json")
ROUTING = CONFIG / "agent_routing.json"
DEMO_WORKSPACE = (INSTALL_DIR if PORTABLE_INSTALL else DATA_DIR) / "demo-workspace"
PRIVATE_ASSISTANTS = list(PUBLIC_ASSISTANTS)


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
    **dict.fromkeys(("Codex CLI", "Claude Code", "Antigravity", "Gemini CLI", "Cursor",
                     "Windsurf", "Trae", "OpenCode", "Cline/Roo"), ("", "")),
}
ROLES = {"code": "工程实现", "writing": "文案与统筹", "research": "检索与取证",
         "organize": "整理与批处理", "review": "审校与第二意见"}
PRESET = dict(zip(ROLES, ("Codex CLI", "Claude", "Gemini", "DeepSeek", "ChatGPT")))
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
COLLECT_LOCK = threading.Lock()
GOOGLE_PREFERENCE_KEYS = ("drive_upload_attachments", "drive_attachment_max_mb",
                          "skip_delete_remote_confirm", "google_source_category_map")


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
    with LOCK:
        defaults = {"brief_mode": "daily", "brief_time": "09:00", "owner_name": "用户",
                    "message_source": "manual" if PORTABLE else "wechat",
                    "drive_upload_attachments": False, "drive_attachment_max_mb": 10,
                    "skip_delete_remote_confirm": False, "google_source_category_map": {}}
        if SETTINGS.exists():
            value = load_json(SETTINGS)
        else:
            value = {} if PORTABLE else {"tools": list(PRIVATE_ASSISTANTS)}
        result = {**defaults, **value}
        configured_owner = os.environ.get("WORKBENCH_OWNER", "").strip() if include_env else ""
        saved_owner = result["owner_name"]
        result["owner_name"] = configured_owner or (
            saved_owner.strip() if isinstance(saved_owner, str) else "") or defaults["owner_name"]
        if isinstance(result.get("tools"), list):
            result["tools"] = normalize_assistant_keys(result["tools"])
        if result.get("brief_mode") not in {"daily", "wechat", "off"}:
            result["brief_mode"] = "daily"
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(result.get("brief_time") or "")):
            result["brief_time"] = "09:00"
        for key in ("drive_upload_attachments", "skip_delete_remote_confirm"):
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
    with LOCK:
        if "tools" in changes:
            changes["tools"] = normalize_assistant_keys(changes["tools"])
        value = settings(include_env=False)
        value.update(changes)
        atomic_write_json(SETTINGS, value)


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
    """Idempotently migrate the legacy private model config into the settings page.

    Private profile only; portable packages and isolated previews never touch
    private credentials. The raw key is written through DPAPI and is never
    returned, logged or printed — reports carry only a fingerprint.
    """
    if PORTABLE:
        return {"ok": False, "state": "unsupported_profile",
                "error": "私用主力模型迁移仅适用于私用档位"}
    if TEST_MODE:
        return {"ok": False, "state": "unsupported_mode",
                "error": "隔离预览不读写私用凭据"}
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


def provider_opener(url):
    handlers = [NoRedirect()]
    if model_key_optional(None, url):
        handlers.append(urllib.request.ProxyHandler({}))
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
    for cfg_path in (CONFIG / "wechat.json", WECHAT_COLLECTOR.with_name("wechat_config.json")):
        if not PORTABLE or cfg_path == CONFIG / "wechat.json":
            try:
                candidates.append(load_json(cfg_path).get("wechat_cli", ""))
            except (OSError, ValueError):
                pass
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return shutil.which("wechat-cli.exe") or shutil.which("wechat-cli")


def wechat_config_path():
    target = CONFIG / "wechat.json"
    if PORTABLE or TEST_MODE or target.is_file():
        return target
    legacy = WECHAT_COLLECTOR.with_name("wechat_config.json")
    return legacy if legacy.is_file() else target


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
    return {
        "dynamic_groups": bool(dyn_groups.get("enabled", True)),
        "dynamic_context": bool(dyn_ctx.get("enabled", True)),
        "exclude_group_keywords": _parse_csv_list(dyn_groups.get("exclude_group_keywords")),
        "sessions": _parse_csv_list(doc.get("sessions")),
        "scheduled_auto_bind": bool(settings().get("scheduled_auto_bind", False)),
    }


def save_wechat_filters(body, cli_path=None):
    cfg_path = wechat_config_path()
    try:
        doc = load_json(cfg_path) if cfg_path.is_file() else {}
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if cli_path:
        doc["wechat_cli"] = cli_path
    elif not doc.get("wechat_cli"):
        found = discover_wechat()
        if found:
            doc["wechat_cli"] = found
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
    doc["dynamic_groups"] = dyn_groups
    doc["dynamic_context"] = dyn_ctx
    atomic_write_json(cfg_path, doc)


_EXCEPTION_LINE = re.compile(
    r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failure|Fault)\b"
)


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
    """Surface the real exception line from a CLI traceback instead of its header."""
    text = str(raw or "").strip()
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if "Traceback (most recent call last)" in text:
        for line in reversed(lines):
            if _EXCEPTION_LINE.match(line):
                return line[:limit]
        return lines[-1][:limit]
    return text[:limit]


def probe_wechat_runtime(cli_path=None):
    """Verify not just that wechat-cli exists on disk, but that it can read local WeChat sessions."""
    cli = cli_path or discover_wechat()
    if not cli or not Path(cli).is_file():
        return {"available": False, "ready": False, "tool": "",
                "reason": "未找到 wechat-cli 工具；可先使用「粘贴文本」建卡，或在安装工具后重试。"}
    try:
        proc = subprocess.run(
            [cli, "sessions", "--limit", "1", "--format", "json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            env=_wechat_cli_env(),
        )
    except subprocess.TimeoutExpired:
        return {"available": True, "ready": False, "tool": cli,
                "reason": "wechat-cli 响应超时，请确认本机微信已登录并处于运行状态。"}
    except OSError as exc:
        return {"available": True, "ready": False, "tool": cli,
                "reason": f"无法启动 wechat-cli（{exc}）。"}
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
    return {"installed": found, "orca_available": bool(get_orca_bin())}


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
        atomic_write_json(CONFIG / "wechat.json", {
            "wechat_cli": tool, "dynamic_groups": {"enabled": True},
            "dynamic_context": {"enabled": True},
        })
    return {"state": state, "message": message, "tool": tool}


def install_skill(target_root=""):
    """Copy the bundled generic workbench-ops skill without overwriting any existing copy."""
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
    if target.exists():
        return {"state": "exists", "message": "已存在同名技能，未覆盖", "target": str(target)}
    try:
        for item in source.rglob("*"):
            if item.is_file():
                destination = target / item.relative_to(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, destination)
    except OSError:
        return {"state": "error", "message": "技能安装失败", "target": str(target)}
    return {"state": "ready", "message": "工作台技能已安装", "target": str(target)}


def google_containers(preferences=None, *, cached_only=False):
    from google_oauth import available, list_calendars, list_tasklists

    if not available("calendar"):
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
                                            "color": "#0284C7"}] if calendar_id else [])
    tasklists = inventory(list_tasklists, [{"id": tasklist_id, "title": "首选清单"}] if tasklist_id else [])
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
            "keys": list(credentials), "wechat_available": (bool(discover_wechat()) if PORTABLE
                else not TEST_MODE and wechat_config_path().is_file()),
            "wechat_filters": wechat_filter_config(),
            "wechat_last_schedule": preferences.get("wechat_last_schedule"),
            "orca_available": bool(get_orca_bin()), "orca_enabled": settings().get("orca", False),
            "demo_workspace": str(DEMO_WORKSPACE),
            "data": str(DATA_DIR), "python": ".".join(map(str, sys.version_info[:3])), "port": PORT,
            "proxy": bool(urllib.request.getproxies()),
        }
    result.update({key: preferences[key] for key in GOOGLE_PREFERENCE_KEYS},
                  google_containers=google_containers(preferences))
    return result


def private_status():
    result = status()
    result["test_mode"] = TEST_MODE
    result["google_config"] = {
        "configured": bool(GOOGLE_CONFIG),
        "error": google_sync_config_error(),
        "calendar": bool(get_gcalendar_bin()),
        "tasks": google_tasks_available(),
        "drive": bool(get_gdrive_bin()),
        "sources": list(SOURCE_CATEGORY_MAP),
    }
    return result


def save_step(step, body):
    if step == "google-preferences":
        changes = {key: body[key] for key in GOOGLE_PREFERENCE_KEYS if key in body}
        for key in ("drive_upload_attachments", "skip_delete_remote_confirm"):
            if key in changes and not isinstance(changes[key], bool):
                raise ValueError("请选择有效的 Google 同步选项。")
        if "drive_attachment_max_mb" in changes:
            value = changes["drive_attachment_max_mb"]
            if not valid_attachment_limit(value):
                raise ValueError("请输入有效的附件大小上限。")
            changes["drive_attachment_max_mb"] = attachment_limit(value)
        if "google_source_category_map" in changes:
            mapping = changes["google_source_category_map"]
            if not isinstance(mapping, dict) or not all(
                isinstance(key, str) and key.strip() and isinstance(value, str) and value.strip()
                for key, value in mapping.items()
            ):
                raise ValueError("请选择有效的 Google 来源分类。")
            changes["google_source_category_map"] = {key.strip(): value.strip() for key, value in mapping.items()}
        if changes:
            update_settings(**changes)
        return changes
    if step == "brief":
        mode = body.get("mode")
        time_value = str(body.get("time") or "").strip()
        if mode not in {"daily", "wechat", "off"}:
            raise ValueError("请选择简报生成方式。")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time_value):
            raise ValueError("请设置有效的每日生成时间。")
        update_settings(brief_mode=mode, brief_time=time_value)
        return {"brief_mode": mode, "brief_time": time_value}
    if step == "messages":
        frequency = body.get("frequency")
        if frequency not in {"manual", "two_hours", "morning_evening", "custom"}:
            raise ValueError("请选择采集频率。")
        custom_mode = str(body.get("custom_mode") or "hours")
        custom_hours = 0
        custom_times = []
        if frequency == "custom":
            if custom_mode not in {"hours", "times"}:
                raise ValueError("请选择自定义采集方式。")
            if custom_mode == "hours":
                try:
                    custom_hours = int(body.get("custom_hours"))
                except (TypeError, ValueError):
                    raise ValueError("请填写小时数。") from None
                if not 1 <= custom_hours <= 23:
                    raise ValueError("小时数需在 1 到 23 之间。")
            else:
                for item in (body.get("custom_times") or []):
                    text = str(item).strip()
                    if re.fullmatch(r"\d{1,2}", text) and 0 <= int(text) <= 23:
                        custom_times.append(int(text))
                custom_times = sorted(set(custom_times))
                if not custom_times:
                    raise ValueError("请填写每天采集的整点。")
        requested = body.get("wechat") is True
        wants_automation = body.get("automation") is True
        warning = ""
        cli = None
        has_filters = any(k in body for k in ("dynamic_groups", "dynamic_context",
                                              "exclude_group_keywords", "sessions",
                                              "scheduled_auto_bind"))
        if PORTABLE:
            # 发行版必须探测外置采集工具；工具缺失时如实降级为手动，并给出明确提示，
            # 不能把用户勾选的自动化静默存成 false。
            cli = discover_wechat() if requested else None
            wechat_enabled = bool(cli)
            automation = bool(cli and wants_automation)
            # 即使工具尚未安装，也保留用户填写的过滤配置，安装后可直接生效。
            if requested or has_filters:
                save_wechat_filters(body, cli_path=cli)
            if requested and not cli:
                warning = "未找到本机微信采集工具，已改为手动建卡；安装采集工具后可重新开启自动整理。"
        else:
            # 私用档沿用本机微信采集脚本，不走 portable 的外置 CLI 探测。
            # 旧逻辑用 cli（此处恒为 None）参与判断，导致用户勾选的自动化永远存成 false。
            wechat_enabled = requested
            automation = bool(requested and wants_automation)
            if has_filters:
                save_wechat_filters(body)
        filter_updates = {}
        if "scheduled_auto_bind" in body:
            filter_updates["scheduled_auto_bind"] = body.get("scheduled_auto_bind") is True
        update_settings(step=2, message_source="wechat" if wechat_enabled else "manual",
                        wechat=wechat_enabled, frequency=frequency, custom_mode=custom_mode,
                        custom_hours=custom_hours, custom_times=custom_times,
                        wechat_automation=automation, **filter_updates)
        result = {
            "wechat": wechat_enabled,
            "automation": automation,
            "fallback": bool(PORTABLE and requested and not cli),
        }
        if warning:
            result["warning"] = warning
        return result
    if step == "ai":
        selected = [name for name in AI if name in body.get("selected", [])]
        matrix = body.get("routing", {})
        roles = dict(ROLES)
        for kind, name in (body.get("roles") or {}).items():
            if isinstance(kind, str) and isinstance(name, str) and name.strip() and kind.startswith("custom_"):
                roles[kind] = name.strip()[:40]
        routing = {}
        for kind in roles:
            row = matrix.get(kind, {})
            agents = [agent for agent in row.get("agents", []) if agent in selected]
            if not agents and row.get("agent") in selected:
                agents = [row["agent"]]
            agents = list(dict.fromkeys(agents))[:6]
            model = str(row.get("model", "")).strip()[:100]
            routing[kind] = {"agent": agents[0] if agents else "手动选择",
                             "agents": agents, "model": model}
        routing["_roles"] = {kind: name for kind, name in roles.items() if kind not in ROLES}
        routing["_disabled_tasks"] = [kind for kind in (body.get("disabled_tasks") or [])
                                      if isinstance(kind, str) and kind in ROLES]
        current = settings()
        builtin = body.get("builtin_provider", current.get("builtin_provider", ""))
        builtin = builtin if AI.get(builtin, ("", ""))[0] else ""
        model = str(body.get("builtin_model", current.get("builtin_model", ""))).strip()[:100]
        changes = {}
        if "provider" in body and AI.get(body["provider"], ("", ""))[0]:
            changes["provider"] = body["provider"]
        if "custom_api" in body:
            changes["custom_api"] = custom_endpoint(body["custom_api"])
        with LOCK:
            if body.get("preserve_routes") is True and ROUTING.exists():
                previous = load_json(ROUTING)
                for kind in roles.keys() - matrix.keys():
                    if kind in previous:
                        routing[kind] = previous[kind]
                if previous.get("_roles"):
                    routing["_roles"] = {**previous["_roles"], **routing["_roles"]}
            atomic_write_json(ROUTING, routing)
            update_settings(step=3, tools=selected, builtin_provider=builtin, builtin_model=model,
                            orca=bool(body.get("orca") is True and get_orca_bin()), **changes)
        return {}
    if step == "orca":
        # 设置页「连接 Orca」：只在本机确实存在 Orca CLI 时才启用派单通道；
        # 同时读取 Orca 自有 status 接口，把运行时是否可达如实返回，避免把“已启用”当成“已连接”。
        available = bool(get_orca_bin())
        enabled = body.get("enabled") is True and available
        update_settings(orca=enabled)
        runtime = {}
        compat = {}
        if available:
            try:
                from orca_service import get_orca_agent_compat, get_orca_status
                runtime = get_orca_status(force=True)
                compat = get_orca_agent_compat(force=True)
            except Exception:
                runtime, compat = {}, {}
        return {
            "orca": enabled,
            "orca_available": available,
            "installed": available,
            "runtime_running": bool(runtime.get("runtime_running")),
            "version": str(runtime.get("version") or ""),
            "bin_path": str(runtime.get("bin_path") or ""),
            "warning": str(runtime.get("warning") or ""),
            "agent_compat": compat,
        }
    if step == "credential":
        provider, secret = body.get("provider"), body.get("key", "")
        if provider not in AI or not AI[provider][0] or not isinstance(secret, str):
            raise ValueError("请选择可测试的 API 服务。")
        if len(secret) > 4096 or any(not 32 < ord(char) < 127 for char in secret):
            raise ValueError("密钥格式无效。")
        preferences = settings()
        configured = preferences.get("builtin_provider") or preferences.get("provider")
        endpoint = custom_endpoint(body.get("custom_api", preferences.get("custom_api") or ""
                                            if configured == provider else ""))
        connection = {}
        if "builtin_model" in body:
            model = str(body.get("builtin_model") or "").strip()
            if not model or len(model) > 120:
                raise ValueError("请输入模型名称。")
            connection.update(builtin_provider=provider, builtin_model=model, provider=provider, custom_api=endpoint)
        if TEST_MODE:
            if connection and not secret and body.get("remove") is not True:
                update_settings(**connection)
                return {"saved": True}
            raise ValueError("隔离预览禁用真实服务连接。")
        if body.get("remove") is True:
            save_credential(provider, "")
            return {"saved": False}
        value = secret or credential(provider)
        if not value and not model_key_optional(provider, endpoint):
            raise ValueError("请填写 API 密钥。")
        connected = probe_provider(provider, value, endpoint) if endpoint else probe_provider(provider, value)
        if not connected:
            raise ValueError("连接失败。请检查密钥、账号权限和网络。")
        if secret:
            save_credential(provider, secret)
        if connection:
            update_settings(**connection)
        return {"connected": True, "saved": bool(value or connection)}
    if step == "schedule":
        mode = body.get("mode")
        if mode not in {"local", "google"}:
            raise ValueError("Invalid schedule mode.")
        if mode == "google":
            from google_oauth import linked
            if not linked():
                raise ValueError("请先授权全部 Google 服务。")
        update_settings(step=4, schedule_mode=mode)
        return {}
    if step == "timezone":
        with LOCK:
            current = settings()
            changes = {}
            for key in ("time_zone", "browser_time_zone"):
                if key not in body:
                    continue
                name = body[key]
                if not isinstance(name, str) or not name or len(name) > 100:
                    raise ValueError("请选择有效时区。")
                if key != "time_zone" or name != "auto":
                    named_time_zone(name)
                if current.get(key) != name:
                    changes[key] = name
            if changes:
                update_settings(**changes)
            zone = effective_time_zone({**current, **changes})
        return {"time_zone": getattr(zone, "key", None)}
    if step == "complete":
        update_settings(step=4, complete=True)
        return {}
    if step == "demo":
        DEMO_WORKSPACE.mkdir(parents=True, exist_ok=True)
        return {}
    raise ValueError("Unknown onboarding step.")


def routing_all():
    """Render every configured role preference, used when no task type is chosen."""
    if not ROUTING.exists():
        return ""
    matrix = load_json(ROUTING)
    names = dict(ROLES)
    names.update({key: value for key, value in (matrix.get("_roles") or {}).items()
                  if isinstance(value, str) and value.strip()})
    disabled = {str(item) for item in (matrix.get("_disabled_tasks") or [])}
    lines = []
    for kind, label in names.items():
        if kind in disabled:
            continue
        row = matrix.get(kind, {})
        agents = [agent for agent in (row.get("agents") or []) if agent]
        if not agents and row.get("agent") and row.get("agent") != "手动选择":
            agents = [row["agent"]]
        model = row.get("model")
        if agents:
            lines.append(f"- {label}：{'、'.join(agents)}" + (f"；模型 {model}" if model else ""))
        elif model:
            lines.append(f"- {label}：模型 {model}")
    return "\n".join(lines)


def routing_for(kind, scoped=False):
    if not ROUTING.exists():
        return ""
    matrix = load_json(ROUTING)
    names = dict(ROLES)
    names.update({key: value for key, value in (matrix.get("_roles") or {}).items()
                  if isinstance(value, str) and value.strip()})
    if kind not in names:
        return ""
    lines = []
    for role in (kind, "review") if kind != "review" and not scoped else (kind,):
        row = matrix.get(role, {})
        agents = [agent for agent in (row.get("agents") or []) if agent]
        if not agents and row.get("agent") and row.get("agent") != "手动选择":
            agents = [row["agent"]]
        if agents:
            model = row.get("model")
            lines.append(f"- {names[role]}：{'、'.join(agents)}" + (f"（{model}）" if model else ""))
    return "\n".join(lines)


def generate_for_provider(provider, model, prompt, timeout=55, **options):
    from llm_service import _call_gemini_rest_with_model, call_claude, call_openai_compatible

    if not model or (provider not in CHAT_ENDPOINTS and provider != "Gemini") or TEST_MODE:
        return False, "请在设置中配置可用的主力模型", ""
    preferences = settings()
    chosen = preferences.get("builtin_provider") or preferences.get("provider") or "OpenAI 兼容"
    custom = custom_endpoint(preferences.get("custom_api") or "") if chosen == provider else ""
    value = credential(provider)
    if not value and not model_key_optional(provider, custom):
        return False, "该服务尚未配置 API 密钥", ""
    if provider == "Gemini":
        endpoint = custom or "https://generativelanguage.googleapis.com/v1beta"
        return _call_gemini_rest_with_model(prompt, value, timeout, model_name=model,
                                           endpoint=endpoint, opener=provider_opener(endpoint).open, **options)
    if provider == "Claude":
        endpoint = custom + "/messages" if custom else CHAT_ENDPOINTS[provider]
        return call_claude(prompt, endpoint, model, value, timeout, **options)
    endpoint = custom or CHAT_ENDPOINTS[provider].removesuffix("/chat/completions")
    if custom and provider == "Ollama" and not custom.endswith("/v1"):
        endpoint += "/v1"
    return call_openai_compatible(prompt, endpoint, model, value, timeout, **options)


def generate_for_route(kind, prompt):
    row = load_json(ROUTING).get(kind, {}) if ROUTING.exists() else {}
    return generate_for_provider(row.get("agent"), row.get("model"), prompt)


def collect_wechat(*, hours=None, since_last=False, no_advance=False, no_bind=None,
                   require_enabled=True, allow_in_test=False, trigger="manual", on_result=None):
    """在工作台进程内跑一次微信采集。

    统一使用 WECHAT_DIR 与 wechat_config_path()，让便携版和私用版落到同一套
    水位线、附件台账与锁文件上；no_bind=None 时跟随 scheduled_auto_bind 设置。
    """
    if (TEST_MODE and not allow_in_test) or (require_enabled and not settings().get("wechat")):
        return 1, "", "微信采集未启用。"
    if not COLLECT_LOCK.acquire(blocking=False):
        return 1, "", "采集正在运行。"
    output = io.StringIO()
    diagnostics = io.StringIO()
    try:
        # 私用档以 `python workbench/server.py` 启动时，仓库根不在 sys.path，
        # `from scripts import wechat_collector` 会报 No module named 'scripts'。
        # 这里幂等补上，与测试/启动方式无关。
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        from scripts import wechat_collector as collector
        collector.configure_paths(WECHAT_DIR)
        # 与独立 CLI 共用同一把跨进程 .collector.lock，避免定时采集和命令行采集
        # 同时改写水位线/台账。
        lock = collector.acquire_collector_lock()
        if lock is None:
            return 1, "", "已有另一个微信采集进程正在运行，请稍候再试"

        def capture(*args, **kwargs):
            stream = kwargs.pop("file", None)
            print(*args, **kwargs, file=diagnostics if stream is sys.stderr else output)

        with lock, collector.runtime.track(trigger):
            if no_bind is None:
                no_bind = not settings().get("scheduled_auto_bind", False)
            previous_print = getattr(collector, "print", None)
            collector.print = capture
            try:
                result = collector._run_collection(argparse.Namespace(
                    config=wechat_config_path(), hours=hours, since_last=since_last,
                    no_upload=PORTABLE or not GOOGLE_ENABLED,
                    no_advance=no_advance, no_bind=bool(no_bind),
                ))
            finally:
                if previous_print is None:
                    del collector.print
                else:
                    collector.print = previous_print
            collector.record_result(result)
            response = result, output.getvalue(), diagnostics.getvalue()
            if on_result is not None:
                on_result(*response)
            return response
    except Exception as exc:  # noqa: BLE001 - 采集失败必须回结构化中文原因
        return 1, output.getvalue(), f"采集失败：{exc}"
    finally:
        COLLECT_LOCK.release()


def run_scheduled_wechat(now, follow_up):
    value = settings()
    frequency = value.get("frequency")
    if frequency == "custom" and value.get("custom_mode") == "times":
        due = now.hour in {int(item) for item in (value.get("custom_times") or [])}
    elif frequency == "custom":
        hours = int(value.get("custom_hours") or 0)
        due = bool(hours) and now.hour % hours == 0
    else:
        due = ((frequency == "two_hours" and now.hour % 2 == 0)
               or (frequency == "morning_evening" and now.hour in {9, 21}))
    slot = now.strftime("%Y-%m-%d %H")
    if not value.get("wechat") or not due or slot == value.get("wechat_schedule_slot"):
        return None
    reported = False

    def report(code, output, error):
        nonlocal reported
        reported = True
        _report_scheduled_wechat(now, slot, value, follow_up, code, output, error)

    result = collect_wechat(trigger="scheduled", on_result=report)
    if not reported:
        report(*result)
    return result[0]


def _report_scheduled_wechat(now, slot, value, follow_up, code, output, error):
    payload: dict = {}
    if output.strip():
        try:
            parsed = json.loads(output)
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = {}
    total_messages = int(payload.get("total_messages") or 0)
    errors_count = payload.get("errors_count")
    if not isinstance(errors_count, int):
        errors = payload.get("errors")
        errors_count = len(errors) if isinstance(errors, list) else 0
    reason = payload.get("error") or (error if code != 0 and not payload else "")
    if code != 0 and not reason and errors_count:
        reason = f"有 {errors_count} 个会话采集失败"
    update_settings(wechat_last_schedule={
        "at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "code": code,
        "total_messages": total_messages,
        "errors_count": errors_count,
        "error": reason or "",
    })
    # 单个群拉取异常不应让整轮白跑：只要本轮确有消息落盘，仍推进档位并触发后续链路。
    if code == 0 or (code == 1 and total_messages > 0):
        update_settings(wechat_schedule_slot=slot)
        if value.get("wechat_automation") or value.get("brief_mode", "daily") == "wechat":
            follow_up(payload)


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
