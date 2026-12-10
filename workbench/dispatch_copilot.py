"""派单副驾驶（#61，ADR 0027）：命令面板里针对当前卡片的派单流程。

助手只能：检查就绪度并预览提示词（只读）、提议派单（写，必须用户应用后才发出）、总结派单结果（只读）。
提示词由工作台按简报渲染（ADR 0025），模型给的文字一律不进提示词；发出的就是提议卡上展示、用户确认过的那一份。
回答助手的提问不经过模型：面板直接调用运行接口。
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from agent_catalog import canonical_agent_name
from builtin_runner import SUPPORTED_AGENTS, RunError
from store import StoreError, default_store

PREVIEW_LIMIT = 6000  # 返回给模型的预览长度；完整提示词只放在提议卡里
SUMMARY_LIMIT = 1200


class _Capture:
    """让现有的提示词生成处理函数脱离 HTTP 使用：收下它要发送的状态码与内容。"""

    server = None

    def __init__(self) -> None:
        self.status, self.payload = 0, {}

    def send_json(self, status: int, payload: Dict[str, Any]) -> None:
        self.status, self.payload = status, payload


def _steps(value: Any) -> List[str]:
    return [item.strip() for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []


def _team(agent: str, agents: Any, lead_agent: str):
    """单助手沿用 agent；agents 多于一位时必须指定主导，且主导在成员里。返回 (成员, 主导, 错误)。"""
    members = list(dict.fromkeys(canonical_agent_name(name) for name in agents if isinstance(name, str) and name.strip()))         if isinstance(agents, list) else []
    if len(members) <= 1:
        one = members[0] if members else canonical_agent_name(agent)
        return [one], one, ""
    lead = canonical_agent_name(lead_agent) if lead_agent else ""
    if not lead:
        return members, "", "多助手派单必须指定主导助手（lead_agent）"
    if lead not in members:
        return members, lead, "主导助手必须是本次派单的成员"
    return members, lead, ""


def render(card_id: str, agent: str, step_ids: Any = (), objective: str = "", plan_mode: bool = False,
           agents: Any = (), lead_agent: str = "") -> Dict[str, Any]:
    """用工作台自己的简报生成离线提示词；不调用模型。就绪度不足时返回 missing 而不是提示词。"""
    from card_dispatch_routes import CardDispatchRoutes
    from dispatch_brief import missing_brief_fields

    members, lead, error = _team(agent, agents, lead_agent)
    if error:
        return {"ok": False, "error": error}
    if any(name not in SUPPORTED_AGENTS for name in members):
        return {"ok": False, "error": f"内置执行器目前支持 {'、'.join(SUPPORTED_AGENTS)}，请只选其中的助手"}
    card = default_store().get_card_workspace(card_id)
    if not card:
        return {"ok": False, "error": f"Project not found: {card_id}"}
    missing = missing_brief_fields(card)
    if missing:
        return {"ok": True, "missing": missing}
    capture = _Capture()
    CardDispatchRoutes.handle_generate_prompt(capture, {
        "project_id": card_id, "agents": members, "lead_agent": lead, "channel": "local_cli", "objective": objective,
        "selected_node_ids": _steps(step_ids) or None, "plan_mode": bool(plan_mode), "local": True})
    payload = capture.payload
    if capture.status != 200:
        return {"ok": False, "error": str(payload.get("error") or "无法生成提示词")}
    return {"ok": True, "missing": [], "prompt": payload["prompt"], "scoped_node_ids": payload.get("scoped_node_ids", [])}


MISSING_LABELS = {"goal": "目标", "completion_criteria": "完成标准"}


def preview(card_id: str, agent: str = "Claude", step_ids: Any = (), objective: str = "", plan_mode: bool = False,
            agents: Any = (), lead_agent: str = ""):
    """给助手看的预览：缺什么、或提示词前半段。"""
    result = render(card_id, agent, step_ids, objective, plan_mode, agents, lead_agent)
    card = default_store().get_card_workspace(card_id) or {}
    result["workspace_dir"] = card.get("workspace_dir") or ""
    if result.get("missing"):
        result["message"] = ("派单前还缺：" + "、".join(MISSING_LABELS.get(item, item) for item in result["missing"])
                             + "。先向用户确认，再用 update_card 提议补上（完成标准写 completion_criteria）。")
    elif "prompt" in result:
        prompt = result.pop("prompt")
        result["prompt_preview"] = prompt[:PREVIEW_LIMIT] + ("…（已截断）" if len(prompt) > PREVIEW_LIMIT else "")
        if not result["workspace_dir"]:
            result["message"] = "这张卡还没有设置工作区目录，派单前请用户在卡片里设置。"
    return result


def prepare(args: Dict[str, Any]) -> Dict[str, Any]:
    """生成提议时调用：校验并渲染提示词，返回要存进提议的参数；不满足条件时返回错误而不生成提议。

    不信任调用方传来的 prompt：这里一律用工作台渲染的提示词覆盖。
    """
    card_id = str(args.get("card_id") or "").strip()
    card = default_store().get_card_workspace(card_id) if card_id else None
    if card is None:
        return {"ok": False, "error": "卡片不存在"}
    if not str(card.get("workspace_dir") or "").strip():
        return {"ok": False, "error": "这张卡还没有设置工作区目录，请先让用户在卡片里设置。"}
    members, lead, error = _team(str(args.get("agent") or "Claude"), args.get("agents"), str(args.get("lead_agent") or ""))
    if error:
        return {"ok": False, "error": error}
    agent = lead
    rendered = render(card_id, agent, args.get("step_ids"), str(args.get("objective") or ""), bool(args.get("plan_mode")),
                      members, lead)
    if not rendered.get("ok"):
        return rendered
    if rendered["missing"]:
        return {"ok": False, "missing": rendered["missing"],
                "error": "派单前还缺：" + "、".join(MISSING_LABELS.get(item, item) for item in rendered["missing"])
                         + "。先补齐，再提议派单。"}
    return {"ok": True, "arguments": {
        "card_id": card_id, "agent": agent, "step_ids": rendered["scoped_node_ids"],
        "plan_mode": bool(args.get("plan_mode")), "prompt": rendered["prompt"],
        "card_revision": str(card.get("revision", "")),
        **({"agents": members, "lead_agent": lead} if len(members) > 1 else {})}}


def summary_text(agent: str, args: Dict[str, Any], card_name: str) -> str:
    scope = f"{len(args['step_ids'])} 个步骤" if args.get("step_ids") else "整张卡"
    team = f"（主导）及 {'、'.join(name for name in args['agents'] if name != agent)}" if len(args.get("agents") or []) > 1 else ""
    return f"派单给 {agent}{team}：「{card_name}」（{scope}{'，先做计划' if args.get('plan_mode') else ''}）"


def start(args: Dict[str, Any], runner: Optional[Callable[[], Any]]) -> Dict[str, Any]:
    """应用派单提议：卡片自提议后没变才发出，发出的是提议里的提示词（用户可能改过）。"""
    if runner is None:
        return {"ok": False, "error": "内置执行器不可用"}
    card_id = args["card_id"]
    card = default_store().get_card_workspace(card_id)
    if card is None:
        return {"ok": False, "error": "卡片不存在"}
    if str(card.get("revision", "")) != str(args.get("card_revision", "")):
        return {"ok": False, "error": "卡片在提议之后已变化，请重新生成派单提议"}
    try:
        run = runner().start(args["agent"], card_id, str(card.get("workspace_dir") or ""), args["prompt"],
                             step_ids=args.get("step_ids") or [], plan_mode=bool(args.get("plan_mode")),
                             team=args.get("agents") or [], lead_agent=args.get("lead_agent") or "")
    except (RunError, StoreError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "id": run["id"]}


def _last(events: List[Dict[str, Any]], kind: str) -> str:
    return next((str(event.get("text") or "") for event in reversed(events) if event.get("kind") == kind), "")


def open_question(run: Dict[str, Any], events: List[Dict[str, Any]]) -> str:
    """还没回答的助手提问：最后一个提问事件之后用户没有再说过话。助手问完后进程可能已结束，所以不能只看运行里的标志。"""
    for event in reversed(events):
        if event.get("kind") == "user_message":
            return ""
        if event.get("kind") == "question":
            return str(event.get("text") or "")[:SUMMARY_LIMIT]
    return ""


def summarize(card_id: str, runner: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """这张卡最近一次派单：状态、提问、结论，以及它登记的待核验进展。"""
    store = default_store()
    if runner is None:
        return {"ok": False, "error": "内置执行器不可用"}
    runs = runner().list(card_id)
    if not runs:
        return {"ok": True, "run": None, "message": "这张卡还没有派过单。"}
    run = runs[0]
    events = runner().events(run["id"], 0)
    pending = [{"id": row["id"], "summary": row["summary"]}
               for row in store.list_verifications(card_id=card_id, state="pending", dispatch_id=run["id"])]
    question = open_question(run, events)
    return {"ok": True, "run": {"id": run["id"], "agent": run["agent"], "state": run["state"],
                                 "awaiting_answer": bool(question), "error": run["error"]},
            "question": question,
            "conclusion": _last(events, "turn_ended")[:SUMMARY_LIMIT],
            "pending_verifications": pending,
            "message": ("助手在等用户回答，请告诉用户在面板的派单栏里回答，回答会直接送到助手。" if question else
                        "派单已结束，请总结结果，并带用户到面板里逐条核验待核验进展。" if run["state"] != "running"
                        else "助手还在运行。")}
