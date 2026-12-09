"""Explicit Drive uploads and pulls for workbench state."""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
from config import (
    DISPATCH_LOGS_DIR,
    HANDOFF_DIR,
    DRIVE_SYNC_LOCK,
    DRIVE_SYNC_STATUS,
    LOGGER,
    PROJECTS_SAMPLE_JSON,
    STATE_LOCK,
    TEST_MODE,
    get_gdrive_bin,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from storage import (
    atomic_write_json,
    load_json,
    merge_projects_docs,
)
from google_drive_cards import (
    _DRIVE_DEBOUNCE_LOCK,
    _LAST_UPLOADED_HASHES,
    _drive_json,
    _drive_project_id,
    _drive_subfolder,
    _record_drive_attachments,
    _shareable_card,
    _upload_card_attachments,
    _upload_shareable_state,
    _upload_state_content,
    drive_context,
)
from google_sync_support import (
    PROJECTS_MD_REMOTE_NAME,
    PROJECTS_REMOTE_NAME,
    SCHEDULES_REMOTE_NAME,
    _iso_timestamp,
    card_state_snapshot,
    workspace_store,
)
import google_drive_cards
import workbench_runtime


def _upload_handoff_file(gdrive_bin: str, fpath: Path) -> Tuple[int, str]:
    """Upload one 04_handoff/ file into the Drive handoff folder."""
    with DRIVE_SYNC_LOCK:
        folder_id = _drive_subfolder(gdrive_bin, "handoff_folder", "04_handoff")
        last_msg = ""
        for attempt in range(2):
            if attempt > 0:
                refresh_proxy_env_if_needed(force=True)
                workbench_runtime.clock().sleep(1.5)
            rc_u, out_u, err_u = run_cmd(
                [gdrive_bin, "mutate", "upload", str(fpath), "--parent", folder_id],
                timeout=35,
            )
            if rc_u == 0:
                return 0, ""
            last_msg = (err_u or out_u).strip()[:120]
    return 1, last_msg


def push_card_state_to_drive(*, skip_card_json=False) -> List[Dict[str, Any]]:
    """Explicit, confirmed upload of local state to Drive.

    This is the only path that uploads state while Drive is on; it covers
    ``ACTIVE_PROJECTS.json`` / ``ACTIVE_PROJECTS.md``, ``local_schedules.json``,
    each card's attachments and every ``04_handoff/`` file. It is never called
    automatically — the manual-sync confirm handler invokes it after the user
    approves a preview. Returns one outcome row per pushed item.
    """
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return [{"id": "workbench-drive", "name": "Google Drive",
                 "state": "failed", "error": "Drive 未启用或未连接"}]
    outcomes: List[Dict[str, Any]] = []
    snapshot = card_state_snapshot()
    for name in (PROJECTS_REMOTE_NAME, PROJECTS_MD_REMOTE_NAME, SCHEDULES_REMOTE_NAME):
        if skip_card_json and name == PROJECTS_REMOTE_NAME:
            continue
        if name not in snapshot:
            outcomes.append({"id": name, "name": name, "state": "skipped", "error": "本地没有这份数据"})
            continue
        try:
            if name == SCHEDULES_REMOTE_NAME:
                rc, out, err = _upload_state_content(gdrive_bin, name, snapshot[name])
            else:
                rc, out, err = _upload_shareable_state(gdrive_bin, name)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            outcomes.append({"id": name, "name": name, "state": "failed",
                             "error": str(exc)[:160]})
            continue
        outcomes.append({"id": name, "name": name,
                         "state": "uploaded" if rc == 0 else "failed",
                         "error": "" if rc == 0 else (err or out).strip()[:160]})

    # Explicit push includes attachments even when the automatic upload toggle
    # is off; the toggle only governs background uploads.
    from onboarding import settings

    limit = float(settings().get("drive_attachment_max_mb") or 0) * 1024 * 1024
    try:
        projects = [p for p in (workspace_store().read_projects_doc().get("projects") or []) if isinstance(p, dict)]
    except (OSError, ValueError):
        projects = []
    for project in projects:
        card_id = str(project.get("id") or "")
        if not card_id:
            continue
        try:
            with DRIVE_SYNC_LOCK:
                uploaded = _upload_card_attachments(gdrive_bin, project, limit)
            _record_drive_attachments(card_id, uploaded)
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            outcomes.append({"id": f"attachment:{card_id}", "name": card_id, "state": "failed",
                             "error": str(exc)[:160]})
            continue
        if uploaded:
            outcomes.append({"id": f"attachment:{card_id}", "name": card_id, "state": "uploaded",
                             "count": len(uploaded)})

    if HANDOFF_DIR.exists():
        for path in sorted(HANDOFF_DIR.glob("*")):
            if not path.is_file():
                continue
            try:
                rc, _msg = _upload_handoff_file(gdrive_bin, path)
            except (RuntimeError, ValueError, KeyError, OSError) as exc:
                outcomes.append({"id": f"handoff:{path.name}", "name": path.name,
                                 "state": "failed", "error": str(exc)[:160]})
                continue
            outcomes.append({"id": f"handoff:{path.name}", "name": path.name,
                             "state": "uploaded" if rc == 0 else "failed", "error": ""})
    return outcomes


def drive_card_state_revision() -> List[Dict[str, str]]:
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        raise ValueError("Drive 未连接")
    revision = []
    with DRIVE_SYNC_LOCK:
        for name in (PROJECTS_REMOTE_NAME, SCHEDULES_REMOTE_NAME):
            file_id = _drive_project_id(gdrive_bin, name)
            if file_id:
                info = _drive_json(gdrive_bin, "readonly", "info", file_id)
                revision.append({"name": name, "id": file_id, "modified": info.get("modifiedTime") or ""})
    return revision


def sync_dispatch_logs_to_drive_async(files_to_sync: List[Path]) -> None:
    if TEST_MODE:
        return

    def _worker() -> None:
        gdrive_bin = get_gdrive_bin()
        if not gdrive_bin:
            return
        with DRIVE_SYNC_LOCK:
            ids_path = DISPATCH_LOGS_DIR / "_drive_ids.json"
            id_map: Dict[str, Any] = load_json(ids_path) if ids_path.exists() else {"folder_id": "", "files": {}}
            folder_id = str(id_map.get("folder_id") or "").strip()
            if not folder_id:
                try:
                    folder_id = _drive_subfolder(gdrive_bin, "dispatch_logs_folder", "05_dispatch_logs")
                except (RuntimeError, ValueError, KeyError, OSError) as exc:
                    LOGGER.warning("派单日志 Drive 目录获取失败: %s", exc)
                    return
                id_map["folder_id"] = folder_id

            file_ids: Dict[str, str] = id_map.setdefault("files", {})
            for fpath in files_to_sync:
                if not fpath.exists():
                    continue
                fname = fpath.name
                fid = file_ids.get(fname)
                if fid:
                    rc_u, out_u, err_u = run_cmd([gdrive_bin, "mutate", "update", fid, str(fpath)], timeout=35)
                    if rc_u != 0:
                        LOGGER.warning("Dispatch log Drive update failed (%s): %s", fname, (err_u or out_u)[:120])
                else:
                    rc_n, out_n, err_n = run_cmd(
                        [gdrive_bin, "mutate", "upload", str(fpath), "--parent", folder_id, "--json"],
                        timeout=35,
                    )
                    if rc_n == 0 and out_n.strip():
                        try:
                            new_fid = str((json.loads(out_n) or {}).get("id") or "")
                            if new_fid:
                                file_ids[fname] = new_fid
                        except Exception:
                            pass
                    else:
                        LOGGER.warning("Dispatch log Drive upload failed (%s): %s", fname, (err_n or out_n)[:120])
            atomic_write_json(ids_path, id_map)

    workbench_runtime.spawn("drive-transfer", _worker)


def _pull_projects_file_from_drive_if_newer() -> Optional[str]:
    if TEST_MODE:
        return None
    with _DRIVE_DEBOUNCE_LOCK:
        if google_drive_cards._DRIVE_SYNC_PENDING:
            return None
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return None

    try:
        with DRIVE_SYNC_LOCK:
            file_id = _drive_project_id(gdrive_bin, PROJECTS_REMOTE_NAME)
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        return f"Drive 文件发现失败: {exc}"
    if not file_id:
        return None

    rc, out, err_i = 1, "", ""
    for attempt in range(2):
        if attempt > 0:
            refresh_proxy_env_if_needed(force=True)
            workbench_runtime.clock().sleep(1.5)
        rc, out, err_i = run_cmd([gdrive_bin, "readonly", "info", file_id, "--json"], timeout=15)
        if rc == 0 and out.strip():
            break
    if rc != 0 or not out.strip():
        msg = f"Drive 元信息获取失败: {(err_i or out).strip()[:120]}"
        LOGGER.warning(msg)
        DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
        return msg
    try:
        meta = json.loads(out)
        remote_mod = meta.get("modifiedTime")
        if not remote_mod:
            return None
        remote_ts = dt.datetime.fromisoformat(remote_mod.replace("Z", "+00:00")).timestamp()
        local_ts = workspace_store().projects_modified_at()
        is_sample = PROJECTS_SAMPLE_JSON.is_file() and workspace_store().read_projects_doc() == load_json(PROJECTS_SAMPLE_JSON)
        if not is_sample and remote_ts <= local_ts + 5.0:
            return None
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            rc_d, out_d, err_d = 1, "", ""
            for attempt in range(2):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    workbench_runtime.clock().sleep(1.5)
                rc_d, out_d, err_d = run_cmd(
                    [gdrive_bin, "readonly", "download", file_id, "--out", str(tmp_path)],
                    timeout=30,
                )
                if rc_d == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                    break
            if rc_d != 0 or not tmp_path.exists():
                msg = f"Drive 拉取失败: {(err_d or out_d or '下载文件不存在').strip()[:120]}"
                LOGGER.warning(msg)
                DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
                return msg
            remote_doc = load_json(tmp_path)
            if not isinstance(remote_doc, dict) or not isinstance(remote_doc.get("projects"), list):
                raise ValueError("Drive 的卡片数据格式无效")
            remote_doc["projects"] = [_shareable_card(card) for card in remote_doc["projects"] if isinstance(card, dict)]
            with _DRIVE_DEBOUNCE_LOCK:
                if google_drive_cards._DRIVE_SYNC_PENDING:
                    return None
            with STATE_LOCK:
                local_doc = workspace_store().read_projects_doc()
                if is_sample and local_doc == load_json(PROJECTS_SAMPLE_JSON):
                    merged_doc = remote_doc
                else:
                    merged_doc = merge_projects_docs(local_doc, remote_doc, remote_ts, local_ts)
                workspace_store().write_project_state(merged_doc)
            DRIVE_SYNC_STATUS.update({
                "state": "synced",
                "last_sync_at": workbench_runtime.clock().now().strftime("%H:%M:%S"),
                "last_message": "已从 Drive 合并最新状态",
            })
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        msg = f"Drive 比对异常: {str(exc)[:80]}"
        LOGGER.warning(msg)
        DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
        return msg
    return None


def _merge_schedule_docs(local_doc: Dict[str, Any], remote_doc: Dict[str, Any],
                         remote_ts: float) -> Dict[str, Any]:
    remote_items = [dict(item) for item in (remote_doc.get("items") or []) if isinstance(item, dict)]
    merged: Dict[str, Dict[str, Any]] = {}
    remote_ids = set()
    for item in remote_items:
        item_id = str(item.get("id") or "")
        if item_id:
            merged[item_id] = item
            remote_ids.add(item_id)
    for item in (local_doc.get("items") or []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if not item_id or item_id in remote_ids:
            continue
        # Keep only local edits made after the remote snapshot; anything older
        # was either already exported or removed remotely.
        if _iso_timestamp(item.get("updated_at")) >= remote_ts:
            merged[item_id] = dict(item)
    return {
        "version": remote_doc.get("version") or local_doc.get("version") or "1.0",
        "items": list(merged.values()),
    }


def _pull_local_schedules_from_drive() -> Optional[str]:
    if TEST_MODE:
        return None
    with _DRIVE_DEBOUNCE_LOCK:
        if google_drive_cards._DRIVE_SYNC_PENDING:
            return None
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin:
        return None
    try:
        with DRIVE_SYNC_LOCK:
            file_id = _drive_project_id(gdrive_bin, SCHEDULES_REMOTE_NAME)
    except (RuntimeError, ValueError, KeyError, OSError):
        return None
    if not file_id:
        return None

    rc, out, _err = 1, "", ""
    for attempt in range(2):
        if attempt > 0:
            refresh_proxy_env_if_needed(force=True)
            workbench_runtime.clock().sleep(1.5)
        rc, out, _err = run_cmd([gdrive_bin, "readonly", "info", file_id, "--json"], timeout=15)
        if rc == 0 and out.strip():
            break
    if rc != 0 or not out.strip():
        return None
    try:
        remote_mod = json.loads(out).get("modifiedTime")
        if not remote_mod:
            return None
        remote_ts = dt.datetime.fromisoformat(remote_mod.replace("Z", "+00:00")).timestamp()
        local_ts = workspace_store().schedules_modified_at()
        if remote_ts <= local_ts + 5.0:
            return None
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            rc_d, out_d, _err_d = 1, "", ""
            for attempt in range(2):
                if attempt > 0:
                    refresh_proxy_env_if_needed(force=True)
                    workbench_runtime.clock().sleep(1.5)
                rc_d, out_d, _err_d = run_cmd(
                    [gdrive_bin, "readonly", "download", file_id, "--out", str(tmp_path)],
                    timeout=30,
                )
                if rc_d == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                    break
            if rc_d != 0 or not tmp_path.exists():
                return f"Drive 本地日程拉取失败: {(_err_d or out_d).strip()[:120]}"
            remote_doc = load_json(tmp_path)
            if not isinstance(remote_doc, dict) or not isinstance(remote_doc.get("items"), list):
                raise ValueError("Drive 的本地日程数据格式无效")
            with _DRIVE_DEBOUNCE_LOCK:
                if google_drive_cards._DRIVE_SYNC_PENDING:
                    return None
            with STATE_LOCK:
                local_doc = {"items": workspace_store().read_schedule_items()}
                merged = _merge_schedule_docs(local_doc, remote_doc, remote_ts)
                workspace_store().save_schedule_items(merged["items"])
            _LAST_UPLOADED_HASHES.pop((drive_context(gdrive_bin)[0], SCHEDULES_REMOTE_NAME), None)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        return f"Drive 本地日程比对异常: {str(exc)[:80]}"
    return None


def pull_projects_from_drive_if_newer() -> Optional[str]:
    errors = [
        _pull_projects_file_from_drive_if_newer(),
        _pull_local_schedules_from_drive(),
    ]
    return next((error for error in errors if error), None)
