"""收件箱：所有“等我处理”条目的队列（无 HTTP 依赖，ADR 0024）。

队列由若干条目类型组成，每种类型提供自己的列表与确认动作。已有候选卡（candidate）与助手回写的
待核验进展（verification）；建议、新会话待决等类型随各自的工单加入 `ITEM_TYPES`，筛选框架不用改。

候选卡的确认一步落地：建为日程（entry）、建为行动卡（card）或追加到某张卡（append），
由 `Store.confirm_candidate` 在一个事务里完成。系统给出的落地建议只作预选，附理由，
用户可以改；批量确认或忽略时每条各自一个事务，逐条回报结果。
"""

from __future__ import annotations

from typing import Any, Dict, List

import dispatch_preferences
import learning_suggestions
from candidate_landing import suggest_landing
from config import WECHAT_ARCHIVE_ONLY_DIR, WECHAT_DIR, resolve_wechat_child
from store import Actor, InvalidInput, Store, StoreError
import onboarding
import wechat_backfill
import wechat_rules

MAX_BATCH = 100
HANDLED_STATES = ("applied", "ignored", "historical")
CANDIDATE_ACTIONS = ("confirm", "ignore", "restore")

# 条目类型：(id, 中文名)。新增类型时在这里登记并在 `_items_of` 里补一个分支。
ITEM_TYPES = (("candidate", "候选卡"), ("verification", "待核验"), ("proposal", "未答复提议"),
              ("collection_scope", "新会话"), ("review", "派单回顾"), ("preference", "派单偏好建议"),
              ("learning_review", "学习回顾"), ("suggestion", "学习建议"))
VERIFICATION_ACTIONS = ("confirm", "return")
VERIFICATION_HANDLED = ("confirmed", "returned")
PROPOSAL_ACTIONS = ("apply", "dismiss", "defer")
PROPOSAL_HANDLED = ("applied", "dismissed")


def _candidate_items(store: Store, state: str) -> List[Dict[str, Any]]:
    wanted = (lambda row: row["state"] == "pending") if state == "pending" else (lambda row: row["state"] in HANDLED_STATES)
    rows = [row for row in store.list_candidates() if wanted(row)]
    cards = store.list_cards()
    entries = store.list_calendar_entries() if state == "pending" else []
    items = []
    for row in reversed(rows):  # 新到旧
        suggestion = suggest_landing(row, cards, entries) if state == "pending" else None
        items.append({"type": "candidate", "id": row["id"], "state": row["state"], "title": row["summary"],
                      "source": row["source"], "candidate": row, "suggestion": suggestion})
    return items


def _verification_items(store: Store, state: str) -> List[Dict[str, Any]]:
    wanted = (lambda row: row["state"] == "pending") if state == "pending" else (lambda row: row["state"] in VERIFICATION_HANDLED)
    rows = [row for row in store.list_verifications() if wanted(row)]
    cards = {card["id"]: card for card in store.list_cards()}
    items = []
    for row in sorted(rows, key=lambda row: row["created_at"], reverse=True):  # 新到旧
        card = cards.get(row["card_id"])
        items.append({"type": "verification", "id": row["id"], "state": row["state"], "title": row["summary"],
                      "source": row["agent"], "verification": row,
                      "card": {"id": card["id"], "name": card["name"], "status": card["status"]} if card else None})
    return items


def _proposal_items(store: Store, state: str) -> List[Dict[str, Any]]:
    """收件箱里的提议：面板里已答复的不算；只有关闭面板时没答复的（where=inbox）才在这里等用户处理。"""
    if state == "pending":
        rows = store.list_proposals(state="pending", where="inbox")
    else:
        rows = [row for row in store.list_proposals() if row["state"] in PROPOSAL_HANDLED]
    from identity_profile import proposal_arguments

    rows = [{**row, "arguments": proposal_arguments(row["arguments"])} if row["tool"] == "save_identity_profile" else row
            for row in rows]
    return [{"type": "proposal", "id": row["id"], "state": row["state"], "title": row["summary"],
             "source": "命令面板", "proposal": row} for row in reversed(rows)]


def _review_items(store: Store, state: str) -> List[Dict[str, Any]]:
    """每累计 10 次已结束派单的回顾提醒（ADR 0036）：只有一条，回顾运行后消失；没有“已处理”记录。"""
    if state != "pending":
        return []
    count = dispatch_preferences.review_due(store)
    return [{"type": "review", "id": "dispatch-review", "state": "pending",
             "title": f"已有 {count} 次派单结束，可以回顾一下派单习惯", "source": "派单回顾",
             "review": {"count": count}}] if count else []


def _preference_items(store: Store, state: str) -> List[Dict[str, Any]]:
    states = ("suggested",) if state == "pending" else ("active", "dismissed")
    rows = [row for row in store.list_dispatch_preferences(states=states)
            if state == "pending" or row["source"] == "review"]
    return [{"type": "preference", "id": row["id"], "state": row["state"], "title": row["content"],
             "source": "派单回顾", "preference": row} for row in reversed(rows)]


def _learning_review_items(store: Store, state: str) -> List[Dict[str, Any]]:
    """累计 5 条未分析的处理记录或本人消息后的提醒（ADR 0038）：只有一条，分析运行后消失。"""
    if state != "pending":
        return []
    count = learning_suggestions.review_due(store)
    return [{"type": "learning_review", "id": "learning-review", "state": "pending",
             "title": f"有 {count} 条新的处理记录，可以看看有没有值得更新档案或采集范围的地方", "source": "学习建议",
             "review": {"count": count}}] if count else []


def _suggestion_items(store: Store, state: str) -> List[Dict[str, Any]]:
    states = ("suggested",) if state == "pending" else ("accepted", "dismissed")
    return [{"type": "suggestion", "id": row["id"], "state": row["state"], "title": row["reason"] or "学习建议",
             "source": "身份档案" if row["kind"] == "identity" else "采集范围", "suggestion": row}
            for row in reversed(store.list_learning_suggestions(states=states))]


def _items_of(store: Store, item_type: str, state: str) -> List[Dict[str, Any]]:
    if item_type == "candidate":
        return _candidate_items(store, state)
    if item_type == "verification":
        return _verification_items(store, state)
    if item_type == "proposal":
        return _proposal_items(store, state)
    if item_type == "review":
        return _review_items(store, state)
    if item_type == "preference":
        return _preference_items(store, state)
    if item_type == "learning_review":
        return _learning_review_items(store, state)
    if item_type == "suggestion":
        return _suggestion_items(store, state)
    if item_type == "collection_scope":
        return _scope_items(state)
    return []


def _scope_items(state: str = "pending") -> List[Dict[str, Any]]:
    directory = resolve_wechat_child(WECHAT_DIR, WECHAT_ARCHIVE_ONLY_DIR)
    try:
        sessions = wechat_rules.pending_archive_sessions(directory)
    except (OSError, ValueError):
        return []  # 索引损坏时不显示新会话，也不能让整个收件箱打不开
    if not sessions or not isinstance(sessions, dict):
        return []
    preferences = onboarding.wechat_filter_config()
    rows = wechat_rules.summarize(sessions.values(), rules=preferences["rules"],
                                  session_rules=preferences["session_rules"],
                                  fixed_names=preferences["sessions"] if not preferences["dynamic_only"] else ())
    if state == "handled":
        return [{"type": "collection_scope", "id": row["id"], "state": "handled", "title": row["name"],
                 "source": "微信", "kind": row["kind"], "action": row["action"], "reason": row["reason"]}
                for row in reversed(rows["rows"]) if row["source"] != "pending"]
    return [{"type": "collection_scope", "id": row["id"], "state": "pending", "title": row["name"],
             "source": "微信", "kind": row["kind"]} for row in reversed(rows["rows"]) if row["source"] == "pending"]


def build_queue(store: Store, *, item_type: str = "", state: str = "pending") -> Dict[str, Any]:
    """收件箱列表：每种类型的待处理数量，以及（可按类型筛选的）条目。"""
    if state not in {"pending", "handled"}:
        raise InvalidInput("state 必须是 pending 或 handled")
    known = {name for name, _ in ITEM_TYPES}
    if item_type and item_type not in known:
        return {"types": _type_counts(store), "items": []}
    types = [item_type] if item_type else [name for name, _ in ITEM_TYPES]
    queue = {"types": _type_counts(store),
             "items": [item for name in types for item in _items_of(store, name, state)]}
    try:
        backfill = wechat_backfill.inbox_status()
    except Exception:  # noqa: BLE001 - 补分析的状态读不出来，不能让收件箱整个打不开
        backfill = None
    if backfill and state == "pending":
        queue["backfill"] = backfill
    return queue


def _pending_of(store: Store, item_type: str) -> int:
    """待处理数量；只数，不算落地建议。"""
    if item_type == "candidate":
        return sum(row["state"] == "pending" for row in store.list_candidates())
    if item_type == "verification":
        return len(store.list_verifications(state="pending"))
    if item_type == "proposal":
        return len(store.list_proposals(state="pending", where="inbox"))
    if item_type == "review":
        return 1 if dispatch_preferences.review_due(store) else 0
    if item_type == "preference":
        return len(store.list_dispatch_preferences(states=("suggested",)))
    if item_type == "learning_review":
        return 1 if learning_suggestions.review_due(store) else 0
    if item_type == "suggestion":
        return len(store.list_learning_suggestions(states=("suggested",)))
    if item_type == "collection_scope":
        return len(_scope_items())
    return 0


def _type_counts(store: Store) -> List[Dict[str, Any]]:
    return [{"type": name, "label": label, "count": _pending_of(store, name)} for name, label in ITEM_TYPES]


def type_counts(store: Store) -> List[Dict[str, Any]]:
    """各类型的待处理数（总览与侧栏徽标、看板摘要共用，保证与收件箱一致）。"""
    return _type_counts(store)


def pending_count(store: Store) -> int:
    return sum(row["count"] for row in _type_counts(store))


def _default_landing(store: Store, candidate_id: str) -> Dict[str, Any]:
    """没带落地方式时采用系统建议；没有把握的条目不能批量确认。"""
    row = store.get_candidate(candidate_id)
    suggestion = suggest_landing(row, store.list_cards(), store.list_calendar_entries())
    if not suggestion["action"]:
        raise InvalidInput(suggestion["reason"] or "请先选择落地方式")
    landing = {"action": suggestion["action"]}
    if suggestion["action"] == "append":
        landing["card_id"] = suggestion["card_id"]
    return landing


def apply_candidates(store: Store, action: str, items: Any) -> List[Dict[str, Any]]:
    """对一批候选卡确认、忽略或恢复；每条一个事务，逐条返回 ok 或错误。"""
    if action not in CANDIDATE_ACTIONS:
        raise InvalidInput("操作必须是 confirm、ignore 或 restore")
    if not isinstance(items, list) or not items or len(items) > MAX_BATCH:
        raise InvalidInput(f"items 必须是 1 到 {MAX_BATCH} 条")
    results: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        candidate_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(candidate_id, str) or not candidate_id or candidate_id in seen:
            raise InvalidInput("每条都需要不重复的候选卡 id")
        seen.add(candidate_id)
        expected = item.get("expected_revision")
        try:
            if action == "confirm":
                landing = item.get("landing") or _default_landing(store, candidate_id)
                candidate, result, _ = store.confirm_candidate(candidate_id, expected, landing)
                results.append({"id": candidate_id, "ok": True, "candidate": candidate, "result": result})
            else:
                method = store.ignore_candidate if action == "ignore" else store.restore_candidate
                extra = (item.get("reason"),) if action == "ignore" else ()
                candidate, _ = method(candidate_id, expected, Actor(source="inbox"), *extra)
                results.append({"id": candidate_id, "ok": True, "candidate": candidate})
        except StoreError as exc:
            results.append({"id": candidate_id, "ok": False, "error": str(exc), "code": exc.code})
    return results


def apply_verifications(store: Store, action: str, items: Any) -> List[Dict[str, Any]]:
    """对一批待核验条目确认或退回；每条一个事务，逐条返回 ok 或错误。退回可带原因。"""
    if action not in VERIFICATION_ACTIONS:
        raise InvalidInput("操作必须是 confirm 或 return")
    if not isinstance(items, list) or not items or len(items) > MAX_BATCH:
        raise InvalidInput(f"items 必须是 1 到 {MAX_BATCH} 条")
    results: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        verification_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(verification_id, str) or not verification_id or verification_id in seen:
            raise InvalidInput("每条都需要不重复的待核验 id")
        seen.add(verification_id)
        expected = item.get("expected_revision")
        try:
            if action == "confirm":
                verification, card, _ = store.confirm_verification(verification_id, expected)
                results.append({"id": verification_id, "ok": True, "verification": verification, "card": card})
            else:
                verification, _ = store.return_verification(verification_id, expected, item.get("reason", ""))
                results.append({"id": verification_id, "ok": True, "verification": verification})
        except StoreError as exc:
            results.append({"id": verification_id, "ok": False, "error": str(exc), "code": exc.code})
    return results


def apply_proposals(store: Store, action: str, items: Any, runner: Any = None) -> List[Dict[str, Any]]:
    """对助手提议应用、不要或转入收件箱；每条各自处理，逐条返回结果。

    apply 可带 `arguments`（用户修改后的参数）；执行失败的提议保持待答复并带原因。
    runner 是取内置执行器的无参函数，派单提议应用时才会用到。
    defer 是命令面板关闭时调用：不带 items 表示把面板里所有没答复的提议转入收件箱。
    """
    if action not in PROPOSAL_ACTIONS:
        raise InvalidInput("操作必须是 apply、dismiss 或 defer")
    if action == "defer":
        ids = [item.get("id") for item in items or [] if isinstance(item, dict) and isinstance(item.get("id"), str)]
        return [{"ok": True, "moved": store.defer_proposals(ids or None)}]
    if not isinstance(items, list) or not items or len(items) > MAX_BATCH:
        raise InvalidInput(f"items 必须是 1 到 {MAX_BATCH} 条")
    from assistant_chat import apply_proposal  # 延后导入：助手模块依赖较重
    from workbench_tools import validate, get as get_tool, ToolError

    results: List[Dict[str, Any]] = []
    for item in items:
        proposal_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(proposal_id, str) or not proposal_id:
            raise InvalidInput("每条都需要提议 id")
        expected, arguments = item.get("expected_revision"), item.get("arguments")
        try:
            if action == "dismiss":
                results.append({"id": proposal_id, "ok": True, "proposal": store.dismiss_proposal(proposal_id, expected)})
                continue
            if arguments is not None:
                tool = get_tool(store.get_proposal(proposal_id)["tool"], ("assistant",))
                try:
                    validate(tool.schema, arguments)
                except ToolError as exc:
                    raise InvalidInput(str(exc)) from exc
            proposal = apply_proposal(proposal_id, expected, arguments, runner)
            ok = proposal["state"] == "applied"
            results.append({"id": proposal_id, "ok": ok, "proposal": proposal, **({} if ok else {"error": proposal["error"]})})
        except StoreError as exc:
            results.append({"id": proposal_id, "ok": False, "error": str(exc), "code": exc.code})
    return results


def apply_preferences(store: Store, action: str, items: Any) -> List[Dict[str, Any]]:
    """接受或拒绝回顾给出的偏好建议；接受时可带用户改过的 scope、content。每条各自处理。"""
    if action not in ("accept", "dismiss"):
        raise InvalidInput("操作必须是 accept 或 dismiss")
    if not isinstance(items, list) or not items or len(items) > MAX_BATCH:
        raise InvalidInput(f"items 必须是 1 到 {MAX_BATCH} 条")
    results: List[Dict[str, Any]] = []
    for item in items:
        preference_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(preference_id, str) or not preference_id:
            raise InvalidInput("每条都需要偏好建议 id")
        try:
            row = dispatch_preferences.answer_suggestion(store, preference_id, item.get("expected_revision"),
                                                         action == "accept", item)
            results.append({"id": preference_id, "ok": True, "preference": row})
        except StoreError as exc:
            results.append({"id": preference_id, "ok": False, "error": str(exc), "code": exc.code})
    return results


def apply_suggestions(store: Store, action: str, items: Any) -> List[Dict[str, Any]]:
    """接受或拒绝学习建议；接受时可带用户改过的 change。每条各自处理，写入路径与手动编辑相同。"""
    if action not in ("accept", "dismiss"):
        raise InvalidInput("操作必须是 accept 或 dismiss")
    if not isinstance(items, list) or not items or len(items) > MAX_BATCH:
        raise InvalidInput(f"items 必须是 1 到 {MAX_BATCH} 条")
    results: List[Dict[str, Any]] = []
    for item in items:
        suggestion_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(suggestion_id, str) or not suggestion_id:
            raise InvalidInput("每条都需要学习建议 id")
        try:
            row = learning_suggestions.answer(store, suggestion_id, item.get("expected_revision"), action == "accept", item)
            results.append({"id": suggestion_id, "ok": True, "suggestion": row})
        except StoreError as exc:
            results.append({"id": suggestion_id, "ok": False, "error": str(exc), "code": exc.code})
    return results
