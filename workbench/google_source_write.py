"""Write local card changes back to linked Calendar and Tasks items."""

from __future__ import annotations

import datetime as dt
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
import google_health
from google_card_sync import NOTE_FIELDS, apply_card_source_write, patch_note_fields
from config import (
    CACHE_LOCK,
    effective_time_zone,
    workbench_now,
    uses_google_oauth,
    GTASKS_CLI,
    LOGGER,
    PYTHON_EXE,
    SOURCE_SYNC_LOCK,
    SOURCE_SYNC_STATUS,
    STATE_LOCK,
    SYNC_ERRORS,
    TEST_MODE,
    get_gcalendar_bin,
    google_tasks_available,
    refresh_proxy_env_if_needed,
    run_cmd,
)
from storage import format_structured_notes
from action_graph import card_step_fields
from google_sync_support import _is_retryable_output, workspace_store
import workbench_runtime


def _run_source_cmd_with_retry(cmd: List[str], timeout: int = 25, retries: int = 2) -> Tuple[int, str, str]:
    last_rc, last_out, last_err = 1, "", ""
    for attempt in range(retries + 1):
        rc, out, err = run_cmd(cmd, timeout=timeout)
        if rc == 0:
            return rc, out, err
        last_rc, last_out, last_err = rc, out, err
        if attempt < retries and _is_retryable_output(out, err):
            refresh_proxy_env_if_needed(force=True)
            workbench_runtime.clock().sleep(1.5 * (attempt + 1))
            continue
        break
    return last_rc, last_out, last_err


def _clear_reopen_remote_pending(project_id: str) -> None:
    """Clear the persisted reopen flag once Google accepted the reopen.

    Without this the flag sticks forever and ``completed -> done`` projection
    in ``server.build_overview`` stays permanently suppressed.
    """
    if not project_id:
        return
    try:
        with STATE_LOCK:
            doc = workspace_store().read_projects_doc()
            target = next(
                (p for p in (doc.get("projects") or []) if p.get("id") == project_id),
                None,
            )
            ls = target.get("linked_source") if isinstance(target, dict) else None
            if not isinstance(ls, dict) or not ls.get("reopen_remote_pending"):
                return
            ls["reopen_remote_pending"] = False
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            workspace_store().write_project_state(doc)
    except (OSError, ValueError, KeyError) as exc:
        LOGGER.warning("清除待办恢复标记失败: %s", str(exc)[:120])
        return


def google_source_available(service: str) -> bool:
    """Whether the current switches and schedule mode still allow Google sources."""
    from google_oauth import available
    return available(service)


def sync_source_back_async(project: Dict[str, Any]) -> bool:
    from google_sync import (
        fetch_google_data,
        patch_google_cache_item_update,
        patch_google_cache_task_complete,
        save_remote_cache_to_disk,
    )

    if TEST_MODE:
        return False
    ls = project.get("linked_source")
    if not isinstance(ls, dict) or ls.get("local"):
        return False
    kind = ls.get("kind")
    item_id = ls.get("item_id")
    container_id = ls.get("container_id")
    if not kind or not item_id or not container_id:
        return False
    if not google_source_available("task" if kind == "task" else "calendar"):
        return False
    if kind == "task" and not google_tasks_available():
        return False
    if kind == "event" and not get_gcalendar_bin():
        return False
    if "pending_fields" in ls:
        if not ls["pending_fields"] or not uses_google_oauth():
            return False
        return _queue_card_source_write(project["id"])

    title = (project.get("name") or "").strip()
    notes_text = format_structured_notes(
        project.get("background", ""),
        project.get("goal", ""),
        project.get("completed") or [],
        card_step_fields(project)["blockers"],
    )
    complete_remote = bool(ls.get("complete_remote_pending"))

    with CACHE_LOCK:
        SOURCE_SYNC_STATUS["pending"] = int(SOURCE_SYNC_STATUS.get("pending") or 0) + 1
        SOURCE_SYNC_STATUS["state"] = "syncing"
        SOURCE_SYNC_STATUS["last_message"] = f"正在同步「{title or item_id}」至 Google..."
        SOURCE_SYNC_STATUS["last_error"] = None

    def _worker() -> None:
        sync_err: Optional[str] = None
        try:
            with SOURCE_SYNC_LOCK:
                if kind == "event":
                    gcal_bin = get_gcalendar_bin()
                    if gcal_bin:
                        if not uses_google_oauth():
                            events, _, warnings = fetch_google_data(force=True)
                            remote = next((event for event in events if event.get("id") == item_id
                                           and event.get("cal_id") == container_id), None)
                            if warnings or not remote or remote.get("shared_notes"):
                                sync_err = "Google 活动备注需要核对可见性，请使用 OAuth 确认后写入"
                                return
                        cmd = [gcal_bin, "mutate", "update", item_id, "--cal", container_id, "--description", notes_text]
                        if title:
                            cmd.extend(["--summary", title])
                        if ls.get("sync_location_pending"):
                            cmd.extend(["--location", str(ls.get("location") or "")])
                        if ls.get("sync_time_pending"):
                            s_val = str(ls.get("due_at") or "").strip()
                            e_val = str(ls.get("end_at") or "").strip()
                            if s_val:
                                cmd.extend(["--start", s_val])
                            if e_val:
                                cmd.extend(["--end", e_val])
                            if s_val and len(s_val) == 10:
                                cmd.append("--all-day")
                            elif uses_google_oauth() and (zone := getattr(effective_time_zone(), "key", None)):
                                cmd.extend(["--time-zone", zone])
                        rc, out, err = _run_source_cmd_with_retry(cmd, timeout=25, retries=2)
                        if rc != 0:
                            sync_err = f"日历回写失败 · {title}"
                        else:
                            patch_google_cache_item_update(
                                "event",
                                item_id,
                                title=title or None,
                                notes=notes_text,
                                start_at=str(ls.get("due_at") or "") if ls.get("sync_time_pending") else None,
                                end_at=str(ls.get("end_at") or "") if ls.get("sync_time_pending") else None,
                                location=str(ls.get("location") or "") if ls.get("sync_location_pending") else None,
                            )
                elif kind == "task" and google_tasks_available():
                    cmd = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container_id, "--task-id", item_id, "--notes", notes_text]
                    if title:
                        cmd.extend(["--title", title])
                    if ls.get("sync_due_pending"):
                        cmd.extend(["--due", str(ls.get("due_at") or "").strip()[:10]])
                    rc, out, err = _run_source_cmd_with_retry(cmd, timeout=25, retries=2)
                    if rc != 0:
                        sync_err = f"待办回写失败 · {title}"
                    else:
                        patch_google_cache_item_update(
                            "task",
                            item_id,
                            title=title or None,
                            notes=notes_text,
                            due_at=str(ls.get("due_at") or "") if ls.get("sync_due_pending") else None,
                        )
                    if complete_remote:
                        rc2, out2, err2 = _run_source_cmd_with_retry(
                            [PYTHON_EXE, str(GTASKS_CLI), "complete", "--list", container_id, "--task-id", item_id],
                            timeout=25,
                            retries=2,
                        )
                        if rc2 != 0:
                            sync_err = f"待办完成状态同步失败 · {title}"
                        else:
                            patch_google_cache_task_complete(item_id)
                    elif ls.get("reopen_remote_pending"):
                        if not uses_google_oauth():
                            LOGGER.warning("当前 Google Tasks CLI 不支持重新打开已完成任务，跳过：%s", title or item_id)
                        else:
                            rc3, out3, err3 = _run_source_cmd_with_retry(
                                [PYTHON_EXE, str(GTASKS_CLI), "reopen", "--list", container_id,
                                 "--task-id", item_id],
                                timeout=25,
                                retries=2,
                            )
                            if rc3 != 0:
                                sync_err = f"待办恢复为未完成失败 · {title}"
                            else:
                                patch_google_cache_item_update("task", item_id, status="needsAction")
                                _clear_reopen_remote_pending(str(project.get("id") or ""))
        finally:
            with CACHE_LOCK:
                remaining = max(0, int(SOURCE_SYNC_STATUS.get("pending") or 1) - 1)
                SOURCE_SYNC_STATUS["pending"] = remaining
                if sync_err:
                    LOGGER.error(sync_err)
                    SYNC_ERRORS[f"source_{item_id}"] = sync_err
                    SOURCE_SYNC_STATUS["last_error"] = sync_err
                    SOURCE_SYNC_STATUS["last_message"] = sync_err
                    SOURCE_SYNC_STATUS["state"] = "error" if remaining == 0 else "syncing"
                else:
                    SYNC_ERRORS.pop(f"source_{item_id}", None)
                    if remaining == 0:
                        SOURCE_SYNC_STATUS["state"] = "synced"
                        SOURCE_SYNC_STATUS["last_sync_at"] = workbench_runtime.clock().now().strftime("%H:%M:%S")
                        SOURCE_SYNC_STATUS["last_message"] = f"已同步「{title or item_id}」至 Google"
                        SOURCE_SYNC_STATUS["last_error"] = None
            if not sync_err:
                save_remote_cache_to_disk()

    workbench_runtime.spawn("google-source-write", _worker)
    return True


_QUEUED_CARD_WRITES: set[str] = set()


def _queue_card_source_write(card_id: str) -> bool:
    from google_sync import patch_google_cache_item_update, save_remote_cache_to_disk

    with CACHE_LOCK:
        if card_id in _QUEUED_CARD_WRITES:
            return True
        _QUEUED_CARD_WRITES.add(card_id)

    def worker():
        try:
            with SOURCE_SYNC_LOCK:
                with STATE_LOCK:
                    doc = workspace_store().read_projects_doc()
                    card = next((card for card in doc.get("projects", []) if card.get("id") == card_id), None)
                    source = (card or {}).get("linked_source") or {}
                    pending = source.get("pending_fields") or {}
                    if not pending:
                        return
                try:
                    remote, acknowledged, conflicts = apply_card_source_write(source)
                except (OSError, ValueError, KeyError) as exc:
                    remote, acknowledged, conflicts = None, [], {}
                    failure = google_health.classify_error("tasks" if source["kind"] == "task" else "calendar", str(exc))["label"]
                else:
                    failure = ""
                with STATE_LOCK:
                    doc = workspace_store().read_projects_doc()
                    card = next((card for card in doc.get("projects", []) if card.get("id") == card_id), None)
                    current = (card or {}).get("linked_source") or {}
                    if not all(current.get(k) == source.get(k) for k in ("kind", "item_id", "container_id")):
                        return
                    outstanding = current.get("pending_fields") or {}
                    for field in acknowledged:
                        if outstanding.get(field) == pending[field]:
                            outstanding.pop(field)
                        elif field in outstanding:
                            outstanding[field]["base"] = pending[field]["value"]
                    current["pending_fields"] = outstanding
                    current["write_conflicts"] = {field: conflict for field, conflict in conflicts.items()
                                                  if outstanding.get(field) == pending.get(field)}
                    current["write_error"] = failure
                    if remote is not None:
                        task = current["kind"] == "task"
                        notes = remote.get("notes" if task else "description") or ""
                        if any(field in NOTE_FIELDS for field in acknowledged):
                            current["last_remote_notes"] = patch_note_fields(
                                current.get("last_remote_notes") or "",
                                {field: pending[field]["value"] for field in acknowledged
                                 if field in NOTE_FIELDS})
                        if task and "status" in acknowledged:
                            current["remote_completed"] = remote.get("status") == "completed"
                            current["reopen_remote_pending"] = False
                    workspace_store().write_project_state(doc)
                if remote is not None:
                    task = source["kind"] == "task"
                    def event_date(field):
                        date = remote.get(field) or {}
                        return date.get("dateTime") or date.get("date")

                    patch_google_cache_item_update(
                        source["kind"], source["item_id"], container_id=source["container_id"],
                        title=remote.get("title" if task else "summary"), notes=notes,
                        due_at=(remote.get("due") or "")[:10] if task else None,
                        start_at=event_date("start") if not task else None,
                        end_at=event_date("end") if not task else None,
                        location=remote.get("location", "") if not task else None,
                        status=remote.get("status"),
                    )
                    save_remote_cache_to_disk()
        except (OSError, ValueError, KeyError):
            LOGGER.exception("Could not persist Google write outcome for Action Card %s", card_id)
        finally:
            with CACHE_LOCK:
                _QUEUED_CARD_WRITES.discard(card_id)

    workbench_runtime.spawn("google-card-write", worker)
    return True


def retry_pending_card_sources():
    with STATE_LOCK:
        cards = workspace_store().read_projects_doc().get("projects", [])
    for card in cards:
        source = card.get("linked_source") or {}
        pending = source.get("pending_fields") or {}
        conflicts = source.get("write_conflicts") or {}
        if pending.keys() - conflicts.keys():
            sync_source_back_async(card)
