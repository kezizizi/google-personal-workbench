"""旧 JSON 数据到 SQLite 的一次性迁移（ADR 0020，#39）。

旧版把卡片、日程、候选卡和卡片动态分别存在 `01_state/` 下的 JSON 文件里。第一次启动新
版时：

1. 先把所有旧文件完整读进内存并逐项校验（任何一份损坏就抛 `StoreDataError`，库文件不
   留痕迹，原文件一个字节都不动，工作台拒绝启动并说明原因）；
2. 在**单个事务**里建表、写入全部记录、核对写入结果与旧数据一致，并记下旧文件的 SHA-256
   作为迁移标记；
3. 事务提交成功后，把旧文件移进 `backups/legacy-<时间戳>/`。移动中途失败不影响数据：标记
   已落库，下次启动只会接着把剩下的旧文件移走（前提是它们与标记里的哈希一致，否则拒绝
   启动，避免新旧数据悄悄分叉）。

账本类文件（日程请求、导入进度、附件索引等）不属于这一次迁移，仍留在原处。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List

import store_backup
from action_graph import read_card_graph, store_card_graph
from config import DEFAULT_CATEGORIES
from local_schedules import normalize_local_schedule
from store_db import Database, StoreDataError, file_stamp, revision_of

LOGGER = logging.getLogger("workbench.store")

PROJECTS_FILE = "ACTIVE_PROJECTS.json"
SCHEDULES_FILE = "local_schedules.json"
CANDIDATES_FILE = "import_candidates.json"
ACTIVITY_FILE = "card_activity.jsonl"
MARKDOWN_FILE = "ACTIVE_PROJECTS.md"
DATA_FILES = (PROJECTS_FILE, SCHEDULES_FILE, CANDIDATES_FILE, ACTIVITY_FILE)
ARCHIVED_FILES = (*DATA_FILES, MARKDOWN_FILE)
_REQUIRED_ACTIVITY = ("id", "at", "entity", "entity_id")
FIRST_RUN_CATEGORIES = [
    {"id": "study", "name": "学习", "color": "#1F7A53"},
    {"id": "work", "name": "工作", "color": "#C83E2B"},
    {"id": "life", "name": "个人生活", "color": "#B45309"},
]


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes().decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise StoreDataError(f"{path.name} 不是有效的文本文件（UTF-8）：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise StoreDataError(f"{path.name} 不是有效的 JSON（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）") from exc
    except OSError as exc:
        raise StoreDataError(f"无法读取 {path.name}：{exc}") from exc


def _records(items: Any, label: str) -> List[Dict[str, Any]]:
    if not isinstance(items, list):
        raise StoreDataError(f"{label} 的结构不正确：应为列表")
    seen = set()
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise StoreDataError(f"{label} 第 {position} 条不是对象")
        record_id = item.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise StoreDataError(f"{label} 第 {position} 条缺少 id")
        if record_id in seen:
            raise StoreDataError(f"{label} 中 id 重复：{record_id}")
        seen.add(record_id)
    return items


def parse_legacy(state_dir: Path) -> Dict[str, Any]:
    """读取并校验旧文件。返回 {"projects","schedules","candidates","activity","hashes","skipped"}。"""
    found = {name: state_dir / name for name in DATA_FILES if (state_dir / name).is_file()}
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in found.items()}
    projects: Dict[str, Any] = {}
    if PROJECTS_FILE in found:
        projects = _read_json(found[PROJECTS_FILE])
        if not isinstance(projects, dict):
            raise StoreDataError(f"{PROJECTS_FILE} 的结构不正确：应为对象")
        _records(projects.get("projects", []), f"{PROJECTS_FILE} 的卡片")
        for card in projects.get("projects", []):
            if "next_actions" in card or "blockers" in card:
                # #40：下一步与卡点只存在步骤图里，旧的两个列表字段在迁移时并入步骤图。
                try:
                    store_card_graph(card, read_card_graph(card))
                except (TypeError, ValueError, KeyError, AttributeError) as exc:
                    raise StoreDataError(f"{PROJECTS_FILE} 里卡片 {card['id']} 的步骤数据无法转换：{exc}") from exc
        if "categories" in projects and projects["categories"] is not None:
            _records(projects["categories"], f"{PROJECTS_FILE} 的分类")
        projects.setdefault("projects", [])
    schedules: List[Dict[str, Any]] = []
    if SCHEDULES_FILE in found:
        document = _read_json(found[SCHEDULES_FILE])
        if not isinstance(document, dict):
            raise StoreDataError(f"{SCHEDULES_FILE} 的结构不正确：应为对象")
        schedules = _records(document.get("items", []), f"{SCHEDULES_FILE} 的日程")
    candidates: Dict[str, Dict[str, Any]] = {}
    if CANDIDATES_FILE in found:
        candidates = _read_json(found[CANDIDATES_FILE])
        if not isinstance(candidates, dict) or any(not isinstance(row, dict) for row in candidates.values()):
            raise StoreDataError(f"{CANDIDATES_FILE} 的结构不正确：应为 {{id: 对象}}")
        for key, row in candidates.items():
            if row.get("id", key) != key:
                raise StoreDataError(f"{CANDIDATES_FILE} 中候选卡 {key} 的 id 与键不一致")
            row["id"] = key
    activity: List[Dict[str, Any]] = []
    skipped = 0
    if ACTIVITY_FILE in found:
        text = found[ACTIVITY_FILE].read_bytes().decode("utf-8-sig", errors="replace")
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1  # 旧读取方式同样跳过坏行
                continue
            if not isinstance(entry, dict) or any(not isinstance(entry.get(key), str) for key in _REQUIRED_ACTIVITY):
                skipped += 1
                continue
            activity.append(entry)
    return {"projects": projects, "schedules": schedules, "candidates": candidates, "activity": activity,
            "hashes": hashes, "skipped": skipped}


def _archive(state_dir: Path, backup_root: Path, stamp: str) -> Path:
    target = backup_root / f"legacy-{stamp}"
    suffix = 1
    while target.exists():
        suffix += 1
        target = backup_root / f"legacy-{stamp}-{suffix}"
    target.mkdir(parents=True)
    for name in ARCHIVED_FILES:
        source = state_dir / name
        if source.is_file():
            shutil.move(str(source), str(target / name))
    return target


def _finish_archive(database: Database, state_dir: Path, backup_root: Path, stamp: str) -> None:
    try:
        target = _archive(state_dir, backup_root, stamp)
    except OSError as exc:
        LOGGER.warning("旧数据文件已迁入数据库，但移入备份目录失败，下次启动会重试：%s", exc)
        return
    LOGGER.info("旧数据文件已移入 %s", target)


def prepare(database: Database, state_dir: Path, backup_root: Path, moment: dt.datetime) -> None:
    """让数据库可用：必要时建表并迁移旧数据。失败抛 StoreDataError（此时库文件不留痕迹）。"""
    state_dir, backup_root = Path(state_dir), Path(backup_root)
    present = [name for name in DATA_FILES if (state_dir / name).is_file()]
    stamp = file_stamp(moment)
    if database.initialized():
        database.create_schema()  # 升级后新增的表（IF NOT EXISTS），老数据目录第一次启动时补上
        if not present:
            migrate_card_time_and_deprecated(database, backup_root, moment)
            return
        marker = database.meta("legacy_migration")
        if marker:
            current = {name: hashlib.sha256((state_dir / name).read_bytes()).hexdigest() for name in present}
            if any(marker.get("sha256", {}).get(name) != digest for name, digest in current.items()):
                raise StoreDataError(
                    "已完成过迁移，但数据目录里又出现了与迁移时不一致的旧数据文件（"
                    + "、".join(present) + "）。为避免新旧数据分叉，工作台拒绝启动；"
                    "请确认后把这些旧文件移走或删除。")
            _finish_archive(database, state_dir, backup_root, stamp)
            migrate_card_time_and_deprecated(database, backup_root, moment)
            return
        counts = database.counts()
        if any(counts[table] for table in ("cards", "schedules", "candidates", "activity")):
            raise StoreDataError(
                "数据库里已有数据，数据目录里又发现旧数据文件（" + "、".join(present) + "）。"
                "工作台拒绝启动，以免覆盖任何一边；请确认后移走旧文件或数据库。")
    legacy = parse_legacy(state_dir) if present else None
    with database.transaction():
        fresh = not database.initialized()
        database.create_schema()
        if legacy is None:
            if fresh:  # 全新安装：和旧版首次启动一样，带三个起步分类
                database.save_documents(projects={"version": "2.0", "categories": FIRST_RUN_CATEGORIES, "projects": []},
                                        assign_revisions=False)
            return
        _write_legacy(database, legacy, moment)
    _finish_archive(database, state_dir, backup_root, stamp)
    migrate_card_time_and_deprecated(database, backup_root, moment)


def migrate_card_time_and_deprecated(database: Database, backup_root: Path, moment: dt.datetime) -> None:
    """将卡片遗留的截止字段转为关联待办，并把 deprecated 状态迁为 archived（#82）。

    写前先做 SQLite 备份；全量更新在一个事务内完成；重复调用幂等。
    """
    cards = database.load_cards()
    needs_migration = any(
        card.get("status") == "deprecated"
        or "deadline_at" in card
        or "due_at" in card
        or "local_schedule" in card
        for card in cards
    )
    if not needs_migration:
        return

    store_backup.create_backup(database, backup_root, moment, kind="pre-migrate")
    now = moment.isoformat(timespec="seconds")
    migrated_cards = 0
    created_todos = 0
    with database.transaction():
        board_doc = database.load_projects_doc()
        cards = board_doc.get("projects", [])
        categories = board_doc.get("categories", [])
        schedules = database.load_schedules()
        existing_ids = {str(item.get("id") or "") for item in schedules}
        existing_card_dues = {
            (str(item.get("card_id") or ""), str(item.get("due_at") or item.get("start_at") or "")[:10])
            for item in schedules if item.get("card_id")
        }
        activities: List[Dict[str, Any]] = []
        actor = {"kind": "system", "name": "数据迁移", "source": "migration"}

        for card in cards:
            card_id = str(card.get("id") or "")
            changed = False
            if card.get("status") == "deprecated":
                card["status"] = "archived"
                changed = True

            due = str(card.get("deadline_at") or card.get("due_at") or "").strip()
            sid = f"LS-MIG-{card_id}"
            if due and card_id and sid not in existing_ids and (card_id, due[:10]) not in existing_card_dues:
                todo_status = "done" if card.get("status") in {"done", "archived"} else "open"
                item: Dict[str, Any] = {
                    "id": sid,
                    "kind": "task",
                    "name": str(card.get("name") or "未命名待办"),
                    "category": str(card.get("category") or ""),
                    "start_at": due,
                    "due_at": due,
                    "deadline_at": due,
                    "end_at": "",
                    "location": "",
                    "notes": "",
                    "status": todo_status,
                    "card_id": card_id,
                    "created_at": now,
                    "updated_at": now,
                    "revision": 1,
                }
                try:
                    normalize_local_schedule(item)
                except ValueError:
                    item.update(start_at="", due_at="", deadline_at="", end_at="", location="",
                                notes=f"原卡片截止日期：{due}")
                schedules.append(item)
                existing_ids.add(sid)
                existing_card_dues.add((card_id, due[:10]))
                created_todos += 1
                activities.append({
                    "id": uuid.uuid4().hex, "at": now, "card_id": card_id,
                    "entity": "calendar_entry", "entity_id": sid, "action": "created",
                    "revision": 1, "actor": actor, "changes": {},
                })

            for legacy_key in ("deadline_at", "due_at", "local_schedule"):
                if legacy_key in card:
                    card.pop(legacy_key, None)
                    changed = True

            if changed:
                next_rev = revision_of(card) + 1
                card["revision"] = next_rev
                card["updated_at"] = now
                migrated_cards += 1
                activities.append({
                    "id": uuid.uuid4().hex, "at": now, "card_id": card_id,
                    "entity": "card", "entity_id": card_id, "action": "updated",
                    "revision": next_rev, "actor": actor, "changes": {},
                })

        board_doc["projects"] = cards
        board_doc["categories"] = categories
        database.save_documents(
            projects=board_doc,
            schedules=schedules,
            assign_revisions=False,
        )
        for entry in activities:
            database.append_activity(entry)
        database.set_meta("card_time_migration_v1", {
            "migrated_at": now, "migrated_cards": migrated_cards, "created_todos": created_todos,
        })


def _write_legacy(database: Database, legacy: Dict[str, Any], moment: dt.datetime) -> None:
    projects = legacy["projects"]
    has_categories = isinstance(projects.get("categories"), list) and bool(projects["categories"])
    expected = (len(projects.get("projects", [])), len(projects["categories"]) if has_categories else len(DEFAULT_CATEGORIES),
                len(legacy["schedules"]), len(legacy["candidates"]))
    # 旧文档没有自定义分类时，旧版读出来是内置默认分类；所以这里用内置默认分类替换全新库里预置的起步分类，保持原语义
    # （Store 不再在分类为空时自动补默认分类：用户删光分类后就是空的，ADR-0030）。
    database.save_documents(projects=projects or None, schedules=legacy["schedules"],
                            candidates=legacy["candidates"], assign_revisions=False,
                            categories=[dict(cat) for cat in DEFAULT_CATEGORIES] if projects and not has_categories else None)
    for entry in legacy["activity"]:
        database.append_activity(entry)
    cards = database.load_cards()
    stored = (len(cards), len(database.load_categories()), len(database.load_schedules()),
              len(database.load_candidates()))
    if stored != expected or database.counts()["activity"] != len(legacy["activity"]):
        raise StoreDataError("迁移后核对记录数量与旧数据不一致，已放弃迁移")
    if cards != projects.get("projects", []) or database.load_schedules() != legacy["schedules"] \
            or database.load_candidates() != legacy["candidates"]:
        raise StoreDataError("迁移后核对记录内容与旧数据不一致，已放弃迁移")
    database.set_meta("legacy_migration", {
        "migrated_at": moment.isoformat(timespec="seconds"), "sha256": legacy["hashes"],
        "cards": expected[0], "schedules": expected[2], "candidates": expected[3],
        "activity": len(legacy["activity"]), "activity_lines_skipped": legacy["skipped"]})
