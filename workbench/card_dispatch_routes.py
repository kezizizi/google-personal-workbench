"""卡片派单（提示词生成、派单发送/日志/历史/状态、Orca 选项、交接）的 HTTP 处理。"""

from __future__ import annotations

import urllib.parse
from http.server import HTTPServer
from typing import Any, Dict

from config import (
    ALLOWED_AGENTS,
    TEST_MODE,
    channel_blocked_skills,
)
from llm_service import (
    build_scoped_dispatch_context,
    call_llm_with_meta,
    prefilter_skills,
)
from dispatch_adapters import dispatch_unified, end_orca_dispatch, get_adapters_snapshot, read_dispatch_status
from dispatch_brief import build_brief, model_fields, readiness, refine_brief, render_brief, text_suggestion
from dispatch_history import dispatch_records, latest_step_outcomes
from storage import (
    load_all_attachments,
    load_local_skills,
    resolve_selected_attachments,
)
from agent_catalog import canonical_agent_name
import onboarding
from dispatch_routes import _dispatch_runtime
from store import default_store


def normalize_dispatch_channel(value: Any) -> str:
    """提示词使用 Orca 或无界面会话格式。"""
    channel = str(value or "").strip()
    return "orca" if channel == "orca" else "local_cli"


class CardDispatchRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_dispatch_history(self, parsed) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        pid = (qs.get("project_id", [""])[0] or "").strip() or None
        self.send_json(200, {"ok": True, "items": dispatch_records(
            pid, _dispatch_runtime(self.server), getattr(self.server, "dispatch_coordination", None))[:50]})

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
        if status == 404:
            sessions = _dispatch_runtime(self.server)
            try:
                session = sessions.get_session(dispatch_id)
            except KeyError:
                session = {}
            if session.get("project_id") == pid and session.get("dispatch_record"):
                outcome = session["dispatch_record"].get("outcome") or {}
                if session.get("coordination_id"):
                    try:
                        job = self.server.dispatch_coordination.get(session["coordination_id"])
                    except KeyError:
                        pass
                    else:
                        outcome = {"state": job["state"], "error": job.get("error", "")}
                status, payload = 200, {"ok": True, "state": outcome.get("state") or session["state"],
                                        "warning": outcome.get("error", "")}
        self.send_json(status, payload)

    def handle_dispatch_send(self, body) -> None:
        sessions = _dispatch_runtime(self.server) if body.get("channel") == "orca" and not TEST_MODE else None
        status, payload = dispatch_unified(body, sessions)
        self.send_json(status, payload)

    def handle_orca_dispatch_end(self, body) -> None:
        project_id, dispatch_id = body.get("project_id"), body.get("dispatch_id")
        if any(not isinstance(value, str) or not value.strip() for value in (project_id, dispatch_id)):
            self.send_json(400, {"error": "需要卡片编号和派单编号。"})
            return
        status, payload = end_orca_dispatch(project_id.strip(), dispatch_id.strip())
        self.send_json(status, payload)

    def handle_generate_prompt(self, body: Dict[str, Any]) -> None:
        pid = body.get("project_id")
        requested = body.get("agents")
        agents = (list(dict.fromkeys(a for a in requested if isinstance(a, str) and a in ALLOWED_AGENTS))
                  if isinstance(requested, list) else [])
        if not agents:
            self.send_json(400, {"error": "请至少选择一个 Agent"})
            return
        lead_agent = (body.get("lead_agent") or agents[0]) if len(agents) > 1 else agents[0]
        if len(agents) > 1 and lead_agent not in agents:
            self.send_json(400, {"error": "多 Agent 协作必须指定其中一位作为主导 Agent"})
            return

        channel = normalize_dispatch_channel(body.get("channel"))
        objective = body.get("objective") or ""
        if not isinstance(objective, str):
            self.send_json(400, {"error": "objective must be text"})
            return
        blocked_skill_names = {n.lower() for n in channel_blocked_skills(channel)}

        store = default_store()
        card = store.get_card_workspace(pid)
        project = card
        if not project:
            self.send_json(404, {"error": f"Project not found: {pid}"})
            return

        raw_selected_ids = body.get("selected_node_ids")
        if raw_selected_ids is not None and (not isinstance(raw_selected_ids, list)
                or any(not isinstance(item, str) or not item.strip() for item in raw_selected_ids)):
            self.send_json(400, {"error": "selected_node_ids must be a list of non-empty strings"})
            return
        selected_ids = [item.strip() for item in (raw_selected_ids or [])]
        plan_mode = bool(body.get("plan_mode"))
        project, scope_meta, scope_error = build_scoped_dispatch_context(project, selected_ids)
        if scope_error:
            self.send_json(400, {"error": scope_error})
            return
        assert project is not None
        missing = readiness(card)
        if missing:
            proposal, notice = "", ""
            if body.get("draft_criteria") is True and missing == ["completion_criteria"]:
                context = {key: card.get(key) for key in ("goal", "background", "name")}
                context["steps"] = (scope_meta or {}).get("nodes") or (card.get("action_graph") or {}).get("nodes", [])
                data, _, notice = model_fields(call_llm_with_meta, context, {"completion_criteria": "string"})
                value = data.get("completion_criteria")
                if not notice:
                    notice = text_suggestion(value, str(context), limit=2000)
                    if not notice:
                        proposal = value.strip()
            self.send_json(200, {"ok": True, "missing": missing, "completion_criteria_draft": proposal,
                                 "notice": notice})
            return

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

        nodes = scope_meta["nodes"] if scope_meta else card["action_graph"]["nodes"]
        if not scope_meta:
            _, full_scope, _ = build_scoped_dispatch_context(card, [node["id"] for node in nodes])
        else:
            full_scope = scope_meta
        scope = {**(full_scope or {"node_ids": [], "nodes": [], "edges": [], "relations_text": ""}),
                 "selected": bool(scope_meta)}
        preferences = onboarding.dispatch_routing_preferences(
            agents, str(body.get("task_type") or ""), bool(scope_meta),
        )
        excerpts = list(dict.fromkeys(entry["evidence"] for entry in store.list_activity(card_id=pid)
                                     if entry.get("evidence")))
        server = getattr(self, "server", None)
        sessions = _dispatch_runtime(server) if isinstance(server, HTTPServer) else None
        history = latest_step_outcomes(
            dispatch_records(pid, sessions, getattr(server, "dispatch_coordination", None)),
            scope["node_ids"], store.list_verifications(card_id=pid),
        )
        enabled = {canonical_agent_name(name) for name in onboarding.settings().get("tools", [])}
        brief = build_brief({**project, "goal": card["goal"], "completion_criteria": card["completion_criteria"]},
                            scope, agents, lead_agent, objective, att_refs, fallback_names, channel, plan_mode,
                            preferences, excerpts, history, enabled)
        model_used, validation, notice = "", {}, ""
        if body.get("local") is not True and body.get("online") is True:
            selected = set(scope["node_ids"])
            outside_scope = [node for node in card["action_graph"]["nodes"] if node["id"] not in selected]
            model_used, validation, notice = refine_brief(
                brief, call_llm_with_meta, candidate_skills, manual_names, outside_scope,
            )
        fields = brief["fields"]
        if channel == "orca" and brief["template"] == "lead" and "orchestration" not in fields["selected_skills"]:
            fields["selected_skills"].append("orchestration")
        prompt = render_brief(brief, skill_by_name)
        self.send_json(200, {
            "ok": True,
            "mode": "gemini_cli" if model_used else "fallback",
            "model_used": model_used,
            "matched_skills": fields["selected_skills"],
            "matched_attachments": att_refs,
            "prompt": prompt,
            "brief": brief,
            "validation": validation,
            "assignments": fields["assignments"],
            "plan_mode": plan_mode,
            "scoped": bool(scope_meta),
            "scoped_node_ids": scope_meta["node_ids"] if scope_meta else [],
            "scoped_node_texts": [node["text"] for node in nodes] if scope_meta else [],
            "notice": notice,
        })
