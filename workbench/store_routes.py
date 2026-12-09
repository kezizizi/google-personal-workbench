"""Store 的 HTTP 接口（WorkbenchHandler 的 mixin）。

读：GET /api/store/<collection>[?id=…]，步骤与步骤关系另需 card_id；
    GET /api/store/activity?card_id=&entity=&entity_id=&limit= 返回卡片动态（新到旧）。
写：POST /api/store/<collection>，请求体
    {"op": "create"|"update"|"delete", "id": …, "card_id": …,
     "expected_revision": n, "fields": {…}, "actor": {"kind", "name", "dispatch_id", "candidate_id", "source"}}
    成功 200 {"ok", "item", "activity"}；revision 不符 409 code=revision_conflict 并带 current。
"""

from __future__ import annotations

import threading
import urllib.parse
from typing import Any, Dict, Optional

from config import LOGGER
from store import Actor, InvalidInput, Store, StoreError, default_store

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
    return {"item": get_one(record_id)} if record_id else {"items": list_all()}


def _write(store: Store, collection: str, body: Dict[str, Any]):
    op = body.get("op")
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
