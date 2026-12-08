"""卡片派单（提示词生成、派单发送/日志/历史/状态、Orca 选项、交接）的 HTTP 处理。"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import uuid
from typing import Any, Dict, Optional

from config import (
    ALLOWED_AGENTS,
    HANDOFF_DIR,
    PROJECTS_JSON,
    PROJECTS_MD,
    STATE_LOCK,
    TEST_MODE,
    channel_blocked_skills,
    uses_google_oauth,
    workbench_now,
)
from google_sync import sync_source_back_async
from google_card_sync import stage_card_source_write
from llm_service import (
    build_fallback_dispatch_prompt,
    build_scoped_dispatch_context,
    call_llm_with_meta,
    dispatch_mcp_installed,
    dispatch_skill_lines,
    dispatch_writeback,
    prefilter_skills,
)
from dispatch_adapters import dispatch_unified, get_adapters_snapshot, read_dispatch_status
from dispatch_history import read_dispatch_history, record_dispatch_history
from storage import (
    atomic_write_json,
    atomic_write_text,
    format_structured_notes,
    load_all_attachments,
    load_json,
    load_local_skills,
    render_projects_markdown,
    resolve_selected_attachments,
)
from action_graph import append_handoff_to_card
from agent_catalog import canonical_agent_name
from google_oauth import linked as google_oauth_linked
import onboarding
from dispatch_routes import _dispatch_runtime


def normalize_dispatch_channel(value: Any) -> str:
    """只保留仍受支持的派单通道；历史值（如已下线的网页端任务包）安全回退到本机聊天框。"""
    channel = str(value or "").strip()
    if channel in {"local_cli", "direct_chat", "orca"}:
        return channel
    return "direct_chat"


class CardDispatchRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_dispatch_history(self, parsed) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        pid = (qs.get("project_id", [""])[0] or "").strip() or None
        self.send_json(200, {"ok": True, "items": read_dispatch_history(project_id=pid)})

    def handle_dispatch_adapters(self) -> None:
        self.send_json(200, get_adapters_snapshot())

    def handle_orca_options(self) -> None:
        from orca_dispatch import OrcaError, choices

        try:
            self.send_json(200, choices())
        except OrcaError as exc:
            self.send_json(503, {"error": str(exc)})

    def handle_dispatch_status(self, parsed) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        pid = qs.get("project_id", [""])[0]
        dispatch_id = qs.get("dispatch_id", [""])[0]
        if not pid or not dispatch_id:
            self.send_json(400, {"error": "project_id and dispatch_id are required"})
            return
        status, payload = read_dispatch_status(pid, dispatch_id)
        self.send_json(status, payload)

    def handle_dispatch_send(self, body) -> None:
        sessions = _dispatch_runtime(self.server)[0] if body.get("channel", "local_cli") in ("local_cli", "orca") and not TEST_MODE else None
        status, payload = dispatch_unified(body, sessions)
        self.send_json(status, payload)

    def handle_generate_prompt(self, body: Dict[str, Any]) -> None:
        pid = body.get("project_id")
        agents = [a for a in (body.get("agents") or []) if a in ALLOWED_AGENTS]
        if not agents:
            self.send_json(400, {"error": "请至少选择一个 Agent"})
            return
        lead_agent = (body.get("lead_agent") or agents[0]) if len(agents) > 1 else agents[0]
        if len(agents) > 1 and lead_agent not in agents:
            self.send_json(400, {"error": "多 Agent 协作必须指定其中一位作为主导 Agent"})
            return

        channel = normalize_dispatch_channel(body.get("channel"))
        objective = body.get("objective") or ""
        blocked_skill_names = {n.lower() for n in channel_blocked_skills(channel)}

        doc = load_json(PROJECTS_JSON)
        project = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
        if not project:
            self.send_json(404, {"error": f"Project not found: {pid}"})
            return

        raw_selected_ids = body.get("selected_node_ids")
        if raw_selected_ids is not None and not isinstance(raw_selected_ids, list):
            self.send_json(400, {"error": "selected_node_ids must be a list"})
            return
        selected_ids = [str(x).strip() for x in (raw_selected_ids or []) if str(x).strip()]
        plan_mode = bool(body.get("plan_mode"))
        project, scope_meta, scope_error = build_scoped_dispatch_context(project, selected_ids)
        if scope_error:
            self.send_json(400, {"error": scope_error})
            return
        assert project is not None

        raw_manual_skills = body.get("selected_skills", [])
        if not isinstance(raw_manual_skills, list) or any(not isinstance(name, str) for name in raw_manual_skills):
            self.send_json(400, {"error": "selected_skills must be a list of strings"})
            return
        manual_names = list(dict.fromkeys(name.strip() for name in raw_manual_skills
                                         if name.strip() and name.strip().lower() not in blocked_skill_names))
        all_skills = load_local_skills()
        skill_by_name = {skill["name"]: skill for skill in all_skills}
        candidate_skills, fallback_skills = prefilter_skills(
            project, objective, all_skills, limit=14, channel=channel, scope_meta=scope_meta,
        )
        candidate_names = {skill["name"] for skill in candidate_skills}

        def skill_objects(names):
            return [skill_by_name.get(name, {"name": name}) for name in names]

        fallback_names = list(dict.fromkeys([*manual_names, *(skill["name"] for skill in fallback_skills)]))
        if isinstance(body.get("workspace_dir"), str):
            project["workspace_dir"] = body["workspace_dir"].strip()
        selected_refs = (body["attachments"] if isinstance(body.get("attachments"), list)
                         else project.get("attachments") or [])
        matched_atts = resolve_selected_attachments(
            load_all_attachments(), {str(ref).strip() for ref in selected_refs if str(ref).strip()},
        )
        att_refs = [{key: attachment.get(key, "") for key in ("filename", "chat", "time", "local_path")}
                    for attachment in matched_atts]

        local = channel == "local_cli"
        installed = local and dispatch_mcp_installed(lead_agent)
        fallback = build_fallback_dispatch_prompt(
            project, agents, lead_agent, objective, att_refs, skill_objects(fallback_names), channel,
            scope_meta=scope_meta, plan_mode=plan_mode, mcp_installed=installed,
        )
        nodes = (scope_meta or {}).get("nodes") or (project.get("action_graph") or {}).get("nodes") or []
        local_assignments = {}
        if len(agents) > 1:
            for agent in agents:
                owned = [node["text"] for node in nodes if node.get("text")
                         and any(canonical_agent_name(name) == agent for name in node.get("agents") or [])]
                local_assignments[agent] = ("负责以下选定步骤：" + "；".join(owned)) if owned else (
                    f"从分工角度核对本次任务的结果与缺漏，并交给 {lead_agent} 汇总。"
                    if agent != lead_agent else "协调执行、验收各项交付并汇总结果。"
                )

        online = body.get("local") is not True and body.get("online") is True
        prompt, selected_skills, assignments = fallback, fallback_names, local_assignments
        model_used, notice = "", ""
        if online:
            preferences = onboarding.dispatch_routing_preferences(agents, str(body.get("task_type") or ""), bool(scope_meta))
            catalog = [{"name": skill["name"], "description": skill["description"][:180]}
                       for skill in candidate_skills]
            structure = (
                "正文仅写「一、核心目标」和「二、必要背景与资料」，包含必要的工作区与附件路径。"
                if local else
                "保留「一、核心目标」「二、事务当前状态与背景」「三、工作要求与执行权限」「五、参考原件与附件路径」。"
                "写成自包含任务包，列出附件与路径。对外发送、付款、正式提交须经用户确认。"
            )
            if local:
                context = fallback.split("\n\n三、关联 Skills", 1)[0]
            else:
                before_skills, _, rest = fallback.partition("\n\n四、关联 Skills")
                _, _, attachments = rest.partition("\n\n五、参考原件与附件路径")
                context = before_skills + "\n\n五、参考原件与附件路径" + attachments.split("【固定格式回执模板】", 1)[0]
            meta_prompt = f"""你是个人工作台任务编排助手。仅输出 JSON 对象，包含 prompt（可直接发给助手的任务正文）与 selected_skills（Skill 名称数组）。
{structure}
沿用下方任务草案的标题、真实路径与范围边界。只围绕本次目标组织任务，保留附件名称、来源及已有路径；不得编造。
结合具体任务有机融合已选助手的分工偏好，严禁直接复制或原样搬运偏好原文，也不要单独堆砌「分工偏好」板块。
从候选中选择 0～4 个确实相关的 Skill，允许为空。手选 Skill 由工作台优先加入。
关联 Skills、回执模板及卡内权限边界由工作台补齐。正文不重复这些内容，也不要编写 MCP 工具说明或群聊唤醒流程。
选定助手：{json.dumps(agents, ensure_ascii=False)}。主导助手：{lead_agent}。
任务草案：
{context}

本次相关分工依据：
{json.dumps(preferences, ensure_ascii=False)}

手选 Skills：
{json.dumps(manual_names, ensure_ascii=False)}

候选 Skills：
{json.dumps(catalog, ensure_ascii=False)}"""
            if len(agents) > 1:
                meta_prompt += ("\n另外返回 assignments 数组，每位已选助手一项（agent 和 task），"
                                "写清任务与交付物，沿用已选步骤的负责人。")
            ok, output, provider = call_llm_with_meta(meta_prompt, timeout=None, single_attempt=True)
            if ok:
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", output.strip(), flags=re.MULTILINE).strip()
                try:
                    obj = json.loads(cleaned)
                except ValueError:
                    obj = None
                rendered = obj.get("prompt") if isinstance(obj, dict) else None
                rendered = rendered if isinstance(rendered, str) else ""
                auto = obj.get("selected_skills") if isinstance(obj, dict) else None
                if isinstance(auto, list):
                    selected_skills = list(dict.fromkeys([*manual_names, *[
                        name for name in auto[:4] if isinstance(name, str) and name in candidate_names
                    ]]))
                normalized = rendered.replace("\\", "/")
                required_paths = [project.get("workspace_dir"), *(att["local_path"] for att in att_refs)]
                # Match section headings and boilerplate at line boundaries so task prose can
                # mention the same terms without invalidating otherwise usable model output.
                duplicate_sections = re.search(
                    r"^[ \t]*(?=#{1,6}[ \t]+|(?:\*\*)?[一二三四五六七八九十]+、)"
                    r"(?:#{1,6}[ \t]+)?(?:\*\*)?(?:[一二三四五六七八九十]+、[ \t]*)?"
                    r"(?:建议)?关联 Skills(?:\*\*)?[：:]?[ \t]*$"
                    r"|^[ \t]*(?:[-*>][ \t]+)?(?:\[回执｜卡片ID：|面向本机 Agent 聊天框"
                    r"|不得出现群聊\s*@\s*唤醒流程|(?:完成后(?:优先)?通过)?工作台 MCP.*回写)",
                    rendered, re.I | re.M,
                )
                if ("一、" in rendered and "二、" in rendered
                        and (local or "五、参考原件与附件路径" in rendered)
                        and not duplicate_sections
                        and (not scope_meta or all(node["text"].replace("\\", "/") in normalized for node in nodes))
                        and all(path.replace("\\", "/") in normalized for path in required_paths if path)):
                    prompt = rendered.strip()
                    if plan_mode and "人工审批通过后再正式执行" not in prompt:
                        banner = fallback.split("\n\n")[1]
                        prompt = banner + "\n\n" + prompt
                    skill_block = "关联 Skills\n" + dispatch_skill_lines(skill_objects(selected_skills))
                    writeback = dispatch_writeback(channel, pid, lead_agent, scope_meta, installed)
                    if local:
                        permission = "四、权限边界\n- 对外发送、付款、正式提交须先经用户确认。"
                        prompt = "\n\n".join(filter(None, [prompt, "三、" + skill_block, permission, writeback]))
                    else:
                        prompt = prompt.replace("五、参考原件与附件路径",
                                                "四、" + skill_block + "\n\n五、参考原件与附件路径", 1)
                        prompt += "\n\n" + writeback
                    model_used = provider or "LLM"
                    if isinstance(obj.get("assignments"), list):
                        assignments = dict(local_assignments)
                        for row in obj["assignments"]:
                            if (isinstance(row, dict) and row.get("agent") in agents
                                    and isinstance(row.get("task"), str) and row["task"].strip()):
                                assignments[row["agent"]] = row["task"].strip()[:8000]
                else:
                    notice = "模型结果缺少必要的任务结构或资料，已使用可编辑的本地模板。"
                    prompt = build_fallback_dispatch_prompt(
                        project, agents, lead_agent, objective, att_refs, skill_objects(selected_skills), channel,
                        scope_meta=scope_meta, plan_mode=plan_mode, mcp_installed=installed,
                    )
            else:
                from wechat_diagnostics import redact_error

                reason = redact_error(output)
                notice = f"已使用可编辑的本地模板。模型返回：{reason}" if reason else "主力模型暂不可用，已使用可编辑的本地模板。"

        if channel == "orca":
            from llm_service import orca_coordination_prompt

            prompt += "\n\n" + orca_coordination_prompt(lead_agent, assignments, plan_mode)
            selected_skills = list(dict.fromkeys([*selected_skills, "orchestration"]))

        self.send_json(200, {
            "ok": True,
            "mode": "gemini_cli" if model_used else "fallback",
            "model_used": model_used,
            "matched_skills": selected_skills,
            "matched_attachments": att_refs,
            "prompt": prompt,
            "assignments": assignments,
            "plan_mode": plan_mode,
            "scoped": bool(scope_meta),
            "scoped_node_ids": scope_meta["node_ids"] if scope_meta else [],
            "scoped_node_texts": [node["text"] for node in nodes] if scope_meta else [],
            "notice": notice,
        })

    def handle_dispatch_log(self, body: Dict[str, Any]) -> None:
        final_prompt = (body.get("final_prompt") or body.get("prompt") or "").strip()
        if not final_prompt:
            self.send_json(400, {"error": "final_prompt is required"})
            return
        pid = (body.get("project_id") or "").strip()
        proj_meta: Dict[str, Any] = {}
        if pid:
            try:
                doc = load_json(PROJECTS_JSON)
                proj_meta = next((p for p in doc.get("projects", []) if p.get("id") == pid), {}) or {}
            except Exception:
                proj_meta = {}
        rec = record_dispatch_history(
            {
                "project_id": pid,
                "project_name": body.get("project_name") or proj_meta.get("name", ""),
                "category": body.get("category") or proj_meta.get("category", ""),
                "channel": normalize_dispatch_channel(body.get("channel")),
                "group_id": body.get("group_id") or "",
                "group_name": body.get("group_name") or "",
                "agents": body.get("agents") or [],
                "lead_agent": body.get("lead_agent") or "",
                "workspace_dir": body.get("workspace_dir") or proj_meta.get("workspace_dir", ""),
                "selected_skills": body.get("selected_skills") or [],
                "attachments": body.get("attachments") or proj_meta.get("attachments", []),
                "selected_node_ids": body.get("selected_node_ids") or [],
                "selected_node_texts": body.get("selected_node_texts") or [],
                "generated_prompt": body.get("generated_prompt") or "",
                "final_prompt": final_prompt,
                "source": body.get("source") or "copy_pack",
            },
            sync_drive=bool(body.get("sync_drive", True)),
        )
        self.send_json(200, {"ok": True, "item": rec})

    def handle_handoff_save(self, body: Dict[str, Any]) -> None:
        pid = body.get("project_id", "GENERAL")
        if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
            self.send_json(400, {"error": "Invalid project_id."})
            return
        agent = (body.get("agent") or "External").strip()
        content = (body.get("content") or "").strip()
        append_progress = bool(body.get("append_progress", True))
        if not content:
            self.send_json(400, {"error": "content is required"})
            return
        HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
        stamp = workbench_now().strftime("%Y-%m-%d_%H%M%S")
        safe_agent = re.sub(r"[^A-Za-z0-9_-]", "", agent) or "Agent"
        handoff_root = HANDOFF_DIR.resolve()
        if any(card.get("id") == pid and card.get("local_card_only")
               for card in load_json(PROJECTS_JSON).get("projects", [])):
            handoff_root /= "local-only"
            handoff_root.mkdir(exist_ok=True)
        fpath = (handoff_root / f"{stamp}_{uuid.uuid4().hex[:6]}_{pid}_{safe_agent}.md").resolve()
        if not fpath.is_relative_to(handoff_root):
            self.send_json(400, {"error": "Invalid handoff path."})
            return
        fpath.write_text(f"# \u5916\u90e8 Agent \u56de\u586b\u5f52\u6863\uff5c{pid}\uff08{agent}\uff09\n\n> \u65f6\u95f4\uff1a{workbench_now().strftime('%Y-%m-%d %H:%M:%S')}\n\n{content}\n", encoding="utf-8")

        upload_note = "仅本地保存；云端同步需显式确认"

        if append_progress and pid != "GENERAL":
            prog_m = re.search(r"-\s*本次进展[:：]\s*(.+)", content)
            next_m = re.search(r"-\s*下一步[:：]\s*(.+)", content)
            blk_m = re.search(r"-\s*卡点[:：]\s*(.+)", content)
            progress_text = (
                prog_m.group(1).strip()
                if prog_m
                else next((ln.strip("# >-").strip() for ln in content.splitlines() if ln.strip()), content[:80])
            )
            next_val = next_m.group(1).strip() if next_m else None
            blk_val = blk_m.group(1).strip() if blk_m else None
            self.handle_project_upsert_silent(
                pid,
                f"[{agent} 回填] {progress_text[:120]}",
                next_action=next_val,
                blocker=blk_val,
            )

        self.send_json(200, {"ok": True, "file": str(fpath), "drive": upload_note})

    def handle_project_upsert_silent(
        self,
        pid: str,
        progress_line: str,
        next_action: Optional[str] = None,
        blocker: Optional[str] = None,
    ) -> None:
        sync_source_target: Optional[Dict[str, Any]] = None
        with STATE_LOCK:
            doc = load_json(PROJECTS_JSON)
            target = next((p for p in doc.get("projects", []) if p.get("id") == pid), None)
            if target:
                before = json.loads(json.dumps(target))
                stamp = workbench_now().strftime("%m-%d %H:%M")
                target.setdefault("completed", []).append(f"{stamp} {progress_line}")
                if target.get("status") in {"in_progress", "pending", "blocked", "needs_decision"}:
                    target["status"] = "needs_verification"
                if next_action is not None or blocker is not None:
                    append_handoff_to_card(target, next_action, blocker)
                if isinstance(target.get("linked_source"), dict):
                    ls = target["linked_source"]
                    if not ls.get("local") and (uses_google_oauth() or google_oauth_linked()):
                        if stage_card_source_write(target, before):
                            sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                    else:
                        eff_lp = (target.get("workspace_dir") or target.get("local_file_path") or "").strip()
                        ls["last_remote_notes"] = format_structured_notes(
                            target.get("background", ""),
                            target.get("goal", ""),
                            target.get("completed") or [],
                            target.get("blockers") or [],
                            local_file_path=eff_lp,
                            always_include_local_path=bool(eff_lp),
                        )
                        ls["last_synced_at"] = time.time()
                        sync_source_target = json.loads(json.dumps(target, ensure_ascii=False))
                doc["updated_at"] = workbench_now().isoformat(timespec="seconds")
                atomic_write_json(PROJECTS_JSON, doc)
                atomic_write_text(PROJECTS_MD, render_projects_markdown(doc))
        if sync_source_target:
            target_source = sync_source_target.get("linked_source") if isinstance(sync_source_target, dict) else None
            if not (isinstance(target_source, dict) and target_source.get("local")):
                sync_source_back_async(sync_source_target)
