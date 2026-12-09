"""Build dispatch context and prompts from action cards."""

from __future__ import annotations

import re
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
from action_graph import read_card_graph, select_scoped_subgraph
from config import (
    channel_blocked_skills,
    channel_preferred_skill_names,
)


def prefilter_skills(
    project: Dict[str, Any],
    objective: str,
    all_skills: List[Dict[str, str]],
    limit: int = 14,
    channel: str = "",
    scope_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    blocked = {n.lower() for n in channel_blocked_skills(channel)}
    preferred = {n.lower() for n in channel_preferred_skill_names(channel)}
    pool = [s for s in all_skills if s["name"].lower() not in blocked]

    if scope_meta:
        selected_text = " ".join(str(x.get(k) or "") for x in scope_meta.get("nodes", []) for k in ("text", "blocker"))
        proj_text = f"{project.get('name', '')} {selected_text} {objective}".lower()
    else:
        proj_text = f"{project.get('name', '')} {project.get('background', '')} {project.get('goal', '')} {objective}".lower()
    raw_tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9_-]{3,}", proj_text)
    tokens: List[str] = []
    for tok in raw_tokens:
        if re.match(r"^[\u4e00-\u9fff]+$", tok) and len(tok) > 2:
            tokens.extend(tok[i : i + 2] for i in range(len(tok) - 1))
        else:
            tokens.append(tok)
    tokens = list(dict.fromkeys(tokens))

    scored: List[Tuple[int, Dict[str, str]]] = []
    for s in pool:
        hay = f"{s['name']} {s['description']}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        if s["name"].lower() in preferred:
            score += 8
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    positive = [s for sc, s in scored if sc > 0]
    for_llm = [s for _, s in scored[:limit]]
    fallback = positive[:5]
    return for_llm, fallback


def build_scoped_dispatch_context(
    project: Dict[str, Any], selected_node_ids: Optional[List[str]]
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[str]]:
    if not selected_node_ids:
        clean = dict(project)
        for internal_key in ("wechat_auto", "last_wechat_auto", "local_schedule"):
            clean.pop(internal_key, None)
        if isinstance(clean.get("linked_source"), dict):
            clean["linked_source"] = dict(clean["linked_source"])
            clean["linked_source"].pop("last_remote_notes", None)
        return clean, None, None
    nodes, edges = select_scoped_subgraph(project, selected_node_ids)
    if {node["id"] for node in nodes} != set(selected_node_ids):
        return None, None, "\u672a\u627e\u5230\u6240\u9009\u753b\u5e03\u6b65\u9aa4\uff0c\u8bf7\u8fd4\u56de\u300c\u8fdb\u5ea6\u4e0e\u8d44\u6599\u300d\u91cd\u65b0\u52fe\u9009\u65b9\u6846\u540e\u518d\u6d3e\u5355"
    keep = ("id", "name", "category", "status", "background", "completed", "workspace_dir", "local_file_path", "attachments", "deadline_at", "linked_source")
    scoped = {key: project[key] for key in keep if key in project}
    if isinstance(scoped.get("linked_source"), dict):
        scoped["linked_source"] = dict(scoped["linked_source"])
        scoped["linked_source"].pop("last_remote_notes", None)
    id_to_text = {n["id"]: n["text"] for n in nodes}
    selected_steps = [{"id": n["id"], "text": n["text"], "owner": n["owner"], "status": n["status"], "blocker": n["blocker"], "agents": n.get("agents") or []} for n in nodes]
    selected_relations = [{"from_text": id_to_text[e["from"]], "to_text": id_to_text[e["to"]], "style": e["style"], "label": e.get("label", "")} for e in edges]
    scoped["next_actions"] = [n["text"] for n in nodes]
    scoped["blockers"] = list(dict.fromkeys(n["blocker"] for n in nodes if n.get("blocker")))
    scoped["selected_steps"] = selected_steps
    scoped["selected_relations"] = selected_relations
    arrows = {"arrow": "\u2192", "dashed": "\u21e2", "bi_arrow": "\u21c4", "line": "\u2014"}
    relations_text = "; ".join("%s %s %s%s" % (e["from_text"], arrows[e["style"]], e["to_text"], "\uff08%s\uff09" % e["label"] if e.get("label") else "") for e in selected_relations)
    meta = {"node_ids": [n["id"] for n in nodes], "nodes": selected_steps, "edges": selected_relations, "relations_text": relations_text}
    return scoped, meta, None


def dispatch_mcp_installed(agent: str) -> bool:
    import mcp_bindings

    return any(row.get("agent") == agent and row.get("installed") is True
               for row in mcp_bindings.binding_status(agent=agent))


def dispatch_skill_lines(skills: List[Dict[str, str]]) -> str:
    return "\n".join(
        f"- {skill['name']}" + (f"：{skill['description'][:160]}" if skill.get("description") else "")
        for skill in skills
    ) or "- 暂无自动匹配，可通过 / 选择本地 Skill"


def dispatch_writeback(channel: str, pid: str, lead_agent: str, scope_meta: Optional[Dict[str, Any]],
                       mcp_installed: bool) -> str:
    if channel == "local_cli":
        if not mcp_installed:
            return ""
        text = (f"- 完成后通过工作台 MCP 回写卡片 {pid} 的进展、下一步与卡点，提交待核验。"
                "完成或归档由用户确认。")
        if scope_meta:
            text += "\n- 仅更新本次选定步骤的状态与卡点：" + "、".join(scope_meta["node_ids"])
        return text
    return ""
