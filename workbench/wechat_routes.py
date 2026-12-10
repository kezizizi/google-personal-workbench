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
from import_sources import register_import_candidates
from wechat_archive import (
    resolve_wechat_archive,
    wechat_archive_detail,
    wechat_archive_record,
    wechat_proposals_path,
)
from wechat_pipeline import (
    _collect_wechat,
    analyze_wechat_log,
    register_wechat_analysis,
)


class WechatRoutes:
    """WorkbenchHandler 的路由处理方法：只做参数解析与响应。"""

    def handle_wechat_recent_logs(self) -> None:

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
                "window": record["window"],
                "messages": record["messages"],
                "chats_count": record["chats_count"],
                "analyzed": record["analyzed"],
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
                            filters=builtin_filters(document),
                            fixed_names=document.get("sessions") or () if not document.get("dynamic_only") else ())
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
                # 只有成功的一轮才当缓存复用（失败的一轮根本不落盘）。
                # 模型出过提案却因证据对不上被全部丢光的结果不复用：那是格式问题造成的假空，
                # 重点一次应当真的重跑。合法的空结果（比如都与已有日程重复）照常复用。
                # 没有 dropped_no_evidence 字段的是旧版结果，丢光了提案的也按假空处理。
                if (isinstance(cached, dict) and cached.get("status") == "success"
                        and (cached.get("proposals")
                             or not (cached.get("dropped_no_evidence")
                                     or ("dropped_no_evidence" not in cached and cached.get("filtered_count"))))):
                    register_wechat_analysis(cached, md_path)
                    return 200, cached
                if not job_id:
                    result = analyze_wechat_log(md_path)
                else:
                    result = analyze_wechat_log(
                        md_path, cancel=wechat_jobs.cancel_event(job_id),
                        progress=lambda *counts: wechat_jobs.progress(job_id, *counts))
                if result.get("ok"):
                    atomic_write_json(previous, result)
                    register_wechat_analysis(result, md_path)
                return 200, result
            except (ValueError, OSError):
                return 404, {"error": "无法读取微信归档或分析结果。"}

        self.send_json(*(wechat_jobs.start("analysis", analyze, archive=str(md_path))
                         if background else analyze()))

    def handle_wechat_backfill(self, body: Dict[str, Any]) -> None:
        """新会话确认后补分析：start 开始/重试一批，dismiss 收起上一次的结果（ADR-0043）。"""
        import wechat_backfill
        action = body.get("action")
        if action == "dismiss":
            wechat_backfill.dismiss()
            self.send_json(200, {"ok": True})
        elif action == "start":
            status = wechat_backfill.inbox_status() or {}
            if not (status.get("messages") or (status.get("last") or {}).get("ok") is False):
                self.send_json(409, {"error": "没有等待补分析的消息。"})
                return
            code, job = wechat_backfill.start()
            self.send_json(202 if code == 409 else code, job if code != 409 else {"ok": True, "running": True})
        else:
            self.send_json(400, {"error": "action 必须是 start 或 dismiss"})

    def handle_wechat_scope(self, body: Dict[str, Any]) -> None:
        """助手引导的采集范围，按步骤把关（ADR-0044）：scan、decline、identity、confirm_identity、classify、apply、undo、status。"""
        import wechat_scope_board as scope
        action = body.get("action")
        steps = {
            "scan": lambda: scope.scan(),
            "decline": lambda: scope.decline(body.get("scan_id")),
            "identity": lambda: scope.draft_identity(body.get("scan_id"), body.get("consent")),
            "confirm_identity": lambda: scope.confirm_identity(
                body.get("scan_id"), body.get("text"), body.get("expected_revision")),
            "classify": lambda: scope.classify(body.get("scan_id")),
            "apply": lambda: scope.apply(body.get("scan_id"), body.get("placement"), body.get("keywords")),
            "undo": scope.undo,
            "status": scope.status,
        }
        step = steps.get(action) if isinstance(action, str) else None
        if step is None:
            self.send_json(400, {"error": "不支持的步骤。"})
            return
        try:
            self.send_json(200, step())
        except scope.ScopeError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except (OSError, ValueError):
            self.send_json(500, {"error": "读取或写入微信采集配置时出错，请检查配置文件。"})

    def handle_wechat_analyze_cancel(self, body: Dict[str, Any]) -> None:
        job_id = body.get("job_id")
        job = wechat_jobs.cancel(job_id) if isinstance(job_id, str) else None
        if job is None:
            self.send_json(404, {"error": "没有正在进行的分析。"})
            return
        self.send_json(202, job)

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
