"""Store 的 SQLite 持久层（ADR 0020，#39）。

Data Dir 里只有一个数据库文件 `workbench.db`，进程内每个文件只有一个写连接（标准库
`sqlite3`，`check_same_thread=False`，由一把可重入锁串行化；读也走这条连接，所以读到的
总是已提交的完整状态）。这一层只管存取，不含领域规则：

- 卡片、分类、日程、候选卡各一张表：`id`、`position`（保持原有顺序）、`revision`、
  `body`（整条记录的 JSON）以及几列只为查询服务的索引列；
- `meta` 表放看板级信息（版本、更新时间、已删除卡片记录等不属于任何一张卡的字段）；
- `activity` 表是卡片动态，取代旧的 `card_activity.jsonl`。

写入一律经 `transaction()`：`save_documents` 把整份文档与库里现状做差异比较，只写变化
的记录，并给内容变了却没改 revision 的记录统一递增 revision。调用方（Store）在同一个
事务里再追加动态、执行账本类文件步骤，最后一起提交或一起回滚。
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

SCHEMA_VERSION = 1
DB_NAME = "workbench.db"

_BOARD_KEYS_EXCLUDED = {"projects", "categories"}


class StoreDataError(Exception):
    """数据库或旧数据不可用；消息是给用户看的原因。"""


@dataclass
class Change:
    entity: str
    record_id: str
    before: Optional[Dict[str, Any]]
    after: Optional[Dict[str, Any]]

    @property
    def action(self) -> str:
        return "created" if self.before is None else ("deleted" if self.after is None else "updated")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def revision_of(record: Optional[Dict[str, Any]]) -> int:
    value = (record or {}).get("revision")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _day(value: Any) -> str:
    return str(value or "")[:10]


def _card_columns(record: Dict[str, Any]) -> Dict[str, Any]:
    source = record.get("linked_source")
    linked = ""
    if isinstance(source, dict) and source.get("local"):
        linked = str(source.get("item_id") or "")
    return {"status": str(record.get("status") or ""), "category": str(record.get("category") or ""),
            "linked_item": linked}


def _schedule_columns(record: Dict[str, Any]) -> Dict[str, Any]:
    start = _day(record.get("start_at") or record.get("due_at"))
    end = _day(record.get("end_at"))
    return {"kind": str(record.get("kind") or ""), "start_day": start, "end_day": max(start, end),
            "recurring": 1 if record.get("recurrence") else 0}


def _candidate_columns(record: Dict[str, Any]) -> Dict[str, Any]:
    return {"state": str(record.get("state") or "")}


# 表名 -> (实体名, 索引列定义, 由记录推出索引列的函数)
_DOC_TABLES: Dict[str, Tuple[str, Dict[str, str], Callable[[Dict[str, Any]], Dict[str, Any]]]] = {
    "cards": ("card", {"status": "TEXT", "category": "TEXT", "linked_item": "TEXT"}, _card_columns),
    "categories": ("category", {}, lambda record: {}),
    "schedules": ("calendar_entry", {"kind": "TEXT", "start_day": "TEXT", "end_day": "TEXT", "recurring": "INTEGER"},
                  _schedule_columns),
    "candidates": ("candidate", {"state": "TEXT"}, _candidate_columns),
    "verifications": ("verification", {"state": "TEXT", "card_id": "TEXT"},
                      lambda record: {"state": str(record.get("state") or ""), "card_id": str(record.get("card_id") or "")}),
    "proposals": ("proposal", {"state": "TEXT"}, lambda record: {"state": str(record.get("state") or "")}),
    "dispatch_preferences": ("dispatch_preference", {"state": "TEXT"},
                             lambda record: {"state": str(record.get("state") or "")}),
    "learning_suggestions": ("learning_suggestion", {"state": "TEXT"},
                             lambda record: {"state": str(record.get("state") or "")}),
}


def _schema_statements() -> List[str]:
    statements = ["CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"]
    for table, (_, columns, _) in _DOC_TABLES.items():
        extra = "".join(f", {name} {kind}" for name, kind in columns.items())
        statements.append(
            f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, position INTEGER NOT NULL, "
            f"revision INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL{extra})")
    statements += [
        "CREATE INDEX IF NOT EXISTS cards_linked ON cards(linked_item)",
        "CREATE INDEX IF NOT EXISTS schedules_span ON schedules(start_day, end_day)",
        "CREATE TABLE IF NOT EXISTS activity (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, "
        "at TEXT NOT NULL, card_id TEXT, entity TEXT NOT NULL, entity_id TEXT NOT NULL, body TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS activity_card ON activity(card_id, seq)",
        "CREATE INDEX IF NOT EXISTS activity_entity ON activity(entity, entity_id, seq)",
        "CREATE TABLE IF NOT EXISTS dispatch_messages (activity_id TEXT PRIMARY KEY, message TEXT NOT NULL)",
    ]
    return statements


_RUN_STATEMENTS = [
    "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, card_id TEXT NOT NULL, state TEXT NOT NULL, "
    "updated_at TEXT NOT NULL, body TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS runs_card ON runs(card_id, updated_at)",
    "CREATE TABLE IF NOT EXISTS agent_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, "
    "at TEXT NOT NULL, body TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS agent_events_run ON agent_events(run_id, seq)",
]


class Database:
    """一个数据库文件的独占连接。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.lock = threading.RLock()
        self._depth = 0
        self._conn: Optional[sqlite3.Connection] = None
        self.open()

    # ------------------------------------------------------------ 连接与事务

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=15)
            self._conn.execute("PRAGMA foreign_keys=OFF")
            self._conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.Error as exc:
            self.close()
            raise StoreDataError(f"无法打开数据库 {self.path.name}：{exc}") from exc

    def close(self) -> None:
        with self.lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise StoreDataError("数据库已关闭")
        return self._conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """单个写事务；嵌套调用并入外层事务。异常时整体回滚。"""
        with self.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self.conn
                finally:
                    self._depth -= 1
                return
            conn = self.conn
            conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self._depth = 0

    # ------------------------------------------------------------ 初始化

    def initialized(self) -> bool:
        return self._table_exists("meta")

    def _table_exists(self, table: str) -> bool:
        with self.lock:
            return self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None

    def create_schema(self) -> None:
        """在事务里建表并记录版本；已存在时什么也不做（`IF NOT EXISTS`）。"""
        with self.transaction() as conn:
            for statement in _schema_statements():
                conn.execute(statement)
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))

    def schema_version(self) -> int:
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return int(row[0]) if row else 0

    def meta(self, key: str, default: Any = None) -> Any:
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key: str, value: Any) -> None:
        with self.transaction() as conn:
            conn.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, _dumps(value)))

    # ------------------------------------------------------------ 读

    def _load_rows(self, table: str) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(f"SELECT body FROM {table} ORDER BY position").fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_cards(self) -> List[Dict[str, Any]]:
        return self._load_rows("cards")

    def load_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT body FROM cards WHERE id=?", (card_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def category_usage(self, category_id: str) -> Dict[str, int]:
        with self.lock:
            cards = self.conn.execute("SELECT count(*) FROM cards WHERE category=?", (category_id,)).fetchone()[0]
            entries = self.conn.execute("SELECT count(*) FROM schedules WHERE json_extract(body, '$.category')=?",
                                        (category_id,)).fetchone()[0]
        return {"cards": cards, "entries": entries}

    def load_categories(self) -> List[Dict[str, Any]]:
        return self._load_rows("categories")

    def load_projects_doc(self) -> Dict[str, Any]:
        with self.lock:
            doc: Dict[str, Any] = dict(self.meta("board", {"version": "2.0"}))
            doc["projects"] = self.load_cards()
            categories = self.load_categories()
        if categories:
            doc["categories"] = categories
        return doc

    def board_meta(self) -> Dict[str, Any]:
        return dict(self.meta("board", {"version": "2.0"}))

    def load_schedules(self) -> List[Dict[str, Any]]:
        return self._load_rows("schedules")

    def load_schedules_between(self, first_day: str, last_day: str) -> List[Dict[str, Any]]:
        """可能落在 [first_day, last_day]（含，YYYY-MM-DD）内的日程，按原有顺序。

        日期跨度与区间相交的普通日程，加上所有重复日程和没有日期的日程（这两类要由调用方按规则
        展开或原样保留）。这是预筛：调用方要按自己的时区再精确判断。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT body FROM schedules WHERE recurring = 1 OR start_day = '' "
                "OR (start_day <= ? AND end_day >= ?) ORDER BY position", (last_day, first_day)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_schedule(self, entry_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT body FROM schedules WHERE id=?", (entry_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def load_candidates(self) -> Dict[str, Dict[str, Any]]:
        return {str(row.get("id")): row for row in self._load_rows("candidates")}

    def load_verifications(self) -> Dict[str, Dict[str, Any]]:
        return {str(row.get("id")): row for row in self._load_rows("verifications")}

    def load_proposals(self) -> Dict[str, Dict[str, Any]]:
        return {str(row.get("id")): row for row in self._load_rows("proposals")}

    def load_learning_suggestions(self) -> Dict[str, Dict[str, Any]]:
        return {str(row.get("id")): row for row in self._load_rows("learning_suggestions")}

    def load_dispatch_preferences(self) -> Dict[str, Dict[str, Any]]:
        return {str(row.get("id")): row for row in self._load_rows("dispatch_preferences")}

    def card_exists(self, card_id: str) -> bool:
        with self.lock:
            return self.conn.execute("SELECT 1 FROM cards WHERE id=?", (card_id,)).fetchone() is not None

    def card_for_linked_item(self, item_id: str) -> Optional[str]:
        if not item_id:
            return None
        with self.lock:
            row = self.conn.execute("SELECT id FROM cards WHERE linked_item=? ORDER BY position LIMIT 1",
                                    (item_id,)).fetchone()
        return row[0] if row else None

    def counts(self) -> Dict[str, int]:
        with self.lock:
            return {table: self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in (*_DOC_TABLES, "activity")}

    def data_version(self) -> int:
        return int(self.meta("data_version", 0))

    # ------------------------------------------------------------ 写

    def save_documents(self, *, projects: Optional[Dict[str, Any]] = None,
                       schedules: Optional[List[Dict[str, Any]]] = None,
                       candidates: Optional[Dict[str, Dict[str, Any]]] = None,
                       categories: Optional[List[Dict[str, Any]]] = None,
                       verifications: Optional[Dict[str, Dict[str, Any]]] = None,
                       proposals: Optional[Dict[str, Dict[str, Any]]] = None,
                       dispatch_preferences: Optional[Dict[str, Dict[str, Any]]] = None,
                       learning_suggestions: Optional[Dict[str, Dict[str, Any]]] = None,
                       assign_revisions: bool = True) -> List[Change]:
        """把给出的文档与库里现状比较并落库，返回变化的记录。必须在 `transaction()` 内调用。

        内容变了而 revision 没变的记录统一把 revision 加一（新记录没有 revision 时记为 1），
        并把新 revision 写回调用方传入的字典（`assign_revisions=False` 时一律原样保存，
        迁移旧数据用）。`projects` 是整份卡片文档（含 categories 与
        看板级字段）；`candidates` 的键是候选卡 id。
        """
        if not self._depth:
            raise RuntimeError("save_documents 必须在事务内调用")
        changes: List[Change] = []
        if projects is not None:
            cards = [card for card in projects.get("projects") or []]
            cats = projects.get("categories")
            changes += self._save_table("cards", cards, assign_revisions)
            if isinstance(cats, list):
                changes += self._save_table("categories", [dict(cat) for cat in cats], assign_revisions)
            board = {key: value for key, value in projects.items() if key not in _BOARD_KEYS_EXCLUDED}
            if board != self.meta("board", {"version": "2.0"}):
                self.set_meta("board", board)
            if any(change.entity == "card" for change in changes):
                self.set_meta("data_version", self.data_version() + 1)
        if categories is not None:
            changes += self._save_table("categories", categories, assign_revisions)
        if schedules is not None:
            changes += self._save_table("schedules", schedules, assign_revisions)
        if candidates is not None:
            rows = []
            for key, row in candidates.items():
                if not isinstance(row, dict):
                    raise StoreDataError("候选卡记录格式不正确")
                row.setdefault("id", key)
                rows.append(row)
            changes += self._save_table("candidates", rows, assign_revisions)
        if verifications is not None:
            rows = []
            for key, row in verifications.items():
                if not isinstance(row, dict):
                    raise StoreDataError("待核验记录格式不正确")
                row.setdefault("id", key)
                rows.append(row)
            changes += self._save_table("verifications", rows, assign_revisions)
        if proposals is not None:
            rows = []
            for key, row in proposals.items():
                row.setdefault("id", key)
                rows.append(row)
            changes += self._save_table("proposals", rows, assign_revisions)
        if dispatch_preferences is not None:
            rows = []
            for key, row in dispatch_preferences.items():
                row.setdefault("id", key)
                rows.append(row)
            changes += self._save_table("dispatch_preferences", rows, assign_revisions)
        if learning_suggestions is not None:
            rows = []
            for key, row in learning_suggestions.items():
                row.setdefault("id", key)
                rows.append(row)
            changes += self._save_table("learning_suggestions", rows, assign_revisions)
        return changes

    def _save_table(self, table: str, records: List[Dict[str, Any]], assign_revisions: bool = True) -> List[Change]:
        entity, columns, derive = _DOC_TABLES[table]
        conn = self.conn
        existing = {row[0]: (row[1], row[2]) for row in conn.execute(f"SELECT id, body, position FROM {table}")}
        names = ["id", "position", "revision", "body", *columns]
        upsert = (f"INSERT INTO {table}({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
                  f"ON CONFLICT(id) DO UPDATE SET " + ", ".join(f"{n}=excluded.{n}" for n in names[1:]))
        batch, changes, seen = [], [], set()
        for position, record in enumerate(records):
            record_id = record.get("id") if isinstance(record, dict) else None
            if not isinstance(record_id, str) or not record_id:
                raise StoreDataError("记录缺少 id")
            if record_id in seen:
                raise StoreDataError(f"记录 id 重复：{record_id}")
            seen.add(record_id)
            text = _dumps(record)
            old = existing.get(record_id)
            if old is None:
                if assign_revisions and "revision" not in record:
                    record["revision"] = 1
                    text = _dumps(record)
                changes.append(Change(entity, record_id, None, json.loads(text)))
            else:
                old_text, old_position = old
                if old_text == text and old_position == position:
                    continue
                if old_text != text:
                    before = json.loads(old_text)
                    if before == record:
                        if old_position == position:
                            continue  # 只是键顺序不同，不算变化
                        text = old_text
                    else:
                        if assign_revisions and revision_of(record) == revision_of(before):
                            record["revision"] = revision_of(before) + 1
                            text = _dumps(record)
                        changes.append(Change(entity, record_id, before, json.loads(text)))
            batch.append((record_id, position, revision_of(record), text, *derive(record).values()))
        for row in batch:
            conn.execute(upsert, row)
        removed = [(record_id,) for record_id in existing if record_id not in seen]
        for (record_id,) in removed:
            changes.append(Change(entity, record_id, json.loads(existing[record_id][0]), None))
        if removed:
            conn.executemany(f"DELETE FROM {table} WHERE id=?", removed)
        return changes

    # ------------------------------------------------------------ 卡片动态

    def append_activity(self, entry: Dict[str, Any]) -> None:
        if not self._depth:
            raise RuntimeError("append_activity 必须在事务内调用")
        self.conn.execute(
            "INSERT INTO activity(id, at, card_id, entity, entity_id, body) VALUES (?, ?, ?, ?, ?, ?)",
            (entry["id"], entry["at"], entry.get("card_id"), entry["entity"], entry["entity_id"], _dumps(entry)))

    def list_activity(self, *, card_id: Optional[str] = None, entity: Optional[str] = None,
                      entity_id: Optional[str] = None, dispatch_id: Optional[str] = None,
                      limit: Optional[int] = 200) -> List[Dict[str, Any]]:
        clauses, args = [], []
        for column, value in (("card_id", card_id), ("entity", entity), ("entity_id", entity_id)):
            if value is not None:
                clauses.append(f"{column}=?")
                args.append(value)
        if dispatch_id is not None:
            clauses.append("((entity='dispatch' AND entity_id=?) OR json_extract(body, '$.actor.dispatch_id')=?)")
            args.extend((dispatch_id, dispatch_id))
        sql = "SELECT body FROM activity" + (" WHERE " + " AND ".join(clauses) if clauses else "")
        sql += " ORDER BY seq DESC" + (" LIMIT ?" if limit is not None else "")
        if limit is not None:
            args.append(limit)
        with self.lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [json.loads(row[0]) for row in rows]

    def save_dispatch_message(self, activity_id: str, message: str) -> None:
        self.conn.execute("INSERT INTO dispatch_messages(activity_id, message) VALUES (?, ?)", (activity_id, message))

    def list_dispatch_answers(self, card_id: str, dispatch_id: str) -> List[Dict[str, str]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT a.at, COALESCE(r.message, json_extract(a.body, '$.answer'), '') "
                "FROM activity a LEFT JOIN dispatch_messages r ON r.activity_id=a.id "
                "WHERE a.card_id=? AND a.entity='dispatch' AND a.entity_id=? "
                "AND json_extract(a.body, '$.action')='answered' ORDER BY a.seq DESC LIMIT 200",
                (card_id, dispatch_id)).fetchall()
        return [{"at": at, "answer": answer} for at, answer in reversed(rows)]

    def pending_dispatch_question(self, card_id: str, dispatch_id: str) -> str:
        with self.lock:
            row = self.conn.execute(
                "SELECT json_extract(a.body, '$.action'), COALESCE(r.message, json_extract(a.body, '$.question'), '') "
                "FROM activity a LEFT JOIN dispatch_messages r ON r.activity_id=a.id "
                "WHERE a.card_id=? AND a.entity='dispatch' AND a.entity_id=? "
                "AND json_extract(a.body, '$.action') IN ('asked','answered') ORDER BY a.seq DESC LIMIT 1",
                (card_id, dispatch_id)).fetchone()
        return row[1] if row and row[0] == "asked" else ""

    # ------------------------------------------------------------ 内置执行器：运行与助手事件（ADR 0022）

    def ensure_run_tables(self) -> None:
        """运行记录与助手事件两张表；`IF NOT EXISTS`，所以已有 v2.0 数据库首次用到时才补建。"""
        with self.lock:
            if getattr(self, "_runs_ready_for", None) is self._conn:
                return
            with self.transaction() as conn:
                for statement in _RUN_STATEMENTS:
                    conn.execute(statement)
            self._runs_ready_for = self._conn

    def save_run(self, run: Dict[str, Any]) -> None:
        self.ensure_run_tables()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO runs(id, card_id, state, updated_at, body) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET card_id=excluded.card_id, state=excluded.state, "
                "updated_at=excluded.updated_at, body=excluded.body",
                (run["id"], str(run.get("card_id") or ""), str(run.get("state") or ""),
                 str(run.get("updated_at") or ""), _dumps(run)))

    def load_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        self.ensure_run_tables()
        with self.lock:
            row = self.conn.execute("SELECT body FROM runs WHERE id=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_runs(self, *, card_id: Optional[str] = None, states=None, dispatch_id: Optional[str] = None,
                  limit: Optional[int] = 200) -> List[Dict[str, Any]]:
        clauses, args = [], []
        if card_id is not None:
            clauses.append("card_id=?")
            args.append(card_id)
        if states:
            clauses.append(f"state IN ({', '.join('?' * len(states))})")
            args.extend(states)
        if dispatch_id is not None:
            clauses.append("(id=? OR json_extract(body, '$.dispatch_id')=?)")
            args.extend((dispatch_id, dispatch_id))
        sql = "SELECT body FROM runs" + (" WHERE " + " AND ".join(clauses) if clauses else "")
        with self.lock:
            if not self._table_exists("runs"):
                return []
            rows = self.conn.execute(sql + " ORDER BY updated_at DESC, id DESC LIMIT ?",
                                     (*args, -1 if limit is None else limit)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def append_agent_event(self, run_id: str, at: str, event: Dict[str, Any]) -> int:
        self.ensure_run_tables()
        with self.transaction() as conn:
            cursor = conn.execute("INSERT INTO agent_events(run_id, at, body) VALUES (?, ?, ?)",
                                  (run_id, at, _dumps(event)))
            return int(cursor.lastrowid)

    def list_agent_events(self, run_id: str, *, after: int = 0, limit: Optional[int] = 1000) -> List[Dict[str, Any]]:
        with self.lock:
            if not self._table_exists("agent_events"):
                return []
            rows = self.conn.execute(
                "SELECT seq, at, body FROM agent_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                (run_id, after, -1 if limit is None else limit)).fetchall()
        return [{**json.loads(body), "seq": seq, "at": at} for seq, at, body in rows]

    # ------------------------------------------------------------ 备份与恢复

    def backup_to(self, target: Path) -> None:
        """用 SQLite 备份接口导出一份一致的快照（含正在写入时）。"""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.unlink(missing_ok=True)
        destination = sqlite3.connect(str(tmp))
        try:
            with self.lock:
                self.conn.backup(destination)
        finally:
            destination.close()
        tmp.replace(target)

    def restore_from(self, source: Path) -> None:
        """用备份文件整体替换当前内容（单个事务内完成的覆盖）。调用方应已校验过备份。"""
        origin = sqlite3.connect(_readonly_uri(source), uri=True)
        try:
            with self.lock:
                if self._depth:
                    raise RuntimeError("恢复不能嵌套在写事务里")
                origin.backup(self.conn)
        finally:
            origin.close()
        self.create_schema()  # 旧备份可能还没有后来新增的表
        self._runs_ready_for = None
        self.ensure_run_tables()


def holds_data(path: Path) -> bool:
    """数据库文件里是否已有卡片、日程、候选卡、卡片动态，或已记录过旧数据迁移（只读检查，不建表）。"""
    path = Path(path)
    if not path.is_file():
        return False
    try:
        conn = sqlite3.connect(_readonly_uri(path), uri=True)
    except sqlite3.Error:
        return False
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone() is None:
            return False
        if conn.execute("SELECT 1 FROM meta WHERE key='legacy_migration'").fetchone():
            return True
        return any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                   for table in ("cards", "schedules", "candidates", "activity"))
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def _readonly_uri(path: Path) -> str:
    return Path(path).resolve().as_uri() + "?mode=ro"


def validate_backup(path: Path) -> Dict[str, int]:
    """打开备份做完整性与结构检查；有问题抛 StoreDataError，否则返回各表条数。"""
    path = Path(path)
    if not path.is_file():
        raise StoreDataError("备份文件不存在")
    try:
        conn = sqlite3.connect(_readonly_uri(path), uri=True)
    except sqlite3.Error as exc:
        raise StoreDataError(f"备份无法打开：{exc}") from exc
    try:
        try:
            status = conn.execute("PRAGMA integrity_check").fetchone()
            if not status or status[0] != "ok":
                raise StoreDataError("备份未通过完整性检查")
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if not row:
                raise StoreDataError("备份缺少版本信息")
            if int(row[0]) > SCHEMA_VERSION:
                raise StoreDataError("备份来自更新版本的工作台，当前版本无法恢复")
            have = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            return {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if table in have else 0
                    for table in (*_DOC_TABLES, "activity")}
        except sqlite3.Error as exc:
            raise StoreDataError(f"备份内容不完整：{exc}") from exc
    finally:
        conn.close()


# ---------------------------------------------------------------- 进程内注册表

_REGISTRY: Dict[str, Database] = {}
_REGISTRY_LOCK = threading.Lock()


def get_database(path: Path, bootstrap: Callable[[Database], None]) -> Database:
    """同一个文件在进程内只开一个连接；首次打开时执行 bootstrap（建表、迁移旧数据）。

    bootstrap 失败时关闭连接并把异常原样抛出，不登记，所以下次调用会重新尝试。
    """
    key = str(Path(path).resolve())
    with _REGISTRY_LOCK:
        database = _REGISTRY.get(key)
        if database is not None and database._conn is not None:
            return database
        existed = Path(path).exists()
        database = Database(Path(path))
        try:
            bootstrap(database)
        except BaseException:
            try:
                committed = database.initialized()  # 建表（和迁移）在同一个事务里：有表说明已经提交
            except (sqlite3.Error, StoreDataError):
                committed = False
            database.close()
            if not existed and not committed:
                for suffix in ("", "-journal", "-wal", "-shm"):
                    Path(str(path) + suffix).unlink(missing_ok=True)
            raise
        _REGISTRY[key] = database
        return database


def close_all() -> None:
    """关闭本进程打开的全部数据库（测试清理临时目录、进程退出时用）。"""
    with _REGISTRY_LOCK:
        databases = list(_REGISTRY.values())
        _REGISTRY.clear()
    for database in databases:
        database.close()


def forget(path: Path) -> None:
    with _REGISTRY_LOCK:
        database = _REGISTRY.pop(str(Path(path).resolve()), None)
    if database is not None:
        database.close()


def file_stamp(moment: dt.datetime) -> str:
    """备份与迁移目录名里的时间戳（本地时间）。"""
    return moment.strftime("%Y%m%d-%H%M%S")
