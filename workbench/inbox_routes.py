"""收件箱的 HTTP 接口（WorkbenchHandler 的 mixin，ADR 0024）。

GET  /api/inbox?type=&state=pending|handled
    {"types": [{"type", "label", "count"}], "items": [{"type", "id", "state", "title", "source",
     "candidate", "suggestion": {"action", "card_id", "reason", "similar_entries"}}]}
POST /api/inbox/candidates
    {"action": "confirm"|"ignore"|"restore", "items": [{"id", "expected_revision",
     "landing": {"action": "entry"|"card"|"append", "fields", "card_id", "progress", "attachments"}}]}
    每条候选各自一个事务，返回 {"results": [{"id", "ok", "candidate", "result" | "error", "code"}]}。
POST /api/inbox/verifications
    {"action": "confirm"|"return", "items": [{"id", "expected_revision", "reason"}]}
    待核验条目（助手回写的进展）：确认才应用到卡片，退回只记原因；每条各自一个事务，
    返回 {"results": [{"id", "ok", "verification", "card" | "error", "code"}]}。
POST /api/inbox/proposals
    {"action": "apply"|"dismiss"|"defer", "items": [{"id", "expected_revision", "arguments"}]}
    命令面板里助手的提议卡（ADR 0027）：应用才真正执行（可带修改后的 arguments）；不要则作废；
    面板关闭时 defer 把仍未答复的转入收件箱。返回 {"results": [{"id", "ok", "proposal" | "error", "code"}]}。
POST /api/inbox/preferences
    {"action": "accept"|"dismiss", "items": [{"id", "expected_revision", "scope", "content"}]}
    派单回顾给出的偏好建议（ADR 0036）：接受才生效（可带改过的 scope、content）；拒绝的不再提议。
    返回 {"results": [{"id", "ok", "preference" | "error", "code"}]}。
GET  /api/dispatch-preferences
    {"preferences": [偏好], "suggestions": [待处理建议]}；偏好 = {"id", "revision", "scope": {"kind": "global"|"category"|"agent",
    "value"}, "content", "evidence", "enabled", "use_count", "source"}。
POST /api/dispatch-preferences
    {"action": "create", "scope", "content", "evidence"?} | {"action": "update", "id", "expected_revision", 要改的字段}
    | {"action": "delete", "id", "expected_revision"} | {"action": "review"}。review 由用户在收件箱点开提醒触发，
    运行一次分析；模型失败时返回 {"ok": false, "error"} 且提醒保留。
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict

import dispatch_preferences
import inbox
from llm_service import call_llm_with_meta
from run_routes import builtin_runner
from store import InvalidInput, StoreError
from store_routes import store_runtime


class InboxRoutes:
    def handle_inbox(self, parsed: urllib.parse.ParseResult) -> None:
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        try:
            payload = inbox.build_queue(store_runtime(self.server), item_type=(query.get("type", [""])[0] or "").strip(),
                                        state=(query.get("state", ["pending"])[0] or "pending").strip())
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, **payload})

    def handle_inbox_candidates(self, body: Dict[str, Any]) -> None:
        try:
            results = inbox.apply_candidates(store_runtime(self.server), body.get("action"), body.get("items"))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "results": results})

    def handle_inbox_verifications(self, body: Dict[str, Any]) -> None:
        try:
            results = inbox.apply_verifications(store_runtime(self.server), body.get("action"), body.get("items"))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "results": results})

    def handle_inbox_proposals(self, body: Dict[str, Any]) -> None:
        try:
            results = inbox.apply_proposals(store_runtime(self.server), body.get("action"), body.get("items"),
                                            lambda: builtin_runner(self.server))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "results": results})

    def handle_inbox_preferences(self, body: Dict[str, Any]) -> None:
        try:
            results = inbox.apply_preferences(store_runtime(self.server), body.get("action"), body.get("items"))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, "results": results})

    def handle_dispatch_preferences_get(self) -> None:
        try:
            payload = dispatch_preferences.listing(store_runtime(self.server))
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
            return
        self.send_json(200, {"ok": True, **payload})

    def handle_dispatch_preferences(self, body: Dict[str, Any]) -> None:
        store, action = store_runtime(self.server), body.get("action")
        try:
            if action == "create":
                self.send_json(200, {"ok": True, "preference": dispatch_preferences.create(store, body)})
            elif action == "update":
                self.send_json(200, {"ok": True, "preference": dispatch_preferences.update(
                    store, str(body.get("id") or ""), body.get("expected_revision"), body)})
            elif action == "delete":
                store.delete_dispatch_preference(str(body.get("id") or ""), body.get("expected_revision"))
                self.send_json(200, {"ok": True})
            elif action == "review":
                result = dispatch_preferences.run_review(store, call_llm_with_meta)
                self.send_json(200 if result["ok"] else 502, result)
            else:
                raise InvalidInput("操作必须是 create、update、delete 或 review")
        except StoreError as exc:
            self.send_json(exc.status, exc.payload())
