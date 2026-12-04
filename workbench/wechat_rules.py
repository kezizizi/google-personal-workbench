"""One rule model for WeChat sessions: collect / archive_only / exclude.

The collector used to answer "should this conversation be collected?" across four
separate settings groups (dynamic group blacklists, dynamic context exclusions,
include overrides, per-session rules). Users could not see which one decided, and
an override had to be maintained in a second place. Everything now resolves to a
single action per conversation, decided in a fixed order:

    per-session setting  >  rule  >  built-in filter  >  default (collect)

Rules are sorted by how precise their match is (id beats name beats keyword), so
a precise "collect" rule can rescue a conversation caught by a broad keyword.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple

ACTIONS = ("collect", "archive_only", "exclude")
DEFAULT_ACTION = "collect"
ACTION_LABELS = {"collect": "采集", "archive_only": "仅归档", "exclude": "不采集"}
MATCH_KINDS = ("keyword", "name", "id")
SCOPES = ("group", "private", "any")
# How specific a match is; a more specific hit outranks a broader one.
MATCH_PRECISION = {"keyword": 1, "name": 2, "id": 3}

# Service accounts and WeChat housekeeping entries: never worth collecting, and
# nobody wants to maintain them by hand. A rule or a per-session setting can
# still pull one back in.
BUILTIN_EXCLUDED_USERNAMES = frozenset({
    "brandservicesessionholder", "brandsessionholder", "@placeholder_foldgroup", "weixin", "filehelper",
})
BUILTIN_EXCLUDED_PREFIXES = ("gh_",)
BUILTIN_EXCLUDED_NAMES = frozenset()

LEGACY_EXCLUDE_KEYS = (
    ("dynamic_groups", "exclude_group_keywords", "keyword", "group"),
    ("dynamic_groups", "exclude_group_names", "name", "group"),
    ("dynamic_groups", "exclude_group_usernames", "id", "group"),
    ("dynamic_context", "exclude_names", "name", "private"),
    ("dynamic_context", "exclude_usernames", "id", "private"),
)
LEGACY_COLLECT_KEYS = (
    ("dynamic_groups", "include_override_names", "name", "group"),
    ("dynamic_groups", "include_override_usernames", "id", "group"),
)


def session_kind(session: Dict[str, Any]) -> str:
    return "group" if session.get("is_group") else "private"


def normalize_rules(value: Any) -> List[Dict[str, str]]:
    """Validate a rule list, preserving order."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("微信规则必须是数组。")
    rules: List[Dict[str, str]] = []
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("每条微信规则必须是一个对象。")
        match = str(row.get("match") or "").strip()
        scope = str(row.get("scope") or "any").strip()
        action = str(row.get("action") or "").strip()
        pattern = str(row.get("value") or "")
        if match not in MATCH_KINDS or scope not in SCOPES or action not in ACTIONS:
            raise ValueError("微信规则的匹配方式、范围或状态无效。")
        if not pattern.strip() or len(pattern) > 256 or any(ord(ch) < 32 for ch in pattern):
            raise ValueError("微信规则的匹配内容无效。")
        rules.append({"match": match, "value": pattern.strip(), "scope": scope, "action": action})
    if len(rules) > 500:
        raise ValueError("微信规则最多 500 条。")
    return rules


def rules_from_legacy(document: Dict[str, Any]) -> List[Dict[str, str]]:
    """Translate the older settings groups into rules (read-time compatibility)."""
    if not isinstance(document, dict):
        return []
    rules: List[Dict[str, str]] = []
    for group, key, match, scope in LEGACY_EXCLUDE_KEYS:
        section = document.get(group)
        values = section.get(key) if isinstance(section, dict) else None
        for value in values or []:
            if isinstance(value, str) and value.strip():
                rules.append({"match": match, "value": value.strip(), "scope": scope, "action": "exclude"})
    for group, key, match, scope in LEGACY_COLLECT_KEYS:
        section = document.get(group)
        values = section.get(key) if isinstance(section, dict) else None
        for value in values or []:
            if isinstance(value, str) and value.strip():
                rules.append({"match": match, "value": value.strip(), "scope": scope, "action": "collect"})
    for row in document.get("isolated_sessions") or []:
        if isinstance(row, dict) and isinstance(row.get("chat"), str) and row["chat"].strip():
            rules.append({"match": "name", "value": row["chat"].strip(), "scope": "private",
                          "action": "archive_only"})
    return normalize_rules(rules)


def effective_rules(document: Dict[str, Any]) -> List[Dict[str, str]]:
    """The rule list in force: the new key when present, else translated legacy keys."""
    if isinstance(document, dict) and "rules" in document:
        return normalize_rules(document.get("rules"))
    return rules_from_legacy(document)


def _rule_matches(rule: Dict[str, str], session: Dict[str, Any]) -> bool:
    if rule["scope"] != "any" and rule["scope"] != session_kind(session):
        return False
    username = str(session.get("username") or "")
    name = str(session.get("chat") or "")
    if rule["match"] == "id":
        return username == rule["value"]
    if rule["match"] == "name":
        return name == rule["value"]
    import re

    try:
        return re.search(rule["value"], name, re.IGNORECASE) is not None
    except re.error:
        return False


def builtin_filters(document: Dict[str, Any]) -> Dict[str, Tuple[str, ...]]:
    """Username prefixes / ids / names ignored unless a rule says otherwise."""
    section = document.get("dynamic_context") if isinstance(document, dict) else None
    section = section if isinstance(section, dict) else {}
    prefixes = tuple(str(value) for value in (section.get("exclude_username_prefixes") or []) if str(value))
    usernames = tuple(str(value) for value in (section.get("exclude_usernames") or []) if str(value))
    names = tuple(str(value) for value in (section.get("exclude_names") or []) if str(value))
    return {"prefixes": prefixes, "usernames": usernames, "names": names}


def builtin_action(session: Dict[str, Any], filters: Optional[Dict[str, Tuple[str, ...]]] = None) -> Optional[str]:
    filters = filters or {}
    username = str(session.get("username") or "")
    name = str(session.get("chat") or "")
    if username in BUILTIN_EXCLUDED_USERNAMES or username in (filters.get("usernames") or ()):
        return "exclude"
    if name in BUILTIN_EXCLUDED_NAMES or name in (filters.get("names") or ()):
        return "exclude"
    prefixes = tuple(BUILTIN_EXCLUDED_PREFIXES) + tuple(filters.get("prefixes") or ())
    if any(username.startswith(prefix) for prefix in prefixes):
        return "exclude"
    return None


def resolve_action(
    session: Dict[str, Any],
    *,
    rules: Iterable[Dict[str, str]] = (),
    session_rules: Optional[Dict[str, str]] = None,
    filters: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Dict[str, str]:
    """Decide one conversation's action, with the reason the UI shows."""
    username = str(session.get("username") or "")
    explicit = (session_rules or {}).get(username)
    if explicit in ACTIONS:
        return {"action": explicit, "reason": "手动设定", "source": "session"}

    best: Optional[Tuple[int, int, Dict[str, str]]] = None
    for index, rule in enumerate(rules):
        if _rule_matches(rule, session):
            candidate = (MATCH_PRECISION.get(rule["match"], 0), index, rule)
            if best is None or candidate[:2] >= best[:2]:
                best = candidate
    if best is not None:
        rule = best[2]
        # An ID rule matches something the user never sees; show the conversation
        # name instead, because a reason like 「43557661025@chatroom」 is unreadable.
        if rule["match"] == "id":
            label = str(session.get("chat") or rule["value"])
            detail = "（按会话 ID）"
        elif rule["match"] == "keyword":
            label, detail = rule["value"], "（关键词）"
        else:
            label, detail = rule["value"], ""
        return {"action": rule["action"],
                "reason": f"由规则「{label}」{ACTION_LABELS[rule['action']]}{detail}", "source": "rule"}

    builtin = builtin_action(session, filters)
    if builtin:
        return {"action": builtin, "reason": "系统号，已默认忽略", "source": "builtin"}
    return {"action": DEFAULT_ACTION, "reason": "默认采集", "source": "default"}


def summarize(
    sessions: Iterable[Dict[str, Any]],
    *,
    rules: Iterable[Dict[str, str]] = (),
    session_rules: Optional[Dict[str, str]] = None,
    filters: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Dict[str, Any]:
    """Per-conversation decisions plus counts, for the settings panel."""
    rows = []
    counts = {"collect": 0, "archive_only": 0, "exclude": 0}
    for session in sessions:
        decision = resolve_action(session, rules=rules, session_rules=session_rules, filters=filters)
        counts[decision["action"]] = counts.get(decision["action"], 0) + 1
        rows.append({"id": str(session.get("username") or ""), "name": str(session.get("chat") or ""),
                     "kind": session_kind(session), **decision})
    return {"counts": counts, "total": len(rows), "rows": rows}
