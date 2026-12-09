"""v2 首次启动的 Google 切换：旧绑定捕获、遗留同步字段清理、一次性只读导入（ADR 0021，#51）。

顺序固定：
1. 旧 JSON 迁入 SQLite（`store_migration`）。
2. 同一个事务里先从迁移后的记录捕获旧 Google 绑定，写进数据库 meta（`google_cutover`），
   再清除 Google 同步遗留、已无任何代码读取的字段。绑定先落库再清理，所以导入随后异步重试
   多少次、中间重启多少次，去重依据都不会丢。`linked_source` 的身份与本地关联保留。
3. 启动完成后在后台只读导入一次（`start_pending_import`）。没有授权、导入失败都只记录，
   绝不阻止启动；已经自动导入过（`state` 不再是 `pending`）就不再自动导入，设置页仍可手动
   重试。

`state`：`pending` 待自动导入；`imported` 已导入且无错误；`failed` 已尝试但有错误或异常；
`skipped` 没有已保存的授权；`not_applicable` 全新安装，没有旧数据可导入。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Set, Tuple

from store_db import Database

LOGGER = logging.getLogger("workbench.google_cutover")

META_KEY = "google_cutover"
CARD_KEYS = ("drive_conflicts", "attachment_bindings")
SOURCE_KEYS = ("pending_fields", "write_conflicts", "write_error", "last_synced_at", "remote_completed",
               "reopen_remote_pending", "calendar_event_deleted", "source_deleted", "attachment_bindings")
SCHEDULE_KEYS = ("remote_primary", "pending_push", "remote_conflict", "google_write", "google_retryable")
BOARD_KEYS = ("deleted_projects",)


class _DatabaseView:
    """让 `legacy_google_bindings` 直接读迁移后的记录。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def read_schedule_items(self):
        return self._database.load_schedules()

    def list_card_contexts(self):
        return self._database.load_cards()


def _strip(record: Dict[str, Any], keys) -> bool:
    found = [key for key in keys if key in record]
    for key in found:
        del record[key]
    return bool(found)


def _clean_documents(database: Database) -> None:
    cards = database.load_cards()
    changed = False
    for card in cards:
        changed |= _strip(card, CARD_KEYS)
        if isinstance(card.get("linked_source"), dict):
            changed |= _strip(card["linked_source"], SOURCE_KEYS)
    schedules = database.load_schedules()
    schedule_changed = any([_strip(row, SCHEDULE_KEYS) for row in schedules])
    board = database.board_meta()
    board_changed = _strip(board, BOARD_KEYS)
    # 不递增 revision、不写动态：这是一次性的内部清理，用户看不到任何变化。
    if changed or board_changed:
        database.save_documents(projects={**board, "projects": cards}, assign_revisions=False)
    if schedule_changed:
        database.save_documents(schedules=schedules, assign_revisions=False)


def prepare(database: Database, moment) -> None:
    """启动时调用，幂等：第一次执行捕获绑定并清理，之后什么都不做。"""
    if database.meta(META_KEY) is not None:
        return
    with database.transaction():
        if database.meta("legacy_migration"):
            from google_import import legacy_google_bindings  # 延迟导入：它依赖 store，而 store 依赖本模块

            bindings = sorted(legacy_google_bindings(_DatabaseView(database)))
            state = {"state": "pending", "bindings": [list(row) for row in bindings]}
        else:
            state = {"state": "not_applicable", "bindings": []}
        _clean_documents(database)
        state["prepared_at"] = moment.isoformat(timespec="seconds")
        database.set_meta(META_KEY, state)


def state_of(store) -> Dict[str, Any]:
    return dict(store.google_cutover() or {})


def bindings_of(store) -> Set[Tuple[str, str, str]]:
    return {tuple(row) for row in state_of(store).get("bindings", [])}


def _has_authorization() -> bool:
    import google_import
    import google_oauth

    if google_import.TEST_MODE:
        return False
    bundle = google_oauth.saved_bundle()
    return bool(bundle) and all(bundle.get(key) for key in ("client_id", "client_secret", "refresh_token"))


def run_pending_import(store, data_dir, progress: Optional[Callable[[Dict[str, Any]], None]] = None):
    """同步执行一次自动导入；绝不抛异常。返回导入报告，没有执行时返回 None。"""
    try:
        state = state_of(store)
        if state.get("state") != "pending":
            return None
        now = store.clock().isoformat(timespec="seconds")
        if not _has_authorization():
            LOGGER.info("没有已保存的 Google 授权，跳过一次性导入；设置页可稍后手动导入")
            store.set_google_cutover({**state, "state": "skipped", "reason": "no_authorization", "attempted_at": now})
            return None
        import google_import

        try:
            report = google_import.run_saved_google_import(store, data_dir, progress,
                                                           legacy_bindings=bindings_of(store))
            outcome = {"state": "failed" if report["errors"] else "imported", "entries": report["entries"],
                       "errors": len(report["errors"])}
        except Exception as exc:  # noqa: BLE001 - 导入失败不得影响启动
            LOGGER.warning("Google 一次性导入失败（%s）；设置页可重试", type(exc).__name__)
            report, outcome = None, {"state": "failed", "errors": 1, "reason": type(exc).__name__}
        store.set_google_cutover({**state, **outcome, "attempted_at": now})
        return report
    except Exception:  # noqa: BLE001
        LOGGER.exception("Google 一次性导入的状态记录失败；已忽略，启动继续")
        return None


def start_pending_import(store, data_dir):
    """在后台线程里执行；没有待导入时不起线程。"""
    import workbench_runtime

    try:
        if state_of(store).get("state") != "pending":
            return None
    except Exception:  # noqa: BLE001
        return None
    return workbench_runtime.spawn("google-import", run_pending_import, store, data_dir)
