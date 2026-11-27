"""
Google 日历 / Google Tasks / Google Drive 双向同步与缓存聚合服务。
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    CACHE_LOCK,
    CALENDARS,
    DISPATCH_LOGS_DIR,
    DRIVE_IDS,
    DRIVE_SYNC_LOCK,
    DRIVE_SYNC_STATUS,
    GOOGLE_CACHE,
    GTASKS_CLI,
    LIST_COLORS,
    LOGGER,
    PROJECTS_JSON,
    PROJECTS_MD,
    PYTHON_EXE,
    SOURCE_SYNC_LOCK,
    STATE_LOCK,
    SYNC_ERRORS,
    TEST_MODE,
    get_gcalendar_bin,
    get_gdrive_bin,
    run_cmd,
)
from storage import (
    atomic_write_json,
    format_structured_notes,
    load_json,
    merge_projects_docs,
    render_projects_markdown,
)


_DRIVE_DEBOUNCE_LOCK = threading.Lock()
_DRIVE_SYNC_PENDING = False
_DRIVE_SYNC_GEN = 0


def _update_drive_file_with_retry(gdrive_bin: str, file_id: str, local_path: Path, retries: int = 2) -> Tuple[int, str, str]:
    last_rc, last_out, last_err = 1, "", ""
    for attempt in range(retries + 1):
        rc, out, err = run_cmd([gdrive_bin, "mutate", "update", file_id, str(local_path)], timeout=60)
        if rc == 0:
            return rc, out, err
        last_rc, last_out, last_err = rc, out, err
        combined = f"{err} {out}".lower()
        retryable = any(k in combined for k in ("quota", "403", "429", "500", "502", "503", "timeout", "tls", "eof", "connection"))
        if attempt < retries and retryable:
            time.sleep(3 * (attempt + 1))
            continue
        break
    return last_rc, last_out, last_err


def sync_projects_to_drive_async(debounce_sec: float = 1.5) -> None:
    global _DRIVE_SYNC_PENDING, _DRIVE_SYNC_GEN
    if TEST_MODE:
        return
    with _DRIVE_DEBOUNCE_LOCK:
        _DRIVE_SYNC_GEN += 1
        my_gen = _DRIVE_SYNC_GEN
        if _DRIVE_SYNC_PENDING:
            return
        _DRIVE_SYNC_PENDING = True

    def _worker() -> None:
        global _DRIVE_SYNC_PENDING
        try:
            while True:
                time.sleep(debounce_sec)
                with _DRIVE_DEBOUNCE_LOCK:
                    cur_gen = _DRIVE_SYNC_GEN
                with DRIVE_SYNC_LOCK:
                    gdrive_bin = get_gdrive_bin()
                    if not gdrive_bin:
                        DRIVE_SYNC_STATUS.update({
                            "state": "error",
                            "last_message": "未找到 gdrive CLI",
                        })
                        return
                    DRIVE_SYNC_STATUS.update({"state": "syncing", "last_message": "正在同步到 Google Drive..."})
                    rc1, out1, err1 = _update_drive_file_with_retry(gdrive_bin, DRIVE_IDS["ACTIVE_PROJECTS.json"], PROJECTS_JSON)
                    rc2, out2, err2 = _update_drive_file_with_retry(gdrive_bin, DRIVE_IDS["ACTIVE_PROJECTS.md"], PROJECTS_MD)
                    if rc1 == 0 and rc2 == 0:
                        DRIVE_SYNC_STATUS.update({
                            "state": "synced",
                            "last_sync_at": dt.datetime.now().strftime("%H:%M:%S"),
                            "last_message": "已原位同步至 Drive",
                        })
                        with CACHE_LOCK:
                            SYNC_ERRORS.pop("drive", None)
                    else:
                        err_parts = []
                        if rc1 != 0:
                            err_parts.append(f"JSON: {(err1 or out1).strip()[:90]}")
                        if rc2 != 0:
                            err_parts.append(f"MD: {(err2 or out2).strip()[:90]}")
                        msg = f"Drive 同步失败: {' | '.join(err_parts)}"
                        DRIVE_SYNC_STATUS.update({
                            "state": "error",
                            "last_message": msg,
                        })
                        LOGGER.error(msg)
                        with CACHE_LOCK:
                            SYNC_ERRORS["drive"] = msg
                with _DRIVE_DEBOUNCE_LOCK:
                    if _DRIVE_SYNC_GEN == cur_gen:
                        _DRIVE_SYNC_PENDING = False
                        break
        except Exception:
            with _DRIVE_DEBOUNCE_LOCK:
                _DRIVE_SYNC_PENDING = False
            raise

    threading.Thread(target=_worker, daemon=True).start()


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
                rc, out, _ = run_cmd([gdrive_bin, "readonly", "ls", DRIVE_IDS["workbench_root"], "--json"], timeout=20)
                if rc == 0 and out.strip():
                    try:
                        rows = json.loads(out)
                        items = rows.get("files", rows) if isinstance(rows, dict) else rows
                        for item in items or []:
                            if isinstance(item, dict) and item.get("name") == "05_dispatch_logs":
                                folder_id = str(item.get("id") or "")
                                break
                    except Exception:
                        pass
                if not folder_id:
                    rc_m, out_m, err_m = run_cmd(
                        [gdrive_bin, "mutate", "mkdir", "05_dispatch_logs", "--parent", DRIVE_IDS["workbench_root"], "--json"],
                        timeout=20,
                    )
                    if rc_m == 0 and out_m.strip():
                        try:
                            folder_id = str((json.loads(out_m) or {}).get("id") or "")
                        except Exception:
                            pass
                    else:
                        LOGGER.warning("Failed to create 05_dispatch_logs on Drive: %s", (err_m or out_m)[:120])
                if not folder_id:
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

    threading.Thread(target=_worker, daemon=True).start()


def pull_projects_from_drive_if_newer() -> Optional[str]:
    if TEST_MODE:
        return None
    gdrive_bin = get_gdrive_bin()
    if not gdrive_bin or not PROJECTS_JSON.exists():
        return None
    rc, out, err_i = run_cmd([gdrive_bin, "readonly", "info", DRIVE_IDS["ACTIVE_PROJECTS.json"], "--json"], timeout=15)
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
        local_ts = PROJECTS_JSON.stat().st_mtime
        if remote_ts <= local_ts + 5.0:
            return None
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            rc_d, out_d, err_d = run_cmd(
                [gdrive_bin, "readonly", "download", DRIVE_IDS["ACTIVE_PROJECTS.json"], "--out", str(tmp_path)],
                timeout=30,
            )
            if rc_d != 0 or not tmp_path.exists():
                msg = f"Drive 拉取失败: {(err_d or out_d or '下载文件不存在').strip()[:120]}"
                LOGGER.warning(msg)
                DRIVE_SYNC_STATUS.update({"state": "error", "last_message": msg})
                return msg
            remote_doc = load_json(tmp_path)
            with STATE_LOCK:
                local_doc = load_json(PROJECTS_JSON)
                merged_doc = merge_projects_docs(local_doc, remote_doc, remote_ts, local_ts)
                atomic_write_json(PROJECTS_JSON, merged_doc)
                PROJECTS_MD.write_text(render_projects_markdown(merged_doc), encoding="utf-8")
            DRIVE_SYNC_STATUS.update({
                "state": "synced",
                "last_sync_at": dt.datetime.now().strftime("%H:%M:%S"),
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


def sync_source_back_async(project: Dict[str, Any]) -> None:
    if TEST_MODE:
        return
    ls = project.get("linked_source")
    if not isinstance(ls, dict):
        return
    kind = ls.get("kind")
    item_id = ls.get("item_id")
    container_id = ls.get("container_id")
    if not kind or not item_id or not container_id:
        return

    title = (project.get("name") or "").strip()
    effective_path = (project.get("workspace_dir") or project.get("local_file_path") or "").strip()
    notes_text = format_structured_notes(
        project.get("background", ""),
        project.get("goal", ""),
        project.get("completed") or [],
        project.get("blockers") or [],
        local_file_path=effective_path,
        always_include_local_path=bool(effective_path or "local_file_path" in project or "workspace_dir" in project),
    )
    complete_remote = bool(ls.get("complete_remote_pending"))

    def _worker() -> None:
        with SOURCE_SYNC_LOCK:
            sync_err: Optional[str] = None
            if kind == "event":
                gcal_bin = get_gcalendar_bin()
                if gcal_bin:
                    cmd = [gcal_bin, "mutate", "update", item_id, "--cal", container_id, "--description", notes_text]
                    if title:
                        cmd.extend(["--summary", title])
                    if ls.get("sync_time_pending"):
                        s_val = str(ls.get("due_at") or "").strip()
                        e_val = str(ls.get("end_at") or "").strip()
                        if s_val:
                            cmd.extend(["--start", s_val])
                        if e_val:
                            cmd.extend(["--end", e_val])
                        if s_val and len(s_val) == 10:
                            cmd.append("--all-day")
                    rc, out, err = run_cmd(cmd, timeout=25)
                    if rc != 0:
                        sync_err = f"日历回写失败（{title}）：{(err or out).strip()[:100]}"
            elif kind == "task" and GTASKS_CLI.exists():
                cmd = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container_id, "--task-id", item_id, "--notes", notes_text]
                if title:
                    cmd.extend(["--title", title])
                if ls.get("sync_due_pending"):
                    cmd.extend(["--due", str(ls.get("due_at") or "").strip()[:10]])
                rc, out, err = run_cmd(cmd, timeout=25)
                if rc != 0:
                    sync_err = f"Google Tasks 回写失败（{title}）：{(err or out).strip()[:100]}"
                if complete_remote:
                    rc2, out2, err2 = run_cmd(
                        [PYTHON_EXE, str(GTASKS_CLI), "complete", "--list", container_id, "--task-id", item_id],
                        timeout=25,
                    )
                    if rc2 != 0:
                        sync_err = f"Google Tasks 完成标记同步失败（{title}）：{(err2 or out2).strip()[:100]}"
            with CACHE_LOCK:
                GOOGLE_CACHE["fetched_at"] = 0.0
                if sync_err:
                    LOGGER.error(sync_err)
                    SYNC_ERRORS[f"source_{item_id}"] = sync_err
                else:
                    SYNC_ERRORS.pop(f"source_{item_id}", None)

    threading.Thread(target=_worker, daemon=True).start()


def fetch_google_data(force: bool = False) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str]]:
    if TEST_MODE:
        return [], {"items": [], "lists": []}, []
    now = time.time()
    with CACHE_LOCK:
        prev_events = list(GOOGLE_CACHE["calendar_events"])
        prev_tasks = dict(GOOGLE_CACHE["tasks_data"])
        if not force and (now - GOOGLE_CACHE["fetched_at"]) < 60.0:
            return prev_events, prev_tasks, list(GOOGLE_CACHE["warnings"])

    warnings: List[str] = []
    events: List[Dict[str, Any]] = []
    gcal_bin = get_gcalendar_bin()

    today = dt.date.today()
    start_rfc = f"{today.isoformat()}T00:00:00+08:00"
    end_rfc = f"{(today + dt.timedelta(days=14)).isoformat()}T23:59:59+08:00"

    def _fetch_one_cal(cal: Dict[str, str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        if not gcal_bin:
            return [], None
        last_err = ""
        for attempt in range(3):
            rc, out, err = run_cmd(
                [
                    gcal_bin,
                    "readonly",
                    "events",
                    "--cal",
                    cal["id"],
                    "--start",
                    start_rfc,
                    "--end",
                    end_rfc,
                    "--max",
                    "50",
                    "--json",
                ],
                timeout=25,
            )
            if rc == 0:
                try:
                    rows = json.loads(out or "[]")
                except json.JSONDecodeError:
                    rows = []
                parsed_rows: List[Dict[str, Any]] = []
                for e in rows:
                    s_obj = e.get("start") or {}
                    e_obj = e.get("end") or {}
                    raw_start = s_obj.get("dateTime") or s_obj.get("date") or ""
                    raw_end = e_obj.get("dateTime") or e_obj.get("date") or ""
                    is_all_day = "date" in s_obj and "dateTime" not in s_obj
                    date_key = raw_start[:10]
                    local_time_label = "全天"
                    sort_ts = f"{date_key}T00:00:00+08:00"
                    if not is_all_day and raw_start:
                        try:
                            parsed = dt.datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
                            local_dt = parsed.astimezone(dt.timezone(dt.timedelta(hours=8)))
                            date_key = local_dt.strftime("%Y-%m-%d")
                            local_time_label = local_dt.strftime("%H:%M")
                            sort_ts = local_dt.isoformat()
                        except Exception:
                            pass
                    parsed_rows.append({
                        "kind": "event",
                        "id": e.get("id"),
                        "cal_id": cal["id"],
                        "cal_name": cal["name"],
                        "color": cal["color"],
                        "summary": e.get("summary") or "(无标题)",
                        "date": date_key,
                        "time_label": local_time_label,
                        "sort_ts": sort_ts,
                        "raw_start": raw_start,
                        "raw_end": raw_end,
                        "location": e.get("location") or "",
                        "description": e.get("description") or "",
                        "htmlLink": e.get("htmlLink") or "",
                    })
                return parsed_rows, None
            last_err = (err or out).strip()[:80]
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))

        cached_for_cal = [e for e in prev_events if e.get("cal_id") == cal["id"]]
        suffix = "（已沿用缓存）" if cached_for_cal else ""
        return cached_for_cal, f"日历 {cal['name']} 读取失败{suffix}: {last_err}"

    def _fetch_tasks() -> Tuple[Dict[str, Any], Optional[str]]:
        if not GTASKS_CLI.exists():
            return {"counts": {}, "items": []}, None
        last_err = ""
        for attempt in range(2):
            rc, out, err = run_cmd([PYTHON_EXE, str(GTASKS_CLI), "upcoming", "--days", "14", "--include-no-due", "--json"], timeout=35)
            if rc == 0 and out.strip():
                try:
                    raw_t = json.loads(out)
                    flat_items: List[Dict[str, Any]] = []
                    for raw_bucket in ["overdue", "today", "next_48h", "within_14d", "within_7d", "no_due"]:
                        for t in raw_t.get("buckets", {}).get(raw_bucket, []):
                            ltitle = t.get("list_title") or "我的任务"
                            due_d = t.get("due_date")
                            bucket = raw_bucket
                            if raw_bucket == "within_14d" and due_d:
                                try:
                                    delta = (dt.date.fromisoformat(due_d[:10]) - today).days
                                    bucket = "within_7d" if delta <= 7 else "within_14d"
                                except Exception:
                                    pass
                            flat_items.append({
                                "kind": "task",
                                "bucket": bucket,
                                "id": t.get("id"),
                                "list_id": t.get("list_id"),
                                "list_title": ltitle,
                                "color": LIST_COLORS.get(ltitle, "#475569"),
                                "summary": t.get("title") or "(无标题)",
                                "due_date": due_d,
                                "notes": t.get("notes") or "",
                            })
                    return {"counts": raw_t.get("counts", {}), "items": flat_items}, None
                except json.JSONDecodeError as exc:
                    last_err = f"Tasks JSON 解析失败: {exc}"
            else:
                last_err = (err or out).strip()[:120]
            if attempt == 0:
                time.sleep(0.5)
        if prev_tasks.get("items"):
            return prev_tasks, f"Google Tasks 读取失败（已沿用缓存）: {last_err}"
        return {"counts": {}, "items": []}, f"Google Tasks 读取失败: {last_err}"

    if not gcal_bin:
        warnings.append("未找到 gcalendar CLI")

    with ThreadPoolExecutor(max_workers=4) as pool:
        cal_futures = [pool.submit(_fetch_one_cal, cal) for cal in CALENDARS] if gcal_bin else []
        tasks_future = pool.submit(_fetch_tasks)

        for fut in cal_futures:
            cal_rows, warn = fut.result()
            events.extend(cal_rows)
            if warn:
                warnings.append(warn)

        tasks_data, t_warn = tasks_future.result()
        if t_warn:
            warnings.append(t_warn)

    events.sort(key=lambda x: x["sort_ts"])

    with CACHE_LOCK:
        GOOGLE_CACHE["fetched_at"] = time.time()
        GOOGLE_CACHE["calendar_events"] = events
        GOOGLE_CACHE["tasks_data"] = tasks_data
        GOOGLE_CACHE["warnings"] = warnings

    return events, tasks_data, warnings
