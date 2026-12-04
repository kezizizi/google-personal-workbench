#!/usr/bin/env python3
"""
Phase 1-B 独立微信增量采集与 Google Drive 上传脚本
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
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent.parent
INBOX_DIR = BASE_DIR / "02_inbox" / "wechat"
WATERMARK_PATH = INBOX_DIR / "_watermark.json"
DRIVE_TIMEOUT_SECONDS = 120
# Navigation containers appear in SessionTable but have no chat message table.
DYNAMIC_SESSION_CONTAINERS = {"@placeholder_foldgroup", "brandsessionholder", "brandservicesessionholder"}
_WORKBENCH_DIR = str(BASE_DIR / "workbench")
if _WORKBENCH_DIR not in sys.path:
    sys.path.insert(0, _WORKBENCH_DIR)
from config import is_protected_subtree
from config_kernel import WECHAT_ARCHIVE_ONLY_DIR, protected_wechat_subtrees, resolve_wechat_child, wechat_session_rules
from wechat_rules import builtin_filters, effective_rules, resolve_action
from collect_deadline import checkpoint, remaining
from process_tree import run_process_tree
from storage import atomic_write_text, safe_wechat_file
import wechat_collect_runtime as runtime
from wechat_diagnostics import configured_private_values, redact_error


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


CLI_TIMEOUT_SECONDS = 120

# wechat-cli runs in its own Python venv. Inherited interpreter variables from a
# uv shim (PYTHONHOME/PYTHONPATH/...) make it load workbench's stdlib and fail
# with "SRE module mismatch", so strip them before every CLI invocation.
WECHAT_CLI_ENV_DROP = (
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONEXECUTABLE",
    "UV_INTERNAL__PYTHONHOME",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
    "__PYVENV_LAUNCHER__",
)


def build_wechat_cli_env() -> Dict[str, str]:
    """Build the single canonical environment for the external wechat-cli venv.

    Keep business/proxy/path variables, drop Workbench interpreter variables, and
    force UTF-8 so standalone collection and in-process onboarding behave alike.
    """
    env = os.environ.copy()
    for name in WECHAT_CLI_ENV_DROP:
        env.pop(name, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def run_wechat_cli(cli_path: str, args: List[str]) -> Tuple[int, str, str]:
    """调用 wechat-cli。任何启动/超时/系统异常都转成 (非 0, "", 错误) ，绝不把采集整条链路打崩。"""
    env = build_wechat_cli_env()
    last_err = "unknown"
    for attempt in range(2):
        try:
            proc = run_process_tree([cli_path, *args], timeout=CLI_TIMEOUT_SECONDS, env=env)
            return proc.returncode, proc.stdout or "", redact_error(proc.stderr)
        except subprocess.TimeoutExpired:
            return -1, "", f"wechat-cli 调用超时（>{CLI_TIMEOUT_SECONDS}s）"
        except OSError as exc:
            last_err = f"wechat-cli 启动失败：{redact_error(exc)}"
            if attempt == 0:
                time.sleep(remaining(1.0))
                continue
            return -1, "", last_err
        except Exception as exc:  # noqa: BLE001 - 采集链路不允许被 CLI 意外异常打断
            return -1, "", f"wechat-cli 调用异常：{redact_error(exc)}"
    return -1, "", last_err


def resolve_gdrive_bin(config_path_override: Optional[str] = None) -> Optional[str]:
    if config_path_override and Path(config_path_override).exists():
        return config_path_override
    found = shutil.which("gdrive")
    if found:
        return found
    candidates = [
        Path.home() / ".gemini" / "antigravity" / "bin" / "gdrive.cmd",
        Path.home() / ".gemini" / "antigravity" / "bin" / "gdrive.exe",
        Path.home() / ".local" / "bin" / "gdrive.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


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
        # are written before upload and may deliberately leave the cursor unchanged.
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


def fetch_recent_sessions(cli_path: str, query_limit: int) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    try:
        rc, out, err = run_wechat_cli(cli_path, ["sessions", "--limit", str(query_limit), "--format", "json"])
        if rc != 0:
            return [], f"wechat-cli sessions failed (rc={rc}): {redact_error(err or out)}"
        items = json.loads(out)
        if not isinstance(items, list):
            return [], "wechat-cli sessions returned non-list JSON"
        return items, None
    except json.JSONDecodeError as exc:
        return [], f"wechat-cli sessions JSON parse error: {redact_error(exc)}"
    except Exception as exc:  # noqa: BLE001
        return [], f"wechat-cli sessions 异常: {type(exc).__name__}: {redact_error(exc)}"


def discover_dynamic_groups(
    items: List[Dict[str, Any]],
    start_dt: dt.datetime,
    end_dt: dt.datetime,
    group_cfg: Dict[str, Any],
    exclude_seen: set,
    use_session_ids: bool = False,
    *,
    rules: Optional[List[Dict[str, Any]]] = None,
    session_rules: Optional[Dict[str, str]] = None,
    filters: Optional[Dict[str, Any]] = None,
) -> List[str]:
    if not group_cfg.get("enabled", False):
        return []

    start_ts = start_dt.timestamp()
    end_ts = end_dt.timestamp()
    raw_max = group_cfg.get("max_sessions")
    max_sessions = int(raw_max) if raw_max is not None and int(raw_max) > 0 else None

    picked: List[Tuple[int, str]] = []
    seen = set(exclude_seen)

    for item in items:
        if not item.get("is_group"):
            continue
        ts = item.get("timestamp") or 0
        if ts < start_ts or ts > end_ts:
            continue
        username = (item.get("username") or "").strip()
        chat_name = (item.get("chat") or "").strip()
        target = username if use_session_ids else chat_name
        if not target or not chat_name or target in seen or chat_name in exclude_seen:
            continue
        if resolve_action(item, rules=rules or (), session_rules=session_rules,
                          filters=filters)["action"] != "collect":
            continue

        seen.add(target)
        picked.append((ts, target))

    picked.sort(key=lambda x: x[0], reverse=True)
    if max_sessions is not None:
        picked = picked[:max_sessions]
    return [name for _, name in picked]


def discover_dynamic_sessions(
    cli_path: str,
    start_dt: dt.datetime,
    end_dt: dt.datetime,
    dyn_cfg: Dict[str, Any],
    static_names: set,
    prefetched_items: Optional[List[Dict[str, Any]]] = None,
    use_session_ids: bool = False,
    *,
    rules: Optional[List[Dict[str, Any]]] = None,
    session_rules: Optional[Dict[str, str]] = None,
    filters: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], Optional[str]]:
    if not dyn_cfg.get("enabled", True):
        return [], None

    if prefetched_items is not None:
        items = prefetched_items
    else:
        query_limit = int(dyn_cfg.get("sessions_query_limit", 300))
        items, fetch_err = fetch_recent_sessions(cli_path, query_limit)
        if fetch_err:
            return [], fetch_err

    start_ts = start_dt.timestamp()
    end_ts = end_dt.timestamp()
    raw_max = dyn_cfg.get("max_sessions")
    max_sessions = int(raw_max) if raw_max is not None and int(raw_max) > 0 else None

    picked: List[Tuple[int, str]] = []
    seen = set(static_names)

    for item in items:
        if item.get("is_group", True):
            continue
        ts = item.get("timestamp") or 0
        if ts < start_ts or ts > end_ts:
            continue
        username = (item.get("username") or "").strip()
        chat_name = (item.get("chat") or "").strip()
        target = username if use_session_ids else chat_name
        if not target or not chat_name or target in seen or chat_name in static_names:
            continue
        if resolve_action(item, rules=rules or (), session_rules=session_rules,
                          filters=filters)["action"] != "collect":
            continue
        seen.add(target)
        picked.append((ts, target))

    picked.sort(key=lambda x: x[0], reverse=True)
    if max_sessions is not None:
        picked = picked[:max_sessions]
    return [name for _, name in picked], None


def fetch_chat_history(
    cli_path: str,
    chat_name: str,
    start_str: str,
    end_str: str,
    limit: int,
    with_media: bool = False,
) -> Dict[str, Any]:
    args = [
        "history",
        chat_name,
        "--start-time",
        start_str,
        "--end-time",
        end_str,
        "--limit",
        str(limit),
        "--format",
        "json",
    ]
    if with_media:
        args.append("--media")
    rc, out, err = run_wechat_cli(cli_path, args)
    if rc != 0:
        return {
            "chat": chat_name,
            "ok": False,
            "count": 0,
            "messages": [],
            "error": redact_error(err or out, private=(chat_name,)) or f"exit code {rc}",
        }
    try:
        payload = json.loads(out)
        msgs = payload.get("messages") or []
        return {
            "chat": chat_name,
            "ok": True,
            "count": len(msgs),
            "messages": msgs,
            "error": None,
        }
    except json.JSONDecodeError as exc:
        return {
            "chat": chat_name,
            "ok": False,
            "count": 0,
            "messages": [],
            "error": f"JSON parse error: {redact_error(exc)}",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "chat": chat_name,
            "ok": False,
            "count": 0,
            "messages": [],
            "error": f"{type(exc).__name__}: {redact_error(exc)}",
        }


def render_markdown(
    window_meta: Dict[str, Any],
    tiers: List[Tuple[str, List[Dict[str, Any]]]],
    errors: List[str],
    isolated_names: Optional[List[str]] = None,
) -> str:
    total_msgs = sum(r["count"] for _, results in tiers for r in results)
    lines: List[str] = [
        f"# 微信原始聊天增量归档（不脱敏）",
        "",
        f"- **实际窗口**：`{window_meta['actual_start']}` ~ `{window_meta['end']}`（跨度 {window_meta['window_hours']} 小时）",
        f"- **标称窗口**：`{window_meta['nominal_start']}` ~ `{window_meta['end']}`",
        f"- **补扫触发**：{'是' if window_meta['backfill_used'] else '否'}{'（已达 7 天上限截断）' if window_meta['truncated_by_max_days'] else ''}",
        f"- **消息总数**：{total_msgs} 条",
        f"- **检索异常数**：{len(errors)}",
    ]
    if isolated_names:
        lines.append(f"- **仅归档会话**：{len(isolated_names)} 个")
    lines.append("")

    if errors:
        lines.append("## 检索异常")
        for e in errors:
            lines.append(f"- {e}")
        lines.append("")

    lines.append("## 会话扫描统计")
    lines.append("| 层级 | 会话名 | 新消息数 | 状态 |")
    lines.append("| :--- | :--- | ---: | :--- |")
    for tier_label, results in tiers:
        for r in results:
            status = "正常" if r["ok"] else f"失败: {r['error']}"
            lines.append(f"| {tier_label} | {r['chat']} | {r['count']} | {status} |")
    lines.append("")

    for tier_label, results in tiers:
        non_empty = [r for r in results if r["count"] > 0]
        if not non_empty:
            continue
        lines.append(f"## {tier_label}消息原文")
        lines.append("")
        for r in non_empty:
            lines.append(f"### {r['chat']}（{r['count']} 条）")
            lines.append("")
            for m in r["messages"]:
                lines.append(f"- {m}")
            lines.append("")

    return "\n".join(lines)


def render_isolated_markdown(window_meta: Dict[str, Any], result: Dict[str, Any]) -> str:
    lines: List[str] = [
        f"# 独立会话归档（不脱敏｜不进每日简报）：{result['chat']}",
        "",
        f"- **实际窗口**：`{window_meta['actual_start']}` ~ `{window_meta['end']}`（跨度 {window_meta['window_hours']} 小时）",
        f"- **消息总数**：{result['count']} 条",
        "",
    ]
    if result["count"] > 0:
        lines.append("## 消息原文")
        lines.append("")
        for m in result["messages"]:
            lines.append(f"- {m}")
        lines.append("")
    return "\n".join(lines)


def run_drive(args: List[str]) -> subprocess.CompletedProcess:
    try:
        return run_process_tree(args, timeout=DRIVE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"Drive timed out ({DRIVE_TIMEOUT_SECONDS}s)")
    except OSError as exc:
        return subprocess.CompletedProcess(args, 1, "", f"Drive failed to start: {redact_error(exc)}")


def upload_to_drive(gdrive_bin: str, file_path: Path, folder_id: str) -> Tuple[bool, str]:
    proc = run_drive([gdrive_bin, "mutate", "upload", str(file_path), "--parent", folder_id])
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        output = redact_error(output)
    runtime.advance(failed=proc.returncode != 0, error_detail=output)
    return proc.returncode == 0, output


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


def run_auto_binding(
    att_records: List[Dict[str, Any]],
    tiers: List[Tuple[str, List[Dict[str, Any]]]],
    run_id: str,
    isolated_names: List[str],
    allow_sync: bool,
) -> Dict[str, Any]:
    """采集收尾：让 LLM 把本轮文件绑到对应事务卡。

    任何异常都只记录、不抛出，避免绑定环节拖垮采集与水位线推进。
    """
    if os.environ.get("WORKBENCH_MODE", "").strip().lower() == "test":
        return {"enabled": False, "skip_reason": "test mode"}
    if not any(r.get("eligible") for r in att_records):
        return {"enabled": True, "attempted": 0, "auto_bound": 0, "pending": 0,
                "unmatched": 0, "skipped": 0, "failed": 0, "llm_ok": False, "errors": []}

    workbench_dir = BASE_DIR / "workbench"
    if str(workbench_dir) not in sys.path:
        sys.path.insert(0, str(workbench_dir))
    from attachment_binder import default_sync_callback, run_binding  # noqa: WPS433

    state_dir = BASE_DIR / "01_state"
    projects_json = state_dir / "ACTIVE_PROJECTS.json"
    projects_md = state_dir / "ACTIVE_PROJECTS.md"
    # 工作台已按档案/测试目录解析出 01_state 时优先跟随，避免写死 BASE_DIR 导致
    # 便携版或隔离测试实例把绑定结果落到错误的数据目录。
    try:
        from config import PROJECTS_JSON as config_projects_json, PROJECTS_MD as config_projects_md
        projects_json = Path(config_projects_json)
        projects_md = Path(config_projects_md)
    except ImportError:
        pass
    summary = run_binding(
        att_records,
        tiers,
        inbox_dir=INBOX_DIR,
        projects_json=projects_json,
        projects_md=projects_md,
        run_id=run_id,
        excluded_chats=isolated_names,
        sync_callback=default_sync_callback if allow_sync else None,
    )
    summary["enabled"] = True
    return summary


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
    from config import DRIVE_ENABLED, GOOGLE_ENABLED, TEST_MODE, WECHAT_DIR
    from onboarding import settings, wechat_config_path

    parser = argparse.ArgumentParser(description="微信增量采集与可选的 Drive 原文归档")
    parser.add_argument("--config", default=str(wechat_config_path()), help="配置文件路径")
    parser.add_argument("--hours", type=float, default=None, help="手动指定回溯小时数（忽略水位线回退）")
    parser.add_argument("--since-last", action="store_true", help="从上次成功采集的开始时间回溯")
    parser.add_argument("--no-upload", action="store_true", help="仅本地落盘，不上传 Google Drive")
    parser.add_argument("--no-advance", action="store_true", help="不推进水位线 _watermark.json")
    args = parser.parse_args()
    if TEST_MODE:
        parser.error("WeChat collection is disabled in isolated test mode.")

    config_path = Path(args.config)
    args.no_upload = args.no_upload or not (GOOGLE_ENABLED and DRIVE_ENABLED)
    args.public_drive = True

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


def resolve_drive_folders(cfg: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(wechat_inbox, attachments_inbox)`` from either config shape."""
    drive_folders = cfg.get("drive_folders") if isinstance(cfg.get("drive_folders"), dict) else {}
    drive_ids = cfg.get("drive_ids") if isinstance(cfg.get("drive_ids"), dict) else {}
    return (drive_folders.get("wechat_inbox") or drive_ids.get("wechat_inbox"),
            drive_folders.get("attachments_inbox") or drive_ids.get("attachments_inbox"))


def _run_collection(args: argparse.Namespace) -> int:

    cfg = load_json(Path(args.config))
    public_drive = getattr(args, "public_drive", False)
    if not public_drive and not args.no_upload:
        sys.path.insert(0, str(BASE_DIR / "workbench"))
        from config import GOOGLE_CONFIG_ERROR, GOOGLE_ENABLED
        if GOOGLE_CONFIG_ERROR or not GOOGLE_ENABLED:
            detail = redact_error(GOOGLE_CONFIG_ERROR or "Google sync is disabled")
            runtime.complete("failed", error_detail=detail)
            print(json.dumps({"ok": False, "error": detail}, ensure_ascii=False))
            return 2
    cli_path = getattr(args, "cli_path", None) or cfg.get("cli_path", cfg.get("wechat_cli", ""))
    if not Path(cli_path).exists():
        runtime.complete("failed", error_detail="wechat-cli not found")
        print("ERROR: wechat-cli not found", file=sys.stderr)
        return 2

    now = dt.datetime.now()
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
        dyn_group_cfg.setdefault("enabled", bool(sources.get("groups", True)))
        dyn_dm_cfg.setdefault("enabled", bool(sources.get("private", True)))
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
    use_session_ids = bool(rules or isolated_cfgs)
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
    protected_names = legacy_names | set(rules) | {name for name in recent_rules.values() if name}
    primary_names = [name for name in fixed_names if name not in protected_names]
    session_labels = {row["username"].strip(): row["chat"].strip() for row in recent_items
                      if row.get("username") and row.get("chat")}
    protected_labels = {name.casefold() for name in protected_names}
    if use_session_ids:
        # With isolation rules, never pass an unverified display name to history.
        unambiguous = {}
        for username, name in session_labels.items():
            key = name.casefold()
            unambiguous[key] = None if key in unambiguous else username
        candidates = [name if name in session_labels else unambiguous.get(name.casefold())
                      for name in primary_names if name.casefold() not in protected_labels]
        if None in candidates:
            errors.append("有固定会话无法确认身份，本轮保留原采集水位线。")
        primary_names = list(dict.fromkeys(
            target for target in candidates
            if target and target not in protected_names and session_labels[target].casefold() not in protected_labels
        ))
    static_set = set(primary_names) | protected_names
    superseded_names = set(rules) | set(recent_rules.values())
    isolated_cfgs = [item for item in isolated_cfgs if item["chat"] not in superseded_names]
    isolated_cfgs.extend({"chat": username, "subfolder": WECHAT_ARCHIVE_ONLY_DIR}
                         for username, rule in rules.items() if rule == "archive_only")
    # A rule (or the legacy name list) can also ask for archive-only. Those are
    # matched against the sessions we just listed, so they land in the isolated
    # tier the same way a per-session setting does.
    already_isolated = {item["chat"] for item in isolated_cfgs}
    isolated_cfgs.extend(
        {"chat": item["username"], "subfolder": WECHAT_ARCHIVE_ONLY_DIR}
        for item in recent_items
        if item.get("username") and item["username"] not in rules
        and item.get("chat") not in already_isolated
        and resolve_action(item, rules=rule_list, session_rules=rules,
                           filters=filters)["action"] == "archive_only")
    isolated_names = [item["chat"] for item in isolated_cfgs]
    isolated_ids = {item["chat"] for item in isolated_cfgs}
    for item in isolated_cfgs:
        checkpoint()
        isolated_archive_dir(item["subfolder"], protected)
    recent_items = [item for item in recent_items if item.get("username") not in rules and
                    (not use_session_ids or (item.get("chat") or "").strip().casefold() not in protected_labels)]

    dyn_group_names = discover_dynamic_groups(
        items=recent_items,
        start_dt=start_dt,
        end_dt=end_dt,
        group_cfg=dyn_group_cfg,
        exclude_seen=static_set | isolated_ids,
        use_session_ids=use_session_ids,
        rules=rule_list,
        session_rules=rules,
        filters=filters,
    )
    seen_all = static_set | set(dyn_group_names)
    dyn_dm_names, dyn_err = discover_dynamic_sessions(
        cli_path=cli_path,
        start_dt=start_dt,
        end_dt=end_dt,
        dyn_cfg=dyn_dm_cfg,
        static_names=seen_all | isolated_ids,
        prefetched_items=recent_items,
        use_session_ids=use_session_ids,
        rules=rule_list,
        session_rules=rules,
        filters=filters,
    )
    if dyn_err and dyn_err not in errors:
        errors.append(dyn_err)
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
            if use_session_ids:
                r.update(chat=session_labels.get(name, name), session_id=name)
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
            "drive_folder_id": item.get("drive_folder_id"),
            "count": iso_res["count"],
            "md_path": str(iso_md),
            "upload_status": "skipped (--no-upload)" if args.no_upload else "pending",
        })

    runtime.begin("upload")
    upload_status = "skipped (--no-upload)"
    upload_ok = True
    upload_skipped = args.no_upload
    att_upload_folder_id: Optional[str] = None
    upload_config = load_json(Path(args.config)) if public_drive else cfg
    wechat_inbox, _attachments_inbox = resolve_drive_folders(upload_config)
    archive_drive_enabled = upload_config.get("drive_archive_enabled") is True
    if public_drive:
        from wechat_drive import upload
        if not archive_drive_enabled:
            upload_status = "skipped: 未开启 Drive 原文上传，归档仅存本机"
        elif args.no_upload:
            upload_status = "skipped: 工作台 Drive 未启用"
        elif not wechat_inbox:
            upload_status = "skipped: 未设置微信 Drive 归档目录"
        else:
            try:
                upload(md_path, wechat_inbox)
                upload_status = "success"
            except (OSError, ValueError, KeyError) as exc:
                upload_status = "failed: " + str(redact_error(exc) or "Drive 未确认上传")
                runtime.complete("failed", error_detail=upload_status)
        if upload_status.startswith("skipped:"):
            runtime.skip("upload", reason=upload_status.removeprefix("skipped: "))
    elif not args.no_upload:
        gdrive_bin = resolve_gdrive_bin(cfg.get("gdrive_bin")) if wechat_inbox else None
        if not wechat_inbox:
            upload_skipped = True
            upload_status = "skipped: 未配置微信 Drive 目录，已跳过上传"
            runtime.skip("upload", reason="未配置微信 Drive 目录，已跳过上传")
            print("WARN: 未配置微信 Drive 目录，已跳过上传", file=sys.stderr)
        elif not gdrive_bin:
            upload_ok = False
            upload_status = "failed: gdrive CLI not found in PATH"
            errors.append(upload_status)
        else:
            folder_id = wechat_inbox
            ok, out = upload_to_drive(gdrive_bin, md_path, folder_id)
            upload_ok = ok
            upload_status = out if ok else f"failed: {out}"
            if not ok:
                errors.append(f"Drive upload failed: {out}")

            for iso_out in isolated_outputs:
                target_folder = iso_out.get("drive_folder_id")
                if iso_out["count"] == 0:
                    iso_out["upload_status"] = "skipped (0 messages)"
                    continue
                if not target_folder:
                    iso_out["upload_status"] = "skipped (no drive_folder_id)"
                    continue
                iso_ok, iso_msg = upload_to_drive(gdrive_bin, Path(iso_out["md_path"]), target_folder)
                iso_out["upload_status"] = iso_msg if iso_ok else f"failed: {iso_msg}"
                if not iso_ok:
                    upload_ok = False
                    errors.append(f"Isolated Drive upload failed ({iso_out['chat']}): {iso_msg}")

    if att_md_path is not None:
        checkpoint()
        atomic_write_text(att_md_path, render_attachments_markdown(window_meta, att_records))
        runtime.record_artifacts(att_md_path)
        if att_json_path is not None:
            atomic_write_json(att_json_path, {"window": window_meta, "records": att_records})
            runtime.record_artifacts(att_json_path)

    if args.no_upload and not public_drive:
        runtime.complete("skipped")
    elif upload_skipped:
        pass
    elif not upload_ok:
        runtime.complete("failed", error_detail=errors[-1])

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
    if not args.no_advance and not errors and upload_ok:
        atomic_write_json(
            WATERMARK_PATH,
            {
                "last_end_time": end_str,
                "last_run_at": format_dt(dt.datetime.now()),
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
        "upload_status": upload_status,
        "watermark_advanced": watermark_advanced,
    }
    runtime.record_outcomes(messages=total_msgs, watermark_before=previous_end,
                            watermark_after=end_str if watermark_advanced else previous_end,
                            upload_status=upload_status if public_drive else None)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
