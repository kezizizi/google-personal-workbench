"""每日简报：上下文、生成、定时与落盘（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
import errno
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List

from config import (
    BRIEFS_DIR,
    DATA_DIR,
    GOOGLE_ENABLED,
    GOOGLE_KERNEL_CONFIG,
    LOGGER,
    PROJECTS_JSON,
    TEST_MODE,
    WECHAT_DIR,
    effective_time_zone,
    is_protected_subtree,
    owner_name,
    workbench_now,
)
from google_sync import fetch_google_data
from llm_service import call_llm_with_meta
from collect_deadline import bounded_lock, checkpoint, remaining
from storage import atomic_write_text, load_json
from action_graph import format_graph_summary, read_card_graph
from onboarding import settings as onboarding_settings
import wechat_auto_apply
from local_schedules import inject_local_schedules
from wechat_archive import _latest_wechat_excerpt


BRIEF_SECTION_TITLES = (
    "① 今日与 48h 日程速览",
    "② 今日行动建议",
    "③ 需你拍板 / 回复",
    "④ 新增硬 DDL / 突发变动",
    "⑤ 自动执行回执",
)


BRIEF_THREAD_LOCK = threading.Lock()


@contextmanager
def _brief_generation_lock():
    lock_path = DATA_DIR / "runtime" / "brief-generation.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with bounded_lock(BRIEF_THREAD_LOCK):
        with lock_path.open("a+b") as lock_file:
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            if os.name == "nt":
                import msvcrt
            else:
                import fcntl
            while True:
                checkpoint()
                try:
                    if os.name == "nt":
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    time.sleep(remaining(0.1))
            try:
                yield
            finally:
                lock_file.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _normalize_brief_sections(raw: str) -> str:
    text = str(raw or "").replace("\r\n", "\n").strip()
    headings = list(re.finditer(r"^#{1,3}\s+(.+?)\s*$", text, flags=re.MULTILINE))
    sections: List[List[str]] = [[] for _ in BRIEF_SECTION_TITLES]
    if headings:
        preamble = text[:headings[0].start()].strip()
        if preamble and "简报" not in preamble:
            sections[0].append(preamble)
        next_index = 0
        for pos, heading in enumerate(headings):
            label = heading.group(1).strip()
            body_end = headings[pos + 1].start() if pos + 1 < len(headings) else len(text)
            body = text[heading.end():body_end].strip()
            marker = re.match(r"^(?:[①②③④⑤]|[1-5][.、])", label)
            if marker:
                index = "①②③④⑤".find(label[0]) if label[0] in "①②③④⑤" else int(label[0]) - 1
            elif "简报" in label and not body:
                continue
            else:
                while next_index < len(sections) and sections[next_index]:
                    next_index += 1
                index = min(next_index, len(sections) - 1)
            if body and 0 <= index < len(sections):
                sections[index].append(body)
                next_index = max(next_index, index + 1)
    elif text:
        sections[0].append(text)
    rendered = []
    for title, parts in zip(BRIEF_SECTION_TITLES, sections):
        body = "\n\n".join(parts).strip() if parts else "暂无"
        rendered.append(f"## {title}\n\n{body}")
    return "\n\n".join(rendered) + "\n"


def _brief_events(events, today):
    first = today.isoformat()
    last = (today + dt.timedelta(days=2)).isoformat()
    return [event for event in events if first <= (event.get("date") or "") <= last]


def _wechat_brief_lines(excerpt):
    suggestions, decisions = [], []
    in_messages = None
    for raw in excerpt.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            if not line.startswith("###"):
                in_messages = "消息原文" in line
            continue
        if in_messages is False or not line or line.startswith(("|", ">", "```")):
            continue
        if in_messages is True and not re.match(r"^[-*]\s", line):
            continue
        line = re.sub(r"^[-*]\s+", "", line)
        line = re.sub(r"^\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?\]?\s*", "", line)
        line = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", line)).strip()
        if not line or line.startswith(("**", "实际窗口", "消息总数")):
            continue
        line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        text = "- 微信摘录：" + (line[:117] + "…" if len(line) > 120 else line)
        rows = decisions if re.search(r"(?:请|需要|麻烦|待)\s*[^。！？]{0,18}(?:确认|拍板|回复|答复|决定)", line) else suggestions
        if text not in rows:
            rows.append(text)
    return suggestions[-3:], decisions[-3:]


def _brief_context(now):
    doc = load_json(PROJECTS_JSON)
    active_cards = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "status": p.get("status"),
            "goal": p.get("goal", ""),
            "next": p.get("next_actions", [])[:2],
            "blockers": p.get("blockers", [])[:2],
            "steps": format_graph_summary(read_card_graph(p))["steps_text"],
            "relations": format_graph_summary(read_card_graph(p))["relations_text"],
        }
        for p in doc.get("projects", [])
        if p.get("status") not in {"done", "archived", "deprecated"}
    ][:25]
    events, tasks_data, _ = fetch_google_data(force=True)
    events = list(events)
    tasks_data = {**tasks_data, "items": list(tasks_data.get("items", []))}
    inject_local_schedules(events, tasks_data, today=now.date())
    events = _brief_events(events, now.date())
    cal_snip = [f"{e.get('date')} {e.get('time_label')} [{e.get('cal_name')}] {e.get('summary')}" for e in events[:20]]
    task_snip = [f"[{t.get('bucket')}] {t.get('list_title')}: {t.get('summary')} (due={t.get('due_date') or '无'})"
                 for t in tasks_data.get("items", [])
                 if t.get("status") not in {"completed", "done"}][:25]

    return active_cards, events, tasks_data, cal_snip, task_snip, _latest_wechat_excerpt()


def _receipt_brief_lines(receipt) -> List[str]:
    """把一轮自动落地回执写成确定性文字；没有可写内容时返回空列表。

    这一段完全由数据生成，不让模型经手：新增几张、逐条列名、更新几张、
    哪几项没落地和原因，都与回执文件一字不差。
    """
    if not isinstance(receipt, dict):
        return []
    created = receipt.get("created") if isinstance(receipt.get("created"), list) else []
    updated = receipt.get("updated") if isinstance(receipt.get("updated"), list) else []
    failures = receipt.get("failures") if isinstance(receipt.get("failures"), list) else []
    pending = int(receipt.get("pending_count", len(receipt.get("skipped") or []))) if receipt.get("candidate_workflow") else 0
    if not created and not updated and not failures and not pending:
        return []
    lines = [f"- 本轮自动接纳 {len(created)} 项日程与待办" if receipt.get("candidate_workflow")
             else f"- 本轮自动新增 {len(created)} 张待办"]
    lines.extend(f"  - {str(row.get('name') or '').strip() or '未命名待办'}" for row in created)
    if updated:
        lines.append(f"- 本轮自动追加 {len(updated)} 条进展" if receipt.get("candidate_workflow")
                     else f"- 本轮自动更新 {len(updated)} 张卡片")
        lines.extend(f"  - {str(row.get('name') or '').strip() or '未命名卡片'}" for row in updated)
    if failures:
        lines.append(f"- {len(failures)} 项未能自动落地")
        for row in failures:
            name = str(row.get("summary") or "").strip()
            reason = str(row.get("reason") or "原因未记录").strip()
            lines.append(f"  - {name}：{reason}" if name else f"  - {reason}")
    if pending:
        lines.append(f"- {pending} 条候选待审")
    return lines


def _apply_receipt_section(text: str) -> str:
    """把最近一轮回执替换进「自动执行回执」区块，保持其余四节不动。"""
    lines = _receipt_brief_lines(wechat_auto_apply.latest_receipt())
    if not lines:
        return text
    title = BRIEF_SECTION_TITLES[4]
    match = re.search(r"^##\s+" + re.escape(title) + r"\s*$", text, flags=re.MULTILINE)
    if not match:
        return text
    head_end = match.end()
    following = re.search(r"^##\s+", text[head_end:], flags=re.MULTILINE)
    end = head_end + following.start() if following else len(text)
    tail = text[end:]
    prefix = text[:head_end].rstrip("\n")
    body = "\n".join(lines)
    if not tail.strip():
        return prefix + "\n\n" + body + "\n"
    return prefix + "\n\n" + body + "\n\n" + tail.lstrip("\n")


_BRIEF_GENERATION_META: Dict[str, Any] = {}


def _build_brief_with_meta(now):
    """生成简报并返回 ``(content, {"mode", "model_used", "error"})``。

    正文仍由 :func:`_build_brief_content` 生成，这样测试里对 ``_build_brief_content``
    的 monkeypatch 依旧能驱动 ``generate_daily_brief``；生成元信息由该函数记录在
    ``_BRIEF_GENERATION_META`` 中，供这里组装。
    """
    content, mode = _build_brief_content(now)
    return content, {**_BRIEF_GENERATION_META, "mode": mode}


def _build_brief_content(now):
    """生成简报正文，返回 ``(content, "llm" | "local_fallback")``。"""
    global _BRIEF_GENERATION_META
    if now.tzinfo is not None:
        now = now.astimezone(effective_time_zone())
    now_str = now.strftime("%Y-%m-%d %H:%M")
    active_cards, events, tasks_data, cal_snip, task_snip, latest_wx_snip = _brief_context(now)
    actor = owner_name()
    prompt = f"""你是{actor}的个人工作台简报官。现在时间是 {now_str} {now.strftime("%z")}。
只生成用户阅读的人看版 Markdown，不生成 Agent 证据版。严格使用以下五个二级标题，标题文字必须逐字一致、顺序固定；每节即使没有内容也必须保留标题并写“暂无”。不要增加其他标题，不要编造。
## {BRIEF_SECTION_TITLES[0]}
## {BRIEF_SECTION_TITLES[1]}
## {BRIEF_SECTION_TITLES[2]}
## {BRIEF_SECTION_TITLES[3]}
## {BRIEF_SECTION_TITLES[4]}

请依据以下最新实时数据，结论先行、每节简洁：第一节写今日与未来 48 小时硬日程、逾期/今日/48h Tasks；第二节给 2 至 3 项具体行动建议；第三节仅写需要用户拍板或回复的事项；第四节写新截止日、改期或改地点，没有证据时写“暂无”；第五节概括自动执行回执，无法判断时写“暂无”（本轮若有自动落地，系统会用实际回执数据覆盖本节）。

当前在推卡片：{json.dumps(active_cards, ensure_ascii=False)}
今日与未来 48 小时日程：{json.dumps(cal_snip, ensure_ascii=False)}
Google Tasks：{json.dumps(task_snip, ensure_ascii=False)}
最新微信记录片段：{latest_wx_snip or '暂无'}"""

    ok, llm_out, model_used = call_llm_with_meta(prompt, timeout=75)
    if ok and llm_out.strip():
        _BRIEF_GENERATION_META = {"model_used": model_used, "error": ""}
        return _apply_receipt_section(_normalize_brief_sections(llm_out)), "llm"

    today = now.date().isoformat()
    last = (now.date() + dt.timedelta(days=2)).isoformat()
    tasks = [task for task in tasks_data.get("items", [])
             if task.get("status") not in {"completed", "done"}]
    upcoming = [task for task in tasks if today <= (task.get("due_date") or "") <= last][:10]
    overdue = [task for task in tasks if (date := task.get("due_date")) and date < today][:10]
    agenda = [f"- {e.get('date')} {e.get('time_label')} [{e.get('cal_name')}] {e.get('summary')}"
              for e in _brief_events(events, now.date())[:10]]
    agenda.extend(f"- [{t.get('list_title')}] {t.get('summary')} · {t.get('due_date')}" for t in upcoming)
    if overdue:
        agenda.extend(f"- [逾期] [{t.get('list_title')}] {t.get('summary')} · {t.get('due_date')}" for t in overdue)
    wx_suggestions, wx_decisions = _wechat_brief_lines(latest_wx_snip)
    suggestions = [f"- {p.get('name')}: {p['next'][0]}" for p in active_cards if p.get("next")][:3]
    sections = [
        "\n".join(agenda) or "暂无",
        "\n".join(suggestions + wx_suggestions) or "暂无",
        "\n".join(wx_decisions) or "暂无",
        "暂无",
        "暂无",
    ]
    _BRIEF_GENERATION_META = {
        "model_used": model_used,
        "error": str(llm_out) if not ok else "模型没有返回正文",
    }
    return _apply_receipt_section(_normalize_brief_sections("\n\n".join(
        f"## {title}\n{body}" for title, body in zip(BRIEF_SECTION_TITLES, sections)
    ))), "local_fallback"


def _push_to_drive(local_path, key: str) -> None:
    """Best-effort upload into the standard Drive layout; never breaks the action."""
    try:
        from config import GOOGLE_ENABLED
        if not GOOGLE_ENABLED:
            return
        import drive_layout
        if not drive_layout.google_oauth.available("drive"):
            return
        drive_layout.upload(local_path, key)
    except Exception as exc:  # noqa: BLE001 - Drive is a mirror, not the source of truth
        LOGGER.warning("Drive push failed (%s): %s", key, exc)


def generate_daily_brief(mode: str, now=None):
    from onboarding import update_settings

    now = now or workbench_now()
    today_str = now.date().isoformat()
    out_path = BRIEFS_DIR / f"{today_str}_human.md"
    with _brief_generation_lock():
        preferences = onboarding_settings()
        if mode != "manual" and (preferences.get("brief_mode", "daily") != mode or mode not in {"daily", "wechat"}):
            return {"ok": False, "skipped": "mode"}
        if mode == "daily" and out_path.exists():
            return {"ok": True, "skipped": "already_generated", "human_brief": {
                "filename": out_path.name, "path": str(out_path)}}
        if mode in {"daily", "manual"}:
            prefix = "brief_manual_attempt" if mode == "manual" else "brief_attempt"
            date_key, time_key = prefix + "_date", prefix + "_at"
            if preferences.get(date_key) == today_str and preferences.get(time_key):
                try:
                    if now.timestamp() - float(preferences[time_key]) < (30 if mode == "manual" else 900):
                        return {"ok": False, "skipped": "recent_attempt"}
                except (TypeError, ValueError):
                    pass
            update_settings(**{date_key: today_str, time_key: now.timestamp()})

        content, generation = _build_brief_with_meta(now)
        if mode != "manual" and onboarding_settings().get("brief_mode", "daily") != mode:
            return {"ok": False, "skipped": "mode_changed"}
        atomic_write_text(out_path, content)
        generation["generated_at"] = workbench_now().isoformat(timespec="seconds")
        _push_to_drive(out_path, "briefs")
        update_settings(brief_last_success_date=today_str, brief_last_success_mode=mode,
                        brief_generation=generation)
        return {"ok": True, "mode": generation["mode"], "brief_generation": generation, "human_brief": {
            "filename": out_path.name, "path": str(out_path), "content": content}}


def run_daily_brief_schedule(now=None, startup=False):
    now = now or workbench_now()
    preferences = onboarding_settings()
    if preferences.get("brief_mode", "daily") != "daily":
        return {"ok": False, "skipped": "mode"}
    try:
        target = dt.datetime.strptime(preferences.get("brief_time", "09:00"), "%H:%M").time()
    except ValueError:
        target = dt.time(9, 0)
    due = now.timetz().replace(tzinfo=None) >= target
    if not due:
        return {"ok": False, "skipped": "not_due"}
    return generate_daily_brief("daily", now)


def _brief_schedule_loop():
    try:
        run_daily_brief_schedule(workbench_now(), startup=True)
    except Exception as exc:
        LOGGER.warning("Daily brief startup generation failed: %s", type(exc).__name__)
    while True:
        time.sleep(10)
        try:
            run_daily_brief_schedule(workbench_now())
        except Exception as exc:
            LOGGER.warning("Daily brief generation failed: %s", type(exc).__name__)


def start_drive_layout() -> None:
    """Keep the Drive tree in place for installations that connected Drive earlier."""
    if not GOOGLE_ENABLED or not (GOOGLE_KERNEL_CONFIG.get("drive") or {}).get("enabled"):
        return

    def run() -> None:
        try:
            import drive_layout
            result = drive_layout.ensure_layout()
            LOGGER.info("Drive layout ready: %s", "ok" if result.get("ok") else result.get("reason"))
        except Exception as exc:  # noqa: BLE001 - 启动时目录没建好不影响本地使用
            LOGGER.warning("Drive layout startup check failed: %s", exc)

    threading.Thread(target=run, name="drive-layout", daemon=True).start()


def start_brief_schedule():
    if not TEST_MODE:
        threading.Thread(target=_brief_schedule_loop, name="daily-brief-schedule", daemon=True).start()


def maybe_generate_brief_from_collection(collection):
    if (not isinstance(collection, dict) or collection.get("ok") is False
            or type(collection.get("total_messages")) is not int or collection["total_messages"] <= 0):
        return {"ok": False, "skipped": "empty"}
    raw_path = collection.get("md_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "skipped": "no_log"}
    path = Path(raw_path).resolve()
    try:
        path.relative_to(WECHAT_DIR.resolve())
    except ValueError:
        return {"ok": False, "skipped": "outside_wechat"}
    if not path.is_file() or not path.name.endswith("_wechat_raw.md") or is_protected_subtree(path):
        return {"ok": False, "skipped": "invalid_log"}
    if onboarding_settings().get("brief_mode", "daily") != "wechat":
        return {"ok": False, "skipped": "mode"}
    return generate_daily_brief("wechat")
