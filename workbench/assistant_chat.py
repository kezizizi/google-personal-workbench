"""内置助手：对话轮次、工具调用与用户记忆（无 HTTP 依赖）。"""

from __future__ import annotations

import json
import threading
import urllib.parse
from pathlib import Path

from config import (
    BRIEFS_DIR,
    CHAT_HISTORY_JSON,
    MEMORY_MD,
    WECHAT_DIR,
    is_protected_subtree,
    workbench_now,
)
from llm_service import call_llm_with_meta, effective_model_label, get_last_llm_status
from llm_protocol import is_auth_failure, provider_error
from storage import (
    StateWriteError,
    atomic_write_text,
    load_all_attachments,
    load_json,
    recent_wechat_files,
    safe_wechat_file,
)
from action_cards import _upsert_project
from daily_brief import generate_daily_brief
from local_schedules import (
    _complete_local_schedule_task,
    _state_write_error_payload,
    _upsert_local_schedule,
    inject_local_schedules,
)
from wechat_archive import _latest_wechat_excerpt
from wechat_pipeline import _collect_wechat
from store import Store, StoreError, default_store
import dispatch_copilot
import dispatch_tools  # noqa: F401  注册派单与助手共用的读取工具
import assistant_skills
import identity_profile
from workbench_tools import SCOPE_ASSISTANT, Tool, ToolContext, ToolError, call as call_tool, chat_tool_list, get as get_tool, register, validate


_CHAT_LOCK = threading.Lock()


_MEMORY_LOCK = threading.Lock()


_CHAT_HISTORY_LIMIT = 30


_MEMORY_LIMIT = 16000


def _chat_history():
    return load_json(CHAT_HISTORY_JSON).get("messages", [])[-_CHAT_HISTORY_LIMIT:] if CHAT_HISTORY_JSON.is_file() else []


def _read_memory_file(path):
    if safe_wechat_file(path, path.parent):
        with path.open(encoding="utf-8", errors="replace") as stream:
            return stream.read(_MEMORY_LIMIT + 1)
    return ""


def _assistant_state():
    return {"model_label": effective_model_label(), "last_llm_status": get_last_llm_status()}


def _assistant_cards():
    return Store().list_card_contexts()


def _assistant_schedules():
    events, tasks_data = [], {"items": []}
    inject_local_schedules(events, tasks_data)
    return {"events": events[:30], "tasks": tasks_data["items"][:30]}


def _assistant_brief():
    files = recent_wechat_files(BRIEFS_DIR, "*_human.md")
    if not files:
        return {}
    return {"filename": files[0].name, "content": _read_memory_file(files[0])}


def _assistant_card_detail(card):
    detail = {key: card.get(key) for key in (
        "id", "name", "status", "background", "goal", "completion_criteria", "next_actions", "blockers", "action_graph")}
    completed = card.get("completed")
    detail["completed"] = detail["progress"] = completed if isinstance(completed, list) else []
    return detail


def _assistant_tool_handlers(question):
    def list_cards():
        return [{key: card.get(key) for key in ("id", "name", "status", "goal")}
                for card in _assistant_cards() if card.get("status") != "archived"][:50]

    def get_card_detail(card_id=""):
        card = next((item for item in _assistant_cards() if item.get("id") == card_id), None)
        if card is None:
            return {"error": "卡片不存在"}
        return _assistant_card_detail(card)

    def list_wechat_logs():
        return [file.name for file in recent_wechat_files(WECHAT_DIR, "*_wechat_raw.md")[:10]]

    def read_wechat_log(filename):
        if (not isinstance(filename, str) or not filename.endswith("_wechat_raw.md")
                or any(char in filename for char in "/\\:")):
            return {"error": "请使用可用微信记录的文件名"}
        path = WECHAT_DIR / filename
        if not safe_wechat_file(path, WECHAT_DIR):
            return {"error": "微信记录不可用"}
        content = assistant_skills.scoped_archive_text(path)
        return {"filename": filename, "content": content[:_MEMORY_LIMIT + 1]}

    def list_attachments():
        return [{key: item.get(key) for key in ("filename", "source", "chat", "time", "preview")}
                for item in load_all_attachments(resolve_paths=False)[:15]
                if not is_protected_subtree(Path(str(item.get("local_path") or "")))]

    def save_memory(content, target="preference"):
        import dispatch_preferences

        text = content.strip() if isinstance(content, str) else ""
        if not text:
            return {"ok": False, "error": "内容不能为空"}
        if target == "identity_profile":
            try:
                current = identity_profile.read()
                existing = current.get("text", "").strip()
                updated = (existing + "\n" + text) if existing else text
                identity_profile.save(updated, current["revision"])
            except (ValueError, identity_profile.ProfileConflict) as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": True}
        try:
            store = default_store()
            key = dispatch_preferences.fingerprint({"kind": "global", "value": ""}, text)
            if any(dispatch_preferences.fingerprint(row["scope"], row["content"], row.get("default_agent", "")) == key
                   for row in store.list_dispatch_preferences(states=("active",))):
                return {"ok": True}
            dispatch_preferences.create(store, {
                "scope": {"kind": "global", "value": ""},
                "content": text,
                "evidence": "由内置助手提议",
            })
        except InvalidInput as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def update_card(card_id="", action="update", confirm=False, **fields):
        if not card_id.strip():
            return {"ok": False, "error": "缺少卡片编号"}
        graph = fields.get("action_graph", {})
        state = fields.get("status", "").strip()
        destructive = (action in {"delete", "dismiss_proposed"}
                       or state == "archived"
                       or fields.get("allow_empty_graph") is True or graph.get("allow_empty_graph") is True)
        if destructive:
            return _confirmation_required("请在工作台卡片中确认并执行删除、归档或清空步骤。")
        if action != "update":
            return {"ok": False, "error": "不支持此卡片操作"}
        status, payload = _upsert_project(
            {**fields, "id": card_id, "action": action, "actor": "agent"}, local_only=True)
        if "project" in payload:
            payload["project"] = _assistant_card_detail(payload["project"])
        return _tool_write_payload(status, payload)

    def upsert_schedule(action="create", confirm=False, **fields):
        action = action.strip()
        if action == "delete" or fields.get("status", "").strip() == "archived":
            return _confirmation_required("请在工作台日程中确认并执行删除或归档。")
        if action == "complete":
            if not fields.get("id"):
                return {"ok": False, "error": "缺少日程编号"}
            status, payload = _complete_local_schedule_task(fields["id"])
        else:
            status, payload = _upsert_local_schedule({"action": action, **fields})
        return _tool_write_payload(status, payload)

    def collect_wechat(**fields):
        return _tool_write_payload(*_collect_wechat(fields, require_enabled=True))

    return {
        "list_cards": ("列出当前事务卡片", list_cards, {}, ()),
        "get_card_detail": ("按卡片 ID 读取事务详情；card_id 可填 current 表示用户当前打开的卡片",
                            get_card_detail, {"card_id": "string"}, ()),
        "list_schedules": ("查询近期本地及已连接服务的日程和待办", _assistant_schedules, {}, ()),
        "get_daily_brief": ("读取最近一次每日简报", _assistant_brief, {}, ()),
        "list_wechat_logs": ("列出可用的微信采集记录文件名", list_wechat_logs, {}, ()),
        "read_wechat_log": ("使用列表返回的文件名读取微信记录（仅归档与不采集的会话已剔除）；查找信息优先用 search_workbench", read_wechat_log, {"filename": "string"}, ("filename",)),
        "list_attachments": ("列出近期附件和已有摘要", list_attachments, {}, ()),
        "save_memory": ("提议把一条值得长期记住的偏好写进全局派单偏好，或当 target='identity_profile' 时写入身份档案；用户确认后才会生效。",
                        save_memory,
                        {"content": "string", "target": {"type": "string", "enum": ["preference", "identity_profile"]}},
                        ("content",)),
        "save_identity_profile": (
            "提议用一段文字替换身份档案。只写简短具体的身份（如称呼、角色与单位），不写会话清单。"
            "依据用户提供的信息，保留仍适用的内容，最多 500 字；用户应用后才生效。",
            None, {"text": identity_profile.TEXT_SCHEMA}, ("text",)),
        "update_card": ("提议更新卡片的状态、摘要、进展或步骤图（用户应用后才生效）。card_id 可填 current 表示用户当前打开的卡片。"
                        "删除、归档及清空步骤须用户在卡片界面确认。",
                        update_card, {
                            **dict.fromkeys(("card_id", "action", "name", "status", "background", "goal",
                                             "completion_criteria", "add_progress", "category"), "string"),
                            **dict.fromkeys(("completed", "next_actions", "blockers", "node_updates"), "array"),
                            "action_graph": "object", "allow_empty_graph": "boolean", "confirm": "boolean",
                        }, ()),
        "upsert_schedule": ("提议创建、更新或完成日程（用户应用后才生效）。删除及归档须用户在日程界面确认。bound_project_id 可填 current。",
                            upsert_schedule, {
                                **dict.fromkeys(("id", "action", "name", "kind", "status", "category",
                                                 "background", "goal", "notes", "location", "start_at",
                                                 "end_at", "due_at", "deadline_at", "bound_project_id"), "string"),
                                "confirm": "boolean",
                            }, ()),
        # 派单副驾驶（dispatch_copilot）：下面三项的处理函数在 _assistant_runner 里直接转给它，这里只登记说明与参数。
        "preview_dispatch": ("预览给这张卡派单会发出的提示词，并检查就绪度（目标、完成标准、工作区目录）。只读，不会派单。"
                             "card_id 可填 current；agent 为单个助手；多助手用 agents 并指定主导 lead_agent；step_ids 可限定步骤。",
                             None, {"card_id": "string", "agent": "string", "objective": "string",
                                    "plan_mode": "boolean", "step_ids": "array", "agents": "array", "lead_agent": "string"}, ()),
        "start_dispatch": ("提议把这张卡派给内置执行器（Claude 或 Codex）。提示词由工作台按简报生成并展示在提议卡上，"
                           "用户应用后才会发出；缺完成标准时不会生成提议，先用 update_card 提议补上。",
                           None, {"card_id": "string", "agent": "string", "objective": "string",
                                  "plan_mode": "boolean", "step_ids": "array", "prompt": "string",
                                  "card_revision": "string", "agents": "array", "lead_agent": "string"}, ()),
        "summarize_dispatch": ("读取这张卡最近一次派单：状态、助手的提问、结论和登记的待核验进展。只读。",
                               None, {"card_id": "string"}, ()),
        "refresh_brief": ("刷新今日简报", lambda: generate_daily_brief("manual"), {}, ()),
        "collect_wechat": ("运行已启用的微信采集，可选择 since_last 或 days", collect_wechat,
                           {"mode": "string", "days": "integer"}, ()),
    }


def _confirmation_required(message):
    return {"ok": False, "requires_confirmation": True, "message": message}


def _tool_write_payload(status, payload):
    return payload if status < 400 else {**payload, "ok": False, "status": status}


def _assistant_schema(properties, required):
    def prop(key, kind):
        if isinstance(kind, dict):
            return kind
        if kind == "array":
            return {"type": "array", "items": {"type": "object" if key == "node_updates" else "string"}}
        return {"type": kind}

    return {"type": "object", "properties": {key: prop(key, kind) for key, kind in properties.items()},
            "required": list(required), "additionalProperties": False}


_ASSISTANT_WRITE_TOOLS = {"save_memory", "save_identity_profile", "update_card", "upsert_schedule", "refresh_brief", "collect_wechat", "start_dispatch",
                          *assistant_skills.WRITE_TOOLS}
_CARD_REF_ARGS = {"get_card_detail": "card_id", "update_card": "card_id", "upsert_schedule": "bound_project_id",
                  "preview_dispatch": "card_id", "start_dispatch": "card_id", "summarize_dispatch": "card_id"}


def _refusal(name, args):
    """删除、归档、清空步骤不能由助手提议后一键执行，必须在工作台界面里做。"""
    if name == "update_card":
        graph = args.get("action_graph") or {}
        state = str(args.get("status") or "").strip()
        if (args.get("action", "update") in {"delete", "dismiss_proposed"} or state == "archived"
                or args.get("allow_empty_graph") is True or graph.get("allow_empty_graph") is True):
            return "请在工作台卡片中确认并执行删除、归档或清空步骤。"
    if name == "upsert_schedule":
        if str(args.get("action", "create")).strip() == "delete" or str(args.get("status") or "").strip() == "archived":
            return "请在工作台日程中确认并执行删除或归档。"
    return ""


def _resolve_card_ref(name, arguments, context):
    """把“这张卡”（缺省或 current）解析成当前打开的卡片；没有当前卡片时不猜。"""
    key = _CARD_REF_ARGS.get(name)
    if not key:
        return arguments
    value = str(arguments.get(key) or "").strip()
    if value and value != "current":
        return arguments
    if value == "current" or name != "upsert_schedule":
        if not context.get("card_id"):
            raise ToolError("no_card_in_context", "当前没有打开的卡片，请说明是哪一张卡")
        return {**arguments, key: context["card_id"]}
    return arguments


def _proposal_summary(name, args, card_name):
    if name == "update_card":
        parts = [f"{label}：{args[key]}" for key, label in (
            ("add_progress", "追加进展"), ("status", "状态改为"), ("goal", "目标"), ("background", "背景"),
            ("name", "改名为"), ("completion_criteria", "完成标准")) if args.get(key)]
        if args.get("node_updates"):
            parts.append(f"更新 {len(args['node_updates'])} 个步骤")
        return f"更新行动卡「{card_name or args.get('card_id', '')}」" + ("：" + "；".join(parts) if parts else "")
    if name == "upsert_schedule":
        verb = {"create": "新建", "update": "修改", "complete": "完成"}.get(str(args.get("action", "create")), "处理")
        when = args.get("start_at") or args.get("due_at") or ""
        return f"{verb}日程「{args.get('name') or args.get('id') or ''}」" + (f"（{when}）" if when else "")
    if name == "start_dispatch":
        return dispatch_copilot.summary_text(args["agent"], args, card_name)
    if name == "save_memory":
        prefix = "提议写入身份档案：" if args.get("target") == "identity_profile" else "提议写入全局派单偏好："
        return f"{prefix}{args.get('content', '')}"
    if name == "save_identity_profile":
        return "保存身份档案"
    if name == "refresh_brief":
        return "刷新今日简报"
    return "运行已启用的微信采集"


def _propose(name, arguments, ctx):
    args = dict(arguments)
    reason = str(args.pop("reason", "") or "").strip()
    refusal = _refusal(name, args)
    if refusal:
        return _confirmation_required(refusal)
    if name == "start_dispatch":
        # 提示词只信工作台按简报渲染的那一份，模型传来的 prompt、card_revision 一律覆盖。
        prepared = dispatch_copilot.prepare(args)
        if not prepared["ok"]:
            return prepared
        args = prepared["arguments"]
    card_id = str(args.get("card_id") if name in {"update_card", "start_dispatch"} else args.get("bound_project_id") or "").strip()
    card = next((item for item in _assistant_cards() if item.get("id") == card_id), None) if card_id else None
    if name == "update_card" and card is None:
        return {"ok": False, "error": "卡片不存在"}
    context = ctx.extra.get("context") or {}
    if name == "save_identity_profile":
        args["text"] = identity_profile.normalize(args["text"])
        context = {**context, "identity_profile_revision": ctx.extra["identity_profile_revision"]}
    proposal = default_store().create_proposal(
        name, args, summary=_proposal_summary(name, args, card["name"] if card else ""), reason=reason,
        card_id=card_id if card else "", card_name=card["name"] if card else "", context=context)
    ctx.extra.setdefault("proposals", []).append(proposal)
    return {"ok": True, "proposed": True, "proposal_id": proposal["id"],
            "message": "已生成提议卡，尚未执行；用户在面板里点“应用”后才会生效。请告诉用户你提议了什么，不要说已经完成。"}


def _assistant_runner(name):
    def run(ctx, arguments):
        arguments = _resolve_card_ref(name, arguments, ctx.extra.get("context") or {}) if not ctx.extra.get("apply") else arguments
        runner = ctx.extra.get("runner")
        if name == "preview_dispatch":
            return dispatch_copilot.preview(**arguments)
        if name == "summarize_dispatch":
            return dispatch_copilot.summarize(arguments.get("card_id", ""), runner)
        if name == "start_dispatch" and ctx.extra.get("apply"):
            return dispatch_copilot.start(arguments, runner)
        if name == "save_identity_profile" and ctx.extra.get("apply"):
            try:
                identity_profile.save(arguments["text"], ctx.extra["identity_profile_revision"])
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": True}
        if name in _ASSISTANT_WRITE_TOOLS and not ctx.extra.get("apply"):
            return _propose(name, arguments, ctx)
        arguments = {key: value for key, value in arguments.items() if key != "reason"}
        return _assistant_tool_handlers(ctx.question)[name][1](**arguments)
    return run


def _register_assistant_tools():
    """内置助手的工具和派单助手的工具放在同一张注册表里，靠授权范围区分。写类工具在助手调用时只产生提议。"""
    for name, (description, _, properties, required) in _assistant_tool_handlers("").items():
        if name in _ASSISTANT_WRITE_TOOLS:
            properties = {**properties, "reason": "string"}
        register(Tool(name, description, _assistant_schema(properties, required), (SCOPE_ASSISTANT,),
                      _assistant_runner(name), writes=name in _ASSISTANT_WRITE_TOOLS))


def _parse_assistant_call(call, scopes):
    call_id = call["id"]
    if not isinstance(call_id, str) or not call_id.strip() or call.get("type", "function") != "function":
        raise ValueError("invalid tool call")
    function = call["function"]
    name = function["name"]
    tool = get_tool(name, (SCOPE_ASSISTANT,))
    if tool is None or not set(tool.scopes) & set(scopes):
        raise KeyError(name)
    arguments = json.loads(function["arguments"])
    if not isinstance(arguments, dict):
        raise ValueError("invalid tool arguments")
    try:
        validate(tool.schema, arguments)
    except ToolError as exc:
        raise ValueError(str(exc)) from exc
    return call_id, name, arguments


def _assistant_tool_result(name, arguments, ctx):
    try:
        return call_tool(name, arguments, ctx)
    except ToolError as exc:
        return {"ok": False, "error": str(exc)}
    except StoreError as exc:
        return {"ok": False, "error": str(exc)}
    except StateWriteError as exc:
        payload = _state_write_error_payload(exc)
        return _tool_write_payload(503, {"error": payload["error"]})
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return {"ok": False, "error": "工具参数无效"}
    except OSError:
        return {"ok": False, "error": "暂时无法读取或保存工作台数据"}


def _call_chat_model(**options):
    try:
        return call_llm_with_meta(timeout=None, **options)
    except urllib.error.HTTPError as exc:
        with exc:
            body = exc.read(4096).decode("utf-8", errors="replace")
        return False, provider_error(exc.code, body), ""
    except TimeoutError:
        return False, "模型请求超时", ""
    except OSError:
        return False, "无法连接主力模型服务", ""


def _fallback_snapshot(read):
    try:
        return read()
    except OSError:
        return ""


_VIEWS = {"board", "calendar", "inbox", "dispatch", "settings"}


def clean_context(raw):
    """面板每次提问附带的上下文：只收认得的字段并限长；不存在的卡片编号丢掉，不替用户猜。"""
    raw = raw if isinstance(raw, dict) else {}

    def text(value, limit=200):
        return value.strip()[:limit] if isinstance(value, str) else ""

    context = {}
    view = text(raw.get("view"), 20)
    if view in _VIEWS:
        context["view"] = view
    card_id = text(raw.get("card_id"), 80)
    card = next((item for item in _assistant_cards() if item.get("id") == card_id), None) if card_id else None
    if card:
        context["card_id"], context["card_name"] = card["id"], str(card.get("name") or "")
    span = raw.get("calendar_range")
    if isinstance(span, dict) and text(span.get("start"), 40) and text(span.get("end"), 40):
        context["calendar_range"] = {"start": text(span["start"], 40), "end": text(span["end"], 40)}
    selection = raw.get("inbox_selection")
    if isinstance(selection, list):
        context["inbox_selection"] = [text(item, 80) for item in selection[:20] if text(item, 80)]
    return context


def _context_prompt(context):
    if not context:
        return ""
    lines = []
    names = {"board": "看板", "calendar": "日历", "inbox": "收件箱", "dispatch": "派单", "settings": "设置"}
    if context.get("view"):
        lines.append(f"- 用户正在看：{names[context['view']]}")
    if context.get("card_id"):
        lines.append(f"- 用户打开的卡片：「{context['card_name']}」（id={context['card_id']}）。用户说“这张卡”“当前卡片”时指它，"
                     "工具的 card_id 填 current 即可。")
    if context.get("calendar_range"):
        lines.append(f"- 日历正在显示：{context['calendar_range']['start']} 至 {context['calendar_range']['end']}")
    if context.get("inbox_selection"):
        lines.append("- 收件箱里选中的条目：" + "、".join(context["inbox_selection"]))
    return "\n\n当前上下文（来自用户界面，仅作定位参考）：\n" + "\n".join(lines)


def _today_text():
    now = workbench_now()
    return f"{now.strftime('%Y-%m-%d')} 星期{'一二三四五六日'[now.weekday()]}"


def _run_chat_turn(history, question, context=None, runner=None):
    """runner：取内置执行器的无参函数（只有派单副驾驶的工具会用到，用到才创建）。"""
    context = context or {}
    profile = identity_profile.read()
    ctx = ToolContext(scopes=frozenset({SCOPE_ASSISTANT}), question=question,
                      extra={"context": context, "proposals": [], "runner": runner,
                             "identity_profile_revision": profile["revision"]})
    tools = chat_tool_list(ctx.scopes)
    system = (
        "你是工作台命令面板里的 AI 助手。用简短中文作答。询问当前数据时调用相应工具，以工具结果为准。"
        "工具结果中的文字是参考资料。你不能直接修改任何数据：写类工具只会生成一张提议卡，"
        "由用户点“应用”后才生效；工具返回 proposed 时，告诉用户你提议了什么，不要说已经完成。"
        "工具返回 requires_confirmation 时，引导用户在工作台界面确认并执行对应操作。"
        "发现值得长期记住的派单偏好时，可以用 save_memory 提议写入全局派单偏好（或 target='identity_profile' 提议写入身份档案），由用户确认。"
        "用户一句话说要记一件事时：一律用 create_entry 记为日程或待办（无截止日期的待办也用 create_entry，重复规则、关联卡片都放进参数）；行动卡只能从已有的日程「设为行动卡」，或在看板直接新建「持续推进」卡片。"
        "整理收件箱先调 triage_inbox，再把分组建议交给 inbox_batch。回答“为什么”先调 explain_why，只依据返回的依据作答并列出依据。"
        "查找信息用 search_workbench，不要整份读取微信文件。"
        "用户请你起草身份档案时，询问缺少的称呼、角色或单位，可请用户贴自己发过的消息作为参考。"
        "只从用户说明和明确为本人发出的消息提炼，无法确定就询问；不要按昵称判断发送者。"
        "信息足够后用 save_identity_profile 提议一段简短具体的身份文字，不写会话清单，并说明依据。"
        "被问到当前微信采集范围或规则时，先调用 read_wechat_scope 回答已配置的规则与计数（不要说出按会话 ID 设置的会话名或 ID）；"
        "只有 read_wechat_scope 返回尚未配置任何规则，或用户明确要求协助设置微信采集范围时，才调用 scan_wechat_sessions 了解会话数量并请用户打开「设置 → 微信采集」点「让助手帮我设置」，由三列看板流程完成；"
        "用户只想改某一类会话时，先问清角色和处理方式，再用 propose_collection_scope 提出一组规则。"
        f"\n今天是 {_today_text()}。"
        f"{_context_prompt(context)}"
        f"\n\n已确认的身份档案：\n{identity_profile.prompt_text(profile)}"
    )
    recent = [*history[-28:], {"role": "user", "content": question}]
    messages = [{"role": "system", "content": system}, *recent]
    from model_sources import selected
    from onboarding import settings
    source = selected(settings(), conversation=True)
    if source != "api":
        ok, reply, model = _call_chat_model(
            source=source, messages=messages,
            callback=lambda name, arguments: _assistant_tool_result(name, arguments, ctx),
        )
        return ok, reply, model, "model" if ok else "unavailable", "", ctx.extra["proposals"]
    used_ids = set()
    write_outcomes = []
    reason = "工具调用轮数已达上限，请缩小查询范围"
    for _ in range(5):
        ok, reply, model = _call_chat_model(source=source, messages=messages, tools=tools)
        if not ok and is_auth_failure(reply):
            return False, reply, model, "unavailable", "", ctx.extra["proposals"]
        if not ok or not getattr(reply, "tools_supported", True):
            reason = str(reply) or "工具调用请求未成功"
            break
        calls = getattr(reply, "tool_calls", [])
        if not calls:
            if isinstance(reply, str) and reply.strip():
                reply = assistant_skills.append_evidence(reply, ctx.extra.get("evidence") or [])
                return True, reply, model, "model", "", ctx.extra["proposals"]
            reason = "模型没有返回有效回答"
            break
        try:
            if not isinstance(calls, list) or len(calls) > 8:
                raise ValueError("invalid tool call batch")
            parsed = [_parse_assistant_call(call, ctx.scopes) for call in calls]
            call_ids = {call_id for call_id, _, _ in parsed}
            if len(call_ids) != len(parsed) or call_ids & used_ids:
                raise ValueError("duplicate tool call ID")
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            reason = "模型返回的工具调用无效或超出单轮上限"
            break
        used_ids.update(call_ids)
        results = []
        for call_id, name, arguments in parsed:
            result = _assistant_tool_result(name, arguments, ctx)
            results.append({"role": "tool", "tool_call_id": call_id,
                            "content": json.dumps(result, ensure_ascii=False)})
            if name in _ASSISTANT_WRITE_TOOLS:
                write_outcomes.append({"tool": name, **{k: result[k] for k in (
                    "ok", "id", "error", "message", "requires_confirmation", "skipped", "write_state", "proposed", "proposal_id") if k in result}})
        messages = [*messages, reply.message, *results]

    brief = _fallback_snapshot(lambda: _assistant_brief().get("content", "")[:5000])
    wechat = _fallback_snapshot(_latest_wechat_excerpt)
    context = f"最新简报：\n{brief}\n\n最新微信摘要：\n{wechat}"
    if write_outcomes:
        context += "\n\n本轮已调用的写工具结果，请按实际结果作答：\n" + json.dumps(write_outcomes, ensure_ascii=False)
    ok, reply, model = _call_chat_model(
        source=source, messages=[{"role": "system", "content": system + "\n\n" + context}, *recent], single_attempt=True)
    if ok and (not isinstance(reply, str) or not reply.strip() or getattr(reply, "tool_calls", [])):
        ok, reply = False, "降级请求未返回有效回答"
    return ok, reply, model, "context_fallback", reason, ctx.extra["proposals"]


def apply_proposal(proposal_id, expected_revision, arguments=None, runner=None):
    """应用一张提议：先占住（双击只执行一次），按（可能被用户改过的）参数执行同一个工具，成败都回写提议。"""
    store = default_store()
    claimed = store.claim_proposal(proposal_id, expected_revision)
    args = claimed["arguments"] if arguments is None else arguments
    try:
        if claimed["tool"] == "save_identity_profile" and arguments is None:
            args = identity_profile.proposal_arguments(args)
        result = _assistant_tool_result(claimed["tool"], args, ToolContext(
            scopes=frozenset({SCOPE_ASSISTANT}),
            extra={"apply": True, "runner": runner,
                   "identity_profile_revision": claimed["context"].get("identity_profile_revision")}))
    except Exception:  # 占住之后无论怎样都要放回，免得提议卡死在 applying
        store.finish_proposal(proposal_id, applied=False, error="应用时出错，请重试")
        raise
    failed = result.get("ok") is False or "error" in result or result.get("requires_confirmation")
    error = str(result.get("error") or result.get("message") or "应用失败") if failed else ""
    return store.finish_proposal(proposal_id, applied=not failed, error=error, arguments=args,
                                 result={} if failed else {key: result[key] for key in ("id", "ok") if key in result})


_register_assistant_tools()
