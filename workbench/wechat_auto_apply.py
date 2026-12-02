"""微信采集「自动落地」：保守匹配、自动新建待办、幂等账本与可读回执。

职责边界：
- 本模块只做判定与落账——本轮候选里哪些该追加到已有卡片、哪些该新建待办、
  哪些跳过，以及把结果写成回执（供日报与界面共用）。
- 真正的写盘/写 Google 由注入的 `apply` 回调完成（server.apply_wechat_proposals），
  这样本模块不依赖 server，也不会和 server 互相导入。

保守原则：
- 只自动新建 `kind=task` 且「谓词明确」的候选；日程类候选（event）一律留给人工确认。
- 「更新已有卡片」只认三种确定性证据（见 plan_actions），匹配不到就什么都不动。
- 幂等：同轮标识 + 同候选记进账本，重跑或重启都不再重复建卡；
  本地落地路径的卡片 ID 由 source_key 定出，账本丢失也不会重复建卡。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from config import PROJECTS_JSON, WECHAT_DIR
from storage import atomic_write_json, load_json, recent_wechat_files
import wechat_collect_runtime as collect_runtime
from wechat_diagnostics import redact_error

RECEIPT_SUFFIX = "_auto_apply.json"
LEDGER_NAME = ".wechat_auto_apply_ledger.json"
RECEIPT_VERSION = "1.0"
LEDGER_VERSION = "1.0"

# 「谓词明确」的新建类候选：标题与具体动作（goal）都不能为空。
# 只加这一条下限，不靠模型自由发挥；缺 goal 的候选一律不落卡。
INACTIVE_STATUSES = {"done", "archived", "deprecated"}

_NORMALIZE_RE = re.compile(r"[\s\u3000,，.。、;；:：!！?？\-—_/\\()（）\[\]【】\"'“”‘’]+")
# 落地回调返回的序号：模型偶尔把 idx 写成数字字符串，按整数解析即可，bool 不算序号。
_INTEGER_RE = re.compile(r"[+-]?\d+")
# 失败原因分类：回执要能一眼分清「模型超时」和「别的错误」，不能都写成超时。
_TIMEOUT_HINTS = ("超时", "timeout", "timed out")


def result_index(value: Any) -> Optional[int]:
    """把落地回调的 idx 归一成整数；整数与数字字符串都接受，bool 明确排除。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _INTEGER_RE.fullmatch(value.strip()):
        return int(value)
    return None


def failure_kind(reason: Any) -> str:
    """把失败原因归成 timeout / other，供回执与界面区分展示。"""
    text = str(reason or "").lower()
    return "timeout" if any(hint in text for hint in _TIMEOUT_HINTS) else "other"


def receipt_path(raw_path: Path) -> Path:
    """本轮回执：与采集日志同目录同前缀，便于按日志找结果。"""
    raw_path = Path(raw_path)
    return raw_path.with_name(raw_path.stem + RECEIPT_SUFFIX)


def ledger_path() -> Path:
    return WECHAT_DIR / LEDGER_NAME


def run_id_for(raw_path: Path) -> str:
    """Derive the archive run ID from either generation of archive filename."""
    stem = Path(raw_path).stem
    return stem[: -len("_wechat_raw")] if stem.endswith("_wechat_raw") else stem


def log_label(raw_path: Path) -> str:
    """相对 02_inbox/wechat 的日志路径，回执与卡片来源标注共用。"""
    raw_path = Path(raw_path)
    try:
        return raw_path.resolve().relative_to(WECHAT_DIR.resolve()).as_posix()
    except ValueError:
        return raw_path.name


def normalize_name(text: Any) -> str:
    """标题归一：去掉空白、常见标点与大小写差异，用于同名任务判定。"""
    return _NORMALIZE_RE.sub("", str(text or "")).lower()


def candidate_key(source_key: str, summary: str) -> str:
    """一轮内一个候选的稳定标识。

    刻意不含 action：同一个候选第一轮可能被同名规则判成「追加」，重跑时又可能
    判成「新建」，若把 action 编进键，两次会各记一条、导致重复落地。
    """
    return f"{source_key}|{normalize_name(summary)}"


def load_ledger() -> Dict[str, Any]:
    try:
        doc = load_json(ledger_path())
    except (FileNotFoundError, OSError, ValueError):
        return {"version": LEDGER_VERSION, "runs": {}}
    runs = doc.get("runs") if isinstance(doc, dict) else None
    if not isinstance(runs, dict):
        return {"version": LEDGER_VERSION, "runs": {}}
    return {"version": LEDGER_VERSION, "runs": runs}


def save_ledger(doc: Dict[str, Any]) -> None:
    try:
        atomic_write_json(ledger_path(), doc)
    except OSError as exc:
        logging.getLogger(__name__).warning("WeChat application ledger write failed: %s", redact_error(exc))


def active_cards() -> List[Dict[str, Any]]:
    try:
        doc = load_json(PROJECTS_JSON)
    except (FileNotFoundError, OSError, ValueError):
        return []
    projects = doc.get("projects") if isinstance(doc, dict) else None
    if not isinstance(projects, list):
        return []
    return [card for card in projects
            if isinstance(card, dict) and str(card.get("status") or "") not in INACTIVE_STATUSES]


def is_actionable(proposal: Dict[str, Any]) -> bool:
    """谓词明确：标题非空，且写明了本次要做的具体动作（goal）。"""
    return bool(str(proposal.get("summary") or "").strip()
                and str(proposal.get("goal") or "").strip())


def _source_ref(proposal: Dict[str, Any]) -> str:
    return str(proposal.get("source_ref") or proposal.get("local_file_path") or "").strip()


def _card_applied_keys(card: Dict[str, Any]) -> Set[str]:
    """卡片自带的「本轮已落地候选」清单。

    账本丢了（换机器、清缓存、手工删文件）时，这张清单仍能拦住重复落地，
    而且允许一轮里不同候选分别追加到同一张卡片。
    """
    auto = card.get("wechat_auto")
    if not isinstance(auto, dict):
        return set()
    keys = auto.get("applied_keys")
    return {str(key) for key in keys} if isinstance(keys, list) else set()


def _same_source_card(cards: List[Dict[str, Any]], ref: str) -> Optional[Dict[str, Any]]:
    """按来源链接/来源路径找回已有卡片：卡片骨架里记录了同一来源引用。"""
    if not ref or len(ref) < 4:
        return None
    for card in cards:
        blobs = [str(card.get("local_file_path") or ""), str(card.get("provenance") or "")]
        linked = card.get("linked_source")
        if isinstance(linked, dict):
            blobs.append(str(linked.get("item_id") or ""))
        auto = card.get("wechat_auto")
        if isinstance(auto, dict):
            blobs.extend([str(auto.get("log_path") or ""), str(auto.get("source_ref") or "")])
        if any(ref in blob for blob in blobs):
            return card
    return None


def plan_actions(
    proposals: List[Dict[str, Any]],
    cards: List[Dict[str, Any]],
    applied_keys: Set[str],
    *,
    source_log: str = "",
) -> Dict[str, Any]:
    """把候选分派成「追加已有卡片 / 新建待办 / 跳过」。

    匹配规则（保守，按顺序判定，命中即停）：
    1. 明确指代：候选为 append 且 target_project_id 命中一张活跃卡片；
    2. 同名任务：候选标题归一后与某张活跃卡片的标题完全相同；
    3. 同来源链接：候选的来源引用（source_ref / local_file_path）出现在某张活跃
       卡片的来源标注里；
    其余 task 候选才允许自动新建；event 候选、缺标题或缺目标的候选一律跳过。
    """
    by_id = {str(card.get("id") or ""): card for card in cards if card.get("id")}
    by_name: Dict[str, Dict[str, Any]] = {}
    for card in cards:
        key = normalize_name(card.get("name"))
        if key and key not in by_name:
            by_name[key] = card

    plan: Dict[str, Any] = {"append": [], "create": [], "skipped": []}
    seen_keys: Set[str] = set()
    # 跨片去重：同一条候选可能在两片里各出现一次，source_key 不同但仍是同一件事。
    # 这里按「模式 + 目标卡 + 归一标题」再拦一道，避免分片把同一件事建成两张卡。
    seen_identities: Set[str] = set()

    for index, proposal in enumerate(proposals):
        if not isinstance(proposal, dict):
            continue
        source_key = str(proposal.get("source_key") or f"{source_log}:{index}")
        summary = str(proposal.get("summary") or "").strip()
        kind = "event" if str(proposal.get("kind") or "").strip().lower() == "event" else "task"
        mode = ("append" if str(proposal.get("mode") or "").strip().lower() == "append"
                and str(proposal.get("target_project_id") or "").strip() else "create")
        identity = f"{mode}|{str(proposal.get('target_project_id') or '').strip() if mode == 'append' else ''}" \
                   f"|{normalize_name(summary)}"

        def skip(reason: str) -> None:
            key = candidate_key(source_key, summary)
            if key in seen_keys:
                return
            seen_keys.add(key)
            plan["skipped"].append({
                "source_key": source_key, "summary": summary, "kind": kind, "reason": reason,
            })

        if mode == "append":
            target_id = str(proposal.get("target_project_id") or "").strip()
            target = by_id.get(target_id)
            if target is None:
                skip("指定的目标卡片不存在或已归档，改动留待人工处理")
                continue
            key = candidate_key(source_key, summary)
            if identity in seen_identities:
                skip("同轮重复候选（含跨片重复），跳过重复")
                continue
            if key in applied_keys or key in _card_applied_keys(target) or key in seen_keys:
                skip("同轮已落地，跳过重复")
                continue
            seen_keys.add(key)
            seen_identities.add(identity)
            plan["append"].append(_append_entry(proposal, target, source_key, "明确指代"))
            continue

        if kind == "event":
            skip("日程类候选留待人工确认，不自动落地")
            continue
        if not summary:
            skip("候选缺少标题")
            continue
        if not is_actionable(proposal):
            skip("动作描述不明确（缺少目标），不自动落地")
            continue

        match = by_name.get(normalize_name(summary)) or _same_source_card(cards, _source_ref(proposal))
        if match is not None:
            key = candidate_key(source_key, summary)
            if key in applied_keys or key in _card_applied_keys(match) or key in seen_keys:
                skip("同轮已落地，跳过重复")
                continue
            seen_keys.add(key)
            plan["append"].append(_append_entry(proposal, match, source_key, "同名任务或同来源"))
            continue

        key = candidate_key(source_key, summary)
        if identity in seen_identities:
            skip("同轮重复候选（含跨片重复），跳过重复建卡")
            continue
        if key in applied_keys or key in seen_keys:
            skip("同轮已落地，跳过重复建卡")
            continue
        seen_keys.add(key)
        seen_identities.add(identity)
        plan["create"].append({
            "action": "create",
            "candidate_key": key,
            "source_key": source_key,
            "summary": summary,
            "kind": "task",
            "container_name": str(proposal.get("container_name") or "").strip(),
            "due_at": str(proposal.get("due_at") or "").strip()[:10],
            "background": str(proposal.get("background") or "").strip(),
            "goal": str(proposal.get("goal") or "").strip(),
            "progress": [str(x).strip() for x in (proposal.get("progress") or []) if str(x).strip()],
            "blockers": [str(x).strip() for x in (proposal.get("blockers") or []) if str(x).strip()],
            "local_file_path": str(proposal.get("local_file_path") or "").strip(),
        })
    return plan


def _append_entry(proposal: Dict[str, Any], target: Dict[str, Any], source_key: str, rule: str) -> Dict[str, Any]:
    goal = str(proposal.get("goal") or "").strip()
    progress = [str(x).strip() for x in (proposal.get("progress") or []) if str(x).strip()]
    detail = goal or (progress[0] if progress else str(proposal.get("summary") or "").strip())
    return {
        "action": "append",
        "candidate_key": candidate_key(source_key, str(proposal.get("summary") or "")),
        "source_key": source_key,
        "rule": rule,
        "target_project_id": str(target.get("id") or ""),
        "target_name": str(target.get("name") or ""),
        "summary": str(proposal.get("summary") or "").strip(),
        "detail": detail,
        "blockers": [str(x).strip() for x in (proposal.get("blockers") or []) if str(x).strip()],
        "local_file_path": str(proposal.get("local_file_path") or "").strip(),
    }


def build_items(plan: Dict[str, Any], *, run_id: str, source_log: str, log_path: str,
                applied_at: str) -> List[Dict[str, Any]]:
    """把计划翻译成 apply 回调认识的候选条目（保持与计划同序，便于回填结果）。"""
    items: List[Dict[str, Any]] = []
    for entry in plan["append"]:
        line = f"微信自动更新（本轮 {run_id}）：{entry['detail']}" if entry["detail"] else f"微信自动更新（本轮 {run_id}）"
        items.append({
            "mode": "append",
            "target_project_id": entry["target_project_id"],
            "kind": "task",
            "summary": entry["summary"] or entry["target_name"],
            "goal": "",
            "progress": [line],
            **({"blockers": entry["blockers"]} if entry["blockers"] else {}),
            "local_file_path": entry["local_file_path"],
            "source_key": entry["source_key"],
            "_apply_key": entry["candidate_key"],
            "_auto_apply": {"run_id": run_id, "source_log": source_log, "log_path": log_path,
                            "source_ref": entry["local_file_path"], "applied_at": applied_at},
        })
    for entry in plan["create"]:
        items.append({
            "mode": "create",
            "kind": "task",
            "summary": entry["summary"],
            "container_name": entry["container_name"],
            "due_at": entry["due_at"],
            "background": entry["background"],
            "goal": entry["goal"],
            "progress": entry["progress"],
            "blockers": entry["blockers"],
            "local_file_path": entry["local_file_path"],
            "source_key": entry["source_key"],
            "_apply_key": entry["candidate_key"],
            "_auto_apply": {"run_id": run_id, "source_log": source_log, "log_path": log_path,
                            "source_ref": entry["local_file_path"], "applied_at": applied_at},
        })
    return items


def _write_receipt(raw_path: Path, receipt: Dict[str, Any]) -> None:
    path = receipt_path(raw_path)
    atomic_write_json(path, receipt)
    collect_runtime.record_artifacts(path)


def _analysis_receipt_fields(analyzed: Dict[str, Any]) -> Dict[str, Any]:
    """把「分片分析」的结果整理进回执：整体状态 + 每片成败 + 失败属于超时还是别的错误。"""
    chunks = analyzed.get("chunks") if isinstance(analyzed.get("chunks"), dict) else {}
    failures = [row for row in (analyzed.get("chunk_failures") or []) if isinstance(row, dict)]
    return {
        "status": str(analyzed.get("status") or ("success" if analyzed.get("ok") else "failed")),
        "chunks": {
            "total": int(chunks.get("total") or 0),
            "succeeded": int(chunks.get("succeeded") or 0),
            "failed": int(chunks.get("failed") or 0),
        },
        "chunk_failures": [
            {
                "chunk": row.get("chunk"),
                "reason": redact_error(row.get("reason"), limit=200),
                "kind": str(row.get("kind") or failure_kind(row.get("reason"))),
            }
            for row in failures
        ],
    }


def record_failure(raw_path: Path, reason: str, *, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """分析或落地整体失败时的兜底回执：不建卡不改卡，但如实留下原因。"""
    raw_path = Path(raw_path)
    now = now or dt.datetime.now()
    receipt = {
        "version": RECEIPT_VERSION,
        "run_id": run_id_for(raw_path),
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "md_path": str(raw_path),
        "source_log": log_label(raw_path),
        "model_ok": False,
        "status": "failed",
        "chunks": {"total": 0, "succeeded": 0, "failed": 0},
        "chunk_failures": [],
        "created": [], "updated": [], "skipped": [],
        "failures": [{"source_key": "", "summary": "", "reason": redact_error(reason or "未知原因", limit=200),
                      "kind": failure_kind(reason)}],
        "new_count": 0, "updated_count": 0,
    }
    _write_receipt(raw_path, receipt)
    return receipt


def execute(
    analyzed: Dict[str, Any],
    raw_path: Path,
    apply: Callable[[List[Dict[str, Any]]], Dict[str, Any]],
    *,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """一轮采集的自动落地：判定 → 调 apply 落地 → 写回执与幂等账本。

    模型失败（analyzed.ok 为假）时不调用 apply，直接写一份 model_ok=false 的
    失败回执；apply 抛异常同样不冒泡，避免打断采集与日报链路。
    """
    raw_path = Path(raw_path)
    now = now or dt.datetime.now()
    run_id = run_id_for(raw_path)
    source_log = log_label(raw_path)
    receipt: Dict[str, Any] = {
        "version": RECEIPT_VERSION,
        "run_id": run_id,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "md_path": str(raw_path),
        "source_log": source_log,
        "model_ok": bool(analyzed.get("ok")),
        "created": [], "updated": [], "skipped": [],
        "failures": [],
        "new_count": 0, "updated_count": 0,
    }
    receipt.update(_analysis_receipt_fields(analyzed))
    # 分片里失败的那几片要先于逐条失败展示：它们是这轮「部分成功」的原因。
    receipt["failures"] = [
        {"source_key": "", "summary": "", "reason": row["reason"], "kind": row["kind"],
         "chunk": row["chunk"]}
        for row in receipt["chunk_failures"]
    ]

    if not analyzed.get("ok"):
        receipt["status"] = "failed"
        receipt["failures"].append({
            "source_key": "", "summary": "",
            "reason": redact_error(analyzed.get("error") or "模型未返回可用结果", limit=200),
            "kind": str(analyzed.get("failure_kind") or failure_kind(analyzed.get("error"))),
        })
        _write_receipt(raw_path, receipt)
        return receipt

    ledger = load_ledger()
    applied: Dict[str, Any] = ledger["runs"].setdefault(run_id, {"applied": {}})["applied"]
    plan = plan_actions(analyzed.get("proposals") or [], active_cards(), set(applied),
                        source_log=source_log)
    receipt["skipped"] = plan["skipped"]
    collect_runtime.set_progress("items", len(plan["create"]) + len(plan["append"]))

    if not plan["create"] and not plan["append"]:
        _write_receipt(raw_path, receipt)
        return receipt

    applied_at = now.strftime("%Y-%m-%d %H:%M:%S")
    items = build_items(plan, run_id=run_id, source_log=source_log,
                        log_path=str(raw_path), applied_at=applied_at)
    entries = [*plan["append"], *plan["create"]]

    try:
        result = apply(items) or {}
    except Exception as exc:  # noqa: BLE001 - 落地失败只记账，不打断采集与日报
        receipt["status"] = "failed"
        receipt["failures"].append({
            "source_key": "", "summary": "",
            "reason": f"自动落地整体失败：{type(exc).__name__}",
            "kind": "other",
        })
        _write_receipt(raw_path, receipt)
        return receipt

    results: Dict[int, Any] = {}
    for row in (result.get("results") or []):
        if not isinstance(row, dict):
            continue
        index = result_index(row.get("idx"))
        if index is not None:
            results[index] = row
    for index, entry in enumerate(entries):
        row = results.get(index)
        reason = row.get("error") if row is not None else "自动落地未返回该候选的结果"
        collect_runtime.advance(failed=bool(reason), error_detail=reason)
        if reason:
            receipt["failures"].append({
                "source_key": entry["source_key"],
                "summary": entry["summary"],
                "reason": redact_error(reason, limit=200),
                "kind": failure_kind(reason),
            })
            continue
        if entry["action"] == "create":
            card = row.get("card") if isinstance(row.get("card"), dict) else {}
            if not row.get("inserted"):
                receipt["skipped"].append({
                    "source_key": entry["source_key"], "summary": entry["summary"],
                    "kind": "task", "reason": "卡片已存在（同轮或历史重复），未重复建卡",
                })
                continue
            linked = card.get("linked_source") if isinstance(card.get("linked_source"), dict) else {}
            receipt["created"].append({
                "card_id": str(card.get("id") or ""),
                "name": str(card.get("name") or entry["summary"]),
                "kind": str(card.get("kind") or "task"),
                "item_id": str(linked.get("item_id") or ""),
                "container_id": str(linked.get("container_id") or ""),
                "local": bool(linked.get("local")),
                "category": str(card.get("category") or ""),
                "due_at": str(card.get("deadline_at") or (linked.get("due_at") or ""))[:10],
                "source_key": entry["source_key"],
                "run_id": run_id,
                "log_path": str(raw_path),
            })
            applied[entry["candidate_key"]] = {
                "action": "create", "card_id": str(card.get("id") or ""), "at": applied_at,
            }
        else:
            receipt["updated"].append({
                "card_id": entry["target_project_id"],
                "name": entry["target_name"],
                "progress_line": str(row.get("progress_line") or ""),
                "rule": entry["rule"],
                "source_key": entry["source_key"],
                "run_id": run_id,
                "log_path": str(raw_path),
            })
            applied[entry["candidate_key"]] = {
                "action": "append", "card_id": entry["target_project_id"], "at": applied_at,
            }

    receipt["new_count"] = len(receipt["created"])
    receipt["updated_count"] = len(receipt["updated"])
    if receipt["failures"]:
        receipt["status"] = "partial"
    _write_receipt(raw_path, receipt)
    save_ledger(ledger)
    return receipt


def latest_receipt() -> Optional[Dict[str, Any]]:
    """最近一轮回执（按回执文件修改时间），供日报与界面共用。"""
    if not WECHAT_DIR.exists():
        return None
    files = recent_wechat_files(WECHAT_DIR, f"*{RECEIPT_SUFFIX}")
    if not files:
        return None
    newest = files[0]
    try:
        doc = load_json(newest)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    doc.setdefault("receipt_path", str(newest))
    return doc


def log_digest(path: Path) -> str:
    """采集日志内容的短哈希：账本或回执想核对「同一份日志」时用。"""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    except OSError:
        return ""
