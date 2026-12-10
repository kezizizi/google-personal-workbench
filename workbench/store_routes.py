"""Store 的 HTTP 接口（WorkbenchHandler 的 mixin）。

读：GET /api/store/<collection>[?id=…]，步骤与步骤关系另需 card_id；
    GET /api/store/calendar-entries?from=YYYY-MM-DD&to=YYYY-MM-DD 只返回日期跨度与区间相交的日程；
    GET /api/store/activity?card_id=&entity=&entity_id=&limit= 返回卡片动态（新到旧）。
导出与备份（#39）：GET /api/store/export 全量 JSON 下载；GET /api/store/export-card?id= 单卡 Markdown；
    GET /api/store/backups 备份列表；POST /api/store/backups 立即备份；
    POST /api/store/restore {"name": …} 从某一份备份恢复（恢复前自动留快照）。
写：POST /api/store/<collection>，请求体
    {"op": "create"|"update"|"delete", "id": …, "card_id": …,
     "expected_revision": n, "fields": {…}, "actor": {"kind", "name", "dispatch_id", "candidate_id", "source"}}
    日程集合另有 op=create_card（#80）：把日程设为行动卡（建卡、关联、保存 fields 里的未保存修改，一个事务），
    不带 card_id；item 是关联后的日程。
    成功 200 {"ok", "item", "activity"}；revision 不符 409 code=revision_conflict 并带 current。
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from typing import Any, Dict, Optional

from config import LOGGER
from lunar_calendar import lunar_texts_for_range
from store import Actor, InvalidInput, Store, StoreError, default_store
from store_db import StoreDataError

_STORE_LOCK = threading.Lock()

COLLECTIONS = ("cards", "steps", "relations", "categories", "calendar-entries", "candidates")
_CARD_SCOPED = {"steps", "relations"}


def store_runtime(http_server) -> Store:
    """The one Store for this server; its ChangeFeed feeds the live event streams."""
    with _STORE_LOCK:
        existing = getattr(http_server, "store", None)
        if not isinstance(existing, Store):
            existing = default_store()
            try:
                http_server.store = existing
            except Exception:
                pass
        return existing


def _one(query: Dict[str, Any], key: str) -> str:
    return (query.get(key, [""])[0] or "").strip()


def _read(store: Store, collection: str, query: Dict[str, Any]) -> Dict[str, Any]:
    record_id = _one(query, "id")
    card_id = _one(query, "card_id")
    if collection == "calendar-entries" and not record_id and ("start" in query or "end" in query):
        return {"items": store.list_calendar_occurrences(_one(query, "start"), _one(query, "end"))}
    if collection == "calendar-entries" and not record_id and card_id:
        return {"items": store.list_calendar_entries(card_id=card_id)}
    if collection in _CARD_SCOPED and not card_id:
        raise InvalidInput("缺少 card_id")
    getters = {
        "cards": (store.list_cards, store.get_card),
        "steps": (lambda: store.list_steps(card_id), lambda rid: store.get_step(card_id, rid)),
        "relations": (lambda: store.list_relations(card_id), lambda rid: store.get_relation(card_id, rid)),
        "categories": (store.list_categories, store.get_category),
        "calendar-entries": (store.list_calendar_entries, store.get_calendar_entry),
        "candidates": (store.list_candidates, store.get_candidate),
    }
    list_all, get_one = getters[collection]
    if record_id and collection == "categories" and _one(query, "usage"):
        return {"item": get_one(record_id), "usage": store.category_usage(record_id)}
    return {"item": get_one(record_id)} if record_id else {"items": list_all()}


def _write(store: Store, collection: str, body: Dict[str, Any]):
    op = body.get("op")
    if op == "create_card" and collection == "calendar-entries":
        record_id = body.get("id")
        if not isinstance(record_id, str) or not record_id.strip():
            raise InvalidInput("缺少记录 id")
        return store.create_card_from_entry(record_id, body.get("fields"), body.get("expected_revision"),
                                            Actor.from_payload(body.get("actor")))
    if op not in {"create", "update", "delete"}:
        raise InvalidInput("op 必须是 create、update 或 delete")
    actor = Actor.from_payload(body.get("actor"))
    fields, expected = body.get("fields"), body.get("expected_revision")
    record_id = body.get("id")
    card_id = body.get("card_id")
    if op != "create" and (not isinstance(record_id, str) or not record_id.strip()):
        raise InvalidInput("缺少记录 id")
    if collection in _CARD_SCOPED and (not isinstance(card_id, str) or not card_id.strip()):
        raise InvalidInput("缺少 card_id")
    names = {"cards": "card", "steps": "step", "relations": "relation", "categories": "category",
             "calendar-entries": "calendar_entry", "candidates": "candidate"}
    method = getattr(store, f"{op}_{names[collection]}")
    scope = (card_id,) if collection in _CARD_SCOPED else ()
    if op == "create":
        return method(*scope, fields, actor)
    if op == "update":
        return method(*scope, record_id, fields, expected, actor)
    if collection == "categories":
        choice = body.get("delete_entries", False)
        if not isinstance(choice, bool):
            raise InvalidInput("delete_entries 必须是 true 或 false")
        return method(record_id, expected, actor, delete_entries=choice)
    return method(*scope, record_id, expected, actor)


class StoreRoutes:
    def handle_store_read(self, parsed: urllib.parse.ParseResult, collection: Optional[str]) -> None:
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        store = store_runtime(self.server)
        try:
            if collection is None:
                limit_text = _one(query, "limit") or "200"
                if not limit_text.isdigit() or not 1 <= int(limit_text) <= 1000:
                    raise InvalidInput("limit 必须是 1 到 1000")
                entity = _one(query, "entity") or None
                payload = {"items": store.list_activity(
                    card_id=_one(query, "card_id") or None, entity=entity,
                    entity_id=_one(query, "entity_id") or None, limit=int(limit_text))}
            else:
                payload = _read(store, collection, query)
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, **payload})

    def handle_store_write(self, collection: str, body: Dict[str, Any]) -> None:
        store = store_runtime(self.server)
        try:
            item, activity = _write(store, collection, body)
        except StoreError as exc:
            if exc.status == 409:
                LOGGER.info("Store write rejected (%s): %s", exc.code, collection)
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "item": item, "activity": activity})

    # ---------------------------------------------------------------- 导出与备份

    def _send_download(self, body: bytes, content_type: str, filename: str) -> None:
        quoted = urllib.parse.quote(filename)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def handle_store_export(self) -> None:
        store = store_runtime(self.server)
        document = store.export_json()
        stamp = document["exported_at"].replace(":", "").replace("-", "")[:15]
        self._send_download(json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
                            "application/json; charset=utf-8", f"personal-workbench-export-{stamp}.json")

    def handle_store_export_card(self, parsed: urllib.parse.ParseResult) -> None:
        card_id = _one(urllib.parse.parse_qs(parsed.query), "id")
        try:
            if not card_id:
                raise InvalidInput("缺少卡片 id")
            markdown = store_runtime(self.server).export_card_markdown(card_id)
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self._send_download(markdown.encode("utf-8"), "text/markdown; charset=utf-8", f"{card_id}.md")

    def handle_store_backups(self) -> None:
        self.send_json(200, {"ok": True, "items": store_runtime(self.server).list_backups()})

    def handle_store_backup_create(self, body: Dict[str, Any]) -> None:
        try:
            created = store_runtime(self.server).create_backup()
        except (StoreDataError, OSError) as exc:
            self.send_json(500, {"error": f"备份失败：{exc}", "code": "backup_failed"})
            return
        self.send_json(200, {"ok": True, "backup": created})

    def handle_store_restore(self, body: Dict[str, Any]) -> None:
        try:
            result = store_runtime(self.server).restore_backup(body.get("name"))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        except (StoreDataError, OSError) as exc:
            self.send_json(500, {"error": f"恢复失败：{exc}", "code": "restore_failed"})
            return
        self.send_json(200, {"ok": True, **result})

    def handle_calendar_lunar(self, parsed: urllib.parse.ParseResult) -> None:
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        start = _one(query, "start")
        end = _one(query, "end")
        if not start or not end:
            self.send_json(400, {"error": "缺少 start 或 end 参数", "code": "invalid_input"})
            return
        try:
            days = lunar_texts_for_range(start, end)
        except (ValueError, TypeError) as exc:
            self.send_json(400, {"error": str(exc), "code": "invalid_input"})
            return
        self.send_json(200, {"ok": True, "days": days})
