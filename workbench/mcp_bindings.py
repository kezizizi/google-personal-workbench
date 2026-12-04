"""装配工作台 MCP 到各本机助手的自有配置。

工作台只维护一份 MCP 客户端配置（``workbench_mcp.mcp_client_config``）；本模块把它写进
指定助手的配置文件，使该助手被派单时能直接调用工作台工具，而不必手工复制片段。
每次写入前留一份带时间戳的备份，且只增删 ``personal-workbench`` 这一条服务器，
其余服务器、注释与顺序保持不变。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent_catalog import AGENT_CATALOG, canonical_agent_name
from workbench_mcp import mcp_client_config

SERVER_NAME = "personal-workbench"
MAX_BACKUPS = 3
_SECTION = re.compile(r"^\[\[?\s*mcp_servers\.personal-workbench(?:\.[^\]\s]*)?\s*\]\]?$")


def _config_targets() -> Dict[str, Dict[str, Any]]:
    """每个助手读取 MCP 服务器的配置文件位置与格式。"""
    home = Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    return {
        "Codex": {"format": "toml", "path": codex_home / "config.toml"},
        "Claude": {"format": "json", "path": home / ".claude.json"},
        "Gemini": {"format": "json", "path": home / ".gemini" / "settings.json"},
        "Cursor": {"format": "json", "path": home / ".cursor" / "mcp.json"},
    }


def server_payload() -> Dict[str, Any]:
    """工作台 MCP 服务器的标准客户端条目（命令、参数与环境）。"""
    payload = (mcp_client_config().get("mcpServers") or {}).get(SERVER_NAME)
    if not isinstance(payload, dict) or not payload:
        raise ValueError("工作台 MCP 客户端配置不可用")
    return payload


def binding_status(targets: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """按 Agent Catalog 顺序报告每个助手能否装配、配置文件在哪、当前是否已装配。"""
    targets = targets if targets is not None else _config_targets()
    rows: List[Dict[str, Any]] = []
    for item in sorted(AGENT_CATALOG, key=lambda entry: entry["order"]):
        name = item["name"]
        target = targets.get(name)
        if not target:
            continue
        path = Path(target["path"])
        exists = path.is_file()
        available = exists or path.parent.is_dir()
        rows.append({
            "agent": name,
            "format": target["format"],
            "path": str(path),
            "available": available,
            "installed": available and _is_installed(path, target["format"]),
            "note": "" if available else f"未检测到 {name} 的配置目录 {path.parent}",
        })
    return rows


def set_binding(agent: str, enabled: bool, targets: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """给指定的一个助手装配或卸载工作台 MCP 条目，返回该助手的最新状态行。"""
    targets = targets if targets is not None else _config_targets()
    name = canonical_agent_name(agent)
    target = targets.get(name)
    if not target:
        raise ValueError(f"{name or '该助手'}不支持装配 MCP 能力，可装配的是：{'、'.join(targets)}")
    path = Path(target["path"])
    if not path.is_file() and not path.parent.is_dir():
        raise ValueError(f"未检测到 {name} 的配置目录 {path.parent}，请先安装并启动一次该助手")
    changed = _write(path, target["format"], server_payload(), enabled)
    row = next((entry for entry in binding_status(targets) if entry["agent"] == name), None) or {
        "agent": name, "format": target["format"], "path": str(path),
        "available": True, "installed": enabled, "note": "",
    }
    return {**row, "changed": changed}


def agent_prompt() -> str:
    """给任意 Agent 的提示词：让它按自己的方式接上工作台 MCP，路径按本机实际解析。"""
    from config import PROJECTS_JSON

    payload = server_payload()
    command = str(payload.get("command") or "")
    args = [str(arg) for arg in (payload.get("args") or [])]
    env = {str(key): str(value) for key, value in (payload.get("env") or {}).items()}
    env_lines = "\n".join(f"  {key}={value}" for key, value in env.items()) or "  无"
    env_inline = ", ".join(f"{key}: '{value}'" for key, value in env.items())
    bundle = Path.home() / "dsh-workbench-mcp"
    reference = (
        f"- 已有同样用途的配置型 bundle 可参考（DSH 场景）：{bundle}\n"
        if (bundle / "cordis.patch.yml").is_file() else ""
    )
    return f"""任务：把「谷歌个人工作台」的 MCP 服务器接进你自己（不管你跑在哪个 CLI 或 IDE 里），
接完你要能列出工作台的行动卡片。验收标准是你能调用到工作台工具并读到真实卡片，
不是"配置看起来对了"。

【服务器事实（本机已核实，直接用，不要猜）】
- 服务器名建议：personal-workbench
- 传输方式：stdio
- 启动命令：{command}
- 启动参数：{_py_literal(args)}
- 环境变量：
{env_lines}
- 数据文件：{PROJECTS_JSON}（工具直接读它，不依赖工作台 REST 后端是否在跑）
- 它提供 4 个工具：list_action_cards / get_dispatch_context / patch_action_step / append_card_progress
  工具名会按你自己的命名规则带前缀（例如 mcp__personal-workbench__list_action_cards、
  personal-workbench.list_action_cards），能调用到其中一个就是接通了。
{reference}
【按你是谁这样加】
- Codex CLI：写 ~/.codex/config.toml，加 [mcp_servers.personal-workbench] 与
  [mcp_servers.personal-workbench.env] 两张表，command/args/env 用上面的值；已有表一律原样保留。
- Claude Code：claude mcp add --transport stdio personal-workbench -- <command> <args...>，
  或改 ~/.claude.json 里的 mcpServers。
- Gemini CLI：改 ~/.gemini/settings.json 里的 mcpServers。
- Cursor：改 ~/.cursor/mcp.json 里的 mcpServers。
- DeepSeek Harness / DSH：先加载 dsh-doc 技能读 references/mcp-bundle.md，做一个配置型 bundle
  （package.json + cordis.patch.yml，patch 里 insert @deepseek-ai/dsh-mcp-client，serverName: workbench，
  transport: stdio，command: {command}，args: {_py_literal(args)}，
  env: {{{env_inline}}}，startupTimeoutMs: 60000，failOnStartupError: true），
  再用 plugin_manager 的 install_bundle 装进当前 profile；也可以直接在「设置 → MCP 服务器」里加同一条目。
  不要手改 profile 的 package.json 或 cordis.patch.yml，不要在 $DSH_HOME 下建包。
- 其它助手：按你自己的 MCP 配置格式加一条 stdio 服务器，字段就用上面的 command / args / env。

【通用约束】
1. 先看现状：如果你已经有这个服务器或工作台相关工具，直接跳到第 3 步验证，
   不要装第二份，也不要换个名字重复装。
2. 只新增这一条服务器：不要删改任何已有服务器，写配置文件前先备份。
3. 验证只读：调用一次"列出行动卡片"的工具，把返回的卡片 id 与名称贴给我。
   绝对不要调用 patch_action_step 或 append_card_progress 改任何卡片。
4. 汇报：你改了哪个文件（绝对路径）、加的条目长什么样、连接与工具是否可用、第 3 步的真实返回。
   失败就停在那里说清报错与下一步，不要改用 HTTP 接口或直接读 JSON 文件来冒充 MCP 已接通。

【边界】
- 路径若与本机实际不符（工作台换过目录、解释器升级了），以你实测到的为准，
  并在汇报里列出你改了哪几处。
- 不要改工作台的任何数据文件，不要停掉或重启正在运行的工作台后端，不要动 Google 同步配置。"""


def _py_literal(values: List[str]) -> str:
    """单引号字面量按原文输出，路径里的反斜杠不再二次转义，粘进 YAML/TOML 才是对的。"""
    items: List[str] = []
    for value in values:
        if "'" not in value:
            items.append("'" + value + "'")
        else:
            items.append('"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"')
    return "[" + ", ".join(items) + "]"


def _is_installed(path: Path, fmt: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if fmt == "toml":
        return any(_SECTION.match(line.strip()) for line in text.splitlines())
    try:
        doc = json.loads(text) if text.strip() else {}
    except ValueError:
        return False
    servers = doc.get("mcpServers") if isinstance(doc, dict) else None
    return isinstance(servers, dict) and SERVER_NAME in servers


def _write(path: Path, fmt: str, payload: Dict[str, Any], enabled: bool) -> bool:
    """写入目标配置；内容无变化时不动文件，返回是否有实际改动。"""
    original = ""
    if path.is_file():
        # newline="" 读原文，才能按目标文件自己的换行符写回。
        with path.open("r", encoding="utf-8", newline="") as handle:
            original = handle.read()
    if fmt == "toml":
        updated = _apply_toml(original, payload) if enabled else _strip_toml(original)
    else:
        updated = _apply_json(original, payload, enabled)
    if updated == original:
        return False
    if path.is_file():
        _backup(path)
    _write_text(path, updated)
    return True


def _backup(path: Path) -> None:
    """留一份可回滚的备份；同一秒内的连续写入不会互相覆盖，最多保留 MAX_BACKUPS 份。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.bak-mcp-{stamp}")
    index = 1
    while target.exists():
        index += 1
        target = path.with_name(f"{path.name}.bak-mcp-{stamp}-{index}")
    shutil.copy2(path, target)
    stale = sorted(path.parent.glob(f"{path.name}.bak-mcp-*"), key=lambda item: item.stat().st_mtime)
    for extra in stale[:-MAX_BACKUPS]:
        extra.unlink(missing_ok=True)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.mcp-tmp")
    try:
        # newline="" 保证未改动的行按原文换行符落盘，不会把整份配置改成 CRLF。
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _apply_json(original: str, payload: Dict[str, Any], enabled: bool) -> str:
    doc = json.loads(original) if original.strip() else {}
    if not isinstance(doc, dict):
        raise ValueError("目标配置文件不是 JSON 对象，未改动")
    servers = doc.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    if enabled:
        servers[SERVER_NAME] = payload
        doc["mcpServers"] = servers
    else:
        servers.pop(SERVER_NAME, None)
        if servers:
            doc["mcpServers"] = servers
        else:
            doc.pop("mcpServers", None)
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _strip_toml(text: str) -> str:
    """删掉 ``[mcp_servers.personal-workbench]`` 及其子表，其余内容逐行保留。"""
    newline = "\r\n" if "\r\n" in text else "\n"
    kept: List[str] = []
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        if _SECTION.match(stripped):
            skipping = True
            continue
        if skipping:
            if stripped.startswith("["):
                skipping = False
            else:
                continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    return newline.join(kept) + newline if kept else ""


def _apply_toml(original: str, payload: Dict[str, Any]) -> str:
    newline = "\r\n" if "\r\n" in original else "\n"
    body = _strip_toml(original)
    block = newline.join(_toml_block(payload)) + newline
    if not body:
        return block
    return body + newline + block


def _toml_block(payload: Dict[str, Any]) -> List[str]:
    lines = [f"[mcp_servers.{SERVER_NAME}]", f"command = {_toml_str(payload.get('command') or '')}"]
    args = payload.get("args") or []
    if args:
        lines.append("args = [" + ", ".join(_toml_str(str(arg)) for arg in args) + "]")
    lines.append("startup_timeout_sec = 60")
    env = payload.get("env") or {}
    if env:
        lines.append("")
        lines.append(f"[mcp_servers.{SERVER_NAME}.env]")
        lines.extend(f"{key} = {_toml_str(str(env[key]))}" for key in sorted(env))
    return lines


def _toml_str(value: str) -> str:
    # 单引号字面量不处理转义，Windows 路径最安全；含单引号时才退回基本字符串。
    if "'" not in value:
        return "'" + value + "'"
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
