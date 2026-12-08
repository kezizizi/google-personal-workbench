"""Public workbench configuration, paths, locks and local CLI discovery."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import shutil
import socket
import stat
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
from config_kernel import ConfigError, WECHAT_ARCHIVE_ONLY_DIR, _reject_reparse_points, load_config, load_memory, migrate_legacy, save_config


WORKBENCH_DIR = Path(__file__).resolve().parent
FROZEN = getattr(sys, "frozen", False)
COMPILED = "__compiled__" in globals()
APP_DIR = Path(sys.argv[0]).resolve().parent if FROZEN or COMPILED else WORKBENCH_DIR.parent
BASE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
PACKAGED_INSTALL = APP_DIR.name.lower() == "app" and (APP_DIR / "VERSION").is_file()
# There is exactly one runtime profile. WORKBENCH_PROFILE is a migration-only
# input (see config_kernel.migrate_legacy) and never selects features or paths.
RUNTIME_PROFILE = "public"
INSTALL_DIR = APP_DIR.parent if PACKAGED_INSTALL else APP_DIR
INSTALL_DATA = INSTALL_DIR / "data"
MCP_STDIO = "--mcp" in sys.argv or Path(sys.argv[0]).name == "workbench_mcp.py"
MCP_DATA_DIR = os.environ.get("WORKBENCH_DATA_DIR", "").strip() if MCP_STDIO else ""
mcp_test_dir = APP_DIR / ".workbench-test" / os.environ.get("WORKBENCH_PORT", "")
WORKBENCH_MODE = (
    "test" if MCP_DATA_DIR and Path(MCP_DATA_DIR) == mcp_test_dir
    else os.environ.get("WORKBENCH_MODE", "production")
)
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


if PACKAGED_INSTALL:
    PRODUCTION_DATA_DIR = INSTALL_DATA
else:
    configured_data_dir = os.path.expandvars(os.path.expanduser(
        os.environ.get("WORKBENCH_DATA_DIR", "").strip()))
    configured_path = Path(configured_data_dir) if configured_data_dir else Path.home() / ".personal-workbench"
    _reject_reparse_points(configured_path)
    PRODUCTION_DATA_DIR = configured_path.resolve()


# Process variables take precedence over the optional installation-local .env.
env_path = PRODUCTION_DATA_DIR / ".env"
if not TEST_MODE and env_path.is_file():
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip().isidentifier() and key.strip() not in {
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
        return requested_port, "env"
    if PACKAGED_INSTALL and not TEST_MODE:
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
if MCP_DATA_DIR and not TEST_MODE:
    configured_path = Path(os.path.expandvars(os.path.expanduser(MCP_DATA_DIR)))
    _reject_reparse_points(configured_path)
    DATA_DIR = configured_path.resolve()
_reject_reparse_points(DATA_DIR)
if TEST_MODE:
    if DATA_DIR.resolve() != DATA_DIR:
        raise SystemExit("The test data directory must not redirect outside its own path.")
    for directory, folders, files in os.walk(DATA_DIR, followlinks=False):
        for name in (*folders, *files):
            path = Path(directory) / name
            if path.resolve() != path:
                raise SystemExit("The test data directory must not contain redirected paths.")
RUNTIME_DIR = DATA_DIR / "runtime"
CONFIG_DIR = DATA_DIR / "config"
WORKBENCH_CONFIG = load_config(DATA_DIR, "workbench.json") if not TEST_MODE else dict(
    load_config(DATA_DIR, "workbench.json"))
GOOGLE_KERNEL_CONFIG = load_config(DATA_DIR, "google.json")
WECHAT_CONFIG = load_config(DATA_DIR, "wechat.json")
TOOLS_CONFIG = load_config(DATA_DIR, "tools.json")
WECHAT_PROTECTED_SUBTREES = tuple(
    tuple(part.casefold() for part in value.split("/"))
    for value in WECHAT_CONFIG.get("protected_subtrees", [])
)


GOOGLE_SERVICES = ("calendar", "tasks", "drive")


def is_protected_subtree(path: Path, *, subtrees=None) -> bool:
    parts = tuple(part.casefold() for part in str(path).replace("\\", "/").split("/") if part)
    protected_subtrees = (*WECHAT_PROTECTED_SUBTREES, (WECHAT_ARCHIVE_ONLY_DIR,)) if subtrees is None else subtrees
    return any(parts[index:index + len(protected)] == protected
               for protected in protected_subtrees if protected
               for index in range(max(0, len(parts) - len(protected) + 1)))


GOOGLE_CONFIG_PATH = CONFIG_DIR / "google.json"
LEGACY_GOOGLE_CONFIG_PATH = CONFIG_DIR / "google_config.json"
MEMORY_CONFIG_PATH = CONFIG_DIR / "memory.md"
load_memory(DATA_DIR)


# server.py and the domain/route modules split out of it. They import runtime config by
# value, so every refresh below must reach each of them.
SERVER_MODULES = (
    "server",
    "local_schedules", "remote_refresh", "import_sources", "schedule_sources", "manual_sync", "overview",
    "wechat_archive", "attachments", "daily_brief", "action_cards", "wechat_landing", "import_candidates",
    "wechat_pipeline", "assistant_chat",
    "dispatch_routes", "sync_routes", "schedule_routes", "wechat_routes", "assistant_routes",
    "card_dispatch_routes", "attachment_routes", "settings_routes",
)


def update_google_flags(*, enabled=None, drive_enabled=None, service_enabled=None):
    global GOOGLE_ENABLED, DRIVE_ENABLED
    # Re-read from disk first: a migration or another writer may have changed
    # the file since this process cached GOOGLE_KERNEL_CONFIG at import time.
    try:
        updated = load_config(DATA_DIR, "google.json")
    except (ConfigError, OSError, ValueError):
        updated = dict(GOOGLE_KERNEL_CONFIG)
    if enabled is not None:
        updated["enabled"] = bool(enabled)
    if drive_enabled is not None:
        updated["drive"] = {**updated.get("drive", {}), "enabled": bool(drive_enabled)}
    if service_enabled:
        for service in GOOGLE_SERVICES:
            if service in service_enabled:
                updated[service] = {**updated.get(service, {}), "enabled": bool(service_enabled[service])}
    with STATE_LOCK:
        validated = save_config(DATA_DIR, "google.json", updated)
    GOOGLE_KERNEL_CONFIG.clear()
    GOOGLE_KERNEL_CONFIG.update(validated)
    GOOGLE_ENABLED = not TEST_MODE and bool(validated["enabled"])
    DRIVE_ENABLED = GOOGLE_ENABLED and bool(validated["drive"]["enabled"])
    for module_name in ("onboarding", "google_oauth", "google_sync", "google_health", *SERVER_MODULES):
        module = sys.modules.get(module_name)
        if module is not None:
            setattr(module, "GOOGLE_ENABLED", GOOGLE_ENABLED)
            setattr(module, "DRIVE_ENABLED", DRIVE_ENABLED)
    return {"enabled": GOOGLE_ENABLED, "drive_enabled": DRIVE_ENABLED}

PROJECTS_JSON = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.json"
PROJECTS_SAMPLE_JSON = BASE_DIR / "1_state" / "ACTIVE_PROJECTS.sample.json"
PROJECTS_MD = DATA_DIR / "01_state" / "ACTIVE_PROJECTS.md"
LOG_FILE = DATA_DIR / "01_state" / "workbench.log"
REMOTE_CACHE_JSON = DATA_DIR / "01_state" / ".remote_cache.json"
USER_PROFILE_MD = DATA_DIR / "00_profile" / "USER_PROFILE.md"
AGENT_ROUTING_MD = DATA_DIR / "00_profile" / "AGENT_ROUTING.md"
MEMORY_MD = MEMORY_CONFIG_PATH
CHAT_HISTORY_JSON = DATA_DIR / "01_state" / "chat_history.json"
BRIEFS_DIR = DATA_DIR / "03_daily_briefs"
WECHAT_DIR = DATA_DIR / "02_inbox" / "wechat"
MANUAL_UPLOADS_DIR = DATA_DIR / "02_inbox" / "manual_uploads"
HANDOFF_DIR = DATA_DIR / "04_handoff"
DISPATCH_LOGS_DIR = DATA_DIR / "05_dispatch_logs"

SCRIPTS_DIR = BASE_DIR / "scripts"
GTASKS_CLI = SCRIPTS_DIR / "gtasks_cli.py"
WECHAT_COLLECTOR = SCRIPTS_DIR / "wechat_collector.py"
PYTHON_EXE = sys.executable

def load_google_config() -> Tuple[Dict[str, Any], str]:
    try:
        source = GOOGLE_CONFIG_PATH if GOOGLE_CONFIG_PATH.is_file() else LEGACY_GOOGLE_CONFIG_PATH
        data = json.loads(source.read_text(encoding="utf-8-sig")) if source.is_file() else {}
        if not data.get("calendars") and not data.get("task_lists") and not data.get("drive_ids"):
            return data, ""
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
        return {}, "Google configuration is missing from the Data Dir."
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, "Google configuration in the Data Dir is invalid or incomplete."
    return data, ""


GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR = load_google_config()
GOOGLE_ENABLED = not TEST_MODE and bool(GOOGLE_KERNEL_CONFIG.get("enabled", False))
DRIVE_ENABLED = GOOGLE_ENABLED and bool(GOOGLE_KERNEL_CONFIG.get("drive", {}).get("enabled", False))
DRIVE_IDS = dict(GOOGLE_CONFIG.get("drive_ids", {}))
DRIVE_ROOT_NAME = GOOGLE_CONFIG.get("drive_root_name", "Personal_Workbench")
CALENDARS = list(GOOGLE_CONFIG.get("calendars", []))
TASK_LISTS = dict(GOOGLE_CONFIG.get("task_lists", {}))


def configured_path(value: str) -> Path:
    candidate = Path(os.path.expandvars(os.path.expanduser(value)))
    path = candidate if candidate.is_absolute() else DATA_DIR / candidate
    resolved = path.resolve(strict=False)
    if TEST_MODE and not resolved.is_relative_to(DATA_DIR.resolve()):
        raise SystemExit("Test configuration paths must stay inside the test directory.")
    probe = path
    while True:
        if probe.exists() or probe.is_symlink():
            info = probe.lstat()
            if probe.is_symlink() or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise SystemExit("Configuration paths must not traverse symbolic links or reparse points.")
            if probe.resolve(strict=True) != probe.absolute():
                raise SystemExit("Configuration paths must not traverse redirected paths.")
        if probe.parent == probe:
            break
        probe = probe.parent
    return resolved


GOOGLE_TOOLS = GOOGLE_CONFIG.get("tools", {}) if not TEST_MODE else {}

_RELOAD_MODULES = ("onboarding", "google_oauth", "google_sync", "google_health", *SERVER_MODULES, "workbench_mcp")


def reload_runtime_configs() -> Dict[str, Any]:
    """Re-read every public config file and refresh this process's runtime globals.

    Call after ``migrate_legacy(..., dry_run=False)`` so the already-running
    server stops serving the pre-migration in-memory snapshots (Google switches,
    calendars, task lists, Drive ids, WeChat rules and the workbench/onboarding
    mapping). Modules that imported these names by value are refreshed too.
    """
    global GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR, GOOGLE_ENABLED, DRIVE_ENABLED
    global DRIVE_IDS, CALENDARS, TASK_LISTS, GOOGLE_TOOLS, SOURCE_CATEGORY_MAP
    global WECHAT_PROTECTED_SUBTREES
    workbench = load_config(DATA_DIR, "workbench.json")
    google_kernel = load_config(DATA_DIR, "google.json")
    wechat = load_config(DATA_DIR, "wechat.json")
    tools = load_config(DATA_DIR, "tools.json")
    WORKBENCH_CONFIG.clear()
    WORKBENCH_CONFIG.update(workbench)
    GOOGLE_KERNEL_CONFIG.clear()
    GOOGLE_KERNEL_CONFIG.update(google_kernel)
    WECHAT_CONFIG.clear()
    WECHAT_CONFIG.update(wechat)
    TOOLS_CONFIG.clear()
    TOOLS_CONFIG.update(tools)
    GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR = load_google_config()
    GOOGLE_ENABLED = not TEST_MODE and bool(google_kernel.get("enabled", False))
    DRIVE_ENABLED = GOOGLE_ENABLED and bool(google_kernel.get("drive", {}).get("enabled", False))
    DRIVE_IDS = dict(GOOGLE_CONFIG.get("drive_ids", {}))
    CALENDARS = list(GOOGLE_CONFIG.get("calendars", []))
    TASK_LISTS = dict(GOOGLE_CONFIG.get("task_lists", {}))
    SOURCE_CATEGORY_MAP = dict(GOOGLE_CONFIG.get("source_category_map", {}))
    GOOGLE_TOOLS = GOOGLE_CONFIG.get("tools", {}) if not TEST_MODE else {}
    WECHAT_PROTECTED_SUBTREES = tuple(
        tuple(part.casefold() for part in value.split("/"))
        for value in WECHAT_CONFIG.get("protected_subtrees", [])
    )
    refreshed = {
        "GOOGLE_CONFIG": GOOGLE_CONFIG, "GOOGLE_CONFIG_ERROR": GOOGLE_CONFIG_ERROR,
        "GOOGLE_ENABLED": GOOGLE_ENABLED, "DRIVE_ENABLED": DRIVE_ENABLED,
        "DRIVE_IDS": DRIVE_IDS, "CALENDARS": CALENDARS, "TASK_LISTS": TASK_LISTS,
        "SOURCE_CATEGORY_MAP": SOURCE_CATEGORY_MAP,
        "GOOGLE_KERNEL_CONFIG": GOOGLE_KERNEL_CONFIG, "WECHAT_CONFIG": WECHAT_CONFIG,
        "TOOLS_CONFIG": TOOLS_CONFIG, "WORKBENCH_CONFIG": WORKBENCH_CONFIG,
    }
    for module_name in _RELOAD_MODULES:
        module = sys.modules.get(module_name)
        if module is None:
            continue
        for name, value in refreshed.items():
            if hasattr(module, name):
                setattr(module, name, value)
    return {"google_enabled": GOOGLE_ENABLED, "drive_enabled": DRIVE_ENABLED,
            "google_error": GOOGLE_CONFIG_ERROR}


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


def google_service_enabled(service: str) -> bool:
    """True only when the master Google switch and that service's switch are on.

    This is the single runtime gate for Calendar / Tasks / Drive. Every outbound
    caller (binary resolution, OAuth availability, fetch, sync) consults it, so
    ``google.enabled=true`` with all three service switches off keeps the whole
    Google integration silent while preserving the stored credentials.
    """
    if not GOOGLE_ENABLED or service not in GOOGLE_SERVICES:
        return False
    row = GOOGLE_KERNEL_CONFIG.get(service)
    return bool(isinstance(row, dict) and row.get("enabled"))


def google_tasks_available() -> bool:
    if not google_service_enabled("tasks"):
        return False
    if uses_google_oauth():
        return True
    return GTASKS_CLI.is_file() and all(
        (GTASKS_DATA_DIR / name).is_file() for name in ("client_secret.json", "token.json")
    )


def uses_google_oauth() -> bool:
    """True when an OAuth bundle is linked and Google is enabled at all."""
    if not GOOGLE_ENABLED:
        return False
    from google_oauth import linked
    return linked()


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

from agent_catalog import (  # noqa: E402
    AGENT_CAPABILITY_BRIEF,
    ALLOWED_AGENTS,
    LOCAL_AGENTS,
    WEB_AGENTS,
)

CHANNEL_BLOCKED_SKILLS: Dict[str, set] = {
    "direct_chat": set(),
}
CHANNEL_PREFERRED_SKILLS: Dict[str, List[str]] = {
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
    if not google_service_enabled("drive"):
        return None
    return "workbench-drive" if uses_google_oauth() else _get_google_bin("gdrive")


def get_gcalendar_bin() -> Optional[str]:
    if not google_service_enabled("calendar"):
        return None
    return "workbench-calendar" if uses_google_oauth() else _get_google_bin("gcalendar")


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
    if is_tasks:
        return 1, "", "Google Tasks 未连接"
    if cmd[:2] == [PYTHON_EXE, str(WECHAT_COLLECTOR)]:
        from onboarding import collect_wechat
        hours = float(cmd[cmd.index("--hours") + 1]) if "--hours" in cmd else None
        result = collect_wechat(hours=hours, since_last="--since-last" in cmd,
                                no_advance="--no-advance" in cmd)
        return result.code, result.output, result.error
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    from collect_deadline import deadline
    if deadline.get() is not None:
        from process_tree import run_process_tree
        try:
            result = run_process_tree(cmd, timeout=timeout, env=env, stdin_text=stdin_text)
            return result.returncode, result.stdout, result.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"command timed out after {timeout}s"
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
