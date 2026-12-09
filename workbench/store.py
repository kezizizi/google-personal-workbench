"""统一数据模块（Store）：行动卡、步骤、步骤关系、分类、日程、候选卡的领域读写。

扩展-收缩重构的"扩展"一步（ADR 0020）：接口按领域记录设计，调用方只看到领域字段、
`id` 与 `revision`，看不到底层 JSON 文档的形状；#39 把底层换成 SQLite 时保持同一接口。

约定：
- 每条记录带 `revision`（整数，新建为 1，旧数据缺省视为 0）。更新与删除必须带
  `expected_revision`，不符时抛出 `RevisionConflict`，其中携带当前记录。
- 每次写入在同一把状态锁内同时写数据与追加一条卡片动态（谁、来源、改了什么）；动态
  写失败时回滚数据写入。写入成功后经 `ChangeFeed` 发布 `store_change` 事件，实时推送
  通道（/api/events/stream 与 /ws/events）把它转给前端。
- 底层暂时仍是 `01_state/` 下的现有 JSON 文件，与旧的直接读写方式共用同一把锁
  （`STATE_LOCK`；候选卡先取 `IMPORT_CANDIDATE_LOCK`），因此两种写法可以并存。旧写法
  不递增 revision，这是分批迁移期间的已知限制。
"""

from __future__ import annotations

import copy
import json
import queue
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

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
from config import PROJECTS_JSON, PROJECTS_MD, STATE_LOCK, effective_time_zone, named_time_zone, workbench_now
from import_sources import IMPORT_CANDIDATE_FIELDS, IMPORT_CANDIDATE_LOCK, load_import_source_progress
from local_schedules import LOCAL_SCHEDULES_JSON, _write_state_steps, normalize_local_schedule
from storage import (
    atomic_write_json,
    atomic_write_text,
    get_categories,
    load_json,
    read_state_text,
    record_project_deletion,
    render_projects_markdown,
)

ENTITIES = ("card", "step", "relation", "category", "calendar_entry", "candidate")
ACTOR_KINDS = ("user", "assistant", "candidate", "system")
CARD_STATUSES = ("pending", "in_progress", "blocked", "needs_verification", "done", "archived", "deprecated")
ENTRY_KINDS = {"event": "event", "todo": "task"}
ENTRY_STATUSES = ("open", "done", "archived")
CANDIDATE_STATES = ("pending", "ignored", "applied", "historical")
_TEXT_LIMIT = 20000
_SHORT_LIMIT = 200
_DEFAULT_STORE_LOCK = threading.Lock()
_default_store = None


def _store_paths(state_dir: Optional[Path]) -> Tuple[Path, Path, Path]:
    if state_dir is None:
        return PROJECTS_JSON, PROJECTS_MD, LOCAL_SCHEDULES_JSON
    state_dir = Path(state_dir)
    return state_dir / "ACTIVE_PROJECTS.json", state_dir / "ACTIVE_PROJECTS.md", state_dir / "local_schedules.json"


def default_store() -> Store:
    """Share the configured Store between HTTP and in-process card commands."""
    global _default_store
    with _DEFAULT_STORE_LOCK:
        if _default_store is None or (
            _default_store.projects_path, _default_store.projects_md, _default_store.schedules_path
        ) != _store_paths(None):
            _default_store = Store()
        return _default_store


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
             "goal": "goal", "completion_criteria": "completion_criteria", "progress": "completed",
             "due_at": "deadline_at"}


def _card_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    view = {"id": raw["id"]}
    for field, key in _CARD_MAP.items():
        value = raw.get(key)
        view[field] = (list(value) if isinstance(value, list) else []) if field == "progress" else str(value or "")
    return {**view, **card_step_fields(raw), "revision": _revision(raw),
            "updated_at": str(raw.get("updated_at") or "")}


def _load_card_document(path: Path, *, require_file: bool = False) -> Dict[str, Any]:
    """Load the card document under STATE_LOCK and persist legacy graphs once."""
    doc = load_json(path) if require_file or path.is_file() else {"version": "2.0"}
    if not isinstance(doc, dict):
        raise OSError("Invalid projects file")
    if not isinstance(doc.get("projects"), list):
        doc["projects"] = []
    migrated = False
    for card in doc["projects"]:
        if isinstance(card, dict) and ("next_actions" in card or "blockers" in card):
            store_card_graph(card, read_card_graph(card))
            migrated = True
    if migrated:
        atomic_write_json(path, doc)
    return doc


def _step_view(card_id: str, node: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": node["id"], "card_id": card_id, "text": node["text"], "owner": node["owner"],
            "status": node["status"], "blocker": node.get("blocker", ""),
            "assignees": list(node.get("agents") or []),
            "layout": {"x": node["x"], "y": node["y"], "width": node["w"]},
            "revision": _revision(node), "updated_at": str(node.get("updated_at") or "")}


def _relation_view(card_id: str, edge: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": edge["id"], "card_id": card_id, "from": edge["from"], "to": edge["to"],
            "style": edge["style"], "label": edge.get("label", ""), "revision": _revision(edge)}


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
            "completed_occurrence_dates": list(raw.get("completed_occurrence_dates") or [])}


def _entry_anchor(entry):
    return entry["due_at"] if entry["kind"] == "todo" else entry["start_at"]


def _recurrence_zone(entry, display_zone):
    name = entry.get("recurrence_zone")
    if type(name) is int:
        return timezone(timedelta(seconds=name))
    return named_time_zone(name) if name else display_zone


def _candidate_view(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], **{key: str(raw.get(key) or "") for key in IMPORT_CANDIDATE_FIELDS},
            "state": str(raw.get("state") or "pending"), "source": str(raw.get("source") or ""),
            "evidence": str(raw.get("evidence") or ""), "revision": _revision(raw)}


# ---------------------------------------------------------------- Store


class Store:
    """唯一的数据模块。一个数据目录一个实例。"""

    def __init__(self, state_dir: Optional[Path] = None, *, clock: Callable[[], Any] = workbench_now,
                 changes: Optional[ChangeFeed] = None, projects_path: Optional[Path] = None,
                 projects_md: Optional[Path] = None, schedules_path: Optional[Path] = None,
                 candidates_path: Optional[Path] = None) -> None:
        paths = _store_paths(state_dir)
        self.projects_path, self.projects_md, self.schedules_path = paths
        state_dir = self.projects_path.parent
        self.candidates_path = state_dir / "import_candidates.json"
        # 单文件路径覆盖只给迁移期的 workspace_store() 用：测试会把各文件分别指到临时位置。
        if projects_path:
            self.projects_path = Path(projects_path)
        if projects_md:
            self.projects_md = Path(projects_md)
        if schedules_path:
            self.schedules_path = Path(schedules_path)
        if candidates_path:
            self.candidates_path = Path(candidates_path)
        self.activity_path = state_dir / "card_activity.jsonl"
        self.clock = clock
        self.changes = changes or ChangeFeed()

    # ------------------------------------------------------------ 底层文件

    def _now(self) -> str:
        return self.clock().isoformat(timespec="seconds")

    def _load_projects(self) -> Dict[str, Any]:
        return _load_card_document(self.projects_path)

    def _load_schedules(self) -> List[Dict[str, Any]]:
        if not self.schedules_path.is_file():
            return []
        items = load_json(self.schedules_path).get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise OSError("Invalid local schedules file")
        return items

    def _load_candidates(self) -> Dict[str, Dict[str, Any]]:
        rows = load_json(self.candidates_path) if self.candidates_path.is_file() else {}
        if not isinstance(rows, dict):
            raise OSError("Invalid candidates file")
        return rows

    def _projects_step(self, doc: Dict[str, Any], previous: Dict[str, Any]):
        return ("projects", self.projects_path, lambda: atomic_write_json(self.projects_path, doc),
                lambda: atomic_write_json(self.projects_path, previous))

    def _schedules_step(self, items, previous):
        return ("schedules", self.schedules_path,
                lambda: atomic_write_json(self.schedules_path, {"version": "1.0", "items": items}),
                lambda: atomic_write_json(self.schedules_path, {"version": "1.0", "items": previous}))

    def _candidates_step(self, rows, previous):
        return ("candidates", self.candidates_path, lambda: atomic_write_json(self.candidates_path, rows),
                lambda: atomic_write_json(self.candidates_path, previous))

    def _append_activity(self, entry: Dict[str, Any]) -> None:
        self.activity_path.parent.mkdir(parents=True, exist_ok=True)
        with self.activity_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")

    def _commit(self, steps, *, entity: str, record_id: str, card_id: Optional[str], action: str,
                before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]], actor: Actor,
                export_doc: Optional[Dict[str, Any]] = None, extra: Optional[Dict[str, Any]] = None):
        """写数据、追加动态（同一把锁内，调用方持锁），成功后发布变更事件。"""
        entry = {"id": uuid.uuid4().hex, "at": self._now(), "card_id": card_id, "entity": entity,
                 "entity_id": record_id, "action": action,
                 "revision": (after or {}).get("revision"), "actor": actor.as_dict(),
                 "changes": _changes(before, after), **(extra or {})}
        export = None
        if export_doc is not None:
            markdown = render_projects_markdown(export_doc)
            export = ("markdown", self.projects_md, lambda: atomic_write_text(self.projects_md, markdown), None)
        _write_state_steps([*steps, ("activity", self.activity_path, lambda: self._append_activity(entry), None)],
                           export=export)
        self.changes.publish({"type": "store_change", "entity": entity, "id": record_id, "card_id": card_id,
                              "action": action, "revision": entry["revision"], "activity_id": entry["id"],
                              "at": entry["at"]})
        return entry

    @staticmethod
    def _find_card(doc: Dict[str, Any], card_id: str) -> Optional[Dict[str, Any]]:
        return next((card for card in doc["projects"] if isinstance(card, dict) and card.get("id") == card_id), None)

    # ------------------------------------------------------------ 卡片

    def list_cards(self) -> List[Dict[str, Any]]:
        with STATE_LOCK:
            doc = self._load_projects()
        return [_card_view(card) for card in doc["projects"] if isinstance(card, dict) and card.get("id")]

    def get_card(self, card_id: str) -> Dict[str, Any]:
        with STATE_LOCK:
            card = self._find_card(self._load_projects(), card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return _card_view(card)

    def _clean_card_fields(self, raw: Any, categories: List[Dict[str, Any]]) -> Dict[str, Any]:
        fields = _fields(raw, _CARD_MAP)
        clean: Dict[str, Any] = {}
        for field, value in fields.items():
            if field == "progress":
                clean[field] = _text_list(value, "进展")
            elif field == "status":
                clean[field] = _choice(value, CARD_STATUSES, "状态")
            elif field == "category":
                clean[field] = _choice(value, {cat.get("id") for cat in categories}, "分类")
            elif field == "name":
                clean[field] = _text(value, "名称", limit=_SHORT_LIMIT)
                if not clean[field]:
                    raise InvalidInput("卡片名称不能为空")
            else:
                clean[field] = _text(value, field)
        return clean

    def create_card(self, fields: Any, actor: Actor) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            categories = get_categories(doc)
            clean = self._clean_card_fields(fields, categories)
            if not clean.get("name"):
                raise InvalidInput("卡片名称不能为空")
            now = self._now()
            card = {"id": f"CARD-{uuid.uuid4().hex[:10]}", "category": categories[0]["id"], "status": "in_progress",
                    "background": "", "goal": "", "completed": [],
                    "created_at": now}
            card.update({_CARD_MAP[field]: value for field, value in clean.items()})
            store_card_graph(card, normalize_action_graph({"nodes": [], "edges": [], "updated_at": now},
                                                          allow_empty_graph=True))
            card.update(revision=1, updated_at=now)
            doc["categories"] = categories
            doc["projects"].append(card)
            doc["updated_at"] = now
            after = _card_view(card)
            entry = self._commit([self._projects_step(doc, previous)], entity="card", record_id=card["id"],
                                 card_id=card["id"], action="created", before=None, after=after, actor=actor,
                                 export_doc=doc)
        return after, entry

    def update_card(self, card_id: str, fields: Any, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card = self._find_card(doc, card_id)
            _expect("card", card_id, expected_revision, card, _card_view)
            clean = self._clean_card_fields(fields, get_categories(doc))
            before = _card_view(card)
            now = self._now()
            card.update({_CARD_MAP[field]: value for field, value in clean.items()})
            card.update(revision=_revision(card) + 1, updated_at=now)
            doc["updated_at"] = now
            after = _card_view(card)
            entry = self._commit([self._projects_step(doc, previous)], entity="card", record_id=card_id,
                                 card_id=card_id, action="updated", before=before, after=after, actor=actor,
                                 export_doc=doc)
        return after, entry

    def delete_card(self, card_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card = self._find_card(doc, card_id)
            _expect("card", card_id, expected_revision, card, _card_view)
            before = _card_view(card)
            doc["projects"] = [item for item in doc["projects"] if item is not card]
            record_project_deletion(doc, card_id)
            now = self._now()
            doc["updated_at"] = now
            items = self._load_schedules()
            previous_items = copy.deepcopy(items)
            unlinked = False
            for item in items:
                if item.get("card_id") == card_id:
                    item["card_id"] = ""
                    item["card_deleted"] = True
                    item.update(revision=_revision(item) + 1, updated_at=now)
                    unlinked = True
            steps = [self._projects_step(doc, previous)]
            if unlinked:
                steps.append(self._schedules_step(items, previous_items))
            entry = self._commit(steps, entity="card", record_id=card_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 export_doc=doc)
        return None, entry

    # ------------------------------------------------------------ 步骤与步骤关系

    def _card_graph(self, doc: Dict[str, Any], card_id: str):
        card = self._find_card(doc, card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return card, read_card_graph(card, allow_empty_graph=True)

    def list_steps(self, card_id: str) -> List[Dict[str, Any]]:
        with STATE_LOCK:
            _, graph = self._card_graph(self._load_projects(), card_id)
        return [_step_view(card_id, node) for node in graph["nodes"]]

    def get_step(self, card_id: str, step_id: str) -> Dict[str, Any]:
        step = next((item for item in self.list_steps(card_id) if item["id"] == step_id), None)
        if step is None:
            raise NotFound("步骤不存在")
        return step

    def list_relations(self, card_id: str) -> List[Dict[str, Any]]:
        with STATE_LOCK:
            _, graph = self._card_graph(self._load_projects(), card_id)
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
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card, graph = self._card_graph(doc, card_id)
            now = self._now()
            step_id = f"s_{uuid.uuid4().hex[:8]}"
            count = len(graph["nodes"])
            node = {"id": step_id, "x": 28 + (count % 3) * 256, "y": 28 + (count // 3) * 128,
                    **clean, "revision": 1, "updated_at": now}
            graph = self._save_graph(card, {**graph, "nodes": [*graph["nodes"], node]}, now)
            after = _step_view(card_id, next(item for item in graph["nodes"] if item["id"] == step_id))
            entry = self._commit([self._projects_step(doc, previous)], entity="step", record_id=step_id,
                                 card_id=card_id, action="created", before=None, after=after, actor=actor,
                                 export_doc=doc)
        return after, entry

    def update_step(self, card_id: str, step_id: str, fields: Any, expected_revision: Any, actor: Actor):
        clean = self._clean_step_fields(fields)
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card, graph = self._card_graph(doc, card_id)
            node = next((item for item in graph["nodes"] if item["id"] == step_id), None)
            _expect("step", step_id, expected_revision, node, lambda raw: _step_view(card_id, raw))
            before = _step_view(card_id, node)
            now = self._now()
            node.update(clean, revision=_revision(node) + 1, updated_at=now)
            graph = self._save_graph(card, graph, now)
            after = _step_view(card_id, next(item for item in graph["nodes"] if item["id"] == step_id))
            entry = self._commit([self._projects_step(doc, previous)], entity="step", record_id=step_id,
                                 card_id=card_id, action="updated", before=before, after=after, actor=actor,
                                 export_doc=doc)
        return after, entry

    def delete_step(self, card_id: str, step_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card, graph = self._card_graph(doc, card_id)
            node = next((item for item in graph["nodes"] if item["id"] == step_id), None)
            _expect("step", step_id, expected_revision, node, lambda raw: _step_view(card_id, raw))
            before = _step_view(card_id, node)
            removed = [edge["id"] for edge in graph["edges"] if step_id in (edge["from"], edge["to"])]
            graph = {**graph, "nodes": [item for item in graph["nodes"] if item["id"] != step_id],
                     "edges": [edge for edge in graph["edges"] if edge["id"] not in removed]}
            self._save_graph(card, graph, self._now())
            entry = self._commit([self._projects_step(doc, previous)], entity="step", record_id=step_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 export_doc=doc, extra={"removed_relations": removed})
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
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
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
            entry = self._commit([self._projects_step(doc, previous)], entity="relation", record_id=relation_id,
                                 card_id=card_id, action="created" if create else "updated", before=before,
                                 after=after, actor=actor, export_doc=doc)
        return after, entry

    def create_relation(self, card_id: str, fields: Any, actor: Actor):
        return self._write_relation(card_id, None, self._clean_relation_fields(fields), None, actor, create=True)

    def update_relation(self, card_id: str, relation_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_relation(card_id, relation_id, self._clean_relation_fields(fields),
                                    expected_revision, actor, create=False)

    def delete_relation(self, card_id: str, relation_id: str, expected_revision: Any, actor: Actor):
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
            card, graph = self._card_graph(doc, card_id)
            edge = next((item for item in graph["edges"] if item["id"] == relation_id), None)
            _expect("relation", relation_id, expected_revision, edge, lambda raw: _relation_view(card_id, raw))
            before = _relation_view(card_id, edge)
            graph = {**graph, "edges": [item for item in graph["edges"] if item["id"] != relation_id]}
            self._save_graph(card, graph, self._now())
            entry = self._commit([self._projects_step(doc, previous)], entity="relation", record_id=relation_id,
                                 card_id=card_id, action="deleted", before=before, after=None, actor=actor,
                                 export_doc=doc)
        return None, entry

    # ------------------------------------------------------------ 分类

    def list_categories(self) -> List[Dict[str, Any]]:
        with STATE_LOCK:
            doc = self._load_projects()
        return [_category_view(cat) for cat in get_categories(doc)]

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
        clean = self._clean_category_fields(fields) if op != "delete" else {}
        with STATE_LOCK:
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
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
            if op == "delete":
                if len(categories) <= 1:
                    raise InUse("至少保留一个分类")
                used = any(card.get("category") == category_id for card in doc["projects"] if isinstance(card, dict))
                used = used or any(item.get("category") == category_id for item in self._load_schedules())
                if used:
                    raise InUse("分类仍被卡片或日程使用，请先改分类")
                categories = [cat for cat in categories if cat is not target]
            doc["categories"] = categories
            doc["updated_at"] = self._now()
            after = None if op == "delete" else _category_view(target)
            entry = self._commit([self._projects_step(doc, previous)], entity="category", record_id=category_id,
                                 card_id=None, action={"create": "created", "update": "updated",
                                                       "delete": "deleted"}[op],
                                 before=before, after=after, actor=actor, export_doc=doc)
        return after, entry

    def create_category(self, fields: Any, actor: Actor):
        return self._write_category(None, fields, None, actor, op="create")

    def update_category(self, category_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_category(category_id, fields, expected_revision, actor, op="update")

    def delete_category(self, category_id: str, expected_revision: Any, actor: Actor):
        return self._write_category(category_id, None, expected_revision, actor, op="delete")

    # ------------------------------------------------------------ 日程

    def list_calendar_entries(self, *, card_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with STATE_LOCK:
            items = self._load_schedules()
        entries = [_entry_view(item) for item in items if item.get("id")]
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
        for entry in self.list_calendar_entries():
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
        found = next((item for item in self.list_calendar_entries() if item["id"] == entry_id), None)
        if found is None:
            raise NotFound("日程不存在")
        return found

    @staticmethod
    def _linked_card(doc: Dict[str, Any], entry_id: str) -> Optional[str]:
        for card in doc["projects"]:
            source = card.get("linked_source") if isinstance(card, dict) else None
            if isinstance(source, dict) and source.get("local") and source.get("item_id") == entry_id:
                return card.get("id")
        return None

    def _apply_entry_fields(self, item: Dict[str, Any], raw: Any, categories, cards=None) -> None:
        fields = _fields(raw, ("kind", "title", "category", "start_at", "end_at", "due_at", "location",
                               "notes", "status", "recurrence", "occurrence_completion", "card_id"))
        if "occurrence_completion" in fields:
            if len(fields) != 1:
                raise InvalidInput("请单独更新本次完成状态")
            self._apply_occurrence_completion(item, fields["occurrence_completion"])
            return
        if "card_id" in fields:
            card_id = _text(fields["card_id"], "关联行动卡", limit=_SHORT_LIMIT)
            if card_id and (cards is None or card_id not in cards):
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

    def _write_entry(self, entry_id, fields, expected_revision, actor, *, op):
        with STATE_LOCK:
            doc = self._load_projects()
            items = self._load_schedules()
            previous = copy.deepcopy(items)
            now = self._now()
            cards = {card.get("id") for card in doc["projects"] if isinstance(card, dict) and card.get("id")}
            if op == "create":
                entry_id = f"LS-{uuid.uuid4().hex[:10]}"
                target = {"id": entry_id, "kind": "event", "created_at": now}
                self._apply_entry_fields(target, fields, get_categories(doc), cards)
                target.update(revision=1, updated_at=now)
                items.append(target)
                before = None
            else:
                target = next((item for item in items if item.get("id") == entry_id), None)
                _expect("calendar_entry", entry_id, expected_revision, target, _entry_view)
                before = _entry_view(target)
                if op == "update":
                    self._apply_entry_fields(target, fields, get_categories(doc), cards)
                    target.update(revision=_revision(target) + 1, updated_at=now)
                else:
                    items = [item for item in items if item is not target]
            after = None if op == "delete" else _entry_view(target)
            linked_card = (after or {}).get("card_id") or (before or {}).get("card_id") or self._linked_card(doc, entry_id)
            entry = self._commit([self._schedules_step(items, previous)], entity="calendar_entry",
                                 record_id=entry_id, card_id=linked_card,
                                 action={"create": "created", "update": "updated", "delete": "deleted"}[op],
                                 before=before, after=after, actor=actor)
        return after, entry

    def create_calendar_entry(self, fields: Any, actor: Actor):
        return self._write_entry(None, fields, None, actor, op="create")

    def update_calendar_entry(self, entry_id: str, fields: Any, expected_revision: Any, actor: Actor):
        return self._write_entry(entry_id, fields, expected_revision, actor, op="update")

    def delete_calendar_entry(self, entry_id: str, expected_revision: Any, actor: Actor):
        return self._write_entry(entry_id, None, expected_revision, actor, op="delete")

    # ------------------------------------------------------------ 候选卡

    def list_candidates(self) -> List[Dict[str, Any]]:
        with IMPORT_CANDIDATE_LOCK:
            rows = self._load_candidates()
        return [_candidate_view(row) for row in rows.values() if isinstance(row, dict) and row.get("id")]

    def get_candidate(self, candidate_id: str) -> Dict[str, Any]:
        found = next((row for row in self.list_candidates() if row["id"] == candidate_id), None)
        if found is None:
            raise NotFound("候选卡不存在")
        return found

    @staticmethod
    def _clean_candidate_fields(raw: Any) -> Dict[str, Any]:
        fields = _fields(raw, (*IMPORT_CANDIDATE_FIELDS, "state", "evidence"))
        clean = {key: _text(value, key) for key, value in fields.items() if key != "state"}
        if "state" in fields:
            clean["state"] = _choice(fields["state"], CANDIDATE_STATES, "候选卡状态")
        if "kind" in clean and clean["kind"] not in {"", "event", "task", "card"}:
            raise InvalidInput("候选卡类型无效")
        return clean

    def _write_candidate(self, candidate_id, fields, expected_revision, actor, *, op):
        clean = self._clean_candidate_fields(fields) if op != "delete" else {}
        with IMPORT_CANDIDATE_LOCK, STATE_LOCK:
            rows = self._load_candidates()
            previous = copy.deepcopy(rows)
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
                before = _candidate_view(target)
            if op == "delete":
                del rows[candidate_id]
                after = None
            else:
                target.update(clean, revision=_revision(target) + 1)
                after = _candidate_view(target)
            card_id = (after or before).get("target_project_id") or None
            entry = self._commit([self._candidates_step(rows, previous)], entity="candidate",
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

    # ------------------------------------------------------------ 迁移期文档访问（#37，#39 换底层前）
    #
    # 日程、导入、微信落地、手动同步这批模块的逻辑依赖旧文档里 Google 同步遗留字段
    # （remote_primary、pending_push、linked_source 等），这些字段不在上面的领域视图里，
    # 而且整批代码随 ADR 0021 去 Google 一并删除，所以这里只提供一个窄的、过渡性的文档
    # 访问面：它不递增 revision，也不追加卡片动态。#39 把底层换成 SQLite 时重新实现这一
    # 节，调用方无需改动；Google 相关调用方删除后这一节随之收缩。
    #
    # 读取不加锁（文件整体原子替换，读到的总是完整文档），与旧 load_* 行为一致。
    # `write_*` / `save_*` 假定调用方已持有状态锁（可能是另一批模块的旧代码）；需要锁的
    # 读-改-写一律走 `edit()`。

    def read_projects_doc(self) -> Dict[str, Any]:
        """整份卡片文档（含 categories）。文件缺失时抛 FileNotFoundError，与旧行为一致。"""
        return load_json(self.projects_path)

    def read_schedule_items(self) -> List[Dict[str, Any]]:
        try:
            doc = load_json(self.schedules_path)
        except FileNotFoundError:
            return []
        items = doc.get("items") if isinstance(doc, dict) else None
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise OSError("Invalid local schedules file")
        return items

    def read_candidate_rows(self) -> Dict[str, Dict[str, Any]]:
        return load_json(self.candidates_path) if self.candidates_path.is_file() else {}

    def read_categories(self) -> List[Dict[str, Any]]:
        """分类原始记录（含 icon 等）；没有自定义分类时是内置默认分类。"""
        return get_categories(self.read_projects_doc())

    def projects_stamp(self) -> int:
        """卡片数据最近一次变化的戳（纳秒）。只用于“拉取前后卡片是否被改过”的比较。"""
        try:
            return self.projects_path.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def projects_write_step(self, doc: Dict[str, Any]):
        return ("projects", self.projects_path, lambda: atomic_write_json(self.projects_path, doc), None)

    def schedules_write_step(self, items: List[Dict[str, Any]], previous: List[Dict[str, Any]]):
        return self._schedules_step(items, previous)

    def candidates_write_step(self, rows: Dict[str, Any], previous: Dict[str, Any]):
        return self._candidates_step(rows, previous)

    def write_steps(self, steps, *, export_projects: Optional[Dict[str, Any]] = None) -> None:
        """按顺序提交一组写入，后面失败时补偿前面已成功的步骤（CompoundStateWriteError）。

        `steps` 可以夹带本批之外的账本文件（日程请求账本、附件索引）；`export_projects`
        给出卡片文档时，提交后顺带尽力刷新 Markdown 导出。
        """
        export = None
        if export_projects is not None:
            markdown = render_projects_markdown(export_projects)
            export = ("markdown", self.projects_md, lambda: atomic_write_text(self.projects_md, markdown), None)
        _write_state_steps(list(steps), export=export)

    def write_project_state(self, doc: Dict[str, Any]) -> None:
        self.write_steps([self.projects_write_step(doc)], export_projects=doc)

    def write_schedule_and_projects(self, items, previous_items, doc) -> None:
        self.write_steps([self.schedules_write_step(items, previous_items), self.projects_write_step(doc)],
                         export_projects=doc)

    def save_schedule_items(self, items: List[Dict[str, Any]]) -> None:
        atomic_write_json(self.schedules_path, {"version": "1.0", "items": items})

    def save_candidate_rows(self, rows: Dict[str, Any]) -> None:
        atomic_write_json(self.candidates_path, rows)

    @contextmanager
    def edit(self, *, projects: bool = False, schedules: bool = False, candidates: bool = False,
             bounded: bool = False) -> Iterator["Workspace"]:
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
            yield Workspace(self, projects, schedules, candidates)

    # ------------------------------------------------------------ 卡片动态

    def list_activity(self, *, card_id: Optional[str] = None, entity: Optional[str] = None,
                      entity_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        """按时间倒序返回动态；可按卡片、实体类型或记录筛选。"""
        with STATE_LOCK:
            text = read_state_text(self.activity_path) if self.activity_path.is_file() else ""
        entries = []
        for line in reversed(text.splitlines()):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ((card_id is None or entry.get("card_id") == card_id)
                    and (entity is None or entry.get("entity") == entity)
                    and (entity_id is None or entry.get("entity_id") == entity_id)):
                entries.append(entry)
                if len(entries) >= limit:
                    break
        return entries

    # ------------------------------------------------------------ 卡片上下文与附件绑定

    @staticmethod
    def _card_context_view(raw: Dict[str, Any]) -> Dict[str, Any]:
        card_id = str(raw["id"])
        graph = read_card_graph(raw)
        nodes = graph.get("nodes") or []
        edges = graph.get("edges") or []
        linked = raw.get("linked_source")
        return {
            **_card_view(raw),
            "created_at": str(raw.get("created_at") or ""),
            "deadline_at": str(raw.get("deadline_at") or ""),
            "completed": list(raw.get("completed") or []) if isinstance(raw.get("completed"), list) else [],
            "workspace_dir": str(raw.get("workspace_dir") or ""),
            "local_file_path": str(raw.get("local_file_path") or ""),
            "attachments": list(raw.get("attachments") or []) if isinstance(raw.get("attachments"), list) else [],
            **{field: copy.deepcopy(raw[field]) for field in ("owners", "attachment_bindings", "drive_conflicts")
               if field in raw},
            "local_card_only": bool(raw.get("local_card_only")),
            "linked_source": copy.deepcopy(linked) if isinstance(linked, dict) else None,
            "action_graph": graph,
            "steps": [_step_view(card_id, node) for node in nodes],
            "relations": [_relation_view(card_id, edge) for edge in edges],
        }

    def list_card_contexts(self) -> List[Dict[str, Any]]:
        """返回所有卡片的完整领域上下文（含步骤、附件、工作区、关联源）。"""
        with STATE_LOCK:
            doc = self._load_projects()
        return [self._card_context_view(card) for card in doc["projects"]
                if isinstance(card, dict) and card.get("id")]

    def get_card_context(self, card_id: str) -> Dict[str, Any]:
        """按 ID 返回单张卡片的完整领域上下文；不存在时抛出 NotFound。"""
        with STATE_LOCK:
            card = self._find_card(self._load_projects(), card_id)
        if card is None:
            raise NotFound("卡片不存在")
        return self._card_context_view(card)

    def get_board_meta(self) -> Dict[str, Any]:
        """返回看板级元信息（更新时间与已删除卡片记录）。"""
        with STATE_LOCK:
            doc = self._load_projects()
        return {
            "updated_at": doc.get("updated_at"),
            "deleted_projects": copy.deepcopy(doc.get("deleted_projects") or {}),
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
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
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
                [*(extra_steps or []), self._projects_step(doc, previous)],
                entity="card",
                record_id=card_id,
                card_id=card_id,
                action="updated",
                before=before,
                after=after,
                actor=actor,
                export_doc=doc,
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
            doc = self._load_projects()
            previous = copy.deepcopy(doc)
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
                [self._projects_step(doc, previous)],
                entity="card",
                record_id=record_id,
                card_id=card_id,
                action="updated",
                before=None,
                after=None,
                actor=actor,
                export_doc=doc,
                extra={"attachments_unbound_cards": list(changed_cards)},
            )
            return changed_cards

    # ------------------------------------------------------------ 卡片工作区（旧路由兼容）

    def get_card_workspace(self, card_id: str) -> Optional[Dict[str, Any]]:
        """Read the card with its graph, dispatch metadata and source link."""
        with STATE_LOCK:
            card = self._find_card(self._load_projects(), card_id)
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
            yield CardWorkspaceEdit(self, actor, self._load_projects())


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
            self._calendar_entries = self._store._load_schedules()
            self._previous_entries = copy.deepcopy(self._calendar_entries)
        return self._calendar_entries

    def source_progress(self):
        return load_import_source_progress(calendar_entries=self.calendar_entries)

    def insert_card(self, card: Dict[str, Any], *, clear_deletion: bool = False) -> None:
        if clear_deletion and isinstance(self._doc.get("deleted_projects"), dict):
            self._doc["deleted_projects"].pop(card["id"], None)
        self.cards.insert(0, card)

    def remove_card(self, card_id: str, *, remember_deletion: bool) -> None:
        self.cards[:] = [card for card in self.cards if card.get("id") != card_id]
        for entry in self.calendar_entries():
            if entry.get("card_id") == card_id:
                entry["card_id"] = ""
                entry["card_deleted"] = True
        if remember_deletion:
            record_project_deletion(self._doc, card_id, now=self._store.clock())

    def commit(self, card_id: str, *, deleted: bool = False) -> str:
        now = self._store._now()
        self._doc.update(updated_at=now, categories=self.categories)
        before = self._store._find_card(self._previous_doc, card_id)
        after = self.find_card(card_id)
        card_changes = self._revise_cards(card_id, now)
        steps = []
        if self._calendar_entries is not None and self._calendar_entries != self._previous_entries:
            entry_changes = self._revise_records(self._previous_entries, self._calendar_entries, now)
            steps.append(self._store._schedules_step(self._calendar_entries, self._previous_entries))
        else:
            entry_changes = {}
        steps.append(self._store._projects_step(self._doc, self._previous_doc))
        self._store._commit(
            steps, entity="card", card_id=card_id, record_id=card_id,
            action="deleted" if deleted else ("created" if before is None else "updated"),
            before=before, after=after, actor=self._actor, export_doc=self._doc,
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
    """`Store.edit()` 给出的工作副本（迁移期，见 Store 的“迁移期文档访问”一节）。

    三份文档在第一次访问时才读取，所以没碰到的文档缺失或损坏不会让整个流程失败，
    与旧代码按需 `load_json` 的行为一致。`save_*` 把当前内存状态写盘；日程与候选在
    读取时留了一份“落盘前”副本，用来在复合写入失败时回滚。
    """

    def __init__(self, store: Store, projects: bool, schedules: bool, candidates: bool) -> None:
        self.store = store
        self._allowed = {"projects": projects, "schedules": schedules, "candidates": candidates}
        self._docs: Dict[str, Any] = {}
        self._previous: Dict[str, Any] = {}

    def _get(self, name: str, read: Callable[[], Any], *, keep_previous: bool = False):
        if not self._allowed[name]:
            raise RuntimeError(f"edit() 没有声明 {name}")
        if name not in self._docs:
            self._docs[name] = read()
            if keep_previous:
                self._previous[name] = copy.deepcopy(self._docs[name])
        return self._docs[name]

    @property
    def projects(self) -> Dict[str, Any]:
        return self._get("projects", lambda: _load_card_document(self.store.projects_path, require_file=True))

    @property
    def schedules(self) -> List[Dict[str, Any]]:
        return self._get("schedules", self.store.read_schedule_items, keep_previous=True)

    @schedules.setter
    def schedules(self, items: List[Dict[str, Any]]) -> None:
        self.schedules  # 先读一次，留下落盘前副本
        self._docs["schedules"] = items

    @property
    def candidates(self) -> Dict[str, Dict[str, Any]]:
        return self._get("candidates", self.store.read_candidate_rows, keep_previous=True)

    @property
    def previous_schedules(self) -> List[Dict[str, Any]]:
        self.schedules
        return self._previous["schedules"]

    def save_schedules(self) -> None:
        self.store.save_schedule_items(self.schedules)

    def save_candidates(self) -> None:
        self.store.save_candidate_rows(self.candidates)

    def save_projects(self, *extra_steps) -> None:
        """写卡片并刷新 Markdown 导出；`extra_steps` 排在卡片之前一并提交。"""
        self.store.write_steps([*extra_steps, self.store.projects_write_step(self.projects)],
                               export_projects=self.projects)

    def save_schedules_and_projects(self) -> None:
        self.store.write_schedule_and_projects(self.schedules, self.previous_schedules, self.projects)

    def save_schedules_with(self, *extra_steps) -> None:
        """日程与账本类文件（例如日程请求账本）一并按顺序提交。"""
        self.store.write_steps([self.store.schedules_write_step(self.schedules, self.previous_schedules),
                                *extra_steps])
