"""统一数据模块（Store）：行动卡、步骤、步骤关系、分类、日程、候选卡的领域读写。

底层是 Data Dir 里的单个 SQLite 数据库（ADR 0020，#39，持久层见 `store_db.py`）。调用方
只看到领域字段、`id` 与 `revision`，看不到底层存储的形状。

约定：
- 每条记录带 `revision`（整数，新建为 1，迁移来的旧数据缺省视为 0）。更新与删除必须带
  `expected_revision`，不符时抛出 `RevisionConflict`，其中携带当前记录。
- 所有写入走同一条路径：一个 SQLite 事务里写数据、递增 revision、追加卡片动态（谁、
  来源、改了什么），任一步失败整体回滚；提交后经 `ChangeFeed` 发布 `store_change` 事件，
  实时推送通道（/api/events/stream 与 /ws/events）把它转给前端。日程、导入候选、微信落地
  这批迁移期模块经 `Store.edit()` 工作副本写入时也走这条路径。
- 进程内的写者仍先取 `STATE_LOCK`（候选卡先取 `IMPORT_CANDIDATE_LOCK`），再进入数据库
  事务；读不需要锁。不再每次写入生成 Markdown 副本，导出是显式操作（`store_backup.py`）。
"""

from __future__ import annotations

import copy
import queue
import sqlite3
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import card_verification
import store_backup
import store_migration
import workbench_runtime
from action_graph import (
    card_step_fields,
    MAX_NODE_WIDTH,
    MIN_NODE_WIDTH,
    VALID_EDGE_STYLES,
    VALID_NODE_STATUSES,
    VALID_OWNERS,
    project_graph_to_legacy_fields,
    normalize_action_graph,
    read_card_graph,
    store_card_graph,
)
from calendar_recurrence import anchor_date, calendar_date, expand_occurrences, normalize_recurrence, occurs_on
from collect_deadline import bounded_lock
from config import BACKUPS_DIR, STATE_DIR, STATE_LOCK, STORE_DB, effective_time_zone, named_time_zone, workbench_now
from candidate_landing import LANDING_ACTIONS, landing_defaults
from evidence_lines import background_with_source, progress_with_source
from import_sources import IMPORT_CANDIDATE_FIELDS, IMPORT_CANDIDATE_LOCK
from local_schedules import CompoundStateWriteError, _write_state_steps, normalize_local_schedule, pick_next_schedule
from store_db import DB_NAME, Change, Database, StoreDataError, forget, get_database
from wechat_diagnostics import redact_log

ENTITIES = ("card", "step", "relation", "category", "calendar_entry", "candidate", "verification", "proposal", "dispatch")
ACTOR_KINDS = ("user", "assistant", "candidate", "system")
CARD_STATUSES = ("pending", "in_progress", "blocked", "needs_verification", "done", "archived")
ENTRY_KINDS = {"event": "event", "todo": "task"}
ENTRY_STATUSES = ("open", "done", "archived")
CANDIDATE_STATES = ("pending", "ignored", "applied", "historical")
_TEXT_LIMIT = 20000
_SHORT_LIMIT = 200
_ENTRY_NOTES_IN_BACKGROUND = 1000
_DEFAULT_STORE_LOCK = threading.Lock()
_default_store = None


def _store_paths(data_dir: Optional[Path]) -> Tuple[Path, Path, Path]:
    """(数据库文件, 旧版状态目录, 备份根目录)。无参数时取配置里此刻可见的路径（测试可替换）。"""
    if data_dir is None:
        return Path(STORE_DB), Path(STATE_DIR), Path(BACKUPS_DIR)
    data_dir = Path(data_dir)
    return data_dir / DB_NAME, data_dir / "01_state", data_dir / "backups"


def default_store() -> Store:
    """Share the configured Store between HTTP and in-process card commands."""
    global _default_store
    with _DEFAULT_STORE_LOCK:
        if _default_store is None or _default_store.paths != _store_paths(None):
            _default_store = Store()
        return _default_store


_FEEDS: Dict[str, "ChangeFeed"] = {}
_FEEDS_LOCK = threading.Lock()


def _feed_for(db_path: Path) -> "ChangeFeed":
    """同一个数据库的所有 Store 实例共用一条变更事件流，这样哪个实例写入，界面都能收到。"""
    with _FEEDS_LOCK:
        return _FEEDS.setdefault(str(Path(db_path).resolve()), ChangeFeed())


def forget_default_store() -> None:
    """丢掉缓存的默认 Store（测试换数据目录时用）。"""
    global _default_store
    with _DEFAULT_STORE_LOCK:
        _default_store = None


# ---------------------------------------------------------------- 错误


class StoreError(Exception):
    status = 400
    code = "invalid"

    def payload(self) -> Dict[str, Any]:
        return {"error": str(self), "code": self.code}


class InvalidInput(StoreError, ValueError):
    pass


class NotFound(StoreError, LookupError):
    status = 404
    code = "not_found"


class RevisionConflict(StoreError):
    """期望 revision 与当前记录不符。`current` 是当前记录（已删除时为 None）。"""

    status = 409
    code = "revision_conflict"

    def __init__(self, entity: str, record_id: str, expected: int, current: Optional[Dict[str, Any]]):
        super().__init__("记录已被其他人修改，请刷新后重试")
        self.entity, self.record_id, self.expected, self.current = entity, record_id, expected, current

    def payload(self) -> Dict[str, Any]:
        return {**super().payload(), "entity": self.entity, "id": self.record_id,
                "expected_revision": self.expected,
                "current_revision": self.current["revision"] if self.current else None,
                "current": self.current}


class InUse(StoreError):
    status = 409
    code = "in_use"


# ---------------------------------------------------------------- 写入者


@dataclass(frozen=True)
class Actor:
    """谁做的这次写入，以及从哪来。

    kind：user（用户）、assistant（某次派单里的某个助手，需 name）、candidate（某条确认的
    候选卡，需 candidate_id）、system（工作台自身）。source 是入口，例如 ui、mcp、api、inbox。
    """

    kind: str = "user"
    name: str = ""
    dispatch_id: str = ""
    candidate_id: str = ""
    source: str = "api"

    def __post_init__(self) -> None:
        if self.kind not in ACTOR_KINDS:
            raise InvalidInput("未知的写入者类型")
        if self.kind == "assistant" and not self.name:
            raise InvalidInput("助手写入需要说明是哪个助手")
        if self.kind == "candidate" and not self.candidate_id:
            raise InvalidInput("候选卡写入需要候选卡编号")
        for value in (self.name, self.dispatch_id, self.candidate_id, self.source):
            if not isinstance(value, str) or len(value) > _SHORT_LIMIT:
                raise InvalidInput("写入者信息格式不正确")

    @classmethod
    def from_payload(cls, raw: Any, *, source: str = "api") -> "Actor":
        if raw is None:
            return cls(source=source)
        if not isinstance(raw, dict):
            raise InvalidInput("写入者信息格式不正确")
        values = {key: raw.get(key, "") for key in ("name", "dispatch_id", "candidate_id")}
        if any(not isinstance(value, str) for value in values.values()):
            raise InvalidInput("写入者信息格式不正确")
        src = raw.get("source", source)
        if not isinstance(src, str) or not src.strip():
            raise InvalidInput("写入者来源格式不正确")
        return cls(kind=str(raw.get("kind") or "user"), source=src.strip(),
                   **{key: value.strip() for key, value in values.items()})

    def as_dict(self) -> Dict[str, str]:
        return {"kind": self.kind, "name": self.name, "dispatch_id": self.dispatch_id,
                "candidate_id": self.candidate_id, "source": self.source}


# ---------------------------------------------------------------- 变更事件


class ChangeFeed:
    """把写入事件扇出给实时推送连接的队列。队列满时清空并放一条 resync。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queues: List[queue.Queue] = []

    @contextmanager
    def attach(self, events: queue.Queue) -> Iterator[queue.Queue]:
        with self._lock:
            self._queues.append(events)
        try:
            yield events
        finally:
            with self._lock:
                self._queues.remove(events)

    def publish(self, event: Dict[str, Any]) -> None:
        with self._lock:
            targets = list(self._queues)
        for events in targets:
            try:
                events.put_nowait(copy.deepcopy(event))
            except queue.Full:
                while True:
                    try:
                        events.get_nowait()
                    except queue.Empty:
                        break
                try:
                    events.put_nowait({"type": "resync", "scope": "store"})
                except queue.Full:
                    pass


# ---------------------------------------------------------------- 字段校验


def _text(value: Any, label: str, *, limit: int = _TEXT_LIMIT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidInput(f"{label}必须是文字")
    value = value.strip()
    if len(value) > limit:
        raise InvalidInput(f"{label}过长")
    return value


def _choice(value: Any, choices, label: str) -> str:
    if value not in choices:
        raise InvalidInput(f"{label}取值无效")
    return value


def _text_list(value: Any, label: str) -> List[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise InvalidInput(f"{label}必须是文字列表")
    return [item.strip() for item in value if item.strip()]


def _fields(raw: Any, allowed) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise InvalidInput("fields 必须是对象")
    unknown = sorted(set(raw) - set(allowed))
    if unknown:
        raise InvalidInput("不支持的字段：" + "、".join(unknown))
    return dict(raw)


def _revision(record: Optional[Dict[str, Any]]) -> int:
    value = (record or {}).get("revision")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _expect(entity: str, record_id: str, expected: Any, record: Optional[Dict[str, Any]],
            view: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
    if not isinstance(expected, int) or isinstance(expected, bool):
        raise InvalidInput("更新或删除需要 expected_revision")
    if record is None:
        raise NotFound("记录不存在")
    if _revision(record) != expected:
        raise RevisionConflict(entity, record_id, expected, view(record))


def _changes(before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    keys = [key for key in {**(before or {}), **(after or {})} if key not in {"id", "revision", "updated_at"}]
    changed = {}
    for key in keys:
        old = None if before is None else before.get(key)
        new = None if after is None else after.get(key)
        if old != new:
            changed[key] = {"before": old, "after": new}
    return changed


# ---------------------------------------------------------------- 领域视图


_CARD_MAP = {"name": "name", "category": "category", "status": "status", "background": "background",
             "goal": "goal", "completion_criteria": "completion_criteria", "progress": "completed"}


def _card_view(raw: Dict[str, Any], graph: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    view = {"id": raw["id"]}
    for field, key in _CARD_MAP.items():
        value = raw.get(key)
        view[field] = (list(value) if isinstance(value, list) else []) if field == "progress" else str(value or "")
    if graph is None:
        steps = card_step_fields(raw)
    else:  # 调用方已经读过步骤图，不再整张归一化第二遍
        next_actions, blockers = project_graph_to_legacy_fields(graph)
        steps = {"next_actions": next_actions, "blockers": blockers}
    return {**view, **steps, "revision": _revision(raw),
            "updated_at": str(raw.get("updated_at") or "")}


def _step_view(card_id: str, node: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": node["id"], "card_id": card_id, "text": node["text"], "owner": node["owner"],
            "status": node["status"], "blocker": node.get("blocker", ""),
            "assignees": list(node.get("agents") or []),
            "layout": {"x": node["x"], "y": node["y"], "width": node["w"]},
            "revision": _revision(node), "updated_at": str(node.get("updated_at") or "")}


def _relation_view(card_id: str, edge: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": edge["id"], "card_id": card_id, "from": edge["from"], "to": edge["to"],
            "style": edge["style"], "label": edge.get("label", ""), "revision": _revision(edge)}


def get_categories(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """文档里的分类列表；可以为空（用户删光分类后，所有事项都是“未分类”）。"""
    cats = doc.get("categories")
    return cats if isinstance(cats, list) else []


def _category_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    view = {"id": raw["id"], "name": str(raw.get("name") or ""), "color": str(raw.get("color") or ""),
            "revision": _revision(raw)}
    if raw.get("icon"):
        view["icon"] = str(raw["icon"])
    return view


def _entry_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    kind = "todo" if raw.get("kind") == "task" else "event"
    start = str(raw.get("start_at") or "")
    status = str(raw.get("status") or "")
    return {"id": raw["id"], "kind": kind, "title": str(raw.get("name") or ""),
            "category": str(raw.get("category") or ""),
            "start_at": start if kind == "event" else "",
            "end_at": str(raw.get("end_at") or "") if kind == "event" else "",
            "due_at": str(raw.get("due_at") or "") if kind == "todo" else "",
            "all_day": kind == "event" and len(start) == 10,
            "location": str(raw.get("location") or ""), "notes": str(raw.get("notes") or ""),
            "status": status if status in ENTRY_STATUSES else "open",
            "card_id": str(raw.get("card_id") or ""),
            "card_deleted": bool(raw.get("card_deleted")),
            "revision": _revision(raw), "updated_at": str(raw.get("updated_at") or ""),
            "recurrence": raw.get("recurrence"), "recurrence_zone": raw.get("recurrence_zone"),
            "completed_occurrence_dates": list(raw.get("completed_occurrence_dates") or []),
            "attachments": list(raw.get("attachments") or [])}


def _entry_clock_text(value: str, zone) -> str:
    """日程时间在卡片背景里的写法：`YYYY-MM-DD HH:MM`（按显示时区），全天只写日期。"""
    text = str(value or "").strip()
    if len(text) <= 10:
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text.replace("T", " ")[:16]
    if moment.tzinfo is not None:
        moment = moment.astimezone(zone)
    return moment.strftime("%Y-%m-%d %H:%M")


def entry_card_background(entry: Dict[str, Any], zone=None) -> str:
    """日程变成行动卡时的“背景”：时间（活动写起止、待办写截止）、地点、备注，有什么写什么。"""
    zone = zone or effective_time_zone()
    lines = []
    if entry["kind"] == "todo":
        if entry["due_at"]:
            lines.append("截止：" + _entry_clock_text(entry["due_at"], zone))
    elif entry["start_at"]:
        start = _entry_clock_text(entry["start_at"], zone)
        end = entry["end_at"]
        if entry["all_day"]:  # 全天日程存的是“最后一天的次日”
            try:
                end = (calendar_date(end[:10]) - timedelta(days=1)).isoformat() if end else ""
            except ValueError:
                end = ""
            end = end if end > start else ""
        else:
            end = _entry_clock_text(end, zone) if end else ""
        lines.append(f"开始：{start}" + (f"；结束：{end}" if end else ""))
    if entry["location"]:
        lines.append("地点：" + entry["location"])
    if entry["notes"]:
        notes = entry["notes"]
        lines.append("备注：" + (notes if len(notes) <= _ENTRY_NOTES_IN_BACKGROUND else notes[:_ENTRY_NOTES_IN_BACKGROUND] + "…"))
    return "\n".join(lines)


def _entry_anchor(entry):
    return entry["due_at"] if entry["kind"] == "todo" else entry["start_at"]


def _recurrence_zone(entry, display_zone):
    name = entry.get("recurrence_zone")
    if type(name) is int:
        return timezone(timedelta(seconds=name))
    return named_time_zone(name) if name else display_zone


def _candidate_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    view = {"id": raw["id"], **{key: str(raw.get(key) or "") for key in IMPORT_CANDIDATE_FIELDS},
            "state": str(raw.get("state") or "pending"), "source": str(raw.get("source") or ""),
            "evidence": str(raw.get("evidence") or ""),
            "source_text": str(raw.get("source_text") or ""),
            "source_text_unmatched": bool(raw.get("source_text_unmatched")),
            "ignore_reason": str(raw.get("ignore_reason") or ""),
            "source_day": str(raw.get("source_day") or ""), "review_reason": str(raw.get("review_reason") or ""),
            "attachments": [str(path) for path in raw.get("attachments") or [] if isinstance(path, str)],
            "revision": _revision(raw)}
    if isinstance(raw.get("result"), dict):
        view["result"] = copy.deepcopy(raw["result"])
    return view


def _proposal_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], "state": str(raw.get("state") or "pending"), "where": str(raw.get("where") or "palette"),
            "revision": _revision(raw), "tool": str(raw.get("tool") or ""),
            "arguments": copy.deepcopy(raw.get("arguments") or {}), "summary": str(raw.get("summary") or ""),
            "reason": str(raw.get("reason") or ""), "card_id": str(raw.get("card_id") or ""),
            "card_name": str(raw.get("card_name") or ""), "context": copy.deepcopy(raw.get("context") or {}),
            "error": str(raw.get("error") or ""), "created_at": str(raw.get("created_at") or ""),
            "handled_at": str(raw.get("handled_at") or ""), "result": copy.deepcopy(raw.get("result") or {})}


def _preference_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], "revision": _revision(raw), "state": str(raw.get("state") or "active"),
            "scope": {"kind": str((raw.get("scope") or {}).get("kind") or "global"),
                      "value": str((raw.get("scope") or {}).get("value") or "")},
            "content": str(raw.get("content") or ""),
            "default_agent": str(raw.get("default_agent") or ""),
            "evidence": str(raw.get("evidence") or ""),
            "enabled": raw.get("enabled") is not False, "use_count": int(raw.get("use_count") or 0),
            "source": str(raw.get("source") or "user"), "created_at": str(raw.get("created_at") or ""),
            "handled_at": str(raw.get("handled_at") or "")}


def _suggestion_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], "revision": _revision(raw), "state": str(raw.get("state") or "suggested"),
            "kind": str(raw.get("kind") or ""), "change": copy.deepcopy(raw.get("change") or {}),
            "reason": str(raw.get("reason") or ""), "evidence": copy.deepcopy(raw.get("evidence") or []),
            "fingerprint": str(raw.get("fingerprint") or ""), "created_at": str(raw.get("created_at") or ""),
            "handled_at": str(raw.get("handled_at") or "")}


def _verification_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], "card_id": str(raw.get("card_id") or ""), "state": str(raw.get("state") or "pending"),
            "agent": str(raw.get("agent") or ""), "dispatch_id": str(raw.get("dispatch_id") or ""),
            "session_id": str(raw.get("session_id") or ""), "summary": str(raw.get("summary") or ""),
            "changes": copy.deepcopy(raw.get("changes") if isinstance(raw.get("changes"), dict) else {}),
            "created_at": str(raw.get("created_at") or ""), "handled_at": str(raw.get("handled_at") or ""),
            "return_reason": str(raw.get("return_reason") or ""), "revision": _revision(raw)}


# ---------------------------------------------------------------- Store


_RUN_PRIVATE = {"pending", "announced", "queued_text", "queued_resume", "queued_at"}


def _redacted_run(run: Dict[str, Any]) -> Dict[str, Any]:
    return {**run, **{key: redact_log(run[key]) for key in ("error", "conclusion") if key in run}}


def run_view(run: Dict[str, Any]) -> Dict[str, Any]:
    """推送与接口里的运行视图：不含内部排队字段，只给出排队条数。"""
    view = {key: value for key, value in run.items() if key not in _RUN_PRIVATE}
    view["pending_count"] = len(run.get("pending") or [])
    return view


class Store:
    """唯一的数据模块。一个数据目录一个实例（同一个数据库文件在进程内共用一个连接）。"""

    def __init__(self, data_dir: Optional[Path] = None, *, clock: Callable[[], Any] = workbench_now,
                 changes: Optional[ChangeFeed] = None) -> None:
        self.db_path, self.state_dir, self.backup_root = self.paths = _store_paths(data_dir)
        self.clock = clock
        self.changes = changes or _feed_for(self.db_path)
        self._db  # 第一次打开时建表、迁移旧数据；失败抛 StoreDataError，调用方据此拒绝启动

    # ------------------------------------------------------------ 底层数据库

    def close(self) -> None:
        """关闭这个数据库文件的连接（测试清理临时目录用）；之后再用同一个 Store 会重新打开。"""
        forget(self.db_path)

    @property
    def _db(self) -> Database:
        return get_database(self.db_path, self._bootstrap)

    def _bootstrap(self, database: Database) -> None:
        store_migration.prepare(database, self.state_dir, self.backup_root, self.clock())

    def _now(self, *, timespec="seconds") -> str:
        return self.clock().isoformat(timespec=timespec)

    def _entry(self, *, entity: str, record_id: str, card_id: Optional[str], action: str,
               before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]], actor: Actor,
               extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        dispatch_activity = entity == "dispatch" or bool(actor.dispatch_id)
        entry = {"id": uuid.uuid4().hex, "at": self._now(timespec="microseconds" if dispatch_activity else "seconds"),
                 "card_id": card_id, "entity": entity, "entity_id": record_id, "action": action,
                 "revision": (after or {}).get("revision"), "actor": actor.as_dict(),
                 "changes": _changes(before, after), **(extra or {})}
        return redact_log(entry) if dispatch_activity else entry

    def _commit(self, *, projects: Optional[Dict[str, Any]] = None, schedules: Optional[List[Dict[str, Any]]] = None,
                candidates: Optional[Dict[str, Dict[str, Any]]] = None, ledger_steps=(), entity: str,
                record_id: str, card_id: Optional[str], action: str, before: Optional[Dict[str, Any]],
                after: Optional[Dict[str, Any]], actor: Actor, extra: Optional[Dict[str, Any]] = None):
        """一个事务里写数据、追加这次写入的动态；调用方持有状态锁。成功后发布变更事件。

        领域方法自己管理 revision（例如改步骤不改卡片的 revision），所以这里不自动递增。

        `ledger_steps` 是同一次提交里要一并写的账本类文件（日程请求账本、附件索引）：它们在
        数据写入之后、事务提交之前执行，失败则数据库回滚、已写的文件按各步的撤销函数还原。
        """
        entry = self._entry(entity=entity, record_id=record_id, card_id=card_id, action=action,
                            before=before, after=after, actor=actor, extra=extra)
        self._apply(projects, schedules, candidates, ledger_steps, lambda changes: [entry], assign_revisions=False)
        return entry

    def commit_documents(self, *, projects: Optional[Dict[str, Any]] = None,
                         schedules: Optional[List[Dict[str, Any]]] = None,
                         candidates: Optional[Dict[str, Dict[str, Any]]] = None, ledger_steps=(),
                         actor: Optional[Actor] = None) -> List[Dict[str, Any]]:
        """迁移期模块的写入口：整份文档与库里现状比较，变化的记录各记一条动态、递增 revision。"""
        actor = actor or Actor(kind="system", source="workbench")
        entries: List[Dict[str, Any]] = []

        def build(changes: List[Change]) -> List[Dict[str, Any]]:
            for change in changes:
                after, before = change.after, change.before
                record = after or before or {}
                card_id = None
                if change.entity == "card":
                    card_id = change.record_id
                elif change.entity == "calendar_entry":
                    card_id = self._db.card_for_linked_item(change.record_id)
                elif change.entity == "candidate":
                    card_id = record.get("target_project_id") or None
                entries.append(self._entry(entity=change.entity, record_id=change.record_id, card_id=card_id,
                                           action=change.action, before=before, after=after, actor=actor))
            return entries

        self._apply(projects, schedules, candidates, ledger_steps, build)
        return entries

    def _stamp(self, database: Database, changes: List[Change]) -> None:
        """记下卡片、日程最近一次变化的时间（Drive 同步比较本地与远端新旧时用）。"""
        entities = {change.entity for change in changes}
        stamp = self.clock().timestamp()
        if entities & {"card", "category"}:
            database.set_meta("projects_modified_at", stamp)
        if "calendar_entry" in entities:
            database.set_meta("schedules_modified_at", stamp)

    def projects_modified_at(self) -> float:
        return float(self._db.meta("projects_modified_at", 0.0))

    def schedules_modified_at(self) -> float:
        return float(self._db.meta("schedules_modified_at", 0.0))

    def _apply(self, projects, schedules, candidates, ledger_steps, build_entries, *, assign_revisions=True,
               verifications=None, proposals=None, dispatch_preferences=None,
               learning_suggestions=None) -> None:
        database = self._db
        ledger_done = False
        try:
            with database.transaction():
                changes = database.save_documents(projects=projects, schedules=schedules, candidates=candidates,
                                                  verifications=verifications, proposals=proposals,
                                                  dispatch_preferences=dispatch_preferences,
                                                  learning_suggestions=learning_suggestions,
                                                  assign_revisions=assign_revisions)
                self._stamp(database, changes)
                entries = build_entries(changes)
                for entry in entries:
                    database.append_activity(entry)
                if ledger_steps:
                    _write_state_steps(list(ledger_steps))  # 失败时它自己补偿已写的账本，并让事务回滚
                    ledger_done = True
        except sqlite3.Error as exc:
            # 数据库写入或提交失败：事务已回滚；提交阶段才失败时，账本文件也要还原。
            undone = {}
            for name, _path, _write, undo in reversed(list(ledger_steps) if ledger_done else []):
                if undo is not None:
                    try:
                        undo()
                        undone[name] = {"ok": True}
                    except OSError as undo_error:
                        undone[name] = {"ok": False, "error": str(undo_error)}
            raise CompoundStateWriteError(self.db_path, OSError(str(exc)), {
                "failed_step": "database", "succeeded_steps": [],
                "rollback": {"attempted": bool(undone), "ok": all(row["ok"] for row in undone.values()),
                             "steps": undone},
                "persisted": {"database": "previous",
                              **{name: "previous" if undone.get(name, {}).get("ok", True) else "new"
                                 for name, *_ in (ledger_steps if ledger_done else ())}}}) from exc
        for entry in entries:
            self.changes.publish({"type": "store_change", "entity": entry["entity"], "id": entry["entity_id"],
                                  "card_id": entry["card_id"], "action": entry["action"],
                                  "revision": entry["revision"], "activity_id": entry["id"], "at": entry["at"]})

    @staticmethod
    def _find_card(doc: Dict[str, Any], card_id: str) -> Optional[Dict[str, Any]]:
        return next((card for card in doc["projects"] if isinstance(card, dict) and card.get("id") == card_id), None)

    # ------------------------------------------------------------ 卡片

    def list_cards(self) -> List[Dict[str, Any]]:
        return [_card_view(card) for card in self._db.load_cards() if card.get("id")]

    def get_card(self, card_id: str) -> Dict[str, Any]:
        card = self._db.load_card(card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return _card_view(card)

    def _clean_card_fields(self, raw: Any, categories: List[Dict[str, Any]]) -> Dict[str, Any]:
        if isinstance(raw, dict) and any(key in raw for key in ("due_at", "deadline_at", "start_at", "end_at", "local_schedule")):
            raise InvalidInput("行动卡不再拥有时间字段，请先建为日程或待办再设为行动卡")
        fields = _fields(raw, _CARD_MAP)
        clean: Dict[str, Any] = {}
        for field, value in fields.items():
            if field == "progress":
                clean[field] = _text_list(value, "进展")
            elif field == "status":
                clean[field] = _choice(value, CARD_STATUSES, "状态")
            elif field == "category":
                clean[field] = _choice(value, {"", *(cat.get("id") for cat in categories)}, "分类")
            elif field == "name":
                clean[field] = _text(value, "名称", limit=_SHORT_LIMIT)
                if not clean[field]:
                    raise InvalidInput("卡片名称不能为空")
            else:
                clean[field] = _text(value, field)
        return clean

    def _new_card(self, doc: Dict[str, Any], clean: Dict[str, Any], now: str) -> Dict[str, Any]:
        """按已校验的字段造一张新卡并放进 `doc`（不提交）；只能在持有 STATE_LOCK 时调用。"""
        categories = get_categories(doc)
        card = {"id": f"CARD-{uuid.uuid4().hex[:10]}", "category": categories[0]["id"] if categories else "", "status": "in_progress",
                "background": "", "goal": "", "completed": [],
                "created_at": now}
        card.update({_CARD_MAP[field]: value for field, value in clean.items()})
        store_card_graph(card, normalize_action_graph({"nodes": [], "edges": [], "updated_at": now},
                                                      allow_empty_graph=True))
        card.update(revision=1, updated_at=now)
        doc["categories"] = categories
        doc["projects"].append(card)
        doc["updated_at"] = now
        return card

    def check_card(self, fields: Any) -> None:
        """只校验一张新卡的字段，不写入；不合法抛 InvalidInput。"""
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            if not self._clean_card_fields(fields, get_categories(doc)).get("name"):
                raise InvalidInput("卡片名称不能为空")

    def create_card(self, fields: Any, actor: Actor) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            clean = self._clean_card_fields(fields, get_categories(doc))
            if not clean.get("name"):
                raise InvalidInput("卡片名称不能为空")
            card = self._new_card(doc, clean, self._now())
            after = _card_view(card)
            entry = self._commit(projects=doc, entity="card", record_id=card["id"],
                                 card_id=card["id"], action="created", before=None, after=after, actor=actor,
                                 )
        return after, entry

    def update_card(self, card_id: str, fields: Any, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card = self._find_card(doc, card_id)
            _expect("card", card_id, expected_revision, card, _card_view)
            clean = self._clean_card_fields(fields, get_categories(doc))
            before = _card_view(card)
            now = self._now()
            card.update({_CARD_MAP[field]: value for field, value in clean.items()})
            card.update(revision=_revision(card) + 1, updated_at=now)
            doc["updated_at"] = now
            after = _card_view(card)
            entry = self._commit(projects=doc, entity="card", record_id=card_id,
                                 card_id=card_id, action="updated", before=before, after=after, actor=actor,
                                 )
        return after, entry

    def delete_card(self, card_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card = self._find_card(doc, card_id)
            _expect("card", card_id, expected_revision, card, _card_view)
            before = _card_view(card)
            doc["projects"] = [item for item in doc["projects"] if item is not card]
            now = self._now()
            doc["updated_at"] = now
            schedules = self._db.load_schedules()
            unlinked = False
            for item in schedules:
                if item.get("card_id") == card_id:
                    item["card_id"] = ""
                    item["card_deleted"] = True
                    item.update(revision=_revision(item) + 1, updated_at=now)
                    unlinked = True
            entry = self._commit(projects=doc, schedules=schedules if unlinked else None, entity="card", record_id=card_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 )
        return None, entry

    # ------------------------------------------------------------ 步骤与步骤关系

    def _card_graph(self, doc: Dict[str, Any], card_id: str):
        card = self._find_card(doc, card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return card, read_card_graph(card, allow_empty_graph=True)

    def _stored_graph(self, card_id: str):
        card = self._db.load_card(card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return read_card_graph(card, allow_empty_graph=True)

    def list_steps(self, card_id: str) -> List[Dict[str, Any]]:
        graph = self._stored_graph(card_id)
        return [_step_view(card_id, node) for node in graph["nodes"]]

    def get_step(self, card_id: str, step_id: str) -> Dict[str, Any]:
        step = next((item for item in self.list_steps(card_id) if item["id"] == step_id), None)
        if step is None:
            raise NotFound("步骤不存在")
        return step

    def list_relations(self, card_id: str) -> List[Dict[str, Any]]:
        graph = self._stored_graph(card_id)
        return [_relation_view(card_id, edge) for edge in graph["edges"]]

    def get_relation(self, card_id: str, relation_id: str) -> Dict[str, Any]:
        relation = next((item for item in self.list_relations(card_id) if item["id"] == relation_id), None)
        if relation is None:
            raise NotFound("步骤关系不存在")
        return relation

    @staticmethod
    def _clean_step_fields(raw: Any) -> Dict[str, Any]:
        fields = _fields(raw, ("text", "owner", "status", "blocker", "assignees", "layout"))
        clean: Dict[str, Any] = {}
        if "text" in fields:
            clean["text"] = _text(fields["text"], "步骤内容", limit=_SHORT_LIMIT * 5)
            if not clean["text"]:
                raise InvalidInput("步骤内容不能为空")
        if "owner" in fields:
            clean["owner"] = _choice(fields["owner"], VALID_OWNERS, "负责人")
        if "status" in fields:
            clean["status"] = _choice(fields["status"], VALID_NODE_STATUSES, "步骤状态")
        if "blocker" in fields:
            clean["blocker"] = _text(fields["blocker"], "阻塞", limit=_SHORT_LIMIT * 5)
        if "assignees" in fields:
            clean["agents"] = _text_list(fields["assignees"], "执行助手")
        if "layout" in fields:
            layout = fields["layout"]
            if not isinstance(layout, dict) or set(layout) - {"x", "y", "width"} or any(
                    isinstance(v, bool) or not isinstance(v, (int, float)) for v in layout.values()):
                raise InvalidInput("步骤位置格式不正确")
            clean.update({"w" if key == "width" else key: value for key, value in layout.items()})
            if "w" in clean and not MIN_NODE_WIDTH <= clean["w"] <= MAX_NODE_WIDTH:
                raise InvalidInput("步骤宽度超出范围")
        return clean

    def _save_graph(self, card: Dict[str, Any], raw_graph: Dict[str, Any], now: str) -> Dict[str, Any]:
        raw_graph["updated_at"] = now
        graph = normalize_action_graph(raw_graph, allow_empty_graph=True)
        store_card_graph(card, graph)
        return graph

    def create_step(self, card_id: str, fields: Any, actor: Actor):
        clean = self._clean_step_fields(fields)
        if not clean.get("text"):
            raise InvalidInput("步骤内容不能为空")
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card, graph = self._card_graph(doc, card_id)
            now = self._now()
            step_id = f"s_{uuid.uuid4().hex[:8]}"
            count = len(graph["nodes"])
            node = {"id": step_id, "x": 28 + (count % 3) * 256, "y": 28 + (count // 3) * 128,
                    **clean, "revision": 1, "updated_at": now}
            graph = self._save_graph(card, {**graph, "nodes": [*graph["nodes"], node]}, now)
            after = _step_view(card_id, next(item for item in graph["nodes"] if item["id"] == step_id))
            entry = self._commit(projects=doc, entity="step", record_id=step_id,
                                 card_id=card_id, action="created", before=None, after=after, actor=actor,
                                 )
        return after, entry

    def update_step(self, card_id: str, step_id: str, fields: Any, expected_revision: Any, actor: Actor):
        clean = self._clean_step_fields(fields)
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card, graph = self._card_graph(doc, card_id)
            node = next((item for item in graph["nodes"] if item["id"] == step_id), None)
            _expect("step", step_id, expected_revision, node, lambda raw: _step_view(card_id, raw))
            before = _step_view(card_id, node)
            now = self._now()
            node.update(clean, revision=_revision(node) + 1, updated_at=now)
            graph = self._save_graph(card, graph, now)
            after = _step_view(card_id, next(item for item in graph["nodes"] if item["id"] == step_id))
            entry = self._commit(projects=doc, entity="step", record_id=step_id,
                                 card_id=card_id, action="updated", before=before, after=after, actor=actor,
                                 )
        return after, entry

    def delete_step(self, card_id: str, step_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card, graph = self._card_graph(doc, card_id)
            node = next((item for item in graph["nodes"] if item["id"] == step_id), None)
            _expect("step", step_id, expected_revision, node, lambda raw: _step_view(card_id, raw))
            before = _step_view(card_id, node)
            removed = [edge["id"] for edge in graph["edges"] if step_id in (edge["from"], edge["to"])]
            graph = {**graph, "nodes": [item for item in graph["nodes"] if item["id"] != step_id],
                     "edges": [edge for edge in graph["edges"] if edge["id"] not in removed]}
            self._save_graph(card, graph, self._now())
            entry = self._commit(projects=doc, entity="step", record_id=step_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 extra={"removed_relations": removed})
        return None, entry

    @staticmethod
    def _clean_relation_fields(raw: Any) -> Dict[str, Any]:
        fields = _fields(raw, ("from", "to", "style", "label"))
        clean: Dict[str, Any] = {}
        for key in ("from", "to"):
            if key in fields:
                clean[key] = _text(fields[key], "关系端点", limit=_SHORT_LIMIT)
        if "style" in fields:
            clean["style"] = _choice(fields["style"], VALID_EDGE_STYLES, "关系样式")
        if "label" in fields:
            clean["label"] = _text(fields["label"], "关系标签", limit=32)
        return clean

    def _write_relation(self, card_id, relation_id, clean, expected_revision, actor, *, create):
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card, graph = self._card_graph(doc, card_id)
            now = self._now()
            if create:
                if not clean.get("from") or not clean.get("to"):
                    raise InvalidInput("步骤关系需要起点和终点")
                relation_id = f"r_{uuid.uuid4().hex[:8]}"
                edge = {"id": relation_id, "style": "arrow", "label": "", **clean, "revision": 1}
                graph["edges"].append(edge)
                before = None
            else:
                edge = next((item for item in graph["edges"] if item["id"] == relation_id), None)
                _expect("relation", relation_id, expected_revision, edge, lambda raw: _relation_view(card_id, raw))
                before = _relation_view(card_id, edge)
                edge.update(clean, revision=_revision(edge) + 1)
            ids = {node["id"] for node in graph["nodes"]}
            if edge["from"] not in ids or edge["to"] not in ids or edge["from"] == edge["to"]:
                raise InvalidInput("步骤关系的端点无效")
            if any(other is not edge and (other["from"], other["to"], other["style"]) ==
                   (edge["from"], edge["to"], edge["style"]) for other in graph["edges"]):
                raise InvalidInput("相同的步骤关系已存在")
            graph = self._save_graph(card, graph, now)
            after = _relation_view(card_id, next(item for item in graph["edges"] if item["id"] == relation_id))
            entry = self._commit(projects=doc, entity="relation", record_id=relation_id,
                                 card_id=card_id, action="created" if create else "updated", before=before,
                                 after=after, actor=actor)
        return after, entry

    def create_relation(self, card_id: str, fields: Any, actor: Actor):
        return self._write_relation(card_id, None, self._clean_relation_fields(fields), None, actor, create=True)

    def update_relation(self, card_id: str, relation_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_relation(card_id, relation_id, self._clean_relation_fields(fields),
                                    expected_revision, actor, create=False)

    def delete_relation(self, card_id: str, relation_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card, graph = self._card_graph(doc, card_id)
            edge = next((item for item in graph["edges"] if item["id"] == relation_id), None)
            _expect("relation", relation_id, expected_revision, edge, lambda raw: _relation_view(card_id, raw))
            before = _relation_view(card_id, edge)
            graph = {**graph, "edges": [item for item in graph["edges"] if item["id"] != relation_id]}
            self._save_graph(card, graph, self._now())
            entry = self._commit(projects=doc, entity="relation", record_id=relation_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 )
        return None, entry

    # ------------------------------------------------------------ 分类

    def list_categories(self) -> List[Dict[str, Any]]:
        return [_category_view(cat) for cat in self._categories()]

    def _categories(self) -> List[Dict[str, Any]]:
        return self._db.load_categories()

    def get_category(self, category_id: str) -> Dict[str, Any]:
        found = next((cat for cat in self.list_categories() if cat["id"] == category_id), None)
        if found is None:
            raise NotFound("分类不存在")
        return found

    @staticmethod
    def _clean_category_fields(raw: Any) -> Dict[str, Any]:
        fields = _fields(raw, ("name", "color"))
        clean: Dict[str, Any] = {}
        if "name" in fields:
            clean["name"] = _text(fields["name"], "分类名称", limit=64)
            if not clean["name"]:
                raise InvalidInput("分类名称不能为空")
        if "color" in fields:
            clean["color"] = _text(fields["color"], "分类颜色", limit=32)
        return clean

    def _write_category(self, category_id, fields, expected_revision, actor, *, op):
        clean = self._clean_category_fields(fields)
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            categories = [dict(cat) for cat in get_categories(doc)]
            if op == "create":
                if not clean.get("name"):
                    raise InvalidInput("分类名称不能为空")
                category_id = f"cat_{uuid.uuid4().hex[:10]}"
                target = {"id": category_id, "name": clean["name"], "color": clean.get("color") or "#475569",
                          "revision": 1}
                categories.append(target)
                before = None
            else:
                target = next((cat for cat in categories if cat.get("id") == category_id), None)
                _expect("category", category_id, expected_revision, target, _category_view)
                before = _category_view(target)
            if "name" in clean and any(cat is not target and cat.get("name") == clean["name"] for cat in categories):
                raise InvalidInput("分类已存在")
            if op == "update":
                target.update(clean, revision=_revision(target) + 1)
            doc["categories"] = categories
            doc["updated_at"] = self._now()
            after = _category_view(target)
            entry = self._commit(projects=doc, entity="category", record_id=category_id,
                                 card_id=None, action={"create": "created", "update": "updated"}[op],
                                 before=before, after=after, actor=actor)
            if op == "create":
                self.forget_deleted_category_name(clean["name"])
        return after, entry

    # 被用户删除的分类名：删除后再次创建同名分类时据此解除记录（ADR-0030）。
    _DELETED_NAMES_KEY = "deleted_category_names"

    def deleted_category_names(self) -> List[str]:
        names = self._db.meta(self._DELETED_NAMES_KEY, [])
        return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []

    def forget_deleted_category_name(self, name: str) -> None:
        names = self.deleted_category_names()
        if name in names:
            self._db.set_meta(self._DELETED_NAMES_KEY, [item for item in names if item != name])

    def category_usage(self, category_id: str) -> Dict[str, int]:
        """删除前的统计：这个分类下的卡片数与日程数（日程按条目，不展开重复）。"""
        self.get_category(category_id)
        return self._db.category_usage(category_id)

    def _delete_category(self, category_id, expected_revision, actor, delete_entries=False):
        """删除分类（ADR-0030）：同一事务里，其下卡片转入“未分类”（category 置空）；
        日程默认也转入“未分类”，`delete_entries=True` 时改为整条删除（重复日程整个系列、
        行动卡与它们的关联一并移除）。再删分类记录；任何一步失败整体回滚、不发事件。"""
        moved_by = replace(actor, source="category-delete")
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            categories = [dict(cat) for cat in get_categories(doc)]
            target = next((cat for cat in categories if cat.get("id") == category_id), None)
            _expect("category", category_id, expected_revision, target, _category_view)
            before = _category_view(target)
            now = self._now()
            schedules = self._db.load_schedules()
            in_category = [item for item in schedules if item.get("category") == category_id]
            gone = {item["id"] for item in in_category} if delete_entries else set()
            removed_by_card: Dict[str, int] = {}
            for item in in_category if delete_entries else ():
                if item.get("card_id"):
                    removed_by_card[item["card_id"]] = removed_by_card.get(item["card_id"], 0) + 1
            touched: Dict[str, Dict[str, Any]] = {}
            for card in doc["projects"]:
                if not isinstance(card, dict):
                    continue
                source = card.get("linked_source")
                linked = isinstance(source, dict) and source.get("local") and source.get("item_id") in gone
                moved = card.get("category") == category_id
                if not (moved or linked or card.get("id") in removed_by_card):
                    continue
                touched[card["id"]] = _card_view(card)
                if linked:
                    card["linked_source"] = None
                    removed_by_card[card["id"]] = removed_by_card.get(card["id"], 0) + 1
                if moved:
                    card["category"] = ""
                if moved or linked:
                    card.update(revision=_revision(card) + 1, updated_at=now)
            entries_before: Dict[str, Dict[str, Any]] = {}
            if delete_entries:
                for item in in_category:
                    entries_before[item["id"]] = _entry_view(item)
                schedules = [item for item in schedules if item["id"] not in gone]
            else:
                for item in in_category:
                    entries_before[item["id"]] = _entry_view(item)
                    item.update(category="", revision=_revision(item) + 1, updated_at=now)
            doc["categories"] = [cat for cat in categories if cat is not target]
            doc["updated_at"] = now
            rows: List[Dict[str, Any]] = [self._entry(
                entity="category", record_id=category_id, card_id=None, action="deleted", before=before,
                after=None, actor=actor,
                extra={"moved_cards": sum(1 for card in touched.values() if card["category"] == category_id),
                       "entries": len(entries_before), "with_entries": bool(delete_entries)})]
            for card in doc["projects"]:
                if card.get("id") in touched:
                    extra = {"category_name": before["name"], "moved": touched[card["id"]]["category"] == category_id}
                    if removed_by_card.get(card["id"]):
                        extra["entries_deleted"] = removed_by_card[card["id"]]
                    rows.append(self._entry(entity="card", record_id=card["id"], card_id=card["id"],
                                            action="category_deleted", before=touched[card["id"]],
                                            after=_card_view(card), actor=moved_by, extra=extra))
            if delete_entries:
                for item_id, item_before in entries_before.items():
                    rows.append(self._entry(entity="calendar_entry", record_id=item_id,
                                            card_id=item_before.get("card_id") or None, action="deleted",
                                            before=item_before, after=None, actor=moved_by))
            else:
                for item in in_category:
                    rows.append(self._entry(entity="calendar_entry", record_id=item["id"], card_id=None,
                                            action="updated", before=entries_before[item["id"]],
                                            after=_entry_view(item), actor=moved_by))

            def build(_changes):
                names = self.deleted_category_names()
                if before["name"] not in names:
                    self._db.set_meta(self._DELETED_NAMES_KEY, [*names, before["name"]])
                return rows

            self._apply(doc, schedules if in_category else None, None, (), build, assign_revisions=False)
        return None, rows[0]

    def create_category(self, fields: Any, actor: Actor):
        return self._write_category(None, fields, None, actor, op="create")

    def update_category(self, category_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_category(category_id, fields, expected_revision, actor, op="update")

    def delete_category(self, category_id: str, expected_revision: Any, actor: Actor, *, delete_entries: bool = False):
        """删除分类。默认其下卡片和日程转入“未分类”；`delete_entries=True` 时日程改为永久删除（卡片仍只转入未分类）。"""
        return self._delete_category(category_id, expected_revision, actor, delete_entries)

    # ------------------------------------------------------------ 日程

    def list_calendar_entries(self, *, card_id: Optional[str] = None) -> List[Dict[str, Any]]:
        entries = [_entry_view(item) for item in self._db.load_schedules() if item.get("id")]
        if card_id is not None:
            return [entry for entry in entries if entry["card_id"] == card_id]
        return entries

    def list_card_calendar_entries(self, card_id: str) -> List[Dict[str, Any]]:
        self.get_card(card_id)
        return self.list_calendar_entries(card_id=card_id)

    def list_calendar_occurrences(self, start: str, end: str) -> List[Dict[str, Any]]:
        try:
            first, stop = calendar_date(start), calendar_date(end)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        if first >= stop:
            raise InvalidInput("查询结束日期必须晚于开始日期")
        display_zone = effective_time_zone()
        items = []
        # 数据库按日期预筛（前后各放宽两天，覆盖时区换算造成的日期偏移）；精确判断仍在下面按规则展开。
        window = (first - timedelta(days=2)).isoformat(), (stop + timedelta(days=2)).isoformat()
        candidates = [_entry_view(item) for item in self._db.load_schedules_between(*window) if item.get("id")]
        for entry in candidates:
            anchor = _entry_anchor(entry)
            if not anchor:
                if entry["kind"] == "todo":
                    items.append(entry)
                continue
            rule = entry["recurrence"]
            try:
                occurrences = list(expand_occurrences(rule, anchor, entry["end_at"], first, stop,
                                                      _recurrence_zone(entry, display_zone), display_zone))
            except (ValueError, OverflowError):
                # Older entries may have dates that the calendar cannot display.
                continue
            if not rule:
                if occurrences:
                    items.append(entry)
                continue
            completed = set(entry["completed_occurrence_dates"])
            del entry["completed_occurrence_dates"]
            for occurrence in occurrences:
                day = occurrence.day.isoformat()
                instance = {**entry, "occurrence_id": f'{entry["id"]}:{day}', "occurrence_date": day}
                if entry["kind"] == "todo":
                    instance["due_at"] = occurrence.start
                    if entry["status"] != "archived":
                        instance["status"] = "done" if day in completed else "open"
                else:
                    instance.update(start_at=occurrence.start, end_at=occurrence.end)
                items.append(instance)
        return items

    def get_calendar_entry(self, entry_id: str) -> Dict[str, Any]:
        found = self._db.load_schedule(entry_id)
        if found is None:
            raise NotFound("日程不存在")
        return _entry_view(found)

    def _apply_entry_fields(self, item: Dict[str, Any], raw: Any, categories, card_exists=None) -> None:
        fields = _fields(raw, ("kind", "title", "category", "start_at", "end_at", "due_at", "location",
                               "notes", "status", "recurrence", "occurrence_completion", "card_id"))
        if "occurrence_completion" in fields:
            if len(fields) != 1:
                raise InvalidInput("请单独更新本次完成状态")
            self._apply_occurrence_completion(item, fields["occurrence_completion"])
            return
        if "card_id" in fields:
            card_id = _text(fields["card_id"], "关联行动卡", limit=_SHORT_LIMIT)
            if card_id and (card_exists is None or not card_exists(card_id)):
                raise InvalidInput("关联的行动卡不存在")
            item["card_id"] = card_id
            item.pop("card_deleted", None)
        if "kind" in fields:
            item["kind"] = ENTRY_KINDS[_choice(fields["kind"], ENTRY_KINDS, "日程类型")]
        if "title" in fields:
            item["name"] = _text(fields["title"], "日程名称", limit=_SHORT_LIMIT)
        if "category" in fields:
            item["category"] = _choice(fields["category"], {"", *(cat.get("id") for cat in categories)}, "分类")
        for key in ("location", "notes"):
            if key in fields:
                item[key] = _text(fields[key], key)
        if "status" in fields:
            status = _choice(fields["status"], ENTRY_STATUSES, "日程状态")
            item["status"] = "" if status == "open" else status
        if item.get("kind") == "task":
            if "due_at" in fields:
                due = _text(fields["due_at"], "截止时间", limit=64)
                item.update(start_at=due, due_at=due, deadline_at=due)
            elif "start_at" not in item:
                item["start_at"] = item.get("due_at", "")
        else:
            for key in ("start_at", "end_at"):
                if key in fields:
                    item[key] = _text(fields[key], "时间", limit=64)
        if not item.get("name"):
            raise InvalidInput("请输入日程名称")
        if item.get("kind") == "event" and not item.get("start_at"):
            raise InvalidInput("活动需要开始时间")
        try:
            normalize_local_schedule(item)
        except (TypeError, ValueError) as exc:
            raise InvalidInput("请检查日期与时间") from exc
        if "recurrence" in fields or item.get("recurrence"):
            self._apply_entry_recurrence(item, fields.get("recurrence", item.get("recurrence")))

    @staticmethod
    def _apply_entry_recurrence(item, rule):
        if rule is None:
            item.update(recurrence=None, recurrence_zone=None, completed_occurrence_dates=[])
            return
        anchor = _entry_anchor(_entry_view(item))
        if not anchor:
            raise InvalidInput("重复待办需要设置截止日期")
        zone = _recurrence_zone(item, effective_time_zone())
        try:
            normalized = normalize_recurrence(rule, anchor_date(anchor, zone))
        except (ValueError, OverflowError) as exc:
            raise InvalidInput(str(exc)) from exc
        zone_key = getattr(zone, "key", None)
        if zone_key is None:
            zone_key = int(zone.utcoffset(None).total_seconds())
        item.update(recurrence=normalized, recurrence_zone=zone_key)

    @staticmethod
    def _apply_occurrence_completion(item, raw):
        fields = _fields(raw, ("date", "done"))
        entry = _entry_view(item)
        rule = entry["recurrence"]
        if entry["kind"] != "todo" or not rule or entry["status"] == "archived":
            raise InvalidInput("仅可更新有效的重复待办发生")
        if type(fields.get("done")) is not bool:
            raise InvalidInput("请指定本次完成状态")
        try:
            day = calendar_date(fields.get("date"))
            anchor = anchor_date(entry["due_at"], _recurrence_zone(entry, effective_time_zone()))
        except (ValueError, OverflowError) as exc:
            raise InvalidInput(str(exc)) from exc
        if not occurs_on(rule, anchor, day):
            raise InvalidInput("所选日期没有这项待办的发生")
        completed = set(entry["completed_occurrence_dates"])
        if fields["done"]:
            completed.add(day.isoformat())
        else:
            completed.discard(day.isoformat())
        item["completed_occurrence_dates"] = sorted(completed)

    def _new_entry(self, fields: Any, categories, now: str) -> Dict[str, Any]:
        """按字段造一条新日程（校验，不提交）；只能在持有 STATE_LOCK 时调用。"""
        target = {"id": f"LS-{uuid.uuid4().hex[:10]}", "kind": "event", "created_at": now}
        self._apply_entry_fields(target, fields, categories, self._db.card_exists)
        target.update(revision=1, updated_at=now)
        return target

    def _write_entry(self, entry_id, fields, expected_revision, actor, *, op):
        with STATE_LOCK:
            categories = self._categories()
            items = self._db.load_schedules()
            now = self._now()
            if op == "create":
                target = self._new_entry(fields, categories, now)
                entry_id = target["id"]
                items.append(target)
                before = None
            else:
                target = next((item for item in items if item.get("id") == entry_id), None)
                _expect("calendar_entry", entry_id, expected_revision, target, _entry_view)
                before = _entry_view(target)
                if op == "update":
                    self._apply_entry_fields(target, fields, categories, self._db.card_exists)
                    target.update(revision=_revision(target) + 1, updated_at=now)
                else:
                    items = [item for item in items if item is not target]
            after = None if op == "delete" else _entry_view(target)
            linked_card = (after or {}).get("card_id") or (before or {}).get("card_id")                 or self._db.card_for_linked_item(entry_id)
            entry = self._commit(schedules=items, entity="calendar_entry",
                                 record_id=entry_id, card_id=linked_card,
                                 action={"create": "created", "update": "updated", "delete": "deleted"}[op],
                                 before=before, after=after, actor=actor)
        return after, entry

    def check_calendar_entry(self, fields: Any) -> None:
        """只校验一条新日程的字段（含重复规则与关联卡片），不写入；不合法抛 InvalidInput。"""
        with STATE_LOCK:
            self._new_entry(fields, self._categories(), self._now())

    def create_calendar_entry(self, fields: Any, actor: Actor):
        return self._write_entry(None, fields, None, actor, op="create")

    def update_calendar_entry(self, entry_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_entry(entry_id, fields, expected_revision, actor, op="update")

    def delete_calendar_entry(self, entry_id: str, expected_revision: Any, actor: Actor):
        return self._write_entry(entry_id, None, expected_revision, actor, op="delete")

    def create_card_from_entry(self, entry_id: str, fields: Any, expected_revision: Any, actor: Actor):
        """把一条日程设为行动卡（#80）：新建卡、日程关联到它、表单里未保存的修改先应用，一个事务。

        卡片用保存后的日程内容：名称 = 标题，分类 = 日程分类，背景 = 时间、地点、备注，目标留空。
        重复日程整个系列共用这一张卡。已关联行动卡的日程不能再用。先校验后写，任一步失败整体回滚。
        返回 (日程, 日程的动态)。
        """
        raw = _fields(fields, ("kind", "title", "category", "start_at", "end_at", "due_at", "location",
                               "notes", "status", "recurrence"))
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            categories = get_categories(doc)
            items = self._db.load_schedules()
            target = next((item for item in items if item.get("id") == entry_id), None)
            _expect("calendar_entry", entry_id, expected_revision, target, _entry_view)
            before = _entry_view(target)
            if before["card_id"]:
                raise InvalidInput("这条日程已关联行动卡")
            if raw:
                self._apply_entry_fields(target, raw, categories, self._db.card_exists)
            saved = _entry_view(target)
            category = saved["category"] if any(cat.get("id") == saved["category"] for cat in categories) else ""
            clean = self._clean_card_fields({"name": saved["title"], "category": category,
                                             "background": entry_card_background(saved)}, categories)
            now = self._now()
            card = self._new_card(doc, clean, now)
            target.pop("card_deleted", None)
            target.update(card_id=card["id"], revision=_revision(target) + 1, updated_at=now)
            after = _entry_view(target)
            entries = [
                self._entry(entity="card", record_id=card["id"], card_id=card["id"], action="created",
                            before=None, after=_card_view(card), actor=actor,
                            extra={"from_entry_id": entry_id}),
                self._entry(entity="calendar_entry", record_id=entry_id, card_id=card["id"], action="updated",
                            before=before, after=after, actor=actor)]
            self._apply(doc, items, None, (), lambda changes: entries, assign_revisions=False)
        return after, entries[1]

    # ------------------------------------------------------------ 候选卡

    def list_candidates(self) -> List[Dict[str, Any]]:
        rows = self._db.load_candidates()
        return [_candidate_view(row) for row in rows.values() if row.get("id")]

    def get_candidate(self, candidate_id: str) -> Dict[str, Any]:
        found = self._db.load_candidates().get(candidate_id)
        if found is None:
            raise NotFound("候选卡不存在")
        return _candidate_view(found)

    @staticmethod
    def _clean_candidate_fields(raw: Any) -> Dict[str, Any]:
        fields = _fields(raw, (*IMPORT_CANDIDATE_FIELDS, "evidence", "attachments", "source_text"))
        clean = {key: _text(value, key) for key, value in fields.items() if key != "attachments"}
        if "attachments" in fields:
            clean["attachments"] = list(dict.fromkeys(_text_list(fields["attachments"], "附件")))
        if "kind" in clean and clean["kind"] not in {"", "event", "task"}:
            raise InvalidInput("候选卡类型无效")
        return clean

    def _write_candidate(self, candidate_id, fields, expected_revision, actor, *, op):
        clean = self._clean_candidate_fields(fields) if op != "delete" else {}
        with IMPORT_CANDIDATE_LOCK, STATE_LOCK:
            rows = self._db.load_candidates()
            if op == "create":
                if not clean.get("summary"):
                    raise InvalidInput("候选卡需要摘要")
                candidate_id = uuid.uuid4().hex
                target = {**{key: "" for key in IMPORT_CANDIDATE_FIELDS}, "id": candidate_id,
                          "source": actor.source, "evidence": "", "state": "pending", "revision": 0}
                rows[candidate_id] = target
                before = None
            else:
                target = rows.get(candidate_id) if isinstance(rows.get(candidate_id), dict) else None
                _expect("candidate", candidate_id, expected_revision, target, _candidate_view)
                if op == "update" and target.get("state", "pending") != "pending":
                    raise InvalidInput("候选卡已处理，不能再编辑")
                before = _candidate_view(target)
            if op == "delete":
                del rows[candidate_id]
                after = None
            else:
                target.update(clean, revision=_revision(target) + 1)
                after = _candidate_view(target)
            card_id = (after or before).get("target_project_id") or None
            entry = self._commit(candidates=rows, entity="candidate",
                                 record_id=candidate_id, card_id=card_id,
                                 action={"create": "created", "update": "updated", "delete": "deleted"}[op],
                                 before=before, after=after, actor=actor)
        return after, entry

    def create_candidate(self, fields: Any, actor: Actor):
        return self._write_candidate(None, fields, None, actor, op="create")

    def update_candidate(self, candidate_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_candidate(candidate_id, fields, expected_revision, actor, op="update")

    def delete_candidate(self, candidate_id: str, expected_revision: Any, actor: Actor):
        return self._write_candidate(candidate_id, None, expected_revision, actor, op="delete")

    # 状态只能经由确认、忽略、恢复改变（通用的 update 不接受 state）。

    def _candidate_transition(self, candidate_id, expected_revision, actor, *, to_state, from_states, action,
                              ignore_reason=""):
        with IMPORT_CANDIDATE_LOCK, STATE_LOCK:
            rows = self._db.load_candidates()
            target = rows.get(candidate_id) if isinstance(rows.get(candidate_id), dict) else None
            _expect("candidate", candidate_id, expected_revision, target, _candidate_view)
            if target.get("state", "pending") not in from_states:
                raise InvalidInput("候选卡当前状态不支持该操作")
            before = _candidate_view(target)
            target.update(state=to_state, revision=_revision(target) + 1)
            if to_state == "ignored":
                target["ignore_reason"] = ignore_reason  # 可选原因，供学习建议引用（ADR 0038）
            elif "ignore_reason" in target:
                del target["ignore_reason"]
            after = _candidate_view(target)
            entry = self._commit(candidates=rows, entity="candidate", record_id=candidate_id,
                                 card_id=target.get("target_project_id") or None, action=action,
                                 before=before, after=after, actor=actor)
        return after, entry

    def ignore_candidate(self, candidate_id: str, expected_revision: Any, actor: Actor, reason: Any = ""):
        reason = _text(reason, "忽略原因", limit=_SHORT_LIMIT * 2) if reason else ""
        return self._candidate_transition(candidate_id, expected_revision, actor, to_state="ignored",
                                          from_states=("pending",), action="ignored", ignore_reason=reason)

    def restore_candidate(self, candidate_id: str, expected_revision: Any, actor: Actor):
        return self._candidate_transition(candidate_id, expected_revision, actor, to_state="pending",
                                          from_states=("ignored",), action="restored")

    def confirm_candidate(self, candidate_id: str, expected_revision: Any, landing: Any):
        """一步确认候选卡：建为日程、建为行动卡或追加到某张卡，是一个原子事务。

        一个事务里完成：建卡/建日程/追加进展、候选附件挂到落地的卡或日程、候选改为已处理、
        卡片动态（写入者是这条候选）和 store_change 事件。先校验后写，任一步失败整体回滚。
        `landing` 是 {"action": "entry"|"card"|"append", "fields": {...}, "card_id": ..., "progress": ...}：
        没写的字段用候选卡自己的内容。返回 (候选卡, 落地结果, 动态列表)。
        """
        raw = _fields(landing, ("action", "fields", "card_id", "progress", "attachments", "source_text"))
        action = _choice(raw.get("action"), LANDING_ACTIONS, "落地方式")
        overrides = raw.get("fields")
        if overrides is not None and not isinstance(overrides, dict):
            raise InvalidInput("fields 必须是对象")
        with IMPORT_CANDIDATE_LOCK, STATE_LOCK:
            rows = self._db.load_candidates()
            target = rows.get(candidate_id) if isinstance(rows.get(candidate_id), dict) else None
            _expect("candidate", candidate_id, expected_revision, target, _candidate_view)
            if target.get("state", "pending") != "pending":
                raise InvalidInput("候选卡已处理")
            doc = self._db.load_projects_doc()
            categories = get_categories(doc)
            category_ids = [category["id"] for category in categories]
            defaults = landing_defaults(target, action, category_ids)
            attachments = list(dict.fromkeys(
                _text_list(raw["attachments"], "附件") if "attachments" in raw else
                [path for path in target.get("attachments") or [] if isinstance(path, str)]))
            # 他人提出的要求原文（ADR 0042）：默认用候选自带的，用户确认前可以改；没改的就是归档原行。
            source_text = (_text(raw["source_text"], "原文") if "source_text" in raw
                           else str(target.get("source_text") or ""))
            now = self._now()
            actor = Actor(kind="candidate", candidate_id=candidate_id, source="inbox",
                          name=_text(target.get("summary"), "摘要", limit=_SHORT_LIMIT))
            origin = {"candidate_id": candidate_id, "candidate_source": str(target.get("source") or ""),
                      "evidence": str(target.get("evidence") or "")[:2000]}
            projects = schedules = None
            entries: List[Dict[str, Any]] = []
            if action == "append":
                card_id = _text(raw.get("card_id"), "目标行动卡", limit=_SHORT_LIMIT)
                card = self._find_card(doc, card_id) if card_id else None
                if card is None:
                    raise InvalidInput("请选择要追加到的行动卡")
                if card.get("status") in {"done", "archived"}:
                    raise InvalidInput("目标行动卡已结束，不能追加进展")
                progress = _text(raw.get("progress", defaults["progress"]), "进展")
                if not progress:
                    raise InvalidInput("请填写要追加的进展")
                progress = progress_with_source(progress, source_text)
                before_view = _card_view(card)
                card.setdefault("completed", []).append(f"{self.clock():%m-%d %H:%M} {progress}")
                known = card.setdefault("attachments", [])
                known.extend(path for path in attachments if path not in known)
                card.update(revision=_revision(card) + 1, updated_at=now)
                doc["updated_at"] = now
                projects = doc
                result = {"kind": "append", "id": card_id, "card_id": card_id}
                entries.append(self._entry(entity="card", record_id=card_id, card_id=card_id, action="updated",
                                           before=before_view, after=_card_view(card), actor=actor, extra=origin))
            else:
                schedules = self._db.load_schedules()
                entry_fields = {**defaults, **(overrides or {})}
                entry_fields["notes"] = background_with_source(str(entry_fields.get("notes") or ""), source_text)
                created = self._new_entry(entry_fields, categories, now)
                if attachments:
                    created["attachments"] = list(attachments)
                schedules.append(created)
                card_id = created.get("card_id") or None
                result = {"kind": "entry", "id": created["id"], "card_id": card_id or ""}
                entries.append(self._entry(entity="calendar_entry", record_id=created["id"], card_id=card_id,
                                           action="created", before=None, after=_entry_view(created),
                                           actor=actor, extra=origin))
            before_candidate = _candidate_view(target)
            target.update(state="applied", result=result, revision=_revision(target) + 1)
            target.setdefault("history", []).append({"action": action, "id": result["id"], "at": now})
            entries.append(self._entry(entity="candidate", record_id=candidate_id, card_id=card_id or None,
                                       action="confirmed", before=before_candidate, after=_candidate_view(target),
                                       actor=actor, extra={"landing": action}))
            self._apply(projects, schedules, rows, (), lambda changes: entries, assign_revisions=False)
        return _candidate_view(target), result, entries

    # ------------------------------------------------------------ 待核验（助手回写，ADR 0024）
    #
    # 助手报告的进度、完成、卡点不直接改卡：先成为一条待核验记录（带卡片、助手、来源会话、拟变更内容），
    # 用户在收件箱确认才应用到卡片，或退回并写明原因（助手能读到）。

    def list_verifications(self, *, state: Optional[str] = None, card_id: Optional[str] = None,
                           dispatch_id: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = [_verification_view(row) for row in self._db.load_verifications().values() if row.get("id")]
        return [row for row in rows if (state is None or row["state"] == state)
                and (card_id is None or row["card_id"] == card_id)
                and (dispatch_id is None or row["dispatch_id"] == dispatch_id)]

    def get_verification(self, verification_id: str) -> Dict[str, Any]:
        found = self._db.load_verifications().get(verification_id)
        if found is None:
            raise NotFound("待核验条目不存在")
        return _verification_view(found)

    def create_verification(self, card_id: str, changes: Any, actor: Actor, *, session_id: str = ""):
        """助手提交一条待核验：不改卡，只登记；先在卡片副本上试算，步骤不存在等问题当场报给助手。"""
        if actor.kind != "assistant":
            raise InvalidInput("只有助手可以提交待核验")
        try:
            clean = card_verification.clean_changes(changes)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        session_id = _text(session_id, "来源会话", limit=_SHORT_LIMIT)
        with STATE_LOCK:
            card = self._db.load_card(card_id)
            if card is None:
                raise NotFound("行动卡不存在")
            self._trial_apply(card, clean, actor.name)
            texts = {node["id"]: node.get("text", "") for node in read_card_graph(card)["nodes"]}
            for step in clean.get("steps", []):  # 收件箱里按步骤内容显示，而不是 id
                step["text"] = texts.get(step["id"], "")
            verifications = self._db.load_verifications()
            verification_id = uuid.uuid4().hex
            record = {"id": verification_id, "card_id": card_id, "state": "pending", "revision": 1,
                      "agent": actor.name, "dispatch_id": actor.dispatch_id, "session_id": session_id,
                      "summary": card_verification.summarize(clean), "changes": clean,
                      "created_at": self._now(), "handled_at": "", "return_reason": ""}
            verifications[verification_id] = record
            entry = self._entry(entity="verification", record_id=verification_id, card_id=card_id,
                                action="proposed", before=None, after=_verification_view(record), actor=actor,
                                extra={"session_id": session_id, "summary": record["summary"]})
            self._apply(None, None, None, (), lambda changes: [entry], assign_revisions=False,
                        verifications=verifications)
        return _verification_view(record), entry

    def _trial_apply(self, card: Dict[str, Any], changes: Dict[str, Any], agent: str) -> Dict[str, Any]:
        """在卡片副本上应用变更，返回应用后的副本；失败抛 InvalidInput。"""
        if card.get("status") == "archived":
            raise InvalidInput("行动卡已归档或停用，不能再提交或确认进展")
        trial = copy.deepcopy(card)
        try:
            card_verification.apply_changes(trial, changes, agent=agent or "助手",
                                            stamp=f"{self.clock():%m-%d %H:%M}")
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        return trial

    def confirm_verification(self, verification_id: str, expected_revision: Any):
        """确认待核验：把助手提议的变更应用到卡片，是一个原子事务。

        一个事务里完成：改卡（进展、状态、步骤、附件）、条目标为已确认、卡片动态（写入者是提出的助手，
        记着由用户确认、来源会话）和 store_change 事件。卡片或步骤已不允许时整体不变，条目仍待处理。
        返回 (条目, 卡片视图, 动态)。
        """
        with STATE_LOCK:
            verifications = self._db.load_verifications()
            target = verifications.get(verification_id) if isinstance(verifications.get(verification_id), dict) else None
            _expect("verification", verification_id, expected_revision, target, _verification_view)
            if target.get("state") != "pending":
                raise InvalidInput("待核验条目已处理")
            doc = self._db.load_projects_doc()
            card = self._find_card(doc, str(target.get("card_id") or ""))
            if card is None:
                raise NotFound("行动卡已不存在，请退回该条目")
            before_view = _card_view(card)
            agent = str(target.get("agent") or "助手")
            applied = self._trial_apply(card, target["changes"], agent)
            now = self._now()
            card.clear()
            card.update(applied)
            card.update(revision=_revision(card) + 1, updated_at=now)
            doc["updated_at"] = now
            target.update(state="confirmed", handled_at=now, revision=_revision(target) + 1)
            actor = Actor(kind="assistant", name=agent, dispatch_id=str(target.get("dispatch_id") or ""),
                          source="inbox")
            entry = self._entry(entity="card", record_id=card["id"], card_id=card["id"], action="updated",
                                before=before_view, after=_card_view(card), actor=actor,
                                extra={"verification_id": verification_id, "confirmed_by": "user",
                                       "session_id": str(target.get("session_id") or ""),
                                       "summary": str(target.get("summary") or "")})
            self._apply(doc, None, None, (), lambda changes: [entry], assign_revisions=False,
                        verifications=verifications)
            view = _verification_view(target)
        return view, _card_view(card), [entry]

    def return_verification(self, verification_id: str, expected_revision: Any, reason: Any = ""):
        """退回待核验：不改卡，原因记下来给助手看，并进卡片动态。"""
        reason = _text(reason, "退回原因", limit=_SHORT_LIMIT * 4)
        with STATE_LOCK:
            verifications = self._db.load_verifications()
            target = verifications.get(verification_id) if isinstance(verifications.get(verification_id), dict) else None
            _expect("verification", verification_id, expected_revision, target, _verification_view)
            if target.get("state") != "pending":
                raise InvalidInput("待核验条目已处理")
            before = _verification_view(target)
            target.update(state="returned", handled_at=self._now(), return_reason=reason,
                          revision=_revision(target) + 1)
            after = _verification_view(target)
            card_id = str(target.get("card_id") or "") or None
            entry = self._entry(entity="verification", record_id=verification_id, card_id=card_id,
                                action="returned", before=before, after=after,
                                actor=Actor(source="inbox"),
                                extra={"reason": reason, "agent": after["agent"], "session_id": after["session_id"],
                                       "summary": after["summary"]})
            self._apply(None, None, None, (), lambda changes: [entry], assign_revisions=False,
                        verifications=verifications)
        return after, entry

    # ------------------------------------------------------------ 助手提议（ADR 0027）
    #
    # 内置助手调用写工具时不执行，只登记一条提议：写了什么、为什么、对哪张卡。用户在面板里应用、
    # 修改后应用或不要；关闭面板时仍未答复的提议转入收件箱（where 从 palette 变 inbox）。
    # 应用是 pending -> applying -> applied 的先占后做，双击只会执行一次。

    def create_proposal(self, tool: str, arguments: Dict[str, Any], *, summary: str, reason: str = "",
                        card_id: str = "", card_name: str = "", context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        actor = Actor(kind="assistant", name="内置助手", source="palette")
        with STATE_LOCK:
            proposals = self._db.load_proposals()
            proposal_id = uuid.uuid4().hex
            record = {"id": proposal_id, "state": "pending", "where": "palette", "revision": 1, "tool": tool,
                      "arguments": copy.deepcopy(arguments), "summary": summary, "reason": reason,
                      "card_id": card_id, "card_name": card_name, "context": copy.deepcopy(context or {}),
                      "error": "", "created_at": self._now(), "handled_at": ""}
            proposals[proposal_id] = record
            entry = self._entry(entity="proposal", record_id=proposal_id, card_id=card_id or None, action="proposed",
                                before=None, after=None, actor=actor, extra={"tool": tool, "summary": summary})
            self._apply(None, None, None, (), lambda changes: [entry], assign_revisions=False, proposals=proposals)
        return _proposal_view(record)

    def list_proposals(self, *, state: Optional[str] = None, where: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = [_proposal_view(row) for row in self._db.load_proposals().values() if row.get("id")]
        rows = [row for row in rows if (state is None or row["state"] == state) and (where is None or row["where"] == where)]
        return sorted(rows, key=lambda row: row["created_at"])

    def get_proposal(self, proposal_id: str) -> Dict[str, Any]:
        found = self._db.load_proposals().get(proposal_id)
        if found is None:
            raise NotFound("提议不存在")
        return _proposal_view(found)

    def defer_proposals(self, proposal_ids: Optional[List[str]] = None) -> int:
        """面板关闭：仍在面板里、没答复的提议转入收件箱。proposal_ids 为空表示全部。"""
        with STATE_LOCK:
            proposals = self._db.load_proposals()
            moved = [row for row in proposals.values() if row.get("state") == "pending" and row.get("where") == "palette"
                     and (not proposal_ids or row.get("id") in proposal_ids)]
            for row in moved:
                row.update(where="inbox", revision=_revision(row) + 1)
            if moved:
                self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, proposals=proposals)
        return len(moved)

    def claim_proposal(self, proposal_id: str, expected_revision: Any) -> Dict[str, Any]:
        """应用前先占住：只有处于待答复且 revision 对得上的提议能被占，占后别的请求拿不到。"""
        with STATE_LOCK:
            proposals = self._db.load_proposals()
            target = proposals.get(proposal_id) if isinstance(proposals.get(proposal_id), dict) else None
            _expect("proposal", proposal_id, expected_revision, target, _proposal_view)
            if target.get("state") != "pending":
                raise InvalidInput("提议已处理")
            target.update(state="applying", revision=_revision(target) + 1)
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, proposals=proposals)
            return _proposal_view(target)

    def finish_proposal(self, proposal_id: str, *, applied: bool, error: str = "", arguments: Optional[Dict[str, Any]] = None,
                        result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """应用结束：成功记 applied 与卡片动态；失败退回 pending 并留下原因。"""
        with STATE_LOCK:
            proposals = self._db.load_proposals()
            target = proposals[proposal_id]
            target["revision"] = _revision(target) + 1
            if arguments is not None:
                target["arguments"] = copy.deepcopy(arguments)
            entries: List[Dict[str, Any]] = []
            if applied:
                target.update(state="applied", error="", handled_at=self._now(), result=copy.deepcopy(result or {}))
                entries.append(self._entry(
                    entity="proposal", record_id=proposal_id, card_id=target.get("card_id") or None, action="applied",
                    before=None, after=None, actor=Actor(source="palette"),
                    extra={"tool": target.get("tool"), "summary": target.get("summary")}))
            else:
                target.update(state="pending", error=error)
            self._apply(None, None, None, (), lambda changes: entries, assign_revisions=False, proposals=proposals)
            return _proposal_view(target)

    def dismiss_proposal(self, proposal_id: str, expected_revision: Any) -> Dict[str, Any]:
        with STATE_LOCK:
            proposals = self._db.load_proposals()
            target = proposals.get(proposal_id) if isinstance(proposals.get(proposal_id), dict) else None
            _expect("proposal", proposal_id, expected_revision, target, _proposal_view)
            if target.get("state") != "pending":
                raise InvalidInput("提议已处理")
            target.update(state="dismissed", handled_at=self._now(), revision=_revision(target) + 1)
            entry = self._entry(entity="proposal", record_id=proposal_id, card_id=target.get("card_id") or None,
                                action="dismissed", before=None, after=None, actor=Actor(source="palette"),
                                extra={"tool": target.get("tool"), "summary": target.get("summary")})
            self._apply(None, None, None, (), lambda changes: [entry], assign_revisions=False, proposals=proposals)
            return _proposal_view(target)

    # ------------------------------------------------------------ 派单偏好（ADR 0036）
    # state：suggested（回顾给出、等用户在收件箱处理）/ active（用户的偏好，可停用）/ dismissed（已拒绝，
    # 只留文字用于不再提议）。使用次数在派单发出时累加，不在预览时累加。

    def list_dispatch_preferences(self, *, states: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        rows = [_preference_view(row) for row in self._db.load_dispatch_preferences().values() if row.get("id")]
        rows = [row for row in rows if states is None or row["state"] in states]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]))

    def get_dispatch_preference(self, preference_id: str) -> Dict[str, Any]:
        found = self._db.load_dispatch_preferences().get(preference_id)
        if found is None:
            raise NotFound("派单偏好不存在")
        return _preference_view(found)

    def create_dispatch_preference(self, scope: Dict[str, str], content: str, *, default_agent: str = "",
                                   evidence: str = "", state: str = "active",
                                   source: str = "user", enabled: bool = True) -> Dict[str, Any]:
        with STATE_LOCK:
            rows = self._db.load_dispatch_preferences()
            preference_id = uuid.uuid4().hex
            record = {"id": preference_id, "revision": 1, "state": state, "scope": dict(scope), "content": content,
                      "default_agent": default_agent, "evidence": evidence, "enabled": enabled, "use_count": 0,
                      "source": source, "created_at": self._now(), "handled_at": ""}
            rows[preference_id] = record
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, dispatch_preferences=rows)
        return _preference_view(record)

    def update_dispatch_preference(self, preference_id: str, expected_revision: Any, **fields: Any) -> Dict[str, Any]:
        """改范围、内容、默认交给、依据、启用，或变更状态（接受建议 = suggested -> active，拒绝 = dismissed）。"""
        with STATE_LOCK:
            rows = self._db.load_dispatch_preferences()
            target = rows.get(preference_id) if isinstance(rows.get(preference_id), dict) else None
            _expect("dispatch_preference", preference_id, expected_revision, target, _preference_view)
            for key in ("scope", "content", "default_agent", "evidence", "enabled", "state"):
                if key in fields:
                    target[key] = fields[key]
            if fields.get("state") in ("active", "dismissed"):
                target["handled_at"] = self._now()
            target["revision"] = _revision(target) + 1
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, dispatch_preferences=rows)
        return _preference_view(target)

    def delete_dispatch_preference(self, preference_id: str, expected_revision: Any) -> None:
        with STATE_LOCK:
            rows = self._db.load_dispatch_preferences()
            target = rows.get(preference_id) if isinstance(rows.get(preference_id), dict) else None
            _expect("dispatch_preference", preference_id, expected_revision, target, _preference_view)
            del rows[preference_id]
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, dispatch_preferences=rows)

    def bump_preference_use(self, preference_ids: Sequence[str]) -> None:
        wanted = set(preference_ids)
        if not wanted:
            return
        with STATE_LOCK:
            rows = self._db.load_dispatch_preferences()
            hit = [row for key, row in rows.items() if key in wanted and row.get("state") == "active"]
            for row in hit:
                row["use_count"] = int(row.get("use_count") or 0) + 1
            if hit:
                self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, dispatch_preferences=rows)

    # ------------------------------------------------------------ 学习建议（ADR 0038）
    # state：suggested（等用户在收件箱处理）/ accepted（已生效，留作不重复提议）/ dismissed（已拒绝，不再提议）。

    def list_learning_suggestions(self, *, states: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        rows = [_suggestion_view(row) for row in self._db.load_learning_suggestions().values() if row.get("id")]
        rows = [row for row in rows if states is None or row["state"] in states]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]))

    def get_learning_suggestion(self, suggestion_id: str) -> Dict[str, Any]:
        found = self._db.load_learning_suggestions().get(suggestion_id)
        if found is None:
            raise NotFound("学习建议不存在")
        return _suggestion_view(found)

    def create_learning_suggestion(self, kind: str, change: Dict[str, Any], *, reason: str, evidence: List[Dict[str, Any]],
                                   fingerprint: str) -> Dict[str, Any]:
        with STATE_LOCK:
            rows = self._db.load_learning_suggestions()
            suggestion_id = uuid.uuid4().hex
            record = {"id": suggestion_id, "revision": 1, "state": "suggested", "kind": kind, "change": copy.deepcopy(change),
                      "reason": reason, "evidence": copy.deepcopy(evidence), "fingerprint": fingerprint,
                      "created_at": self._now(), "handled_at": ""}
            rows[suggestion_id] = record
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, learning_suggestions=rows)
        return _suggestion_view(record)

    def update_learning_suggestion(self, suggestion_id: str, expected_revision: Any, *, state: str,
                                   change: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with STATE_LOCK:
            rows = self._db.load_learning_suggestions()
            target = rows.get(suggestion_id) if isinstance(rows.get(suggestion_id), dict) else None
            _expect("learning_suggestion", suggestion_id, expected_revision, target, _suggestion_view)
            if target.get("state") != "suggested":
                raise InvalidInput("这条建议已处理")
            target.update(state=state, handled_at=self._now(), revision=_revision(target) + 1)
            if change is not None:
                target["change"] = copy.deepcopy(change)
            self._apply(None, None, None, (), lambda changes: [], assign_revisions=False, learning_suggestions=rows)
        return _suggestion_view(target)

    def learning_review_state(self) -> Dict[str, Any]:
        return self._db.meta("learning_review", {"reviewed_ids": []})

    def save_learning_review_state(self, state: Dict[str, Any]) -> None:
        self._db.set_meta("learning_review", state)

    def dispatch_review_state(self) -> Dict[str, Any]:
        return self._db.meta("dispatch_review", {"reviewed_ids": [], "migrated": False})

    def save_dispatch_review_state(self, state: Dict[str, Any]) -> None:
        self._db.set_meta("dispatch_review", state)

    # ------------------------------------------------------------ 迁移期模块的文档访问
    #
    # 日程与导入模块使用按文档形状读写的接口。它读写的是同一个 SQLite 数据库：写入经 `commit_documents`，与领域方法走同
    # 一条路径（事务内写 + 递增 revision + 卡片动态 + store_change 事件）。
    #
    # 读取不加锁（数据库读总是已提交的完整状态）。`commit_documents` / `Workspace.save_*`
    # 假定调用方已持有状态锁；需要锁的读-改-写一律走 `edit()`。

    def read_projects_doc(self) -> Dict[str, Any]:
        """整份卡片文档（含 categories、看板级字段）。"""
        return self._db.load_projects_doc()

    def read_schedule_items(self) -> List[Dict[str, Any]]:
        return self._db.load_schedules()

    def read_candidate_rows(self) -> Dict[str, Dict[str, Any]]:
        return self._db.load_candidates()

    def read_categories(self) -> List[Dict[str, Any]]:
        """分类原始记录（含 icon 等）；没有自定义分类时是内置默认分类。"""
        return self._categories()

    def write_schedule_and_projects(self, items, doc, *, actor: Optional[Actor] = None) -> None:
        self.commit_documents(projects=doc, schedules=items, actor=actor)

    def save_schedule_items(self, items: List[Dict[str, Any]], *, actor: Optional[Actor] = None) -> None:
        self.commit_documents(schedules=items, actor=actor)

    def save_candidate_rows(self, rows: Dict[str, Any], *, actor: Optional[Actor] = None) -> None:
        self.commit_documents(candidates=rows, actor=actor)

    @contextmanager
    def edit(self, *, projects: bool = False, schedules: bool = False, candidates: bool = False,
             bounded: bool = False, actor: Optional[Actor] = None) -> Iterator["Workspace"]:
        """持锁读-改-写：声明要改的文档并持锁，调用方修改工作副本后用 workspace.save_* 提交。

        锁顺序固定为候选锁、再状态锁。只选 candidates 时不取状态锁，因为候选流程会在
        持有候选锁期间调用要取状态锁的其他函数。`bounded=True` 时状态锁按微信采集的截止
        时间取（超时抛 CollectionTimeout），与旧 `bounded_lock(STATE_LOCK)` 一致。
        离开块时不会自动保存。
        """
        with ExitStack() as stack:
            if candidates:
                stack.enter_context(IMPORT_CANDIDATE_LOCK)
            if projects or schedules:
                stack.enter_context(bounded_lock(STATE_LOCK) if bounded else STATE_LOCK)
            yield Workspace(self, projects, schedules, candidates, actor)

    # ------------------------------------------------------------ 导出、备份与恢复

    def export_json(self) -> Dict[str, Any]:
        """全部数据的 JSON 导出（用户的显式操作）。"""
        return store_backup.export_all(self._db, self.clock())

    def export_card_markdown(self, card_id: str) -> str:
        card = self._db.load_card(card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return store_backup.export_card_markdown(
            card, self._categories(), self._db.list_activity(card_id=card_id, limit=50))

    def list_backups(self) -> List[Dict[str, Any]]:
        return store_backup.list_backups(self.backup_root)

    def create_backup(self) -> Dict[str, Any]:
        path = store_backup.create_backup(self._db, self.backup_root, self.clock(), kind="manual")
        return {"name": path.name, "size": path.stat().st_size}

    def ensure_daily_backup(self) -> Optional[str]:
        path = store_backup.ensure_daily_backup(self._db, self.backup_root, self.clock())
        return path.name if path else None

    def start_daily_backups(self, interval: float = 3600.0):
        """经 Runtime 调度器启动每日备份检查（启动时立即检查一次）。"""
        return store_backup.start_daily_backups(workbench_runtime.every, self._db, self.backup_root,
                                                self.clock, interval)

    def restore_backup(self, name: str) -> Dict[str, Any]:
        """用某一份备份整体替换当前数据；恢复前自动留一份快照，写者在恢复期间被挡住。"""
        with IMPORT_CANDIDATE_LOCK, STATE_LOCK:
            try:
                result = store_backup.restore_backup(self._db, self.backup_root, name, self.clock())
            except StoreDataError as exc:
                raise InvalidInput(str(exc)) from exc
        self.changes.publish({"type": "resync", "scope": "store"})
        return result

    # ------------------------------------------------------------ 卡片动态

    def record_dispatch_event(self, card_id: str, dispatch_id: str, action: str, actor: Actor,
                              extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """把派单里的一次事件（助手提问、结束派单等）记入卡片动态；不改任何业务数据。"""
        with STATE_LOCK:
            if self._db.load_card(card_id) is None:
                raise NotFound("行动卡不存在")
            entry = self._entry(entity="dispatch", record_id=dispatch_id, card_id=card_id, action=action,
                                before=None, after=None, actor=actor, extra=extra)

            def entries(_changes):
                key = {"asked": "question", "answered": "answer"}.get(action)
                message = (extra or {}).get(key)
                if isinstance(message, str):
                    self._db.save_dispatch_message(entry["id"], message)
                return [entry]

            self._apply(None, None, None, (), entries, assign_revisions=False)
        return entry

    def list_dispatch_answers(self, card_id: str, dispatch_id: str) -> List[Dict[str, str]]:
        """Answer body for the waiting assistant, alongside the redacted activity entry."""
        return self._db.list_dispatch_answers(card_id, dispatch_id)

    def pending_dispatch_question(self, card_id: str, dispatch_id: str) -> str:
        return self._db.pending_dispatch_question(card_id, dispatch_id)

    def list_activity(self, *, card_id: Optional[str] = None, entity: Optional[str] = None,
                      entity_id: Optional[str] = None, dispatch_id: Optional[str] = None,
                      limit: Optional[int] = 200) -> List[Dict[str, Any]]:
        """按时间倒序返回动态；可按卡片、实体类型或记录筛选。"""
        return self._db.list_activity(card_id=card_id, entity=entity, entity_id=entity_id,
                                      dispatch_id=dispatch_id, limit=limit)

    # ------------------------------------------------------------ 内置执行器的运行与助手事件

    def save_run(self, run: Dict[str, Any]) -> None:
        run = _redacted_run(run)
        self._db.save_run(run)
        self.changes.publish({"type": "run_state", "run": run_view(run)})

    def get_run(self, run_id: str) -> Dict[str, Any]:
        run = self._db.load_run(run_id)
        if run is None:
            raise NotFound("运行不存在")
        return run

    def list_runs(self, *, card_id: Optional[str] = None, states=None, dispatch_id: Optional[str] = None,
                  limit: Optional[int] = 200) -> List[Dict[str, Any]]:
        return self._db.list_runs(card_id=card_id, states=states, dispatch_id=dispatch_id, limit=limit)

    def append_agent_event(self, run_id: str, event: Dict[str, Any]) -> Dict[str, Any]:
        at = self._now(timespec="microseconds")
        event = redact_log(event)
        seq = self._db.append_agent_event(run_id, at, event)
        stored = {**event, "seq": seq, "at": at}
        self.changes.publish({"type": "agent_event", "run_id": run_id, "event": stored})
        return stored

    def list_agent_events(self, run_id: str, *, after: int = 0, limit: Optional[int] = 1000) -> List[Dict[str, Any]]:
        return self._db.list_agent_events(run_id, after=after, limit=limit)

    def publish_run_notice(self, run: Dict[str, Any], notice: str) -> None:
        """浏览器通知的触发点：派单结束或助手提问（notice = finished / question）。"""
        self.changes.publish({"type": "run_notice", "notice": notice, "run": run_view(_redacted_run(run))})

    # ------------------------------------------------------------ 卡片上下文与附件绑定

    @staticmethod
    def _next_schedule_map(schedules: List[Dict[str, Any]], today: str) -> Dict[str, Dict[str, Any]]:
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for raw in schedules:
            card_id = str(raw.get("card_id") or "")
            if card_id and raw.get("status") != "archived":
                grouped.setdefault(card_id, []).append(_entry_view(raw))
        return {cid: chosen for cid, items in grouped.items() if (chosen := pick_next_schedule(items, today))}

    @staticmethod
    def _card_context_view(raw: Dict[str, Any], next_schedule: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        card_id = str(raw["id"])
        graph = read_card_graph(raw)
        nodes = graph.get("nodes") or []
        edges = graph.get("edges") or []
        linked = raw.get("linked_source")
        return {
            **_card_view(raw, graph),
            "created_at": str(raw.get("created_at") or ""),
            "completed": list(raw.get("completed") or []) if isinstance(raw.get("completed"), list) else [],
            "workspace_dir": str(raw.get("workspace_dir") or ""),
            "local_file_path": str(raw.get("local_file_path") or ""),
            "attachments": list(raw.get("attachments") or []) if isinstance(raw.get("attachments"), list) else [],
            **{field: copy.deepcopy(raw[field]) for field in ("owners",)
               if field in raw},
            "local_card_only": bool(raw.get("local_card_only")),
            "linked_source": copy.deepcopy(linked) if isinstance(linked, dict) else None,
            "next_schedule": next_schedule,
            "action_graph": graph,
            "steps": [_step_view(card_id, node) for node in nodes],
            "relations": [_relation_view(card_id, edge) for edge in edges],
        }

    def list_card_contexts(self) -> List[Dict[str, Any]]:
        """返回所有卡片的完整领域上下文（含步骤、附件、工作区、关联源）。"""
        today = self.clock().date().isoformat()
        next_map = self._next_schedule_map(self._db.load_schedules(), today)
        return [self._card_context_view(card, next_map.get(str(card["id"])))
                for card in self._db.load_cards() if card.get("id")]

    def get_card_context(self, card_id: str) -> Dict[str, Any]:
        """按 ID 返回单张卡片的完整领域上下文；不存在时抛出 NotFound。"""
        card = self._db.load_card(card_id)
        if card is None:
            raise NotFound("卡片不存在")
        today = self.clock().date().isoformat()
        next_map = self._next_schedule_map(self._db.load_schedules(), today)
        return self._card_context_view(card, next_map.get(str(card["id"])))

    def get_board_meta(self) -> Dict[str, Any]:
        """返回看板级元信息（更新时间）。"""
        board = self._db.board_meta()
        return {
            "updated_at": board.get("updated_at"),
        }

    def bind_card_attachments(
        self,
        card_id: str,
        paths: List[str],
        *,
        actor: Actor,
        workspace_dir: str = "",
        dedupe_keys: Optional[Dict[str, str]] = None,
        extra_steps: Optional[List[Any]] = None,
    ) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """将附件路径绑定到指定卡片，并在工作区为空时补充建议工作区目录。"""
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            card = self._find_card(doc, card_id)
            if card is None:
                raise NotFound("卡片不存在")
            before = _card_view(card)
            before_atts = list(card.get("attachments") or []) if isinstance(card.get("attachments"), list) else []
            atts = card.setdefault("attachments", [])
            changed = False
            for raw_path in paths:
                lp = str(raw_path or "").strip()
                if not lp:
                    continue
                alt = (dedupe_keys or {}).get(lp)
                if lp not in atts and (not alt or alt not in atts):
                    atts.append(lp)
                    changed = True
            applied_workspace = ""
            if workspace_dir and not str(card.get("workspace_dir") or "").strip():
                card["workspace_dir"] = workspace_dir
                if not str(card.get("local_file_path") or "").strip():
                    card["local_file_path"] = workspace_dir
                applied_workspace = workspace_dir
                changed = True
            if not changed:
                if extra_steps:
                    _write_state_steps(list(extra_steps))
                return False, None, ""
            now = self._now()
            card.update(revision=_revision(card) + 1, updated_at=now)
            doc["updated_at"] = now
            after = _card_view(card)
            entry = self._commit(
                projects=doc,
                ledger_steps=extra_steps or (),
                entity="card",
                record_id=card_id,
                card_id=card_id,
                action="updated",
                before=before,
                after=after,
                actor=actor,
                extra={"attachments_bound": [p for p in atts if p not in before_atts]},
            )
        return True, entry, applied_workspace

    def unbind_card_attachments(
        self,
        removals: Dict[str, List[str]],
        *,
        actor: Actor,
        norm_fn: Optional[Callable[[Any], str]] = None,
    ) -> List[str]:
        """从多张卡片批量解绑指定路径的附件，返回实际发生变更的卡片 ID 列表。"""
        normalize = norm_fn or (lambda p: str(p or "").strip().lower())
        with STATE_LOCK:
            doc = self._db.load_projects_doc()
            changed_cards: List[str] = []
            now = self._now()
            for pid, raw_paths in removals.items():
                card = self._find_card(doc, pid)
                if card is None or not isinstance(card.get("attachments"), list):
                    continue
                target_set = {normalize(p) for p in raw_paths}
                kept = [a for a in card["attachments"] if normalize(a) not in target_set]
                if len(kept) != len(card["attachments"]):
                    card["attachments"] = kept
                    card.update(revision=_revision(card) + 1, updated_at=now)
                    changed_cards.append(pid)
            if not changed_cards:
                return []
            doc["updated_at"] = now
            record_id = changed_cards[0] if len(changed_cards) == 1 else "batch"
            card_id = changed_cards[0] if len(changed_cards) == 1 else None
            self._commit(
                projects=doc,
                entity="card",
                record_id=record_id,
                card_id=card_id,
                action="updated",
                before=None,
                after=None,
                actor=actor,
                extra={"attachments_unbound_cards": list(changed_cards)},
            )
            return changed_cards

    # ------------------------------------------------------------ 卡片工作区（旧路由兼容）

    def get_card_workspace(self, card_id: str) -> Optional[Dict[str, Any]]:
        """Read the card with its graph, dispatch metadata and source link."""
        card = self._db.load_card(card_id)
        return self.card_workspace_view(card) if card is not None else None

    @staticmethod
    def card_workspace_view(card: Dict[str, Any]) -> Dict[str, Any]:
        graph = read_card_graph(card)
        next_actions, blockers = project_graph_to_legacy_fields(graph)
        return {**card, "action_graph": graph, "next_actions": next_actions, "blockers": blockers}

    @contextmanager
    def edit_card_workspace(self, actor: Actor) -> Iterator[CardWorkspaceEdit]:
        """Keep card, graph and linked calendar edits in a single commit."""
        with STATE_LOCK:
            yield CardWorkspaceEdit(self, actor, self._db.load_projects_doc())


class CardWorkspaceEdit:
    """The records used by a board command, loaded and saved under the Store lock."""

    def __init__(self, store: Store, actor: Actor, doc: Dict[str, Any]):
        self._store = store
        self._actor = actor
        self._doc = doc
        self._previous_doc = copy.deepcopy(doc)
        self.cards = doc["projects"]
        self.categories = get_categories(doc)
        self._calendar_entries: Optional[List[Dict[str, Any]]] = None
        self._previous_entries: List[Dict[str, Any]] = []

    def find_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        return self._store._find_card(self._doc, card_id)

    def calendar_entries(self) -> List[Dict[str, Any]]:
        if self._calendar_entries is None:
            self._calendar_entries = self._store._db.load_schedules()
            self._previous_entries = copy.deepcopy(self._calendar_entries)
        return self._calendar_entries

    def insert_card(self, card: Dict[str, Any]) -> None:
        self.cards.insert(0, card)

    def remove_card(self, card_id: str) -> None:
        self.cards[:] = [card for card in self.cards if card.get("id") != card_id]
        for entry in self.calendar_entries():
            if entry.get("card_id") == card_id:
                entry["card_id"] = ""
                entry["card_deleted"] = True

    def commit(self, card_id: str, *, deleted: bool = False) -> str:
        now = self._store._now()
        self._doc.update(updated_at=now, categories=self.categories)
        before = self._store._find_card(self._previous_doc, card_id)
        after = self.find_card(card_id)
        card_changes = self._revise_cards(card_id, now)
        schedules = None
        if self._calendar_entries is not None and self._calendar_entries != self._previous_entries:
            entry_changes = self._revise_records(self._previous_entries, self._calendar_entries, now)
            schedules = self._calendar_entries
        else:
            entry_changes = {}
        self._store._commit(
            projects=self._doc, schedules=schedules, entity="card", card_id=card_id, record_id=card_id,
            action="deleted" if deleted else ("created" if before is None else "updated"),
            before=before, after=after, actor=self._actor,
            extra={"related_changes": {"cards": card_changes, "calendar_entries": entry_changes}},
        )
        return now

    def _revise_cards(self, primary_id: str, now: str) -> Dict[str, Any]:
        previous = {card["id"]: card for card in self._previous_doc["projects"]
                    if isinstance(card, dict) and card.get("id")}
        related = {}
        for card in self.cards:
            if not isinstance(card, dict) or not card.get("id"):
                continue
            card_id = card["id"]
            before = previous.get(card_id)
            if card_id != primary_id and before == card:
                continue
            graph = card.get("action_graph")
            if isinstance(graph, dict) and graph != (before or {}).get("action_graph"):
                old_graph = read_card_graph(before or {}, allow_empty_graph=True)
                self._revise_records(old_graph["nodes"], graph["nodes"])
                self._revise_records(old_graph["edges"], graph["edges"])
            card.update(revision=_revision(before) + 1, updated_at=now)
            if card_id != primary_id:
                related[card_id] = _changes(before, card)
        return related

    @staticmethod
    def _revise_records(previous: List[Dict[str, Any]], records: List[Dict[str, Any]],
                        now: Optional[str] = None) -> Dict[str, Any]:
        old_by_id = {record["id"]: record for record in previous if record.get("id")}
        changes = {}
        for record in records:
            if not (record_id := record.get("id")):
                continue
            before = old_by_id.get(record_id)
            changed = _changes(before, record)
            revision = _revision(before)
            if changed or before is None:
                revision += 1
            if revision:
                record["revision"] = revision
            else:
                record.pop("revision", None)
            if changed:
                changes[record_id] = changed
                if now is not None:
                    record["updated_at"] = now
        return changes


class Workspace:
    """`Store.edit()` 给出的工作副本（迁移期，见 Store 的“迁移期模块的文档访问”一节）。

    三份文档在第一次访问时才读取，所以没碰到的文档不会被读出来。`save_*` 把当前内存状态与
    库里现状比较后一并提交：变化的记录递增 revision、各记一条卡片动态并发出 store_change。
    """

    def __init__(self, store: Store, projects: bool, schedules: bool, candidates: bool,
                 actor: Optional[Actor] = None) -> None:
        self.store = store
        self.actor = actor
        self._allowed = {"projects": projects, "schedules": schedules, "candidates": candidates}
        self._docs: Dict[str, Any] = {}

    def _get(self, name: str, read: Callable[[], Any]):
        if not self._allowed[name]:
            raise RuntimeError(f"edit() 没有声明 {name}")
        if name not in self._docs:
            self._docs[name] = read()
        return self._docs[name]

    @property
    def projects(self) -> Dict[str, Any]:
        return self._get("projects", self.store.read_projects_doc)

    @property
    def schedules(self) -> List[Dict[str, Any]]:
        return self._get("schedules", self.store.read_schedule_items)

    @schedules.setter
    def schedules(self, items: List[Dict[str, Any]]) -> None:
        self.schedules  # 先声明检查
        self._docs["schedules"] = items

    @property
    def candidates(self) -> Dict[str, Dict[str, Any]]:
        return self._get("candidates", self.store.read_candidate_rows)

    def _save(self, *, projects: bool = False, schedules: bool = False, candidates: bool = False,
              ledger_steps=()) -> None:
        self.store.commit_documents(
            projects=self.projects if projects else None, schedules=self.schedules if schedules else None,
            candidates=self.candidates if candidates else None, ledger_steps=ledger_steps, actor=self.actor)

    def save_schedules(self) -> None:
        self._save(schedules=True)

    def save_candidates(self) -> None:
        self._save(candidates=True)

    def save_projects(self, *extra_steps) -> None:
        """写卡片；`extra_steps`（账本类文件步骤）与卡片写入同一次提交。"""
        self._save(projects=True, ledger_steps=extra_steps)

    def save_schedules_and_projects(self) -> None:
        self._save(projects=True, schedules=True)

    def save_schedules_with(self, *extra_steps) -> None:
        """日程与账本类文件（例如日程请求账本）一并提交。"""
        self._save(schedules=True, ledger_steps=extra_steps)
