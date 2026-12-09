"""候选卡的落地默认值与匹配建议（纯函数，不读写任何存储）。

ADR 0024：候选卡由用户一步确认，落地为日程（entry）、行动卡（card）或追加到某张卡（append）。
这里只回答两件事：用户没有改动时每种落地用候选卡的哪些字段；系统建议选哪一种落地、追加到哪张卡、
为什么。建议只作预选，绝不自行落地。
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional

from storage import normalize_name

LANDING_ACTIONS = ("entry", "card", "append")
OPEN_CARD_STATUSES = ("pending", "in_progress", "blocked", "needs_verification")
ENTRY_FIELDS = ("kind", "title", "category", "start_at", "end_at", "due_at", "location", "notes", "card_id")
CARD_FIELDS = ("name", "category", "background", "goal")


def _text(row: Dict[str, Any], key: str) -> str:
    return str(row.get(key) or "").strip()


def entry_kind(candidate: Dict[str, Any]) -> str:
    return "todo" if _text(candidate, "kind") == "task" else "event"


def landing_defaults(candidate: Dict[str, Any], action: str, categories: Iterable[str]) -> Dict[str, Any]:
    """用户没有改动时，某种落地使用的字段。`categories` 是有效分类 id；候选的分类无效时不带分类。"""
    category = _text(candidate, "category")
    category = category if category in set(categories) else ""
    if action == "entry":
        kind = entry_kind(candidate)
        notes = "\n\n".join(part for part in (_text(candidate, "background"), _text(candidate, "goal")) if part)
        fields: Dict[str, Any] = {"kind": kind, "title": _text(candidate, "summary"), "category": category,
                                  "location": _text(candidate, "location"), "notes": notes}
        if kind == "todo":
            fields["due_at"] = _text(candidate, "due_at")
        else:
            fields.update(start_at=_text(candidate, "start_at"), end_at=_text(candidate, "end_at"))
        return fields
    if action == "card":
        fields = {"name": _text(candidate, "summary"), "background": _text(candidate, "background"),
                  "goal": _text(candidate, "goal")}
        if category:
            fields["category"] = category
        return fields
    if action == "append":
        return {"progress": _text(candidate, "goal") or _text(candidate, "summary")}
    raise ValueError("落地方式无效")


def _similar(left: str, right: str) -> bool:
    left, right = normalize_name(left), normalize_name(right)
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) >= 4 and (left in right or right in left):
        return True
    return min(len(left), len(right)) >= 5 and SequenceMatcher(None, left, right).ratio() >= 0.85


def _open_cards(cards: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [card for card in cards if str(card.get("status") or "in_progress") in OPEN_CARD_STATUSES]


def suggest_landing(candidate: Dict[str, Any], cards: Iterable[Dict[str, Any]],
                    entries: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """返回 {action, card_id, reason, similar_entries}：预选落地方式与理由。action 为空表示没有把握。"""
    open_cards = _open_cards(cards)
    by_id = {str(card.get("id")): card for card in open_cards}
    summary = _text(candidate, "summary")
    result: Dict[str, Any] = {"action": "", "card_id": "", "reason": "", "similar_entries": []}
    target = by_id.get(_text(candidate, "target_project_id"))
    mode = _text(candidate, "mode")
    if target:
        result.update(action="append", card_id=target["id"],
                      reason=f"分析把这条识别为行动卡《{target.get('name', '')}》的进展")
    else:
        found = next((card for card in open_cards if _similar(summary, str(card.get("name") or ""))), None)
        if found:
            result.update(action="append", card_id=found["id"],
                          reason=f"标题与已有行动卡《{found.get('name', '')}》相近，可能是它的进展")
        elif mode == "append":
            result["reason"] = "这是一条进展，但没有找到对应的行动卡，请选择要追加到的卡"
        elif mode == "ongoing" or _text(candidate, "kind") == "card":
            result.update(action="card", reason="持续推进的事项，适合建为行动卡")
        elif _text(candidate, "kind") == "event":
            result.update(action="entry", reason="有明确开始与结束时间，适合建为日程")
        elif _text(candidate, "kind") == "task":
            result.update(action="entry", reason="一件有截止要求的待办，适合建为日程待办")
        else:
            result["reason"] = "类型待确认，请选择落地方式"
    anchor = _text(candidate, "start_at") or _text(candidate, "due_at")
    for entry in entries:
        if not _similar(summary, str(entry.get("title") or "")):
            continue
        when = str(entry.get("start_at") or entry.get("due_at") or "")
        if anchor[:10] and when[:10] and anchor[:10] != when[:10]:
            continue
        result["similar_entries"].append({"id": entry["id"], "title": entry.get("title", ""), "when": when})
    if result["similar_entries"] and result["action"] == "entry":
        result["reason"] += "；已有相似日程，请确认不是重复"
    return result


def default_card(cards: Iterable[Dict[str, Any]], card_id: str) -> Optional[Dict[str, Any]]:
    return next((card for card in cards if card.get("id") == card_id), None)
