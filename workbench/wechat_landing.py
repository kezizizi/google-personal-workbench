"""微信提案落地到本地日程与卡片（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import (
    CALENDARS,
    GTASKS_CLI,
    LIST_COLORS,
    PROJECTS_JSON,
    PYTHON_EXE,
    STATE_LOCK,
    get_gcalendar_bin,
    google_sync_config_error,
    google_tasks_available,
    owner_name,
    run_cmd,
    uses_google_oauth,
    workbench_now,
)
from google_sync import patch_google_cache_item_add, save_remote_cache_to_disk, sync_source_back_async
from google_card_sync import stage_card_source_write
from collect_deadline import bounded_lock, checkpoint, deadline
from storage import format_structured_notes, get_categories, load_json, map_source_to_category
from action_graph import initialize_card_graph, update_card_blockers
from google_oauth import linked as google_oauth_linked
import wechat_collect_runtime as collect_runtime
from local_schedules import (
    _normalize_iso_datetime,
    _write_project_state,
    detach_legacy_schedule,
    load_local_schedules,
    write_schedule_and_projects,
)


def apply_wechat_proposals(items: List[Dict[str, Any]], *, allow_local_fallback: bool = False) -> Dict[str, Any]:
    """把候选卡片落成工作台卡片：新建（落 Google 或本地）或向已有卡片追加进展。

    这是界面「纳管选中卡片」与采集后自动落地共用的唯一写盘入口。
    - allow_local_fallback：即使有可用的 Google 目标也强制落成本地卡片（采集自动落地使用）。
      没有可用 Google 目标时一律落本地：空 Google 配置是合法默认状态。
    返回里多带一份按 idx 对齐的 `results`，供自动落地逐条核对结果与失败原因。
    """
    gcal_bin = get_gcalendar_bin()
    cal_by_name = {c["name"]: c["id"] for c in CALENDARS}
    cal_color_by_name = {c["name"]: c["color"] for c in CALENDARS}
    doc_snapshot = load_json(PROJECTS_JSON)
    categories = get_categories(doc_snapshot)

    def _process_one(idx: int, item: Any) -> Dict[str, Any]:
        if not isinstance(item, dict):
            return {"idx": idx, "error": "候选格式不正确"}
        mode_val = str(item.get("mode") or "create").strip().lower()
        target_pid = str(item.get("target_project_id") or "").strip()
        summary = str(item.get("summary") or "").strip()
        goal = str(item.get("goal") or "").strip()
        prog = item.get("progress") if isinstance(item.get("progress"), list) else []
        blks = item.get("blockers") if isinstance(item.get("blockers"), list) else []
        local_file_path = str(item.get("local_file_path") or "").strip()
        auto_meta = item.get("_auto_apply") if isinstance(item.get("_auto_apply"), dict) else None
        if auto_meta and not local_file_path:
            # 自动落地的卡片把本轮来源日志记成本地文件路径，卡片与备注都能溯源。
            local_file_path = str(auto_meta.get("log_path") or "").strip()

        if mode_val == "append" and target_pid:
            progress_line = goal or (str(prog[0]).strip() if prog else summary)
            if not progress_line:
                return {"idx": idx, "error": f"第 {idx + 1} 张卡缺少要追加的进展内容"}
            return {
                "idx": idx,
                "append": {
                    "target_pid": target_pid,
                    "progress_line": progress_line,
                    "blockers": [str(x).strip() for x in blks if str(x).strip()],
                    "local_file_path": local_file_path,
                    "auto_meta": auto_meta,
                    "apply_key": str(item.get("_apply_key") or ""),
                },
                "adopted": {"id": target_pid, "summary": summary or target_pid, "kind": "append"},
            }

        kind = "event" if str(item.get("kind") or "").strip().lower() == "event" else "task"
        if not summary:
            return {"idx": idx, "error": f"第 {idx + 1} 张卡缺少标题"}
        container_name = str(item.get("container_name") or "").strip()
        background = str(item.get("background") or "").strip()
        location = str(item.get("location") or "").strip()
        due_at = str(item.get("due_at") or "").strip()
        start_at = str(item.get("start_at") or "").strip()
        end_at = str(item.get("end_at") or "").strip()

        notes_text = format_structured_notes(
            background,
            goal,
            prog,
            blks,
            local_file_path=local_file_path,
            always_include_local_path=True,
        )

        item_id = ""
        container_id = ""
        due_for_card: Optional[str] = None
        cache_item: Optional[Dict[str, Any]] = None
        remote_available = bool(gcal_bin and cal_by_name) if kind == "event" else google_tasks_available()
        local = bool(item.get("local_only")) or not remote_available or allow_local_fallback
        if google_sync_config_error() and not local:
            return {"idx": idx, "error": google_sync_config_error()}

        if local:
            due_for_card = _normalize_iso_datetime(start_at) if kind == "event" else due_at[:10]
            due_for_card = due_for_card or due_at[:10]
        elif kind == "event":
            if not gcal_bin:
                return {"idx": idx, "error": f"{summary}: 未找到 gcalendar CLI"}
            if container_name not in cal_by_name:
                container_name = "个人安排" if "个人安排" in cal_by_name else next(iter(cal_by_name))
            container_id = cal_by_name[container_name]
            today_str = workbench_now().date().isoformat()
            s_val = _normalize_iso_datetime(start_at) or _normalize_iso_datetime(f"{due_at[:10] if due_at else today_str}T09:00")
            is_all_day = len(s_val) == 10
            if is_all_day:
                e_val = end_at[:10] if len(end_at) >= 10 else s_val
                if e_val <= s_val:
                    e_val = (dt.date.fromisoformat(s_val) + dt.timedelta(days=1)).isoformat()
            else:
                if end_at:
                    e_val = _normalize_iso_datetime(end_at)
                    if len(e_val) == 10:
                        e_val = _normalize_iso_datetime(f"{e_val}T10:00")
                else:
                    try:
                        sdt = dt.datetime.fromisoformat(s_val)
                        e_val = (sdt + dt.timedelta(hours=1)).isoformat()
                    except Exception:
                        e_val = s_val
            cmd = [
                gcal_bin, "mutate", "create",
                "--cal", container_id,
                "--summary", summary,
                "--start", s_val,
                "--end", e_val,
                "--description", notes_text,
                "--json",
            ]
            if is_all_day:
                cmd.append("--all-day")
            if location:
                cmd.extend(["--location", location])
            rc, out, err = run_cmd(cmd, timeout=25)
            if rc != 0:
                return {"idx": idx, "error": f"{summary} (日历创建失败): {(err or out).strip()[:120]}"}
            try:
                created_obj = json.loads(out or "{}")
                item_id = str(created_obj.get("id") or "")
            except Exception:
                item_id = ""
            due_for_card = s_val
        else:
            allowed_lists = LIST_COLORS
            if not google_tasks_available():
                return {"idx": idx, "error": f"{summary}: Google Tasks 未连接"}
            if container_name not in allowed_lists:
                container_name = "我的任务" if "我的任务" in allowed_lists else next(iter(allowed_lists))
            container_id = container_name
            cmd = [
                PYTHON_EXE, str(GTASKS_CLI), "add",
                "--list", container_id,
                "--title", summary,
                "--notes", notes_text,
            ]
            if due_at:
                cmd.extend(["--due", due_at[:10]])
            rc, out, err = run_cmd(cmd, timeout=25)
            if rc != 0:
                return {"idx": idx, "error": f"{summary} (Tasks 创建失败): {(err or out).strip()[:120]}"}
            try:
                created_obj = json.loads(out or "{}")
                item_id = str(created_obj.get("id") or "")
            except Exception:
                item_id = ""
            due_for_card = due_at[:10] if due_at else None

        if not item_id and not local:
            return {"idx": idx, "error": f"{summary}: 未返回远端 ID"}

        source_key = str(item.get("source_key") or "") if local else ""
        pid = "CARD-" + (hashlib.sha256(source_key.encode()).hexdigest()[:16] if source_key else uuid.uuid4().hex[:12])
        provenance = ("微信采集智能识别·本地" if local else
                      f"微信采集智能识别·{'Google 日历' if kind == 'event' else 'Google Tasks'}·{container_name}")
        card = {
            "id": pid,
            "category": map_source_to_category(container_name, categories),
            "name": summary,
            "status": "in_progress",
            "background": background,
            "goal": goal,
            "completed": [str(x).strip() for x in prog if str(x).strip()],
            "next_actions": [goal] if goal else [],
            "blockers": [str(x).strip() for x in blks if str(x).strip()],
            "workspace_dir": local_file_path if (local_file_path and Path(local_file_path).is_dir()) else "",
            "local_file_path": local_file_path,
            "attachments": [local_file_path] if local_file_path else [],
            "linked_source": None if local else {
                "kind": kind,
                "item_id": item_id,
                "container_id": container_id,
                "source_name": container_name,
                "due_at": due_for_card,
                "location": location,
                "last_remote_notes": notes_text,
            },
            "owners": [owner_name(), "Antigravity"],
            "provenance": provenance,
        }
        if auto_meta:
            # 「微信自动」来源标注 + 本轮标识 + 来源日志路径。
            card["provenance"] = f"微信自动·{provenance}"
            apply_key = str(item.get("_apply_key") or "")
            card["wechat_auto"] = {
                "run_id": str(auto_meta.get("run_id") or ""),
                "source_log": str(auto_meta.get("source_log") or ""),
                "log_path": str(auto_meta.get("log_path") or ""),
                "source_ref": str(auto_meta.get("source_ref") or ""),
                "applied_at": str(auto_meta.get("applied_at") or ""),
                # 卡片自带的幂等清单：账本丢失时仍能拦住重复落地。
                "applied_keys": [apply_key] if apply_key else [],
            }
        if local:
            card["deadline_at"] = (due_for_card or "")[:10]
            card["local_schedule"] = {"kind": kind, "start_at": due_for_card, "end_at": end_at, "location": location}
        initialize_card_graph(card)
        if local:
            return {"idx": idx, "card": card,
                    "adopted": {"id": pid, "summary": summary, "kind": kind, "local": True}}
        if kind == "event":
            cache_item = {
                "kind": "event",
                "id": item_id,
                "cal_id": container_id,
                "cal_name": container_name,
                "color": cal_color_by_name.get(container_name, "#0284C7"),
                "summary": summary,
                "raw_start": due_for_card or "",
                "raw_end": e_val,
                "location": location,
                "description": notes_text,
                "htmlLink": "",
            }
        else:
            cache_item = {
                "kind": "task",
                "id": item_id,
                "list_id": container_id,
                "list_title": container_name,
                "color": LIST_COLORS.get(container_name, "#475569"),
                "summary": summary,
                "due_date": due_for_card,
                "notes": notes_text,
            }
        return {
            "idx": idx,
            "card": card,
            "adopted": {"id": pid, "summary": summary, "kind": kind, "remote_id": item_id},
            "cache_pair": (kind, cache_item),
        }

    if len(items) <= 1 or deadline.get() is not None:
        results = []
        for index, item in enumerate(items):
            checkpoint()
            results.append(_process_one(index, item))
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
            futures = {pool.submit(_process_one, idx, item): idx for idx, item in enumerate(items)}
            by_index = {}
            for future in as_completed(futures):
                by_index[futures[future]] = future.result()
                collect_runtime.heartbeat()
            results = [by_index[idx] for idx in range(len(items))]

    errors: List[str] = []
    created_cards: List[Dict[str, Any]] = []
    appended_targets: List[Dict[str, Any]] = []
    created_cache_items: List[tuple] = []

    for r in results:
        if r.get("error"):
            errors.append(r["error"])
        if r.get("card"):
            created_cards.append(r["card"])
        if r.get("append"):
            appended_targets.append(r)
        if r.get("cache_pair"):
            created_cache_items.append(r["cache_pair"])

    sync_targets: List[Dict[str, Any]] = []
    updated_cards_objs: List[Dict[str, Any]] = []
    inserted_ids: set = set()
    appended_progress: List[Dict[str, Any]] = []
    if created_cards or appended_targets:
        with bounded_lock(STATE_LOCK):
            doc = load_json(PROJECTS_JSON)
            doc["categories"] = get_categories(doc)
            projects = doc.setdefault("projects", [])
            existing_ids = {p["id"] for p in projects}
            previous_items = load_local_schedules()
            local_items = [dict(item) for item in previous_items]
            schedules_changed = False
            for c in reversed(created_cards):
                if c["id"] not in existing_ids:
                    if detach_legacy_schedule(c, local_items):
                        schedules_changed = True
                    projects.insert(0, c)
                    existing_ids.add(c["id"])
                    inserted_ids.add(c["id"])
            stamp = workbench_now().strftime("%m-%d %H:%M")
            for result in appended_targets:
                app = result["append"]
                tcard = next((p for p in projects if p.get("id") == app["target_pid"]), None)
                if not tcard:
                    result["error"] = f"找不到要追加进展的卡片：{app['target_pid']}"
                    result.pop("adopted", None)
                    errors.append(result["error"])
                    continue
                before = json.loads(json.dumps(tcard))
                tcard.setdefault("completed", []).append(f"{stamp} {app['progress_line']}")
                appended_progress.append({"target_pid": app["target_pid"], "progress_line": app["progress_line"]})
                if app.get("auto_meta"):
                    tcard["last_wechat_auto"] = {
                        "run_id": str(app["auto_meta"].get("run_id") or ""),
                        "log_path": str(app["auto_meta"].get("log_path") or ""),
                        "applied_at": str(app["auto_meta"].get("applied_at") or ""),
                        "progress_line": app["progress_line"],
                    }
                    auto = tcard.setdefault("wechat_auto", {})
                    if isinstance(auto, dict):
                        auto.setdefault("run_id", str(app["auto_meta"].get("run_id") or ""))
                        auto.setdefault("log_path", str(app["auto_meta"].get("log_path") or ""))
                        auto["applied_at"] = str(app["auto_meta"].get("applied_at") or "")
                        keys = auto.get("applied_keys") if isinstance(auto.get("applied_keys"), list) else []
                        if app.get("apply_key") and app["apply_key"] not in keys:
                            keys.append(app["apply_key"])
                        auto["applied_keys"] = keys
                if app["blockers"]:
                    update_card_blockers(tcard, app["blockers"], merge=True)
                if app.get("local_file_path") and not tcard.get("local_file_path"):
                    tcard["local_file_path"] = app["local_file_path"]
                if isinstance(tcard.get("linked_source"), dict):
                    ls = tcard["linked_source"]
                    if not ls.get("local") and (uses_google_oauth() or google_oauth_linked()):
                        if stage_card_source_write(tcard, before):
                            sync_targets.append(json.loads(json.dumps(tcard, ensure_ascii=False)))
                    else:
                        eff_lp = (tcard.get("workspace_dir") or tcard.get("local_file_path") or "").strip()
                        ls["last_remote_notes"] = format_structured_notes(
                            tcard.get("background", ""),
                            tcard.get("goal", ""),
                            tcard.get("completed") or [],
                            tcard.get("blockers") or [],
                            local_file_path=eff_lp,
                            always_include_local_path=bool(eff_lp),
                        )
                        ls["last_synced_at"] = time.time()
                        sync_targets.append(json.loads(json.dumps(tcard, ensure_ascii=False)))
                updated_cards_objs.append(json.loads(json.dumps(tcard, ensure_ascii=False)))
            doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
            if schedules_changed:
                write_schedule_and_projects(local_items, previous_items, doc)
            else:
                _write_project_state(doc)
        for st in sync_targets:
            sync_source_back_async(st)
        for kind_c, citem in created_cache_items:
            patch_google_cache_item_add(kind_c, citem)
        save_remote_cache_to_disk()

    progress_by_pid = {row["target_pid"]: row["progress_line"] for row in appended_progress}
    normalized_results: List[Dict[str, Any]] = []
    for r in results:
        row: Dict[str, Any] = {"idx": r.get("idx"), "error": str(r.get("error") or "")}
        if r.get("card"):
            row["action"] = "create"
            row["card"] = r["card"]
            row["inserted"] = r["card"].get("id") in inserted_ids
        elif r.get("append"):
            row["action"] = "append"
            row["target_pid"] = r["append"]["target_pid"]
            row["progress_line"] = progress_by_pid.get(r["append"]["target_pid"], r["append"]["progress_line"])
        normalized_results.append(row)

    adopted = [r["adopted"] for r in results if r.get("adopted")]
    return {
        "ok": len(adopted) > 0 or not errors,
        "adopted": adopted,
        "adopted_indices": [r["idx"] for r in results if r.get("adopted")],
        "created_projects": created_cards,
        "updated_projects": updated_cards_objs,
        "errors": errors,
        "results": normalized_results,
    }


def _auto_apply_api_summary(outcome: Dict[str, Any]) -> Dict[str, Any]:
    """回执里的自动落地结果，压成界面用的小结（新增 / 更新 / 是否失败）。"""
    receipt = outcome.get("receipt") if isinstance(outcome.get("receipt"), dict) else {}
    return {
        "automation": bool(outcome.get("automation")),
        "analyzed": bool(outcome.get("analyzed")),
        "status": str(receipt.get("status") or outcome.get("status") or ""),
        "new_count": int(receipt.get("new_count") or 0),
        "updated_count": int(receipt.get("updated_count") or 0),
        "created": [str(row.get("name") or "") for row in (receipt.get("created") or []) if isinstance(row, dict)],
        "updated": [str(row.get("name") or "") for row in (receipt.get("updated") or []) if isinstance(row, dict)],
        "failures": [{"reason": str(row.get("reason") or ""),
                      "kind": str(row.get("kind") or "other")}
                     for row in (receipt.get("failures") or []) if isinstance(row, dict)],
        "skipped_count": int(receipt.get("pending_count", len(receipt.get("skipped") or []))),
        "pending_ids": receipt.get("pending_ids") or [],
        "chunks": receipt.get("chunks") or {},
    }


def _auto_apply_items(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """采集后自动落地的写盘回调：允许 Google 不可用时落成本地卡片。"""
    return apply_wechat_proposals(items, allow_local_fallback=True)
