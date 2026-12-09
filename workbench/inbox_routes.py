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
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict

import inbox
from run_routes import builtin_runner
from store import StoreError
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
