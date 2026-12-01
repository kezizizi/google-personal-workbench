"""
个人工作台全局配置、路径常量、锁、日志与外部 CLI 解析。
严格不读取 02_inbox/wechat/zhaoqing/ 目录。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from functools import lru_cache
from zipfile import ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


WORKBENCH_DIR = Path(__file__).resolve().parent
FROZEN = getattr(sys, "frozen", False)
COMPILED = "__compiled__" in globals()
APP_DIR = Path(sys.argv[0]).resolve().parent if FROZEN or COMPILED else WORKBENCH_DIR.parent
BASE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
PORTABLE_INSTALL = APP_DIR.name.lower() == "app" and (APP_DIR / "VERSION").is_file()
# Legacy WORKBENCH_COMMERCIAL=1 installations already use the default profile.
WORKBENCH_PROFILE = os.environ.get("WORKBENCH_PROFILE") or (
    "private" if os.environ.get("WORKBENCH_PRIVATE") == "1" else "portable"
)
if WORKBENCH_PROFILE == "commercial":
    WORKBENCH_PROFILE = "portable"
if WORKBENCH_PROFILE not in {"private", "portable"}:
    raise SystemExit("WORKBENCH_PROFILE must be private or portable")
PORTABLE = WORKBENCH_PROFILE == "portable"
INSTALL_DIR = APP_DIR.parent if PORTABLE and PORTABLE_INSTALL else APP_DIR
INSTALL_DATA = INSTALL_DIR / "data"
WORKBENCH_MODE = os.environ.get("WORKBENCH_MODE", "production")
if WORKBENCH_MODE not in {"production", "test"}:
    raise SystemExit("WORKBENCH_MODE must be production or test")
TEST_MODE = WORKBENCH_MODE == "test"
STATIC_DIR = BASE_DIR / "workbench" / "static"
TIME_ZONE_DATA = BASE_DIR / "workbench" / "timezones.zip"


@lru_cache(maxsize=64)
def named_time_zone(name: str):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        with ZipFile(TIME_ZONE_DATA) as zones, zones.open(name) as zone:
            return ZoneInfo.from_file(zone, key=name)


def effective_time_zone(preferences=None):
    if preferences is None:
        from onboarding import settings
        preferences = settings()
    preferences = preferences or {}
    name = preferences.get("time_zone", "auto")
    if name == "auto":
        name = preferences.get("browser_time_zone")
    if name:
        try:
            return named_time_zone(name)
        except (ValueError, KeyError, OSError):
            pass
    return dt.datetime.now().astimezone().tzinfo


def workbench_now():
    return dt.datetime.now(effective_time_zone())


def normalize_schedule_time(value: str) -> str:
    if not value or len(value) == 10:
        return dt.date.fromisoformat(value).isoformat() if value else ""
    value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        local = value.replace(tzinfo=effective_time_zone())
        if local.astimezone(dt.timezone.utc).astimezone(local.tzinfo).replace(tzinfo=None) != value:
            raise ValueError("所选时区没有这个时间")
        value = local
    return value.isoformat(timespec="seconds")


if not PORTABLE:
    PRODUCTION_DATA_DIR = APP_DIR
elif PORTABLE_INSTALL:
    PRODUCTION_DATA_DIR = INSTALL_DATA
else:
    configured_data_dir = os.environ.get("WORKBENCH_DATA_DIR", "").strip()
    PRODUCTION_DATA_DIR = (Path(configured_data_dir).expanduser().resolve()
                           if configured_data_dir else Path.home() / ".personal-workbench")


# Process variables take precedence over the optional installation-local .env.
env_path = (PRODUCTION_DATA_DIR if PORTABLE else BASE_DIR) / ".env"
if not TEST_MODE and env_path.is_file():
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip().isidentifier() and key.strip() not in {
            "WORKBENCH_PROFILE", "WORKBENCH_PRIVATE", "WORKBENCH_COMMERCIAL",
            "WORKBENCH_MODE", "WORKBENCH_DATA_DIR",
        }:
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

DEFAULT_PORT = 19065
RESERVED_PORTS = {18765, DEFAULT_PORT}
TEST_PORT_RANGE_START = 18766
TEST_PORT_RANGE_END = 18965


def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Return True when nothing on this machine holds the port.

    Mirrors the server socket: on Windows SO_EXCLUSIVEADDRUSE is set, so a busy
    port cannot be bound silently and a stale probe never looks free.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if sys.platform == "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def _resolve_port() -> Tuple[int, str]:
    """Pick the listening port before any path constant depends on it.

    - WORKBENCH_PORT set: honoured as-is (production or test).
    - unset + production: DEFAULT_PORT, the single canonical port.
    - unset + test: first free port above DEFAULT_PORT, so parallel test
      instances never collide and never touch production.
    """
    requested = os.environ.get("WORKBENCH_PORT", "").strip()
    if requested:
        requested_port = int(requested)
        if not 1 <= requested_port <= 65535:
            raise SystemExit("WORKBENCH_PORT must be between 1 and 65535")
        if TEST_MODE and (requested_port < TEST_PORT_RANGE_START or requested_port in RESERVED_PORTS):
            raise SystemExit("Test instances require a non-reserved port from 18766 upward.")
        if PORTABLE and requested_port in RESERVED_PORTS:
            raise SystemExit("The portable installation requires a separate port.")
        return requested_port, "env"
    if PORTABLE and not TEST_MODE:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            candidate = probe.getsockname()[1]
        if candidate in RESERVED_PORTS:
            raise SystemExit("Set WORKBENCH_PORT to a free portable port.")
        return candidate, "auto"
    if not TEST_MODE:
        return DEFAULT_PORT, "default"
    for candidate in range(TEST_PORT_RANGE_START, TEST_PORT_RANGE_END + 1):
        if candidate not in RESERVED_PORTS and _is_port_free(candidate):
            return candidate, "auto"
    raise SystemExit(
        f"No free test port in {TEST_PORT_RANGE_START}-{TEST_PORT_RANGE_END}. "
        "Stop an idle test instance or set WORKBENCH_PORT explicitly."
    )


PORT, PORT_SOURCE = _resolve_port()
DATA_DIR = APP_DIR / ".workbench-test" / str(PORT) if TEST_MODE else PRODUCTION_DATA_DIR
if TEST_MODE:
    if DATA_DIR.resolve() != DATA_DIR:
        raise SystemExit("The test data directory must not redirect outside its own path.")
    for directory, folders, files in os.walk(DATA_DIR, followlinks=False):
        for name in (*folders, *files):
            path = Path(directory) / name
            if path.resolve() != path:
                raise SystemExit("The test data directory must not contain redirected paths.")
RUNTIME_DIR = DATA_DIR / "runtime"
GOOGLE_CONFIG_PATH = DATA_DIR / "config" / "google_config.json"

PROJECTS_JSON = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.json"
PROJECTS_SAMPLE_JSON = BASE_DIR / "1_state" / "ACTIVE_PROJECTS.sample.json"
PROJECTS_MD = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.md"
LOG_FILE = DATA_DIR / "01_state" / "workbench.log"
REMOTE_CACHE_JSON = DATA_DIR / "01_state" / ".remote_cache.json"
USER_PROFILE_MD = DATA_DIR / "00_profile" / "USER_PROFILE.md"
AGENT_ROUTING_MD = DATA_DIR / "00_profile" / "AGENT_ROUTING.md"
BRIEFS_DIR = DATA_DIR / ("briefs" if PORTABLE else "03_daily_briefs")
WECHAT_DIR = DATA_DIR / ("inbox" if PORTABLE else "02_inbox") / "wechat"
MANUAL_UPLOADS_DIR = DATA_DIR / "02_inbox" / "manual_uploads"
HANDOFF_DIR = DATA_DIR / "04_handoff"
DISPATCH_LOGS_DIR = DATA_DIR / "05_dispatch_logs"

SCRIPTS_DIR = BASE_DIR / "scripts"
GTASKS_CLI = SCRIPTS_DIR / "gtasks_cli.py"
WECHAT_COLLECTOR = SCRIPTS_DIR / "wechat_collector.py"
PYTHON_EXE = sys.executable
ORCA_MODELS_JSON = BASE_DIR / "workbench" / "orca_models.json"

def load_google_config() -> Tuple[Dict[str, Any], str]:
    if PORTABLE:
        data = (json.loads(GOOGLE_CONFIG_PATH.read_text(encoding="utf-8-sig"))
                if not TEST_MODE and GOOGLE_CONFIG_PATH.is_file() else {})
        return data, ""
    if TEST_MODE and not GOOGLE_CONFIG_PATH.exists():
        return {}, ""
    try:
        data = json.loads(GOOGLE_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        calendars = data["calendars"]
        tasks = data["task_lists"]
        mapping = data["source_category_map"]
        drive = data["drive_ids"]
        if len(calendars) != 8 or len({c["id"].strip() for c in calendars} - {""}) != 8:
            raise ValueError
        calendar_names = {c["name"].strip() for c in calendars if c["color"].strip()}
        if len(tasks) != 8 or len({v.strip() for v in tasks.values()} - {""}) != 8:
            raise ValueError
        if len(mapping) != 7 or not all(v.strip() for v in mapping.values()):
            raise ValueError
        if not (set(mapping) <= calendar_names and set(mapping) <= tasks.keys()
                and len(calendar_names - {""}) == 8 and all(k.strip() for k in tasks)):
            raise ValueError
        if not all(drive[k].strip() for k in (
            "workbench_root", "ACTIVE_PROJECTS.md", "ACTIVE_PROJECTS.json", "handoff_folder"
        )):
            raise ValueError
        if not isinstance(data.get("tools", {}), dict) or not all(
            isinstance(value, str) for value in data.get("tools", {}).values()
        ):
            raise ValueError
        if not isinstance(data.get("skills_dir", ""), str):
            raise ValueError
    except FileNotFoundError:
        return {}, "私用 Google 同步已阻断。缺少 google_config.json。"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, "私用 Google 同步已阻断。请检查 google_config.json 的日历、任务清单、分类和云端硬盘配置。"
    return data, ""


GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR = load_google_config()
GOOGLE_ENABLED = not TEST_MODE and bool(GOOGLE_CONFIG) and os.environ.get("WORKBENCH_GOOGLE", "1").strip() == "1"
DRIVE_IDS = dict(GOOGLE_CONFIG.get("drive_ids", {}))
DRIVE_ROOT_NAME = GOOGLE_CONFIG.get("drive_root_name", "Personal_Workbench")
CALENDARS = list(GOOGLE_CONFIG.get("calendars", []))
TASK_LISTS = dict(GOOGLE_CONFIG.get("task_lists", {}))


def configured_path(value: str) -> Path:
    path = DATA_DIR / Path(os.path.expandvars(value)).expanduser()
    if TEST_MODE and not path.resolve().is_relative_to(DATA_DIR):
        raise SystemExit("Test configuration paths must stay inside the test directory.")
    return path


GOOGLE_TOOLS = GOOGLE_CONFIG.get("tools", {}) if not TEST_MODE else {}


def _resolve_skills_dir() -> Path:
    """Resolve the dispatch-skill discovery root.

    Normal runtime - private and portable alike - always reads the *current*
    user's .agents/skills under the home directory. Path.home() is resolved by
    the OS, so no drive, username or developer path is hardcoded and no other
    Windows user directory is ever scanned. Isolated test/preview instances
    stay inside their own bounded data directory and never touch the real home.

    Discovery intentionally ignores the legacy skills_dir config field; the
    config file itself is still parsed for compatibility and never rewritten.
    """
    if not TEST_MODE:
        return Path.home() / ".agents" / "skills"
    fixture = DATA_DIR / "skills"
    if not fixture.resolve().is_relative_to(DATA_DIR.resolve()):
        raise SystemExit("Test skill directory must stay inside the test directory.")
    return fixture


SKILLS_DIR = _resolve_skills_dir()
GOOGLE_PLUGIN_DIR = configured_path(GOOGLE_TOOLS["plugin_data_dir"]) if GOOGLE_TOOLS.get("plugin_data_dir") else (
    Path.home() / ".gemini" / "antigravity" / "plugin_data"
)
GTASKS_DATA_DIR = configured_path(GOOGLE_TOOLS["gtasks_data_dir"]) if GOOGLE_TOOLS.get("gtasks_data_dir") else Path.home() / ".gtasks"
if GOOGLE_TOOLS.get("gtasks_cli"):
    GTASKS_CLI = configured_path(GOOGLE_TOOLS["gtasks_cli"])


def owner_name() -> str:
    from onboarding import settings

    return settings()["owner_name"]


def google_tasks_available() -> bool:
    if uses_google_oauth():
        return True
    return not PORTABLE and GOOGLE_ENABLED and GTASKS_CLI.is_file() and all(
        (GTASKS_DATA_DIR / name).is_file() for name in ("client_secret.json", "token.json")
    )


def uses_google_oauth() -> bool:
    from google_oauth import available
    return available("calendar")


def google_sync_config_error() -> str:
    return GOOGLE_CONFIG_ERROR if GOOGLE_CONFIG_ERROR and not uses_google_oauth() else ""


LIST_COLORS = {
    "工作": "#2563EB",
    "学习": "#16A34A",
    "个人生活": "#65A30D",
    "我的任务": "#475569",
}

DEFAULT_CATEGORIES = [
    {"id": "work", "name": "工作", "color": "#2563EB"},
    {"id": "academic", "name": "学习", "color": "#16A34A"},
    {"id": "workbench", "name": "工作台", "color": "#1F5EFF"},
    {"id": "life", "name": "个人生活", "color": "#65A30D"},
]

SOURCE_CATEGORY_MAP = dict(GOOGLE_CONFIG.get("source_category_map", {}))

ALLOWED_AGENTS = ["Antigravity", "Codex", "ChatGPT", "Muse", "WorkBuddy", "DeepSeek",
                  "Claude", "Kimi", "Cursor", "Gemini"]
LOCAL_AGENTS = {"Antigravity", "Codex", "WorkBuddy", "DeepSeek", "Claude"}
WEB_AGENTS = {"ChatGPT", "Muse"}

# 工作台侧「接入过 Orca 直发」的助手 → orca agent 标识。
# 这里是产品能力边界（已审计过的启动命令拼装）；是否真能唤起还要由运行时
# `orca agent installed --json` 判定，见 orca_service.get_orca_agent_compat。
# 「Claude Code」在设置里合并为「Claude」：两者在工作台落到同一规范标识，
# 旧设置在读取时由 onboarding.normalize_assistant_keys 归一。
ORCA_SUPPORTED_AGENTS = ["Codex", "Antigravity", "DeepSeek", "Claude", "Cursor", "Kimi"]
ORCA_AGENT_ID_MAP = {
    "Codex": "codex",
    "Antigravity": "antigravity",
    "DeepSeek": "dsh",
    "Claude": "claude",
    "Cursor": "cursor",
    "Kimi": "kimi",
}
# 证据：Orca 1.4.280 安装包 resources/app.asar 中
# src/shared/agent-launch/catalog/tui-agent-config.ts 的 TUI_AGENT_CONFIG_SOURCE：
#   cursor: {detectCmd: "cursor-agent", promptInjectionMode: "argv", preflightTrust: "cursor"}
#   kimi:   {detectCmd: "kimi", detectCmdAliases: ["kimi-code"],
#            promptInjectionMode: "stdin-after-start", preflightTrust: "kimi"}
# 这里只用于「本机未安装」时给用户可执行的安装/登录提示，不参与可用性判定。
ORCA_AGENT_CLI_HINTS = {
    "Cursor": "cursor-agent",
    "Kimi": "kimi（或 kimi-code）",
}
# 不走 Orca 直发时仍可用的渠道（禁用组合时不要丢掉这些选择）。
ORCA_FALLBACK_CHANNELS = ["本机 Agent 聊天框", "复制任务包手动粘贴"]

AGENT_CAPABILITY_BRIEF = {
    "Antigravity": "本机工程与集成中枢：可读写本机文件、执行脚本/Skill、`todocx`/`pptx` 自动化、汇总验收并调用 `workbench-ops` 写回 Drive 与日历。",
    "Codex": "本机代码工程与终端自动化执行（通过 Orca 本地直发驱动）：可直接读写工作区原路径文件、支持 Git 仓库与原生普通目录双模式，并在 Orca 桌面/手机端实时查看进度与审批。",
    "WorkBuddy": "本机只读取证与规则化文档/表格执行：可直接读取本机绝对路径文件、调用已安装的业务 Skill，做长文/台账核对与表格产出。",
    "Claude": "Anthropic Claude（含 Claude Code）：经 Orca 本地直发驱动，适合长文写作、代码审阅与第二意见；可通过 workbench-ops 写回卡片进展。",
}

CHANNEL_BLOCKED_SKILLS: Dict[str, set] = {
    "direct_chat": set(),
}
CHANNEL_PREFERRED_SKILLS: Dict[str, List[str]] = {
    "orca": ["orchestration", "orca-cli", "orca-computer-use"],
    "direct_chat": [],
}


def channel_blocked_skills(channel: str) -> set:
    return set(CHANNEL_BLOCKED_SKILLS.get((channel or "").strip(), set()))


def channel_preferred_skill_names(channel: str) -> List[str]:
    return list(CHANNEL_PREFERRED_SKILLS.get((channel or "").strip(), []))

STATE_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()
DRIVE_SYNC_LOCK = threading.Lock()
SOURCE_SYNC_LOCK = threading.Lock()
GOOGLE_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "calendar_events": [],
    "calendar_fetch_status": {},
    "deleted_calendar_ids": [],
    "tasks_data": {"counts": {}, "items": []},
    "sync_tokens": {"calendar": {}, "tasks": ""},
    "warnings": [],
}
DRIVE_SYNC_STATUS: Dict[str, Any] = {
    "state": "idle",
    "last_sync_at": None,
    "last_message": "就绪",
}
SOURCE_SYNC_STATUS: Dict[str, Any] = {
    "pending": 0,
    "state": "idle",
    "last_sync_at": None,
    "last_message": "就绪",
    "last_error": None,
}
REMOTE_REFRESH_STATE: Dict[str, Any] = {
    "refreshing": False,
    "revision": 0,
    "last_refresh_at": 0.0,
    "last_error": None,
}
ORCA_CACHE: Dict[str, Any] = {
    "fetched_at": 0.0,
    "status": None,
}
SYNC_ERRORS: Dict[str, str] = {}

LOGGER = logging.getLogger("workbench")


def setup_logging() -> None:
    if LOGGER.handlers:
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    LOGGER.addHandler(fh)


def cleanup_stale_tmp_files(recovery_max_age_days: float = 7.0) -> int:
    """清理 atomic_write_json 残留的临时文件与过期恢复副本，返回删除数量。

    *.tmp 是写入中途的临时件，启动时一律清掉；
    *.recovery.json 是最终落盘失败时另存的内容，保留给人工核对，超过保留期才删。
    """
    state_dir = PROJECTS_JSON.parent
    if not state_dir.exists():
        return 0
    removed = 0
    for tmp in state_dir.glob(".*.tmp"):
        try:
            tmp.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    cutoff = time.time() - recovery_max_age_days * 24 * 3600.0
    for recovery in state_dir.glob("*.recovery.json"):
        try:
            if recovery.is_file() and recovery.stat().st_mtime < cutoff:
                recovery.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def resolve_bin(name: str, extra_paths: List[Path]) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    portable = [
        RUNTIME_DIR / folder / filename
        for folder in ("", "bin", name, f"{name}/bin")
        for filename in (f"{name}.exe", f"{name}.cmd", name)
    ]
    for p in [*extra_paths, *portable]:
        if p.is_file():
            return str(p)
    return None


def _get_google_bin(name: str) -> Optional[str]:
    if not GOOGLE_ENABLED:
        return None
    plugin_dir = GOOGLE_PLUGIN_DIR / name
    if not (plugin_dir / "token.json").is_file():
        return None
    if GOOGLE_TOOLS.get(name):
        path = configured_path(GOOGLE_TOOLS[name])
        return str(path) if path.is_file() else None
    direct_exes = sorted((plugin_dir / "bin").glob(f"{name}-*.exe"), reverse=True)
    if direct_exes:
        return str(direct_exes[0])
    bin_dir = GOOGLE_PLUGIN_DIR.parent / "bin"
    return resolve_bin(name, [bin_dir / f"{name}.cmd", bin_dir / f"{name}.exe"])


def get_gdrive_bin() -> Optional[str]:
    if uses_google_oauth():
        return "workbench-drive"
    return None if PORTABLE else _get_google_bin("gdrive")


def get_gcalendar_bin() -> Optional[str]:
    if uses_google_oauth():
        return "workbench-calendar"
    return None if PORTABLE else _get_google_bin("gcalendar")


def google_available() -> bool:
    return bool(get_gdrive_bin() or get_gcalendar_bin() or google_tasks_available())


def get_gemini_bin() -> Optional[str]:
    appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    return resolve_bin(
        "gemini",
        [
            appdata / "npm" / "gemini.cmd",
            appdata / "npm" / "gemini",
        ],
    )


def get_node22_bin() -> Optional[str]:
    return resolve_bin("node", [])


def get_orca_bin() -> Optional[str]:
    """优先解析 Orca CLI 原生 .exe，避免 .cmd 经 cmd.exe 截断多行参数。"""
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    candidates = [
        local_appdata / "Programs" / "orca" / "resources" / "bin" / "orca.exe",
        local_appdata / "orca" / "resources" / "bin" / "orca.exe",
        Path.home() / ".orca" / "bin" / "orca.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Orca" / "resources" / "bin" / "orca.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    found = shutil.which("orca.exe") or resolve_bin("orca", [])
    if found and found.lower().endswith(".cmd"):
        sibling = Path(found).with_suffix(".exe")
        if sibling.exists():
            return str(sibling)
    return found


_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_PROXY_LOCK = threading.Lock()
_AUTO_PROXY_KEYS: Set[str] = set()
_PROXY_LAST_CHECK: float = 0.0
_USER_SET_PROXY: bool = False
_PROXY_INITIALIZED: bool = False


def _ensure_no_proxy() -> None:
    existing_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    needed = ["localhost", "127.0.0.1", "::1"]
    parts = [p.strip() for p in existing_no_proxy.split(",") if p.strip()]
    for item in needed:
        if item not in parts:
            parts.append(item)
    merged_no_proxy = ",".join(parts)
    os.environ["NO_PROXY"] = merged_no_proxy
    os.environ["no_proxy"] = merged_no_proxy


def _detect_system_proxy() -> Optional[str]:
    proxy_url = ""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
                if int(enabled) == 1 and isinstance(server, str) and server.strip():
                    proxy_url = server.strip()
        except Exception:
            pass

    if not proxy_url:
        try:
            with socket.create_connection(("127.0.0.1", 7897), timeout=0.15):
                proxy_url = "http://127.0.0.1:7897"
        except OSError:
            pass

    if proxy_url and "://" not in proxy_url:
        proxy_url = f"http://{proxy_url}"
    return proxy_url or None


def _current_external_proxy() -> str:
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
        if k not in _AUTO_PROXY_KEYS:
            val = (os.environ.get(k) or "").strip()
            if val:
                return val
    return ""


def _apply_proxy_locked() -> Optional[str]:
    global _USER_SET_PROXY, _PROXY_INITIALIZED
    _ensure_no_proxy()
    if not _PROXY_INITIALIZED:
        _USER_SET_PROXY = bool(_current_external_proxy())
        _PROXY_INITIALIZED = True

    if _USER_SET_PROXY:
        ext_proxy = _current_external_proxy()
        if ext_proxy:
            if "://" not in ext_proxy:
                ext_proxy = f"http://{ext_proxy}"
            for k in _PROXY_ENV_KEYS:
                if not os.environ.get(k):
                    os.environ[k] = ext_proxy
                    _AUTO_PROXY_KEYS.add(k)
            return ext_proxy
        return None

    proxy_url = _detect_system_proxy()
    if proxy_url:
        for k in _PROXY_ENV_KEYS:
            if not os.environ.get(k) or k in _AUTO_PROXY_KEYS:
                os.environ[k] = proxy_url
                _AUTO_PROXY_KEYS.add(k)
        return proxy_url

    if _AUTO_PROXY_KEYS:
        for k in list(_AUTO_PROXY_KEYS):
            os.environ.pop(k, None)
        _AUTO_PROXY_KEYS.clear()
    return None


def ensure_proxy_env() -> Optional[str]:
    global _PROXY_LAST_CHECK
    with _PROXY_LOCK:
        _PROXY_LAST_CHECK = time.time()
        return _apply_proxy_locked()


def refresh_proxy_env_if_needed(force: bool = False) -> Optional[str]:
    global _PROXY_LAST_CHECK
    if TEST_MODE:
        return None
    with _PROXY_LOCK:
        if _USER_SET_PROXY:
            return _current_external_proxy() or None
        now = time.time()
        if not force and (now - _PROXY_LAST_CHECK) < 15.0:
            return (os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or "").strip() or None
        _PROXY_LAST_CHECK = now
        return _apply_proxy_locked()


def run_cmd(cmd: List[str], timeout: int = 45, stdin_text: Optional[str] = None) -> Tuple[int, str, str]:
    is_tasks = cmd[:2] == [PYTHON_EXE, str(GTASKS_CLI)]
    if cmd[0] in {"workbench-drive", "workbench-calendar"} or (is_tasks and uses_google_oauth()):
        from google_oauth import run_adapter
        return run_adapter(cmd)
    if PORTABLE:
        if is_tasks:
            return 1, "", "Google Tasks 未连接"
        if cmd[:2] == [PYTHON_EXE, str(WECHAT_COLLECTOR)]:
            from onboarding import collect_wechat
            hours = float(cmd[cmd.index("--hours") + 1]) if "--hours" in cmd else None
            return collect_wechat(hours=hours, since_last="--since-last" in cmd, no_advance="--no-advance" in cmd)
    elif is_tasks:
        if not google_tasks_available():
            return 1, "", GOOGLE_CONFIG_ERROR or "Google Tasks 未连接"
        if "--list" in cmd:
            index = cmd.index("--list") + 1
            ref = TASK_LISTS.get(cmd[index], cmd[index])
            if ref not in TASK_LISTS.values():
                return 1, "", "该任务清单未配置"
            cmd = [*cmd[:index], ref, *cmd[index + 1:]]
        if cmd[2] == "upcoming":
            cmd = [*cmd, *(arg for list_id in TASK_LISTS.values() for arg in ("--list-id", list_id))]
        cmd = [*cmd[:2], "--data-dir", str(GTASKS_DATA_DIR), *cmd[2:]]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if stdin_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        out, err = proc.communicate(input=stdin_text, timeout=timeout)
        return proc.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                text=True,
            )
        else:
            proc.kill()
        try:
            out, _ = proc.communicate(timeout=5)
        except Exception:
            out = ""
        return 124, out or "", f"command timed out after {timeout}s"
