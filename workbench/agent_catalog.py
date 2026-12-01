"""Single source of truth (SSOT) for execution assistants, aliases, and capabilities."""

from __future__ import annotations

from typing import Any, Dict, List, Set


AGENT_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "codex",
        "name": "Codex",
        "order": 1,
        "orca_order": 0,
        "settings_key": "Codex CLI",
        "aliases": ["Codex CLI", "codex"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["codex"],
        "orca_id": "codex",
        "orca_cli_hint": "",
        "capability_brief": "本机代码工程与终端自动化执行：可直接读写工作区原路径文件、运行测试与命令，支持 Git 仓库与普通目录。",
    },
    {
        "id": "claude",
        "name": "Claude",
        "order": 6,
        "orca_order": 3,
        "settings_key": "Claude",
        "aliases": ["Claude Code", "claude"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["claude"],
        "orca_id": "claude",
        "orca_cli_hint": "",
        "capability_brief": "Anthropic Claude（含 Claude Code）：适合长文写作、代码审阅、架构设计第二意见与本地工程协作。",
    },
    {
        "id": "gemini",
        "name": "Gemini",
        "order": 9,
        "settings_key": "Gemini CLI",
        "aliases": ["Gemini CLI", "gemini"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["gemini"],
        "orca_id": "",
        "orca_cli_hint": "",
        "capability_brief": "Google Gemini CLI：适合长上下文检索、多模态资料整理、方案推演与代码辅助。",
    },
    {
        "id": "antigravity",
        "name": "Antigravity",
        "order": 0,
        "orca_order": 1,
        "settings_key": "Antigravity",
        "aliases": ["agy", "antigravity"],
        "kind": "ide",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["antigravity", "agy"],
        "orca_id": "antigravity",
        "orca_cli_hint": "",
        "capability_brief": "本机工程与集成中枢：可读写本机文件、执行脚本与本地 Skill、汇总验收并更新卡片进度。",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "order": 5,
        "orca_order": 2,
        "settings_key": "DeepSeek",
        "aliases": ["dsh", "dsh-tui", "deepseek"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["dsh-tui", "dsh"],
        "orca_id": "dsh",
        "orca_cli_hint": "",
        "capability_brief": "DeepSeek Harness / CLI：适合中文整理、脚本编写、数据分析与高性价比批处理任务。",
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "order": 8,
        "orca_order": 4,
        "settings_key": "Cursor",
        "aliases": ["cursor", "cursor-agent"],
        "kind": "ide",
        "default_public": False,
        "selectable_in_settings": True,
        "cli_commands": ["cursor-agent", "cursor"],
        "orca_id": "cursor",
        "orca_cli_hint": "cursor-agent",
        "capability_brief": "Cursor IDE / Agent：适合在工作区内进行多文件代码编辑、重构与交互式调试。",
    },
    {
        "id": "kimi",
        "name": "Kimi",
        "order": 7,
        "orca_order": 5,
        "settings_key": "Kimi",
        "aliases": ["kimi", "kimi-code"],
        "kind": "local_cli",
        "default_public": False,
        "selectable_in_settings": True,
        "cli_commands": ["kimi", "kimi-code"],
        "orca_id": "kimi",
        "orca_cli_hint": "kimi（或 kimi-code）",
        "capability_brief": "Kimi CLI：适合长文档阅读、中文资料整理与代码辅助。",
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy",
        "order": 4,
        "settings_key": "",
        "aliases": ["workbuddy"],
        "kind": "ide",
        "default_public": False,
        "selectable_in_settings": False,
        "cli_commands": [],
        "orca_id": "",
        "orca_cli_hint": "",
        "capability_brief": "本机只读取证与规则化文档/表格执行：可直接读取本机绝对路径文件、调用已安装 Skill 做台账核对与产出。",
    },
    {
        "id": "chatgpt",
        "name": "ChatGPT",
        "order": 2,
        "settings_key": "",
        "aliases": ["chatgpt"],
        "kind": "web",
        "default_public": False,
        "selectable_in_settings": False,
        "cli_commands": [],
        "orca_id": "",
        "orca_cli_hint": "",
        "capability_brief": "网页端对话助手：适合开放式方案讨论、文案润色与手动上传附件分析。",
    },
    {
        "id": "muse",
        "name": "Muse",
        "order": 3,
        "settings_key": "",
        "aliases": ["muse"],
        "kind": "web",
        "default_public": False,
        "selectable_in_settings": False,
        "cli_commands": [],
        "orca_id": "",
        "orca_cli_hint": "",
        "capability_brief": "网页端辅助分析：适合灵感发散与结构化文案草拟。",
    },
]

# Ordered to preserve legacy ALLOWED_AGENTS / ORCA_SUPPORTED_AGENTS precedence.
ALLOWED_AGENTS: List[str] = [
    item["name"] for item in sorted(AGENT_CATALOG, key=lambda item: item["order"])
]
_BY_NAME: Dict[str, Dict[str, Any]] = {item["name"]: item for item in AGENT_CATALOG}

LOCAL_AGENTS: Set[str] = {
    item["name"] for item in AGENT_CATALOG if item["kind"] in {"local_cli", "ide"}
}
WEB_AGENTS: Set[str] = {
    item["name"] for item in AGENT_CATALOG if item["kind"] == "web"
}

ORCA_SUPPORTED_AGENTS: List[str] = [
    item["name"] for item in sorted(
        (item for item in AGENT_CATALOG if item["orca_id"]), key=lambda item: item["orca_order"]
    )
]
ORCA_AGENT_ID_MAP: Dict[str, str] = {
    name: _BY_NAME[name]["orca_id"]
    for name in ORCA_SUPPORTED_AGENTS
    if name in _BY_NAME and _BY_NAME[name].get("orca_id")
}
ORCA_AGENT_CLI_HINTS: Dict[str, str] = {
    name: _BY_NAME[name]["orca_cli_hint"]
    for name in ORCA_SUPPORTED_AGENTS
    if name in _BY_NAME and _BY_NAME[name].get("orca_cli_hint")
}
AGENT_CAPABILITY_BRIEF: Dict[str, str] = {
    item["name"]: item["capability_brief"]
    for item in AGENT_CATALOG
    if item.get("capability_brief")
}

# Onboarding / settings layer keys & aliases
SETTINGS_KEY_ALIASES: Dict[str, str] = {"Claude Code": "Claude"}
PUBLIC_ASSISTANTS: List[str] = [
    item["settings_key"] for item in AGENT_CATALOG if item.get("default_public") and item.get("settings_key")
]
SELECTABLE_ASSISTANTS: Dict[str, str] = {
    item["settings_key"]: item["name"]
    for item in AGENT_CATALOG
    if item.get("selectable_in_settings") and item.get("settings_key")
}
AGENT_COMMANDS: Dict[str, tuple] = {
    (item["settings_key"] or item["name"]): tuple(item["cli_commands"])
    for item in AGENT_CATALOG
    if item.get("cli_commands")
}
AGENT_COMMANDS["Orca"] = ("orca",)

_CANONICAL_LOOKUP: Dict[str, str] = {}
for _item in AGENT_CATALOG:
    _CANONICAL_LOOKUP[_item["name"].lower()] = _item["name"]
    _CANONICAL_LOOKUP[_item["id"].lower()] = _item["name"]
    if _item.get("settings_key"):
        _CANONICAL_LOOKUP[_item["settings_key"].lower()] = _item["name"]
    for _alias in _item.get("aliases") or []:
        _CANONICAL_LOOKUP[str(_alias).lower()] = _item["name"]


def canonical_agent_name(raw: str) -> str:
    """Resolve any display name, settings key, or alias to its canonical agent name."""
    text = str(raw or "").strip()
    if not text:
        return ""
    return _CANONICAL_LOOKUP.get(text.lower(), text)


def assistant_to_agent_map() -> Dict[str, str]:
    """Return mapping from settings/onboarding keys and aliases to canonical agent names."""
    mapping = dict(SELECTABLE_ASSISTANTS)
    mapping["Claude Code"] = "Claude"
    for item in AGENT_CATALOG:
        mapping.setdefault(item["name"], item["name"])
    return mapping


def catalog_for_client() -> List[Dict[str, Any]]:
    """Return a JSON-safe summary of the agent catalog for frontend views."""
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "settings_key": item["settings_key"],
            "aliases": list(item["aliases"]),
            "kind": item["kind"],
            "selectable": bool(item.get("selectable_in_settings")),
            "orca_id": item["orca_id"],
            "capability_brief": item["capability_brief"],
        }
        for item in AGENT_CATALOG
    ]
