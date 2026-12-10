"""助手引导的采集范围：扫描会话名 → 判断身份 → 三列看板 → 应用（ADR-0044）。

流程在服务端按步骤把关，界面只是展示：
    scan      只读扫描近 30 天活跃的会话，只留下名称、类型、最近活跃、消息条数；扫描结果只放内存
    identity  用户同意披露后，模型根据会话名起草一段身份文字（尚未写入任何地方）
    confirm   用户改好并确认后，才写入身份档案（#77 的文本框）
    classify  模型把每个会话放进三列之一并给一行理由；输出经过校验，失败即停、不留部分结果
    apply     一次性写入规则（经 onboarding.save_wechat_filters，#79 的补分析挂在它前后），写前备份，可撤销一次
发给模型的提示词只由本模块从扫描结果拼出：会话名、类型、活跃时间、消息条数、已确认的身份文字；
会话 ID 用 s1、s2… 代替，消息内容从不进入这里。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import analysis_stream
import identity_profile
import llm_service
import onboarding
import wechat_rules
import workbench_runtime
from config import LOGGER, TEST_MODE
from storage import atomic_write_json, load_json

COLUMNS = ("collect", "archive_only", "exclude")
WINDOW_DAYS = 30
SCAN_LIMIT = 300
REASON_LIMIT = 60
NAME_LIMIT = 40
KEYWORD_SHARE = 0.3     # 一条关键词最多命中扫描到的会话的这个比例
KEYWORD_LIMIT = 5
KEYWORD_PATTERN_LIMIT = 64
RULE_LIMIT = 500
FAKE_SESSIONS_ENV = "WORKBENCH_FAKE_WECHAT_SESSIONS"
UNDO_NAME = "wechat.scope-undo.json"
_lock = threading.RLock()


class ScopeError(Exception):
    """A readable reason a step could not be done; `status` is the HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class _Scan:
    def __init__(self, rows: List[Dict[str, Any]]):
        self.id = uuid.uuid4().hex
        self.rows = rows
        self.keys = {f"s{index}": row["id"] for index, row in enumerate(rows, start=1)}
        self.consent = False
        self.identity_revision: Optional[str] = None
        self.board: Optional[List[Dict[str, Any]]] = None
        self.keywords: List[Dict[str, Any]] = []


_current: Optional[_Scan] = None


# ------------------------------------------------------------------ 只读扫描

def _read_sessions() -> List[Dict[str, Any]]:
    """会话列表的原始行。测试模式只读环境变量指向的假会话文件，从不调用真实的 wechat-cli。"""
    if TEST_MODE:
        path = os.environ.get(FAKE_SESSIONS_ENV, "")
        if not path:
            raise ScopeError(403, "隔离测试实例不可读取本机微信会话。")
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    cli = onboarding.discover_wechat()
    if not cli:
        raise ScopeError(409, "请先安装并检测微信采集工具。")
    from wechat_collect_query import fetch_recent_sessions
    rows, error = fetch_recent_sessions(cli, SCAN_LIMIT)
    if error:
        raise ScopeError(502, "无法读取微信会话，请检查微信和采集工具。")
    return rows


def _document() -> Dict[str, Any]:
    return onboarding._wechat_document()


def _decide(row: Dict[str, Any], document: Dict[str, Any]) -> Dict[str, str]:
    fixed = set(document.get("sessions") or ()) if not document.get("dynamic_only") else set()
    return wechat_rules.resolve_action(
        {"username": row["id"], "chat": row["name"], "is_group": row["kind"] == "group"},
        rules=wechat_rules.effective_rules(document),
        session_rules=document.get("session_rules") or {},
        filters=wechat_rules.builtin_filters(document),
        fixed=row["id"] in fixed or row["name"] in fixed)


def scan_rows(raw: List[Any], document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """只拷贝白名单字段；其余字段（可能带最后一条消息的预览）一律丢弃。"""
    from config import protected_wechat_subtrees, WECHAT_DIR
    now = workbench_runtime.clock().now()
    cutoff = now.timestamp() - WINDOW_DAYS * 86400
    isolated = {str(item.get("chat")) for item in document.get("isolated_sessions") or [] if isinstance(item, dict)}
    try:
        protected = {value.casefold() for value in protected_wechat_subtrees(
            WECHAT_DIR, document.get("protected_subtrees") or [])}
    except Exception:  # noqa: BLE001 - 配置有问题时按“没有受保护项”处理，不让扫描失败
        protected = set()
    rows: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        username = str(item.get("username") or "").strip()
        name = str(item.get("chat") or username).strip()
        stamp = item.get("timestamp")
        if (not username or username in seen
                or not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or stamp < cutoff):
            continue
        if name in isolated or username in isolated or name.casefold() in protected:
            continue
        if wechat_rules.builtin_action({"username": username, "chat": name},
                                       wechat_rules.builtin_filters(document)):
            continue
        count = item.get("message_count")
        try:
            last_active = dt.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError, OSError):
            continue
        rows.append({"id": username, "name": name, "kind": "group" if item.get("is_group") else "private",
                     "last_active": last_active,
                     "message_count": count if isinstance(count, int) and not isinstance(count, bool) and count >= 0
                     else None, "_ts": stamp})
        seen.add(username)
    rows.sort(key=lambda row: row["_ts"], reverse=True)
    return [{key: value for key, value in row.items() if key != "_ts"} for row in rows[:SCAN_LIMIT]]


def disclosure(count: int) -> str:
    return f"将发送这 {count} 个会话的名称、类型、最近活跃时间和消息条数给模型，不含聊天内容。"


def scan() -> Dict[str, Any]:
    """读取并保存一次扫描（只在内存里）。返回给用户界面看的清单与披露文字，还没有任何内容发给模型。"""
    global _current
    document = _document()
    rows = scan_rows(_read_sessions(), document)
    state = _Scan(rows)
    with _lock:
        _current = state
    return {"scan_id": state.id, "count": len(rows), "disclosure": disclosure(len(rows)),
            "sessions": [dict(row) for row in rows]}


def scan_summary() -> Dict[str, Any]:
    """内置助手的 scan_wechat_sessions 工具：只告诉助手有多少个会话。名称在用户同意披露之前不进入对话。"""
    result = scan()
    return {"count": result["count"], "scan_id": result["scan_id"],
            "message": ("已只读扫描完成，没有读取任何聊天内容。会话名称不会放进对话；请让用户打开「设置 → 微信采集」，"
                        "点「让助手帮我设置」，看过披露并同意后再继续。")}


def decline(scan_id: str) -> Dict[str, Any]:
    global _current
    with _lock:
        if _current is not None and _current.id == scan_id:
            _current = None
    return {"ok": True}


def _require(scan_id: Any) -> _Scan:
    with _lock:
        if _current is None or not isinstance(scan_id, str) or _current.id != scan_id:
            raise ScopeError(409, "扫描结果已失效，请重新开始。")
        return _current


# ------------------------------------------------------------------ 模型调用与校验

def _name(row: Dict[str, Any]) -> str:
    """会话名是别人起的：放进提示词前压成一行、去掉定界符并截短，免得伪造出多余的行或指令。"""
    cleaned = re.sub(r"[\x00-\x1f\x7f「」]+", " ", row["name"])
    return " ".join(cleaned.split())[:NAME_LIMIT]


def _label(row: Dict[str, Any]) -> str:
    count = "" if row["message_count"] is None else f"，{row['message_count']} 条消息"
    return f"{'群聊' if row['kind'] == 'group' else '私聊'}，最近活跃 {row['last_active']}{count}"


def _ask(prompt: str) -> str:
    try:
        text, _label_name = llm_service.call_analysis_model(prompt)
    except analysis_stream.AnalysisFailure as exc:
        raise ScopeError(502, f"助手没能完成：{exc.reason}") from exc
    return str(text or "").strip()


def draft_identity(scan_id: Any, consent: Any) -> Dict[str, Any]:
    scan_state = _require(scan_id)
    if consent is not True:
        raise ScopeError(400, "需要先同意把会话名称发给模型。")
    scan_state.consent = True
    lines = "\n".join(f"s{index}. 「{_name(row)}」（{'群聊' if row['kind'] == 'group' else '私聊'}）"
                      for index, row in enumerate(scan_state.rows, start=1))
    prompt = (
        "下面是一位用户最近活跃的微信会话名称与类型。请只根据会话名称，推断这位用户的身份"
        "（例如所在单位、职责、在各类群里的角色）。\n"
        "要求：只写一段 200 字以内、简短具体的中文身份描述；不确定的部分不要猜；"
        "不要列出会话清单或会话名；不要输出解释、标题或 Markdown。\n\n" + lines)
    text = _ask(prompt)
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text).strip()
    if not text:
        raise ScopeError(502, "助手没能完成：模型没有给出身份描述。")
    return {"text": text, "revision": identity_profile.read()["revision"]}


def confirm_identity(scan_id: Any, text: Any, expected_revision: Any) -> Dict[str, Any]:
    scan_state = _require(scan_id)
    if not scan_state.consent:
        raise ScopeError(400, "需要先同意把会话名称发给模型。")
    try:
        text = identity_profile.normalize(text)
        if not text:
            raise ValueError("请先写下并确认身份档案。")
        state = identity_profile.save(text, expected_revision)
    except identity_profile.ProfileConflict as exc:
        raise ScopeError(409, str(exc)) from exc
    except ValueError as exc:
        raise ScopeError(400, str(exc)) from exc
    scan_state.identity_revision = state["revision"]
    return {"text": state["text"], "revision": state["revision"]}


def _json_object(text: str) -> Any:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("回答不是约定的 JSON")
    return json.loads(text[start:end + 1])


def _reason(value: Any) -> str:
    reason = " ".join(str(value).split()) if isinstance(value, str) else ""
    if not reason:
        raise ValueError("有会话缺少理由")
    return reason[:REASON_LIMIT]


def parse_classification(text: str, keys: Dict[str, str]):
    """校验模型输出：未知会话丢弃；重复、缺失、非法列名、缺理由一律整体失败。返回（放置, 丢弃数）。"""
    try:
        payload = _json_object(text)
    except ValueError:
        raise ScopeError(502, "助手的分类结果无法使用：回答不是约定的 JSON 格式。") from None
    items = payload.get("sessions") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ScopeError(502, "助手的分类结果无法使用：缺少 sessions 列表。")
    placed: Dict[str, Dict[str, str]] = {}
    dropped = 0
    for item in items:
        key = item.get("id") if isinstance(item, dict) else None
        if not isinstance(key, str) or key not in keys:
            dropped += 1
            continue
        if keys[key] in placed:
            raise ScopeError(502, "助手的分类结果无法使用：同一个会话出现了不止一次。")
        column = item.get("column")
        if column not in COLUMNS:
            raise ScopeError(502, "助手的分类结果无法使用：出现了不存在的分类。")
        try:
            placed[keys[key]] = {"column": column, "reason": _reason(item.get("reason"))}
        except ValueError as exc:
            raise ScopeError(502, f"助手的分类结果无法使用：{exc}。") from exc
    missing = len(keys) - len(placed)
    if missing:
        raise ScopeError(502, f"助手的分类结果无法使用：有 {missing} 个会话没有被分类。")
    return placed, dropped


def keyword_hits(pattern: str, rows: List[Dict[str, Any]]) -> List[str]:
    """与 wechat_rules 的关键词规则同一语义：不分大小写的正则搜索会话名。"""
    return [row["id"] for row in rows if re.search(pattern, row["name"], re.IGNORECASE)]


def parse_keywords(payload: Any, rows: List[Dict[str, Any]], columns: Dict[str, str]) -> List[Dict[str, Any]]:
    """可选的屏蔽关键词建议：无效的丢弃；命中“采集并分析”会话的不推荐；没有命中的不推荐。"""
    items = payload.get("keywords") if isinstance(payload, dict) else None
    result: List[Dict[str, Any]] = []
    for item in items if isinstance(items, list) else []:
        pattern = item.get("pattern") if isinstance(item, dict) else None
        if (not isinstance(pattern, str) or not pattern.strip() or len(pattern) > KEYWORD_PATTERN_LIMIT
                or any(ord(ch) < 32 for ch in pattern) or any(row["pattern"] == pattern.strip() for row in result)):
            continue
        pattern = pattern.strip()
        try:
            hits = keyword_hits(pattern, rows)
            matches_nothing_specific = re.search(pattern, "", re.IGNORECASE) is not None
        except re.error:
            continue
        # 太宽的关键词（能匹配空串，或命中扫描到的大部分会话）会连没扫描到的会话一起屏蔽，不推荐。
        if matches_nothing_specific or len(hits) > max(1, int(len(rows) * KEYWORD_SHARE)):
            continue
        try:
            reason = _reason(item.get("reason"))
        except ValueError:
            reason = ""
        if hits and not any(columns[sid] == "collect" for sid in hits):
            result.append({"pattern": pattern, "reason": reason, "hits": hits})
    return result[:KEYWORD_LIMIT]


def classify(scan_id: Any) -> Dict[str, Any]:
    scan_state = _require(scan_id)
    if not scan_state.consent:
        raise ScopeError(400, "需要先同意把会话名称发给模型。")
    profile = identity_profile.read()
    if not scan_state.identity_revision or profile["revision"] != scan_state.identity_revision or not profile["text"]:
        raise ScopeError(409, "请先确认身份档案，再生成看板。")
    lines = "\n".join(f"s{index}. 「{_name(row)}」，{_label(row)}"
                      for index, row in enumerate(scan_state.rows, start=1))
    prompt = (
        "你在帮一位用户设置微信采集范围。用户的身份：\n" + profile["text"] + "\n\n"
        "把下面每个会话放进三列之一，并用一行理由（20 字以内）说明：\n"
        "- collect：采集并分析（可能有需要用户本人行动的事项）\n"
        "- archive_only：仅归档（只在本机留存，不发给模型分析）\n"
        "- exclude：不采集（外卖、促销、福利、公众号等无关会话）\n"
        "不要给会话分类别；每个会话恰好出现一次，id 必须用下面给出的 s1、s2…。\n"
        "可选：给出至多 5 条屏蔽关键词（正则，用 | 连接，不区分大小写），用来屏蔽以后出现的同类会话；"
        "关键词不得命中你放在 collect 里的会话。\n"
        '只输出 JSON：{"sessions":[{"id":"s1","column":"collect","reason":"…"}],'
        '"keywords":[{"pattern":"外卖|福利群","reason":"…"}]}\n\n会话：\n' + lines)
    text = _ask(prompt)
    placed, dropped = parse_classification(text, scan_state.keys)
    try:
        payload = _json_object(text)
    except ValueError:  # parse_classification 已经确认过能解析
        payload = {}
    document = _document()
    board = []
    for row in scan_state.rows:
        current = _decide(row, document)
        explicit = current["source"] in ("session", "rule", "fixed")
        suggestion = placed[row["id"]]
        board.append({**row, "column": current["action"] if explicit else suggestion["column"],
                      "reason": current["reason"] if explicit else suggestion["reason"],
                      "suggested": suggestion["column"],
                      "current": {"action": current["action"], "reason": current["reason"],
                                  "source": current["source"]}})
    columns = {row["id"]: row["column"] for row in board}
    keywords = parse_keywords(payload, scan_state.rows, columns)
    scan_state.board, scan_state.keywords = board, keywords
    return {"board": board, "keywords": keywords, "dropped": dropped}


# ------------------------------------------------------------------ 应用与撤销

def _undo_path() -> Path:
    return onboarding.wechat_config_path().with_name(UNDO_NAME)


def _digest(document: Dict[str, Any]) -> str:
    material = json.dumps([wechat_rules.effective_rules(document), document.get("session_rules") or {}],
                          ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def undo_available() -> bool:
    return _undo_path().is_file()


def _plan(scan_state: _Scan, placement: Dict[str, str], keyword_patterns: List[str], document: Dict[str, Any]):
    rules = wechat_rules.effective_rules(document)
    session_rules = dict(document.get("session_rules") or {})
    old_rules, old_session_rules = list(rules), dict(session_rules)
    changed = 0
    for row in scan_state.rows:
        wanted = placement[row["id"]]
        current = _decide(row, document)
        if wanted == "pending":
            if current["source"] == "pending":
                continue
            changed += 1
            rules = [rule for rule in rules if not (rule["match"] == "id" and rule["value"] == row["id"])]
            session_rules[row["id"]] = "pending"
            continue
        if current["action"] == wanted and current["source"] in ("session", "rule", "fixed"):
            continue
        changed += 1
        session_rules.pop(row["id"], None)
        rules = [rule for rule in rules if not (rule["match"] == "id" and rule["value"] == row["id"])]
        rules.append({"match": "id", "value": row["id"], "scope": row["kind"], "action": wanted})
    for pattern in keyword_patterns:
        rules = [rule for rule in rules
                 if (rule["match"], rule["scope"], rule["value"]) != ("keyword", "any", pattern)]
        rules.append({"match": "keyword", "value": pattern, "scope": "any", "action": "exclude"})
    if len(rules) > RULE_LIMIT:
        raise ScopeError(400, f"规则总数会超过 {RULE_LIMIT} 条，没有写入。请先在「高级规则」里清理不用的规则。")
    return rules, session_rules, old_rules, old_session_rules, changed


def apply(scan_id: Any, placement: Any, keywords: Any) -> Dict[str, Any]:
    scan_state = _require(scan_id)
    if scan_state.board is None:
        raise ScopeError(409, "请先生成看板。")
    ids = {row["id"] for row in scan_state.rows}
    if (not isinstance(placement, dict) or set(placement) != ids
            or any(column not in COLUMNS and column != "pending" for column in placement.values())):
        raise ScopeError(400, "看板内容与扫描结果不一致，请重新生成。")
    suggested = {item["pattern"]: item for item in scan_state.keywords}
    keywords = keywords if isinstance(keywords, list) else []
    if any(not isinstance(pattern, str) or pattern not in suggested for pattern in keywords):
        raise ScopeError(400, "只能接受助手给出的关键词建议。")
    for pattern in keywords:
        if any(placement[sid] == "collect" for sid in suggested[pattern]["hits"]):
            raise ScopeError(409, f"关键词「{pattern}」会屏蔽你放在“采集并分析”里的会话，没有写入。")
    with onboarding.LOCK:
        document = _document()
        rules, session_rules, old_rules, old_session_rules, changed = _plan(
            scan_state, placement, list(dict.fromkeys(keywords)), document)
        # 先在内存里核对：写入之前就确认结果与看板一致，免得写了又回滚时补分析已经起跑。
        planned = {**document, "rules": rules, "session_rules": session_rules}
        if any((_decide(row, planned)["source"] != "pending" if placement[row["id"]] == "pending"
                else _decide(row, planned)["action"] != placement[row["id"]])
               for row in scan_state.rows):
            raise ScopeError(500, "按这些规则得出的结果与看板不一致，没有写入。")
        backup = {"applied_at": workbench_runtime.clock().now().isoformat(timespec="seconds"),
                  "previous_config": document, "rules": old_rules, "session_rules": old_session_rules,
                  "after_digest": _digest(planned)}
        try:
            atomic_write_json(_undo_path(), backup)
        except OSError:
            raise ScopeError(500, "无法保存撤销记录，没有写入规则。") from None
        try:
            onboarding.save_wechat_filters({"rules": rules, "session_rules": session_rules})
        except Exception:
            _undo_path().unlink(missing_ok=True)
            raise
    return {"ok": True, "changed": changed, "keyword_rules": len(set(keywords)), "undo_available": True}


def undo() -> Dict[str, Any]:
    with onboarding.LOCK:
        path = _undo_path()
        if not path.is_file():
            raise ScopeError(404, "没有可以撤销的应用。")
        try:
            backup = load_json(path)
            previous_rules = wechat_rules.normalize_rules(backup["rules"])
            previous_session_rules = dict(backup["session_rules"])
        except (OSError, ValueError, KeyError, TypeError):
            raise ScopeError(500, "撤销记录已损坏，无法撤销。") from None
        if _digest(_document()) != backup.get("after_digest"):
            raise ScopeError(409, "应用之后规则又改过，为避免覆盖你的修改，没有撤销。")
        onboarding.save_wechat_filters({"rules": previous_rules, "session_rules": previous_session_rules})
        path.unlink(missing_ok=True)
    return {"ok": True, "undo_available": False}


def status() -> Dict[str, Any]:
    return {"undo_available": undo_available()}


def reset_for_tests() -> None:
    global _current
    with _lock:
        _current = None
