"""Single public configuration kernel and legacy migration helpers."""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, Dict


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
        "attachments": {"enabled": False, "max_mb": 20},
        "schedule_mode": "manual", "interval_hours": 2, "fixed_times": [],
    },
    "tools.json": {
        "terminal": "", "agent_cli": {}, "skills_dir": "", "workspace_root": "",
    },
}


class ConfigError(ValueError):
    """A readable configuration schema error."""


WECHAT_SCHEDULE_MODES = ("manual", "interval", "fixed_times")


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
            data_dir / "inbox" / "wechat", merged["protected_subtrees"])
        # Only treat schedule_mode as authoritative when it was written. A
        # legacy file may still carry frequency/custom_* without the new key.
        schedule_source = merged if "schedule_mode" in value else {**merged, "schedule_mode": ""}
        merged.update(normalize_wechat_schedule(schedule_source, strict=True))
        attachments = merged.get("attachments")
        if not isinstance(attachments, dict) or not isinstance(attachments.get("enabled"), bool):
            raise ConfigError("wechat.json: attachments.enabled must be a boolean")
        if not isinstance(attachments.get("max_mb"), int) or not 1 <= attachments["max_mb"] <= 500:
            raise ConfigError("wechat.json: attachments.max_mb must be from 1 to 500")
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


def _legacy_google_payload(legacy: Any, data_dir: Path) -> Dict[str, Any]:
    """Map a legacy ``google_config.json`` onto the validated ``google.json`` schema.

    The legacy file predates the single-public kernel: it has no master/service
    switches and carries container IDs plus tool paths. Migration copies those
    mappings so a later opt-in reuses them, but it never turns Google on by
    itself (``enabled`` and every service switch stay ``false``), because
    migration must not start any outbound request.
    """
    if not isinstance(legacy, dict):
        raise ConfigError("google_config.json: expected a JSON object")
    merged = json.loads(json.dumps(DEFAULTS["google.json"]))
    legacy = dict(legacy)
    legacy.pop("enabled", None)
    legacy.pop("calendar", None)
    legacy.pop("tasks", None)
    legacy.pop("drive", None)
    for key in ("client_id", "client_secret", "skills_dir"):
        value = legacy.get(key)
        if value is not None and not isinstance(value, str):
            raise ConfigError(f"google_config.json: {key} must be a string")
        if isinstance(value, str):
            merged[key] = value
    for key in ("calendars", "task_lists", "source_category_map", "drive_ids", "tools"):
        if key in legacy and not isinstance(legacy[key], type(DEFAULTS["google.json"][key])):
            raise ConfigError(f"google_config.json: {key} has an invalid type")
        if key in legacy:
            merged[key] = legacy[key]
    for row in merged["calendars"]:
        if not isinstance(row, dict) or not isinstance(row.get("id", ""), str):
            raise ConfigError("google_config.json: calendars entries must contain a string id")
    if not all(isinstance(value, str) for value in merged["task_lists"].values()):
        raise ConfigError("google_config.json: task_lists values must be strings")
    calendar_ids = [row.get("id") for row in merged["calendars"]
                    if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()]
    if calendar_ids:
        merged["calendar"]["id"] = calendar_ids[0]
    task_ids = [value for value in merged["task_lists"].values()
                if isinstance(value, str) and value.strip()]
    if task_ids:
        merged["tasks"]["id"] = task_ids[0]
    drive_ids = merged["drive_ids"]
    if isinstance(drive_ids.get("workbench_root"), str):
        merged["drive"]["id"] = drive_ids["workbench_root"]
    return _validate("google.json", merged, data_dir)


def migrate_legacy(data_dir: Path, legacy_root: Path, *, dry_run: bool = False) -> Dict[str, Any]:
    """Copy legacy configs/directories once; existing destinations always win."""
    mapping = {
        legacy_root / "config" / "google_config.json": data_dir / "config" / "google.json",
        legacy_root / "scripts" / "wechat_config.json": data_dir / "config" / "wechat.json",
        legacy_root / "01_state" / "preferences" / "settings.json": data_dir / "config" / "onboarding.json",
        legacy_root / "00_profile" / "MEMORY.md": data_dir / "config" / "memory.md",
        legacy_root / "00_profile": data_dir / "00_profile",
        legacy_root / "01_state": data_dir / "01_state",
        legacy_root / "02_inbox": data_dir / "02_inbox",
        legacy_root / "03_daily_briefs": data_dir / "03_daily_briefs",
        legacy_root / "04_handoff": data_dir / "04_handoff",
        legacy_root / "05_dispatch_logs": data_dir / "05_dispatch_logs",
    }
    actions = []
    failures: list = []
    for source, target in mapping.items():
        _reject_reparse_points(source)
        _reject_reparse_points(target)
        if not source.exists():
            continue
        if source.is_dir():
            for item in source.rglob("*"):
                _reject_reparse_points(item)
                if item.is_file():
                    destination = target / item.relative_to(source)
                    if not destination.exists():
                        actions.append({"source": str(item), "target": str(destination), "action": "copy"})
        elif source.name == "google_config.json" and target.name == "google.json":
            # The legacy file has a different schema; always route it through the
            # mapping + validation instead of copying it verbatim.
            if not target.exists():
                actions.append({"source": str(source), "target": str(target), "action": "merge_google"})
            else:
                try:
                    current = json.loads(target.read_text(encoding="utf-8-sig"))
                    if current == DEFAULTS["google.json"]:
                        actions.append({"source": str(source), "target": str(target), "action": "merge_google"})
                except (OSError, ValueError):
                    pass
        elif not target.exists():
            actions.append({"source": str(source), "target": str(target), "action": "copy"})

    old_settings = legacy_root / "01_state" / "preferences" / "settings.json"
    workbench_path = data_dir / "config" / "workbench.json"
    if old_settings.is_file() and workbench_path.is_file():
        try:
            old_values = json.loads(old_settings.read_text(encoding="utf-8-sig"))
            current = json.loads(workbench_path.read_text(encoding="utf-8-sig"))
            migrated = {**current}
            for key in ("owner_name", "brief_mode", "brief_time", "time_zone"):
                if current.get(key) == DEFAULTS["workbench.json"].get(key) and key in old_values:
                    migrated[key] = old_values[key]
            if migrated != current:
                actions.append({"source": str(old_settings), "target": str(workbench_path), "action": "merge_settings"})
        except (OSError, ValueError):
            pass
    if not dry_run:
        sources = {Path(action["source"]) for action in actions}
        for source in sources:
            candidates = [source]
            if source.is_dir():
                candidates.extend(source.rglob("*"))
            if any(path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0)
                   & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) for path in candidates):
                raise ConfigError(f"Migration source contains a symbolic link or reparse point: {source.name}")
        for action in actions:
            source, target = Path(action["source"]), Path(action["target"])
            target.parent.mkdir(parents=True, exist_ok=True)
            if action["action"] == "merge_google":
                try:
                    legacy = json.loads(source.read_text(encoding="utf-8-sig"))
                    validated = _legacy_google_payload(legacy, data_dir)
                except (OSError, ValueError, ConfigError) as exc:
                    # A legacy file that cannot satisfy the current schema must not
                    # block startup: keep the empty default and report the reason.
                    failures.append({"source": str(source), "action": "merge_google",
                                     "error": str(exc)[:200]})
                    continue
                atomic_write_json(target, validated)
            elif action["action"] == "merge_settings":
                old_values = json.loads(source.read_text(encoding="utf-8-sig"))
                current = json.loads(target.read_text(encoding="utf-8-sig"))
                for key in ("owner_name", "brief_mode", "brief_time", "time_zone"):
                    if current.get(key) == DEFAULTS["workbench.json"].get(key) and key in old_values:
                        current[key] = old_values[key]
                atomic_write_json(target, current)
            else:
                if not target.exists():
                    temporary = target.with_name(f".{target.name}.migration.tmp")
                    shutil.copyfile(source, temporary)
                    os.replace(temporary, target)
                    if target.parent == data_dir / "config" and target.name in DEFAULTS:
                        # A copied legacy config must still satisfy the current
                        # schema; otherwise fall back to the empty default so a
                        # migration can never block startup.
                        try:
                            load_config(data_dir, target.name)
                        except (ConfigError, OSError, ValueError) as exc:
                            atomic_write_json(target, json.loads(json.dumps(DEFAULTS[target.name])))
                            failures.append({"source": str(source), "action": "copy",
                                             "error": f"{target.name}: {exc}"[:200]})
    return {"dry_run": dry_run, "actions": actions, "failures": failures,
            "changed": bool(actions and not dry_run)}
