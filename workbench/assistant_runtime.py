"""助手账号、DeepSeek 端点与切换（ADR 0015、0028）。

这里不再有会话：助手只经内置执行器（builtin_runner）或 Orca 运行。本模块持有账号与端点两份本机设置，
并在切换账号或端点时停下受影响的内置运行（切换决定计费订阅，运行中的助手不能悄悄换账号）。
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agent_catalog import canonical_agent_name
from assistant_accounts import AssistantAccounts
from config import DATA_DIR, TEST_MODE
from dispatch_adapters import _resolve_cli_binary
from endpoint_profiles import EndpointProfiles

_NPM_TARGET = re.compile(r'"%dp0%[\\/]?(node_modules[\\/][^"\r\n]+\.(?:exe|js|cjs|mjs))"\s+%\*', re.I)
# 切换会改变其计费账号（Codex、agy）或端点（DeepSeek）的助手。
_ACCOUNT_AGENTS = {"Codex", "Antigravity"}
_STOP_WAIT_SECONDS = 10


def native_argv(argv):
    """Run npm's Windows shim target directly, keeping prompt text out of cmd.exe."""
    binary = Path(argv[0])
    if os.name != "nt" or binary.suffix.lower() not in {".cmd", ".bat"}:
        return argv
    match = _NPM_TARGET.search(binary.read_text(encoding="utf-8", errors="replace"))
    if not match:
        raise ValueError(f"Unsupported CLI shim: {binary.name}. Install a native executable or npm CLI.")
    target = (binary.parent / match[1]).resolve(strict=True)
    if target.suffix.lower() == ".exe":
        return [str(target), *argv[1:]]
    node = binary.with_name("node.exe")
    runtime = str(node) if node.is_file() else shutil.which("node.exe")
    if not runtime:
        raise FileNotFoundError("Node.js is required for the installed CLI")
    return [runtime, str(target), *argv[1:]]


def _assistant_command(agent):
    _, executable = _resolve_cli_binary(agent, structured=True)
    if not executable:
        raise FileNotFoundError(f"{agent} CLI 未安装")
    return native_argv([executable])


def _account_admission(method):
    @wraps(method)
    def admitted(self, *args, **kwargs):
        with self.accounts.lock:
            return method(self, *args, **kwargs)
    return admitted


class AssistantRuntime:
    """One per installation data directory: the account and endpoint documents, and switching them.

    `runner` returns the BuiltinRunner (or None before one exists); switching stops that assistant's running runs.
    """

    def __init__(self, data_dir=None, *, runner: Optional[Callable[[], Any]] = None):
        root = Path(DATA_DIR if data_dir is None else data_dir)
        self._closed = threading.Event()
        self._runner = runner or (lambda: None)
        self.accounts = AssistantAccounts(root, _assistant_command)
        self.endpoints = EndpointProfiles(root)

    @property
    def stopping(self) -> bool:
        return self._closed.is_set()

    def shutdown(self) -> None:
        self._closed.set()

    def switchable(self, agent: str) -> bool:
        return agent in {*_ACCOUNT_AGENTS, "DeepSeek"} and not TEST_MODE

    def _check_open(self) -> None:
        if self._closed.is_set():
            raise RuntimeError("Dispatch is shutting down")

    def _running(self, agent: str) -> List[Dict[str, Any]]:
        runner = self._runner()
        if runner is None:
            return []
        return [run for run in runner.list() if run["agent"] == agent and run["state"] == "running"]

    def _stop_runs(self, rows: List[Dict[str, Any]], reason: str) -> None:
        runner = self._runner()
        if runner is None:
            return
        for row in rows:
            try:
                runner.interrupt(row["id"], reason=reason)
            except Exception:  # noqa: BLE001 - 恰好自己结束了也算停下
                pass
        deadline = time.monotonic() + _STOP_WAIT_SECONDS
        for row in rows:
            while runner.get(row["id"])["state"] == "running":
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"运行 {row['id']} 没有及时停下")
                time.sleep(0.05)

    # 切换时在持有准入锁的情况下读取目标账号：受影响的运行必须先冻结，再核实目标，
    # 否则两者之间启动的运行会逃过停止名单。
    @_account_admission
    def switch_account(self, agent, account, confirmed=None):
        self._check_open()
        agent = canonical_agent_name(agent)
        if agent not in _ACCOUNT_AGENTS:
            raise ValueError(f"{agent} 不支持切换账号")
        if account not in self.accounts.saved_accounts(agent):
            raise KeyError(account)
        affected_runs = self._running(agent)
        affected = [[row["id"], row["turn_index"]] for row in affected_runs]
        before = self.accounts.active(agent)
        slot = self.accounts.antigravity_slot() if agent == "Antigravity" else None
        # 确认还绑定了本机原生登录槽：自上次查看后换过登录就必须重读，而不是覆盖。
        preview = {"agent": agent, "active": before, "account": account, "affected": affected,
                   "slot_digest": slot["digest"] if slot else "",
                   "slot_source": slot["source"] if slot else ""}
        if confirmed != preview:
            return {"switched": False, **preview}
        if before != account:
            if agent == "Codex":
                status = self.accounts.status("Codex", account, refresh=True)
                if not status.get("identity"):
                    raise ValueError("请先完成目标账号的 Codex 浏览器登录")
                identity = status["identity"]
            else:
                identity = ""
            self._stop_runs(affected_runs, "切换账号，运行已停止")
            if agent == "Codex":
                self.accounts.activate(account, identity)
            else:
                self.accounts.antigravity_activate(account, preview["slot_digest"])
                # 这次读数属于刚离开槽位的登录。
                self.accounts.cache.pop(("Antigravity", ""), None)
            self.accounts.set_active(agent, account)
        return {"switched": True, **preview, "active": account}

    # 切换 DeepSeek 计费平台与切换账号同一契约：同样冻结、同样的停止名单、同样的确认形状。
    @_account_admission
    def switch_endpoint(self, profile, confirmed=None):
        self._check_open()
        if profile not in self.endpoints.profiles():
            raise KeyError(profile)
        # 适配器无法路由的平台会让之后每次派单都没有可用来源，所以它根本不能成为生效平台。
        if not self.endpoints.executable(profile):
            raise ValueError("该平台未接入本机执行，不能设为生效平台")
        affected_runs = self._running("DeepSeek")
        affected = [[row["id"], row["turn_index"]] for row in affected_runs]
        before = self.endpoints.active()
        preview = {"agent": "DeepSeek", "active": before, "account": profile,
                   "affected": affected, "slot_digest": "", "slot_source": ""}
        if confirmed != preview:
            return {"switched": False, **preview}
        if before != profile:
            self._stop_runs(affected_runs, "切换平台，运行已停止")
            self.endpoints.set_active(profile)
        return {"switched": True, **preview, "active": profile}
