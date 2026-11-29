#!/usr/bin/env python3
"""
谷歌个人工作台（v2）本地后端 HTTP 路由与入口
- 纯 Python 3 标准库（零 pip / npm 前端构建依赖）
- 默认监听 http://127.0.0.1:18765
- 严格不读取 02_inbox/wechat/zhaoqing/ 目录
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import uuid
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

WORKBENCH_DIR = Path(__file__).resolve().parent
if str(WORKBENCH_DIR) not in sys.path:
    sys.path.insert(0, str(WORKBENCH_DIR))

from config import (  # noqa: E402
    AGENT_ROUTING_MD,
    ALLOWED_AGENTS,
    BASE_DIR,
    COMMERCIAL,
    INSTALL_DIR,
    BRIEFS_DIR,
    CACHE_LOCK,
    CALENDARS,
    DATA_DIR,
    DEFAULT_PORT,
    DRIVE_SYNC_STATUS,
    GOOGLE_CACHE,
    GTASKS_CLI,
    HANDOFF_DIR,
    LIST_COLORS,
    LOCAL_AGENTS,
    LOGGER,
    MANUAL_UPLOADS_DIR,
    ORCA_AGENT_ID_MAP,
    ORCA_CACHE,
    ORCA_SUPPORTED_AGENTS,
    PORT,
    PORT_SOURCE,
    PROJECTS_JSON,
    PROJECTS_SAMPLE_JSON,
    PROJECTS_MD,
    PYTHON_EXE,
    REMOTE_REFRESH_STATE,
    SOURCE_SYNC_STATUS,
    STATE_LOCK,
    STATIC_DIR,
    SYNC_ERRORS,
    TEST_MODE,
    TEST_PORT_RANGE_END,
    TEST_PORT_RANGE_START,
    USER_PROFILE_MD,
    WEB_AGENTS,
    WECHAT_COLLECTOR,
    WECHAT_DIR,
    WORKBENCH_MODE,
    channel_blocked_skills,
    cleanup_stale_tmp_files,
    ensure_proxy_env,
    get_gcalendar_bin,
    get_gdrive_bin,
    google_available,
    google_tasks_available,
    run_cmd,
    setup_logging,
)
from google_sync import (  # noqa: E402
    fetch_google_data,
    get_cached_google_data,
    load_remote_cache_from_disk,
    patch_google_cache_item_add,
    patch_google_cache_item_update,
    patch_google_cache_task_complete,
    pull_projects_from_drive_if_newer,
    save_remote_cache_to_disk,
    sync_handoff_file_to_drive_async,
    sync_projects_to_drive_async,
    sync_source_back_async,
)
from llm_service import (  # noqa: E402
    analyze_text_to_proposals,
    build_scoped_dispatch_context,
    build_fallback_dispatch_prompt,
    call_gemini_cli,
    call_llm_with_meta,
    prefilter_skills,
    sanitize_prompt_for_channel,
)
from orca_service import (  # noqa: E402
    get_cached_orca_status,
    get_orca_model_catalog,
    get_orca_status,
    read_orca_dispatch,
    send_orca_dispatch,
)
from dispatch_history import read_dispatch_history, record_dispatch_history
from attachment_binder import (  # noqa: E402
    apply_manual_binding,
    list_binding_entries,
    rollback_run,
)
from storage import (  # noqa: E402
    atomic_write_json,
    compute_att_id,
    format_structured_notes,
    get_categories,
    load_all_attachments,
    load_json,
    load_local_skills,
    map_source_to_category,
    parse_structured_notes,
    read_latest_matching,
    render_projects_markdown,
    resolve_selected_attachments,
)
from action_graph import (
    format_graph_summary,
    materialize_graph_from_legacy,
    normalize_action_graph,
    project_graph_to_legacy_fields,
    reconcile_legacy_updates_into_graph,
)
from system_picker import open_in_explorer, pick_files_dialog, pick_folder_dialog  # noqa: E402
from onboarding import (detect_agents, generate_for_route, install_skill,
                        install_wechat_collector, routing_all, routing_for, save_step,
                        settings as onboarding_settings, start_wechat_schedule,
                        status as onboarding_status)
from commercial_google import begin as begin_google, finish as finish_google

if COMMERCIAL:
    sys.path.insert(0, str(INSTALL_DIR))
    sys.path.insert(0, str(BASE_DIR))

__all__ = [
    "atomic_write_json",
    "build_overview",
    "fetch_google_data",
    "format_structured_notes",
    "load_json",
    "main",
    "parse_structured_notes",
    "render_projects_markdown",
    "WorkbenchHandler",
]


_REMOTE_REFRESH_LOCK = threading.Lock()
_REMOTE_REFRESH_EVENT: Optional[threading.Event] = None


def _execute_remote_refresh_body(include_drive: bool, force: bool) -> List[str]:
    warnings: List[str] = []
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_drive = pool.submit(pull_projects_from_drive_if_newer) if include_drive else None
            f_google = pool.submit(fetch_google_data, force)
            f_orca = (pool.submit(get_orca_status, force)
                      if not COMMERCIAL or onboarding_settings().get("orca") else None)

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

            if f_orca is not None:
                try:
                    f_orca.result()
                except Exception as exc:
                    LOGGER.warning("get_orca_status failed during refresh: %s", exc)

        save_remote_cache_to_disk()
        REMOTE_REFRESH_STATE["revision"] = int(REMOTE_REFRESH_STATE.get("revision") or 0) + 1
        REMOTE_REFRESH_STATE["last_refresh_at"] = time.time()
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
    if TEST_MODE:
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
    if TEST_MODE:
        return False
    with _REMOTE_REFRESH_LOCK:
        if _REMOTE_REFRESH_EVENT is not None:
            return False
        _REMOTE_REFRESH_EVENT = threading.Event()
        REMOTE_REFRESH_STATE["refreshing"] = True
        REMOTE_REFRESH_STATE["last_error"] = None

    threading.Thread(
        target=_execute_remote_refresh_body,
        args=(include_drive, True),
        daemon=True,
    ).start()
    return True


def build_overview(force_refresh: bool = False, local_only: bool = False) -> Dict[str, Any]:
    warnings: List[str] = []
    has_google = google_available()
    if TEST_MODE:
        events: List[Dict[str, Any]] = []
        tasks_data: Dict[str, Any] = {"items": [], "lists": []}
        google_ts = 0.0
        orca_status = get_cached_orca_status()
    elif force_refresh:
        warnings.extend(run_remote_refresh(include_drive=True, force=True))
        events, tasks_data, _, google_ts = get_cached_google_data()
        orca_status = get_cached_orca_status()
    else:
        events, tasks_data, g_warnings, google_ts = get_cached_google_data()
        warnings.extend(g_warnings)
        orca_status = get_cached_orca_status()

        if not local_only:
            now = time.time()
            with CACHE_LOCK:
                orca_ts = float(ORCA_CACHE.get("fetched_at") or 0.0)
                orca_has = isinstance(ORCA_CACHE.get("status"), dict)
            is_stale = (
                (has_google and (now - google_ts) >= 180.0)
                or ((not COMMERCIAL or onboarding_settings().get("orca"))
                    and (not orca_has or (now - orca_ts) >= 180.0))
            )
            if is_stale:
                trigger_remote_refresh_async(include_drive=(google_ts == 0.0))

    ev_map = {e["id"]: e for e in events if e.get("id")}
    task_map = {t["id"]: t for t in tasks_data.get("items", []) if t.get("id")}

    with STATE_LOCK:
        proj_doc = load_json(PROJECTS_JSON)
        categories = get_categories(proj_doc)
        projects = proj_doc.get("projects", [])
        dirty = False

        for p in projects:
            ls = p.get("linked_source")
            if not isinstance(ls, dict) or p.get("status") in {"archived", "deprecated"}:
                continue
            kind = ls.get("kind")
            iid = ls.get("item_id")
            src = ev_map.get(iid) if kind == "event" else task_map.get(iid)
            if not src:
                continue

            remote_due = src.get("sort_ts") if kind == "event" else src.get("due_date")
            remote_notes = (src.get("description") or "") if kind == "event" else (src.get("notes") or "")
            remote_loc = src.get("location", "") if kind == "event" else ""
            remote_src_name = src.get("cal_name", "") if kind == "event" else src.get("list_title", "")

            if (
                remote_due != ls.get("due_at")
                or remote_loc != ls.get("location", "")
                or remote_src_name != ls.get("source_name", "")
            ):
                ls["due_at"] = remote_due
                ls["location"] = remote_loc
                ls["source_name"] = remote_src_name
                dirty = True

            if (time.time() - float(ls.get("last_synced_at") or 0.0)) < 20.0:
                continue

            if remote_notes.strip() and remote_notes != ls.get("last_remote_notes", ""):
                parsed = parse_structured_notes(remote_notes)
                if parsed["background"]:
                    p["background"] = parsed["background"]
                if parsed["goal"]:
                    p["goal"] = parsed["goal"]
                comp = p.setdefault("completed", [])
                for item in parsed["progress"]:
                    if item not in comp:
                        comp.append(item)
                if parsed["blockers"] and parsed["blockers"] != (p.get("blockers") or []):
                    graph = reconcile_legacy_updates_into_graph(p.get("action_graph"), blockers=parsed["blockers"], replace_blockers=True, fallback_next=p.get("next_actions"), fallback_blockers=p.get("blockers"))
                    p["action_graph"] = graph
                    p["next_actions"], p["blockers"] = project_graph_to_legacy_fields(graph)
                if parsed.get("local_file_path") and not p.get("local_file_path"):
                    p["local_file_path"] = parsed["local_file_path"]
                    if not p.get("workspace_dir") and Path(parsed["local_file_path"]).is_dir():
                        p["workspace_dir"] = parsed["local_file_path"]
                ls["last_remote_notes"] = remote_notes
                dirty = True

        if dirty:
            proj_doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
            atomic_write_json(PROJECTS_JSON, proj_doc)
            PROJECTS_MD.write_text(render_projects_markdown(proj_doc), encoding="utf-8")

    if dirty:
        sync_projects_to_drive_async()

    bound_map: Dict[tuple, str] = {}
    for p in projects:
        if p.get("status") in {"archived", "deprecated"}:
            continue
        ls = p.get("linked_source")
        if isinstance(ls, dict) and ls.get("kind") and ls.get("item_id"):
            bound_map[(ls["kind"], ls["item_id"])] = p["id"]

    for e in events:
        e["bound_project_id"] = bound_map.get(("event", e.get("id", "")))
    for t in tasks_data.get("items", []):
        t["bound_project_id"] = bound_map.get(("task", t.get("id", "")))

    if COMMERCIAL:
        local_events = []
        for project in projects:
            schedule = project.get("local_schedule")
            if not isinstance(schedule, dict) or project.get("status") in {"archived", "deprecated"}:
                continue
            start_at = str(schedule.get("start_at") or "")
            date = str(project.get("deadline_at") or start_at[:10] or "")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                continue
            time_label = start_at[11:16] if len(start_at) >= 16 and start_at[10] == "T" else "全天"
            local_events.append({
                "id": f"local:{project.get('id', '')}", "kind": "event", "date": date,
                "time_label": time_label, "summary": str(project.get("name") or ""),
                "color": "#C83E2B", "cal_name": "本地日程",
                "sort_ts": start_at or date, "location": schedule.get("location", ""),
                "bound_project_id": project.get("id"), "local": True,
            })
        events = sorted(local_events + events, key=lambda item: (item.get("date", ""), item.get("sort_ts", "")))

    tasks_fetch_ok = google_tasks_available() and (google_ts > 0.0) and (not any("Google Tasks" in w for w in warnings))
    out_projects: List[Dict[str, Any]] = []
    for p in projects:
        p_copy = dict(p)
        p_copy["action_graph"] = normalize_action_graph(p_copy.get("action_graph"), p_copy.get("next_actions"), p_copy.get("blockers"))
        ls = p_copy.get("linked_source")
        if (
            tasks_fetch_ok
            and p_copy.get("status") not in {"done", "archived", "deprecated"}
            and isinstance(ls, dict)
            and ls.get("kind") == "task"
            and ls.get("item_id")
            and ls["item_id"] not in task_map
        ):
            p_copy["remote_missing"] = True
        out_projects.append(p_copy)

    with CACHE_LOCK:
        for msg in SYNC_ERRORS.values():
            if msg and msg not in warnings:
                warnings.append(msg)

    assistant_map = {"Codex CLI": "Codex", "Claude Code": "Claude", "Gemini CLI": "Gemini",
                     "Antigravity": "Antigravity", "Cursor": "Cursor", "DeepSeek": "DeepSeek",
                     "Kimi": "Kimi", "Claude": "Claude"}
    assistant_agents = list(dict.fromkeys(
        assistant_map[key] for key in (onboarding_settings().get("tools") or []) if key in assistant_map))
    human_brief = read_latest_matching(BRIEFS_DIR, "*_human.md")
    agent_brief = read_latest_matching(BRIEFS_DIR, "*_agent.md")
    att_raw = read_latest_matching(WECHAT_DIR, "*_attachments.md")
    attachments = load_all_attachments()

    return {
        "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "projects_updated_at": proj_doc.get("updated_at"),
        "categories": categories,
        "projects": out_projects,
        "assistant_agents": assistant_agents or ALLOWED_AGENTS,
        "calendar_events": events,
        "tasks": tasks_data,
        "human_brief": human_brief,
        "agent_brief": agent_brief,
        "attachments_file": att_raw["filename"] if att_raw else None,
        "attachments": attachments,
        "skills": load_local_skills(),
        "agents": ALLOWED_AGENTS,
        "orca_agents": list(ORCA_SUPPORTED_AGENTS),
        "orca_agent_id_map": dict(ORCA_AGENT_ID_MAP),
        "orca_models": get_orca_model_catalog(allow_discovery=False),
        "orca_status": orca_status,
        "drive_sync": {"state": "disabled", "last_message": "隔离测试，Google 同步已关闭"} if TEST_MODE else dict(DRIVE_SYNC_STATUS),
        "test_mode": TEST_MODE,
        "sync_meta": {
            "google_synced_at": google_ts,
            "google_stale": has_google and ((time.time() - google_ts) >= 180.0),
            "remote_refreshing": False if TEST_MODE else bool(REMOTE_REFRESH_STATE.get("refreshing")),
            "has_remote_cache": bool(google_ts > 0.0),
            "revision": int(REMOTE_REFRESH_STATE.get("revision") or 0),
            "source_sync": (
                {"pending": 0, "state": "disabled", "last_message": "隔离测试"}
                if TEST_MODE
                else dict(SOURCE_SYNC_STATUS)
            ),
        },
        "warnings": warnings,
    }


def _normalize_iso_datetime(val: str) -> str:
    """将日期或无时区本地时间规范化为 YYYY-MM-DD 或带 +08:00 的 RFC3339 字符串。"""
    s = (val or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::(\d{2}))?", s)
    if m:
        sec = m.group(3) or "00"
        return f"{m.group(1)}T{m.group(2)}:{sec}+08:00"
    if "+" not in s and "Z" not in s and "T" in s:
        return f"{s}+08:00"
    return s


def refresh_brief():
    today_str = dt.date.today().isoformat()
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    doc = load_json(PROJECTS_JSON)
    active_cards = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "status": p.get("status"),
            "goal": p.get("goal", ""),
            "next": p.get("next_actions", [])[:2],
            "blockers": p.get("blockers", [])[:2],
            "steps": format_graph_summary(normalize_action_graph(p.get("action_graph"), p.get("next_actions"), p.get("blockers")))["steps_text"],
            "relations": format_graph_summary(normalize_action_graph(p.get("action_graph"), p.get("next_actions"), p.get("blockers")))["relations_text"],
        }
        for p in doc.get("projects", [])
        if p.get("status") not in {"done", "archived", "deprecated"}
    ][:25]
    events, tasks_data, _ = fetch_google_data(force=True)
    cal_snip = [f"{e.get('date')} {e.get('time_label')} [{e.get('cal_name')}] {e.get('summary')}" for e in events[:20]]
    task_snip = [f"[{t.get('bucket')}] {t.get('list_title')}: {t.get('summary')} (due={t.get('due_date') or '无'})" for t in tasks_data.get("items", [])[:25]]

    latest_wx_snip = ""
    if WECHAT_DIR.exists():
        wx_files = sorted(
            [p for p in WECHAT_DIR.glob("*_wechat_raw.md") if p.is_file() and "zhaoqing" not in str(p).lower()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if wx_files:
            latest_wx_snip = wx_files[0].read_text(encoding="utf-8", errors="ignore")[-5000:]

    actor = "用户" if COMMERCIAL else "高梓凯（Boss）"
    prompt = f"""你是{actor}的个人工作台简报官。现在时间是 {now_str} (+08:00)。
请基于以下最新实时数据源，生成一份【1 屏精简人看版实时简报】（Markdown 格式，结论先行，不要套话，不要编造）：
包含 4 个小节：
1. **今日硬窗口与紧急截止**（今日日程 + 逾期/今日/48h Google Tasks）
2. **在推卡片待核验 / 待拍板提醒**（列出状态为 needs_verification / needs_decision / blocked 的卡片）
3. **微信最新增量动向**（若最新微信有需要留意的点，简短列出；无则一行略过）
4. **当前最建议先做的 2 件事**

当前在推卡片：{json.dumps(active_cards, ensure_ascii=False)}
未来 14 天日程：{json.dumps(cal_snip, ensure_ascii=False)}
Google Tasks：{json.dumps(task_snip, ensure_ascii=False)}
最新微信记录片段：
{latest_wx_snip or '暂无'}"""

    ok, llm_out = call_gemini_cli(prompt, timeout=75)
    if ok and llm_out.strip():
        content = f"# \u4e2a\u4eba\u5de5\u4f5c\u53f0\u5b9e\u65f6\u7b80\u62a5\uff08{now_str} \u5237\u65b0\uff09\n\n{llm_out.strip()}\n"
    else:
        urg = [t for t in tasks_data.get("items", []) if t.get("bucket") in {"overdue", "today", "next_48h"}][:10]
        content = "\n".join([
            f"# 个人工作台实时简报（{now_str} 本地快照）",
            "",
            f"> 注：模型暂未响应（{(llm_out or '')[:80]}），以下为本地汇总。",
            "",
            "## 一、紧急截止 Tasks（逾期 / 今日 / 48h）",
            *([f"- [{t.get('list_title')}] {t.get('summary')}（{t.get('due_date') or '无日期'}）" for t in urg] or ["- 暂无紧急截止任务"]),
            "",
            "## 二、活跃在推卡片",
            *([f"- `{c['id']}` **{c['name']}**（{c['status']}）：{c['goal'] or '无目标描述'}" for c in active_cards[:12]] or ["- 暂无活跃卡片"]),
        ]) + "\n"

    BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = BRIEFS_DIR / f"{today_str}_human.md"
    out_path.write_text(content, encoding="utf-8")
    return {
        "ok": True,
        "mode": "llm" if ok else "local_fallback",
        "human_brief": {"filename": out_path.name, "path": str(out_path), "content": content},
    }


def wechat_proposals_path(raw_path):
    return raw_path.with_name(raw_path.stem + "_proposals.json")


def analyze_wechat_log(raw_path):
    raw_path = raw_path.resolve()
    relative = raw_path.relative_to(WECHAT_DIR.resolve())
    if ("zhaoqing" in {p.lower() for p in relative.parts} or not raw_path.is_file()
            or not raw_path.name.endswith("_wechat_raw.md")):
        raise ValueError("Unknown WeChat collection record.")
    analyzed = analyze_text_to_proposals(raw_path.read_text(encoding="utf-8", errors="ignore"), "微信增量采集记录")
    analyzed["md_path"] = str(raw_path)
    for index, proposal in enumerate(analyzed.get("proposals") or []):
        proposal["source_key"] = f"{relative.as_posix()}:{index}"
    return analyzed


def run_wechat_follow_up(collection):
    try:
        if collection.get("total_messages") and collection.get("md_path"):
            source = Path(collection["md_path"])
            proposals = analyze_wechat_log(source)
            if proposals.get("ok"):
                atomic_write_json(wechat_proposals_path(source), proposals)
            else:
                LOGGER.info("Scheduled proposal analysis could not obtain model output.")
    finally:
        refresh_brief()


class WorkbenchHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during send_json: %s", self.path)

    def read_body_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def trusted_local(self):
        hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = self.headers.get("Origin")
        return (self.is_loopback_client() and self.headers.get("Host") in hosts
                and (origin is None or origin in {"http://" + host for host in hosts}))

    def is_loopback_client(self) -> bool:
        return self.client_address[0] in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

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
        with CACHE_LOCK:
            for msg in SYNC_ERRORS.values():
                if msg and msg not in warnings:
                    warnings.append(msg)
        self.send_json(200, {
            "ok": True,
            "remote_refreshing": bool(REMOTE_REFRESH_STATE.get("refreshing")),
            "revision": int(REMOTE_REFRESH_STATE.get("revision") or 0),
            "google_synced_at": google_ts,
            "drive_sync": dict(DRIVE_SYNC_STATUS),
            "source_sync": dict(SOURCE_SYNC_STATUS),
            "warnings": warnings,
        })

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if COMMERCIAL and not self.trusted_local():
            self.send_json(403, {"error": "Use the installation's loopback address."})
            return
        if COMMERCIAL and parsed.path == "/api/setup":
            self.send_json(200, onboarding_status())
            return
        if COMMERCIAL and parsed.path == "/api/setup/google-callback":
            connected = finish_google(urllib.parse.parse_qs(parsed.query))
            self.send_response(303)
            self.send_header("Location", "/?google=" + ("connected" if connected else "local"))
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if connected:
                CALENDARS.clear()
                trigger_remote_refresh_async(include_drive=False)
            return
        if parsed.path == "/api/health":
            self.send_json(200, {"ok": True, "mode": WORKBENCH_MODE, "port": PORT, "port_source": PORT_SOURCE})
            return
        if parsed.path == "/api/sync/status":
            self.handle_sync_status()
            return
        if parsed.path == "/api/overview":
            qs = urllib.parse.parse_qs(parsed.query)
            force = qs.get("refresh", ["0"])[0] == "1"
            local_only = qs.get("local_only", ["0"])[0] == "1"
            try:
                self.send_json(200, build_overview(force_refresh=force, local_only=local_only))
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                LOGGER.debug("Client disconnected during /api/overview")
            except Exception as exc:
                LOGGER.exception("build_overview failed")
                self.send_json(500, {"error": str(exc)})
            return
        if parsed.path == "/api/wechat/recent-logs":
            self.handle_wechat_recent_logs()
            return
        if parsed.path == "/api/attachments/bindings":
            qs = urllib.parse.parse_qs(parsed.query)
            raw_status = (qs.get("status", [""])[0] or "").strip()
            statuses = [s for s in re.split(r"[,\s]+", raw_status) if s]
            try:
                limit = int(qs.get("limit", ["200"])[0] or 200)
            except ValueError:
                limit = 200
            payload = list_binding_entries(statuses=statuses or None, limit=limit)
            payload["ok"] = True
            self.send_json(200, payload)
            return
        if parsed.path == "/api/dispatch/history":
            qs = urllib.parse.parse_qs(parsed.query)
            pid = (qs.get("project_id", [""])[0] or "").strip() or None
            self.send_json(200, {"ok": True, "items": read_dispatch_history(project_id=pid)})
            return
        if parsed.path == "/api/orca/status":
            self.send_json(200, get_orca_status(force=True))
            return
        if parsed.path == "/api/orca/models":
            qs = urllib.parse.parse_qs(parsed.query)
            force = qs.get("refresh", ["0"])[0] == "1"
            try:
                self.send_json(200, get_orca_model_catalog(force=force))
            except Exception as exc:
                LOGGER.exception("get_orca_model_catalog failed")
                self.send_json(500, {"error": f"读取模型目录失败：{exc}"})
            return
        if parsed.path == "/api/orca/dispatch-status":
            qs = urllib.parse.parse_qs(parsed.query)
            pid = qs.get("project_id", [""])[0]
            dispatch_id = qs.get("dispatch_id", [""])[0]
            if not pid or not dispatch_id:
                self.send_json(400, {"error": "project_id and dispatch_id are required"})
                return
            status, payload = read_orca_dispatch(pid, dispatch_id)
            self.send_json(status, payload)
            return

        rel = parsed.path.lstrip("/") or "index.html"
        target = (STATIC_DIR / rel).resolve()
        if not target.is_relative_to(STATIC_DIR.resolve()) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        if COMMERCIAL and rel == "index.html":
            content = content.replace(b"<body>", b'<body data-commercial="true">', 1)
        try:
            self.send_response(200)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            LOGGER.debug("Client disconnected during static send: %s", self.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if COMMERCIAL and not self.trusted_local():
            self.send_json(403, {"error": "Use the installation's loopback address."})
            return
        if COMMERCIAL and self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Expected application/json."})
            return
        if COMMERCIAL and (parsed.path.startswith("/api/setup/") or parsed.path == "/api/update"):
            self.handle_installation_request(parsed.path)
            return
        test_allowed = {
            "/api/projects/upsert", "/api/categories/upsert", "/api/dispatch/log",
            "/api/dispatch/orca", "/api/attachments/upload",
            "/api/attachments/bindings/apply", "/api/attachments/bindings/rollback",
        }
        # 本地预览调试时允许直接生成提示词（不写 Drive、不发外部消息）
        if os.environ.get("WORKBENCH_TEST_ALLOW_LLM", "").strip() == "1":
            test_allowed.add("/api/llm/generate-prompt")
        if COMMERCIAL:
            test_allowed.add("/api/llm/generate-prompt")
        if TEST_MODE and parsed.path not in test_allowed:
            self.send_json(403, {"error": "该操作在隔离测试实例中不可用。"})
            return
        try:
            body = self.read_body_json()
        except Exception as exc:
            self.send_json(400, {"error": f"Invalid JSON: {exc}"})
            return

        if parsed.path == "/api/projects/upsert":
            self.handle_project_upsert(body)
        elif parsed.path == "/api/categories/upsert":
            self.handle_category_upsert(body)
        elif parsed.path == "/api/tasks/complete":
            self.handle_task_complete(body)
        elif parsed.path == "/api/llm/generate-prompt":
            self.handle_generate_prompt(body)
        elif parsed.path == "/api/llm/chat":
            self.handle_llm_chat(body)
        elif parsed.path == "/api/llm/parse-text-proposals":
            self.handle_parse_text_proposals(body)
        elif parsed.path == "/api/dispatch/orca":
            if COMMERCIAL and not onboarding_settings().get("orca"):
                status, payload = 400, {"error": "请在配置向导中启用 Orca，或复制提示词。"}
            else:
                status, payload = send_orca_dispatch(body)
            self.send_json(status, payload)
        elif parsed.path == "/api/dispatch/log":
            self.handle_dispatch_log(body)
        elif parsed.path == "/api/source/update":
            self.handle_source_update(body)
        elif parsed.path == "/api/brief/refresh":
            self.handle_brief_refresh()
        elif parsed.path == "/api/handoff/save":
            self.handle_handoff_save(body)
        elif parsed.path == "/api/attachments/upload":
            self.handle_attachment_upload(body)
        elif parsed.path == "/api/attachments/link-local":
            self.handle_attachment_link_local(body)
        elif parsed.path == "/api/attachments/bindings/apply":
            self.handle_attachment_binding_apply(body)
        elif parsed.path == "/api/attachments/bindings/rollback":
            self.handle_attachment_binding_rollback(body)
        elif parsed.path == "/api/system/pick-folder":
            self.handle_system_pick_folder()
        elif parsed.path == "/api/system/pick-files":
            self.handle_system_pick_files()
        elif parsed.path == "/api/system/open-path":
            self.handle_system_open_path(body)
        elif parsed.path == "/api/collect/wechat":
            self.handle_collect_wechat()
        elif parsed.path == "/api/wechat/analyze-proposals":
            self.handle_wechat_analyze_proposals(body)
        elif parsed.path == "/api/wechat/adopt-proposals":
            self.handle_wechat_adopt_proposals(body)
        else:
            self.send_json(404, {"error": "Unknown API endpoint"})

    def handle_installation_request(self, path):
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Expected application/json."})
            return
        try:
            if not 0 < int(self.headers.get("Content-Length", "0")) <= 65536:
                raise ValueError("Invalid request size.")
            body = self.read_body_json()
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            action = path.rsplit("/", 1)[-1]
            if action == "update":
                if TEST_MODE:
                    self.send_json(200, {"available": False})
                    return
                import updater
                try:
                    result = updater.check(INSTALL_DIR, stage=body.get("stage") is True,
                                           daily=body.get("daily") is True)
                except (OSError, ValueError) as exc:
                    if body.get("daily") is not True:
                        raise
                    # 每日静默检查属于尽力而为，源不可达时降级为无更新，不报错。
                    result = {"available": False, "source_error": str(exc)[:200]}
            elif action == "google":
                result = begin_google(body)
            elif action == "install-wechat-collector":
                result = install_wechat_collector(
                    dry_run=TEST_MODE or os.environ.get("WORKBENCH_INSTALL_DRY_RUN") == "1")
            elif action == "detect-agents":
                result = detect_agents()
            elif action == "install-skill":
                result = install_skill(str(body.get("target_root") or ""))
            else:
                result = save_step(action, body)
            self.send_json(200, {"ok": True, **result})
        except (ValueError, TypeError, AttributeError, OSError, KeyError):
            self.send_json(400, {"error": "操作失败。请核对配置、服务授权或网络连接。"})

    def handle_wechat_recent_logs(self) -> None:
        logs: List[Dict[str, Any]] = []
        if WECHAT_DIR.exists():
            files = sorted(
                [p for p in WECHAT_DIR.glob("*_wechat_raw.md") if p.is_file() and "zhaoqing" not in str(p).lower()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:5]
            for f in files:
                st = f.stat()
                logs.append({
                    "filename": f.name,
                    "md_path": str(f),
                    "size_bytes": st.st_size,
                    "mtime": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "proposals_ready": COMMERCIAL and wechat_proposals_path(f).is_file(),
                })
        self.send_json(200, {"ok": True, "logs": logs})

    def handle_system_pick_folder(self) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        self.send_json(200, pick_folder_dialog())

    def handle_system_pick_files(self) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        self.send_json(200, pick_files_dialog())

    def handle_system_open_path(self, body: Dict[str, Any]) -> None:
        if not self.is_loopback_client():
            self.send_json(403, {"error": "Loopback only"})
            return
        raw_path = (body.get("path") or "").strip()
        if not raw_path:
            self.send_json(400, {"error": "path is required"})
            return
        res = open_in_explorer(raw_path)
        self.send_json(res.pop("status", 200), res)

    def handle_attachment_binding_rollback(self, body: Dict[str, Any]) -> None:
        run_id = (body.get("run_id") or "").strip()
        preview = body.get("preview") is True
        with STATE_LOCK:
            res = rollback_run(
                run_id=run_id,
                preview=preview,
                sync_callback=sync_projects_to_drive_async,
            )
        self.send_json(200 if res.get("ok") else 400, res)

    def handle_attachment_binding_apply(self, body: Dict[str, Any]) -> None:
        pid = (body.get("project_id") or "").strip()
        sha = (body.get("sha256") or "").strip()
        local_path = (body.get("local_path") or "").strip()
        if not pid or not (sha or local_path):
            self.send_json(400, {"error": "project_id 与 sha256/local_path 至少各填一项"})
            return
        with STATE_LOCK:
            res = apply_manual_binding(
                project_id=pid,
                sha256=sha,
                local_path=local_path,
                sync_callback=sync_projects_to_drive_async,
            )
        self.send_json(200 if res.get("ok") else 400, res)

    def handle_attachment_link_local(self, body: Dict[str, Any]) -> None:
        pid = (body.get("project_id") or "COMMON").strip()
        files = body.get("files")
        if not isinstance(files, list) or not files:
            self.send_json(400, {"error": "files list is required"})
            return

        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        idx_path = MANUAL_UPLOADS_DIR / "_index.json"
        added: List[Dict[str, Any]] = []
        suggested_workspace = ""

        with STATE_LOCK:
            idx_doc = load_json(idx_path) if idx_path.exists() else {"items": []}
            items = list(idx_doc.get("items") or [])
            for fobj in files:
                if not isinstance(fobj, dict):
                    continue
                lp = str(fobj.get("local_path") or "").strip()
                if not lp or not Path(lp).exists():
                    continue
                fname = str(fobj.get("filename") or Path(lp).name)
                if not suggested_workspace:
                    suggested_workspace = str(Path(lp).parent)
                aid = compute_att_id(fname, "本机原路径", now_str, lp)
                entry = {
                    "att_id": aid,
                    "filename": fname,
                    "chat": "本机原路径",
                    "sender": "Boss",
                    "time": now_str,
                    "local_path": lp,
                    "size_bytes": Path(lp).stat().st_size if Path(lp).is_file() else 0,
                    "project_id": pid,
                    "source": "local_link",
                }
                items = [it for it in items if str(it.get("local_path") or "").strip().lower() != lp.lower()]
                items.insert(0, entry)
                added.append(entry)

            if not added:
                self.send_json(400, {"error": "没有有效存在的本地文件"})
                return

            idx_doc["items"] = items
            atomic_write_json(idx_path, idx_doc)

            if pid and pid != "COMMON":
                doc = load_json(PROJECTS_JSON)
                target = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
                if target:
                    atts = target.setdefault("attachments", [])
                    for entry in added:
                        lp = entry["local_path"]
                        if lp not in atts and entry["att_id"] not in atts:
                            atts.append(lp)
                    if not (target.get("workspace_dir") or "").strip() and suggested_workspace:
                        target["workspace_dir"] = suggested_workspace
                        if not (target.get("local_file_path") or "").strip():
                            target["local_file_path"] = suggested_workspace
                    else:
                        suggested_workspace = ""
                    doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                    atomic_write_json(PROJECTS_JSON, doc)
                    PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")
                    sync_projects_to_drive_async()

        self.send_json(200, {"ok": True, "added": added, "suggested_workspace_dir": suggested_workspace})

    def handle_attachment_upload(self, body: Dict[str, Any]) -> None:
        raw_name = (body.get("filename") or "").strip()
        b64_data = (body.get("content_base64") or "").strip()
        pid = (body.get("project_id") or "COMMON").strip()
        if not raw_name or not b64_data:
            self.send_json(400, {"error": "filename and content_base64 are required"})
            return
        if "," in b64_data and b64_data.startswith("data:"):
            b64_data = b64_data.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64_data)
        except Exception as exc:
            self.send_json(400, {"error": f"Base64 解码失败: {exc}"})
            return

        safe_pid = re.sub(r"[^A-Za-z0-9_-]", "", pid) or "COMMON"
        safe_name = Path(raw_name).name.replace("\x00", "")
        dest_dir = MANUAL_UPLOADS_DIR / safe_pid
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / safe_name
        dest_path.write_bytes(raw_bytes)

        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        aid = compute_att_id(safe_name, "手动上传", now_str, str(dest_path))
        entry = {
            "att_id": aid,
            "filename": safe_name,
            "chat": "手动上传",
            "sender": "Boss",
            "time": now_str,
            "local_path": str(dest_path),
            "size_bytes": len(raw_bytes),
            "project_id": pid,
        }

        with STATE_LOCK:
            idx_path = MANUAL_UPLOADS_DIR / "_index.json"
            idx_doc = load_json(idx_path) if idx_path.exists() else {"items": []}
            items = [
                it for it in (idx_doc.get("items") or [])
                if not (it.get("filename") == safe_name and it.get("local_path") == str(dest_path))
            ]
            items.insert(0, entry)
            idx_doc["items"] = items
            atomic_write_json(idx_path, idx_doc)

            if pid and pid != "COMMON":
                doc = load_json(PROJECTS_JSON)
                target = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
                if target:
                    atts = target.setdefault("attachments", [])
                    if str(dest_path) not in atts and safe_name not in atts:
                        atts.append(str(dest_path))
                        doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                        atomic_write_json(PROJECTS_JSON, doc)
                        PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")
                        sync_projects_to_drive_async()

        self.send_json(200, {"ok": True, "attachment": entry})

    def handle_category_upsert(self, body: Dict[str, Any]) -> None:
        action = body.get("action", "create")
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            cats = [dict(c) for c in get_categories(doc)]
            cid = (body.get("id") or "").strip()

            if action == "create":
                name = (body.get("name") or "").strip()
                if not name:
                    self.send_json(400, {"error": "分类名称不能为空"})
                    return
                if not cid:
                    cid = f"cat_{int(time.time()) % 100000}"
                if any(c["id"] == cid or c["name"] == name for c in cats):
                    self.send_json(400, {"error": "分类已存在"})
                    return
                cats.append({
                    "id": cid,
                    "name": name,
                    "color": (body.get("color") or "#475569").strip(),
                })
            elif action == "rename":
                name = (body.get("name") or "").strip()
                target = next((c for c in cats if c["id"] == cid), None)
                if not target or not name:
                    self.send_json(400, {"error": "找不到分类或名称为空"})
                    return
                target["name"] = name
            elif action == "delete":
                if len(cats) <= 1:
                    self.send_json(400, {"error": "至少保留一个分类"})
                    return
                cats = [c for c in cats if c["id"] != cid]
                fallback_cid = "workbench" if any(c["id"] == "workbench" for c in cats) else cats[0]["id"]
                for p in doc.get("projects", []):
                    if p.get("category") == cid:
                        p["category"] = fallback_cid
            else:
                self.send_json(400, {"error": f"Unsupported action: {action}"})
                return

            doc["categories"] = cats
            doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
            atomic_write_json(PROJECTS_JSON, doc)
            PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")

        sync_projects_to_drive_async()
        self.send_json(200, {"ok": True, "categories": cats})

    def handle_project_upsert(self, body: Dict[str, Any]) -> None:
        action = body.get("action", "update")
        actor = (body.get("actor") or "user").strip().lower()
        coerced_to_verify = False
        sync_source_target: Optional[Dict[str, Any]] = None
        sync_due_pending = False
        sync_time_pending = False
        sync_location_pending = False
        saved_project_copy: Optional[Dict[str, Any]] = None
        deleted_id: Optional[str] = None
        updated_at = ""
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            categories = get_categories(doc)
            doc["categories"] = categories
            projects = doc.setdefault("projects", [])
            pid = (body.get("id") or "").strip()

            if action == "create_from_source":
                kind = (body.get("kind") or "").strip()
                item_id = (body.get("item_id") or "").strip()
                container_id = (body.get("container_id") or "").strip()
                source_name = (body.get("source_name") or "").strip()
                summary = (body.get("summary") or "").strip()
                if not kind or not item_id or not summary:
                    self.send_json(400, {"error": "kind, item_id and summary are required"})
                    return

                existing = next(
                    (
                        p for p in projects
                        if p.get("status") not in {"archived", "deprecated"}
                        and isinstance(p.get("linked_source"), dict)
                        and p["linked_source"].get("kind") == kind
                        and p["linked_source"].get("item_id") == item_id
                    ),
                    None,
                )
                if existing:
                    self.send_json(200, {
                        "ok": True,
                        "id": existing["id"],
                        "already_exists": True,
                        "project": json.loads(json.dumps(existing, ensure_ascii=False)),
                    })
                    return

                raw_notes = (body.get("notes") or "").strip()
                parsed = parse_structured_notes(raw_notes)
                pid = f"CARD-{int(time.time()) % 100000}"
                due_at = (body.get("due_at") or "").strip() or None
                location = (body.get("location") or "").strip()
                lp_val = (body.get("workspace_dir") or body.get("local_file_path") or parsed.get("local_file_path") or "").strip()
                new_item = {
                    "id": pid,
                    "category": map_source_to_category(source_name, categories),
                    "name": summary,
                    "status": "in_progress",
                    "background": parsed["background"],
                    "goal": parsed["goal"],
                    "completed": parsed["progress"],
                    "next_actions": [parsed["goal"]] if parsed["goal"] else [],
                    "blockers": parsed["blockers"],
                    "workspace_dir": (body.get("workspace_dir") or (lp_val if lp_val and Path(lp_val).is_dir() else "")).strip(),
                    "local_file_path": lp_val,
                    "linked_source": {
                        "kind": kind,
                        "item_id": item_id,
                        "container_id": container_id,
                        "source_name": source_name,
                        "due_at": due_at,
                        "location": location,
                        "last_remote_notes": raw_notes,
                    },
                    "attachments": [],
                    "owners": ["Boss", "Antigravity"],
                    "provenance": f"{'Google 日历' if kind == 'event' else 'Google Tasks'}·{source_name}",
                }
                new_item["action_graph"] = materialize_graph_from_legacy(new_item["next_actions"], new_item["blockers"])
                new_item["next_actions"], new_item["blockers"] = project_graph_to_legacy_fields(new_item["action_graph"])
                projects.insert(0, new_item)
                saved_project_copy = json.loads(json.dumps(new_item, ensure_ascii=False))
            elif action == "create":
                if not pid:
                    pid = f"TASK-{uuid.uuid4().hex[:10]}"
                existing = next((project for project in projects if project.get("id") == pid), None)
                if existing:
                    self.send_json(200, {"ok": True, "id": pid, "project": existing})
                    return
                ws_dir = str(body.get("workspace_dir") or "").strip()
                lp_val = str(body.get("local_file_path") or ws_dir).strip()
                new_item = {
                    "id": pid,
                    "category": body.get("category") or "workbench",
                    "name": (body.get("name") or "未命名事务").strip(),
                    "status": body.get("status") or "in_progress",
                    "background": (body.get("background") or "").strip(),
                    "goal": (body.get("goal") or "").strip(),
                    "completed": [str(x).strip() for x in body.get("completed", []) if str(x).strip()],
                    "next_actions": [str(x).strip() for x in body.get("next_actions", []) if str(x).strip()],
                    "blockers": [str(x).strip() for x in body.get("blockers", []) if str(x).strip()],
                    "workspace_dir": ws_dir,
                    "local_file_path": lp_val,
                    "linked_source": None,
                    "attachments": [str(x).strip() for x in body.get("attachments", []) if str(x).strip()],
                    "owners": body.get("owners") or ["Boss", "Antigravity"],
                    "provenance": body.get("provenance") or "Web 工作台新建",
                    "deadline_at": str(body.get("deadline_at") or "")[:10],
                }
                if COMMERCIAL and body.get("local_schedule") is True:
                    date = new_item["deadline_at"]
                    start = str(body.get("start_at") or date)
                    end = str(body.get("end_at") or "")
                    try:
                        dt.date.fromisoformat(date)
                        if start != date:
                            dt.datetime.fromisoformat(start)
                            if len(start) != 16 or not start.startswith(date + "T"):
                                raise ValueError("Invalid start time.")
                        if end:
                            dt.datetime.fromisoformat(end)
                            if len(end) != 16 or not end.startswith(date + "T"):
                                raise ValueError("Invalid end time.")
                    except ValueError:
                        self.send_json(400, {"error": "日期与时间"})
                        return
                    new_item["local_schedule"] = {
                        "kind": str(body.get("schedule_kind") or "event")[:20],
                        "start_at": start, "end_at": end, "location": ""}
                if isinstance(body.get("action_graph"), dict):
                    new_item["action_graph"] = normalize_action_graph(body["action_graph"])
                else:
                    new_item["action_graph"] = materialize_graph_from_legacy(new_item["next_actions"], new_item["blockers"])
                new_item["next_actions"], new_item["blockers"] = project_graph_to_legacy_fields(new_item["action_graph"])
                projects.insert(0, new_item)
                saved_project_copy = json.loads(json.dumps(new_item, ensure_ascii=False))
            else:
                target = next((p for p in projects if p.get("id") == pid), None)
                if not target:
                    self.send_json(404, {"error": f"Project not found: {pid}"})
                    return
                if action in {"dismiss_proposed", "delete"}:
                    projects[:] = [p for p in projects if p.get("id") != pid]
                    deleted_id = pid
                else:
                    if "name" in body and body["name"]:
                        target["name"] = body["name"].strip()
                    if "status" in body and body["status"]:
                        req_status = str(body["status"]).strip()
                        if actor == "agent" and req_status in {"done", "archived"}:
                            req_status = "needs_verification"
                            coerced_to_verify = True
                        target["status"] = req_status
                    if "category" in body and body["category"]:
                        target["category"] = body["category"]
                    if "background" in body and body["background"] is not None:
                        target["background"] = str(body["background"]).strip()
                    if "goal" in body and body["goal"] is not None:
                        target["goal"] = str(body["goal"]).strip()
                    if "workspace_dir" in body and body["workspace_dir"] is not None:
                        ws_val = str(body["workspace_dir"]).strip()
                        target["workspace_dir"] = ws_val
                        if "local_file_path" not in body:
                            target["local_file_path"] = ws_val
                    if "local_file_path" in body and body["local_file_path"] is not None:
                        target["local_file_path"] = str(body["local_file_path"]).strip()
                    if "completed" in body and isinstance(body["completed"], list):
                        target["completed"] = [str(x).strip() for x in body["completed"] if str(x).strip()]
                    if "action_graph" in body and isinstance(body["action_graph"], dict):
                        target["action_graph"] = normalize_action_graph(body["action_graph"])
                        target["next_actions"], target["blockers"] = project_graph_to_legacy_fields(target["action_graph"])
                    elif (("next_actions" in body and isinstance(body["next_actions"], list)) or
                          ("blockers" in body and isinstance(body["blockers"], list))):
                        graph = reconcile_legacy_updates_into_graph(
                            target.get("action_graph"),
                            next_actions=body.get("next_actions") if isinstance(body.get("next_actions"), list) else None,
                            blockers=body.get("blockers") if isinstance(body.get("blockers"), list) else None,
                            replace_next=isinstance(body.get("next_actions"), list),
                            replace_blockers=isinstance(body.get("blockers"), list),
                            fallback_next=target.get("next_actions"), fallback_blockers=target.get("blockers"),
                        )
                        target["action_graph"] = graph
                        target["next_actions"], target["blockers"] = project_graph_to_legacy_fields(graph)
                    if "attachments" in body and isinstance(body["attachments"], list):
                        target["attachments"] = [str(x).strip() for x in body["attachments"] if str(x).strip()]
                    if "add_progress" in body and body.get("add_progress"):
                        stamp = dt.datetime.now().strftime("%m-%d %H:%M")
                        target.setdefault("completed", []).append(f"{stamp} {body['add_progress'].strip()}")
                    if "deadline_at" in body:
                        target["deadline_at"] = str(body.get("deadline_at") or "").strip()[:10]
                    if isinstance(target.get("linked_source"), dict):
                        ls = target["linked_source"]
                        if ls.get("kind") == "task":
                            if "due_at" in body:
                                ls["due_at"] = str(body.get("due_at") or "").strip()[:10]
                                sync_due_pending = True
                            if "deadline_at" in body:
                                ls["deadline_at"] = target.get("deadline_at", "")
                        elif ls.get("kind") == "event":
                            if "start_at" in body or "due_at" in body:
                                raw_s = str(body.get("start_at") if "start_at" in body else body.get("due_at") or "").strip()
                                norm_s = _normalize_iso_datetime(raw_s)
                                if norm_s:
                                    ls["due_at"] = norm_s
                                    sync_time_pending = True
                            if "end_at" in body:
                                raw_e = str(body.get("end_at") or "").strip()
                                norm_e = _normalize_iso_datetime(raw_e)
                                if norm_e:
                                    ls["end_at"] = norm_e
                                    sync_time_pending = True
                            if "location" in body and body["location"] is not None:
                                new_loc = str(body["location"]).strip()
                                if new_loc != ls.get("location", ""):
                                    ls["location"] = new_loc
                                    sync_location_pending = True
                        eff_lp = (target.get("workspace_dir") or target.get("local_file_path") or "").strip()
                        ls["last_remote_notes"] = format_structured_notes(
                            target.get("background", ""),
                            target.get("goal", ""),
                            target.get("completed") or [],
                            target.get("blockers") or [],
                            local_file_path=eff_lp,
                            always_include_local_path=bool(eff_lp or "local_file_path" in target or "workspace_dir" in target),
                        )
                        ls["last_synced_at"] = time.time()
                        complete_pending = (
                            ls.get("kind") == "task"
                            and target.get("status") in {"done", "archived"}
                            and not ls.get("remote_completed")
                        )
                        if complete_pending:
                            ls["remote_completed"] = True
                        sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                        if complete_pending:
                            sync_source_target["linked_source"]["complete_remote_pending"] = True
                        if sync_due_pending:
                            sync_source_target["linked_source"]["sync_due_pending"] = True
                        if sync_time_pending:
                            sync_source_target["linked_source"]["sync_time_pending"] = True
                        if sync_location_pending:
                            sync_source_target["linked_source"]["sync_location_pending"] = True
                    saved_project_copy = json.loads(json.dumps(target, ensure_ascii=False))

            updated_at = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
            doc["updated_at"] = updated_at
            atomic_write_json(PROJECTS_JSON, doc)
            PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")

        sync_projects_to_drive_async()
        if not TEST_MODE and isinstance(saved_project_copy, dict):
            ls_saved = saved_project_copy.get("linked_source")
            if isinstance(ls_saved, dict) and ls_saved.get("item_id"):
                if ls_saved.get("kind") == "task" and saved_project_copy.get("status") in {"done", "archived"}:
                    patch_google_cache_task_complete(ls_saved["item_id"])
                else:
                    patch_google_cache_item_update(
                        ls_saved.get("kind", ""),
                        ls_saved["item_id"],
                        title=saved_project_copy.get("name"),
                        notes=ls_saved.get("last_remote_notes"),
                        due_at=ls_saved.get("due_at") if sync_due_pending else None,
                        start_at=ls_saved.get("due_at") if sync_time_pending else None,
                        end_at=ls_saved.get("end_at") if sync_time_pending else None,
                        location=ls_saved.get("location") if sync_location_pending else None,
                    )
        if sync_source_target:
            sync_source_back_async(sync_source_target)
        resp_payload: Dict[str, Any] = {
            "ok": True,
            "id": pid,
            "projects_updated_at": updated_at,
            "drive_sync": "syncing" if get_gdrive_bin() else "disabled",
            "source_sync": "syncing" if sync_source_target else "idle",
        }
        if saved_project_copy is not None:
            resp_payload["project"] = saved_project_copy
        if deleted_id is not None:
            resp_payload["deleted_id"] = deleted_id
        if coerced_to_verify:
            resp_payload["coerced_to_needs_verification"] = True
            resp_payload["notice"] = "已按验收规则自动设为待核验（done/archived 仅限 Boss 本人确认）"
        self.send_json(200, resp_payload)

    def handle_task_complete(self, body: Dict[str, Any]) -> None:
        if not google_tasks_available():
            self.send_json(409, {"error": "Google Tasks 未连接"})
            return
        list_id = body.get("list_id")
        task_id = body.get("task_id")
        if not list_id or not task_id:
            self.send_json(400, {"error": "list_id and task_id are required"})
            return
        rc, out, err = run_cmd([PYTHON_EXE, str(GTASKS_CLI), "complete", "--list", list_id, "--task-id", task_id], timeout=25)
        if rc != 0:
            self.send_json(500, {"error": (err or out).strip()})
            return

        updated_cards: List[str] = []
        updated_projects: List[Dict[str, Any]] = []
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            stamp = dt.datetime.now().strftime("%m-%d %H:%M")
            for p in doc.get("projects", []):
                if p.get("status") in {"archived", "deprecated"}:
                    continue
                ls = p.get("linked_source")
                if isinstance(ls, dict) and ls.get("kind") == "task" and ls.get("item_id") == task_id:
                    p["status"] = "done"
                    ls["remote_completed"] = True
                    ls["last_synced_at"] = time.time()
                    msg = f"{stamp} 已在左栏勾选完成 Google Task"
                    if msg not in p.setdefault("completed", []):
                        p["completed"].append(msg)
                    updated_cards.append(p["id"])
                    updated_projects.append(json.loads(json.dumps(p, ensure_ascii=False)))
            if updated_cards:
                doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                atomic_write_json(PROJECTS_JSON, doc)
                PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")

        if updated_cards:
            sync_projects_to_drive_async()

        patch_google_cache_task_complete(str(task_id))
        save_remote_cache_to_disk()
        self.send_json(200, {"ok": True, "updated_cards": updated_cards, "updated_projects": updated_projects})

    def handle_generate_prompt(self, body: Dict[str, Any]) -> None:
        pid = body.get("project_id")
        agents = [a for a in (body.get("agents") or []) if a in ALLOWED_AGENTS]
        if not agents:
            self.send_json(400, {"error": "请至少选择一个 Agent"})
            return
        lead_agent = body.get("lead_agent") or agents[0]
        if len(agents) > 1 and lead_agent not in agents:
            self.send_json(400, {"error": "多 Agent 协作必须指定其中一位作为主导 Agent"})
            return

        channel = body.get("channel") or "direct_chat"
        objective = body.get("objective") or ""
        blocked_skill_names = {n.lower() for n in channel_blocked_skills(channel)}

        doc = load_json(PROJECTS_JSON)
        project = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
        if not project:
            self.send_json(404, {"error": f"Project not found: {pid}"})
            return

        raw_selected_ids = body.get("selected_node_ids")
        if raw_selected_ids is not None and not isinstance(raw_selected_ids, list):
            self.send_json(400, {"error": "selected_node_ids must be a list"})
            return
        selected_ids = [str(x).strip() for x in (raw_selected_ids or []) if str(x).strip()]
        plan_mode = bool(body.get("plan_mode"))
        project, scope_meta, scope_error = build_scoped_dispatch_context(project, selected_ids)
        if scope_error:
            self.send_json(400, {"error": scope_error})
            return
        assert project is not None

        all_skills = load_local_skills()
        skill_name_set = {s["name"] for s in all_skills}
        candidate_skills, fallback_skills = prefilter_skills(project, objective, all_skills, limit=14, channel=channel, scope_meta=scope_meta)

        all_atts = load_all_attachments()
        if isinstance(body.get("attachments"), list):
            selected_refs = {str(x).strip() for x in body["attachments"] if str(x).strip()}
        else:
            selected_refs = set(project.get("attachments") or [])
        matched_atts = resolve_selected_attachments(all_atts, selected_refs)

        profile_snip = USER_PROFILE_MD.read_text(encoding="utf-8", errors="replace")[:2200] if USER_PROFILE_MD.exists() else ""
        routing_snip = AGENT_ROUTING_MD.read_text(encoding="utf-8", errors="replace")[:3200] if AGENT_ROUTING_MD.exists() else ""
        task_type = str(body.get("task_type") or "").strip()
        if COMMERCIAL:
            matrix = routing_all() if not task_type else routing_for(task_type, bool(scope_meta))
        else:
            matrix = ""
        if matrix:
            routing_snip = matrix
        skill_catalog = [{"name": s["name"], "desc": s["description"][:180]} for s in candidate_skills]
        att_refs = [
            {
                "filename": a["filename"],
                "chat": a["chat"],
                "time": a["time"],
                "local_path": a.get("local_path", ""),
            }
            for a in matched_atts
        ]
        fallback = build_fallback_dispatch_prompt(project, agents, lead_agent, objective, att_refs, fallback_skills, channel, scope_meta=scope_meta, plan_mode=plan_mode)
        if matrix:
            fallback += "\n\n【分工偏好】\n" + matrix
        if COMMERCIAL:
            prompt_template = INSTALL_DIR / "config/dispatch_prompt.md"
            if prompt_template.is_file():
                fallback += "\n\n【交付与验收】\n" + prompt_template.read_text(encoding="utf-8")[:3000]

        has_local = any(a in LOCAL_AGENTS for a in agents)
        has_web = any(a in WEB_AGENTS for a in agents)
        ws_dir = (project.get("workspace_dir") or "").strip()
        ws_instr = (
            f"6. **工作区与产出落盘规则**：本任务指定工作区目录为 `{ws_dir}`，必须在提示词中要求本机 Agent 直接在此目录内工作，所有新生成的产出直接保存到该目录，严禁将产出写入 `02_inbox/`。\n"
            if ws_dir and has_local
            else ""
        )
        writeback_port = PORT if COMMERCIAL else 18765
        writeback_instr = (
            f"本任务包含本机 Agent，必须在提示词末尾要求其完成后调用 `workbench-ops` Skill（或直接 POST `http://127.0.0.1:{writeback_port}/api/projects/upsert`，带入 `\"id\": \"{pid}\"`、`\"action\": \"update\"`、`\"actor\": \"agent\"`、`\"status\": \"needs_verification\"`）写回 `add_progress` / `next_actions` / `blockers`；严禁 Agent 擅自改为 `done`（已完成）或 `archived`（已归档），这两个结束状态必须留给 Boss 验收。"
            if has_local
            else f"本任务仅含网页端 Agent，必须在提示词末尾附上固定回执模板 `[回执｜卡片ID：{pid}｜Agent：{lead_agent}]`（含 `- 本次进展：`、`- 下一步：`、`- 卡点：`、`- 产出正文：`），方便 Boss 粘贴回填。"
        )
        if scope_meta and has_local:
            writeback_instr += "\n- **范围写回约束**：写回进展时仅记录本次选定步骤的完成情况，切勿覆盖或清空卡片上其他未派发步骤。"
        local_att_instr = (
            "若「已勾选参考附件」列表非空，**必须在提示词正文中明确列出每一份已勾选附件的文件名、来源会话与 `local_path` 本机绝对路径**（提示本机 Agent 直接读取原件，**不需要输出附件摘要**）；"
            if has_local
            else "若「已勾选参考附件」列表非空，**必须在提示词正文中列出每一份已勾选附件的文件名、来源会话与 `local_path`（供 Boss 手动上传网页端用，不需要输出附件摘要）**；"
        )
        if channel == "orca":
            channel_rule = (
                f"面向 Orca 本地直发执行：Orca 将在工作区原路径拉起**主导 Agent {lead_agent}** 执行本提示词"
                "（无需 @ 前缀，提示词即该 Agent 的初始指令）"
            )
            channel_constraint = (
                f"- **Orca 通道约束（极其重要）**：本提示词由 Orca 直发给主导 Agent **{lead_agent}** 在工作区执行，"
                f"多 Agent 协作只能写成在同一工作区内调用 `orchestration` / `orca-cli` Skill 派生 worker，并由 **{lead_agent}** 汇总验收。"
            )
            collab_rule = (
                f"多 Agent 硬规则：以 **{lead_agent}** 为 Orca 直发的主导 Agent，负责拆分、汇总与最终写回；"
                "其余成员仅作能力提示，不得写成群聊 @ 唤醒流程。"
                if len(agents) > 1
                else "单 Agent 清晰交付。"
            )
        elif channel == "direct_chat":
            channel_rule = "面向本机 Agent 聊天框直接发送（不需要加 @ 前缀，可直接引用工作区与本机路径）"
            channel_constraint = "- 不得出现群聊 @ 唤醒流程。"
            collab_rule = (
                f"多 Agent 硬规则：指定 **{lead_agent}** 为主导 Agent，负责汇总验收与最终写回；"
                "非主导成员不越权改总状态，引用他 Agent 报告须标 `[他 Agent 报告]`。"
                if len(agents) > 1
                else "单 Agent 清晰交付。"
            )
        else:
            channel_rule = "面向网页端粘贴，结构清晰"
            channel_constraint = "- 面向网页端，不要出现群聊 @ 唤醒流程。"
            collab_rule = (
                f"多 Agent 硬规则：指定 **{lead_agent}** 为主导 Agent，负责汇总验收与最终写回。"
                if len(agents) > 1
                else "单 Agent 清晰交付。"
            )

        project_for_llm = dict(project)
        if isinstance(project_for_llm.get("linked_source"), dict):
            ls_clean = dict(project_for_llm["linked_source"])
            ls_clean.pop("last_remote_notes", None)
            project_for_llm["linked_source"] = ls_clean
        if not scope_meta:
            graph = project_for_llm.pop("action_graph", None)
            if isinstance(graph, dict):
                project_for_llm["action_summary"] = format_graph_summary(graph)

        scope_rule = (
            "0. **\u4e25\u683c\u9650\u5b9a\u8303\u56f4\uff08\u6700\u9ad8\u4f18\u5148\u7ea7\u7ea2\u7ebf\uff09**\uff1a\u672c\u6b21\u4ec5\u6d3e\u53d1\u753b\u5e03\u4e2d\u52fe\u9009\u7684\u300cselected_steps\u300d\u3002\u4f60\u5fc5\u987b\u4e25\u683c\u53ea\u56f4\u7ed5 selected_steps\u3001selected_relations \u4e0e\u5bf9\u5e94\u5835\u70b9\u751f\u6210\u4efb\u52a1\u76ee\u6807\u3001\u6267\u884c\u6b65\u9aa4\u4e0e\u4ea4\u4ed8\u7269\uff0c\u4e25\u7981\u865a\u6784\u3001\u6269\u5c55\u6216\u5939\u5e26\u5361\u7247\u4e0b\u4efb\u4f55\u672a\u9009\u4e2d\u7684\u5176\u4ed6\u6b65\u9aa4\uff1b\u5e76\u5728\u8f93\u51fa\u63d0\u793a\u8bcd\u4e2d\u4fdd\u7559\u660e\u786e\u7684\u300c\u4ec5\u5b8c\u6210\u9009\u5b9a\u6b65\u9aa4\uff0c\u4e25\u7981\u8d8a\u754c\u5904\u7406\u5176\u4ed6\u672a\u6d3e\u53d1\u6b65\u9aa4\u300d\u8fb9\u754c\u58f0\u660e\u3002\n"
            if scope_meta else ""
        )
        scope_objective = objective or ("\u4e25\u683c\u53ea\u56f4\u7ed5 selected_steps \u63a8\u8fdb\u5e76\u4ea4\u4ed8\u7ed3\u679c" if scope_meta else "\u6309\u5f53\u524d\u76ee\u6807\u4e0e\u4e0b\u4e00\u6b65\u52a8\u4f5c\u63a8\u8fdb")

        plan_rule = (
            "0b. **Plan 先行模式（核心约束）**：当前已开启 Plan 模式。在提示词标题行之后、正文最开头，必须输出严格声明：\n"
            "> ⚠️ **【执行约束：Plan 先行模式】**：先做 Plan，人工审批通过后再正式执行；在方案获批前严禁擅自修改文件、提交代码或调用任何产生实际副作用的操作。\n"
            "并在各章节中要求 Agent 首先输出完整分析与实施方案供 Boss 审批确认。\n"
            if plan_mode else ""
        )

        meta_prompt = f"""你是高梓凯（Boss）的个人工作台任务编排助手。请根据下方真实数据，**只输出一个合法 JSON 对象**，结构严格为：
{{"selected_skills": ["skill1", "skill2"], "prompt": "最终可直接发送的中文任务提示词"}}

编排要求（极其重要，务必逐条遵守）：
{scope_rule}{plan_rule}1. **严格按下方【标准模板骨架】完整输出**：`prompt` 必须保留 `【任务派单｜...】` 标题行以及 `一、`、`二、`、`三、`、`四、`、`五、`（含权限边界与写回/回执规范）完整五段结构，结合 Boss 补充指令与事务内容逐条细化；**严禁压缩成几句话的一段摘要，严禁删减任何章节！**
2. **精准挑选 Skills**：从「候选 Skills 目录」中按语义严格挑选 0～4 个真正相关的 Skill 名称放入 `selected_skills`（宁缺毋滥，严禁硬凑无关领域的 Skill！），并在 `四、建议关联 Skills` 中写出对应 Skill 名称与适用用途。本通道候选目录已按通道过滤，**禁止挑选目录外的 Skill，禁止建议与本通道无关的 Skill**。
3. **多 Agent 协作分工**：严格参照下面 `AGENT_ROUTING` 能力矩阵为选定 Agent（{agents}）分配各自子任务：
   - {channel_rule}
   - {collab_rule}
   - {channel_constraint}
   - {"网页端限制提醒：ChatGPT 网页端与 Muse 无法读取本机文件与聊天附件，图片/PPT/文档原件须由 Boss 在网页端手动上传。" if has_web else ""}
4. **Boss 权限边界**：明确写明「仅 **对外发送 / 付款 / 正式提交** 三件事须先由 Boss 本人确认；其余检索、分析、草稿、表格、代码与状态整理，接到指令后直接开做，无需请示确认。」
5. **附件与写回**：{local_att_instr}{writeback_instr}
6. **严禁编造**：不要编造未出现的路径、人名或数字。
{ws_instr}
【标准模板骨架（`prompt` 必须以此结构展开，不可省略章节）】：
---
{fallback}
---

事务 JSON：
{json.dumps(project_for_llm, ensure_ascii=False, indent=2)}

Boss 补充指令：{scope_objective}
目标通道：{channel}
选定 Agent：{agents}（主导：{lead_agent}）

已勾选参考附件（含本机路径）：
{json.dumps(att_refs, ensure_ascii=False)}

候选 Skills 目录（已初筛 Top {len(skill_catalog)}）：
{json.dumps(skill_catalog, ensure_ascii=False)}

多 Agent 路由规范（AGENT_ROUTING）：
{routing_snip}

用户画像核心摘录：
{profile_snip}"""

        if body.get("local") is True or (COMMERCIAL and body.get("online") is not True):
            ok, llm_out, model_used = False, "已选择本地提示词", ""
        elif COMMERCIAL:
            ok, llm_out, model_used = generate_for_route(task_type or "organize", meta_prompt)
        else:
            ok, llm_out, model_used = call_llm_with_meta(meta_prompt, timeout=110, prefer_model="deepseek-v4.1-flash-1017")
        if ok:
            parsed_prompt = llm_out
            selected_skills = [s["name"] for s in fallback_skills]
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", llm_out.strip(), flags=re.MULTILINE).strip()
            obj = None
            try:
                obj = json.loads(cleaned)
            except Exception:
                m = re.search(r"\{[\s\S]*\}", cleaned)
                if m:
                    try:
                        obj = json.loads(m.group(0))
                    except Exception:
                        obj = None
            if isinstance(obj, dict) and isinstance(obj.get("prompt"), str) and obj["prompt"].strip():
                parsed_prompt = obj["prompt"].strip()
                if isinstance(obj.get("selected_skills"), list):
                    selected_skills = [
                        str(x).strip()
                        for x in obj["selected_skills"]
                        if str(x).strip() in skill_name_set and str(x).strip().lower() not in blocked_skill_names
                    ][:5]

            # 结构保底：若模型偷懒压缩成几句话，用其选中的 Skills 重建标准五段式模板
            if not ("一、" in parsed_prompt and "二、" in parsed_prompt and len(parsed_prompt) >= 200):
                skill_by_name = {s["name"]: s for s in all_skills}
                chosen_objs = [skill_by_name[n] for n in selected_skills if n in skill_by_name] or fallback_skills
                parsed_prompt = build_fallback_dispatch_prompt(
                    project, agents, lead_agent, objective, att_refs, chosen_objs, channel, scope_meta=scope_meta, plan_mode=plan_mode
                )
            parsed_prompt = sanitize_prompt_for_channel(parsed_prompt, channel)
            selected_skills = [n for n in selected_skills if n.lower() not in blocked_skill_names]
            if not parsed_prompt.strip():
                parsed_prompt = sanitize_prompt_for_channel(
                    build_fallback_dispatch_prompt(project, agents, lead_agent, objective, att_refs, fallback_skills, channel, scope_meta=scope_meta, plan_mode=plan_mode),
                    channel,
                )
                selected_skills = [s["name"] for s in fallback_skills]
            if plan_mode and ("先做 Plan" not in parsed_prompt and "人工审批通过后再正式执行" not in parsed_prompt):
                plan_banner = "> ⚠️ **【执行约束：Plan 先行模式】**：先做 Plan，人工审批通过后再正式执行；在方案获批前严禁擅自修改文件、提交代码或调用任何产生实际副作用的操作。"
                lines = parsed_prompt.splitlines()
                if lines and lines[0].startswith("【任务派单"):
                    lines.insert(1, "\n" + plan_banner + "\n")
                    parsed_prompt = "\n".join(lines)
                else:
                    parsed_prompt = plan_banner + "\n\n" + parsed_prompt
            self.send_json(200, {
                "ok": True,
                "mode": "gemini_cli",
                "model_used": model_used or "LLM",
                "matched_skills": selected_skills,
                "matched_attachments": att_refs,
                "prompt": parsed_prompt,
                "plan_mode": plan_mode,
                "scoped": bool(scope_meta),
                "scoped_node_ids": scope_meta.get("node_ids", []) if scope_meta else [],
                "scoped_node_texts": [n.get("text", "") for n in scope_meta.get("nodes", [])] if scope_meta else [],
            })
        else:
            self.send_json(200, {
                "ok": True,
                "mode": "fallback",
                "model_used": "本地标准模板",
                "matched_skills": [s["name"] for s in fallback_skills],
                "matched_attachments": att_refs,
                "prompt": sanitize_prompt_for_channel(fallback, channel),
                "plan_mode": plan_mode,
                "scoped": bool(scope_meta),
                "scoped_node_ids": scope_meta.get("node_ids", []) if scope_meta else [],
                "scoped_node_texts": [n.get("text", "") for n in scope_meta.get("nodes", [])] if scope_meta else [],
                "notice": f"LLM 暂未就绪（{llm_out[:120]}），已按画像与附件自动拼装标准提示词，可直接编辑发送。",
            })

    def handle_llm_chat(self, body: Dict[str, Any]) -> None:
        question = (body.get("message") or "").strip()
        if not question:
            self.send_json(400, {"error": "message is required"})
            return

        overview = build_overview(force_refresh=False)
        compact_projects = [
            {
                "id": p["id"],
                "name": p["name"],
                "status": p["status"],
                "goal": p.get("goal", ""),
                "due_at": (p.get("linked_source") or {}).get("due_at"),
                "next_actions": p.get("next_actions", []),
                "steps": format_graph_summary(normalize_action_graph(p.get("action_graph"), p.get("next_actions"), p.get("blockers")))["steps_text"],
                "relations": format_graph_summary(normalize_action_graph(p.get("action_graph"), p.get("next_actions"), p.get("blockers")))["relations_text"],
                "blockers": p.get("blockers", []),
            }
            for p in overview["projects"]
            if p.get("status") not in {"archived", "deprecated"}
        ]
        compact_tasks = [
            {"bucket": t["bucket"], "list": t["list_title"], "title": t["summary"], "due": t.get("due_date")}
            for t in overview["tasks"].get("items", [])[:25]
        ]
        compact_events = [
            {"date": e["date"], "time": e["time_label"], "cal": e["cal_name"], "summary": e["summary"]}
            for e in overview["calendar_events"][:20]
        ]
        compact_atts = [
            {"filename": a["filename"], "chat": a["chat"], "preview": a["preview"][:500]}
            for a in overview["attachments"][:6]
        ]
        prompt = f"""你是高梓凯个人工作台的内置 AI 助手，请用简短、直接、无套话的中文回答问题（严格依据下面真实数据，不编造）。

当前在推事务：{json.dumps(compact_projects, ensure_ascii=False)}
近期日程：{json.dumps(compact_events, ensure_ascii=False)}
Google Tasks：{json.dumps(compact_tasks, ensure_ascii=False)}
最新微信附件预提取：{json.dumps(compact_atts, ensure_ascii=False)}

Boss 的问题：{question}"""

        ok, reply = call_gemini_cli(prompt, timeout=75)
        if ok:
            self.send_json(200, {"ok": True, "mode": "gemini_cli", "reply": reply})
        else:
            self.send_json(200, {
                "ok": False,
                "mode": "unavailable",
                "reply": f"Gemini CLI 当前未能直接响应（{reply[:180]}）。",
            })

    def handle_dispatch_log(self, body: Dict[str, Any]) -> None:
        final_prompt = (body.get("final_prompt") or body.get("prompt") or "").strip()
        if not final_prompt:
            self.send_json(400, {"error": "final_prompt is required"})
            return
        pid = (body.get("project_id") or "").strip()
        proj_meta: Dict[str, Any] = {}
        if pid:
            try:
                doc = load_json(PROJECTS_JSON)
                proj_meta = next((p for p in doc.get("projects", []) if p.get("id") == pid), {}) or {}
            except Exception:
                proj_meta = {}
        rec = record_dispatch_history(
            {
                "project_id": pid,
                "project_name": body.get("project_name") or proj_meta.get("name", ""),
                "category": body.get("category") or proj_meta.get("category", ""),
                "channel": body.get("channel") or "direct_chat",
                "group_id": body.get("group_id") or "",
                "group_name": body.get("group_name") or "",
                "agents": body.get("agents") or [],
                "lead_agent": body.get("lead_agent") or "",
                "workspace_dir": body.get("workspace_dir") or proj_meta.get("workspace_dir", ""),
                "selected_skills": body.get("selected_skills") or [],
                "attachments": body.get("attachments") or proj_meta.get("attachments", []),
                "selected_node_ids": body.get("selected_node_ids") or [],
                "selected_node_texts": body.get("selected_node_texts") or [],
                "generated_prompt": body.get("generated_prompt") or "",
                "final_prompt": final_prompt,
                "source": body.get("source") or "copy_pack",
            },
            sync_drive=bool(body.get("sync_drive", True)),
        )
        self.send_json(200, {"ok": True, "item": rec})

    def handle_source_update(self, body: Dict[str, Any]) -> None:
        kind = (body.get("kind") or "").strip()
        item_id = (body.get("item_id") or "").strip()
        container_id = (body.get("container_id") or "").strip()
        if not kind or not item_id or not container_id:
            self.send_json(400, {"error": "kind, item_id and container_id are required"})
            return
        title = (body.get("title") or body.get("summary") or "").strip()
        notes = body.get("notes") if body.get("notes") is not None else body.get("description")
        due_at = (body.get("due_at") or "").strip()
        start_at = (body.get("start_at") or "").strip()
        end_at = (body.get("end_at") or "").strip()
        location = body.get("location")

        if kind == "task":
            if not google_tasks_available():
                self.send_json(409, {"error": "Google Tasks 未连接"})
                return
            cmd = [PYTHON_EXE, str(GTASKS_CLI), "update", "--list", container_id, "--task-id", item_id]
            if title:
                cmd.extend(["--title", title])
            if due_at:
                cmd.extend(["--due", due_at[:10]])
            if notes is not None:
                cmd.extend(["--notes", str(notes)])
            rc, out, err = run_cmd(cmd, timeout=25)
            if rc != 0:
                self.send_json(500, {"error": (err or out).strip()[:240]})
                return
        elif kind == "event":
            gcal_bin = get_gcalendar_bin()
            if not gcal_bin:
                self.send_json(500, {"error": "gcalendar CLI not found"})
                return
            cmd = [gcal_bin, "mutate", "update", item_id, "--cal", container_id]
            if title:
                cmd.extend(["--summary", title])
            if notes is not None:
                cmd.extend(["--description", str(notes)])
            if location is not None:
                cmd.extend(["--location", str(location)])
            if start_at:
                s_val = _normalize_iso_datetime(start_at)
                cmd.extend(["--start", s_val])
            if end_at:
                e_val = _normalize_iso_datetime(end_at)
                cmd.extend(["--end", e_val])
            rc, out, err = run_cmd(cmd, timeout=25)
            if rc != 0:
                self.send_json(500, {"error": (err or out).strip()[:240]})
                return
        else:
            self.send_json(400, {"error": f"Unsupported kind: {kind}"})
            return

        updated_cards: List[str] = []
        updated_projects: List[Dict[str, Any]] = []
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            for p in doc.get("projects", []):
                ls = p.get("linked_source")
                if isinstance(ls, dict) and ls.get("kind") == kind and ls.get("item_id") == item_id:
                    if title:
                        p["name"] = title
                    if notes is not None:
                        parsed = parse_structured_notes(str(notes))
                        if parsed["background"]:
                            p["background"] = parsed["background"]
                        if parsed["goal"]:
                            p["goal"] = parsed["goal"]
                        if parsed["progress"]:
                            p["completed"] = parsed["progress"]
                        if parsed["blockers"] and parsed["blockers"] != (p.get("blockers") or []):
                            graph = reconcile_legacy_updates_into_graph(p.get("action_graph"), blockers=parsed["blockers"], replace_blockers=True, fallback_next=p.get("next_actions"), fallback_blockers=p.get("blockers"))
                            p["action_graph"] = graph
                            p["next_actions"], p["blockers"] = project_graph_to_legacy_fields(graph)
                        if parsed.get("local_file_path"):
                            p["local_file_path"] = parsed["local_file_path"]
                        ls["last_remote_notes"] = str(notes)
                    if due_at or start_at:
                        ls["due_at"] = start_at or due_at
                    if location is not None:
                        ls["location"] = str(location)
                    ls["last_synced_at"] = time.time()
                    updated_cards.append(p["id"])
                    updated_projects.append(json.loads(json.dumps(p, ensure_ascii=False)))
            if updated_cards:
                doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                atomic_write_json(PROJECTS_JSON, doc)
                PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")
        if updated_cards:
            sync_projects_to_drive_async()
        patch_google_cache_item_update(
            kind,
            item_id,
            title=title or None,
            notes=str(notes) if notes is not None else None,
            due_at=due_at or None,
            start_at=_normalize_iso_datetime(start_at) if start_at else None,
            end_at=_normalize_iso_datetime(end_at) if end_at else None,
            location=str(location) if location is not None else None,
        )
        save_remote_cache_to_disk()
        self.send_json(200, {"ok": True, "updated_cards": updated_cards, "updated_projects": updated_projects})

    def handle_brief_refresh(self) -> None:
        self.send_json(200, refresh_brief())

    def handle_handoff_save(self, body: Dict[str, Any]) -> None:
        pid = (body.get("project_id") or "GENERAL").strip()
        agent = (body.get("agent") or "External").strip()
        content = (body.get("content") or "").strip()
        append_progress = bool(body.get("append_progress", True))
        if not content:
            self.send_json(400, {"error": "content is required"})
            return

        HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
        safe_agent = re.sub(r"[^A-Za-z0-9_-]", "", agent) or "Agent"
        fpath = HANDOFF_DIR / f"{stamp}_{pid}_{safe_agent}.md"
        fpath.write_text(f"# \u5916\u90e8 Agent \u56de\u586b\u5f52\u6863\uff5c{pid}\uff08{agent}\uff09\n\n> \u65f6\u95f4\uff1a{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n{content}\n", encoding="utf-8")

        upload_note = "仅本地保存"
        if not TEST_MODE and get_gdrive_bin():
            sync_handoff_file_to_drive_async(fpath)
            upload_note = "已保存并排队同步 Drive"

        if append_progress and pid != "GENERAL":
            prog_m = re.search(r"-\s*本次进展[:：]\s*(.+)", content)
            next_m = re.search(r"-\s*下一步[:：]\s*(.+)", content)
            blk_m = re.search(r"-\s*卡点[:：]\s*(.+)", content)
            progress_text = (
                prog_m.group(1).strip()
                if prog_m
                else next((ln.strip("# >-").strip() for ln in content.splitlines() if ln.strip()), content[:80])
            )
            next_val = next_m.group(1).strip() if next_m else None
            blk_val = blk_m.group(1).strip() if blk_m else None
            self.handle_project_upsert_silent(
                pid,
                f"[{agent} 回填] {progress_text[:120]}",
                next_action=next_val,
                blocker=blk_val,
            )

        self.send_json(200, {"ok": True, "file": str(fpath), "drive": upload_note})

    def handle_project_upsert_silent(
        self,
        pid: str,
        progress_line: str,
        next_action: Optional[str] = None,
        blocker: Optional[str] = None,
    ) -> None:
        sync_source_target: Optional[Dict[str, Any]] = None
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            target = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
            if target:
                stamp = dt.datetime.now().strftime("%m-%d %H:%M")
                target.setdefault("completed", []).append(f"{stamp} {progress_line}")
                if target.get("status") in {"in_progress", "pending", "blocked", "needs_decision"}:
                    target["status"] = "needs_verification"
                if next_action is not None or blocker is not None:
                    graph = reconcile_legacy_updates_into_graph(
                        target.get("action_graph"),
                        next_actions=[next_action] if next_action and next_action not in {"无", "暂无"} else None,
                        blockers=[blocker] if blocker and blocker not in {"无", "暂无"} else ([] if blocker is not None else None),
                        replace_next=bool(next_action and next_action not in {"无", "暂无"}),
                        replace_blockers=blocker is not None,
                        fallback_next=target.get("next_actions"), fallback_blockers=target.get("blockers"),
                    )
                    target["action_graph"] = graph
                    target["next_actions"], target["blockers"] = project_graph_to_legacy_fields(graph)
                if isinstance(target.get("linked_source"), dict):
                    ls = target["linked_source"]
                    eff_lp = (target.get("workspace_dir") or target.get("local_file_path") or "").strip()
                    ls["last_remote_notes"] = format_structured_notes(
                        target.get("background", ""),
                        target.get("goal", ""),
                        target.get("completed") or [],
                        target.get("blockers") or [],
                        local_file_path=eff_lp,
                        always_include_local_path=bool(eff_lp),
                    )
                    ls["last_synced_at"] = time.time()
                    sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                atomic_write_json(PROJECTS_JSON, doc)
                PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")
                sync_projects_to_drive_async()
        if sync_source_target:
            sync_source_back_async(sync_source_target)

    def handle_collect_wechat(self) -> None:
        if not COMMERCIAL and not WECHAT_COLLECTOR.exists():
            self.send_json(404, {"error": "wechat_collector.py not found"})
            return
        try:
            command = [PYTHON_EXE, str(WECHAT_COLLECTOR)]
            if COMMERCIAL:
                command.append("--no-bind")
            rc, out, err = run_cmd(command, timeout=600)
        except Exception as exc:  # noqa: BLE001 - 超时/启动失败也要回结构化错误
            self.send_json(500, {"ok": False, "error": f"采集进程启动或执行异常：{exc}"})
            return
        try:
            data = json.loads(out)
        except Exception:
            detail = (err or out).strip()
            self.send_json(500, {"ok": False, "error": detail[-2000:] or "采集进程没有输出，请查看 01_state/workbench.log"})
            return
        self.send_json(200 if rc == 0 else 500, data)

    def handle_wechat_analyze_proposals(self, body: Dict[str, Any]) -> None:
        raw_path = (body.get("md_path") or "").strip()
        if not raw_path:
            self.send_json(400, {"error": "md_path is required"})
            return
        md_path = Path(raw_path).resolve()
        wechat_root = WECHAT_DIR.resolve()
        try:
            rel_parts = md_path.relative_to(wechat_root).parts
        except ValueError:
            self.send_json(400, {"error": "md_path must be inside 02_inbox/wechat"})
            return
        if "zhaoqing" in [p.lower() for p in rel_parts] or not md_path.exists():
            self.send_json(404, {"error": "wechat log not found or restricted"})
            return

        try:
            previous = wechat_proposals_path(md_path)
            res = (load_json(previous) if COMMERCIAL and previous.is_file()
                   and md_path.name.endswith("_wechat_raw.md") else analyze_wechat_log(md_path))
        except (ValueError, OSError):
            self.send_json(404, {"error": "微信采集记录不存在。"})
            return
        self.send_json(200, res)

    def handle_parse_text_proposals(self, body: Dict[str, Any]) -> None:
        raw_text = (body.get("text") or "").strip()
        if not raw_text:
            self.send_json(400, {"error": "text is required"})
            return
        res = analyze_text_to_proposals(raw_text, "手动粘贴文本")
        self.send_json(200, res)

    def handle_wechat_adopt_proposals(self, body: Dict[str, Any]) -> None:
        items = body.get("proposals")
        if not isinstance(items, list) or not items:
            self.send_json(400, {"error": "proposals list is required"})
            return

        gcal_bin = get_gcalendar_bin()
        cal_by_name = {c["name"]: c["id"] for c in CALENDARS}
        cal_color_by_name = {c["name"]: c["color"] for c in CALENDARS}
        doc_snapshot = load_json(PROJECTS_JSON)
        categories = get_categories(doc_snapshot)

        def _process_one(idx: int, item: Any) -> Dict[str, Any]:
            if not isinstance(item, dict):
                return {"idx": idx}
            mode_val = str(item.get("mode") or "create").strip().lower()
            target_pid = str(item.get("target_project_id") or "").strip()
            summary = str(item.get("summary") or "").strip()
            goal = str(item.get("goal") or "").strip()
            prog = item.get("progress") if isinstance(item.get("progress"), list) else []
            blks = item.get("blockers") if isinstance(item.get("blockers"), list) else []
            local_file_path = str(item.get("local_file_path") or "").strip()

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
            local = COMMERCIAL and (bool(item.get("local_only")) or not remote_available)

            if local:
                due_for_card = _normalize_iso_datetime(start_at) if kind == "event" else due_at[:10]
                due_for_card = due_for_card or due_at[:10]
            elif kind == "event":
                if not gcal_bin:
                    return {"idx": idx, "error": f"{summary}: 未找到 gcalendar CLI"}
                if container_name not in cal_by_name:
                    container_name = next(iter(cal_by_name)) if COMMERCIAL and cal_by_name else "个人安排"
                container_id = cal_by_name[container_name]
                today_str = dt.date.today().isoformat()
                s_val = _normalize_iso_datetime(start_at) or f"{due_at[:10] if due_at else today_str}T09:00:00+08:00"
                is_all_day = len(s_val) == 10
                if is_all_day:
                    e_val = end_at[:10] if len(end_at) >= 10 else s_val
                    if e_val <= s_val:
                        e_val = (dt.date.fromisoformat(s_val) + dt.timedelta(days=1)).isoformat()
                else:
                    if end_at:
                        e_val = _normalize_iso_datetime(end_at)
                        if len(e_val) == 10:
                            e_val = f"{e_val}T10:00:00+08:00"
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
                if container_name not in LIST_COLORS:
                    container_name = "我的任务"
                container_id = container_name
                if not google_tasks_available():
                    return {"idx": idx, "error": f"{summary}: Google Tasks 未连接"}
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
                "owners": ["Boss", "Antigravity"],
                "provenance": ("微信采集智能识别·本地" if local else
                               f"微信采集智能识别·{'Google 日历' if kind == 'event' else 'Google Tasks'}·{container_name}"),
            }
            if local:
                card["deadline_at"] = (due_for_card or "")[:10]
                card["local_schedule"] = {"kind": kind, "start_at": due_for_card, "end_at": end_at, "location": location}
            card["action_graph"] = materialize_graph_from_legacy(card["next_actions"], card["blockers"])
            card["next_actions"], card["blockers"] = project_graph_to_legacy_fields(card["action_graph"])
            if local:
                return {"idx": idx, "card": card, "adopted": {"id": pid, "summary": summary, "kind": kind, "local": True}}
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

        if len(items) == 1:
            results = [_process_one(0, items[0])]
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
                futs = [pool.submit(_process_one, idx, item) for idx, item in enumerate(items)]
                results = [fut.result() for fut in futs]

        adopted: List[Dict[str, Any]] = []
        errors: List[str] = []
        created_cards: List[Dict[str, Any]] = []
        appended_targets: List[Dict[str, Any]] = []
        created_cache_items: List[tuple] = []

        for r in results:
            if r.get("error"):
                errors.append(r["error"])
            if r.get("adopted"):
                adopted.append(r["adopted"])
            if r.get("card"):
                created_cards.append(r["card"])
            if r.get("append"):
                appended_targets.append(r["append"])
            if r.get("cache_pair"):
                created_cache_items.append(r["cache_pair"])

        sync_targets: List[Dict[str, Any]] = []
        updated_cards_objs: List[Dict[str, Any]] = []
        if created_cards or appended_targets:
            with STATE_LOCK:
                doc = load_json(PROJECTS_JSON)
                doc["categories"] = get_categories(doc)
                projects = doc.setdefault("projects", [])
                existing_ids = {p["id"] for p in projects}
                for c in reversed(created_cards):
                    if c["id"] not in existing_ids:
                        projects.insert(0, c)
                        existing_ids.add(c["id"])
                stamp = dt.datetime.now().strftime("%m-%d %H:%M")
                for app in appended_targets:
                    tcard = next((p for p in projects if p.get("id") == app["target_pid"]), None)
                    if not tcard:
                        errors.append(f"找不到要追加进展的卡片：{app['target_pid']}")
                        continue
                    tcard.setdefault("completed", []).append(f"{stamp} {app['progress_line']}")
                    if app.get("blockers") is not None:
                        graph = reconcile_legacy_updates_into_graph(tcard.get("action_graph"), blockers=app["blockers"], replace_blockers=True, fallback_next=tcard.get("next_actions"), fallback_blockers=tcard.get("blockers"))
                        tcard["action_graph"] = graph
                        tcard["next_actions"], tcard["blockers"] = project_graph_to_legacy_fields(graph)
                    if app.get("local_file_path") and not tcard.get("local_file_path"):
                        tcard["local_file_path"] = app["local_file_path"]
                    if isinstance(tcard.get("linked_source"), dict):
                        ls = tcard["linked_source"]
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
                doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
                atomic_write_json(PROJECTS_JSON, doc)
                PROJECTS_MD.write_text(render_projects_markdown(doc), encoding="utf-8")
                sync_projects_to_drive_async()
            for st in sync_targets:
                sync_source_back_async(st)
            for kind_c, citem in created_cache_items:
                patch_google_cache_item_add(kind_c, citem)
            save_remote_cache_to_disk()

        self.send_json(200, {
            "ok": len(adopted) > 0 or not errors,
            "adopted": adopted,
            "created_projects": created_cards,
            "updated_projects": updated_cards_objs,
            "errors": errors,
        })


class WorkbenchServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main() -> None:
    if WORKBENCH_MODE not in {"production", "test"}:
        raise SystemExit("WORKBENCH_MODE must be production or test")
    if TEST_MODE and PORT == DEFAULT_PORT:
        raise SystemExit(f"Port {DEFAULT_PORT} is reserved for production. Test instances require a different port.")
    host = "127.0.0.1"
    try:
        server = WorkbenchServer((host, PORT), WorkbenchHandler)
    except OSError as exc:
        reason = "port already in use" if exc.errno in {48, 98, 10048} else (exc.strerror or str(exc))
        hint = (
            f"Drop WORKBENCH_PORT to auto-pick a free test port (scans "
            f"{TEST_PORT_RANGE_START}-{TEST_PORT_RANGE_END}), or name another port."
            if TEST_MODE
            else f"Port {DEFAULT_PORT} belongs to the production instance; run parallel work in a test worktree."
        )
        raise SystemExit(f"Cannot bind {host}:{PORT}: {reason}. {hint}") from exc
    with server:
        setup_logging()
        cleanup_stale_tmp_files()
        if not PROJECTS_JSON.exists():
            initial_state = {"version": "2.0", "categories": get_categories({}), "projects": []}
            if COMMERCIAL:
                initial_state["categories"] = [
                    {"id": "study", "name": "学习", "color": "#1F7A53"},
                    {"id": "work", "name": "工作", "color": "#C83E2B"},
                    {"id": "life", "name": "个人生活", "color": "#B45309"},
                ]
            if not TEST_MODE and not COMMERCIAL and PROJECTS_SAMPLE_JSON.is_file():
                initial_state = load_json(PROJECTS_SAMPLE_JSON)
            atomic_write_json(PROJECTS_JSON, initial_state)
            PROJECTS_MD.write_text(render_projects_markdown(initial_state), encoding="utf-8")
        proxy_used = None if TEST_MODE else ensure_proxy_env()
        if not TEST_MODE:
            if google_available():
                load_remote_cache_from_disk()
            if not (get_gcalendar_bin() or google_tasks_available()):
                SOURCE_SYNC_STATUS.update({"state": "disabled", "last_message": "本地保存"})
            if not get_gdrive_bin():
                DRIVE_SYNC_STATUS.update({"state": "disabled", "last_message": "本地保存"})
            trigger_remote_refresh_async(include_drive=True)
        msg = (
            f"Personal Workbench running at http://{host}:{PORT}/ "
            f"({WORKBENCH_MODE}, port={PORT_SOURCE}, data={DATA_DIR}, proxy={proxy_used or 'direct'})"
        )
        LOGGER.info(msg)
        print(msg, flush=True)
        if COMMERCIAL:
            start_wechat_schedule(run_wechat_follow_up)
        server.serve_forever()


if __name__ == "__main__":
    main()
