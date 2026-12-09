"""数据库的每日备份、从备份恢复，以及 JSON 全量导出与单卡 Markdown 导出（ADR 0020，#39）。

备份放在 `<Data Dir>/backups/db/`，文件名 `<kind>-<YYYYMMDD>-<HHMMSS>.db`：
- `daily`：每天一份，经 Runtime 调度器定时检查，保留最近 `DAILY_KEEP` 份；
- `manual`：用户主动触发，不自动清理；
- `pre-restore`：每次恢复前自动留的“恢复前快照”，只保留最近 `PRE_RESTORE_KEEP` 份。

导出是用户的显式操作，不再每次写入顺带生成 Markdown 副本。
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from store_db import Database, StoreDataError, file_stamp, validate_backup

LOGGER = logging.getLogger("workbench.store")

DAILY_KEEP = 14
PRE_RESTORE_KEEP = 5
KINDS = ("daily", "manual", "pre-restore")
_NAME = re.compile(r"^(daily|manual|pre-restore)-(\d{8})-(\d{6})\.db$")
EXPORT_FORMAT = "personal-workbench-export"


def backup_dir(backup_root: Path) -> Path:
    return Path(backup_root) / "db"


def create_backup(database: Database, backup_root: Path, moment: dt.datetime, *, kind: str = "manual") -> Path:
    if kind not in KINDS:
        raise ValueError("未知的备份类型")
    directory = backup_dir(backup_root)
    target = directory / f"{kind}-{file_stamp(moment)}.db"
    suffix = 1
    while target.exists():  # 同一秒内的第二份
        suffix += 1
        target = directory / f"{kind}-{file_stamp(moment + dt.timedelta(seconds=suffix - 1))}.db"
    database.backup_to(target)
    return target


def list_backups(backup_root: Path) -> List[Dict[str, Any]]:
    """新到旧。"""
    directory = backup_dir(backup_root)
    found = []
    if directory.is_dir():
        for path in directory.iterdir():
            match = _NAME.match(path.name)
            if match and path.is_file():
                stamp = dt.datetime.strptime(match.group(2) + match.group(3), "%Y%m%d%H%M%S")
                found.append({"name": path.name, "kind": match.group(1), "size": path.stat().st_size,
                              "created_at": stamp.isoformat(timespec="seconds")})
    return sorted(found, key=lambda row: (row["created_at"], row["name"]), reverse=True)


def _prune(backup_root: Path, kind: str, keep: int) -> None:
    rows = [row for row in list_backups(backup_root) if row["kind"] == kind]
    for row in rows[keep:]:
        try:
            (backup_dir(backup_root) / row["name"]).unlink()
        except OSError as exc:
            LOGGER.warning("无法清理旧备份 %s：%s", row["name"], exc)


def ensure_daily_backup(database: Database, backup_root: Path, moment: dt.datetime) -> Optional[Path]:
    """今天还没有每日备份就做一份并清理过期的；已有则返回 None。"""
    today = moment.strftime("%Y%m%d")
    if any(row["kind"] == "daily" and row["name"].split("-")[1] == today for row in list_backups(backup_root)):
        return None
    target = create_backup(database, backup_root, moment, kind="daily")
    _prune(backup_root, "daily", DAILY_KEEP)
    return target


def restore_backup(database: Database, backup_root: Path, name: str, moment: dt.datetime) -> Dict[str, Any]:
    """校验备份、先留一份恢复前快照，再用备份整体替换当前数据。返回恢复结果。"""
    if not isinstance(name, str) or not _NAME.match(name):
        raise StoreDataError("备份名称不正确")
    source = backup_dir(backup_root) / name
    counts = validate_backup(source)
    snapshot = create_backup(database, backup_root, moment, kind="pre-restore")
    _prune(backup_root, "pre-restore", PRE_RESTORE_KEEP)
    try:
        database.restore_from(source)
    except Exception as exc:
        raise StoreDataError(f"恢复失败，当前数据未改变或可从恢复前快照 {snapshot.name} 找回：{exc}") from exc
    return {"restored": name, "pre_restore_backup": snapshot.name, "counts": counts}


def start_daily_backups(runtime_every: Callable[..., Any], database: Database, backup_root: Path,
                        clock: Callable[[], dt.datetime], interval: float = 3600.0):
    """经 Runtime 调度器每小时检查一次，当天没有备份就做一份（启动时立即检查一次）。"""

    def task() -> None:
        created = ensure_daily_backup(database, backup_root, clock())
        if created is not None:
            LOGGER.info("已生成每日备份 %s", created.name)

    return runtime_every("store-daily-backup", interval, task)


# ---------------------------------------------------------------- 导出


def export_all(database: Database, moment: dt.datetime) -> Dict[str, Any]:
    """全部数据的 JSON 导出：卡片文档、日程、候选卡、卡片动态（旧到新）与迁移信息。"""
    with database.lock:
        activity = list(reversed(database.list_activity(limit=None)))
        return {"format": EXPORT_FORMAT, "version": 1, "exported_at": moment.isoformat(timespec="seconds"),
                "schema_version": database.schema_version(),
                "projects": database.load_projects_doc(), "schedules": database.load_schedules(),
                "candidates": database.load_candidates(), "verifications": database.load_verifications(),
                "activity": activity,
                "legacy_migration": database.meta("legacy_migration")}


def export_card_markdown(card: Dict[str, Any], categories: List[Dict[str, Any]],
                         activity: Optional[List[Dict[str, Any]]] = None) -> str:
    """单张卡片的 Markdown：基本信息、进展、步骤图（步骤与关系）、卡点、附件。"""
    names = {cat.get("id"): cat.get("name") for cat in categories}
    status_cn = {"pending": "待启动", "in_progress": "进行中", "blocked": "卡住", "needs_verification": "待核验",
                 "done": "已完成", "archived": "已归档", "deprecated": "已停用"}
    graph = card.get("action_graph") if isinstance(card.get("action_graph"), dict) else {}
    nodes = [node for node in graph.get("nodes") or [] if isinstance(node, dict)]
    edges = [edge for edge in graph.get("edges") or [] if isinstance(edge, dict)]
    labels = {node.get("id"): node.get("text", "") for node in nodes}
    lines = [f"# {card.get('name') or card.get('id')}", "",
             f"- **编号**：{card.get('id')}",
             f"- **状态**：{status_cn.get(card.get('status'), card.get('status') or '')}",
             f"- **分类**：{names.get(card.get('category'), card.get('category') or '')}"]
    for key, label in (("deadline_at", "截止日期"), ("background", "背景"), ("goal", "目标"),
                       ("completion_criteria", "完成标准")):
        if card.get(key):
            lines.append(f"- **{label}**：{card[key]}")
    done = [item for item in card.get("completed") or [] if isinstance(item, str)]
    lines += ["", "## 已完成进展", *([f"- {item}" for item in done] or ["暂无"])]
    lines += ["", "## 步骤"]
    owners = {"user": "用户", "agent": "助手"}
    for node in nodes:
        mark = "x" if node.get("status") == "done" else " "
        extra = f"（{owners.get(node.get('owner'), node.get('owner') or '')}）"
        blocker = f" ⚠ {node['blocker']}" if node.get("blocker") else ""
        lines.append(f"- [{mark}] {node.get('text', '')}{extra}{blocker}")
    if not nodes:
        lines.append("暂无")
    if edges:
        lines += ["", "## 步骤关系"]
        lines += [f"- {labels.get(edge.get('from'), edge.get('from'))} → {labels.get(edge.get('to'), edge.get('to'))}"
                  + (f"（{edge['label']}）" if edge.get("label") else "") for edge in edges]
    blockers = list(dict.fromkeys(node["blocker"] for node in nodes if node.get("blocker")))
    lines += ["", "## 卡点", *([f"- {item}" for item in blockers] or ["暂无"])]
    attachments = [item for item in card.get("attachments") or [] if isinstance(item, str)]
    if attachments:
        lines += ["", "## 关联附件", *[f"- {item}" for item in attachments]]
    if activity:
        lines += ["", "## 最近动态"]
        for entry in activity[:50]:
            actor = (entry.get("actor") or {}).get("name") or (entry.get("actor") or {}).get("kind") or ""
            lines.append(f"- {entry.get('at', '')} {actor} {entry.get('entity', '')} {entry.get('action', '')}")
    return "\n".join(lines) + "\n"
