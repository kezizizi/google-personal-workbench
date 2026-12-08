"""微信采集、分析与自动落地流水线（无 HTTP 依赖）。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Dict, Optional

from config import (
    LOGGER,
    PROJECTS_JSON,
    PYTHON_EXE,
    TEST_MODE,
    WECHAT_COLLECTOR,
    WECHAT_DIR,
    is_protected_subtree,
    run_cmd,
    workbench_now,
)
from llm_service import analyze_text_to_proposals
from storage import atomic_write_json, load_json
from onboarding import settings as onboarding_settings
import onboarding
import wechat_auto_apply
import wechat_collect_runtime as collect_runtime
from daily_brief import maybe_generate_brief_from_collection
from import_candidates import change_import_candidate
from import_sources import (
    import_progress_targets,
    import_source_inventory,
    import_source_matches,
    import_titles_match,
    load_import_candidates,
    register_import_candidates,
)
from wechat_archive import _archive_text_for_model, wechat_collection_start, wechat_proposals_path
from wechat_landing import _auto_apply_api_summary


# 保存导入时的默认 run_cmd 引用：测试若替换 server.run_cmd，仍走原来的子进程分支；
# 未替换时说明是真实运行，直接在工作台进程内采集，避免编译版 sys.executable 指向错误目标。
_CONFIG_RUN_CMD = run_cmd


def analyze_wechat_log(raw_path, *, progress=None):
    raw_path = raw_path.resolve()
    relative = raw_path.relative_to(WECHAT_DIR.resolve())
    if (is_protected_subtree(relative) or not raw_path.is_file()
            or not raw_path.name.endswith("_wechat_raw.md")):
        raise ValueError("Unknown WeChat collection record.")
    options = {"progress": progress} if progress is not None else {}
    text, excluded, unresolved = _archive_text_for_model(raw_path)
    inventory = import_source_inventory()
    targets = import_progress_targets(inventory)
    analyzed = analyze_text_to_proposals(text, "微信增量采集记录", progress_sources=targets, **options)
    analyzed["md_path"] = str(raw_path)
    analyzed["run_id"] = wechat_auto_apply.run_id_for(raw_path)
    analyzed["generated_at"] = workbench_now().strftime("%Y-%m-%d %H:%M:%S")
    analyzed["excluded_sessions"] = excluded
    analyzed["unresolved_off_model_rules"] = unresolved
    if analyzed.get("ok") and analyzed.get("truncated"):
        analyzed["status"] = "partial"
    if analyzed.get("ok"):
        qualify_wechat_proposals(analyzed, inventory, targets)
    for index, proposal in enumerate(analyzed.get("proposals") or []):
        proposal["source_key"] = f"{relative.as_posix()}:{index}"
    return analyzed


def qualify_wechat_proposals(result, inventory, targets):
    projects = [card for card in load_json(PROJECTS_JSON).get("projects", [])
                if card.get("status") not in {"done", "archived", "deprecated"}]
    by_source = {target["key"]: target["summary"] for target in targets}
    by_card = {card["id"]: card.get("name", "") for card in projects}
    known_titles = [wechat_auto_apply.normalize_name(title) for title in (*by_source.values(), *by_card.values())]
    qualified = []
    for row in result.get("proposals") or []:
        if not row.get("evidence") or not row.get("summary") or not row.get("goal"):
            continue
        evidence = [row["evidence"], *row.get("supporting_evidence", [])]
        row["evidence_refs"] = sorted(set(evidence))
        row["evidence"] = "\n".join(evidence)
        if row.get("mode") == "append":
            target_name = by_card.get(row.get("target_project_id")) or by_source.get(row.get("target_source_id"))
            if not target_name:
                row["review_reason"] = row.get("review_reason") or "请选择进展目标"
            elif (known_titles.count(wechat_auto_apply.normalize_name(target_name)) != 1
                  or wechat_auto_apply.normalize_name(target_name) not in wechat_auto_apply.normalize_name(row["evidence"])):
                row["review_reason"] = row.get("review_reason") or "请核对进展与目标的关系"
        elif row.get("kind") not in {"event", "task"}:
            row["review_reason"] = row.get("review_reason") or "请确认是活动、待办还是进展"
        elif row["kind"] == "event" and not (row.get("start_at") and row.get("end_at")):
            row["review_reason"] = row.get("review_reason") or "请补充活动时间"
        elif any(import_titles_match(card.get("name"), row["summary"]) for card in projects):
            row["review_reason"] = row.get("review_reason") or "已有同名行动卡，请核对是否为进展"
        else:
            matches = import_source_matches(row, inventory)
            if any(wechat_auto_apply.normalize_name(match["summary"]) == wechat_auto_apply.normalize_name(row["summary"])
                   and wechat_auto_apply.normalize_name(match["goal"]) == wechat_auto_apply.normalize_name(row["goal"])
                   and all(str(match[field]) == str(row.get(field) or "")
                           for field in ("start_at", "end_at", "due_at", "location"))
                   for match in matches):
                continue
            if matches:
                row["review_reason"] = row.get("review_reason") or "请核对与已有日程或待办的关系"
        key = (row.get("source_session"), row.get("mode"), row.get("kind"),
               row.get("target_project_id"), row.get("target_source_id"),
               wechat_auto_apply.normalize_name(row["summary"]), wechat_auto_apply.normalize_name(row["goal"]))
        similar = next((other for other_key, other in qualified
                        if other_key == key and set(other["evidence_refs"]).intersection(row["evidence_refs"])), None)
        if similar:
            if any(similar.get(field) != row.get(field) for field in ("due_at", "start_at", "end_at", "location")):
                similar["review_reason"] = "同一事项有不同时间或地点，请核对来源"
            similar["evidence_refs"] = sorted(set(similar["evidence_refs"] + row["evidence_refs"]))
            similar["evidence"] = "\n".join(similar["evidence_refs"])
        else:
            qualified.append((key, row))
    result["filtered_count"] = len(result.get("proposals") or []) - len(qualified)
    result["proposals"] = [row for _, row in qualified]


def register_wechat_analysis(result, source):
    receipt_path = wechat_auto_apply.receipt_path(source)
    receipt = load_json(receipt_path) if receipt_path.is_file() else {}
    historical = {entry.get("source_key") for kind in ("created", "updated")
                  for entry in receipt.get(kind, []) if not entry.get("candidate_id")}
    proposals = result.get("proposals") or []
    rows = register_import_candidates(proposals, "微信", source.name, historical)
    for proposal, row in zip(proposals, rows):
        proposal["candidate_id"] = row["id"]
        proposal["candidate_revision"] = row["revision"]
    return rows


def apply_automatic_import(result, source, *, automatic=True):
    if not result.get("ok"):
        return wechat_auto_apply.record_failure(source, result.get("error") or "识别失败")
    rows = register_wechat_analysis(result, source)
    path = wechat_auto_apply.receipt_path(source)
    receipt = load_json(path) if path.is_file() else {}
    receipt.update(run_id=wechat_auto_apply.run_id_for(source), md_path=str(source), candidate_workflow=True,
                   source_log=source.name, model_ok=True,
                   generated_at=workbench_now().isoformat(timespec="seconds"))
    receipt.setdefault("created", [])
    receipt.setdefault("updated", [])
    receipt.update(skipped=[], failures=[])
    receipt.update(wechat_auto_apply._analysis_receipt_fields(result))
    receipt["failures"].extend({**item, "source_key": "", "summary": ""} for item in receipt.get("chunk_failures", []))
    collect_runtime.set_progress("items", len(rows))
    visited = set()
    for item, row in zip(result.get("proposals") or [], rows):
        collect_runtime.advance()
        if row["id"] in visited:
            continue
        visited.add(row["id"])
        if not automatic or row["state"] != "pending" or row.get("manual_only"):
            continue
        if row.get("review_reason"):
            receipt["skipped"].append({"summary": row["summary"], "reason": row["review_reason"]})
            continue
        if not row["evidence"]:
            receipt["skipped"].append({"summary": row["summary"], "reason": "来源证据待确认"})
            continue
        try:
            applied = change_import_candidate(row["id"], "append" if row["mode"] == "append" else "accept",
                                              {}, automatic=True, revision=row["revision"])
        except ValueError as error:
            receipt["skipped"].append({"summary": row["summary"], "reason": str(error),
                                       "source_key": item.get("source_key", "")})
            continue
        outcome = applied.get("result")
        if not outcome:
            continue
        entry = {"name": row["summary"], "kind": outcome["kind"], "source_key": item.get("source_key", ""),
                 "candidate_id": row["id"], "category": row["category"]}
        if outcome["kind"] == "append":
            target = {"card_id": outcome["id"]} if not outcome.get("source_kind") else {"item_id": outcome["id"]}
            receipt["updated"].append({**entry, **target, "progress_line": outcome["line"]})
        else:
            receipt["created"].append({**entry, "item_id": outcome["id"], "local": outcome["local"]})
    pending = load_import_candidates()
    pending_ids = [candidate_id for candidate_id in dict.fromkeys(row["id"] for row in rows)
                   if pending.get(candidate_id, {}).get("state") == "pending"]
    receipt.update(status="partial" if result.get("status") == "partial" else "success",
                   pending_count=len(pending_ids), pending_ids=pending_ids,
                   new_count=len(receipt["created"]), updated_count=len(receipt["updated"]))
    atomic_write_json(path, receipt)
    return receipt


def run_wechat_follow_up(collection):
    """采集成功后的完整链条：分析（分片）→ 自动落地 → 日报。

    定时任务与界面「立即采集」共用这一条路径，所以开关判断、幂等与失败兜底
    只写一份。返回值给界面用：本轮有没有跑、分析结果、自动落地回执。
    """
    outcome: Dict[str, Any] = {"automation": False, "analyzed": False, "status": "", "receipt": None}
    collect_runtime.begin("analysis")
    if collection.get("total_messages") and collection.get("md_path"):
        outcome["automation"] = bool(onboarding_settings().get("wechat_automation"))
        source: Optional[Path] = None
        try:
            source = Path(collection["md_path"])
            proposals = analyze_wechat_log(source)
            if proposals.get("ok") and collection.get("collection_partial"):
                proposals["status"] = "partial"
            outcome["analyzed"] = bool(proposals.get("ok"))
            outcome["status"] = str(proposals.get("status") or ("success" if proposals.get("ok") else "failed"))
            if proposals.get("ok"):
                path = wechat_proposals_path(source)
                atomic_write_json(path, proposals)
                collect_runtime.record_artifacts(path)
                collect_runtime.complete("partial" if outcome["status"] == "partial" else "success")
            else:
                collect_runtime.complete("failed", error_detail=proposals.get("error"))
                LOGGER.info("Scheduled proposal analysis could not obtain model output.")
            collect_runtime.begin("apply")
            can_apply = (outcome["automation"] and outcome["status"] == "success"
                         and onboarding_settings().get("wechat_automation"))
            outcome["receipt"] = (apply_automatic_import(proposals, source) if can_apply
                                  else apply_automatic_import(proposals, source, automatic=False))
            collect_runtime.record_artifacts(wechat_auto_apply.receipt_path(source))
            if not proposals.get("ok"):
                collect_runtime.complete("skipped")
            elif outcome["receipt"].get("status") == "failed":
                collect_runtime.complete("failed")
            elif not can_apply:
                collect_runtime.complete("skipped")
            else:
                collect_runtime.complete("success")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            collect_runtime.complete("failed", error_detail=exc)
            LOGGER.info("Scheduled proposal analysis could not process the collected log.")
            if source is not None:
                outcome["receipt"] = wechat_auto_apply.record_failure(
                    source, f"本轮分析或落地未能完成：{type(exc).__name__}")
    else:
        collect_runtime.complete("skipped")
    collect_runtime.begin("brief")
    brief = maybe_generate_brief_from_collection(collection)
    if isinstance(brief, dict):
        if brief.get("skipped"):
            collect_runtime.complete("skipped")
        elif not brief.get("ok"):
            collect_runtime.complete("failed", error_detail=brief.get("error"))
    return outcome


def _retry_wechat_upload(body):
    import wechat_drive

    filename = body.get("filename")
    if not isinstance(filename, str) or filename != Path(filename).name:
        return 400, {"error": "请选择有效的微信归档。"}
    filters = onboarding.wechat_filter_config()
    folder = filters["drive_archive_folder"]
    if not filters["drive_archive_enabled"] or not folder:
        return 409, {"error": "请先在消息来源设置中启用 Drive 并选择微信归档目录。"}
    try:
        wechat_drive.upload(WECHAT_DIR / filename, folder)
    except (OSError, ValueError, KeyError):
        return 502, {"error": "Drive 未确认上传。请检查连接或目录权限后重试。"}
    return 200, {"ok": True}


def _collect_wechat(body: Dict[str, Any], *, require_enabled: bool = False,
                    run_id=None) -> tuple[int, Dict[str, Any]]:
    mode = body.get("mode", "since_last")
    days = body.get("days")
    no_advance = body.get("no_advance", False)
    if type(no_advance) is not bool:
        return (400, {"ok": False, "error": "no_advance 必须为布尔值"})
    if mode not in ("since_last", "days"):
        return (400, {"ok": False, "error": "请选择采集范围"})
    if mode == "days" and (type(days) is not int or not 1 <= days < dt.date.today().toordinal()):
        return (400, {"ok": False, "error": "请输入有效的采集天数"})
    if require_enabled and (TEST_MODE or not onboarding_settings().get("wechat")):
        return 200, {"ok": False, "skipped": "disabled", "message": "微信采集未启用。"}
    no_advance = no_advance or mode == "days"
    if mode == "since_last" and not wechat_collection_start():
        mode, days = "days", 3
    try:
        if not TEST_MODE or run_cmd is _CONFIG_RUN_CMD:
            # 真实运行：直接走进程内入口，统一 WECHAT_DIR / CONFIG/wechat.json，
            # 也避免编译版 sys.executable == workbench.exe 时子进程路径错位。
            result = onboarding.collect_wechat(
                hours=days * 24 if mode == "days" else None,
                since_last=mode == "since_last",
                no_advance=no_advance,
                allow_in_test=not require_enabled,
                follow_up=run_wechat_follow_up,
                **({"run_id": run_id} if run_id else {}),
            )
        else:
            command = [PYTHON_EXE, str(WECHAT_COLLECTOR)]
            if mode == "days":
                command.extend(["--hours", str(days * 24)])
            else:
                command.append("--since-last")
            if no_advance:
                command.append("--no-advance")
            result = collect_runtime.CollectionResult(*run_cmd(command, timeout=600))
            result.run_follow_up("manual", run_wechat_follow_up)
    except Exception as exc:  # noqa: BLE001 - 超时/启动失败也要回结构化错误
        return (500, {"ok": False, "error": f"采集进程启动或执行异常：{onboarding._summarize_wechat_failure(exc)}"})
    if result.code == 124:
        return (504, {"ok": False, "error_code": collect_runtime.TIMEOUT_ERROR_CODE,
                      "error": collect_runtime.TIMEOUT_DETAIL})
    if result.code in collect_runtime.ADMISSION_ERRORS and not result.output:
        error_code, detail = collect_runtime.ADMISSION_ERRORS[result.code]
        return ({2: 400, 3: 409, 4: 403}[result.code],
                {"ok": False, "error_code": error_code, "error": detail})
    if not result.parsed:
        detail = onboarding._summarize_wechat_failure(result.error or result.output)
        if detail == "微信采集未启用。":
            return 200, {"ok": False, "skipped": "disabled", "message": detail}
        LOGGER.warning("WeChat collector did not return JSON: %s", detail)
        error = detail or "采集失败，请检查采集工具配置"
        return (500, {"ok": False, "error": error})
    data = result.payload
    if result.code == 1 and isinstance(data, dict) and data.get("watermark_advanced") is False:
        data = {**data, "error": "本轮采集有错误，水位线未推进。可展开采集记录查看失败阶段。"}
    outcome = result.follow_up or {}
    if isinstance(data, dict) and outcome.get("receipt"):
        data = {**data, "wechat_auto_apply": _auto_apply_api_summary(outcome)}
    return (200 if result.code == 0 else 500, data)
