"""One-time import of former source-tree data and configuration."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict

from config import DEFAULTS, ConfigError, WECHAT_ARCHIVE_ONLY_DIR, _reject_reparse_points, _validate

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


def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _same_location(source: Path, target: Path) -> bool:
    """True when both paths resolve to the same file, so a copy would be a no-op."""
    try:
        return source.resolve(strict=False) == target.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _merge_missing_keys(current: Dict[str, Any], legacy: Dict[str, Any]) -> Dict[str, Any]:
    """Add legacy keys the current mapping does not have yet; never overwrite."""
    merged = dict(current)
    for key, value in legacy.items():
        if key not in merged:
            merged[key] = value
    return merged


# Runtime/derived state never belongs to a migrated profile: it describes this
# installation's current run, not the user's saved preferences.
_ONBOARDING_RUNTIME_KEYS = {"google_enabled", "drive_enabled", "orca"}
_ONBOARDING_RUNTIME_PREFIXES = ("brief_attempt", "brief_last_success", "brief_generation")
_ONBOARDING_DEFAULT_EQUIVALENTS = {
    "brief_mode": "daily", "brief_time": "09:00", "owner_name": "", "time_zone": "auto",
}


def _onboarding_import(current: Dict[str, Any], legacy: Any) -> Dict[str, Any]:
    """Fill missing legacy AI/preference keys without clobbering configured values."""
    if not isinstance(legacy, dict):
        raise ConfigError("settings.json: expected a JSON object")
    merged = dict(current)
    for key, value in legacy.items():
        if key in _ONBOARDING_RUNTIME_KEYS or key.startswith(_ONBOARDING_RUNTIME_PREFIXES):
            continue
        existing = merged.get(key)
        if key in _ONBOARDING_DEFAULT_EQUIVALENTS and existing == _ONBOARDING_DEFAULT_EQUIVALENTS[key]:
            merged[key] = value
        elif key not in merged or _is_empty(existing):
            merged[key] = value
    return merged


def _workbench_import(current: Dict[str, Any], legacy: Any) -> Dict[str, Any]:
    """Mirror the legacy owner/brief/timezone preferences onto workbench.json."""
    if not isinstance(legacy, dict):
        raise ConfigError("settings.json: expected a JSON object")
    merged = dict(current)
    for key in ("owner_name", "brief_mode", "brief_time", "time_zone"):
        if merged.get(key) == DEFAULTS["workbench.json"].get(key) and key in legacy:
            merged[key] = legacy[key]
    return merged


def _tools_import(current: Dict[str, Any], legacy: Any) -> Dict[str, Any]:
    """Import a legacy tools.json, filling only fields that are still empty."""
    if not isinstance(legacy, dict):
        raise ConfigError("tools.json: expected a JSON object")
    merged = dict(current)
    for key in ("terminal", "skills_dir", "workspace_root"):
        value = legacy.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ConfigError(f"tools.json: {key} must be a string")
        if value.strip() and not str(merged.get(key) or "").strip():
            merged[key] = value
    legacy_cli = legacy.get("agent_cli")
    if legacy_cli is not None:
        if not isinstance(legacy_cli, dict) or not all(isinstance(v, str) for v in legacy_cli.values()):
            raise ConfigError("tools.json: agent_cli must be an object of strings")
        merged_cli = dict(merged.get("agent_cli") or {})
        for key, value in legacy_cli.items():
            if value.strip() and not str(merged_cli.get(key) or "").strip():
                merged_cli[key] = value
        merged["agent_cli"] = merged_cli
    return merged


def _wechat_session_names(value: Any) -> list:
    """Legacy ``isolated_sessions`` entries carry chat names; keep the names only."""
    names: list = []
    if not isinstance(value, list):
        return names
    for entry in value:
        if isinstance(entry, str):
            name = entry.strip()
        elif isinstance(entry, dict):
            name = str(entry.get("chat") or entry.get("name") or entry.get("username") or "").strip()
        else:
            name = ""
        if name and name not in names:
            names.append(name)
    return names


def _wechat_import(current: Dict[str, Any], legacy: Any) -> Dict[str, Any]:
    """Map the legacy ``wechat_config.json`` schema onto the current ``wechat.json``.

    Legacy keys ``wechat_cli`` and ``attachments.enabled``
    become ``cli_path`` and the current attachments block, and ``enabled``
    is derived from a usable CLI or session list. Existing non-empty target
    values always win, so a second migration is a no-op.
    """
    if not isinstance(legacy, dict):
        raise ConfigError("wechat_config.json: expected a JSON object")
    merged = dict(current)
    cli = legacy.get("cli_path") or legacy.get("wechat_cli")
    if cli is not None and not isinstance(cli, str):
        raise ConfigError("wechat_config.json: wechat_cli must be a string")
    if isinstance(cli, str) and cli.strip() and not str(merged.get("cli_path") or "").strip():
        merged["cli_path"] = cli.strip()
    names = _wechat_session_names(legacy.get("sessions"))
    if names and not merged.get("sessions"):
        merged["sessions"] = names
    isolated = _wechat_session_names(legacy.get("isolated_sessions"))
    if isolated:
        current_isolated = list(merged.get("isolated_sessions") or [])
        existing_names = set(_wechat_session_names(current_isolated))
        merged["isolated_sessions"] = current_isolated + [
            {"chat": name, "subfolder": WECHAT_ARCHIVE_ONLY_DIR} for name in isolated if name not in existing_names
        ]
        merged["sessions"] = [name for name in merged.get("sessions", []) if name not in isolated]
    keywords = legacy.get("exclude_group_keywords")
    if not keywords and isinstance(legacy.get("dynamic_groups"), dict):
        keywords = legacy["dynamic_groups"].get("exclude_group_keywords")
    if isinstance(keywords, list) and keywords and not merged.get("exclude_group_keywords"):
        merged["exclude_group_keywords"] = [item for item in keywords if isinstance(item, str) and item]
    protected = legacy.get("protected_subtrees")
    if isinstance(protected, list) and protected and not merged.get("protected_subtrees"):
        merged["protected_subtrees"] = [item for item in protected if isinstance(item, str) and item]
    attachments = dict(merged.get("attachments")) if isinstance(merged.get("attachments"), dict) else {}
    attachments.setdefault("enabled", DEFAULTS["wechat.json"]["attachments"]["enabled"])
    legacy_attachments = legacy.get("attachments")
    if isinstance(legacy_attachments, dict):
        if isinstance(legacy_attachments.get("enabled"), bool) and not attachments["enabled"]:
            attachments["enabled"] = legacy_attachments["enabled"]
    merged["attachments"] = {"enabled": bool(attachments.get("enabled"))}
    legacy_folders = legacy.get("drive_folders")
    if isinstance(legacy_folders, dict):
        folders = dict(merged.get("drive_folders")) if isinstance(merged.get("drive_folders"), dict) else {}
        for key in ("wechat_inbox", "attachments_inbox"):
            value = legacy_folders.get(key)
            if isinstance(value, str) and value.strip() and not str(folders.get(key) or "").strip():
                folders[key] = value.strip()
        if folders:
            merged["drive_folders"] = folders
    if not merged.get("enabled") and (str(merged.get("cli_path") or "").strip() or merged.get("sessions")
                                      or merged.get("isolated_sessions")):
        merged["enabled"] = True
    return merged


def _merge_google_config(current: Dict[str, Any], legacy: Any, data_dir: Path) -> Dict[str, Any]:
    """Import empty legacy container fields while preserving the user's switches.

    ``enabled`` / ``drive.enabled`` and the per-service switches always come from
    the current file, so an installed user who already opted in stays opted in.
    """
    payload = _legacy_google_payload(legacy, data_dir)
    merged = (json.loads(json.dumps(current)) if isinstance(current, dict)
              else json.loads(json.dumps(DEFAULTS["google.json"])))
    for key in ("calendars", "task_lists", "source_category_map", "drive_ids", "tools"):
        if not merged.get(key) and payload.get(key):
            merged[key] = json.loads(json.dumps(payload[key]))
    for key in ("client_id", "client_secret", "skills_dir"):
        if not str(merged.get(key) or "").strip() and str(payload.get(key) or "").strip():
            merged[key] = payload[key]
    for service in ("calendar", "tasks", "drive"):
        row = dict(merged.get(service) or {})
        row.setdefault("enabled", False)
        row.setdefault("id", "")
        if not str(row.get("id") or "").strip() and str(payload[service].get("id") or "").strip():
            row["id"] = payload[service]["id"]
        merged[service] = row
    merged.setdefault("enabled", False)
    return merged


def migrate_legacy(data_dir: Path, legacy_root: Path, *, dry_run: bool = False) -> Dict[str, Any]:
    """Copy legacy configs/directories once; existing destinations always win."""
    from config import atomic_write_json, atomic_write_text, load_config

    actions: list = []
    failures: list = []
    writes: Dict[Path, tuple] = {}
    applied = 0
    skipped = 0

    def plan(source: Path, target: Path, action: str) -> None:
        actions.append({"source": str(source), "target": str(target), "action": action})

    def fail(source: Path, action: str, message: Any) -> None:
        failures.append({"source": str(source), "action": action, "error": str(message)[:200]})

    def merged_config(name: str, source: Path, target: Path, transform) -> None:
        """Plan a schema-aware merge that only fills what the target still lacks."""
        nonlocal skipped
        if not source.is_file() or _same_location(source, target):
            return
        _reject_reparse_points(source)
        _reject_reparse_points(target)
        action = f"merge_{name.split('.')[0]}"
        try:
            legacy = _read_json_file(source)
        except (OSError, ValueError) as exc:
            fail(source, action, f"{name}: {exc}")
            return
        current = None
        if target.exists():
            try:
                current = _read_json_file(target)
            except (OSError, ValueError):
                current = None
        base = (json.loads(json.dumps(current)) if isinstance(current, dict)
                else json.loads(json.dumps(DEFAULTS[name])))
        try:
            validated = _validate(name, transform(base, legacy), data_dir)
        except (ConfigError, KeyError, TypeError, ValueError) as exc:
            fail(source, action, f"{name}: {exc}")
            return
        reference = None
        try:
            reference = _validate(
                name, current if isinstance(current, dict) else json.loads(json.dumps(DEFAULTS[name])), data_dir)
        except (ConfigError, KeyError, TypeError, ValueError):
            reference = None
        if reference == validated:
            skipped += 1
            return
        plan(source, target, action)
        writes[target] = ("json", validated, source, action)

    from store_db import DB_NAME, holds_data
    from store_migration import ARCHIVED_FILES as LEGACY_STATE_FILES

    # 数据库已有数据（或已迁移过）时，不再把旧版 JSON 拷回来；空库则照拷，下次启动由 Store 迁入。
    store_ready = holds_data(data_dir / DB_NAME)
    # Whole legacy directories: copy every file that is not there yet.
    for name in ("00_profile", "01_state", "02_inbox", "03_daily_briefs", "04_handoff", "05_dispatch_logs"):
        source, target = legacy_root / name, data_dir / name
        _reject_reparse_points(source)
        _reject_reparse_points(target)
        if not source.is_dir() or _same_location(source, target):
            continue
        for item in source.rglob("*"):
            _reject_reparse_points(item)
            if not item.is_file():
                continue
            destination = target / item.relative_to(source)
            if store_ready and name == "01_state" and item.parent == source and item.name in LEGACY_STATE_FILES:
                skipped += 1  # 卡片、日程、候选已在数据库里：不再把旧版 JSON 拷回来，免得下次启动两边分叉
            elif destination.exists():
                skipped += 1
            else:
                plan(item, destination, "copy")

    # Templates the kernel writes on first start (wechat/tools/google/workbench)
    # must still be importable while they only carry default/empty values.
    merged_config("wechat.json", legacy_root / "scripts" / "wechat_config.json",
                  data_dir / "config" / "wechat.json", _wechat_import)
    merged_config("tools.json", legacy_root / "config" / "tools.json",
                  data_dir / "config" / "tools.json", _tools_import)
    merged_config("google.json", legacy_root / "config" / "google_config.json",
                  data_dir / "config" / "google.json",
                  lambda base, legacy: _merge_google_config(base, legacy, data_dir))
    merged_config("workbench.json", legacy_root / "01_state" / "preferences" / "settings.json",
                  data_dir / "config" / "workbench.json", _workbench_import)

    # onboarding.json keeps runtime state, so only missing keys are merged.
    settings_source = legacy_root / "01_state" / "preferences" / "settings.json"
    onboarding_target = data_dir / "config" / "onboarding.json"
    if settings_source.is_file() and not _same_location(settings_source, onboarding_target):
        _reject_reparse_points(settings_source)
        _reject_reparse_points(onboarding_target)
        try:
            legacy = _read_json_file(settings_source)
            current = _read_json_file(onboarding_target) if onboarding_target.is_file() else None
            if not isinstance(current, dict):
                current = {}
            merged = _onboarding_import(current, legacy)
        except (OSError, ValueError, ConfigError) as exc:
            fail(settings_source, "merge_onboarding", f"onboarding.json: {exc}")
        else:
            if merged == current:
                skipped += 1
            else:
                plan(settings_source, onboarding_target, "merge_onboarding")
                writes[onboarding_target] = ("json", merged, settings_source, "merge_onboarding")

    # An empty memory file is still a default; fill it from the legacy profile.
    memory_source = legacy_root / "00_profile" / "MEMORY.md"
    memory_target = data_dir / "config" / "memory.md"
    if memory_source.is_file() and not _same_location(memory_source, memory_target):
        _reject_reparse_points(memory_source)
        _reject_reparse_points(memory_target)
        try:
            text = memory_source.read_text(encoding="utf-8-sig")
            current_text = memory_target.read_text(encoding="utf-8-sig") if memory_target.is_file() else ""
        except OSError as exc:
            fail(memory_source, "merge_memory", f"memory.md: {exc}")
        else:
            if current_text.strip() or not text.strip():
                skipped += 1
            else:
                plan(memory_source, memory_target, "merge_memory")
                writes[memory_target] = ("text", text, memory_source, "merge_memory")

    # The credential vault lives under config/, not the copied 01_state tree.
    vault_target = data_dir / "config" / "credentials.dpapi.json"
    vault_source = None
    for candidate in (legacy_root / "01_state" / "preferences" / "credentials.dpapi.json",
                      data_dir / "01_state" / "preferences" / "credentials.dpapi.json"):
        if candidate.is_file() and not _same_location(candidate, vault_target):
            vault_source = candidate
            break
    if vault_source is not None:
        _reject_reparse_points(vault_source)
        _reject_reparse_points(vault_target)
        try:
            legacy = _read_json_file(vault_source)
            current = _read_json_file(vault_target) if vault_target.is_file() else {}
            if not isinstance(legacy, dict):
                raise ConfigError("credentials.dpapi.json: expected a JSON object")
            if not isinstance(current, dict):
                current = {}
            merged = _merge_missing_keys(current, legacy)
        except (OSError, ValueError, ConfigError) as exc:
            fail(vault_source, "merge_vault", f"credentials.dpapi.json: {exc}")
        else:
            if merged == current:
                skipped += 1
            else:
                plan(vault_source, vault_target, "merge_vault")
                writes[vault_target] = ("json", merged, vault_source, "merge_vault")

    if not dry_run:
        for action in actions:
            _reject_reparse_points(Path(action["source"]))
        for action in actions:
            source, target = Path(action["source"]), Path(action["target"])
            if target in writes:
                continue
            if target.exists():
                skipped += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                temporary = target.with_name(f".{target.name}.migration.tmp")
                shutil.copyfile(source, temporary)
                os.replace(temporary, target)
            except OSError as exc:
                fail(source, action["action"], exc)
                continue
            if target.parent == data_dir / "config" and target.name in DEFAULTS:
                # A copied legacy config must satisfy the current schema;
                # otherwise fall back to the empty default so a migration can
                # never block startup.
                try:
                    load_config(data_dir, target.name)
                except (ConfigError, OSError, ValueError) as exc:
                    atomic_write_json(target, json.loads(json.dumps(DEFAULTS[target.name])))
                    fail(source, action["action"], f"{target.name}: {exc}")
                    continue
            applied += 1
        for target, (mode, payload, source, action) in writes.items():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if mode == "json":
                    atomic_write_json(target, payload)
                else:
                    atomic_write_text(target, payload)
            except OSError as exc:
                fail(source, action, exc)
                continue
            applied += 1
    return {"dry_run": dry_run, "actions": actions, "failures": failures,
            "applied": applied, "skipped": skipped, "changed": applied > 0}
