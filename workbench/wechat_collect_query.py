"""Query WeChat sessions and render message archives."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
from wechat_rules import resolve_action
from collect_deadline import remaining
from process_tree import run_process_tree
from wechat_diagnostics import redact_error
import workbench_runtime


CLI_TIMEOUT_SECONDS = 120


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
                workbench_runtime.clock().sleep(remaining(1.0))
                continue
            return -1, "", last_err
        except Exception as exc:  # noqa: BLE001 - 采集链路不允许被 CLI 意外异常打断
            return -1, "", f"wechat-cli 调用异常：{redact_error(exc)}"
    return -1, "", last_err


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
    include_archive_only: bool = False,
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
        decision = resolve_action(item, rules=rules or (), session_rules=session_rules, filters=filters)
        if decision["action"] == "exclude" or (decision["action"] == "archive_only" and not include_archive_only):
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
    include_archive_only: bool = False,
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
        decision = resolve_action(item, rules=rules or (), session_rules=session_rules, filters=filters)
        if decision["action"] == "exclude" or (decision["action"] == "archive_only" and not include_archive_only):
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
