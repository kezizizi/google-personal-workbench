"""概览、同步状态与手动同步的 HTTP 处理。"""

from __future__ import annotations

import re
import urllib.parse
from contextlib import nullcontext
from typing import Any, Dict, List

from config import (
    CACHE_LOCK,
    DRIVE_ENABLED,
    DRIVE_SYNC_STATUS,
    GOOGLE_ENABLED,
    LOGGER,
    REMOTE_REFRESH_STATE,
    SOURCE_SYNC_STATUS,
    SYNC_ERRORS,
    TEST_MODE,
    get_gcalendar_bin,
    get_gdrive_bin,
    google_sync_config_error,
    google_tasks_available,
    uses_google_oauth,
)
from google_sync import (
    get_cached_google_data,
    pull_projects_from_drive_if_newer,
    push_card_state_to_drive,
    run_drive_card_sync,
)
from google_oauth import linked as google_oauth_linked
from local_schedules import SCHEDULE_CREATE_LOCK
from manual_sync import (
    MANUAL_SYNC_DIRECTIONS,
    MANUAL_SYNC_LOCK,
    MANUAL_SYNC_RECEIPT_LIMIT,
    _active_local_schedules,
    _remote_schedule_items,
    build_manual_sync_receipt,
    build_manual_sync_snapshot,
    load_manual_sync_receipts,
    manual_sync_key,
    merge_pulled_schedules,
    push_local_schedule_row,
    recent_manual_sync_receipts,
    save_manual_sync_receipt,
)
from overview import build_overview
from remote_refresh import run_remote_refresh, sync_channel_status


class SyncRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_overview(self) -> None:
        try:
            self.send_json(200, build_overview(local_only=True))
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during /api/overview")
        except Exception:
            LOGGER.exception("build_overview failed")
            self.send_json(500, {"error": "暂时无法读取工作台数据"})

    def handle_overview_reconcile(self, body: Dict[str, Any]) -> None:
        overview = build_overview(force_refresh=body.get("refresh") is True, local_only=True,
                                  persist_reconciliation=True)
        self.send_json(200, {"ok": True, **overview})

    def handle_sync_status(self) -> None:
        if TEST_MODE:
            self.send_json(200, {
                "ok": True,
                "remote_refreshing": False,
                "revision": 0,
                "google_synced_at": 0.0,
                "drive_sync": {"state": "disabled", "last_message": "隔离测试，Google 同步已关闭"},
                "source_sync": {"pending": 0, "state": "disabled", "last_message": "隔离测试"},
                "warnings": [],
            })
            return
        _, _, g_warnings, google_ts = get_cached_google_data()
        warnings: List[str] = list(g_warnings)
        if google_sync_config_error() and google_sync_config_error() not in warnings:
            warnings.append(google_sync_config_error())
        with CACHE_LOCK:
            for msg in SYNC_ERRORS.values():
                if msg and msg not in warnings:
                    warnings.append(msg)
        self.send_json(200, {
            "ok": True,
            "remote_refreshing": bool(REMOTE_REFRESH_STATE.get("refreshing")),
            "revision": int(REMOTE_REFRESH_STATE.get("revision") or 0),
            "google_synced_at": google_ts,
            "drive_sync": sync_channel_status(bool(get_gdrive_bin() or google_oauth_linked()),
                                                DRIVE_SYNC_STATUS, enabled=DRIVE_ENABLED),
            "source_sync": sync_channel_status(bool(get_gcalendar_bin() or google_tasks_available()
                                                    or google_oauth_linked()),
                                                SOURCE_SYNC_STATUS, enabled=GOOGLE_ENABLED),
            "warnings": warnings,
        })

    def handle_manual_sync_receipts(self, parsed) -> None:
        limits = urllib.parse.parse_qs(parsed.query, keep_blank_values=True).get("limit", ["10"])
        try:
            if len(limits) != 1 or not limits[0].isdecimal():
                raise ValueError
            limit = int(limits[0])
        except ValueError:
            self.send_json(400, {"error": "limit 必须是正整数。"})
            return
        self.send_json(200, {"ok": True, "limit": MANUAL_SYNC_RECEIPT_LIMIT,
                             "receipts": recent_manual_sync_receipts(limit)})

    def handle_manual_sync_preview(self, body: Dict[str, Any]) -> None:
        direction = str(body.get("direction") or "push").strip()
        if direction not in MANUAL_SYNC_DIRECTIONS:
            self.send_json(400, {"error": "direction 必须是 push、pull 或 cards。"})
            return
        if not GOOGLE_ENABLED:
            self.send_json(409, {"error": "Google 未启用，请先在设置中开启。"})
            return
        payload, error = build_manual_sync_snapshot(direction)
        if error:
            self.send_json(409 if error.get("code") == "drive_disabled" else 503, error)
            return
        self.send_json(200, {"ok": True, **payload, "idempotency_key": manual_sync_key(payload),
                             "drive_enabled": DRIVE_ENABLED,
                             "conflict_policy": "优先保留删除记录，同一条目以较新的修改为准，无法判定时保留双方并等待选择。"})

    def handle_manual_sync_confirm(self, body: Dict[str, Any]) -> None:
        direction = str(body.get("direction") or "push").strip()
        key = str(body.get("idempotency_key") or "").strip()
        if body.get("confirmed") is not True or not re.fullmatch(r"[a-f0-9]{64}", key):
            self.send_json(400, {"error": "需要先预览，再以 confirmed=true 与 idempotency_key 显式确认。"})
            return
        if direction not in MANUAL_SYNC_DIRECTIONS:
            self.send_json(400, {"error": "direction 必须是 push、pull 或 cards。"})
            return
        if not GOOGLE_ENABLED:
            self.send_json(409, {"error": "Google 未启用，无法执行手动同步。"})
            return
        if direction in {"cards", "cards_pull"} and not DRIVE_ENABLED:
            self.send_json(409, {"error": "Drive 已关闭，无法推送卡片状态。"})
            return
        with MANUAL_SYNC_LOCK, (SCHEDULE_CREATE_LOCK if direction == "push" else nullcontext()):
            self._confirm_manual_sync(direction, key)

    def _confirm_manual_sync(self, direction: str, key: str) -> None:
        receipts = load_manual_sync_receipts()
        if key in receipts:
            self.send_json(200, {"ok": True, "idempotent": True, "receipt": receipts[key]})
            return
        local = _active_local_schedules() if direction in {"push", "pull"} else None
        remote_data = _remote_schedule_items() if direction == "pull" else None
        payload, error = build_manual_sync_snapshot(direction, local, remote_data)
        if error:
            self.send_json(409 if error.get("code") == "drive_disabled" else 503, error)
            return
        if manual_sync_key(payload) != key:
            self.send_json(409, {"error": "预览后日程或卡片已变化，请重新预览。"})
            return
        warnings: List[str] = []
        if direction == "push":
            targets = {row["id"]: row["target"] for row in payload["local"]}
            conflict_errors = {"remote_unknown": "Google 写入结果待核对，请先检查目标日历或任务清单",
                               "direct_write": "请通过原日程的 Google 同步入口处理此记录"}
            conflicts = {row["id"]: conflict_errors.get(row["resolution"], "远端条目已变化，请先处理冲突")
                         for row in payload["conflict_detail"]}
            outcomes = [
                push_local_schedule_row(dict(row), key, targets[row["id"]])
                if row["id"] in targets else
                {"id": row["id"], "name": row.get("name"), "state": "conflict",
                 "error": conflicts[row["id"]]}
                for row in local if not row.get("remote_primary") or row.get("pending_push")
            ]
        elif direction == "pull":
            outcomes = merge_pulled_schedules(remote_data[0], key)
            warnings = run_remote_refresh(include_drive=False, force=True)
        elif direction == "cards_pull":
            if uses_google_oauth():
                outcomes = [{"id": "workbench-drive", "name": "Google Drive", **run_drive_card_sync(upload=False)}]
            else:
                error = pull_projects_from_drive_if_newer()
                outcomes = [{"id": "workbench-drive", "name": "Google Drive",
                             "state": "failed" if error else "checked", "error": error or ""}]
        else:
            result = run_drive_card_sync() if uses_google_oauth() else None
            outcomes = ([{"id": "workbench-drive", "name": "Google Drive", **result}]
                        if result and result["state"] != "skipped" else push_card_state_to_drive())
            if result and result["state"] == "synced":
                outcomes.extend(push_card_state_to_drive(skip_card_json=True))
        receipt = build_manual_sync_receipt(direction, outcomes, list(dict.fromkeys(warnings)))
        save_manual_sync_receipt(key, receipt)
        self.send_json(200, {"ok": True, "receipt": receipt})
