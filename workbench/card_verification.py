"""助手回写的“待核验”进展：提议内容的校验、摘要与应用到卡片（无存储依赖，ADR 0024）。

助手报告的进度、完成、卡点不直接改卡，而是先成为收件箱里的待核验条目；用户确认时才由
`Store.confirm_verification` 在一个事务里调用 `apply_changes` 改卡。这里只做纯数据变换。
"""

from __future__ import annotations

from typing import Any, Dict, List

from action_graph import apply_card_graph_edit

CHANGE_KEYS = ("progress", "status", "steps", "attachments")
STEP_KEYS = ("id", "status", "blocker")
STEP_STATUSES = ("todo", "in_progress", "done")
CARD_STATUSES = ("pending", "in_progress", "blocked", "needs_verification", "done", "archived", "deprecated")
STATUS_NAMES = {"pending": "待启动", "in_progress": "进行中", "blocked": "卡住", "needs_verification": "待核验",
                "done": "已完成", "archived": "已归档", "deprecated": "已停用"}
TEXT_LIMIT = 4000
MAX_STEPS = 50


def clean_changes(raw: Any) -> Dict[str, Any]:
    """校验助手提议的变更；不合法抛 ValueError。至少要有一项变更。"""
    if not isinstance(raw, dict):
        raise ValueError("拟变更内容必须是对象")
    unknown = sorted(set(raw) - set(CHANGE_KEYS))
    if unknown:
        raise ValueError("助手只能提交进展、状态、步骤与附件，不支持：" + "、".join(unknown))
    clean: Dict[str, Any] = {}
    progress = raw.get("progress")
    if progress is not None:
        if not isinstance(progress, str) or len(progress.strip()) > TEXT_LIMIT:
            raise ValueError("进展必须是不超过 4000 字的文字")
        if progress.strip():
            clean["progress"] = progress.strip()
    status = raw.get("status")
    if status not in (None, ""):
        if status not in CARD_STATUSES:
            raise ValueError("卡片状态无效")
        clean["status"] = status
    steps = raw.get("steps")
    if steps:
        if not isinstance(steps, list) or len(steps) > MAX_STEPS:
            raise ValueError("步骤更新必须是不超过 50 条的列表")
        cleaned: List[Dict[str, str]] = []
        for item in steps:
            if not isinstance(item, dict) or set(item) - set(STEP_KEYS):
                raise ValueError("步骤更新只能包含 id、status、blocker")
            step_id = item.get("id")
            if not isinstance(step_id, str) or not step_id.strip():
                raise ValueError("步骤更新缺少步骤 id")
            update = {"id": step_id.strip()}
            if "status" in item:
                if item["status"] not in STEP_STATUSES:
                    raise ValueError("步骤状态无效")
                update["status"] = item["status"]
            if "blocker" in item and item["blocker"] is not None:
                if not isinstance(item["blocker"], str) or len(item["blocker"]) > TEXT_LIMIT:
                    raise ValueError("卡点必须是文字")
                update["blocker"] = item["blocker"].strip()
            if len(update) > 1:
                cleaned.append(update)
        if cleaned:
            clean["steps"] = cleaned
    attachments = raw.get("attachments")
    if attachments:
        if not isinstance(attachments, list) or any(not isinstance(path, str) for path in attachments):
            raise ValueError("附件必须是文件路径列表")
        paths = list(dict.fromkeys(path.strip() for path in attachments if path.strip()))
        if paths:
            clean["attachments"] = paths
    if not clean:
        raise ValueError("没有可提交的变更：请给出进展、状态或步骤更新")
    return clean


def summarize(changes: Dict[str, Any]) -> str:
    """一行摘要，收件箱和卡片动态里显示。"""
    parts: List[str] = []
    if changes.get("progress"):
        text = changes["progress"].replace("\n", " ")
        parts.append(text if len(text) <= 60 else text[:59] + "…")
    if changes.get("status"):
        parts.append("状态改为" + STATUS_NAMES.get(changes["status"], changes["status"]))
    if changes.get("steps"):
        parts.append(f"{len(changes['steps'])} 个步骤更新")
    if changes.get("attachments"):
        parts.append(f"{len(changes['attachments'])} 个附件")
    return "；".join(parts)


def apply_changes(card: Dict[str, Any], changes: Dict[str, Any], *, agent: str, stamp: str) -> None:
    """把已校验的变更应用到卡片字典上（就地修改）；步骤不存在等问题抛 ValueError。"""
    if changes.get("steps"):
        apply_card_graph_edit(card, {"node_updates": changes["steps"]}, strict=True)
    if changes.get("progress"):
        card.setdefault("completed", []).append(f"{stamp} [{agent}] {changes['progress']}")
    if changes.get("status"):
        card["status"] = changes["status"]
    if changes.get("attachments"):
        known = card.setdefault("attachments", [])
        known.extend(path for path in changes["attachments"] if path not in known)
