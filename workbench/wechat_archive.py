"""微信归档：记录、详情、分析/落地摘要与给模型的正文（无 HTTP 依赖）。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict

from config import WECHAT_DIR, is_protected_subtree, wechat_session_rules
from storage import load_json, normal_wechat_archive_bytes, recent_wechat_files, safe_wechat_file
import onboarding
import wechat_collect_runtime as collect_runtime
import wechat_rules


def run_id_for(raw_path):
    """Derive the archive run ID from either generation of archive filename."""
    stem = Path(raw_path).stem
    return stem[: -len("_wechat_raw")] if stem.endswith("_wechat_raw") else stem


def wechat_collection_start():
    from scripts.wechat_collector import last_collection_start
    return last_collection_start(WECHAT_DIR / "_watermark.json")


def _archive_text_for_model(raw_path):
    """一份归档里可以交给模型的正文：仅归档/不采集会话整段剔除。

    写信箱摘要（简报）和分析走同一条路：两份都是从归档原文里取字，只保护
    其中一处等于没保护。返回剔除后的正文、被剔除的会话名、以及归档这层判断
    不了的规则条数。
    """
    text = normal_wechat_archive_bytes(raw_path).decode("utf-8", errors="replace")
    structured = _structured_scope_labels(raw_path)
    labels, unresolved = ((structured, 0) if structured is not None else
                          collect_runtime.off_model_rules(onboarding.wechat_config_path()))
    stripped, excluded = _strip_archive_only_sections(text, labels)
    return stripped, excluded, unresolved


def _structured_scope_labels(raw_path):
    """Resolve identifiable archive rows against the current policy before model use."""
    path = Path(raw_path).with_suffix(".json")
    if not safe_wechat_file(path, Path(raw_path).parent):
        return None
    payload = load_json(path)
    tiers = payload.get("tiers") if isinstance(payload, dict) else None
    if not isinstance(tiers, dict):
        return None
    rows = [row for tier in tiers.values() if isinstance(tier, list)
            for row in tier if isinstance(row, dict) and row.get("chat")]
    if not rows or not all(row.get("session_id") and type(row.get("is_group")) is bool for row in rows):
        return None
    config_path = onboarding.wechat_config_path()
    document = load_json(config_path) if config_path.is_file() else {}
    fixed = set(document.get("sessions") or ()) if not document.get("dynamic_only") else set()
    summary = wechat_rules.summarize(
        [{**row, "username": row["session_id"]} for row in rows],
        rules=wechat_rules.effective_rules(document),
        session_rules=wechat_session_rules(document.get("session_rules") or {}),
        filters=wechat_rules.builtin_filters(document), fixed_names=fixed,
    )
    return {row["name"].strip().casefold() for row in summary["rows"] if row["action"] != "collect"}


def _latest_wechat_excerpt():
    files = recent_wechat_files(WECHAT_DIR, "*_wechat_raw.md")
    if not files:
        return ""
    text, _, _ = _archive_text_for_model(files[0])
    return text if len(text) <= 5000 else text[-5000:].partition("\n")[2]


def wechat_proposals_path(raw_path):
    return raw_path.with_name(raw_path.stem + "_proposals.json")


_WECHAT_SECTION_RE = re.compile(r"^### (.+?)（\d+ 条）\s*$", re.M)


def _strip_archive_only_sections(text, labels):
    """把「仅归档」会话的正文从送模型的文本里整段拿掉。

    采集侧已经不会把这类会话写进普通归档，但改造之前产出的归档里还带着它们，
    而分析只看文件路径不看内容——不挡的话，分析一份旧归档就等于把这些会话的
    原文发给了模型。返回处理后的正文与被剔除的会话名。
    """
    if not labels:
        return text, []
    marks = list(_WECHAT_SECTION_RE.finditer(text))
    dropped = []
    kept = [text[:marks[0].start()] if marks else text]
    for index, match in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        if match.group(1).strip().casefold() in labels:
            dropped.append(match.group(1).strip())
            continue
        kept.append(text[match.start():end])
    stripped = re.sub(r"^\|[^|\n]*\|([^|\n]*)\|.*$\n?",
                      lambda row: "" if row.group(1).strip().casefold() in labels else row.group(0),
                      "".join(kept), flags=re.M)
    return stripped, dropped


_WECHAT_WINDOW_LINE = re.compile(r"\*\*实际窗口\*\*：`([^`]+)`\s*~\s*`([^`]+)`(?:（跨度 ([\d.]+) 小时）)?")


_WECHAT_NOMINAL_LINE = re.compile(r"\*\*标称窗口\*\*：`([^`]+)`\s*~\s*`([^`]+)`")


_WECHAT_COUNT_LINE = re.compile(r"\*\*消息总数\*\*：(\d+)")


_WECHAT_BACKFILL_LINE = re.compile(r"\*\*补扫触发\*\*：(是|否)")


def _wechat_archive_header(text):
    """归档抬头里的窗口与条数（老归档只有 markdown，没有同目录的 json）。"""
    head = "\n".join(str(text or "").splitlines()[:40])
    found = {}
    if match := _WECHAT_WINDOW_LINE.search(head):
        found["start"], found["end"] = match.group(1), match.group(2)
        if match.group(3):
            found["hours"] = float(match.group(3))
    if match := _WECHAT_NOMINAL_LINE.search(head):
        found["nominal_start"], found["nominal_end"] = match.group(1), match.group(2)
    if match := _WECHAT_COUNT_LINE.search(head):
        found["messages"] = int(match.group(1))
    if match := _WECHAT_BACKFILL_LINE.search(head):
        found["backfilled"] = match.group(1) == "是"
    found.setdefault("nominal_start", "")
    found.setdefault("nominal_end", "")
    found.setdefault("backfilled", False)
    return found


def _wechat_archive_chats(payload):
    """同目录 json 里的会话分布：只看会话名与条数，不带任何消息正文。"""
    tiers = payload.get("tiers") if isinstance(payload, dict) else None
    if not isinstance(tiers, dict):
        return []
    chats = []
    for rows in tiers.values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("chat") or "").strip()
            count = row.get("count")
            if name and type(count) is int and count > 0:
                chats.append({"chat": name, "count": count})
    return sorted(chats, key=lambda row: row["count"], reverse=True)


def wechat_archive_record(raw_path):
    """一份归档的身份：文件、实际窗口、消息数、会话分布、有没有分析/落地结果。

    界面此前只显示一个笼统的「微信消息归档」+ 修改时间，用户没法把列表里的
    一条对上自己说的「12-04 03:36 那份」。这里把归档自己能说清的事实集中起来。
    """
    raw_path = Path(raw_path).resolve()
    record: Dict[str, Any] = {
        "filename": raw_path.name, "md_path": str(raw_path),
        "window": None, "messages": 0, "chats": [], "chats_count": 0,
        "attachments": False, "analyzed": False,
    }
    json_path = raw_path.with_name(raw_path.stem + ".json")
    payload = load_json(json_path) if json_path.is_file() else {}
    window = payload.get("window") if isinstance(payload, dict) else None
    if isinstance(window, dict) and window.get("end"):
        record["window"] = {
            "start": str(window.get("actual_start") or ""),
            "end": str(window.get("end") or ""),
            "nominal_start": str(window.get("nominal_start") or ""),
            "nominal_end": str(window.get("end") or ""),
            "hours": window.get("window_hours") if type(window.get("window_hours")) in (int, float) else None,
            "backfilled": bool(window.get("backfill_used")),
        }
    else:
        try:
            header = _wechat_archive_header(normal_wechat_archive_bytes(raw_path).decode("utf-8", "ignore"))
        except OSError:
            header = {}
        if header.get("start"):
            record["window"] = {"start": header["start"], "end": header.get("end", ""),
                                "nominal_start": header.get("nominal_start", ""),
                                "nominal_end": header.get("nominal_end", ""),
                                "hours": None, "backfilled": bool(header.get("backfilled"))}
        record["messages"] = int(header.get("messages") or 0)
    record["chats"] = _wechat_archive_chats(payload)
    record["chats_count"] = len(record["chats"])
    if not record["messages"]:
        record["messages"] = sum(row["count"] for row in record["chats"])
    attachments = raw_path.with_name(raw_path.stem.replace("_wechat_raw", "") + "_attachments.md")
    if not attachments.is_file():
        attachments = raw_path.with_name(raw_path.stem + "_attachments.md")
    record["attachments"] = safe_wechat_file(attachments, WECHAT_DIR)
    proposals = wechat_proposals_path(raw_path)
    record["analyzed"] = proposals.is_file()
    return record


def _wechat_analysis_summary(raw_path):
    """已落盘的一轮分析：覆盖到哪一段、跑了多少分片、提了哪些候选。"""
    path = wechat_proposals_path(raw_path)
    if not path.is_file():
        return None
    try:
        stored = load_json(path)
    except (OSError, ValueError):
        return None
    if not isinstance(stored, dict):
        return None
    return {
        "ok": bool(stored.get("ok")),
        "status": str(stored.get("status") or ""),
        "model_used": str(stored.get("model_used") or ""),
        "generated_at": str(stored.get("generated_at") or ""),
        "chunks": stored.get("chunks") if isinstance(stored.get("chunks"), dict) else {},
        "unprocessed_chunks": int(stored.get("unprocessed_chunks") or 0),
        "incomplete_reason": str(stored.get("incomplete_reason") or ""),
        "input_chars": int(stored.get("input_chars") or 0),
        "analyzed_chars": int(stored.get("analyzed_chars") or 0),
        "archive_chars": int(stored.get("archive_chars") or 0),
        "truncated": bool(stored.get("truncated")),
        # 只回个数：被跳过的会话名不往外带，界面也不必知道是谁。
        "excluded_sessions": len(stored.get("excluded_sessions") or []),
        "unresolved_off_model_rules": int(stored.get("unresolved_off_model_rules") or 0),
        "chunk_failures": [{"chunk": int(row.get("chunk") or 0), "reason": str(row.get("reason") or ""),
                            "kind": str(row.get("kind") or "other")}
                           for row in (stored.get("chunk_failures") or []) if isinstance(row, dict)],
        "proposals": [{"summary": str(row.get("summary") or ""), "kind": str(row.get("kind") or "task"),
                       "mode": str(row.get("mode") or "create"), "category": str(row.get("category") or ""),
                       "due_at": str(row.get("due_at") or ""), "start_at": str(row.get("start_at") or ""),
                       "goal": str(row.get("goal") or "")}
                      for row in (stored.get("proposals") or []) if isinstance(row, dict)],
    }


def wechat_archive_detail(raw_path):
    raw_path = Path(raw_path).resolve()
    from llm_service import effective_model_label

    text, _, _ = _archive_text_for_model(raw_path)
    return {"archive": wechat_archive_record(raw_path),
            "analysis": _wechat_analysis_summary(raw_path),
            "model_scope": {"sessions": list(dict.fromkeys(match.group(1) for match in _WECHAT_SECTION_RE.finditer(text))),
                            "model_label": effective_model_label(conversation=False)}}


def resolve_wechat_archive(value):
    """把界面给的 md_path / filename 收成 WECHAT_DIR 里的一份归档，别的都拒绝。"""
    raw_path = Path(str(value or "").strip())
    if not raw_path.name or raw_path.name in {".", ".."}:
        raise ValueError("请选择有效的微信归档。")
    if not raw_path.is_absolute():
        raw_path = WECHAT_DIR / raw_path.name
    raw_path = raw_path.resolve()
    root = WECHAT_DIR.resolve()
    try:
        relative = raw_path.relative_to(root)
    except ValueError:
        raise ValueError("只能查看本机微信归档目录里的记录。") from None
    if (len(relative.parts) != 1 or is_protected_subtree(relative) or not raw_path.is_file()
            or not raw_path.name.endswith("_wechat_raw.md")):
        raise ValueError("只能查看本机微信归档目录里的记录。")
    return raw_path
