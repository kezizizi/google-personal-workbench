"""派单授权令牌（ADR 0023）与工具调用的幂等账本。

每次派单签发一个令牌：范围是该派单的卡片与选定步骤，派单结束（助手调用 end_dispatch、用户结束）
即失效，另有到期时间兜底。账本里只存令牌的哈希，原文只在签发时返回一次，也不写进日志。
同一个调用编号（call_id）只生效一次：重试返回第一次的结果；同一编号换了参数会被拒绝。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import workbench_runtime
from config import RUNTIME_DIR, atomic_write_json
from workbench_tools import DISPATCH_SCOPES, ToolContext, ToolError, call, split_call_id

DEFAULT_TTL_SECONDS = 24 * 3600
KEEP_ENDED_SECONDS = 7 * 24 * 3600
MAX_CALLS_PER_DISPATCH = 500
TOKEN_PREFIX = "pwg_"
GRANT_PLACEHOLDER = "<WORKBENCH_GRANT_TOKEN>"
_GRANT_TOKEN = re.compile(r"pw[gl]_[A-Za-z0-9_-]{43}")


def redact_grant_tokens(value):
    """Remove grant secrets from structured records and CLI replies."""
    if isinstance(value, str):
        return _GRANT_TOKEN.sub(GRANT_PLACEHOLDER, value)
    if isinstance(value, list):
        return [redact_grant_tokens(item) for item in value]
    if isinstance(value, dict):
        return {redact_grant_tokens(key): redact_grant_tokens(item) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class Grant:
    dispatch_id: str
    card_id: str
    step_ids: Tuple[str, ...]
    scopes: Tuple[str, ...]
    agent: str
    expires_at: float
    ended_at: float = 0.0
    # 内置执行器的一次派单由主导运行与它启动的分工运行组成；dispatch_id 是整个派单，run_id 是持有令牌的那次运行。
    run_id: str = ""
    role: str = ""

    @property
    def call_scope(self) -> str:
        """工具调用串行化与幂等账本的粒度：同一派单里的不同运行互不阻塞、调用编号互不冲突。"""
        return self.run_id or self.dispatch_id

    def state(self, now: float) -> str:
        if self.ended_at:
            return "ended"
        return "expired" if now >= self.expires_at else "active"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _args_digest(name: str, arguments: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([name, arguments], sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class GrantStore:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._dispatch_locks: Dict[str, threading.Lock] = {}

    # ------------------------------------------------------------ 存取

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("grants", {})
        data.setdefault("calls", {})
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    @staticmethod
    def _now() -> float:
        return workbench_runtime.clock().time()

    @staticmethod
    def _grant_of(row: Dict[str, Any]) -> Grant:
        return Grant(dispatch_id=row["dispatch_id"], card_id=row["card_id"], step_ids=tuple(row.get("step_ids") or ()),
                     scopes=tuple(row.get("scopes") or ()), agent=str(row.get("agent") or ""),
                     expires_at=float(row["expires_at"]), ended_at=float(row.get("ended_at") or 0),
                     run_id=str(row.get("run_id") or ""), role=str(row.get("role") or ""))

    # ------------------------------------------------------------ 签发与撤销

    def mint(self, dispatch_id: str, card_id: str, step_ids=(), *, agent: str = "",
             ttl: float = DEFAULT_TTL_SECONDS, scopes=DISPATCH_SCOPES, run_id: str = "", role: str = "") -> str:
        if not dispatch_id or not card_id:
            raise ValueError("授权需要派单编号和行动卡编号")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = self._now()
        with self._lock:
            data = self._load()
            self._prune(data, now)
            data["grants"][_digest(token)] = {
                "dispatch_id": dispatch_id, "card_id": card_id, "step_ids": list(dict.fromkeys(step_ids)),
                "scopes": list(scopes), "agent": agent, "issued_at": now, "expires_at": now + ttl, "ended_at": 0,
                "run_id": run_id, "role": role}
            self._save(data)
        return token

    def revoke(self, dispatch_id: str, reason: str = "revoked", run_id: str = "") -> int:
        """撤销某次派单的全部授权（给了 run_id 则只撤销那次运行的）；返回撤销了几个。已结束的不重复处理。"""
        now = self._now()
        count = 0
        with self._lock:
            data = self._load()
            for row in data["grants"].values():
                if (row["dispatch_id"] == dispatch_id and not row.get("ended_at")
                        and (not run_id or row.get("run_id") == run_id)):
                    row["ended_at"], row["end_reason"] = now, reason
                    count += 1
            if count:
                self._save(data)
        return count

    def _prune(self, data: Dict[str, Any], now: float) -> None:
        stale = {key for key, row in data["grants"].items()
                 if now - max(float(row.get("ended_at") or 0), float(row["expires_at"])) > KEEP_ENDED_SECONDS
                 and (row.get("ended_at") or now >= float(row["expires_at"]))}
        for key in stale:
            del data["grants"][key]
        alive = {row["dispatch_id"] for row in data["grants"].values()}
        for dispatch_id in [key for key in data["calls"] if key not in alive]:
            del data["calls"][dispatch_id]

    # ------------------------------------------------------------ 查询

    def lookup(self, token: str) -> Grant:
        """按令牌找到授权（含已结束、已到期的，调用方再看状态）；令牌不存在抛 ToolError。"""
        if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
            raise ToolError("invalid_grant", "缺少或无效的派单授权令牌", 401)
        with self._lock:
            row = self._load()["grants"].get(_digest(token))
        if row is None:
            raise ToolError("invalid_grant", "缺少或无效的派单授权令牌", 401)
        return self._grant_of(row)

    def dispatch_lock(self, dispatch_id: str) -> threading.Lock:
        with self._lock:
            return self._dispatch_locks.setdefault(dispatch_id, threading.Lock())

    # ------------------------------------------------------------ 调用

    def execute(self, token: str, name: str, arguments: Any, call_id: str = "") -> Any:
        """用派单授权执行一次工具调用：认证 → 幂等 → 授权范围 → 参数校验 → 处理函数。"""
        grant = self.lookup(token)
        if not isinstance(arguments, dict):
            raise ToolError("invalid_arguments", "arguments 必须是对象")
        arguments, inline_id = split_call_id(arguments)
        call_id = (call_id or inline_id).strip()
        digest = _args_digest(name, arguments)
        with self.dispatch_lock(grant.call_scope):
            grant = self.lookup(token)
            now = self._now()
            if now >= grant.expires_at:
                raise ToolError("grant_expired", "派单授权已到期", 401)
            ledger_key = f"{grant.run_id}:{call_id}" if grant.run_id else call_id
            if call_id:
                with self._lock:
                    cached = self._load()["calls"].get(grant.dispatch_id, {}).get(ledger_key)
                if cached is not None:
                    if cached["digest"] != digest:
                        raise ToolError("call_id_conflict", "这个调用编号已用于另一个不同的调用", 409)
                    return cached["result"]
            if grant.ended_at:
                raise ToolError("grant_ended", "派单已结束，授权已失效", 401)
            ctx = ToolContext(scopes=frozenset(grant.scopes), grant=grant)
            result = call(name, arguments, ctx)
            if call_id and self._is_write(name, grant.scopes):
                self._remember(grant.dispatch_id, ledger_key, digest, result)
            return result

    @staticmethod
    def _is_write(name: str, scopes) -> bool:
        from workbench_tools import get

        tool = get(name, scopes)
        return bool(tool and tool.writes)

    def _remember(self, dispatch_id: str, call_id: str, digest: str, result: Any) -> None:
        with self._lock:
            data = self._load()
            calls = data["calls"].setdefault(dispatch_id, {})
            calls[call_id] = {"digest": digest, "result": result}
            while len(calls) > MAX_CALLS_PER_DISPATCH:
                del calls[next(iter(calls))]
            self._save(data)


_default: Optional[GrantStore] = None
_default_lock = threading.Lock()


def default_grants() -> GrantStore:
    global _default
    path = RUNTIME_DIR / "dispatch-grants.json"
    with _default_lock:
        if _default is None or _default.path != path:
            _default = GrantStore(path)
        return _default


def grant_prompt_block(token: str, port: int) -> str:
    """给 Orca 里的助手看的授权说明：它在自己的会话里运行内部工具命令回写（Orca 启动命令不能临时带 MCP 配置）。"""
    import workbench_tool_client as tool_client

    spec = tool_client.tool_command(token, port)
    parts = [spec["command"], *spec["args"], "--token", token, "--port", str(port)]
    command = ("& " + " ".join("'" + part.replace("'", "''") + "'" for part in parts)
               if os.name == "nt" else shlex.join(parts))
    shell_label = "（PowerShell）" if os.name == "nt" else ""
    windows_quote_hint = (r""" Windows PowerShell 5.1 中请将 JSON 的双引号写成 \"，如 '{\"summary\":\"已完成\"}'。"""
                          if os.name == "nt" else "")
    return "\n".join([
        "【工作台工具授权】",
        f"- 本次派单的授权令牌 {token}：只能操作这张卡与选定步骤，派单结束或 24 小时后失效，请勿外传。",
        f"- 列出工具{shell_label}：{command} list",
        f"- 调用工具：{command} call <工具名> --args '<JSON 对象>' --call-id <本次调用的唯一编号>"
        f"（重试同一调用时沿用同一编号，只会生效一次）。{windows_quote_hint}",
        "- 由主导助手使用本次令牌，不要把它交给分工助手。进展、步骤状态、卡点和产物都登记为待核验。"
        "收齐结果后，主导助手用 end_dispatch 的 summary 提交结论并结束派单。",
        "- 工作台没有运行时命令会报错并退出，不会直接写文件。",
    ])
