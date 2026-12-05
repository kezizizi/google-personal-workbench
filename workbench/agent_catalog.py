"""Single source of truth (SSOT) for execution assistants, aliases, and capabilities."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Set


# Launch options are declared beside each assistant so the HTTP layer, session
# manager and frontend read one SSOT instead of guessing flags per CLI.
#
# An empty `default_model` / `default_effort` means: do not pass the flag and
# let the local CLI configuration decide. In particular, Codex must never be
# forced onto an API-only model such as `gpt-6.2-sol`, which a ChatGPT account
# rejects with HTTP 400. Callers may send any value from `models` / `efforts`.
AGENT_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "codex",
        "name": "Codex",
        "order": 1,
        "settings_key": "Codex CLI",
        "aliases": ["Codex CLI", "codex"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["codex"],
        "pty_command": ["codex", "{prompt}"],
        "structured_chat": True,
        "resume_args": ["resume", "{native_session_id}", "{prompt}"],
        # ChatGPT-account launchable models. API-only slugs (for example
        # `gpt-6.2-sol`) are intentionally absent: Codex rejects them for a
        # ChatGPT login with HTTP 400 before the turn starts.
        "models": ["gpt-6.2-astra", "gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-luna"],
        "default_model": "",
        "efforts": ["low", "medium", "high", "xhigh", "max"],
        "default_effort": "",
        "model_args": ["--model", "{model}"],
        "effort_args": ["-c", "model_reasoning_effort={effort}"],
        "capability_brief": "本机代码工程与终端自动化执行：可直接读写工作区原路径文件、运行测试与命令，支持 Git 仓库与普通目录。",
    },
    {
        "id": "claude",
        "name": "Claude",
        "order": 6,
        "settings_key": "Claude",
        "aliases": ["Claude Code", "claude"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["claude"],
        "pty_command": ["claude", "{prompt}"],
        "resume_args": ["--resume", "{native_session_id}", "{prompt}"],
        "models": ["sonnet", "opus", "haiku"],
        "default_model": "",
        "efforts": ["low", "medium", "high", "xhigh", "max"],
        "default_effort": "",
        "model_args": ["--model", "{model}"],
        "effort_args": ["--effort", "{effort}"],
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
        "models": ["gemini-3.1-pro-preview", "gemini-3-flash-preview", "gemini-3-pro-preview",
                   "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
        "model_args": ["--model", "{model}"],
        "effort_args": [],
        "capability_brief": "Google Gemini CLI：适合长上下文检索、多模态资料整理、方案推演与代码辅助。",
    },
    {
        "id": "antigravity",
        "name": "Antigravity",
        "order": 0,
        "settings_key": "Antigravity",
        "aliases": ["agy", "antigravity"],
        "kind": "ide",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["antigravity", "agy"],
        "structured_chat_commands": ["agy"],
        "structured_chat": True,
        # `agy --model <slug>` selects a model for the session; `agy models`
        # lists the slugs the signed-in account may use. The slug already
        # encodes the reasoning variant, so no separate effort flag is offered.
        "structured_model_supported": True,
        "headless_model_args": ["--model", "{model}"],
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
        "capability_brief": "本机工程与集成中枢：可读写本机文件、执行脚本与本地 Skill、汇总验收并更新卡片进度。",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "order": 5,
        "settings_key": "DeepSeek",
        "aliases": ["dsh", "dsh-tui", "deepseek"],
        "kind": "local_cli",
        "default_public": True,
        "selectable_in_settings": True,
        "cli_commands": ["dsh-tui", "dsh"],
        "structured_chat": True,
        "models": ["deepseek-v4-pro", "deepseek-v4-flash"],
        "structured_model_supported": False,
        "default_model": "",
        "efforts": [],
        "default_effort": "",
        # `dsh-tui run` accepts --model; the interactive TUI launcher does not.
        "model_args": ["--model", "{model}"],
        "pty_model_args": [],
        "effort_args": [],
        "capability_brief": "DeepSeek Harness / CLI：适合中文整理、脚本编写、数据分析与高性价比批处理任务。",
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "order": 8,
        "settings_key": "Cursor",
        "aliases": ["cursor", "cursor-agent"],
        "kind": "ide",
        "default_public": False,
        "selectable_in_settings": True,
        "cli_commands": ["cursor-agent", "cursor"],
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
        "capability_brief": "Cursor IDE / Agent：适合在工作区内进行多文件代码编辑、重构与交互式调试。",
    },
    {
        "id": "kimi",
        "name": "Kimi",
        "order": 7,
        "settings_key": "Kimi",
        "aliases": ["kimi", "kimi-code"],
        "kind": "local_cli",
        "default_public": False,
        "selectable_in_settings": True,
        "cli_commands": ["kimi", "kimi-code"],
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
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
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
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
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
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
        "models": [],
        "default_model": "",
        "efforts": [],
        "default_effort": "",
        "capability_brief": "网页端辅助分析：适合灵感发散与结构化文案草拟。",
    },
]

ALLOWED_AGENTS: List[str] = [
    item["name"] for item in sorted(AGENT_CATALOG, key=lambda item: item["order"])
]

LOCAL_AGENTS: Set[str] = {
    item["name"] for item in AGENT_CATALOG if item["kind"] in {"local_cli", "ide"}
}
CHAT_AGENTS: Set[str] = {item["name"] for item in AGENT_CATALOG if item.get("structured_chat")}
WEB_AGENTS: Set[str] = {
    item["name"] for item in AGENT_CATALOG if item["kind"] == "web"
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
AGENT_STRUCTURED_CHAT_COMMANDS: Dict[str, tuple] = {
    (item["settings_key"] or item["name"]): tuple(item["structured_chat_commands"])
    for item in AGENT_CATALOG
    if item.get("structured_chat_commands")
}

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


def pty_metadata(agent):
    """Return default terminal launch and native resume templates."""
    for item in AGENT_CATALOG:
        if item["name"] == agent:
            return (
                list(item.get("pty_command", item["cli_commands"][:1])),
                list(item.get("resume_args", [])),
            )
    return [], []


def agent_catalog_entry(agent) -> Dict[str, Any]:
    """Return the catalog entry for any canonical name, alias, or settings key."""
    canonical = canonical_agent_name(agent)
    for item in AGENT_CATALOG:
        if item["name"] == canonical:
            return item
    return {}


def agent_option_choices(agent) -> Dict[str, Any]:
    """Expose the selectable models and efforts for one assistant."""
    item = agent_catalog_entry(agent)
    return {
        "models": selectable_models(item),
        "default_model": str(item.get("default_model") or ""),
        "efforts": list(item.get("efforts") or []),
        "default_effort": str(item.get("default_effort") or ""),
    }


def selectable_models(item):
    return selectable_model_options(item)[0]


def selectable_model_options(item):
    defaults = item.get("models") or []
    if item.get("id") != "codex":
        return list(defaults), {}
    # Codex refreshes this list in its own CLI. Only consume public model slugs.
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json"
    try:
        if path.stat().st_size > 2_000_000:
            return list(defaults), {}
        models = json.loads(path.read_text(encoding="utf-8")).get("models", [])
        choices = {}
        for model in models:
            if not isinstance(model, dict) or model.get("visibility") != "list":
                continue
            slug = model.get("slug")
            if not isinstance(slug, str) or not re.fullmatch(r"gpt-[a-z0-9.-]{1,95}", slug) or slug == "gpt-6.2-sol":
                continue
            levels = model.get("supported_reasoning_levels")
            choices[slug] = (
                list(dict.fromkeys(row["effort"] for row in levels if isinstance(row, dict)
                                   and row.get("effort") in item["efforts"]))
                if isinstance(levels, list) else None
            )
    except (OSError, ValueError, AttributeError, TypeError):
        return list(defaults), {}
    return list(dict.fromkeys([*choices, *defaults])), {
        slug: levels for slug, levels in choices.items() if levels is not None
    }


def resolve_agent_options(agent, model=None, effort=None, *, structured=False):
    """Validate an explicit model/effort choice without imposing a default.

    Empty values mean "inherit the local CLI configuration" and never expand to
    the catalog default. That is what keeps a ChatGPT Codex login from being
    forced onto an API-only model, which would return HTTP 400.
    """
    item = agent_catalog_entry(agent)
    model_text = str(model or "").strip()
    effort_text = str(effort or "").strip()
    if len(model_text) > 100 or any(ord(char) < 32 for char in model_text):
        raise ValueError("model must be readable text")
    if len(effort_text) > 32 or any(ord(char) < 32 for char in effort_text):
        raise ValueError("effort must be readable text")
    if not item:
        # Synthetic test agents and future adapters may use explicit argv. The
        # HTTP route still requires a catalog agent before reaching this point.
        return model_text, effort_text
    if structured and model_text and not item.get("structured_model_supported", bool(item.get("model_args"))):
        raise ValueError(f"{item['name']} does not support explicit model selection in card chat")
    models, model_efforts = selectable_model_options(item)
    efforts = model_efforts.get(model_text, item.get("efforts") or [])
    if model_text and model_text not in models:
        raise ValueError(f"model is not supported for {item['name']}: {model_text}")
    if effort_text:
        if not efforts:
            raise ValueError(f"{item['name']} does not expose a reasoning effort option")
        if effort_text not in efforts:
            raise ValueError(f"effort is not supported for {item['name']}: {effort_text}")
    return model_text, effort_text


def agent_option_args(agent, model="", effort="", *, mode="pty"):
    """Render the assistant's real CLI flags for an explicit choice."""
    item = agent_catalog_entry(agent)
    if not item or mode not in {"pty", "headless"}:
        return []
    model_templates = item.get("pty_model_args" if mode == "pty" else "headless_model_args")
    if model_templates is None:
        model_templates = item.get("model_args") or []
    effort_templates = item.get("pty_effort_args" if mode == "pty" else "headless_effort_args")
    if effort_templates is None:
        effort_templates = item.get("effort_args") or []
    args: List[str] = []
    for template in (model_templates if model else ()):
        args.append(str(template).replace("{model}", model))
    for template in (effort_templates if effort else ()):
        args.append(str(template).replace("{effort}", effort))
    return args


def catalog_for_client() -> List[Dict[str, Any]]:
    """Return a JSON-safe summary of the agent catalog for frontend views."""
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "settings_key": item["settings_key"],
            "aliases": list(item["aliases"]),
            "kind": item["kind"],
            "pty_command": pty_metadata(item["name"])[0],
            "resume_args": pty_metadata(item["name"])[1],
            "selectable": bool(item.get("selectable_in_settings")),
            "structured_chat": bool(item.get("structured_chat")),
            "structured_model_supported": bool(item.get("structured_model_supported", item.get("model_args"))),
            "models": models,
            "model_efforts": model_efforts,
            "pty_model_supported": bool(item.get("pty_model_args", item.get("model_args"))),
            "default_model": str(item.get("default_model") or ""),
            "efforts": list(item.get("efforts") or []),
            "default_effort": str(item.get("default_effort") or ""),
            "capability_brief": item["capability_brief"],
        }
        for item in AGENT_CATALOG
        for models, model_efforts in [selectable_model_options(item)]
    ]
