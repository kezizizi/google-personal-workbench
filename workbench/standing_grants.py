"""手动会话的长期令牌（ADR 0039）：用户在设置里点"安装"时为每个助手生成一个，写进该助手的 MCP 配置。

范围比派单令牌更窄，绝不放大：只读，加上只进收件箱的写入（待核验条目、日程候选、提问）；不能直接改卡片或日历，
没有 dispatch:lead，也没有 end_dispatch。没有派单就没有卡片绑定，写入类工具都要显式 card_id，且卡片必须存在、未归档。

账本里只存令牌的 SHA-256；明文只在生成时返回一次，由调用方写进助手配置，之后不再出现在任何地方。
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from typing import Any, Dict, Optional

import workbench_runtime
from config import RUNTIME_DIR, atomic_write_json
from workbench_tools import SCOPE_MANUAL, ToolContext, ToolError, call, get, split_call_id

TOKEN_PREFIX = "pwl_"
TOKEN_PLACEHOLDER = "<WORKBENCH_TOKEN_REDACTED>"
_TOKEN = re.compile(TOKEN_PREFIX + r"[A-Za-z0-9_-]{43}")
MAX_CALLS_PER_AGENT = 500
TOUCH_INTERVAL_SECONDS = 60
MANUAL_LABEL = "手动会话"


def looks_like_token(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(TOKEN_PREFIX)


def redact_tokens(text: str) -> str:
    """把文本里的长期令牌换成占位符；写助手配置的备份、错误信息都先过这一道。"""
    return _TOKEN.sub(TOKEN_PLACEHOLDER, text)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


class StandingGrantStore:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._agent_locks: Dict[str, threading.Lock] = {}

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("tokens", {})
        data.setdefault("calls", {})
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    @staticmethod
    def _now() -> float:
        return workbench_runtime.clock().time()

    # ------------------------------------------------------------ 登记、撤销与状态

    def register(self, agent: str, token: str) -> None:
        """登记（或换掉）某个助手的令牌：之前的令牌随即失效。只存哈希。"""
        if not looks_like_token(token):
            raise ValueError("令牌格式不正确")
        with self._lock:
            data = self._load()
            data["tokens"][agent] = {"hash": _digest(token), "created_at": self._now(), "last_used_at": 0,
                                     "revoked_at": 0}
            data["calls"].pop(agent, None)
            self._save(data)

    def revoke(self, agent: str) -> bool:
        with self._lock:
            data = self._load()
            row = data["tokens"].get(agent)
            if not row or row.get("revoked_at"):
                return False
            row["revoked_at"] = self._now()
            self._save(data)
            return True

    def status(self, agent: str) -> Dict[str, Any]:
        """令牌状态：none（从未生成）、active、revoked；只有时间，没有令牌本身。"""
        with self._lock:
            row = self._load()["tokens"].get(agent)
        if not row:
            return {"state": "none", "created_at": 0, "last_used_at": 0, "revoked_at": 0}
        return {"state": "revoked" if row.get("revoked_at") else "active", "created_at": row.get("created_at", 0),
                "last_used_at": row.get("last_used_at", 0), "revoked_at": row.get("revoked_at", 0)}

    def is_active(self, agent: str, token: str) -> bool:
        """这个明文是不是该助手当前有效的令牌（更新条目时判断能否沿用原令牌）。"""
        if not looks_like_token(token):
            return False
        with self._lock:
            row = self._load()["tokens"].get(agent)
        return bool(row and not row.get("revoked_at") and secrets.compare_digest(row["hash"], _digest(token)))

    def _find(self, token: str) -> tuple[str, Dict[str, Any]]:
        if not looks_like_token(token):
            raise ToolError("invalid_grant", "缺少或无效的令牌", 401)
        digest = _digest(token)
        with self._lock:
            for agent, row in self._load()["tokens"].items():
                if secrets.compare_digest(row["hash"], digest):
                    return agent, row
        raise ToolError("invalid_grant", "缺少或无效的令牌", 401)

    def _touch(self, agent: str) -> None:
        now = self._now()
        with self._lock:
            data = self._load()
            row = data["tokens"].get(agent)
            if row and now - float(row.get("last_used_at") or 0) >= TOUCH_INTERVAL_SECONDS:
                row["last_used_at"] = now
                self._save(data)

    def agent_lock(self, agent: str) -> threading.Lock:
        with self._lock:
            return self._agent_locks.setdefault(agent, threading.Lock())

    # ------------------------------------------------------------ 调用

    def execute(self, token: str, name: str, arguments: Any, call_id: str = "") -> Any:
        agent, row = self._find(token)
        if row.get("revoked_at"):
            raise ToolError("grant_revoked", "这个长期令牌已撤销，请到设置里重新生成", 401)
        if not isinstance(arguments, dict):
            raise ToolError("invalid_arguments", "arguments 必须是对象")
        tool = get(name, (SCOPE_MANUAL,))
        if tool is None:
            raise ToolError("unknown_tool", f"没有这个工具：{name}", 404)
        arguments, inline_id = split_call_id(arguments)
        call_id = (call_id or inline_id).strip()
        card_id = ""
        if tool.card_bound:
            card_id = arguments.pop("card_id", "")
            if not isinstance(card_id, str) or not card_id.strip():
                raise ToolError("invalid_arguments", "缺少参数：card_id（先用 list_cards 选出行动卡）")
            card_id = card_id.strip()
        digest = hashlib.sha256(json.dumps([name, card_id, arguments], sort_keys=True,
                                           ensure_ascii=False).encode("utf-8")).hexdigest()
        with self.agent_lock(agent):
            # 加锁后再确认一次：排队期间令牌可能已被撤销。
            if self.status(agent)["state"] != "active" or not self.is_active(agent, token):
                raise ToolError("grant_revoked", "这个长期令牌已撤销，请到设置里重新生成", 401)
            if call_id:
                with self._lock:
                    cached = self._load()["calls"].get(agent, {}).get(call_id)
                if cached is not None:
                    if cached["digest"] != digest:
                        raise ToolError("call_id_conflict", "这个调用编号已用于另一个不同的调用", 409)
                    return cached["result"]
            ctx = ToolContext(scopes=frozenset({SCOPE_MANUAL}), grant=self._grant(agent, card_id))
            if tool.card_bound:
                self._require_open_card(card_id)
            result = call(name, arguments, ctx)
            self._touch(agent)
            if call_id and tool.writes:
                self._remember(agent, call_id, digest, result)
            return result

    @staticmethod
    def _require_open_card(card_id: str) -> None:
        from dispatch_tools import ARCHIVED_STATUSES
        from store import NotFound, default_store

        try:
            card = default_store().get_card(card_id)
        except NotFound:
            raise ToolError("card_not_found", "没有这张行动卡，请先用 list_cards 查看", 404) from None
        if card["status"] in ARCHIVED_STATUSES:
            raise ToolError("card_archived", "这张行动卡已归档或停用，不能再写入", 409)

    @staticmethod
    def _grant(agent: str, card_id: str):
        from agent_catalog import AGENT_CATALOG
        from dispatch_grants import Grant

        label = next((item["name"] for item in AGENT_CATALOG if item["id"] == agent), agent)
        # dispatch_id 带 manual- 前缀，永远不会和真实派单编号相撞；role=manual 让写入者标明"手动会话"。
        return Grant(dispatch_id=f"manual-{agent}", card_id=card_id, step_ids=(), scopes=(SCOPE_MANUAL,),
                     agent=f"{label}（{MANUAL_LABEL}）", expires_at=float("inf"), role="manual")

    def _remember(self, agent: str, call_id: str, digest: str, result: Any) -> None:
        with self._lock:
            data = self._load()
            calls = data["calls"].setdefault(agent, {})
            calls[call_id] = {"digest": digest, "result": result}
            while len(calls) > MAX_CALLS_PER_AGENT:
                del calls[next(iter(calls))]
            self._save(data)


_default: Optional[StandingGrantStore] = None
_default_lock = threading.Lock()


def default_standing_grants() -> StandingGrantStore:
    global _default
    path = RUNTIME_DIR / "assistant-tokens.json"
    with _default_lock:
        if _default is None or _default.path != path:
            _default = StandingGrantStore(path)
        return _default
