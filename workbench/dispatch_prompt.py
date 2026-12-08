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
from action_graph import normalize_action_graph, select_scoped_subgraph
from config import (
    AGENT_CAPABILITY_BRIEF,
    LOCAL_AGENTS,
    WEB_AGENTS,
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
    cat_boost = {
        "party_affairs": {"dangzhibu", "sanhuike"},
        "student_work": {"yuanpei-jtfdy", "aixinshe"},
        "academic": {"academic", "cba-analyzer", "export-word", "zotero", "literature-review", "islam"},
        "workbench": {"workbench-ops"},
    }.get(project.get("category", ""), set())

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
        if any(b in s["name"].lower() for b in cat_boost):
            score += 3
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
    if not nodes:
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
    return (f"【固定格式回执模板】\n[回执｜卡片ID：{pid}｜Agent：{lead_agent}]\n"
            "- 本次进展：<一句话结论>\n- 下一步：<更新后的动作，无则填暂无>\n"
            "- 卡点：<具体阻塞，无则填暂无>\n- 产出正文：<关键交付说明>")


def orca_coordination_prompt(lead_agent, assignments, plan_mode):
    lines = [
        "【Orca 首发助手的派发职责】",
        f"- 你是首发助手 {lead_agent}。先加载 $orchestration，按本机 Orca 的指南派发并接收结果。",
        "- 只派发本次范围内已明确授权的任务。每份任务写清目标、可修改范围、依赖、交付物和验收证据。保留步骤已有的负责人。",
        "- 先核对已有工作区及进行中的会话，依赖满足后再推进后续任务。遇到未授权的助手、工作区或操作时向用户确认。",
        "- 按 Skill 的回执流程接收结果，逐项核验并汇总产出、证据和卡点。",
    ]
    if plan_mode:
        lines.insert(2, "- 先提交派发计划。获用户批准后再启动执行助手。")
    lines.extend(f"- {agent} 的分工：{task}" for agent, task in assignments.items())
    return "\n".join(lines)


def build_fallback_dispatch_prompt(project: Dict[str, Any], agents: List[str], lead_agent: str, objective: str,
    matched_atts: List[Dict[str, str]], matched_skills: List[Dict[str, str]], channel: str,
    scope_meta: Optional[Dict[str, Any]] = None, plan_mode: bool = False, *,
    mcp_installed: Optional[bool] = None) -> str:
    channel = (channel or "").strip()
    pid = project.get("id", "")
    has_local = any(a in LOCAL_AGENTS for a in agents)
    has_web = any(a in WEB_AGENTS for a in agents)
    status_names = {"todo": "\u5f85\u529e", "in_progress": "\u8fdb\u884c\u4e2d", "done": "\u5df2\u5b8c\u6210"}
    card_status_names = {
        "proposed": "待纳管候选", "in_progress": "进行中", "needs_decision": "待拍板",
        "needs_verification": "待核验", "blocked": "卡住", "pending": "待启动",
        "done": "已完成", "archived": "已归档", "deprecated": "已停用",
    }
    card_status_label = card_status_names.get(str(project.get("status") or ""), str(project.get("status") or "进行中"))
    owner_names = {"agent": "Agent\u8d1f\u8d23", "human": "\u4eba\u8d1f\u8d23"}
    blocked = {name.lower() for name in channel_blocked_skills(channel)}
    skills = [x for x in matched_skills if x.get("name", "").lower() not in blocked]
    skill_lines = dispatch_skill_lines(skills)
    att_lines = "\n".join("- %s\uff08%s \u00b7 %s\uff09%s" % (x.get("filename", ""), x.get("chat", ""), x.get("time", ""), "\n  \u672c\u673a\u539f\u4ef6\u8def\u5f84\uff1a"+x.get("local_path", "") if x.get("local_path") else "") for x in matched_atts) or "- \u672c\u6b21\u672a\u52fe\u9009\u53c2\u8003\u9644\u4ef6"
    local = channel == "local_cli"
    if local and mcp_installed is None:
        mcp_installed = dispatch_mcp_installed(lead_agent if len(agents) > 1 else agents[0])
    writeback = dispatch_writeback(channel, pid, lead_agent, scope_meta, bool(mcp_installed))
    role_lines = "\n".join(f"- **{a}**：{AGENT_CAPABILITY_BRIEF.get(a, '')}" for a in agents)
    collaboration = ""
    if len(agents) > 1:
        collaboration = f"- {lead_agent} 负责协调 {'、'.join(agents)} 并汇总验收，成员提交各自交付物。"
        if not local:
            collaboration += "\n" + role_lines
    elif not local:
        collaboration = role_lines
    source = project.get("linked_source") or {}
    calendar = ""
    if source:
        calendar = "\n- \u7ed1\u5b9a\u65e5\u7a0b\uff1a%s \u00b7 %s" % (source.get("source_name", ""), source.get("due_at", "\u65e0\u56fa\u5b9a\u65f6\u95f4"))
        if source.get("location"): calendar += "\uff08\u5730\u70b9\uff1a%s\uff09" % source["location"]
    workspace_dir = (project.get("workspace_dir") or "").strip()
    workspace = ""
    if workspace_dir and has_local: workspace = "\n\u3010\u5de5\u4f5c\u533a\u4e0e\u4ea7\u51fa\u76ee\u5f55\u3011\n- \u5de5\u4f5c\u533a\uff1a%s\n- \u5728\u8be5\u76ee\u5f55\u5de5\u4f5c\u5e76\u4fdd\u5b58\u4ea7\u51fa\uff0c\u52ff\u5199\u5165\u5de5\u4f5c\u53f0\u6536\u4ef6\u7bb1\u76ee\u5f55\u3002" % workspace_dir
    elif workspace_dir: workspace = "\n- \u53c2\u8003\u672c\u5730\u5de5\u4f5c\u533a\u76ee\u5f55\uff1a%s" % workspace_dir
    if scope_meta:
        nodes = scope_meta.get("nodes", [])
        steps = []
        assign_lines = []
        for node in nodes:
            owner_txt = owner_names.get(node.get("owner"), "Agent\u8d1f\u8d23")
            node_agents = node.get("agents") or []
            if node.get("owner") == "agent" and node_agents:
                owner_txt += "[%s]" % "\u3001".join(node_agents)
                assign_lines.append("- %s \u2192 %s" % (node.get("text", ""), "\u3001".join(node_agents)))
            line = "- [%s|%s] %s" % (owner_txt, status_names.get(node.get("status"), "\u5f85\u529e"), node.get("text", ""))
            if node.get("blocker"): line += "\uff08\u5835\u70b9\uff1a%s\uff09" % node["blocker"]
            steps.append(line)
        relations = scope_meta.get("relations_text") or "\u65e0"
        assign_block = ""
        if assign_lines:
            assign_block = "\n".join([
                "",
                "\u3010\u6b65\u9aa4\u8d1f\u8d23\u4eba\u7ea6\u675f\uff08\u786c\u6027\uff09\u3011",
                *assign_lines,
                "- \u4e0a\u8ff0\u6bcf\u4e00\u6b65\u53ea\u80fd\u7531\u8be5\u6b65\u5217\u51fa\u7684 Agent \u6267\u884c\uff1b\u672a\u88ab\u5217\u51fa\u7684 Agent \u4e0d\u5f97\u4ee3\u505a\u3001\u4e0d\u5f97\u6539\u5199\u8be5\u6b65\u4ea7\u7269\u3002",
                "- \u540c\u4e00 Agent \u88ab\u6307\u6d3e\u591a\u6b65\u65f6\u6309\u4f9d\u8d56\u987a\u5e8f\u4e32\u884c\uff1b\u8de8 Agent \u4ea4\u63a5\u9700\u5728\u56de\u6267\u91cc\u5199\u660e\u4ea4\u63a5\u70b9\u3002",
            ])
        core = "\n".join(["\u672c\u6b21\u9009\u5b9a\u6b65\u9aa4\uff1a", *steps, "\u6b65\u9aa4\u95f4\u5185\u90e8\u5173\u7cfb\uff1a"+relations, "\u672c\u6b21\u8865\u5145\u6307\u4ee4\uff1a"+(objective.strip() or "\u4e25\u683c\u53ea\u56f4\u7ed5 selected_steps \u63a8\u8fdb\u5e76\u4ea4\u4ed8\u7ed3\u679c"), "> **\u4efb\u52a1\u8303\u56f4\u8fb9\u754c\uff08\u4e25\u7981\u8d8a\u754c\uff09**\uff1a\u672c\u6b21\u6d3e\u5355\u4e25\u683c\u9650\u5b9a\u4ec5\u6267\u884c\u4ee5\u4e0a\u9009\u5b9a\u7684 %d \u4e2a\u6b65\u9aa4\uff0c\u4e0d\u8981\u81ea\u884c\u63a8\u8fdb\u3001\u5ef6\u5c55\u6216\u4ee3\u529e\u8be5\u5361\u7247\u4e0b\u4efb\u4f55\u672a\u5217\u51fa\u7684\u5176\u4ed6\u6b65\u9aa4\u3002" % len(nodes), assign_block])
        blockers = "\uff1b".join(dict.fromkeys(n.get("blocker", "") for n in nodes if n.get("blocker"))) or "\u65e0"
        state = "\n".join(["- \u5f53\u524d\u72b6\u6001\uff1a%s%s" % (card_status_label, calendar), "- \u80cc\u666f\uff1a%s" % (project.get("background") or "\u65e0"), "- \u5df2\u5b8c\u6210\u8fdb\u5c55\uff1a%s" % ("\uff1b".join(project.get("completed") or []) or "\u65e0"), "- \u672c\u6b21\u9009\u5b9a\u6b65\u9aa4\uff1a%s" % "\uff1b".join(n.get("text", "") for n in nodes), "- \u9009\u5b9a\u6b65\u9aa4\u5173\u7cfb\uff1a%s" % relations, "- \u672c\u6b21\u6b65\u9aa4\u5835\u70b9\uff1a%s" % blockers]) + workspace
    else:
        goal = (project.get("goal") or "").strip()
        supplement = objective.strip()
        core = goal or supplement or "推进该事务的下一步并形成可交付结果。"
        if goal and supplement and goal != supplement:
            core += f"\n- 补充交付要求：{supplement}"
        graph = normalize_action_graph(project.get("action_graph"), project.get("next_actions"), project.get("blockers"))
        assign_lines = ["- %s \u2192 %s" % (n.get("text", ""), "\u3001".join(n.get("agents") or [])) for n in graph.get("nodes", []) if n.get("owner") == "agent" and (n.get("agents") or [])]
        if assign_lines:
            core += "\n\n" + "\n".join([
                "\u3010\u6b65\u9aa4\u8d1f\u8d23\u4eba\u7ea6\u675f\uff08\u786c\u6027\uff09\u3011",
                *assign_lines,
                "- \u4e0a\u8ff0\u6bcf\u4e00\u6b65\u53ea\u80fd\u7531\u8be5\u6b65\u5217\u51fa\u7684 Agent \u6267\u884c\uff1b\u672a\u88ab\u5217\u51fa\u7684 Agent \u4e0d\u5f97\u4ee3\u505a\u3002",
            ])
        state = "\n".join(["- \u5f53\u524d\u72b6\u6001\uff1a%s%s" % (card_status_label, calendar), "- \u80cc\u666f\uff1a%s" % (project.get("background") or "\u65e0"), "- \u76ee\u6807\uff1a%s" % (project.get("goal") or "\u65e0"), "- \u5df2\u5b8c\u6210\uff1a%s" % ("\uff1b".join(project.get("completed") or []) or "\u65e0"), "- \u5f85\u63a8\u8fdb\u4e0b\u4e00\u6b65\uff1a%s" % ("\uff1b".join(project.get("next_actions") or []) or "\u65e0"), "- \u5df2\u77e5\u5361\u70b9\uff1a%s" % ("\uff1b".join(project.get("blockers") or []) or "\u65e0")]) + workspace
    plan_banner = (
        "\n\n> ⚠️ **【执行约束：Plan 先行模式】**：先做 Plan，人工审批通过后再正式执行；在方案获批前严禁擅自修改文件、提交代码或调用任何产生实际副作用的操作。"
        if plan_mode else ""
    )
    header = f"【任务派单｜{pid} {project.get('name', '')}】{plan_banner}"
    permission = "- 对外发送、付款、正式提交须先经用户确认。"
    if local:
        facts = [("背景", project.get("background")), ("已完成", "；".join(project.get("completed") or []))]
        if not scope_meta:
            facts.extend([("下一步", "；".join(project.get("next_actions") or [])),
                          ("卡点", "；".join(project.get("blockers") or []))])
        state = "\n".join([f"- 当前状态：{card_status_label}{calendar}",
                           *(f"- {label}：{value}" for label, value in facts if value)]) + workspace
        if matched_atts:
            state += "\n- 参考附件：\n" + att_lines
        if collaboration:
            core += "\n" + collaboration
        boundaries = "\n".join(filter(None, [permission, writeback]))
        return (f"{header}\n\n一、核心目标\n{core}\n\n二、必要背景与资料\n{state}"
                f"\n\n三、关联 Skills\n{skill_lines}\n\n四、权限边界\n{boundaries}")

    if has_web and matched_atts:
        att_lines += "\n- 网页端附件由用户手动上传。"
    return (f"{header}\n\n一、核心目标\n{core}\n\n二、事务当前状态与背景\n{state}"
            f"\n\n三、工作要求与执行权限\n{permission}\n- 交付时附可核对的依据、验收步骤和未完成事项。\n{collaboration}"
            f"\n\n四、关联 Skills\n{skill_lines}\n\n五、参考原件与附件路径\n{att_lines}"
            f"\n\n{writeback}")
