#!/usr/bin/env python3
"""
独立微信增量采集脚本
- 彻底脱离 WorkBuddy 与滴答清单
- 严格保留原文，不做脱敏处理
- 支持基于水位线的断电/休眠补扫（上限可配置，默认 7 天）
"""

from __future__ import annotations

import argparse
import builtins
import datetime as dt
import io
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent.parent
# Navigation containers appear in SessionTable but have no chat message table.
DYNAMIC_SESSION_CONTAINERS = {"@placeholder_foldgroup", "brandsessionholder", "brandservicesessionholder"}
_WORKBENCH_DIR = str(BASE_DIR / "workbench")
if _WORKBENCH_DIR not in sys.path:
    sys.path.insert(0, _WORKBENCH_DIR)
from config import WECHAT_DIR, is_protected_subtree
from config import WECHAT_ARCHIVE_ONLY_DIR, protected_wechat_subtrees, resolve_wechat_child, wechat_session_rules
from wechat_rules import builtin_filters, effective_rules, resolve_action
from collect_deadline import checkpoint
from storage import atomic_write_text, safe_wechat_file
import wechat_collect_runtime as runtime
from wechat_diagnostics import configured_private_values, redact_error
from wechat_collect_query import (
    CLI_TIMEOUT_SECONDS,
    WECHAT_CLI_ENV_DROP,
    build_wechat_cli_env,
    discover_dynamic_groups,
    discover_dynamic_sessions,
    fetch_chat_history,
    fetch_recent_sessions,
    render_isolated_markdown,
    render_markdown,
    run_wechat_cli,
)
import workbench_runtime


INBOX_DIR = WECHAT_DIR
WATERMARK_PATH = INBOX_DIR / "_watermark.json"


def configure_paths(inbox: Path) -> None:
    global INBOX_DIR, WATERMARK_PATH
    INBOX_DIR = inbox
    WATERMARK_PATH = inbox / "_watermark.json"


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    checkpoint()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        checkpoint()
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def parse_dt(value: str) -> dt.datetime:
    return dt.datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")


def format_dt(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


# wechat-cli runs in its own Python venv. Inherited interpreter variables from a
# uv shim (PYTHONHOME/PYTHONPATH/...) make it load workbench's stdlib and fail
# with "SRE module mismatch", so strip them before every CLI invocation.


def last_collection_start(watermark_path: Path) -> Optional[str]:
    return collection_watermark(watermark_path)[0]


def collection_watermark(watermark_path: Path) -> Tuple[Optional[str], str]:
    try:
        saved = load_json(watermark_path)
        stamp = saved.get("last_end_time")
        if stamp is None and saved.get("reset") is True:
            return None, "unset"
        return format_dt(parse_dt(stamp)), "file"
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    for path in sorted(watermark_path.parent.glob("*_wechat_raw.json"), reverse=True):
        # Only the pre-journal format can supply a migrated cursor. New archives
        # are written before cursor advancement and may deliberately leave the cursor unchanged.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{4}_wechat_raw\.json", path.name):
            continue
        if not safe_wechat_file(path, watermark_path.parent):
            continue
        try:
            report = load_json(path)
            if not report.get("errors"):
                return format_dt(parse_dt(report["window"]["end"])), "legacy_archive"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return None, "unset"


def undo_watermark(inbox, expected_end, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Missing run identity")
    path = resolve_wechat_child(inbox, "_watermark.json")
    lock = runtime.acquire_archive_lock(inbox)
    if lock is None:
        raise ValueError("Collection in progress")
    with lock:
        saved = load_json(path)
        latest = runtime.status(1).get("last_run") or {}
        if (not isinstance(saved, dict) or saved.get("run_id") != run_id or latest.get("run_id") != run_id
                or not expected_end or saved.get("last_end_time") != expected_end
                or "previous_end_time" not in saved):
            raise ValueError("Collection or watermark has changed")
        previous = saved["previous_end_time"]
        atomic_write_json(path, {"last_end_time": previous, "reset": previous is None,
                                 "undone_run_id": run_id})
        return previous


def compute_window(
    now: dt.datetime,
    hours: Optional[float],
    max_backfill_days: int,
    default_first_run_hours: float,
    watermark_path: Path,
    since_last: bool = False,
) -> Tuple[dt.datetime, dt.datetime, Dict[str, Any]]:
    end_dt = now.replace(microsecond=0)
    lookback_hours = hours if hours is not None else default_first_run_hours
    nominal_start = end_dt - dt.timedelta(hours=lookback_hours)

    last_end_str = None
    if since_last:
        last_end_str = last_collection_start(watermark_path)
    elif watermark_path.exists():
        try:
            wm = load_json(watermark_path)
            last_end_str = wm.get("last_end_time")
        except Exception:
            last_end_str = None

    backfill_used = False
    truncated = False
    if last_end_str and hours is None:
        last_end_dt = parse_dt(last_end_str)
        actual_start = last_end_dt if since_last else min(nominal_start, last_end_dt)
        if last_end_dt < nominal_start:
            backfill_used = True
    else:
        actual_start = nominal_start

    min_allowed = end_dt - dt.timedelta(days=max_backfill_days)
    if hours is None and not (since_last and last_end_str) and actual_start < min_allowed:
        actual_start = min_allowed
        truncated = True

    if actual_start >= end_dt:
        actual_start = end_dt - dt.timedelta(minutes=5)

    meta = {
        "nominal_start": format_dt(nominal_start),
        "actual_start": format_dt(actual_start),
        "end": format_dt(end_dt),
        "last_watermark_end": last_end_str,
        "backfill_used": backfill_used,
        "truncated_by_max_days": truncated,
        "window_hours": round((end_dt - actual_start).total_seconds() / 3600.0, 2),
    }
    return actual_start, end_dt, meta


def collect_attachments_for_tiers(
    cli_path: str,
    tiers: List[Tuple[str, List[Dict[str, Any]]]],
    start_str: str,
    end_str: str,
    limit: int,
    att_cfg: Dict[str, Any],
    warnings: List[str],
    *,
    track_progress: bool = True,
) -> List[Dict[str, Any]]:
    if not att_cfg.get("enabled", True):
        if track_progress:
            runtime.skip("attachments")
        return []

    records: List[Dict[str, Any]] = []
    seen_paths: set = set()
    file_line_re = re.compile(r"^\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\]\s+([^:]+):\s+\[文件\]\s+(.+)$")

    candidates = [(label, row) for label, results in tiers for row in results
                  if row["ok"] and row["count"] and any("[文件]" in m for m in row["messages"])]
    if track_progress:
        runtime.begin("attachments", unit="sessions", total=len(candidates))
    for tier_label, r in candidates:
        try:
            media_res = fetch_chat_history(cli_path, r.get("session_id", r["chat"]),
                                           start_str, end_str, limit, with_media=True)
            if not media_res["ok"]:
                # A media read failure only loses this session's attachments; the
                # messages themselves already landed. Counting it as a hard error
                # would freeze the watermark and replay the same window forever.
                detail = redact_error(media_res.get("error"), private=(r["chat"],)) or "读取附件历史失败"
                warnings.append(detail)
                if track_progress:
                    runtime.advance(failed=True, error_detail=detail)
                continue
            for m in media_res["messages"]:
                if "[文件]" not in m:
                    continue
                lines = [ln.strip() for ln in str(m).splitlines() if ln.strip()]
                m_head = file_line_re.match(lines[0]) if lines else None
                msg_time = m_head.group(1) if m_head else ""
                sender = m_head.group(2).strip() if m_head else ""
                filename = m_head.group(3).strip() if m_head else lines[0]
                local_path_str = lines[1] if len(lines) > 1 and (":/" in lines[1] or ":\\" in lines[1]) else ""

                item: Dict[str, Any] = {
                    "tier": tier_label,
                    "chat": r["chat"],
                    "time": msg_time,
                    "sender": sender,
                    "filename": filename,
                    "local_path": local_path_str,
                    "eligible": False,
                    "skip_reason": None,
                    "size_bytes": None,
                }
                if not local_path_str:
                    item["skip_reason"] = "未解析到本地路径（微信端可能未下载）"
                    records.append(item)
                    continue
                p = Path(local_path_str)
                if not p.exists() or not p.is_file():
                    item["skip_reason"] = "本地磁盘不存在（微信端未下载）"
                    records.append(item)
                    continue
                key = str(p.resolve())
                if key in seen_paths:
                    continue
                seen_paths.add(key)

                # 只登记文件名与路径：文件留在微信自己的目录里，不复制、不上传。
                item["size_bytes"] = p.stat().st_size
                item["eligible"] = True
                records.append(item)

        except Exception:
            if track_progress:
                runtime.advance(failed=True)
            raise
        else:
            if track_progress:
                runtime.advance()
    return records


def render_attachments_markdown(window_meta: Dict[str, Any], records: List[Dict[str, Any]]) -> str:
    eligible = [r for r in records if r["eligible"]]
    skipped = [r for r in records if not r["eligible"]]
    lines: List[str] = [
        "# 微信群聊与私聊文件登记（只记文件名与路径，不复制文件）",
        "",
        f"- **实际窗口**：`{window_meta['actual_start']}` ~ `{window_meta['end']}`",
        f"- **命中文件总数**：{len(records)} 份（可挂卡 {len(eligible)} 份，跳过 {len(skipped)} 份）",
        f"- **文件位置**：仍在微信自己的下载目录里，工作台只登记路径，不搬运、不上传",
        "",
        "## 文件清单",
        "| 时间 | 会话 | 发送人 | 文件名 | 大小 | 状态 |",
        "| :--- | :--- | :--- | :--- | ---: | :--- |",
    ]
    for r in records:
        sz = f"{round(r['size_bytes'] / 1024, 1)} KB" if r["size_bytes"] is not None else "-"
        st = "可挂到卡片" if r["eligible"] else (r["skip_reason"] or "跳过")
        lines.append(f"| {r['time']} | {r['chat']} | {r['sender']} | {r['filename']} | {sz} | {st} |")
    lines.append("")

    if eligible:
        lines.append("## 本机路径（零拷贝）")
        lines.append("")
        for r in eligible:
            lines.append(f"- **{r['filename']}**（{r['chat']} · {r['sender']} · {r['time']}）")
            lines.append(f"  `{r['local_path']}`")
        lines.append("")

    return "\n".join(lines)


def capture_collection(args, *, stderr=None):
    """Capture this collector's output without redirecting other threads."""
    output = io.StringIO()
    diagnostics = io.StringIO() if stderr is None else stderr
    def capture(*values, **kwargs):
        # pythonw.exe has no standard streams. An omitted file still means
        # result output even when the explicit sys.stderr argument is None.
        stream = kwargs.pop("file", output)
        builtins.print(*values, **kwargs, file=diagnostics if stream is sys.stderr else output)

    previous_print = globals().get("print")
    globals()["print"] = capture
    try:
        code = _run_collection(args)
    finally:
        if previous_print is None:
            del globals()["print"]
        else:
            globals()["print"] = previous_print
    return code, output.getvalue(), diagnostics.getvalue() if stderr is None else ""


def main() -> int:
    from config import TEST_MODE, WECHAT_DIR
    from onboarding import settings, wechat_config_path

    parser = argparse.ArgumentParser(description="微信增量采集与本地归档")
    parser.add_argument("--config", default=str(wechat_config_path()), help="配置文件路径")
    parser.add_argument("--hours", type=float, default=None, help="手动指定回溯小时数（忽略水位线回退）")
    parser.add_argument("--since-last", action="store_true", help="从上次成功采集的开始时间回溯")
    parser.add_argument("--no-advance", action="store_true", help="不推进水位线 _watermark.json")
    args = parser.parse_args()
    if TEST_MODE:
        parser.error("WeChat collection is disabled in isolated test mode.")

    config_path = Path(args.config)

    def collect(cli_path):
        args.cli_path = cli_path
        configure_paths(WECHAT_DIR)
        return capture_collection(args, stderr=sys.stderr)

    try:
        result = runtime.run_collection("cli", config_path, WECHAT_DIR, settings(), collect)
    except runtime.ArchiveLockError as exc:
        detail = redact_error(exc, private=configured_private_values(config_path))
        print(json.dumps({"ok": False, "error": detail}, ensure_ascii=False))
        return 1
    except Exception as exc:  # noqa: BLE001 - 以结构化错误返回
        detail = redact_error(exc, private=configured_private_values(config_path))
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {detail}",
                          "total_messages": 0}, ensure_ascii=False))
        return 1
    if result.rejected:
        code, error = runtime.ADMISSION_ERRORS[result.code]
        payload = {"ok": False, "error_code": code, "error": error}
        if result.code == 3:
            payload["locked"] = True
            payload["total_messages"] = 0
        print(json.dumps(payload, ensure_ascii=False))
    elif result.code == 124:
        print(json.dumps({"ok": False, "error": result.error,
                          "error_code": runtime.TIMEOUT_ERROR_CODE}, ensure_ascii=False))
    elif result.output:
        print(result.output, end="")
    return result.code


def unique_archive_stamp(directory: Path, stamp: str) -> str:
    """Keep archive names at minute precision; suffix a second run in the same minute."""
    candidate = stamp
    index = 2
    while (directory / f"{candidate}_wechat_raw.md").exists() or (directory / f"{candidate}_wechat_raw.json").exists():
        candidate = f"{stamp}-{index}"
        index += 1
    return candidate


def isolated_archive_dir(subfolder, protected):
    destination = resolve_wechat_child(INBOX_DIR, subfolder)
    relative = destination.relative_to(INBOX_DIR.resolve())
    if (relative.as_posix() != WECHAT_ARCHIVE_ONLY_DIR
            and (is_protected_subtree(relative) or is_protected_subtree(relative, subtrees=protected))):
        raise ValueError("Isolated archive subfolder is protected")
    return destination


def _run_collection(args: argparse.Namespace) -> int:

    cfg = load_json(Path(args.config))
    cli_path = getattr(args, "cli_path", None) or cfg.get("cli_path", cfg.get("wechat_cli", ""))
    if not Path(cli_path).exists():
        runtime.complete("failed", error_detail="wechat-cli not found")
        print("ERROR: wechat-cli not found", file=sys.stderr)
        return 2

    now = workbench_runtime.clock().now()
    previous_end, _ = collection_watermark(WATERMARK_PATH)
    start_dt, end_dt, window_meta = compute_window(
        now=now,
        hours=args.hours,
        max_backfill_days=int(cfg.get("max_backfill_days", 7)),
        default_first_run_hours=float(cfg.get("default_first_run_hours", 24)),
        watermark_path=WATERMARK_PATH,
        since_last=getattr(args, "since_last", False),
    )
    start_str = format_dt(start_dt)
    end_str = format_dt(end_dt)
    limit = int(cfg.get("history_limit", 500))

    rules = wechat_session_rules(cfg.get("session_rules", {}))
    rule_list = effective_rules(cfg)
    filters = builtin_filters(cfg)
    sources = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
    isolated_cfgs: List[Dict[str, Any]] = list(cfg.get("isolated_sessions", []))
    protected = [
        tuple(part.casefold() for part in value.split("/"))
        for value in protected_wechat_subtrees(INBOX_DIR, cfg.get("protected_subtrees", []))
    ]
    dynamic_only = cfg.get("dynamic_only") is True
    fixed_names = [] if dynamic_only else cfg.get("sessions", [])

    errors: List[str] = []
    dyn_group_cfg = dict(cfg.get("dynamic_groups") or {})
    dyn_dm_cfg = dict(cfg.get("dynamic_context") or {})
    # A config written in the new shape carries `sources` instead of a per-source
    # flag. Configs that predate it keep their historical defaults: dynamic groups
    # off unless switched on, private chats on.
    if isinstance(sources, dict) and sources:
        dyn_group_cfg["enabled"] = sources.get("groups", True) is True
        dyn_dm_cfg["enabled"] = sources.get("private", True) is True
    else:
        dyn_group_cfg.setdefault("enabled", False)
        dyn_dm_cfg.setdefault("enabled", True)
    if dynamic_only and not (dyn_group_cfg.get("enabled") or dyn_dm_cfg.get("enabled", True)
                             or isolated_cfgs or "archive_only" in rules.values()):
        detail = "仅动态采集模式下，至少需要启用一种会话来源。"
        runtime.complete("failed", error_detail=detail)
        print(json.dumps({"ok": False, "error": detail}, ensure_ascii=False))
        return 1

    runtime.begin("discover")
    recent_items: List[Dict[str, Any]] = []
    use_session_ids = bool(rules or rule_list or isolated_cfgs)
    if use_session_ids or dyn_group_cfg.get("enabled", False) or dyn_dm_cfg.get("enabled", True):
        query_limit = max(
            int(dyn_group_cfg.get("sessions_query_limit", 300)),
            int(dyn_dm_cfg.get("sessions_query_limit", 300)),
        )
        recent_items, sess_err = fetch_recent_sessions(cli_path, query_limit)
        if sess_err:
            errors.append(sess_err)

    legacy_names = {item["chat"] for item in isolated_cfgs}
    recent_rules = {item.get("username"): item.get("chat") for item in recent_items
                    if item.get("username") in rules}
    restricted_ids = {username for username, action in rules.items() if action != "collect"}
    protected_names = legacy_names | restricted_ids | {recent_rules[id] for id in restricted_ids if recent_rules.get(id)}
    primary_names = [name for name in fixed_names if name not in protected_names]
    session_labels = {row["username"].strip(): row["chat"].strip() for row in recent_items
                      if row.get("username") and row.get("chat")}
    sessions_by_id = {row["username"]: row for row in recent_items if row.get("username")}
    protected_labels = {name.casefold() for name in protected_names}
    if use_session_ids:
        # With rules in force, never pass an unverified display name to history.
        unambiguous = {}
        for username, name in session_labels.items():
            key = name.casefold()
            unambiguous[key] = None if key in unambiguous else username
        candidates = [name if name in session_labels else unambiguous.get(name.casefold())
                      for name in primary_names if name.casefold() not in protected_labels]
        if None in candidates:
            errors.append("???????????????????????")
        primary_names = list(dict.fromkeys(
            target for target in candidates
            if target and target not in protected_names and session_labels[target].casefold() not in protected_labels
        ))

    decisions = {username: resolve_action(row, rules=rule_list, session_rules=rules,
                                          filters=filters, fixed=username in primary_names)
                 for username, row in sessions_by_id.items()}
    superseded_names = set(rules) | set(recent_rules.values())
    isolated_cfgs = [item for item in isolated_cfgs if item["chat"] not in superseded_names]
    isolated_cfgs.extend({"chat": username, "subfolder": WECHAT_ARCHIVE_ONLY_DIR}
                         for username, rule in rules.items() if rule == "archive_only")
    reserved = set(primary_names) | protected_names | {item["chat"] for item in isolated_cfgs}
    dyn_group_names = discover_dynamic_groups(
        recent_items, start_dt, end_dt, dyn_group_cfg, reserved, True,
        rules=rule_list, session_rules=rules, filters=filters, include_archive_only=True)
    dyn_dm_names, dyn_err = discover_dynamic_sessions(
        cli_path, start_dt, end_dt, dyn_dm_cfg, reserved | set(dyn_group_names), recent_items, True,
        rules=rule_list, session_rules=rules, filters=filters, include_archive_only=True)
    if dyn_err and dyn_err not in errors:
        errors.append(dyn_err)

    selected = primary_names + dyn_group_names + dyn_dm_names
    archive_only = [name for name in selected if decisions.get(name, {}).get("action") == "archive_only"]
    pending_ids = {name for name in archive_only if decisions[name]["source"] == "pending"}
    isolated_cfgs.extend({"chat": name, "subfolder": WECHAT_ARCHIVE_ONLY_DIR} for name in archive_only)
    isolated_names = [item["chat"] for item in isolated_cfgs]
    for item in isolated_cfgs:
        checkpoint()
        isolated_archive_dir(item["subfolder"], protected)

    primary_names = [name for name in primary_names if decisions.get(name, {}).get("action", "collect") == "collect"]
    dyn_group_names = [name for name in dyn_group_names if decisions[name]["action"] == "collect"]
    dyn_dm_names = [name for name in dyn_dm_names if decisions[name]["action"] == "collect"]
    if errors:
        runtime.complete("failed", error_detail=errors[-1])

    tier_defs: List[Tuple[str, List[str]]] = []
    if primary_names:
        tier_defs.append(("固定监控会话", primary_names))
    tier_defs.append(("动态活跃群聊（黑名单排除后）", dyn_group_names))
    tier_defs.append(("动态活跃私聊", dyn_dm_names))

    tiers: List[Tuple[str, List[Dict[str, Any]]]] = []
    runtime.begin("history", unit="sessions", total=sum(len(names) for _, names in tier_defs))
    for label, names in tier_defs:
        results = []
        for name in names:
            r = fetch_chat_history(cli_path, name, start_str, end_str, limit)
            if name in sessions_by_id:
                r.update(chat=session_labels.get(name, name), session_id=name,
                         is_group=sessions_by_id[name].get("is_group", False))
            results.append(r)
            if not r["ok"]:
                r["error"] = redact_error(r.get("error"), private=(name,))
                errors.append(f"[{label}] {r['chat']}: {r['error']}")
            runtime.advance(failed=not r["ok"], error_detail=r.get("error"))
        tiers.append((label, results))

    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    runtime.begin("archive")
    stamp = unique_archive_stamp(INBOX_DIR, runtime.archive_stamp(end_dt))
    run_id = runtime.current_run_id() or uuid.uuid4().hex
    md_path = INBOX_DIR / f"{stamp}_wechat_raw.md"
    json_path = INBOX_DIR / f"{stamp}_wechat_raw.json"

    md_text = render_markdown(window_meta, tiers, errors, isolated_names=isolated_names)
    checkpoint()
    atomic_write_text(md_path, md_text)

    raw_payload = {
        "window": window_meta,
        "errors": errors,
        "isolated_count": len(isolated_names),
        "tiers": {label: results for label, results in tiers},
    }
    atomic_write_json(json_path, raw_payload)
    runtime.record_artifacts(md_path, json_path)
    if not errors or any(r["ok"] for _, results in tiers for r in results):
        runtime.mark_usable()

    att_cfg = cfg.get("attachments", {})
    attachment_warnings: List[str] = []
    att_records = collect_attachments_for_tiers(
        cli_path=cli_path,
        tiers=tiers,
        start_str=start_str,
        end_str=end_str,
        limit=limit,
        att_cfg=att_cfg,
        warnings=attachment_warnings,
    )
    att_md_path: Optional[Path] = None
    att_json_path: Optional[Path] = None
    if att_records:
        att_md_path = INBOX_DIR / f"{stamp}_attachments.md"
        att_json_path = INBOX_DIR / f"{stamp}_attachments.json"

    runtime.begin("isolated", unit="sessions", total=len(isolated_cfgs))
    isolated_outputs: List[Dict[str, Any]] = []
    pending_archived = {}
    for index, item in enumerate(isolated_cfgs, start=1):
        chat = item["chat"]
        sub = item["subfolder"]
        iso_limit = int(item.get("history_limit", limit))
        iso_res = fetch_chat_history(cli_path, chat, start_str, end_str, iso_limit)
        if not iso_res["ok"]:
            errors.append(f"[独立分流] {chat}: {iso_res['error']}")
        checkpoint()
        iso_dir = isolated_archive_dir(sub, protected)
        iso_dir.mkdir(parents=True, exist_ok=True)
        iso_md = iso_dir / f"{stamp}_isolated_{index}.md"
        iso_json = iso_dir / f"{stamp}_isolated_{index}.json"
        checkpoint()
        atomic_write_text(iso_md, render_isolated_markdown(window_meta, iso_res))
        previous_errors = len(errors)
        previous_warnings = len(attachment_warnings)
        local_attachments = []
        if iso_res["ok"] and any("[文件]" in message for message in iso_res["messages"]):
            local_attachments = collect_attachments_for_tiers(
                cli_path, [("仅归档", [iso_res])], start_str, end_str, iso_limit,
                att_cfg, attachment_warnings, track_progress=False)
        for attachment in local_attachments:
            # 只登记路径：文件留在微信自己的目录，不复制进归档子目录。
            attachment.setdefault("source", "isolated")
        atomic_write_json(iso_json, {"window": window_meta, "result": iso_res, "attachments": local_attachments})
        if chat in pending_ids and iso_res["ok"] and iso_res["count"]:
            pending_archived[chat] = {"username": chat, "chat": session_labels[chat],
                                     "is_group": bool(sessions_by_id[chat].get("is_group"))}
        runtime.advance(failed=not iso_res["ok"] or len(errors) > previous_errors
                        or len(attachment_warnings) > previous_warnings,
                        error_detail=iso_res.get("error")
                        or (attachment_warnings[-1] if len(attachment_warnings) > previous_warnings
                            else (errors[-1] if len(errors) > previous_errors else None)))
        if iso_res["ok"]:
            runtime.mark_usable()
        isolated_outputs.append({
            "chat": chat,
            "subfolder": sub,
            "count": iso_res["count"],
            "md_path": str(iso_md),
        })

    if pending_archived:
        from wechat_rules import pending_archive_sessions
        review_dir = isolated_archive_dir(WECHAT_ARCHIVE_ONLY_DIR, protected)
        pending_sessions = pending_archive_sessions(review_dir)
        atomic_write_json(review_dir / "pending_sessions.json", {**pending_sessions, **pending_archived})

    if att_md_path is not None:
        checkpoint()
        atomic_write_text(att_md_path, render_attachments_markdown(window_meta, att_records))
        runtime.record_artifacts(att_md_path)
        if att_json_path is not None:
            atomic_write_json(att_json_path, {"window": window_meta, "records": att_records})
            runtime.record_artifacts(att_json_path)

    try:
        runtime.skip("binding", reason="附件只登记路径，由用户在卡片「参考原件」里手动勾选")
    except Exception as exc:  # noqa: BLE001 - 状态日志异常也不能阻断水位线
        print(f"WARN: 无法记录附件绑定运行状态: {redact_error(exc)}", file=sys.stderr)
    binding_summary: Dict[str, Any] = {"enabled": False, "mode": "manual"}
    binding_failed = False

    try:
        runtime.begin("watermark")
    except Exception as exc:
        if not binding_failed:
            raise
        print(f"WARN: 无法记录水位线运行状态: {redact_error(exc)}", file=sys.stderr)
    watermark_advanced = False
    if not args.no_advance and not errors:
        atomic_write_json(
            WATERMARK_PATH,
            {
                "last_end_time": end_str,
                "last_run_at": format_dt(workbench_runtime.clock().now()),
                "last_file": md_path.name,
                "run_id": run_id,
                "previous_end_time": previous_end,
            },
        )
        watermark_advanced = True
    else:
        runtime.skip("watermark", reason="本次选择保留水位线" if args.no_advance else "采集阶段有错误，保留原水位线")

    total_msgs = sum(r["count"] for _, results in tiers for r in results)
    att_eligible = sum(1 for r in att_records if r["eligible"])
    summary = {
        "run_id": run_id,
        "archive_stamp": stamp,
        "window": window_meta,
        "sessions_scanned": {label: len(results) for label, results in tiers},
        "total_messages": total_msgs,
        "attachments_summary": {
            "total_found": len(att_records),
            "registered": att_eligible,
            "skipped": len(att_records) - att_eligible,
            "index_md_path": str(att_md_path) if att_md_path else None,
            "index_json_path": str(att_json_path) if att_json_path else None,
            "mode": "index_only",
        },
        "isolated_outputs": isolated_outputs,
        "binding_summary": binding_summary,
        "attachment_warnings": attachment_warnings,
        "errors_count": len(errors),
        "md_path": str(md_path),
        "json_path": str(json_path),
        "watermark_advanced": watermark_advanced,
    }
    runtime.record_outcomes(messages=total_msgs, watermark_before=previous_end,
                            watermark_after=end_str if watermark_advanced else previous_end)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
