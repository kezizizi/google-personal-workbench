"""
微信采集文件 → 事务卡 LLM 自动绑定。

调用方：scripts/wechat_collector.py（采集收尾）与服务端 /api/attachments/bindings*。

设计约束（已与 Boss 对齐）：
- 只处理本轮有本机路径（eligible）的文件；隔离会话永不参与。
- 每个候选卡独立判定：confidence >= 0.80 自动绑定，单文件最多 3 张卡，多余降为待审。
- 只写 project["attachments"]（本机路径），不动 workspace_dir、不写进展。
- 幂等键为文件 sha256；目标卡全部 archived/deprecated 时才允许重新判定。
- LLM 失败不阻塞采集，不进采集 errors，只落台账与 run 记录。
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from config import LOGGER, PROJECTS_JSON, PROJECTS_MD, WECHAT_DIR
from storage import atomic_write_json, load_json, render_projects_markdown

LEDGER_NAME = "_bindings.json"

MIN_CONFIDENCE = 0.80
MAX_CARDS_PER_FILE = 3
MAX_FILES_PER_BATCH = 15
MAX_PROMPT_CHARS = 12000
CONTEXT_BEFORE = 10
CONTEXT_AFTER = 5
CONTEXT_MESSAGE_CHARS = 220
PREVIEW_CHARS = 1200
MAX_CARD_SUMMARIES = 40
RUNS_KEEP = 20
LEDGER_DAYS_KEEP = 30
LEDGER_FILE_LIMIT = 500

ACTIVE_EXCLUDED_STATUS = {"done", "archived", "deprecated"}
REJUDGE_STATUS = {None, "archived", "deprecated"}


def _now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _clip(text: Any, limit: int, single_line: bool = True) -> str:
    value = str(text or "").strip()
    if single_line:
        value = re.sub(r"\s+", " ", value)
    if len(value) > limit:
        return value[:limit] + "…"
    return value


def ledger_path_for(inbox_dir: Optional[Path] = None) -> Path:
    root = Path(inbox_dir) if inbox_dir else WECHAT_DIR
    return root / LEDGER_NAME


def empty_ledger() -> Dict[str, Any]:
    return {"version": "1.0", "updated_at": _now_iso(), "runs": [], "files": {}}


def load_ledger(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return empty_ledger()
    try:
        data = load_json(path)
    except Exception as exc:
        LOGGER.warning("绑定台账读取失败，将重建：%s", exc)
        return empty_ledger()
    if not isinstance(data, dict):
        return empty_ledger()
    data.setdefault("version", "1.0")
    data.setdefault("runs", [])
    files = data.get("files")
    data["files"] = files if isinstance(files, dict) else {}
    return data


def save_ledger(path: Path, ledger: Dict[str, Any]) -> None:
    prune_ledger(ledger)
    ledger["updated_at"] = _now_iso()
    atomic_write_json(path, ledger)


def prune_ledger(
    ledger: Dict[str, Any],
    runs_keep: int = RUNS_KEEP,
    days_keep: int = LEDGER_DAYS_KEEP,
) -> Dict[str, Any]:
    runs = ledger.get("runs") or []
    if isinstance(runs, list) and len(runs) > runs_keep:
        ledger["runs"] = runs[-runs_keep:]
    files = ledger.get("files") or {}
    if not files:
        return ledger
    cutoff = (dt.datetime.now() - dt.timedelta(days=days_keep)).strftime("%Y-%m-%dT%H:%M:%S")
    kept: Dict[str, Any] = {}
    for sha, entry in files.items():
        stamp = str(entry.get("last_run_at") or entry.get("first_run_at") or "")
        if stamp and stamp < cutoff:
            continue
        kept[sha] = entry
    if len(kept) > LEDGER_FILE_LIMIT:
        ordered = sorted(kept.items(), key=lambda kv: str(kv[1].get("last_run_at") or ""), reverse=True)
        kept = dict(ordered[:LEDGER_FILE_LIMIT])
    ledger["files"] = kept
    return ledger


# ---------------------------------------------------------------- 上下文


def collect_chat_messages(tiers: Optional[Sequence[Tuple[str, List[Dict[str, Any]]]]]) -> Dict[str, List[str]]:
    mapping: Dict[str, List[str]] = {}
    for _tier_label, results in tiers or []:
        for res in results or []:
            if not isinstance(res, dict):
                continue
            chat = str(res.get("chat") or "").strip()
            if not chat:
                continue
            bucket = mapping.setdefault(chat, [])
            for msg in res.get("messages") or []:
                bucket.append(str(msg))
    return mapping


def build_file_context(
    messages: Sequence[str],
    filename: str,
    before: int = CONTEXT_BEFORE,
    after: int = CONTEXT_AFTER,
) -> List[str]:
    if not messages:
        return []
    lowered = (filename or "").strip()
    idx = -1
    if lowered:
        for i, msg in enumerate(messages):
            first_line = msg.splitlines()[0] if msg else ""
            if "[文件]" in first_line and lowered in first_line:
                idx = i
                break
        if idx < 0:
            for i, msg in enumerate(messages):
                if lowered in msg:
                    idx = i
                    break
    if idx < 0:
        return list(messages[-before:]) if before > 0 else []
    start = max(0, idx - before)
    end = min(len(messages), idx + after + 1)
    return list(messages[start:end])


# ---------------------------------------------------------------- 卡片与 Prompt


def build_card_summaries(doc: Dict[str, Any], limit: int = MAX_CARD_SUMMARIES) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    for proj in doc.get("projects") or []:
        if not isinstance(proj, dict):
            continue
        if proj.get("status") in ACTIVE_EXCLUDED_STATUS:
            continue
        if not proj.get("id"):
            continue
        atts = [Path(str(a)).name for a in (proj.get("attachments") or []) if str(a).strip()]
        cards.append({
            "id": str(proj.get("id")),
            "name": _clip(proj.get("name"), 80),
            "category": str(proj.get("category") or ""),
            "status": str(proj.get("status") or ""),
            "goal": _clip(proj.get("goal"), 120),
            "background": _clip(proj.get("background"), 120),
            "attachments": atts[:5],
        })
    return cards[:limit]


def _render_cards(cards: List[Dict[str, Any]]) -> str:
    lines: List[str] = []
    for idx, card in enumerate(cards, start=1):
        line = "C%d. [%s] %s" % (idx, card["id"], card["name"])
        meta = ["分类 " + (card["category"] or "-"), "状态 " + (card["status"] or "-")]
        if card["goal"]:
            meta.append("目标：" + card["goal"])
        if card["background"]:
            meta.append("背景：" + card["background"])
        if card["attachments"]:
            meta.append("现有附件：" + ", ".join(card["attachments"]))
        lines.append(line)
        lines.append("    " + " ｜ ".join(meta))
    return "\n".join(lines)


def _render_files(files: List[Dict[str, Any]], contexts: Dict[str, List[str]], preview_chars: int) -> str:
    blocks: List[str] = []
    for item in files:
        lines = ["### %s" % item["file_ref"]]
        lines.append("- 文件名：%s" % item["filename"])
        meta = ["会话：" + (item.get("chat") or "-"), "发送人：" + (item.get("sender") or "-"), "时间：" + (item.get("time") or "-")]
        lines.append("- " + " ｜ ".join(meta))
        preview = _clip(item.get("preview"), preview_chars, single_line=False)
        if preview:
            lines.append("- 正文预览：")
            lines.append("  " + preview.replace("\n", "\n  "))
        ctx = contexts.get(item["sha256"]) or []
        if ctx:
            lines.append("- 上下文：")
            for msg in ctx:
                lines.append("  " + _clip(msg, CONTEXT_MESSAGE_CHARS, single_line=False).replace("\n", " "))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def build_binding_prompt(
    files: List[Dict[str, Any]],
    cards: List[Dict[str, Any]],
    contexts: Dict[str, List[str]],
    preview_chars: int = PREVIEW_CHARS,
) -> str:
    header = """你是示例17个人工作台的文件归档助手。下面是一次微信采集窗口内收到的文件清单，以及当前在推进的事务卡。
请判断每个文件属于哪张（或哪几张）事务卡，依据只有：文件名、正文预览、所在会话、发送人、前后聊天上下文。

规则：
1. 宁可少绑也不要错绑。拿不准就不要给候选。
2. project_id 只能从【事务卡清单】里选，不得编造。
3. confidence 是 0~1 的浮点数：人名、项目名、编号、单位名与卡片的背景/目标明确对应，才给 0.8 以上。
4. 如果唯一依据只是“同属某项目 / 主题相近”，而文件所在会话、发送单位与卡片的项目名、工作目录没有直接重合，confidence 不得高于 0.6。同一文件在两张卡之间摇摆时取更低值。
5. 空白模板、纯通知、别人之间流转且与示例17当前事务无关的文件，返回空候选数组。
6. 一个文件最多给 3 个候选，按 confidence 从高到低排列；reason 要写出具体依据的实体（人名、项目名、文件名、编号）。
7. 每个文件的 file_ref 都必须出现在输出里，没有候选就给 "candidates": []。
8. 严格输出 JSON，不要输出解释文字、不要加代码块标记。

输出格式：
{"bindings": [{"file_ref": "F1", "candidates": [{"project_id": "TASK-00000", "confidence": 0.92, "reason": "一句话理由"}]}]}
"""
    files = [dict(item, file_ref=item.get("file_ref") or "F%d" % (idx + 1)) for idx, item in enumerate(files)]
    cards_block = _render_cards(cards) or "（暂无在推事务卡）"
    body = "【事务卡清单】\n%s\n\n【文件清单】\n%s\n" % (cards_block, _render_files(files, contexts, preview_chars))
    return header + "\n" + body


def _fit_prompt(files, cards, contexts) -> str:
    for preview_chars, ctx_scale in ((PREVIEW_CHARS, 1.0), (800, 0.7), (400, 0.4), (300, 0.0)):
        ctx: Dict[str, List[str]] = {}
        if ctx_scale > 0:
            for sha, msgs in contexts.items():
                keep = max(1, int(len(msgs) * ctx_scale))
                ctx[sha] = msgs[:keep] if ctx_scale >= 1 else msgs[-keep:]
        else:
            ctx = {}
        prompt = build_binding_prompt(files, cards, ctx, preview_chars=preview_chars)
        if len(prompt) <= MAX_PROMPT_CHARS:
            return prompt
    return prompt[:MAX_PROMPT_CHARS]


# ---------------------------------------------------------------- 解析与判定


def _coerce_confidence(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if num > 1.0:
        num = num / 100.0 if num <= 100.0 else 1.0
    return max(0.0, min(1.0, round(num, 4)))


def parse_binding_response(text: str, files: List[Dict[str, Any]], valid_ids: Dict[str, str]) -> Dict[str, List[Dict[str, Any]]]:
    """把 LLM 输出解析成 {sha256: [{project_id, confidence, reason}]}。"""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$", "", cleaned, flags=re.MULTILINE).strip()
    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            try:
                parsed = json.loads(match.group(0))
            except json.JSONDecodeError:
                parsed = None
    if parsed is None:
        raise ValueError("LLM 未返回合法 JSON")

    raw_items = parsed.get("bindings") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_items, list):
        raise ValueError("LLM 返回缺少 bindings 数组")

    by_ref = {item["file_ref"]: item for item in files}
    by_sha_prefix = {item["sha256"][:12]: item for item in files}
    result: Dict[str, List[Dict[str, Any]]] = {}

    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        ref = str(raw.get("file_ref") or raw.get("file") or "").strip()
        target = by_ref.get(ref)
        if target is None:
            sha_hint = str(raw.get("sha256") or "").strip().lower()
            if sha_hint:
                if sha_hint in by_ref:
                    target = by_ref[sha_hint]
                elif sha_hint[:12] in by_sha_prefix:
                    target = by_sha_prefix[sha_hint[:12]]
                else:
                    for item in files:
                        if item["sha256"].startswith(sha_hint):
                            target = item
                            break
        if target is None:
            continue
        sha = target["sha256"]
        bucket = result.setdefault(sha, [])
        for cand in raw.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            pid = str(cand.get("project_id") or "").strip()
            if pid not in valid_ids:
                continue
            if any(existing["project_id"] == pid for existing in bucket):
                continue
            bucket.append({
                "project_id": pid,
                "project_name": valid_ids.get(pid, ""),
                "confidence": _coerce_confidence(cand.get("confidence")),
                "reason": _clip(cand.get("reason"), 160),
            })
    for sha, bucket in result.items():
        bucket.sort(key=lambda c: c["confidence"], reverse=True)
    return result


def decide(
    candidates: List[Dict[str, Any]],
    min_confidence: float = MIN_CONFIDENCE,
    max_cards: int = MAX_CARDS_PER_FILE,
) -> Dict[str, Any]:
    ordered = sorted(candidates or [], key=lambda c: c.get("confidence", 0.0), reverse=True)
    qualifying = [c for c in ordered if c.get("confidence", 0.0) >= min_confidence]
    accepted = qualifying[:max_cards]
    overflow = qualifying[max_cards:]
    below = [c for c in ordered if c.get("confidence", 0.0) < min_confidence]
    if accepted:
        status = "auto"
    elif ordered:
        status = "pending"
    else:
        status = "unmatched"
    return {"status": status, "accepted": accepted, "overflow": overflow, "below": below}


def apply_bindings(doc: Dict[str, Any], local_path: str, project_ids: Sequence[str]) -> List[str]:
    """把本机路径追加到目标卡的 attachments（去重），返回真正修改到的卡 id。"""
    path = str(local_path or "").strip()
    if not path:
        return []
    lookup = {str(p.get("id")): p for p in (doc.get("projects") or []) if isinstance(p, dict) and p.get("id")}
    applied: List[str] = []
    for pid in project_ids:
        proj = lookup.get(str(pid))
        if proj is None or proj.get("status") in {"archived", "deprecated"}:
            continue
        atts = proj.get("attachments")
        if not isinstance(atts, list):
            atts = []
            proj["attachments"] = atts
        norm = {str(a).strip().lower() for a in atts}
        if path.lower() in norm:
            continue
        atts.append(path)
        applied.append(str(pid))
    return applied


# ---------------------------------------------------------------- 主流程


def _default_llm(prompt: str, timeout: int = 90) -> Tuple[bool, str]:
    from llm_service import call_gemini_cli  # 延迟导入：避免采集脚本启动时加载 Google 依赖

    return call_gemini_cli(prompt, timeout=timeout)


def _batch(files: List[Dict[str, Any]], size: int = MAX_FILES_PER_BATCH) -> List[List[Dict[str, Any]]]:
    return [files[i : i + size] for i in range(0, len(files), size)]


def _entry_needs_rejudge(entry: Dict[str, Any], status_by_id: Dict[str, Optional[str]]) -> bool:
    if entry.get("rolled_back_at"):
        return True
    ids = {str(b.get("project_id")) for b in entry.get("bindings") or []}
    ids |= {str(c.get("project_id")) for c in entry.get("candidates") or []}
    ids.discard("")
    if not ids:
        return False
    return all(status_by_id.get(pid) in REJUDGE_STATUS for pid in ids)


def run_binding(
    att_records: Sequence[Dict[str, Any]],
    tiers: Optional[Sequence[Tuple[str, List[Dict[str, Any]]]]] = None,
    *,
    inbox_dir: Optional[Path] = None,
    projects_json: Optional[Path] = None,
    projects_md: Optional[Path] = None,
    ledger_path: Optional[Path] = None,
    run_id: Optional[str] = None,
    min_confidence: float = MIN_CONFIDENCE,
    max_cards: int = MAX_CARDS_PER_FILE,
    excluded_chats: Optional[Sequence[str]] = None,
    llm_call: Optional[Callable[[str], Tuple[bool, str]]] = None,
    sync_callback: Optional[Callable[[], Any]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "ok": True,
        "run_id": run_id or dt.datetime.now().strftime("%Y-%m-%d_%H%M"),
        "attempted": 0,
        "auto_bound": 0,
        "pending": 0,
        "unmatched": 0,
        "skipped": 0,
        "failed": 0,
        "changed_cards": 0,
        "llm_ok": False,
        "errors": [],
        "ledger_path": "",
    }

    records = [r for r in (att_records or []) if isinstance(r, dict)]
    eligible: List[Dict[str, Any]] = []
    excluded = {str(x) for x in (excluded_chats or []) if str(x)}
    for rec in records:
        if excluded and str(rec.get("chat") or "") in excluded:
            LOGGER.warning("绑定跳过隔离会话文件：%s", rec.get("filename"))
            continue
        if not rec.get("eligible"):
            continue
        local_path = str(rec.get("local_path") or "").strip()
        sha = str(rec.get("sha256") or "").strip().lower()
        if not local_path or not sha:
            continue
        eligible.append({
            "sha256": sha,
            "filename": str(rec.get("filename") or Path(local_path).name),
            "chat": str(rec.get("chat") or ""),
            "sender": str(rec.get("sender") or ""),
            "time": str(rec.get("time") or ""),
            "local_path": local_path,
            "preview": str(rec.get("preview") or ""),
        })
    if not eligible:
        summary["ledger_path"] = str(ledger_path_for(inbox_dir))
        return summary

    target_json = Path(projects_json) if projects_json else PROJECTS_JSON
    target_md = Path(projects_md) if projects_md else PROJECTS_MD
    target_ledger = Path(ledger_path) if ledger_path else ledger_path_for(inbox_dir)

    try:
        doc = load_json(target_json)
    except Exception as exc:
        summary.update({"ok": False, "failed": len(eligible), "errors": [f"读取 ACTIVE_PROJECTS 失败: {exc}"]})
        return summary

    status_by_id = {str(p.get("id")): p.get("status") for p in (doc.get("projects") or []) if isinstance(p, dict) and p.get("id")}
    cards = build_card_summaries(doc)
    # 只接受提供给 LLM 的在推卡片 id，归档/已完成卡一律不参与绑定
    valid_ids = {str(card["id"]): str(card["name"] or "") for card in cards}

    ledger = load_ledger(target_ledger)
    known = ledger.get("files") or {}

    to_judge: List[Dict[str, Any]] = []
    for item in eligible:
        entry = known.get(item["sha256"])
        if entry and not _entry_needs_rejudge(entry, status_by_id):
            summary["skipped"] += 1
            continue
        to_judge.append(item)

    summary["attempted"] = len(to_judge)
    if not to_judge:
        summary["llm_ok"] = True
        summary["ledger_path"] = str(target_ledger)
        if not dry_run:
            _append_run(ledger, summary)
            save_ledger(target_ledger, ledger)
        return summary

    if not cards:
        for item in to_judge:
            _record_entry(known, item, [], {"status": "unmatched", "accepted": [], "overflow": [], "below": []}, summary["run_id"])
            summary["unmatched"] += 1
        summary["llm_ok"] = True
        summary["ledger_path"] = str(target_ledger)
        if not dry_run:
            ledger["files"] = known
            _append_run(ledger, summary)
            save_ledger(target_ledger, ledger)
        return summary

    chat_messages = collect_chat_messages(tiers)
    contexts: Dict[str, List[str]] = {}
    for item in to_judge:
        msgs = chat_messages.get(item["chat"]) or []
        contexts[item["sha256"]] = build_file_context(msgs, item["filename"])

    caller = llm_call or _default_llm
    decisions: Dict[str, List[Dict[str, Any]]] = {}
    llm_ok_any = False
    for batch in _batch(to_judge):
        for idx, item in enumerate(batch, start=1):
            item["file_ref"] = "F%d" % idx
        prompt = _fit_prompt(batch, cards, {item["sha256"]: contexts.get(item["sha256"], []) for item in batch})
        try:
            ok, raw = caller(prompt)
        except Exception as exc:  # noqa: BLE001 - 任何 LLM 异常都不能打断采集
            ok, raw = False, f"LLM 调用异常: {exc}"
        if not ok:
            summary["failed"] += len(batch)
            summary["errors"].append(f"LLM 调用失败（{len(batch)} 个文件）: {str(raw)[:160]}")
            continue
        llm_ok_any = True
        try:
            parsed = parse_binding_response(raw, batch, valid_ids)
        except Exception as exc:
            summary["failed"] += len(batch)
            summary["errors"].append(f"LLM 输出解析失败（{len(batch)} 个文件）: {str(exc)[:160]}")
            continue
        for item in batch:
            decisions[item["sha256"]] = parsed.get(item["sha256"], [])
    summary["llm_ok"] = llm_ok_any

    changed_cards: set = set()
    for item in to_judge:
        candidates = decisions.get(item["sha256"])
        if candidates is None:
            continue  # 该批失败，留待下次重试，不写台账
        outcome = decide(candidates, min_confidence=min_confidence, max_cards=max_cards)
        if outcome["status"] == "auto":
            if not dry_run:
                applied = apply_bindings(doc, item["local_path"], [c["project_id"] for c in outcome["accepted"]])
                changed_cards.update(applied)
            summary["auto_bound"] += 1
        elif outcome["status"] == "pending":
            summary["pending"] += 1
        else:
            summary["unmatched"] += 1
        _record_entry(known, item, candidates, outcome, summary["run_id"])

    summary["changed_cards"] = len(changed_cards)
    if not dry_run:
        ledger["files"] = known
        if changed_cards:
            doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
            try:
                atomic_write_json(target_json, doc)
                target_md.write_text(render_projects_markdown(doc), encoding="utf-8")
            except Exception as exc:
                LOGGER.warning("绑定后写回 ACTIVE_PROJECTS 失败：%s", exc)
                summary["errors"].append(f"写回 ACTIVE_PROJECTS 失败: {exc}")
            if sync_callback is not None:
                try:
                    sync_callback()
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("绑定后 Drive 同步失败：%s", exc)
                    summary["errors"].append(f"Drive 同步失败: {exc}")
        _append_run(ledger, summary)
        save_ledger(target_ledger, ledger)

    summary["ledger_path"] = str(target_ledger)
    return summary


def _record_entry(
    known: Dict[str, Any],
    item: Dict[str, Any],
    candidates: List[Dict[str, Any]],
    outcome: Dict[str, Any],
    run_id: str,
) -> None:
    sha = item["sha256"]
    existing = known.get(sha) or {}
    now = _now_iso()
    bindings = list(existing.get("bindings") or [])
    bound_ids = {str(b.get("project_id")) for b in bindings if b.get("source") == "auto"}
    if outcome.get("status") == "auto":
        for cand in outcome.get("accepted") or []:
            if cand["project_id"] in bound_ids:
                continue
            bindings.append({
                "project_id": cand["project_id"],
                "project_name": cand.get("project_name", ""),
                "confidence": cand.get("confidence", 0.0),
                "reason": cand.get("reason", ""),
                "source": "auto",
                "applied_at": now,
                "run_id": run_id,
            })
    accepted_ids = {str(c["project_id"]) for c in outcome.get("accepted") or []}
    overflow_ids = {str(c["project_id"]) for c in outcome.get("overflow") or []}
    for cand in candidates:
        if str(cand.get("project_id")) in accepted_ids:
            cand["decision"] = "auto"
        elif str(cand.get("project_id")) in overflow_ids:
            cand["decision"] = "overflow"
        else:
            cand["decision"] = "below_threshold"
    known[sha] = {
        "sha256": sha,
        "filename": item["filename"],
        "chat": item["chat"],
        "sender": item["sender"],
        "time": item["time"],
        "local_path": item["local_path"],
        "status": "manual" if existing.get("status") == "manual" else outcome["status"],
        "bindings": bindings,
        "candidates": candidates,
        "multi": len([b for b in bindings if b.get("source") == "auto"]) > 1,
        "last_run": run_id,
        "last_run_at": now,
        "first_run_at": existing.get("first_run_at") or now,
        "rolled_back_at": None,
    }


def _append_run(ledger: Dict[str, Any], summary: Dict[str, Any]) -> None:
    runs = ledger.setdefault("runs", [])
    runs.append({
        "run_id": summary.get("run_id"),
        "at": _now_iso(),
        "llm_ok": summary.get("llm_ok"),
        "attempted": summary.get("attempted"),
        "auto_bound": summary.get("auto_bound"),
        "pending": summary.get("pending"),
        "unmatched": summary.get("unmatched"),
        "skipped": summary.get("skipped"),
        "failed": summary.get("failed"),
        "changed_cards": summary.get("changed_cards"),
        "errors": list(summary.get("errors") or [])[:5],
    })


def _norm_path(value: Any) -> str:
    return str(value or "").strip().lower().replace("/", "\\")


def rollback_run(
    run_id: str = "",
    *,
    inbox_dir: Optional[Path] = None,
    projects_json: Optional[Path] = None,
    projects_md: Optional[Path] = None,
    ledger_path: Optional[Path] = None,
    sync_callback: Optional[Callable[[], Any]] = None,
    preview: bool = False,
) -> Dict[str, Any]:
    """回退某一次采集自动写入的附件绑定。

    只撤销 source=auto 的绑定；人工绑定、其他批次仍引用的路径保持不动。
    被回退的文件回到 pending（仍有候选）或 unmatched（无候选），下次采集可重新判定。
    """
    target_ledger = Path(ledger_path) if ledger_path else ledger_path_for(inbox_dir)
    ledger = load_ledger(target_ledger)
    runs = ledger.get("runs") or []
    if not runs:
        return {"ok": False, "error": "绑定台账里还没有任何采集记录"}

    if run_id:
        target = next((r for r in runs if str(r.get("run_id")) == str(run_id)), None)
        if target is None:
            return {"ok": False, "error": f"台账里没有 run_id={run_id} 的采集记录"}
    else:
        target = runs[-1]
    rid = str(target.get("run_id") or "")
    if target.get("rolled_back_at"):
        return {"ok": True, "already": True, "run_id": rid, "files": 0, "bindings": 0, "cards": 0, "kept": 0, "preview": preview}

    files = ledger.get("files") or {}
    entries = {sha: entry for sha, entry in files.items() if str(entry.get("last_run") or "") == rid}
    if not entries:
        return {"ok": True, "run_id": rid, "files": 0, "bindings": 0, "cards": 0, "kept": 0, "preview": preview}

    # 必须保留的（卡, 路径）：人工绑定，以及不属于本批次的其他文件绑定
    keep: set = set()
    for sha, entry in files.items():
        path = _norm_path(entry.get("local_path"))
        for binding in entry.get("bindings") or []:
            is_manual = str(binding.get("source")) != "auto"
            if is_manual or sha not in entries:
                keep.add((str(binding.get("project_id")), path))

    target_json = Path(projects_json) if projects_json else PROJECTS_JSON
    target_md = Path(projects_md) if projects_md else PROJECTS_MD
    doc = load_json(target_json)
    by_id = {str(p.get("id")): p for p in (doc.get("projects") or []) if isinstance(p, dict) and p.get("id")}

    changed_cards: set = set()
    bindings_removed = 0
    kept_bindings = 0
    now = _now_iso()

    for sha, entry in entries.items():
        path = _norm_path(entry.get("local_path"))
        remaining: List[Dict[str, Any]] = []
        for binding in entry.get("bindings") or []:
            if str(binding.get("source")) != "auto":
                remaining.append(binding)
                continue
            bindings_removed += 1
            pid = str(binding.get("project_id"))
            if (pid, path) in keep:
                kept_bindings += 1
                continue
            proj = by_id.get(pid)
            atts = proj.get("attachments") if proj else None
            if not isinstance(atts, list):
                continue
            kept_atts = [a for a in atts if _norm_path(a) != path]
            if len(kept_atts) != len(atts):
                proj["attachments"] = kept_atts
                changed_cards.add(pid)
        entry["bindings"] = remaining
        entry["multi"] = len(remaining) > 1
        entry["status"] = "manual" if remaining else ("pending" if entry.get("candidates") else "unmatched")
        entry["rolled_back_at"] = now

    result = {
        "ok": True,
        "run_id": rid,
        "files": len(entries),
        "bindings": bindings_removed,
        "cards": len(changed_cards),
        "kept": kept_bindings,
        "preview": preview,
    }
    if preview:
        return result

    if changed_cards:
        doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
        atomic_write_json(target_json, doc)
        target_md.write_text(render_projects_markdown(doc), encoding="utf-8")
        if sync_callback is not None:
            try:
                sync_callback()
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("回退绑定后 Drive 同步失败：%s", exc)

    target["rolled_back_at"] = now
    target["rollback"] = {"files": len(entries), "bindings": bindings_removed, "cards": len(changed_cards)}
    ledger["files"] = files
    save_ledger(target_ledger, ledger)
    return result


# ---------------------------------------------------------------- 供服务端使用


def list_binding_entries(
    statuses: Optional[Sequence[str]] = None,
    limit: int = 200,
    inbox_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    path = ledger_path_for(inbox_dir)
    ledger = load_ledger(path)
    wanted = {s for s in (statuses or []) if s} or None
    files = ledger.get("files") or {}
    rows: List[Dict[str, Any]] = []
    for entry in files.values():
        if wanted and str(entry.get("status")) not in wanted:
            continue
        rows.append(dict(entry))
    rows.sort(key=lambda e: str(e.get("last_run_at") or ""), reverse=True)
    rows = rows[: max(1, limit)]

    card_map: Dict[str, str] = {}
    try:
        doc = load_json(PROJECTS_JSON)
        card_map = {str(p.get("id")): str(p.get("name") or "") for p in (doc.get("projects") or []) if isinstance(p, dict) and p.get("id")}
    except Exception:
        card_map = {}

    counts: Dict[str, int] = {}
    for entry in files.values():
        key = str(entry.get("status") or "unknown")
        counts[key] = counts.get(key, 0) + 1

    return {
        "ok": True,
        "exists": path.exists(),
        "ledger_path": str(path),
        "counts": counts,
        "cards": card_map,
        "runs": list(ledger.get("runs") or [])[-5:],
        "items": rows,
    }


def apply_manual_binding(
    project_id: str,
    sha256: str = "",
    local_path: str = "",
    inbox_dir: Optional[Path] = None,
    projects_json: Optional[Path] = None,
    projects_md: Optional[Path] = None,
    ledger_path: Optional[Path] = None,
    sync_callback: Optional[Callable[[], Any]] = None,
) -> Dict[str, Any]:
    pid = (project_id or "").strip()
    if not pid:
        return {"ok": False, "error": "project_id 不能为空"}
    target_json = Path(projects_json) if projects_json else PROJECTS_JSON
    target_md = Path(projects_md) if projects_md else PROJECTS_MD
    target_ledger = Path(ledger_path) if ledger_path else ledger_path_for(inbox_dir)

    ledger = load_ledger(target_ledger)
    files = ledger.get("files") or {}
    sha = (sha256 or "").strip().lower()
    path_hint = (local_path or "").strip().lower()
    entry: Optional[Dict[str, Any]] = None
    key = ""
    if sha and sha in files:
        entry, key = files[sha], sha
    elif path_hint:
        for k, candidate in files.items():
            if str(candidate.get("local_path") or "").strip().lower() == path_hint:
                entry, key = candidate, k
                break
    if entry is None:
        return {"ok": False, "error": "该文件不在绑定台账中，请先执行一次采集"}

    doc = load_json(target_json)
    proj = next((p for p in (doc.get("projects") or []) if str(p.get("id")) == pid), None)
    if proj is None:
        return {"ok": False, "error": f"事务卡 {pid} 不存在"}
    if proj.get("status") in {"archived", "deprecated"}:
        return {"ok": False, "error": f"事务卡 {pid} 已归档，不能绑定"}

    local = str(entry.get("local_path") or "").strip()
    applied = apply_bindings(doc, local, [pid])
    if applied:
        doc["updated_at"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
        atomic_write_json(target_json, doc)
        target_md.write_text(render_projects_markdown(doc), encoding="utf-8")
        if sync_callback is not None:
            try:
                sync_callback()
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("人工绑定后 Drive 同步失败：%s", exc)

    bindings = list(entry.get("bindings") or [])
    if not any(str(b.get("project_id")) == pid and b.get("source") == "manual" for b in bindings):
        bindings.append({
            "project_id": pid,
            "project_name": str(proj.get("name") or ""),
            "confidence": 1.0,
            "reason": "人工绑定",
            "source": "manual",
            "applied_at": _now_iso(),
            "run_id": "",
        })
    entry["bindings"] = bindings
    entry["status"] = "manual"
    entry["multi"] = len(bindings) > 1
    files[key] = entry
    ledger["files"] = files
    save_ledger(target_ledger, ledger)
    return {"ok": True, "sha256": key, "project_id": pid, "applied": applied, "file": entry}


def default_sync_callback() -> Any:
    """供采集脚本使用：本地写完立即触发一次 Drive 同步（失败仅记日志）。"""
    from google_sync import sync_projects_to_drive_async

    return sync_projects_to_drive_async()
