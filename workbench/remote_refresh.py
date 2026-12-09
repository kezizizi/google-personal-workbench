"""Google 远端刷新与同步通道状态行（无 HTTP 依赖）。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from config import DRIVE_ENABLED, GOOGLE_ENABLED, LOGGER, REMOTE_REFRESH_STATE, TEST_MODE
from google_sync import fetch_google_data, pull_projects_from_drive_if_newer, save_remote_cache_to_disk
from google_oauth import linked as google_oauth_linked
import workbench_runtime


_REMOTE_REFRESH_LOCK = threading.Lock()


_REMOTE_REFRESH_EVENT: Optional[threading.Event] = None


def _execute_remote_refresh_body(include_drive: bool, force: bool) -> List[str]:
    if not GOOGLE_ENABLED:
        return []
    warnings: List[str] = []
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_drive = pool.submit(pull_projects_from_drive_if_newer) if include_drive and DRIVE_ENABLED else None
            f_google = pool.submit(fetch_google_data, force)

            if f_drive is not None:
                try:
                    pull_err = f_drive.result()
                    if pull_err:
                        warnings.append(pull_err)
                except Exception as exc:
                    warnings.append(f"Drive 拉取异常: {str(exc)[:100]}")

            try:
                _, _, g_warnings = f_google.result()
                warnings.extend(g_warnings)
            except Exception as exc:
                warnings.append(f"Google 数据拉取异常: {str(exc)[:100]}")

        save_remote_cache_to_disk()
        REMOTE_REFRESH_STATE["revision"] = int(REMOTE_REFRESH_STATE.get("revision") or 0) + 1
        REMOTE_REFRESH_STATE["last_refresh_at"] = workbench_runtime.clock().time()
        REMOTE_REFRESH_STATE["last_error"] = warnings[0] if warnings else None
        REMOTE_REFRESH_STATE["warnings"] = list(warnings)
        return warnings
    except Exception as exc:
        LOGGER.exception("run_remote_refresh failed")
        err_msg = str(exc)[:120]
        REMOTE_REFRESH_STATE["last_error"] = err_msg
        REMOTE_REFRESH_STATE["warnings"] = [err_msg]
        return [err_msg]
    finally:
        global _REMOTE_REFRESH_EVENT
        REMOTE_REFRESH_STATE["refreshing"] = False
        with _REMOTE_REFRESH_LOCK:
            ev = _REMOTE_REFRESH_EVENT
            _REMOTE_REFRESH_EVENT = None
            if ev is not None:
                ev.set()


def run_remote_refresh(include_drive: bool = True, force: bool = True) -> List[str]:
    global _REMOTE_REFRESH_EVENT
    if TEST_MODE or not GOOGLE_ENABLED:
        return []
    wait_ev: Optional[threading.Event] = None
    with _REMOTE_REFRESH_LOCK:
        if _REMOTE_REFRESH_EVENT is not None:
            wait_ev = _REMOTE_REFRESH_EVENT
        else:
            _REMOTE_REFRESH_EVENT = threading.Event()
            REMOTE_REFRESH_STATE["refreshing"] = True
            REMOTE_REFRESH_STATE["last_error"] = None

    if wait_ev is not None:
        wait_ev.wait(timeout=60.0)
        return list(REMOTE_REFRESH_STATE.get("warnings") or [])

    return _execute_remote_refresh_body(include_drive=include_drive, force=force)


def trigger_remote_refresh_async(include_drive: bool = False) -> bool:
    global _REMOTE_REFRESH_EVENT
    if TEST_MODE or not GOOGLE_ENABLED:
        return False
    with _REMOTE_REFRESH_LOCK:
        if _REMOTE_REFRESH_EVENT is not None:
            return False
        _REMOTE_REFRESH_EVENT = threading.Event()
        REMOTE_REFRESH_STATE["refreshing"] = True
        REMOTE_REFRESH_STATE["last_error"] = None

    try:
        workbench_runtime.spawn("remote-refresh", _execute_remote_refresh_body, include_drive, True)
    except RuntimeError:  # Runtime stopping: release the in-flight marker so nobody waits on it
        with _REMOTE_REFRESH_LOCK:
            ev, _REMOTE_REFRESH_EVENT = _REMOTE_REFRESH_EVENT, None
            REMOTE_REFRESH_STATE["refreshing"] = False
        if ev is not None:
            ev.set()
        return False
    return True


def sync_channel_status(available: bool, state: Dict[str, Any], *, enabled: bool = True) -> Dict[str, Any]:
    if not enabled:
        return {"state": "disabled_by_user", "available": bool(available), "enabled": False,
                "pending": 0, "last_message": "已关闭；本地保存正常"}
    if TEST_MODE or not available:
        return {"state": "disabled", "pending": 0, "last_message": "本地保存"}
    if state.get("state") == "disabled":
        return {"state": "idle", "pending": 0, "last_message": "就绪"}
    return dict(state)


def google_status_row() -> Dict[str, Any]:
    """Truthful Google master-switch state for /api/health.

    A stored OAuth bundle never counts as "available" while the master switch is
    off, so the UI cannot show a connected account for a disabled integration.
    """
    return {"enabled": GOOGLE_ENABLED,
            "available": bool(GOOGLE_ENABLED and google_oauth_linked()),
            "state": "enabled" if GOOGLE_ENABLED else "disabled_by_user"}


def drive_status_row() -> Dict[str, Any]:
    return {"enabled": DRIVE_ENABLED,
            "available": bool(DRIVE_ENABLED and google_oauth_linked()),
            "state": "enabled" if DRIVE_ENABLED else "disabled_by_user"}
