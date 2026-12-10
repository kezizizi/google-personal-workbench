"""新会话确认后补分析已保存的消息（ADR-0040，修订 ADR-0034 的一句话）。

没有规则覆盖的会话第一次出现时，消息只存进受保护的本机归档（`_archive_only/*_isolated_*.json`），
在用户同意之前不会发给模型。用户把它改成「采集并分析」的那一刻，已存下的、最近 30 天内、还没分析过的
消息合成一个批次，走和整轮分析相同的流程（ADR-0032）；失败即停、不登记部分结果，可重试。

状态记在受保护目录里的 `backfill_state.json`：
    requested  已确认、等待补分析的会话（会话 ID → 确认时间）
    marks      每个会话已处理过的消息指纹（分析过或因过期跳过），保证同一条消息只补一次
    last       最近一次补分析的结果或失败原因
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

import analysis_stream
import wechat_jobs
import wechat_rules
import workbench_runtime
from config import LOGGER, WECHAT_ARCHIVE_ONLY_DIR, WECHAT_DIR, resolve_wechat_child, wechat_session_rules
from storage import atomic_write_json, load_json

SOURCE_LABEL = "新会话确认后补分析"
WINDOW_DAYS = 30
_STATE_NAME = "backfill_state.json"
_STAMP = re.compile(r"^\[(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})")
_state_lock = threading.RLock()
_run_lock = threading.Lock()
_job_id: Optional[str] = None


def _directory():
    return resolve_wechat_child(WECHAT_DIR, WECHAT_ARCHIVE_ONLY_DIR)


def _now() -> dt.datetime:
    return workbench_runtime.clock().now().replace(tzinfo=None)


class StateCorrupt(RuntimeError):
    """The state file exists but cannot be read: never fall back to "nothing analysed yet"."""


CORRUPT_MESSAGE = "补分析的记录文件已损坏，为避免重复分析已停止。请检查受保护归档目录里的 backfill_state.json。"


def _load_state() -> Dict[str, Any]:
    path = _directory() / _STATE_NAME
    try:
        state = load_json(path) if path.is_file() else {}
    except (OSError, ValueError):
        raise StateCorrupt(CORRUPT_MESSAGE) from None
    if not isinstance(state, dict):
        raise StateCorrupt(CORRUPT_MESSAGE)
    return {"requested": dict(state.get("requested") or {}), "marks": dict(state.get("marks") or {}),
            "last": state.get("last") if isinstance(state.get("last"), dict) else None}


def _save_state(state: Dict[str, Any]) -> None:
    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write_json(directory / _STATE_NAME, state)


def known_sessions() -> Dict[str, Dict[str, Any]]:
    """已保存消息、等待确认的会话（采集器记录的索引）。"""
    try:
        sessions = wechat_rules.pending_archive_sessions(_directory())
    except (OSError, ValueError):
        return {}
    if not isinstance(sessions, dict):
        return {}
    return {sid: {"username": sid, "chat": str(row.get("chat") or sid), "is_group": bool(row.get("is_group"))}
            for sid, row in sessions.items() if isinstance(row, dict)}


def decisions(document: Dict[str, Any], sessions: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """按采集器同样的输入，算出每个会话当前的处理方式。"""
    document = document if isinstance(document, dict) else {}
    fixed = set(document.get("sessions") or ()) if not document.get("dynamic_only") else set()
    try:
        overrides = wechat_session_rules(document.get("session_rules") or {})
        rules = wechat_rules.effective_rules(document)
    except Exception:  # noqa: BLE001 - 配置损坏时按“没有规则”处理，不触发任何分析
        return {sid: "archive_only" for sid in sessions}
    filters = wechat_rules.builtin_filters(document)
    return {sid: wechat_rules.resolve_action(row, rules=rules, session_rules=overrides, filters=filters,
                                             fixed=sid in fixed or row["chat"] in fixed)["action"]
            for sid, row in sessions.items()}


def _current_document() -> Dict[str, Any]:
    import onboarding
    path = onboarding.wechat_config_path()
    try:
        document = load_json(path) if path.is_file() else {}
    except (OSError, ValueError):
        document = {}
    return document if isinstance(document, dict) else {}


def _fingerprint(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]


def _stored_lines(session_id: str) -> List[Tuple[str, dt.datetime]]:
    """某个会话在受保护归档里的全部消息（按首次出现去重），带上用来判断新旧的时间。"""
    found: Dict[str, dt.datetime] = {}
    for path in sorted(_directory().glob("*_isolated_*.json")):
        try:
            payload = load_json(path)
        except (OSError, ValueError):
            continue
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict) or result.get("chat") != session_id or not result.get("ok"):
            continue
        window = payload.get("window") if isinstance(payload.get("window"), dict) else {}
        try:
            fallback = dt.datetime.strptime(str(window.get("end") or "")[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            fallback = _now()
        for line in result.get("messages") or []:
            if isinstance(line, str) and line.strip() and line not in found:
                match = _STAMP.match(line)
                stamp = fallback
                if match:
                    try:
                        stamp = dt.datetime.strptime(f"{match.group(1)} {match.group(2)}", "%Y-%m-%d %H:%M")
                    except ValueError:
                        pass
                found[line] = stamp
    return list(found.items())


def _pending_lines(session_id: str, marks: Dict[str, Any], now: dt.datetime) -> Dict[str, List[str]]:
    done = set(marks.get(session_id) or ())
    cutoff = now - dt.timedelta(days=WINDOW_DAYS)
    fresh, old = [], []
    for line, stamp in _stored_lines(session_id):
        if _fingerprint(line) in done:
            continue
        (fresh if stamp >= cutoff else old).append(line)
    return {"fresh": fresh, "old": old}


def _requested_collect(state: Dict[str, Any], document: Dict[str, Any]) -> List[str]:
    sessions = known_sessions()
    actions = decisions(document, sessions)
    return [sid for sid in state["requested"] if actions.get(sid) == "collect"]


def on_scope_saved(before: Dict[str, Any], after: Dict[str, Any]) -> None:
    """采集范围写入后调用：变成「采集并分析」的会话进入补分析；不再是的退出。"""
    sessions = known_sessions()
    if not sessions:
        return
    previous, current = decisions(before, sessions), decisions(after, sessions)
    with _state_lock:
        try:
            state = _load_state()
        except StateCorrupt:
            LOGGER.warning("Backfill state is unreadable; backfill paused.")
            return
        changed = False
        stamp = _now().strftime("%Y-%m-%d %H:%M:%S")
        for sid in sessions:
            if current[sid] == "collect" and previous[sid] != "collect" and sid not in state["requested"]:
                state["requested"][sid] = stamp
                changed = True
            elif current[sid] != "collect" and sid in state["requested"]:
                del state["requested"][sid]
                changed = True
        if changed:
            _save_state(state)
    if _requested_collect(state, after):
        try:
            start()
        except Exception:  # noqa: BLE001 - 补分析起不来也不能让规则保存失败
            LOGGER.warning("Could not start the confirmed-session backfill.")


def waiting(document: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """已确认会话里，还在等补分析的消息数。"""
    with _state_lock:
        try:
            state = _load_state()
        except StateCorrupt:
            return {"messages": 0, "sessions": 0, "skipped_old": 0}
    document = _current_document() if document is None else document
    now = _now()
    messages = skipped = sessions = 0
    for sid in _requested_collect(state, document):
        rows = _pending_lines(sid, state["marks"], now)
        messages += len(rows["fresh"])
        skipped += len(rows["old"])
        sessions += bool(rows["fresh"])
    return {"messages": messages, "sessions": sessions, "skipped_old": skipped}


def inbox_status() -> Optional[Dict[str, Any]]:
    """收件箱显示用：等待数量、正在跑的任务、最近一次结果（没有任何内容时为 None）。"""
    with _state_lock:
        try:
            state = _load_state()
        except StateCorrupt:
            return {"messages": 0, "sessions": 0, "skipped_old": 0, "job": None,
                    "last": {"ok": False, "error": CORRUPT_MESSAGE, "at": ""}}
    counts = waiting()
    job = wechat_jobs.status(_job_id) if _job_id else None
    running = bool(job and job["state"] == "running")
    if not (counts["messages"] or running or state["last"]):
        return None
    return {**counts, "last": state["last"],
            "job": ({"job_id": job["job_id"], "state": job["state"], "stage": job.get("stage", ""),
                     "progress": job.get("progress"), "elapsed_seconds": job["elapsed_seconds"]} if job else None)}


def _record_last(**fields: Any) -> None:
    with _state_lock:
        state = _load_state()
        state["last"] = {**fields, "at": _now().strftime("%Y-%m-%d %H:%M:%S")}
        _save_state(state)


def _render(batch: List[Tuple[str, List[str]]], now: dt.datetime) -> str:
    total = sum(len(lines) for _, lines in batch)
    lines = ["# 微信补分析（新会话确认后，已保存的消息）", "",
             f"- **补分析时间**：`{now.strftime('%Y-%m-%d %H:%M:%S')}`",
             f"- **消息总数**：{total} 条", "", "## 补分析消息原文", ""]
    for name, rows in batch:
        lines += [f"### {name}（{len(rows)} 条）", ""] + [f"- {row}" for row in rows] + [""]
    return "\n".join(lines)


def run(*, progress=None, cancel=None) -> Dict[str, Any]:
    """把已确认会话的待补消息合成一批分析；成功才登记候选并打标记。"""
    from llm_service import analyze_text_to_proposals
    from wechat_pipeline import qualify_wechat_proposals
    from import_sources import register_import_candidates

    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "busy": True, "error": "补分析正在进行。"}
    try:
        document = _current_document()
        sessions = known_sessions()
        now = _now()
        try:
            with _state_lock:
                state = _load_state()
        except StateCorrupt:
            return {"ok": False, "error": CORRUPT_MESSAGE}
        actions = decisions(document, sessions)
        # 只处理此刻仍是「采集并分析」的会话：改回仅归档的不再分析，已存消息保留。
        requested = [sid for sid in state["requested"] if actions.get(sid) == "collect"]
        batch, handled, skipped = [], {}, 0
        for sid in requested:
            rows = _pending_lines(sid, state["marks"], now)
            skipped += len(rows["old"])
            handled[sid] = [*rows["fresh"], *rows["old"]]
            if rows["fresh"]:
                batch.append((sessions[sid]["chat"], rows["fresh"]))
        total = sum(len(rows) for _, rows in batch)

        def settle(**fields):
            with _state_lock:
                latest = _load_state()
                for sid, lines in handled.items():
                    latest["marks"].setdefault(sid, [])
                    latest["marks"][sid] = sorted({*latest["marks"][sid], *(_fingerprint(line) for line in lines)})
                    # 运行期间被重新确认过的会话（时间戳变了）保留请求，由下一轮处理。
                    if latest["requested"].get(sid) == state["requested"].get(sid):
                        latest["requested"].pop(sid, None)
                for sid in [sid for sid in latest["requested"] if actions.get(sid) != "collect"
                            and latest["requested"][sid] == state["requested"].get(sid)]:
                    del latest["requested"][sid]
                latest["last"] = {**fields, "at": _now().strftime("%Y-%m-%d %H:%M:%S")}
                _save_state(latest)

        if not batch:
            fields = {"ok": True, "messages": 0, "candidates": 0, "skipped_old": skipped, "sessions": 0}
            if handled or state["requested"]:
                settle(**fields)
            return fields
        options = {key: value for key, value in (("progress", progress), ("cancel", cancel)) if value is not None}
        result = analyze_text_to_proposals(_render(batch, now), SOURCE_LABEL, **options)
        if result.get("ok"):
            raw_count = len(result.get("proposals") or [])
            qualify_wechat_proposals(result)
            if raw_count and result.get("dropped_no_evidence") == raw_count:
                failure = analysis_stream.AnalysisFailure(analysis_stream.EVIDENCE)
                result.update(ok=False, proposals=[], error=failure.reason, failure_cause=failure.cause)
        if not result.get("ok"):
            error = str(result.get("error") or "补分析失败。")
            _record_last(ok=False, error=error, messages=total, skipped_old=skipped, sessions=len(batch))
            return {"ok": False, "error": error, "failure_cause": str(result.get("failure_cause") or ""),
                    "messages": total, "skipped_old": skipped}
        stamp = now.strftime("%Y%m%d%H%M%S")
        proposals = result.get("proposals") or []
        for index, proposal in enumerate(proposals):
            proposal["source_key"] = f"backfill:{stamp}:{index}"
        rows = register_import_candidates(proposals, SOURCE_LABEL, f"backfill-{stamp}")
        summary = {"ok": True, "messages": total, "candidates": len(rows), "skipped_old": skipped,
                   "sessions": len(batch)}
        settle(**summary)
        return summary
    finally:
        _run_lock.release()


def start() -> Tuple[int, Dict[str, Any]]:
    """后台补分析一批；已有一批在跑时它会在结束前再检查一次新的确认。"""
    global _job_id

    def operation(job_id):
        outcome: Dict[str, Any] = {}
        for _ in range(5):
            outcome = run(progress=lambda *counts: wechat_jobs.progress(job_id, *counts),
                          cancel=wechat_jobs.cancel_event(job_id))
            if not outcome.get("ok"):
                break
            if not waiting()["messages"]:
                break
        return 200, outcome

    code, job = wechat_jobs.start("backfill", operation)
    if code == 202:
        _job_id = job["job_id"]
    return code, job


def dismiss() -> None:
    with _state_lock:
        state = _load_state()
        if state["last"]:
            state["last"] = None
            _save_state(state)
