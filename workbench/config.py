"""Public workbench configuration, paths, locks and local CLI discovery."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import socket
import stat
import sys
import tempfile
import threading
from functools import lru_cache
from zipfile import ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from runtime_environment import (
    LOGGER, cleanup_stale_tmp_files, ensure_proxy_env, refresh_proxy_env_if_needed, run_cmd, setup_logging,
    test_data_root,
)
import workbench_runtime


DEFAULTS: Dict[str, Dict[str, Any]] = {
    "workbench.json": {
        "owner_name": "", "port": None, "time_zone": "auto",
        "brief_mode": "daily", "brief_time": "09:00", "language": "",
    },
    "google.json": {
        "enabled": False,
        "calendar": {"enabled": False, "id": ""},
        "tasks": {"enabled": False, "id": ""},
        "drive": {"enabled": False, "id": ""},
        "client_id": "", "client_secret": "",
        "calendars": [], "task_lists": {}, "source_category_map": {},
        "drive_ids": {}, "tools": {}, "skills_dir": "",
    },
    "wechat.json": {
        "enabled": False, "cli_path": "", "sessions": [],
        "exclude_group_keywords": [], "protected_subtrees": [],
        "rules": [], "sources": {"groups": True, "private": True},
        "attachments": {"enabled": False},
        "drive_folders": {},
        "schedule_mode": "manual", "interval_hours": 2, "fixed_times": [],
    },
    "tools.json": {
        "terminal": "", "agent_cli": {}, "skills_dir": "", "workspace_root": "",
    },
}


class ConfigError(ValueError):
    """A readable configuration schema error."""


WECHAT_SCHEDULE_MODES = ("manual", "interval", "fixed_times")
WECHAT_ARCHIVE_ONLY_DIR = "_archive_only"


def wechat_session_rules(value):
    if not isinstance(value, dict) or len(value) > 1000:
        raise ConfigError("微信会话规则格式无效。")
    for username, rule in value.items():
        if (not isinstance(username, str) or not username.strip() or len(username) > 256
                or any(ord(ch) < 32 for ch in username)
                or rule not in ("collect", "archive_only", "exclude")):
            raise ConfigError("微信会话规则格式无效。")
    return dict(value)


def _wechat_fixed_times(values) -> list:
    """Normalize integer hours, ``HH`` strings and ``HH:MM`` strings."""
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ConfigError("wechat.json: fixed_times must be an array of HH:MM strings")
    normalized = []
    for value in values:
        if isinstance(value, bool):
            raise ConfigError("wechat.json: fixed_times must contain HH:MM strings")
        if isinstance(value, int):
            if not 0 <= value <= 23:
                raise ConfigError("wechat.json: fixed_times hours must be from 0 to 23")
            text = f"{value:02d}:00"
        else:
            text = str(value or "").strip()
            if text.isdecimal() and 0 <= int(text) <= 23:
                text = f"{int(text):02d}:00"
            match = re.fullmatch(r"(\d{1,2}):([0-5]\d)", text)
            if match and 0 <= int(match[1]) <= 23:
                text = f"{int(match[1]):02d}:{match[2]}"
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text):
            raise ConfigError("wechat.json: fixed_times entries must use HH:MM")
        if text not in normalized:
            normalized.append(text)
    return sorted(normalized)


def _wechat_interval(value) -> int:
    if isinstance(value, bool):
        raise ConfigError("wechat.json: interval_hours must be an integer from 1 to 24")
    try:
        hours = int(str(value).strip())
    except (TypeError, ValueError):
        raise ConfigError("wechat.json: interval_hours must be an integer from 1 to 24") from None
    if not 1 <= hours <= 24:
        raise ConfigError("wechat.json: interval_hours must be from 1 to 24")
    return hours


def normalize_wechat_schedule(value: Dict[str, Any], *, strict: bool = False) -> Dict[str, Any]:
    """Return ``{schedule_mode, interval_hours, fixed_times}``.

    New keys win. Legacy ``frequency`` / ``custom_mode`` / ``custom_hours`` /
    ``custom_times`` values are mapped so existing installations keep their
    cadence after upgrading. ``strict`` raises ``ConfigError`` for invalid
    values; non-strict callers get a safe manual fallback.
    """
    source = value if isinstance(value, dict) else {}
    mode = str(source.get("schedule_mode") or "").strip()

    def manual():
        return {"schedule_mode": "manual", "interval_hours": 2, "fixed_times": []}

    try:
        if mode == "manual":
            return manual()
        if mode == "interval":
            return {"schedule_mode": "interval",
                    "interval_hours": _wechat_interval(source.get("interval_hours", 2)),
                    "fixed_times": []}
        if mode == "fixed_times":
            times = _wechat_fixed_times(source.get("fixed_times"))
            if not times:
                raise ConfigError("wechat.json: fixed_times must contain at least one HH:MM time")
            return {"schedule_mode": "fixed_times", "interval_hours": 2, "fixed_times": times}

        # Backward compatibility: old frequency values, including configs that
        # mistakenly stored a legacy frequency under `schedule_mode`.
        frequency = str(source.get("frequency") or "").strip()
        if not frequency and mode not in WECHAT_SCHEDULE_MODES:
            if mode in {"two_hours", "morning_evening", "custom", "off"}:
                frequency = mode
            elif mode:
                raise ConfigError("wechat.json: unknown schedule_mode")
        frequency = frequency or "manual"
        if frequency in {"two_hours", "interval"}:
            hours = 2
            if frequency == "interval" and source.get("interval_hours") is not None:
                hours = _wechat_interval(source.get("interval_hours"))
            return {"schedule_mode": "interval", "interval_hours": hours, "fixed_times": []}
        if frequency in {"morning_evening", "fixed_times"}:
            times = _wechat_fixed_times(source.get("fixed_times")) if source.get("fixed_times") else []
            return {"schedule_mode": "fixed_times", "interval_hours": 2,
                    "fixed_times": times or ["09:00", "21:00"]}
        if frequency == "custom":
            custom_mode = str(source.get("custom_mode") or "hours").strip()
            if custom_mode == "times":
                times = _wechat_fixed_times(source.get("custom_times"))
                if not times:
                    raise ConfigError("wechat.json: custom_times must contain at least one hour")
                return {"schedule_mode": "fixed_times", "interval_hours": 2, "fixed_times": times}
            return {"schedule_mode": "interval",
                    "interval_hours": _wechat_interval(source.get("custom_hours", 2)),
                    "fixed_times": []}
        if frequency not in {"manual", "off", ""}:
            raise ConfigError("wechat.json: unknown schedule_mode or frequency")
        return manual()
    except ConfigError:
        if strict:
            raise
        return manual()


def _reject_reparse_points(path: Path) -> None:
    for candidate in (path, *path.parents):
        try:
            attributes = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ConfigError(f"Path could not be checked safely: {candidate.name}") from exc
        if (stat.S_ISLNK(attributes.st_mode)
                or getattr(attributes, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ConfigError(f"Path contains a symbolic link or reparse point: {candidate.name}")


def resolve_wechat_child(root: Path, value: str) -> Path:
    """Validate a portable relative path before and after resolution."""
    text = value.replace("\\", "/") if isinstance(value, str) else ""
    parts = text.split("/")
    if (not text or any(not part or part in {".", ".."} or part != part.strip()
                       or part.endswith(".") or any(ord(ch) < 32 or ch in ':*?"<>|' for ch in part)
                       for part in parts)):
        raise ConfigError("Expected a relative WeChat archive path")
    candidate = root.joinpath(*parts)
    try:
        _reject_reparse_points(candidate)
    except ConfigError:
        raise ConfigError("WeChat archive path could not be checked for links") from None
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        raise ConfigError("WeChat archive path escapes its root") from None
    return resolved


def protected_wechat_subtrees(root, values):
    if not isinstance(values, list):
        raise ConfigError("wechat.json: protected_subtrees must be an array of relative paths")
    normalized = []
    for value in values:
        try:
            resolve_wechat_child(root, value)
        except ConfigError:
            raise ConfigError("wechat.json: protected_subtrees must contain safe relative paths") from None
        normalized.append(value.replace("\\", "/"))
    return normalized


def _expand_path(value: str, data_dir: Path) -> str:
    expanded = os.path.expandvars(os.path.expanduser(value.strip()))
    path = Path(expanded)
    if not path.is_absolute():
        path = data_dir / path
    _reject_reparse_points(path)
    return str(path.resolve(strict=False))


def _validate(name: str, value: Any, data_dir: Path) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{name}: expected a JSON object")
    merged = json.loads(json.dumps(DEFAULTS[name]))
    merged.update(value)
    for key in ("enabled",):
        if key in merged and not isinstance(merged[key], bool):
            raise ConfigError(f"{name}: {key} must be true or false")
    if name == "workbench.json":
        if merged["port"] is not None and (not isinstance(merged["port"], int) or not 1 <= merged["port"] <= 65535):
            raise ConfigError("workbench.json: port must be an integer from 1 to 65535")
        for key in ("owner_name", "time_zone", "brief_mode", "brief_time", "language"):
            if not isinstance(merged[key], str):
                raise ConfigError(f"workbench.json: {key} must be a string")
    elif name == "google.json":
        for service in ("calendar", "tasks", "drive"):
            row = merged.get(service)
            if not isinstance(row, dict) or not isinstance(row.get("enabled"), bool) or not isinstance(row.get("id"), str):
                raise ConfigError(f"google.json: {service} must contain enabled (boolean) and id (string)")
        for key in ("client_id", "client_secret"):
            if not isinstance(merged[key], str):
                raise ConfigError(f"google.json: {key} must be a string")
        if not isinstance(merged["calendars"], list) or not isinstance(merged["task_lists"], dict):
            raise ConfigError("google.json: calendars must be an array and task_lists an object")
        if not isinstance(merged["drive_ids"], dict) or not isinstance(merged["tools"], dict):
            raise ConfigError("google.json: drive_ids and tools must be objects")
        if not isinstance(merged["skills_dir"], str):
            raise ConfigError("google.json: skills_dir must be a string")
        if merged["skills_dir"]:
            merged["skills_dir"] = _expand_path(merged["skills_dir"], data_dir)
    elif name == "wechat.json":
        for key in ("cli_path",):
            if not isinstance(merged[key], str):
                raise ConfigError(f"wechat.json: {key} must be a string")
        for key in ("sessions", "exclude_group_keywords", "protected_subtrees"):
            if not isinstance(merged[key], list) or not all(isinstance(item, str) for item in merged[key]):
                raise ConfigError(f"wechat.json: {key} must be an array of strings")
        merged["protected_subtrees"] = protected_wechat_subtrees(
            data_dir / "02_inbox" / "wechat", merged["protected_subtrees"])
        if "session_rules" in merged:
            merged["session_rules"] = wechat_session_rules(merged["session_rules"])
        from wechat_rules import effective_rules, normalize_rules

        if "rules" in value:
            try:
                merged["rules"] = normalize_rules(value.get("rules"))
            except ValueError as exc:
                raise ConfigError(f"wechat.json: {exc}") from exc
        else:
            # Older files describe the same decisions through the dynamic_groups /
            # dynamic_context settings; translate them once, on read.
            merged["rules"] = effective_rules(merged)
        sources = merged.get("sources")
        if not isinstance(sources, dict) or not all(
                isinstance(sources.get(key, True), bool) for key in ("groups", "private")):
            raise ConfigError("wechat.json: sources must hold boolean groups and private")
        merged["sources"] = {"groups": bool(sources.get("groups", True)),
                             "private": bool(sources.get("private", True))}
        # Only treat schedule_mode as authoritative when it was written. A
        # legacy file may still carry frequency/custom_* without the new key.
        schedule_source = merged if "schedule_mode" in value else {**merged, "schedule_mode": ""}
        merged.update(normalize_wechat_schedule(schedule_source, strict=True))
        attachments = merged.get("attachments")
        if not isinstance(attachments, dict) or not isinstance(attachments.get("enabled"), bool):
            raise ConfigError("wechat.json: attachments.enabled must be a boolean")
        # 附件只登记文件名与路径，不复制也不上传，因此没有体积与后缀限制。
        merged["attachments"] = {"enabled": attachments["enabled"]}
        drive_folders = merged.get("drive_folders")
        if not isinstance(drive_folders, dict):
            raise ConfigError("wechat.json: drive_folders must be an object")
        for key, value in drive_folders.items():
            if not isinstance(value, str):
                raise ConfigError(f"wechat.json: drive_folders.{key} must be a string")
        merged["drive_folders"] = {key: value.strip() for key, value in drive_folders.items() if value.strip()}
        merged["cli_path"] = _expand_path(merged["cli_path"], data_dir) if merged["cli_path"] else ""
    elif name == "tools.json":
        if not isinstance(merged["agent_cli"], dict) or not all(isinstance(v, str) for v in merged["agent_cli"].values()):
            raise ConfigError("tools.json: agent_cli must be an object of strings")
        for key in ("terminal", "skills_dir", "workspace_root"):
            if not isinstance(merged[key], str):
                raise ConfigError(f"tools.json: {key} must be a string")
        for key in ("terminal", "skills_dir", "workspace_root"):
            if merged[key]:
                merged[key] = _expand_path(merged[key], data_dir)
        merged["agent_cli"] = {key: _expand_path(path, data_dir) if path else ""
                               for key, path in merged["agent_cli"].items()}
    return merged


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_config(data_dir: Path, name: str) -> Dict[str, Any]:
    if name not in DEFAULTS:
        raise ConfigError(f"Unknown config file: {name}")
    path = data_dir / "config" / name
    if not path.exists():
        value = json.loads(json.dumps(DEFAULTS[name]))
        atomic_write_json(path, value)
        return _validate(name, value, data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{name}: could not read valid JSON ({exc})") from exc
    return _validate(name, raw, data_dir)


def save_config(data_dir: Path, name: str, value: Dict[str, Any]) -> Dict[str, Any]:
    validated = _validate(name, value, data_dir)
    atomic_write_json(data_dir / "config" / name, validated)
    return validated


def load_memory(data_dir: Path) -> str:
    path = data_dir / "config" / "memory.md"
    if not path.exists():
        atomic_write_text(path, "")
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"memory.md: could not read file ({exc})") from exc



WORKBENCH_DIR = Path(__file__).resolve().parent
FROZEN = getattr(sys, "frozen", False)
COMPILED = "__compiled__" in globals()
APP_DIR = Path(sys.argv[0]).resolve().parent if FROZEN or COMPILED else WORKBENCH_DIR.parent
BASE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
PACKAGED_INSTALL = APP_DIR.name.lower() == "app" and (APP_DIR / "VERSION").is_file()
# This value is part of the HTTP and MCP compatibility contract.
RUNTIME_PROFILE = "public"
INSTALL_DIR = APP_DIR.parent if PACKAGED_INSTALL else APP_DIR
INSTALL_DATA = INSTALL_DIR / "data"
MCP_STDIO = "--mcp" in sys.argv or Path(sys.argv[0]).name == "workbench_mcp.py"
MCP_DATA_DIR = os.environ.get("WORKBENCH_DATA_DIR", "").strip() if MCP_STDIO else ""
TEST_DATA_ROOT = test_data_root(APP_DIR)
mcp_test_dir = TEST_DATA_ROOT / os.environ.get("WORKBENCH_PORT", "")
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
    return workbench_runtime.clock().now().astimezone().tzinfo


def workbench_now():
    return workbench_runtime.clock().now(effective_time_zone())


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
    if not TEST_MODE:
        _reject_reparse_points(configured_path)
    PRODUCTION_DATA_DIR = configured_path if TEST_MODE else configured_path.resolve()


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
DATA_DIR = TEST_DATA_ROOT / str(PORT) if TEST_MODE else PRODUCTION_DATA_DIR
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


MEMORY_CONFIG_PATH = CONFIG_DIR / "memory.md"
load_memory(DATA_DIR)


# server.py and the domain/route modules split out of it. They import runtime config by
# value, so every refresh below must reach each of them.
SERVER_MODULES = (
    "server",
    "local_schedules", "remote_refresh", "import_sources", "schedule_sources", "manual_sync", "overview",
    "wechat_archive", "attachments", "daily_brief", "action_cards", "wechat_landing", "import_candidates",
    "wechat_pipeline", "assistant_chat", "store",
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
    for module_name in _RELOAD_MODULES:
        module = sys.modules.get(module_name)
        if module is not None:
            if hasattr(module, "GOOGLE_ENABLED"):
                module.GOOGLE_ENABLED = GOOGLE_ENABLED
            if hasattr(module, "DRIVE_ENABLED"):
                module.DRIVE_ENABLED = DRIVE_ENABLED
    return {"enabled": GOOGLE_ENABLED, "drive_enabled": DRIVE_ENABLED}

# 卡片、日程、候选卡与卡片动态只存在 STORE_DB 这一个 SQLite 数据库里（见 store.py）；
# STATE_DIR 里只剩账本、缓存和日志类文件。首次启动时旧版的 JSON 文件由 store_migration 迁入。
STATE_DIR = DATA_DIR / "01_state"
STORE_DB = DATA_DIR / "workbench.db"
BACKUPS_DIR = DATA_DIR / "backups"
PROJECTS_SAMPLE_JSON = BASE_DIR / "1_state" / "ACTIVE_PROJECTS.sample.json"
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

def _google_runtime_config(data: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """Check the legacy container mapping supplied by the validated Google config."""
    try:
        if not data.get("calendars") and not data.get("task_lists") and not data.get("drive_ids"):
            return dict(data), ""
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
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, "Google configuration in the Data Dir is invalid or incomplete."
    return dict(data), ""


GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR = _google_runtime_config(GOOGLE_KERNEL_CONFIG)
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

_RELOAD_MODULES = (
    "onboarding", "onboarding_preferences", "google_oauth", "google_health",
    "google_sync", "google_drive_cards", "google_drive_transfer", "google_source_write",
    *SERVER_MODULES, "storage", "workbench_mcp",
)


def reload_runtime_configs() -> Dict[str, Any]:
    """Re-read every public config file and refresh this process's runtime globals.

    Call after ``migrate_legacy(..., dry_run=False)`` so the already-running
    server stops serving the pre-migration in-memory snapshots (Google switches,
    calendars, task lists, Drive ids, WeChat rules and the workbench/onboarding
    mapping). Modules that imported these names by value are refreshed too.
    """
    global GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR, GOOGLE_ENABLED, DRIVE_ENABLED
    global DRIVE_IDS, DRIVE_ROOT_NAME, CALENDARS, TASK_LISTS, GOOGLE_TOOLS, SOURCE_CATEGORY_MAP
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
    GOOGLE_CONFIG, GOOGLE_CONFIG_ERROR = _google_runtime_config(GOOGLE_KERNEL_CONFIG)
    GOOGLE_ENABLED = not TEST_MODE and bool(google_kernel.get("enabled", False))
    DRIVE_ENABLED = GOOGLE_ENABLED and bool(google_kernel.get("drive", {}).get("enabled", False))
    DRIVE_IDS = dict(GOOGLE_CONFIG.get("drive_ids", {}))
    DRIVE_ROOT_NAME = GOOGLE_CONFIG.get("drive_root_name", "Personal_Workbench")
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
        "DRIVE_IDS": DRIVE_IDS, "DRIVE_ROOT_NAME": DRIVE_ROOT_NAME,
        "CALENDARS": CALENDARS, "TASK_LISTS": TASK_LISTS,
        "SOURCE_CATEGORY_MAP": SOURCE_CATEGORY_MAP,
        "GOOGLE_KERNEL_CONFIG": GOOGLE_KERNEL_CONFIG, "WECHAT_CONFIG": WECHAT_CONFIG,
        "TOOLS_CONFIG": TOOLS_CONFIG, "WORKBENCH_CONFIG": WORKBENCH_CONFIG,
        "WECHAT_PROTECTED_SUBTREES": WECHAT_PROTECTED_SUBTREES,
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
