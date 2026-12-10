"""助手连接（ADR 0039）：把工作台 MCP 一键装进外部助手自己的配置，并带上该助手的长期令牌。

只在用户点击时才写助手的配置文件；写之前先备份（备份里的长期令牌已换成占位符），只改工作台自己的那一个条目，
其余条目、注释与顺序原样保留。四个助手各有自己的配置格式：
  Claude        ~/.claude.json 里顶层的 mcpServers（JSON）
  Codex         $CODEX_HOME/config.toml 里的 [mcp_servers.workbench_manual] 表（TOML）
  Antigravity   ~/.gemini/config/mcp_config.json 里的 mcpServers（JSON）
  DeepSeek      $DSH_HOME/cordis.patch.yml 里由工作台管理的一段标记块（YAML 补丁层）
令牌明文只出现在写进配置的那一次；工作台只存哈希，界面、日志、诊断页和备份里都没有明文。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import workbench_tool_client as tool_client
from agent_catalog import AGENT_CATALOG
from config import LOGGER, PORT, TEST_MODE
from standing_grants import (
    default_standing_grants,
    looks_like_token,
    new_token,
    redact_tokens,
)
from workbench_tools import SCOPE_MANUAL, mcp_tool_list

ENV_ROOT = "WORKBENCH_ASSISTANT_CONFIG_ROOT"
ENV_REVISION = "WORKBENCH_MCP_REVISION"
# 装进助手配置的这一条另取名字：每次派单注入的叫 workbench，重名会让派单里的助手同时看到两个同名服务器（Codex 还会合并两者的 env）。
SERVER_NAME = "workbench_manual"
LEGACY_NAME = "personal-workbench"
DSH_SERVER_NAME = SERVER_NAME
DSH_ENTRY_ID = "workbench-mcp-manual"
DSH_BEGIN = "# >>> 个人工作台·助手连接（由工作台管理，请勿手改）>>>"
DSH_END = "# <<< 个人工作台·助手连接 <<<"
MAX_BACKUPS = 3
HANDSHAKE_TIMEOUT = 15
ACTIONS = ("install", "remove", "remove_legacy", "revoke", "regenerate")
_WRITE_LOCK = threading.RLock()


class AssistantConnectionError(Exception):  # 消息是给用户看的中文，不含配置内容
    def __init__(self, message: str, status: int = 400):
        super().__init__(redact_tokens(message))
        self.status = status


# ---------------------------------------------------------------- 配置位置


def _agent_names() -> Dict[str, str]:
    return {item["id"]: item["name"] for item in AGENT_CATALOG}


def sandboxed() -> bool:
    """是否指定了假配置根目录（只有测试用）。"""
    return bool(os.environ.get(ENV_ROOT, "").strip())


def _roots() -> Optional[Dict[str, Path]]:
    """各助手配置文件的位置。隔离测试实例必须指定 WORKBENCH_ASSISTANT_CONFIG_ROOT，否则不碰任何配置；
    指定了根目录时一律在根目录之下，绝不回落到真实的用户目录。"""
    override = os.environ.get(ENV_ROOT, "").strip()
    if override:
        home = Path(override)
        codex, dsh, claude_dir = home / ".codex", home / ".dsh", home
    elif TEST_MODE:
        return None
    else:
        home = Path.home()
        codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
        dsh = Path(os.environ.get("DSH_HOME") or home / ".dsh")
        claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home)
    return {
        "home": home,
        "claude": claude_dir / ".claude.json",
        "codex": codex / "config.toml",
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "deepseek": dsh / "cordis.patch.yml",
        # 判断"装过这个助手"的依据：配置文件本身，或它的数据目录（Claude 的配置直接放在主目录，不能拿主目录当证据）。
        "claude_probe": claude_dir / ".claude.json",
        "codex_probe": codex,
        "antigravity_probe": home / ".gemini",
        "deepseek_probe": dsh,
    }


FORMATS = {"claude": "json", "codex": "toml", "antigravity": "json", "deepseek": "yaml"}


def tool_revision() -> str:
    """当前工具表的指纹；工具新增、改名或改了参数后变化，已装条目据此显示"版本落后"。"""
    payload = json.dumps(mcp_tool_list([SCOPE_MANUAL]), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def expected_entry(agent: str, token: str = "") -> Dict[str, Any]:
    """工作台想让这个助手配置里有的那一条：用工作台自己的 Python 与当前安装路径。"""
    spec = tool_client.mcp_server_spec(token, PORT, [SCOPE_MANUAL])
    env = {**spec["env"], ENV_REVISION: tool_revision()}
    entry: Dict[str, Any] = {"command": spec["command"], "args": list(spec["args"]), "env": env}
    if agent == "claude":
        entry = {"type": "stdio", **entry}
    return entry


# ---------------------------------------------------------------- 读


def _read(path: Path) -> Optional[str]:
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise AssistantConnectionError("读不了这个助手的配置文件，请确认文件没有被占用") from exc


def _strip_bom(text: str) -> tuple[str, str]:
    return ("﻿", text[1:]) if text.startswith("﻿") else ("", text)


def _json_doc(text: Optional[str]) -> Dict[str, Any]:
    if text is None or not text.strip():
        return {}
    try:
        doc = json.loads(_strip_bom(text)[1])
    except ValueError as exc:
        raise AssistantConnectionError("配置文件不是有效的 JSON，工作台没有改动它") from exc
    if not isinstance(doc, dict):
        raise AssistantConnectionError("配置文件的顶层不是 JSON 对象，工作台没有改动它")
    return doc


def _toml_doc(text: Optional[str]) -> Dict[str, Any]:
    if text is None or not text.strip():
        return {}
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise AssistantConnectionError("配置文件不是有效的 TOML，工作台没有改动它") from exc


def _dsh_block_span(text: str) -> Optional[tuple[int, int]]:
    start = text.find(DSH_BEGIN)
    if start < 0:
        return None
    end = text.find(DSH_END, start)
    if end < 0:
        raise AssistantConnectionError("DeepSeek 配置里的工作台标记块不完整，工作台没有改动它")
    return start, end + len(DSH_END)


def _dsh_entry(text: Optional[str]) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    span = _dsh_block_span(text)
    if span is None:
        return None
    match = re.search(r"^\s*config:\s*(\{.*\})\s*$", text[span[0]:span[1]], re.M)
    if not match:
        raise AssistantConnectionError("DeepSeek 配置里的工作台标记块无法识别")
    try:
        config = json.loads(match.group(1))
    except ValueError as exc:
        raise AssistantConnectionError("DeepSeek 配置里的工作台标记块无法识别") from exc
    return {"command": config.get("command"), "args": config.get("args"), "env": config.get("env")}


def _entry_of(agent: str, text: Optional[str], name: str = SERVER_NAME) -> Optional[Dict[str, Any]]:
    fmt = FORMATS[agent]
    if fmt == "json":
        servers = _json_doc(text).get("mcpServers")
        found = servers.get(name) if isinstance(servers, dict) else None
    elif fmt == "toml":
        servers = _toml_doc(text).get("mcp_servers")
        found = servers.get(name) if isinstance(servers, dict) else None
    else:
        found = _dsh_entry(text) if name == SERVER_NAME else None
    return found if isinstance(found, dict) else None


# ---------------------------------------------------------------- 写


def _toml_quote(value: str) -> str:
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    return json.dumps(value, ensure_ascii=False)


def _toml_header(name: str) -> "re.Pattern[str]":
    quoted = re.escape(name)
    return re.compile(rf"""^\s*\[\s*mcp_servers\s*\.\s*(?:"{quoted}"|'{quoted}'|{quoted})\s*(?:\.[^\]]*)?\]\s*(?:#.*)?$""")


def _strip_toml(text: str, name: str) -> str:
    """删掉 [mcp_servers.<name>] 及其子表，其余内容逐行保留。"""
    header = _toml_header(name)
    kept: List[str] = []
    skipping = False
    for line in text.splitlines(keepends=True):
        if header.match(line.rstrip("\r\n")):
            skipping = True
            continue
        if skipping:
            if line.strip().startswith("["):
                skipping = False
            else:
                continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    return "".join(kept)


def _toml_block(entry: Dict[str, Any], newline: str) -> str:
    lines = [f"[mcp_servers.{SERVER_NAME}]", f"command = {_toml_quote(str(entry['command']))}",
             "args = [" + ", ".join(_toml_quote(str(arg)) for arg in entry["args"]) + "]",
             "startup_timeout_sec = 60", "", f"[mcp_servers.{SERVER_NAME}.env]"]
    lines += [f"{key} = {_toml_quote(str(value))}" for key, value in sorted(entry["env"].items())]
    return newline.join(lines) + newline


def _without(doc: Dict[str, Any], key: str, name: str) -> Dict[str, Any]:
    doc = copy.deepcopy(doc)
    table = doc.get(key)
    if isinstance(table, dict):
        table.pop(name, None)
        if not table:
            doc.pop(key)
    return doc


def _set_toml(text: str, entry: Optional[Dict[str, Any]], name: str) -> str:
    original = _toml_doc(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    body = _strip_toml(text, name)
    updated = body
    if entry is not None:
        block = _toml_block(entry, newline)
        updated = (body + newline + newline + block) if body else block
    elif body:
        updated = body + newline
    after = _toml_doc(updated)
    found = (after.get("mcp_servers") or {}).get(name)
    ok = _without(original, "mcp_servers", name) == _without(after, "mcp_servers", name)
    if entry is None:
        ok = ok and found is None
    else:
        ok = ok and isinstance(found, dict) and found.get("command") == entry["command"] \
            and found.get("args") == entry["args"] and found.get("env") == entry["env"]
    if not ok:
        raise AssistantConnectionError("这个 TOML 配置的写法工作台无法安全修改（例如工作台条目写成了行内表），没有改动它")
    return updated


def _set_json(text: str, entry: Optional[Dict[str, Any]], name: str) -> str:
    doc = _json_doc(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    bom = _strip_bom(text)[0] if text else ""
    servers = doc.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        raise AssistantConnectionError("配置文件里的 mcpServers 不是对象，工作台没有改动它")
    servers = dict(servers or {})
    if entry is None:
        servers.pop(name, None)
    else:
        servers[name] = entry
    if servers or "mcpServers" in doc:
        doc["mcpServers"] = servers
    return bom + json.dumps(doc, indent=2, ensure_ascii=False).replace("\n", newline) + newline


def _dsh_block(entry: Dict[str, Any], newline: str) -> str:
    config = {"serverName": DSH_SERVER_NAME, "transport": "stdio", "command": entry["command"],
              "args": entry["args"], "env": entry["env"], "startupTimeoutMs": 60000, "failOnStartupError": False}
    lines = [DSH_BEGIN, "- insert:", f"    - id: {DSH_ENTRY_ID}", "      name: '@deepseek-ai/dsh-mcp-client'",
             "      config: " + json.dumps(config, ensure_ascii=True), DSH_END]
    return newline.join(lines) + newline


def _set_yaml(text: str, entry: Optional[Dict[str, Any]], name: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    span = _dsh_block_span(text)
    rest = text if span is None else text[:span[0]] + text[span[1]:].lstrip("\r\n")
    if f"id: {DSH_ENTRY_ID}" in rest:
        raise AssistantConnectionError("DeepSeek 配置里已有手写的同名条目，工作台没有改动它；请先自行删除")
    meaningful = [line for line in rest.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if meaningful and meaningful != ["[]"] and not meaningful[0].lstrip().startswith("- "):
        raise AssistantConnectionError("DeepSeek 的补丁层不是列表写法，工作台无法安全修改，没有改动它")
    if meaningful == ["[]"]:
        rest = "".join(line for line in rest.splitlines(keepends=True) if line.strip() != "[]")
    rest = rest.rstrip()
    if entry is None:
        return (rest + newline) if rest else ""
    return (rest + newline + newline if rest else "") + _dsh_block(entry, newline)


def _apply(agent: str, text: str, entry: Optional[Dict[str, Any]], name: str = SERVER_NAME) -> str:
    fmt = FORMATS[agent]
    if entry is None and _entry_of(agent, text, name) is None:
        return text  # 没有要删的东西：文件一个字节都不动
    if fmt == "json":
        return _set_json(text, entry, name)
    if fmt == "toml":
        return _set_toml(text, entry, name)
    return _set_yaml(text, entry, name)


def _restrict(path: Path) -> bool:
    """写完后尽量把文件收紧到仅当前用户可读写；做不到也不影响写入结果。"""
    try:
        if os.name == "nt":
            import getpass

            user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".lstrip("\\")
            flags = subprocess.CREATE_NO_WINDOW
            # 先确认能授权给当前用户，成功了才去掉继承的权限，免得失败时留下谁都读不了的文件。
            granted = subprocess.run(["icacls", str(path), "/grant:r", f"{user}:(F)"],
                                     capture_output=True, timeout=15, creationflags=flags)
            if granted.returncode != 0:
                return False
            done = subprocess.run(["icacls", str(path), "/inheritance:r"], capture_output=True, timeout=15,
                                  creationflags=flags)
            return done.returncode == 0
        os.chmod(path, 0o600)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _backup(path: Path, original: str) -> None:
    """留一份可回滚的备份；其中的长期令牌换成占位符，备份里没有明文。同一秒的连续写入不会互相覆盖。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.bak-workbench-{stamp}")
    index = 1
    while target.exists():
        index += 1
        target = path.with_name(f"{path.name}.bak-workbench-{stamp}-{index}")
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(redact_tokens(original))
    _restrict(target)
    stale = sorted(path.parent.glob(f"{path.name}.bak-workbench-*"), key=lambda item: item.stat().st_mtime)
    for extra in stale[:-MAX_BACKUPS]:
        extra.unlink(missing_ok=True)


def _mutate(path: Path, build: Callable[[str], str]) -> Dict[str, Any]:
    """读—改—写。写之前确认文件没被别的程序（例如正在运行的助手）改过，改过就重来。"""
    with _WRITE_LOCK:
        for _ in range(3):
            original = _read(path)
            updated = build(original or "")
            if updated == (original or ""):
                return {"changed": False, "backup": False, "restricted": True}
            backed_up = original is not None
            if backed_up:
                _backup(path, original)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.name}.{os.getpid()}.workbench-tmp")
            try:
                # 先建出一个只有当前用户可读写的空文件，再写入内容：令牌明文从不落在权限宽松的文件里。
                os.close(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                restricted = _restrict(temporary)
                with temporary.open("w", encoding="utf-8", newline="") as handle:
                    handle.write(updated)
                if _read(path) != original:
                    continue
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            return {"changed": True, "backup": backed_up, "restricted": restricted}
    raise AssistantConnectionError("配置文件正在被别的程序修改，请稍后再试", 409)


# ---------------------------------------------------------------- MCP 握手


def handshake(entry: Dict[str, Any]) -> Dict[str, Any]:
    """按条目里写的命令真的启动一次 MCP 服务器，做 initialize 与 tools/list；不需要工作台在运行。"""
    command, args = entry.get("command"), entry.get("args")
    if not isinstance(command, str) or not isinstance(args, list):
        return {"ok": False, "tool_count": 0, "error": "条目里没有可运行的命令"}
    env = {**os.environ, **{str(k): str(v) for k, v in (entry.get("env") or {}).items()}}
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "workbench", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    payload = "".join(json.dumps(item) + "\n" for item in requests)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        done = subprocess.run([command, *map(str, args)], input=payload, capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=HANDSHAKE_TIMEOUT, creationflags=flags)
    except subprocess.TimeoutExpired:
        return {"ok": False, "tool_count": 0, "error": "握手超时"}
    except (OSError, ValueError):
        return {"ok": False, "tool_count": 0, "error": "无法启动条目里的命令"}
    tools: List[Any] = []
    for line in done.stdout.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") == 2:
            tools = (message.get("result") or {}).get("tools") or []
    if not tools:
        return {"ok": False, "tool_count": 0, "error": "服务器没有返回工具列表"}
    return {"ok": True, "tool_count": len(tools), "error": ""}


# ---------------------------------------------------------------- 状态


def _token_of(entry: Optional[Dict[str, Any]]) -> str:
    env = (entry or {}).get("env")
    token = env.get(tool_client.ENV_TOKEN) if isinstance(env, dict) else ""
    return token if looks_like_token(token) else ""


def _launcher_missing(entry: Dict[str, Any]) -> List[str]:
    problems = []
    command = entry.get("command")
    if not isinstance(command, str) or not (Path(command).is_file() or shutil.which(command)):
        problems.append("命令找不到（Python 或程序已被移动、卸载）")
    for arg in entry.get("args") or []:
        if isinstance(arg, str) and arg.lower().endswith(".py") and not Path(arg).is_file():
            problems.append("工作台的程序文件找不到（工作台可能已移动或升级）")
    return problems


def _differences(agent: str, entry: Dict[str, Any]) -> List[str]:
    want = expected_entry(agent)
    env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    reasons = []
    if entry.get("command") != want["command"] or entry.get("args") != want["args"]:
        reasons.append("命令或程序路径和当前工作台不一致")
    if str(env.get(tool_client.ENV_PORT)) != str(PORT):
        reasons.append("端口和当前工作台不一致")
    if env.get(tool_client.ENV_SCOPES) != SCOPE_MANUAL:
        reasons.append("授权范围需要更新")
    if env.get(ENV_REVISION) != tool_revision():
        reasons.append("工具表已升级，已装的版本落后")
    return reasons


def _row(agent: str, roots: Dict[str, Path], *, probe: bool = True) -> Dict[str, Any]:
    path = roots[agent]
    row: Dict[str, Any] = {
        "id": agent, "name": _agent_names().get(agent, agent), "config_path": str(path),
        "format": FORMATS[agent], "state": "not_installed", "issues": [], "legacy": False, "handshake": None,
        "token": default_standing_grants().status(agent), "available": True,
    }
    if not path.is_file() and not roots[f"{agent}_probe"].is_dir():
        return {**row, "state": "unavailable", "available": False,
                "issues": ["没有找到这个助手的配置目录，请先安装并启动一次该助手"]}
    try:
        text = _read(path)
        entry = _entry_of(agent, text)
        row["legacy"] = _entry_of(agent, text, LEGACY_NAME) is not None
    except AssistantConnectionError as exc:
        return {**row, "state": "broken", "issues": [str(exc)], "unreadable": True}
    if entry is None:
        return row
    broken = _launcher_missing(entry)
    if probe and not broken:
        row["handshake"] = handshake(entry)
        if not row["handshake"]["ok"]:
            broken.append("握手失败：" + row["handshake"]["error"])
    stale = _differences(agent, entry)
    token = _token_of(entry)
    if not token:
        stale.append("条目里没有长期令牌")
    elif not default_standing_grants().is_active(agent, token):
        stale.append("条目里的令牌已撤销或不是工作台签发的")
    row["issues"] = [*broken, *stale]
    row["state"] = "broken" if broken else "outdated" if stale else "current"
    return row


def overview() -> Dict[str, Any]:
    roots = _roots()
    if roots is None:
        return {"enabled": False, "reason": "隔离测试实例不读取本机助手的配置", "revision": tool_revision(), "agents": []}
    return {"enabled": True, "reason": "", "revision": tool_revision(),
            "agents": [_row(agent, roots) for agent in FORMATS]}


# ---------------------------------------------------------------- 动作


def perform(agent: str, action: str, *, regenerate: bool = False) -> Dict[str, Any]:
    """安装/更新、移除、移除遗留条目、撤销令牌、重新生成。返回该助手的最新状态与本次动作的结果。"""
    roots = _roots()
    if roots is None:
        raise AssistantConnectionError("隔离测试实例不改本机助手的配置", 403)
    if agent not in FORMATS:
        raise AssistantConnectionError("不支持这个助手")
    if action not in ACTIONS:
        raise AssistantConnectionError("不支持这个操作")
    with _WRITE_LOCK:  # 决定令牌、写文件、登记哈希是一个整体，双击或两个页面同时点不会让配置和账本对不上
        return _perform(agent, action, regenerate, roots)


def _perform(agent: str, action: str, regenerate: bool, roots: Dict[str, Path]) -> Dict[str, Any]:
    path = roots[agent]
    standing = default_standing_grants()
    outcome: Dict[str, Any] = {"changed": False, "backup": False, "restricted": True}
    handshake_result = None
    if action in {"install", "regenerate"}:
        if not path.is_file() and not roots[f"{agent}_probe"].is_dir():
            raise AssistantConnectionError("没有找到这个助手的配置目录，请先安装并启动一次该助手")
        current = _entry_of(agent, _read(path))
        token = _token_of(current)
        # 更新沿用原令牌（明文只在配置文件里，所以从旧条目读出来核对哈希）；核对不过或要求重新生成才换新的。
        if action == "regenerate" or regenerate or not standing.is_active(agent, token):
            token = new_token()
        entry = expected_entry(agent, token)
        outcome = _mutate(path, lambda text: _apply(agent, text, entry))
        if not standing.is_active(agent, token):
            standing.register(agent, token)
        handshake_result = handshake(entry)
    elif action == "remove":
        outcome = _mutate(path, lambda text: _apply(agent, text, None)) if path.is_file() else outcome
        standing.revoke(agent)  # 移除条目时一并撤销令牌
    elif action == "remove_legacy":
        if FORMATS[agent] == "yaml":
            raise AssistantConnectionError("这个助手没有旧版遗留条目")
        outcome = _mutate(path, lambda text: _apply(agent, text, None, LEGACY_NAME)) if path.is_file() else outcome
    else:  # revoke
        standing.revoke(agent)
    LOGGER.info("Assistant connection %s: %s (changed=%s)", agent, action, outcome["changed"])
    row = _row(agent, roots, probe=False)
    return {"agent": row, "action": action, "handshake": handshake_result, **outcome}
