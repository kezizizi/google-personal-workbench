"""微信采集、归档、分析与导入候选的 HTTP 处理。"""

from __future__ import annotations

import datetime as dt
import hashlib
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List

from config import TEST_MODE, WECHAT_DIR, is_protected_subtree
from llm_service import analyze_text_to_proposals
from storage import atomic_write_json, load_json, recent_wechat_files
import onboarding
import wechat_collect_runtime as collect_runtime
import wechat_jobs
from import_candidates import change_import_candidate
from import_sources import (
    import_progress_targets,
    import_remote_options,
    import_source_inventory,
    import_source_matches,
    load_import_candidates,
    load_import_source_progress,
    register_import_candidates,
)
from wechat_archive import (
    resolve_wechat_archive,
    wechat_archive_detail,
    wechat_archive_record,
    wechat_proposals_path,
)
from wechat_pipeline import (
    _collect_wechat,
    _retry_wechat_upload,
    analyze_wechat_log,
    register_wechat_analysis,
)


class WechatRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_wechat_recent_logs(self) -> None:
        import wechat_drive

        logs: List[Dict[str, Any]] = []
        for f in recent_wechat_files(WECHAT_DIR, "*_wechat_raw.md")[:5]:
            st = f.stat()
            record = wechat_archive_record(f)
            logs.append({
                "filename": f.name,
                "md_path": str(f),
                "size_bytes": st.st_size,
                "mtime": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "proposals_ready": wechat_proposals_path(f).is_file(),
                "drive_uploaded": wechat_drive.uploaded(f),
                "window": record["window"],
                "messages": record["messages"],
                "chats_count": record["chats_count"],
                "analyzed": record["analyzed"],
                "landed": record["landed"],
            })
        self.send_json(200, {"ok": True, "logs": logs})

    def handle_wechat_archive(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
        values = query.get("md_path") or query.get("filename") or []
        if len(values) != 1:
            self.send_json(400, {"error": "请选择一份微信归档。"})
            return
        try:
            raw_path = resolve_wechat_archive(values[0])
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return
        try:
            self.send_json(200, {"ok": True, **wechat_archive_detail(raw_path)})
        except OSError:
            self.send_json(404, {"error": "无法读取这份微信归档。"})

    def handle_wechat_candidates(self) -> None:
        inventory = import_source_inventory()
        source_progress = load_import_source_progress()
        self.send_json(200, {"candidates": [
            {**row, **({"result": source_progress[row["operation"]]}
                       if row.get("operation") in source_progress and row["state"] == "applied" else {}),
             "matches": import_source_matches(row, inventory) if row["state"] == "pending" else []}
            for row in load_import_candidates().values()
        ], "progress_sources": import_progress_targets(inventory), "remote_targets": {
            "event": import_remote_options("event"),
            "task": import_remote_options("task"),
        }})

    def handle_wechat_sessions(self) -> None:
        if TEST_MODE:
            self.send_json(403, {"error": "隔离测试实例不可读取本机微信会话。"})
            return
        cli = onboarding.discover_wechat()
        if not cli:
            self.send_json(409, {"error": "请先安装并检测微信采集工具。"})
            return
        from scripts.wechat_collector import DYNAMIC_SESSION_CONTAINERS, fetch_recent_sessions
        from wechat_rules import builtin_filters, effective_rules, summarize
        rows, error = fetch_recent_sessions(cli, 300)
        if error:
            self.send_json(502, {"error": "无法读取微信会话，请检查微信和采集工具。"})
            return
        sessions = [{"username": row["username"], "chat": row.get("chat") or row["username"],
                     "is_group": bool(row.get("is_group"))}
                    for row in rows
                    if row.get("username") and row["username"] not in DYNAMIC_SESSION_CONTAINERS]
        document = onboarding.load_json(onboarding.wechat_config_path()) \
            if onboarding.wechat_config_path().is_file() else {}
        summary = summarize(sessions, rules=effective_rules(document),
                            session_rules=document.get("session_rules") or {},
                            filters=builtin_filters(document))
        self.send_json(200, {"sessions": summary["rows"], "counts": summary["counts"],
                             "total": summary["total"]})

    def handle_wechat_collect_status(self, parsed) -> None:
        limits = urllib.parse.parse_qs(parsed.query, keep_blank_values=True).get("limit", ["10"])
        try:
            if len(limits) != 1 or not limits[0].isascii() or not limits[0].isdecimal():
                raise ValueError
            limit = int(limits[0])
            if limit < 1:
                raise ValueError
        except ValueError:
            self.send_json(400, {"ok": False, "error": "limit must be a positive integer"})
            return
        from scripts.wechat_collector import collection_watermark
        watermark_path = WECHAT_DIR / "_watermark.json"
        end, source = collection_watermark(watermark_path)
        runs = collect_runtime.status(min(limit, 20))
        try:
            saved = load_json(watermark_path)
        except (OSError, ValueError):
            saved = {}
        latest = runs.get("last_run") or {}
        undo = (latest.get("run_id") if not runs["active_runs"] and isinstance(saved, dict)
                and saved.get("run_id") == latest.get("run_id") and "previous_end_time" in saved else None)
        self.send_json(200, {**runs, "watermark": {"end": end, "source": source,
                                                  **({"undo_run_id": undo} if undo else {})}})

    def handle_wechat_job(self, parsed) -> None:
        job = wechat_jobs.status(parsed.path.rsplit("/", 1)[-1])
        self.send_json(200, job) if job else self.send_json(
            404, {"error": "任务记录已不可用，请查看最近采集记录或重新分析。"})

    def handle_collect_wechat(self, body: Dict[str, Any]) -> None:
        self.send_json(*_collect_wechat(body))

    def handle_wechat_collect_start(self, body) -> None:
        self.send_json(*wechat_jobs.start("collect", lambda job_id: _collect_wechat(body, run_id=job_id)))

    def handle_wechat_drive_folder(self, body) -> None:
        try:
            self.send_json(200, {"folder": onboarding.configure_wechat_drive(body)})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except (OSError, KeyError):
            self.send_json(502, {"error": "Drive 无法确认此目录，请检查授权或目录权限。"})

    def handle_wechat_drive_retry(self, body) -> None:
        self.send_json(*_retry_wechat_upload(body))

    def handle_wechat_undo_watermark(self, body) -> None:
        from scripts.wechat_collector import undo_watermark
        try:
            previous = undo_watermark(WECHAT_DIR, body.get("end"), body.get("run_id"))
            self.send_json(200, {"end": previous})
        except (OSError, ValueError):
            self.send_json(409, {"error": "水位线已改变、采集正在进行或这条记录无法安全撤销。"})

    def handle_wechat_analyze_proposals(self, body: Dict[str, Any], *, background=False) -> None:
        raw_path = body.get("md_path")
        raw_path = raw_path.strip() if isinstance(raw_path, str) else ""
        if not raw_path:
            self.send_json(400, {"error": "md_path is required"})
            return
        md_path = Path(raw_path).resolve()
        wechat_root = WECHAT_DIR.resolve()
        try:
            rel_parts = md_path.relative_to(wechat_root).parts
        except ValueError:
            self.send_json(400, {"error": "md_path must be inside 02_inbox/wechat"})
            return
        if is_protected_subtree(Path(*rel_parts)) or not md_path.is_file() or not md_path.name.endswith("_wechat_raw.md"):
            self.send_json(404, {"error": "wechat log not found or restricted"})
            return
        if background and any(md_path.name in run["artifact_paths"] for run in collect_runtime.status(1)["active_runs"]):
            self.send_json(409, {"error": "这一轮采集仍在处理，请在采集完成后再分析这份归档。"})
            return

        def analyze(job_id=None):
            try:
                previous = wechat_proposals_path(md_path)
                cached = load_json(previous) if previous.is_file() else None
                # 只有完整跑完的一轮才当缓存复用；部分成功的那份留在盘上是给界面
                # 看的，再点一次分析应该重跑，否则永远补不齐没跑完的分片。
                if isinstance(cached, dict) and cached.get("status") == "success":
                    register_wechat_analysis(cached, md_path)
                    return 200, cached
                if not job_id:
                    result = analyze_wechat_log(md_path)
                else:
                    result = analyze_wechat_log(md_path, progress=lambda *counts: wechat_jobs.progress(job_id, *counts))
                if result.get("ok"):
                    atomic_write_json(previous, result)
                    register_wechat_analysis(result, md_path)
                return 200, result
            except (ValueError, OSError):
                return 404, {"error": "无法读取微信归档或分析结果。"}

        self.send_json(*(wechat_jobs.start("analysis", analyze, archive=str(md_path))
                         if background else analyze()))

    def handle_parse_text_proposals(self, body: Dict[str, Any]) -> None:
        raw_text = (body.get("text") or "").strip()
        if not raw_text:
            self.send_json(400, {"error": "text is required"})
            return
        res = analyze_text_to_proposals(raw_text, "手动粘贴文本")
        if res.get("ok"):
            proposals = res.get("proposals") or []
            rows = register_import_candidates(proposals, "粘贴文本", hashlib.sha256(raw_text.encode()).hexdigest())
            for proposal, row in zip(proposals, rows):
                proposal["candidate_id"] = row["id"]
                proposal["candidate_revision"] = row["revision"]
        self.send_json(200, res)

    def handle_import_candidate(self, body: Dict[str, Any]) -> None:
        ids = body.get("ids")
        action = body.get("action")
        if (not isinstance(ids, list) or not ids or len(ids) > 100 or
                any(not isinstance(value, str) for value in ids) or
                action not in {"accept", "append", "ongoing", "ignore", "restore", "edit", "withdraw",
                               "retry_sync", "reconcile_sync"}):
            self.send_json(400, {"error": "候选操作无效"})
            return
        if len(ids) > 1 and action != "accept":
            self.send_json(400, {"error": "该操作需要逐条确认"})
            return
        edits = body.get("edits") if isinstance(body.get("edits"), dict) and len(ids) == 1 else {}
        results = []
        for candidate_id in dict.fromkeys(ids):
            try:
                revision = body.get("revision")
                if isinstance(revision, dict):
                    revision = revision.get(candidate_id)
                candidate = change_import_candidate(candidate_id, action, edits, revision=revision)
                results.append({"id": candidate_id, "candidate": {
                    **candidate, "matches": import_source_matches(candidate) if candidate["state"] == "pending" else [],
                }})
            except ValueError as error:
                row = load_import_candidates().get(candidate_id) or {}
                results.append({"id": candidate_id, "error": str(error), "matches": import_source_matches(row),
                                "withdraw_pending": bool(row.get("withdraw_pending"))})
        self.send_json(200, {"results": results})

    def handle_wechat_adopt_proposals(self, body: Dict[str, Any]) -> None:
        items = body.get("proposals")
        if not isinstance(items, list) or not items:
            self.send_json(400, {"error": "proposals list is required"})
            return

        adopted, indices, errors = [], [], []
        for index, item in enumerate(items):
            try:
                if not isinstance(item, dict):
                    raise ValueError("候选格式不正确")
                candidate_id = item.get("candidate_id")
                if candidate_id is not None and not isinstance(candidate_id, str):
                    raise ValueError("候选编号无效")
                expected_revision = item.get("candidate_revision")
                if expected_revision is None:
                    raise ValueError("候选版本已过期，请刷新候选后重试")
                if not candidate_id:
                    row, = register_import_candidates([item], "导入", "legacy")
                    candidate_id = row["id"]
                candidate = change_import_candidate(candidate_id, "append" if item.get("mode") == "append" else "accept",
                                                    item, revision=expected_revision)
                if candidate.get("result"):
                    adopted.append(candidate["result"])
                    indices.append(index)
            except ValueError as error:
                errors.append(str(error))
        self.send_json(200, {"ok": not errors, "adopted": adopted, "adopted_indices": indices,
                             "created_projects": [], "updated_projects": [], "errors": errors})
