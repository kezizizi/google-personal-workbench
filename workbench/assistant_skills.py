"""内置助手的四项能力：一句话记录、整理收件箱、解释与排障、跨数据检索（ADR 0027，#60）。

全部注册在同一张工具表里（授权范围 assistant）：读类工具直接返回；写类工具在助手调用时只产生提议卡，
用户应用后才用同一个处理函数写入（`ctx.extra["apply"]`）。本模块不导入 assistant_chat（后者导入本模块）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import onboarding
import wechat_collect_runtime as collect_runtime
import wechat_rules
from candidate_landing import _similar, suggest_landing
from dispatch_history import read_dispatch_history
from inbox import MAX_BATCH, apply_candidates, apply_verifications
from storage import load_json, normal_wechat_archive_bytes, recent_wechat_files
from store import Actor, InvalidInput, StoreError, default_store
from workbench_tools import SCOPE_ASSISTANT, Tool, ToolContext, ToolError, object_schema, register

WRITE_TOOLS = {"create_entry", "create_card", "inbox_batch", "propose_collection_scope"}

_S = {"type": "string"}
_PROPOSE_REASON = {"type": "string", "maxLength": 500, "description": "为什么这样提议，一句话"}
_PROPOSED = ("已生成提议卡，尚未执行；用户在面板里点“应用”后才会生效。请告诉用户你提议了什么，不要说已经完成。")
_WEEKDAYS = "一二三四五六日"
_SNIPPET = 160
_SEARCH_LIMIT = 20


def _actor() -> Actor:
    return Actor(kind="assistant", name="内置助手", source="palette")


def _store_errors(function):
    def wrapped(ctx: ToolContext, args: Dict[str, Any]):
        try:
            return function(ctx, args)
        except StoreError as exc:
            raise ToolError(exc.code, str(exc), exc.status) from exc
    wrapped.__name__ = function.__name__
    return wrapped


def _propose(ctx: ToolContext, name: str, args: Dict[str, Any], summary: str, reason: str,
             card: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    proposal = default_store().create_proposal(
        name, args, summary=summary, reason=reason, card_id=card["id"] if card else "",
        card_name=card["name"] if card else "", context=ctx.extra.get("context") or {})
    ctx.extra.setdefault("proposals", []).append(proposal)
    return {"ok": True, "proposed": True, "proposal_id": proposal["id"], "message": _PROPOSED}


def _propose_collection_scope(ctx: ToolContext, args: Dict[str, Any]):
    try:
        rules = wechat_rules.normalize_rules(args["rules"])
        if not rules:
            raise ValueError("请至少提出一条会话规则。")
        if ctx.extra.get("apply"):
            onboarding.save_wechat_filters({"add_scope_rules": rules})
            return {"ok": True}
    except ValueError as exc:
        raise ToolError("invalid_arguments", str(exc)) from exc
    reason = args.get("reason", "")
    return _propose(ctx, "propose_collection_scope", {"rules": rules, "reason": reason},
                    f"更新 {len(rules)} 条微信采集规则", reason)


def _scan_wechat_sessions(ctx: ToolContext, args: Dict[str, Any]):
    """只读扫描：对话里只返回会话数量。名称要等用户在设置里看过披露并同意后，才由那个流程发给模型（ADR-0044）。"""
    import wechat_scope_board
    try:
        return wechat_scope_board.scan_summary()
    except wechat_scope_board.ScopeError as exc:
        raise ToolError("scan_failed", str(exc), exc.status) from exc


_SCOPE_OVERVIEW_KEYWORDS = ("采集范围", "采集规则", "微信规则", "微信采集")
_DEFAULT_SCOPE_NOTE = "新会话默认先仅归档、等你确认。"
_COLLECT_STATE_LABELS = {
    "done": "完成", "partial": "部分完成", "failed": "失败",
    "interrupted": "已中断", "running": "进行中", "stalled": "停滞",
}


def _pending_new_sessions_count(document: Dict[str, Any], rules: List[Dict[str, str]]) -> int:
    from config import WECHAT_ARCHIVE_ONLY_DIR, resolve_wechat_child

    directory = resolve_wechat_child(_wechat_dir(), WECHAT_ARCHIVE_ONLY_DIR)
    try:
        sessions = wechat_rules.pending_archive_sessions(directory)
    except (OSError, ValueError):
        return 0
    if not sessions or not isinstance(sessions, dict):
        return 0
    raw_session_rules = document.get("session_rules") if isinstance(document.get("session_rules"), dict) else {}
    fixed = document.get("sessions") or () if not document.get("dynamic_only") else ()
    summary = wechat_rules.summarize(
        sessions.values(), rules=rules, session_rules=raw_session_rules,
        filters=wechat_rules.builtin_filters(document), fixed_names=fixed,
    )
    return sum(1 for row in summary["rows"] if row["source"] == "pending")


def _last_collection_summary() -> Dict[str, Any]:
    try:
        runs = collect_runtime.status(1)
    except Exception:  # noqa: BLE001
        runs = {}
    last_run = runs.get("last_run") if isinstance(runs, dict) else None
    if isinstance(last_run, dict):
        at = last_run.get("finished_at") or last_run.get("started_at")
        state = last_run.get("state")
        state_label = _COLLECT_STATE_LABELS.get(str(state or ""), str(state or "未知"))
        parts = [f"最近一次采集{state_label}"]
        if at:
            parts[0] += f"（{at}）"
        outcomes = last_run.get("outcomes")
        if isinstance(outcomes, dict):
            nums = [f"{k}={v}" for k, v in outcomes.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if nums:
                parts.append("，".join(nums))
        if last_run.get("error"):
            parts.append(f"原因：{_clip(str(last_run['error']), 80)}")
        return {"at": at, "state": state, "summary": "；".join(parts)}
    try:
        from scripts.wechat_collector import last_collection_start
        stamp = last_collection_start(_wechat_dir() / "_watermark.json")
    except (OSError, ValueError, ImportError):
        stamp = None
    if stamp:
        return {"at": stamp, "state": None, "summary": f"最近一次采集于 {stamp}"}
    return {"at": None, "state": None, "summary": "尚无采集记录"}


def _read_wechat_scope_summary() -> Dict[str, Any]:
    """只读读取当前微信采集范围概况，绝不返回会话 ID 或按 ID 设置的会话名称。"""
    document = _wechat_document()
    try:
        rules = wechat_rules.effective_rules(document)
    except ValueError:
        rules = []
    raw_session_rules = document.get("session_rules") if isinstance(document.get("session_rules"), dict) else {}
    session_rules = {str(k): v for k, v in raw_session_rules.items() if v in wechat_rules.ACTIONS}

    per_id_map: Dict[str, str] = {}
    for rule in rules:
        if rule["match"] == "id":
            per_id_map[rule["value"]] = rule["action"]
    for sid, action in session_rules.items():
        per_id_map[sid] = action

    per_id = {"collect": 0, "archive_only": 0, "exclude": 0, "total": 0}
    for action in per_id_map.values():
        per_id[action] += 1
    per_id["total"] = len(per_id_map)

    counts = {k: per_id[k] for k in ("collect", "archive_only", "exclude")}
    user_rules: Dict[str, List[Dict[str, str]]] = {"keyword": [], "name": [], "kind": []}
    for rule in rules:
        if rule["match"] == "id":
            continue
        counts[rule["action"]] += 1
        entry = {
            "scope": rule["scope"],
            "action": rule["action"],
            "action_label": wechat_rules.ACTION_LABELS[rule["action"]],
        }
        if rule["match"] != "kind":
            entry["value"] = rule["value"]
        if rule["match"] in user_rules:
            user_rules[rule["match"]].append(entry)
    counts["total"] = counts["collect"] + counts["archive_only"] + counts["exclude"]

    configured = counts["total"] > 0
    pending_count = _pending_new_sessions_count(document, rules)
    last_collection = _last_collection_summary()
    if not configured:
        summary = f"尚未配置微信采集规则。待确认新会话 {pending_count} 个；{last_collection['summary']}。{_DEFAULT_SCOPE_NOTE}"
    else:
        summary = (
            f"当前共有 {counts['total']} 条采集范围规则/设定（采集并分析 {counts['collect']}、"
            f"仅归档 {counts['archive_only']}、不采集 {counts['exclude']}），"
            f"其中按会话 ID 设置 {per_id['total']} 个；待确认新会话 {pending_count} 个；"
            f"{last_collection['summary']}。{_DEFAULT_SCOPE_NOTE}"
        )
    return {
        "configured": configured,
        "counts": counts,
        "rules": user_rules,
        "per_id": per_id,
        "pending_new_sessions": pending_count,
        "last_collection": last_collection,
        "default_behavior": _DEFAULT_SCOPE_NOTE,
        "summary": summary,
    }


def _read_wechat_scope(ctx: ToolContext, args: Dict[str, Any]):
    return _read_wechat_scope_summary()


def _find_card(ref: str, ctx: ToolContext) -> Optional[Dict[str, Any]]:
    """卡片引用：编号、current（当前打开的卡片）或卡片名称（唯一匹配）。找不到或有歧义就报错，不猜。"""
    ref = (ref or "").strip()
    if not ref:
        return None
    store = default_store()
    if ref == "current":
        current = (ctx.extra.get("context") or {}).get("card_id")
        if not current:
            raise ToolError("no_card_in_context", "当前没有打开的卡片，请说明是哪一张卡")
        ref = current
    cards = store.list_cards()
    by_id = next((card for card in cards if card["id"] == ref), None)
    if by_id:
        return by_id
    live = [card for card in cards if card.get("status") not in {"archived", "deprecated"}]
    exact = [card for card in live if card["name"].strip().casefold() == ref.casefold()]
    found = exact or [card for card in live if ref.casefold() in card["name"].casefold()]
    if len(found) == 1:
        return found[0]
    if not found:
        raise ToolError("card_not_found", f"没有找到名为「{ref}」的卡片")
    raise ToolError("card_ambiguous", "有多张卡片匹配「" + ref + "」：" + "、".join(card["name"] for card in found[:5]))


def _category_id(ref: str) -> str:
    ref = (ref or "").strip()
    if not ref:
        return ""
    for category in default_store().list_categories():
        if ref in {str(category.get("id")), str(category.get("name"))}:
            return str(category["id"])
    raise ToolError("category_not_found", f"没有名为「{ref}」的分类")


# ---------------------------------------------------------------- 一句话记录

_RECURRENCE = object_schema({
    "frequency": {"type": "string", "enum": ["daily", "weekly", "monthly"],
                  "description": "daily 每天；weekly 每周（需 weekdays）；monthly 每月（需 month_day）"},
    "weekdays": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6},
                 "description": "每周几，0=周一 … 6=周日"},
    "month_day": {"type": "integer", "minimum": 1, "maximum": 31},
    "until": {"type": "string", "description": "最后一天 YYYY-MM-DD，可省略"},
}, ("frequency",))


def _recurrence_text(rule: Dict[str, Any]) -> str:
    frequency = rule.get("frequency")
    text = {"daily": "每天", "weekly": "每周" + "、".join("周" + _WEEKDAYS[day] for day in rule.get("weekdays", [])
                                                         if 0 <= day <= 6),
            "monthly": f"每月 {rule.get('month_day', '')} 号"}.get(frequency, "")
    return text + (f"，到 {rule['until']} 止" if rule.get("until") else "")


def _entry_fields(args: Dict[str, Any]) -> Dict[str, Any]:
    fields: Dict[str, Any] = {"title": args["title"].strip(), "kind": args.get("kind", "event")}
    for key in ("start_at", "end_at", "due_at", "location", "notes", "category", "card_id"):
        if args.get(key):
            fields[key] = args[key]
    if fields["kind"] == "todo" and not fields.get("due_at") and fields.get("start_at"):
        fields["due_at"] = fields.pop("start_at")
    if args.get("recurrence"):
        fields["recurrence"] = args["recurrence"]
    return fields


def _entry_summary(fields: Dict[str, Any], card_name: str) -> str:
    when = fields.get("start_at") or fields.get("due_at") or ""
    parts = [when.replace("T", " ")[:16]] if when else []
    if fields.get("recurrence"):
        parts.append(_recurrence_text(fields["recurrence"]) + "重复")
    if card_name:
        parts.append(f"关联《{card_name}》")
    return f"新建{'待办' if fields['kind'] == 'todo' else '日程'}「{fields['title']}」" + (f"（{'，'.join(parts)}）" if parts else "")


@_store_errors
def _create_entry(ctx: ToolContext, args: Dict[str, Any]):
    args = dict(args)
    reason = str(args.pop("reason", "") or "").strip()
    if ctx.extra.get("apply"):
        after, _ = default_store().create_calendar_entry(_entry_fields(args), _actor())
        return {"ok": True, "id": after["id"]}
    card = _find_card(args.pop("card_id", ""), ctx)
    if card:
        args["card_id"] = card["id"]
    if args.get("category"):
        args["category"] = _category_id(args["category"])
    fields = _entry_fields(args)
    default_store().check_calendar_entry(fields)  # 不合法的提议不出现在面板里
    return _propose(ctx, "create_entry", args, _entry_summary(fields, card["name"] if card else ""), reason, card)


@_store_errors
def _create_card(ctx: ToolContext, args: Dict[str, Any]):
    args = dict(args)
    reason = str(args.pop("reason", "") or "").strip()
    if args.get("category"):
        args["category"] = _category_id(args["category"])
    if ctx.extra.get("apply"):
        after, _ = default_store().create_card(args, _actor())
        return {"ok": True, "id": after["id"]}
    default_store().check_card(args)
    return _propose(ctx, "create_card", args, f"新建行动卡「{args['name'].strip()}」", reason)


# ---------------------------------------------------------------- 整理收件箱


def _pending_candidates(store) -> List[Dict[str, Any]]:
    return [row for row in store.list_candidates() if row["state"] == "pending"]


@_store_errors
def _triage_inbox(ctx: ToolContext, args: Dict[str, Any]):
    store = default_store()
    cards, entries = store.list_cards(), store.list_calendar_entries()
    rows = sorted(_pending_candidates(store), key=lambda row: row["id"])
    groups: List[Dict[str, Any]] = []
    placed = set()

    def item(row):
        return {"id": row["id"], "title": row["summary"], "source": row["source"]}

    # 1) 重复：措辞几乎相同的候选，保留最后一条，其余建议忽略。
    for index, row in enumerate(rows):
        if row["id"] in placed:
            continue
        twins = [other for other in rows[index:] if other["id"] not in placed and _similar(row["summary"], other["summary"])]
        if len(twins) > 1:
            for other in twins:
                placed.add(other["id"])
            groups.append({"key": f"dup:{row['id']}", "kind": "duplicates", "title": f"重复的候选：{row['summary']}",
                           "reason": "措辞几乎相同，保留最新一条，其余建议忽略",
                           "suggested_action": {"tool": "inbox_batch", "type": "candidate", "action": "ignore",
                                                "ids": [other["id"] for other in twins[:-1]]},
                           "keep": item(twins[-1]), "items": [item(other) for other in twins[:-1]]})
    # 2) 按落地建议分组：同一张卡的进展、同一类新日程。
    by_card: Dict[str, Dict[str, Any]] = {}
    undecided = []
    for row in rows:
        if row["id"] in placed:
            continue
        suggestion = suggest_landing(row, cards, entries)
        if suggestion["action"] == "append":
            by_card.setdefault(suggestion["card_id"], {"reason": suggestion["reason"], "rows": []})["rows"].append(row)
        elif suggestion["action"]:
            by_card.setdefault("__" + suggestion["action"], {"reason": suggestion["reason"], "rows": []})["rows"].append(row)
        else:
            undecided.append((row, suggestion["reason"]))
    names = {card["id"]: card["name"] for card in cards}
    for key, bucket in by_card.items():
        title = ("追加到《" + names.get(key, key) + "》") if not key.startswith("__") else {"__entry": "建为日程", "__card": "建为行动卡"}.get(key, key)
        groups.append({"key": f"land:{key}", "kind": "landing", "title": title, "reason": bucket["reason"],
                       "suggested_action": {"tool": "inbox_batch", "type": "candidate", "action": "confirm",
                                            "ids": [row["id"] for row in bucket["rows"]]},
                       "items": [item(row) for row in bucket["rows"]]})
    if undecided:
        groups.append({"key": "undecided", "kind": "needs_decision", "title": "需要你决定落地方式",
                       "reason": "没有把握预选落地方式，不能批量确认", "suggested_action": None,
                       "items": [{**item(row), "why": why} for row, why in undecided]})
    # 3) 待核验：按卡片分组，只建议逐条核对，不建议批量确认。
    verifications: Dict[str, List[Dict[str, Any]]] = {}
    for row in store.list_verifications(state="pending"):
        verifications.setdefault(row["card_id"], []).append(row)
    for card_id, group in verifications.items():
        groups.append({"key": f"verify:{card_id}", "kind": "verification", "title": f"《{names.get(card_id, card_id)}》的待核验进展",
                       "reason": "助手报告的进展要你核对内容", "suggested_action": None,
                       "items": [{"id": row["id"], "title": row["summary"], "source": row["agent"]} for row in group]})
    left = store.list_proposals(state="pending", where="inbox")
    if left:
        groups.append({"key": "proposals", "kind": "proposals", "title": "没来得及答复的提议",
                       "reason": "关闭面板时未答复，可在收件箱应用或不要", "suggested_action": None,
                       "items": [{"id": row["id"], "title": row["summary"], "source": "命令面板"} for row in left]})
    return {"groups": groups, "pending_candidates": len(rows),
            "hint": "把分组里 suggested_action 的 ids 交给 inbox_batch 生成批量提议卡；没有 suggested_action 的分组只汇报，不要批量处理。"}


_BATCH_ACTIONS = {"candidate": ("confirm", "ignore"), "verification": ("confirm", "return")}
_ACTION_NAMES = {"confirm": "确认", "ignore": "忽略", "return": "退回"}


@_store_errors
def _inbox_batch(ctx: ToolContext, args: Dict[str, Any]):
    kind, action = args["type"], args["action"]
    if action not in _BATCH_ACTIONS[kind]:
        raise ToolError("invalid_arguments", f"{'候选卡' if kind == 'candidate' else '待核验'}只能" +
                        "或".join(_ACTION_NAMES[name] for name in _BATCH_ACTIONS[kind]))
    store = default_store()
    reason = str(args.get("reason") or "").strip()
    items = args["items"]
    if not items or len(items) > MAX_BATCH:
        raise ToolError("invalid_arguments", f"items 必须是 1 到 {MAX_BATCH} 条")
    if ctx.extra.get("apply"):
        run = apply_candidates if kind == "candidate" else apply_verifications
        results = run(store, action, items)
        failed = [row for row in results if not row["ok"]]
        if failed and len(failed) == len(results):
            return {"ok": False, "error": "；".join(row["error"] for row in failed[:3])}
        return {"ok": True, "applied": len(results) - len(failed), "failed": [
            {"id": row["id"], "error": row["error"]} for row in failed]}
    if len({item["id"] for item in items}) != len(items):
        raise ToolError("invalid_arguments", "items 里有重复的编号")
    rows, missing, handled = [], [], []
    for item in items:
        try:
            row = store.get_candidate(item["id"]) if kind == "candidate" else store.get_verification(item["id"])
        except StoreError:
            missing.append(item["id"])
            continue
        (rows if row["state"] == "pending" else handled).append(row)
    if missing or handled:
        raise ToolError("invalid_arguments", "有条目不存在或已处理：" + "、".join(missing + [row["id"] for row in handled]))
    if kind == "candidate" and action == "confirm":
        cards, entries = store.list_cards(), store.list_calendar_entries()
        unsure = [row["id"] for row in rows if not suggest_landing(row, cards, entries)["action"]]
        if unsure:
            raise ToolError("needs_decision", "这些候选没有把握的落地方式，不能批量确认：" + "、".join(unsure))
    # 提议里固定每条当时的版本；应用时对不上的条目会各自报冲突。
    pinned = [{"id": row["id"], "expected_revision": row["revision"],
               **({"reason": next((item.get("reason", "") for item in items if item["id"] == row["id"]), "")}
                  if action == "return" else {})} for row in rows]
    summary = f"批量{_ACTION_NAMES[action]} {len(rows)} 条{'候选卡' if kind == 'candidate' else '待核验进展'}：" + \
        "、".join(row["summary"] for row in rows[:5]) + ("…" if len(rows) > 5 else "")
    return _propose(ctx, "inbox_batch", {"type": kind, "action": action, "items": pinned}, summary, reason)


# ---------------------------------------------------------------- 解释与排障


def _clip(value: Any, limit: int = _SNIPPET) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


_ENTITY_NAMES = {"card": "卡片", "calendar_entry": "日程", "candidate": "候选卡", "verification": "待核验", "proposal": "提议",
                 "dispatch": "派单", "step": "步骤", "relation": "步骤关系", "category": "分类"}
_ACTION_VERBS = {"created": "创建", "updated": "修改", "deleted": "删除", "applied": "应用", "dismissed": "拒绝", "proposed": "提议",
                 "confirmed": "确认", "returned": "退回", "ignored": "忽略", "asked": "提问", "ended": "结束"}


def _activity_evidence(row: Dict[str, Any]) -> Dict[str, Any]:
    actor = row.get("actor") or {}
    who = actor.get("name") or {"user": "用户", "system": "工作台", "candidate": "候选确认", "assistant": "助手"}.get(actor.get("kind"), "")
    changed = "、".join(list((row.get("changes") or {}))[:6])
    extra = row.get("summary") or (row.get("question") if row.get("action") == "asked" else "") or row.get("reason") or ""
    text = f"{who}{_ACTION_VERBS.get(row.get('action'), row.get('action'))}{_ENTITY_NAMES.get(row.get('entity'), row.get('entity'))}"
    return {"kind": "activity", "id": row.get("id"), "at": row.get("at"),
            "text": text + (f"（改了：{changed}）" if changed else "") + (f"：{_clip(extra, 80)}" if extra else "")}


def _dispatch_evidence(row: Dict[str, Any]) -> Dict[str, Any]:
    outcome = row.get("outcome") or {}
    validation = row.get("validation") or {}
    problems = validation.get("problems") or validation.get("errors") or []
    bits = [f"通道 {row.get('channel')}", f"助手 {'、'.join(row.get('agents') or []) or '未指定'}"]
    if outcome:
        bits.append(f"结果 {outcome.get('state', '')} {_clip(outcome.get('error') or outcome.get('last_summary'), 100)}".strip())
    if problems:
        bits.append("校验：" + _clip("；".join(str(p) for p in problems), 100))
    return {"kind": "dispatch", "id": row.get("id"), "at": row.get("timestamp"), "text": "派单记录：" + "，".join(bits)}


def _scope_decision(chat: str) -> Optional[Dict[str, Any]]:
    """这个会话名按现行规则会怎样（采集 / 仅归档 / 不采集）。只按名称与关键词判断。"""
    document = _wechat_document()
    try:
        rules = wechat_rules.effective_rules(document)
    except ValueError:
        return None
    by_name = [{**rule, "scope": "any"} for rule in rules if rule["match"] in {"name", "keyword"}]
    result = wechat_rules.resolve_action({"chat": chat, "username": "", "is_group": False}, rules=by_name)
    return result if result["source"] == "rule" else None


@_store_errors
def _explain_why(ctx: ToolContext, args: Dict[str, Any]):
    store = default_store()
    evidence: List[Dict[str, Any]] = []
    card = _find_card(args.get("card_id", ""), ctx) if args.get("card_id") else None
    dispatch_id = str(args.get("dispatch_id") or "").strip()
    topic = str(args.get("topic") or "").strip()
    limit = int(args.get("limit", 15))
    if card:
        evidence.append({"kind": "card", "id": card["id"], "text": f"卡片《{card['name']}》当前状态 {card['status']}"})
        evidence += [_activity_evidence(row) for row in store.list_activity(card_id=card["id"], limit=limit)]
        for row in store.list_verifications(card_id=card["id"]):
            if row["state"] != "confirmed":
                evidence.append({"kind": "verification", "id": row["id"], "at": row["created_at"],
                                 "text": f"待核验（{row['state']}）：{_clip(row['summary'], 80)}" +
                                         (f"；退回原因：{row['return_reason']}" if row["return_reason"] else "")})
        evidence += [_dispatch_evidence(row) for row in read_dispatch_history(project_id=card["id"], limit=5)]
    if dispatch_id:
        rows = [row for row in read_dispatch_history(limit=None) if row.get("id") == dispatch_id]
        evidence += [_dispatch_evidence(row) for row in rows]
        evidence += [_activity_evidence(row) for row in store.list_activity(entity="dispatch", entity_id=dispatch_id, limit=limit)]
        if not rows:
            evidence.append({"kind": "missing", "id": dispatch_id, "text": "没有找到这次派单的记录"})
    if topic:
        for row in store.list_candidates():
            if row["state"] != "pending" and (_similar(topic, row["summary"]) or topic in row["evidence"] or topic in row["summary"]):
                evidence.append({"kind": "candidate", "id": row["id"], "text": f"候选「{_clip(row['summary'], 60)}」状态 {row['state']}" +
                                 (f"，原因：{row['review_reason']}" if row["review_reason"] else "")})
        decision = _scope_decision(topic)
        if decision:
            evidence.append({"kind": "wechat_scope", "id": topic, "text": f"会话「{topic}」{decision['reason']}，所以不会进入分析"})
        elif any(keyword in topic for keyword in _SCOPE_OVERVIEW_KEYWORDS):
            evidence.append({"kind": "wechat_scope", "id": "scope", "text": _read_wechat_scope_summary()["summary"]})
        for row in store.list_proposals():
            if _similar(topic, row["summary"]) or topic in row["summary"]:
                evidence.append({"kind": "proposal", "id": row["id"], "at": row["created_at"],
                                 "text": f"提议「{_clip(row['summary'], 60)}」状态 {row['state']}" + (f"，{row['error']}" if row["error"] else "")})
    evidence = evidence[:60]
    ctx.extra.setdefault("evidence", []).extend(evidence)
    return {"evidence": evidence,
            "instruction": "只依据 evidence 回答，并在回答末尾写“依据：”列出用到的条目（类型与编号）；evidence 为空就说没有找到依据，不要猜测原因。"}


def append_evidence(reply: str, evidence: List[Dict[str, Any]]) -> str:
    """模型用了解释工具却没写依据时，由工作台补上，保证每个解释都带出处。"""
    if not evidence or "依据" in reply:
        return reply
    lines = [f"- {row['kind']}:{row['id']}　{row['text']}" for row in evidence[:8] if row.get("id")]
    return reply.rstrip() + "\n\n依据：\n" + "\n".join(lines) if lines else reply


# ---------------------------------------------------------------- 检索


def _wechat_dir() -> Path:
    import assistant_chat  # 测试与运行时刷新都改写 assistant_chat.WECHAT_DIR；延后导入避免循环

    return Path(assistant_chat.WECHAT_DIR)


def _wechat_document() -> Dict[str, Any]:
    try:
        path = onboarding.wechat_config_path()
        document = load_json(path) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _off_model_scope() -> Tuple[set, List[Any], int]:
    """不允许读的会话：按名称的规则、按关键词的规则（对会话名生效）、归档这层判断不了的 id 规则条数。"""
    labels, _ = collect_runtime.off_model_rules(onboarding.wechat_config_path())
    patterns, unresolved = [], 0
    try:
        rules = wechat_rules.effective_rules(_wechat_document())
    except ValueError:
        rules = []
    for rule in rules:
        if rule.get("action") not in {"archive_only", "exclude"}:
            continue
        if rule["match"] == "keyword":
            try:
                patterns.append(re.compile(rule["value"], re.IGNORECASE))
            except re.error:
                unresolved += 1
        elif rule["match"] == "id":
            unresolved += 1
    return labels, patterns, unresolved


_SECTION = re.compile(r"^### (.+?)（\d+ 条）\s*$", re.M)


def scoped_archive_text(path: Path) -> str:
    """整份归档的正文，但仅归档与不采集的会话（连同扫描统计表里的名字）已整段剔除。"""
    from wechat_archive import _structured_scope_labels, _strip_archive_only_sections

    text = normal_wechat_archive_bytes(path).decode("utf-8", errors="replace")
    structured = _structured_scope_labels(path)
    if structured is not None:
        return _strip_archive_only_sections(text, structured)[0]
    labels, patterns, _ = _off_model_scope()
    named = {mark.group(1).strip().casefold() for mark in _SECTION.finditer(text)
             if any(pattern.search(mark.group(1)) for pattern in patterns)}
    return _strip_archive_only_sections(text, labels | named)[0]


def _search_wechat(words: List[str], chat: str, limit: int) -> Dict[str, Any]:
    from wechat_archive import _structured_scope_labels

    labels, patterns, unresolved = _off_model_scope()
    directory = _wechat_dir()
    hits: List[Dict[str, Any]] = []
    skipped = 0
    for path in recent_wechat_files(directory, "*_wechat_raw.md")[:30]:
        try:
            text = normal_wechat_archive_bytes(path).decode("utf-8", errors="replace")
            structured = _structured_scope_labels(path)
        except OSError:
            continue
        marks = list(_SECTION.finditer(text))
        for index, mark in enumerate(marks):
            name = mark.group(1).strip()
            denied = (name.casefold() in structured if structured is not None else
                      name.casefold() in labels or any(pattern.search(name) for pattern in patterns))
            if denied:
                skipped += 1
                continue
            if chat and chat.casefold() not in name.casefold():
                continue
            body = text[mark.end():marks[index + 1].start() if index + 1 < len(marks) else len(text)]
            for line in body.splitlines():
                line = line.strip()
                if line.startswith("- ") and all(word in line.casefold() for word in words):
                    hits.append({"source": "wechat", "ref": f"{path.name}#{name}", "chat": name, "file": path.name,
                                 "snippet": _clip(line[2:])})
                    if len(hits) >= limit:
                        return {"hits": hits, "skipped_sessions": skipped, "unresolved_rules": unresolved}
    return {"hits": hits, "skipped_sessions": skipped, "unresolved_rules": unresolved}


def _matches(words: List[str], *parts: Any) -> bool:
    haystack = "\n".join(str(part or "") for part in parts).casefold()
    return all(word in haystack for word in words)


def _snippet(words: List[str], *parts: Any) -> str:
    for part in parts:
        text = " ".join(str(part or "").split())
        folded = text.casefold()
        found = [folded.find(word) for word in words if word in folded]
        if found:
            return _clip(text[max(0, min(found) - 30):], _SNIPPET)
    return ""


@_store_errors
def _search_workbench(ctx: ToolContext, args: Dict[str, Any]):
    words = [word for word in args["query"].casefold().split() if word]
    if not words:
        raise ToolError("invalid_arguments", "query 不能为空")
    sources = set(args.get("sources") or ["cards", "schedule", "dispatches", "wechat"])
    limit = int(args.get("limit", _SEARCH_LIMIT))
    store = default_store()
    hits: List[Dict[str, Any]] = []
    if "cards" in sources:
        for card in store.list_card_contexts():
            parts = [card.get("name"), card.get("background"), card.get("goal"), card.get("completion_criteria"),
                     *card.get("completed", []), *[step.get("text") or "" for step in card.get("steps", [])]]
            if _matches(words, *parts):
                hits.append({"source": "card", "ref": f"card:{card['id']}", "title": card["name"],
                             "snippet": _snippet(words, *parts)})
    if "schedule" in sources:
        for entry in store.list_calendar_entries():
            parts = [entry.get("title"), entry.get("notes"), entry.get("location")]
            if _matches(words, *parts):
                hits.append({"source": "schedule", "ref": f"entry:{entry['id']}", "title": entry.get("title"),
                             "when": entry.get("start_at") or entry.get("due_at") or "", "snippet": _snippet(words, *parts)})
    if "dispatches" in sources:
        for row in read_dispatch_history(limit=300):
            outcome = row.get("outcome") or {}
            parts = [row.get("project_name"), *(row.get("selected_node_texts") or []), row.get("final_prompt"),
                     outcome.get("last_summary"), outcome.get("error")]
            if _matches(words, *parts):
                hits.append({"source": "dispatch", "ref": f"dispatch:{row.get('id')}", "title": row.get("project_name") or "",
                             "when": row.get("timestamp") or "", "snippet": _snippet(words, *parts[2:], *parts[:2])})
    result: Dict[str, Any] = {"query": args["query"]}
    if "wechat" in sources:
        wechat = _search_wechat(words, str(args.get("chat") or "").strip(), limit)
        hits += wechat["hits"]
        result["wechat_scope"] = {"skipped_sessions": wechat["skipped_sessions"], "unresolved_rules": wechat["unresolved_rules"],
                                  "note": "仅归档与不采集的会话不在检索范围内"}
    result["hits"] = hits[:limit * 4]
    result["truncated"] = len(hits) > limit * 4
    return result


# ---------------------------------------------------------------- 注册

register(Tool(
    "propose_collection_scope", "把用户描述的微信会话类别组成一组采集规则，整组应用后才生效。先问用户在相关会话里的角色、代表性群名和希望如何处理各类会话。不要用仅归档的消息推断类别。",
    object_schema({"rules": {"type": "array", "minItems": 1, "maxItems": 30, "items": object_schema({
        "match": {"type": "string", "enum": ["kind", "keyword", "name"]},
        "value": {"type": "string", "maxLength": 256, "description": "名称或关键词。仅按群聊/私聊分类时留空"},
        "scope": {"type": "string", "enum": list(wechat_rules.SCOPES)},
        "action": {"type": "string", "enum": list(wechat_rules.ACTIONS)},
    }, ("match", "scope", "action"))}, "reason": _PROPOSE_REASON}, ("rules",)),
    (SCOPE_ASSISTANT,), _propose_collection_scope, writes=True))

register(Tool(
    "scan_wechat_sessions",
    "只读扫描近 30 天活跃的微信会话（上限 300 个），只统计数量，不读取任何聊天内容，也不会把会话名放进对话。"
    "用户想让你帮忙设置采集范围时先调用它，再请用户打开「设置 → 微信采集」点「让助手帮我设置」，由那个流程披露并取得同意。",
    object_schema({}), (SCOPE_ASSISTANT,), _scan_wechat_sessions))

register(Tool(
    "read_wechat_scope",
    "只读读取当前已配置的微信采集范围概况：三种状态（采集并分析/仅归档/不采集）的规则命中数、"
    "用户手写的关键词/会话名/整类规则原文、按会话 ID 设置的数量分布（不返回会话 ID 或这些会话的名称）、"
    "待确认新会话数量、最近一次采集时间与结果摘要，以及默认策略说明。不读取任何聊天内容。",
    object_schema({}), (SCOPE_ASSISTANT,), _read_wechat_scope))

register(Tool(
    "create_entry",
    "一句话记录日程或待办（用户应用提议卡后才生效）。支持每天/每周几/每月几号重复，可关联行动卡。"
    "时间用 ISO 格式 YYYY-MM-DDTHH:MM；相对日期（下周三等）按系统提示里的今天推算。card_id 可填卡片编号、卡片名称或 current。",
    object_schema({"title": {"type": "string", "minLength": 1, "maxLength": 200}, "kind": {"type": "string", "enum": ["event", "todo"], "description": "event 有开始时间的日程；todo 有截止日期的待办"},
                   "start_at": _S, "end_at": _S, "due_at": _S, "recurrence": _RECURRENCE, "card_id": _S, "category": _S,
                   "location": _S, "notes": _S, "reason": _PROPOSE_REASON}, ("title",)),
    (SCOPE_ASSISTANT,), _create_entry, writes=True))
register(Tool(
    "create_card", "一句话记录一张新的行动卡（用户应用提议卡后才生效）。",
    object_schema({"name": {"type": "string", "minLength": 1, "maxLength": 200}, "goal": _S, "background": _S, "category": _S,
                   "completion_criteria": _S, "due_at": _S, "reason": _PROPOSE_REASON}, ("name",)),
    (SCOPE_ASSISTANT,), _create_card, writes=True))
register(Tool(
    "triage_inbox", "整理收件箱：把待处理的候选卡、待核验进展、未答复提议分组（重复、同一张卡的进展、需要决定的），并给出批量建议。只读。",
    object_schema({}), (SCOPE_ASSISTANT,), _triage_inbox))
register(Tool(
    "inbox_batch", "对一组收件箱条目生成批量提议卡：候选卡可确认（按系统预选落地）或忽略，待核验可确认或退回。用户应用后才执行。",
    object_schema({"type": {"type": "string", "enum": ["candidate", "verification"]},
                   "action": {"type": "string", "enum": ["confirm", "ignore", "return"]},
                   "items": {"type": "array", "maxItems": MAX_BATCH, "items": object_schema(
                       {"id": {"type": "string", "minLength": 1}, "expected_revision": {"type": "integer"},
                        "reason": {"type": "string", "maxLength": 500}}, ("id",))},
                   "reason": _PROPOSE_REASON}, ("type", "action", "items")),
    (SCOPE_ASSISTANT,), _inbox_batch, writes=True))
register(Tool(
    "explain_why", "解释“为什么”：按卡片动态、待核验记录、派单记录与诊断、候选卡状态、微信会话采集规则取依据。"
    "card_id 可填编号、名称或 current；dispatch_id 是派单编号；topic 是想问的事（如一条消息或会话名）。回答必须附依据。",
    object_schema({"card_id": _S, "dispatch_id": _S, "topic": {"type": "string", "maxLength": 500},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
    (SCOPE_ASSISTANT,), _explain_why))
register(Tool(
    "search_workbench", "在卡片、日程、派单记录、微信记录里按关键词检索（空格分隔，全部命中才算），结果带出处。"
    "微信只检索允许分析的会话，仅归档与不采集的会话不会出现；可用 chat 限定会话名。替代读取整份微信文件。",
    object_schema({"query": {"type": "string", "minLength": 1, "maxLength": 200},
                   "sources": {"type": "array", "items": {"type": "string", "enum": ["cards", "schedule", "dispatches", "wechat"]}},
                   "chat": {"type": "string", "maxLength": 100},
                   "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, ("query",)),
    (SCOPE_ASSISTANT,), _search_workbench))
