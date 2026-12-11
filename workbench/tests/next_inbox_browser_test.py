#!/usr/bin/env python3
"""Browser contract tests for issue #138 (NextInboxPage: queue, import drawer, WeChat collection UI).

No real collection, analysis, sending or external call happens: every /api/inbox*, /api/wechat/* and model route is
answered by a stub in this file, and a catch-all stub aborts anything not listed. The real isolated live server only
serves the page, the overview and the setup data.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AXE_PATH = ROOT / "node_modules" / "axe-core" / "axe.min.js"
ARCHIVE_PATH = "C:/fixture/wechat/2026-12-11_0930_wechat_raw.md"
RUN_A = "run-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _run_axe(page, label: str):
    assert AXE_PATH.is_file(), f"axe-core not found at {AXE_PATH}"
    page.wait_for_timeout(450)  # let colour transitions settle so axe does not sample a mid-transition colour
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("""async () => window.axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa']}})""")
    violations = results.get("violations", [])
    assert not violations, f"{label} axe violations: {[(v['id'], [n['target'] for n in v['nodes']]) for v in violations]}"


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings

    assert DATA_DIR == data_dir
    update_settings(complete=True)


# ---------------------------------------------------------------- stub data

TYPES = [("candidate", "候选卡"), ("verification", "待核验"), ("proposal", "未答复建议"), ("collection_scope", "新会话"),
         ("preference", "派单偏好建议"), ("suggestion", "学习建议"), ("review", "派单回顾"), ("learning_review", "学习回顾")]


def _candidate(cid, summary, kind="event", **extra):
    row = {"id": cid, "state": "pending", "revision": 1, "summary": summary, "source": "wechat", "evidence": "来源原话：周五上午开组会",
           "kind": kind, "mode": "", "category": "", "target_project_id": "", "background": "", "goal": "", "start_at": "", "end_at": "",
           "due_at": "", "location": "", "attachments": [], "source_text": "", "source_text_unmatched": False}
    row.update(extra)
    return {"type": "candidate", "id": cid, "state": "pending", "title": summary, "source": "微信", "candidate": row,
            "suggestion": {"action": "entry", "card_id": "", "reason": "有明确开始与结束时间，适合建为日程", "similar_entries": []}}


def _pending_items():
    return [
        _candidate("c1", "周五组会", start_at="2031-05-09T10:00", end_at="2031-05-09T11:00", location="会议室 A",
                   attachments=["C:/fixture/agenda.pdf"], source_text="周五上午十点开组会"),
        _candidate("c2", "整理申报材料", kind="task", due_at="2031-05-12"),
        {"type": "verification", "id": "v1", "state": "pending", "title": "助手回写", "source": "助手",
         "verification": {"id": "v1", "card_id": "card-1", "state": "pending", "agent": "Codex", "dispatch_id": "disp-fixture-003",
                          "session_id": "sess-fixture-003", "summary": "完成了三篇论文的对比", "created_at": "2026-12-11T13:09:00",
                          "handled_at": "", "return_reason": "", "revision": 1,
                          "changes": {"progress": "已完成三篇论文的对比", "status": "in_progress",
                                      "steps": [{"id": "s_4fbd16d4", "text": "实现三层精简卡片", "status": "done"}]}},
         "card": {"id": "card-1", "name": "整理文献阅读摘要", "status": "pending"}},
        {"type": "proposal", "id": "p1", "state": "pending", "title": "新建日程：路线图复盘", "source": "助手",
         "proposal": {"id": "p1", "state": "pending", "where": "inbox", "revision": 1, "tool": "create_calendar_entry",
                      "arguments": {"title": "路线图复盘"}, "summary": "新建日程：路线图复盘", "reason": "助手建议安排复盘",
                      "card_id": "", "card_name": "", "error": "", "created_at": "2026-12-11T10:00:00", "handled_at": ""}},
        {"type": "collection_scope", "id": "scope-1", "state": "pending", "title": "示例新会话", "source": "微信", "kind": "group"},
        {"type": "preference", "id": "pref-1", "state": "suggested", "title": "偏好", "source": "助手",
         "preference": {"id": "pref-1", "scope": {"kind": "global", "value": ""}, "content": "动手前先给出方案", "evidence": "近期多次要求",
                        "state": "suggested", "revision": 1}},
        {"type": "suggestion", "id": "sug-1", "state": "suggested", "title": "建议", "source": "助手",
         "suggestion": {"id": "sug-1", "revision": 1, "state": "suggested", "reason": "近期多条行动卡涉及前端", "created_at": "", "handled_at": "",
                        "evidence": [{"ref": "e1", "kind": "candidate", "text": "行动卡「整理季度路线图」"}], "kind": "identity",
                        "change": {"field": "roles", "value": "前端负责人"}}},
        {"type": "review", "id": "review-1", "state": "pending", "title": "派单回顾", "source": "", "review": {"count": 3}},
    ]


def _handled_items():
    done = _candidate("c9", "已完成的会议", start_at="2031-05-01T10:00")
    done["state"] = "handled"
    done["candidate"].update(state="applied", result={"kind": "entry", "id": "entry-1", "card_id": ""})
    ignored = _candidate("c10", "已忽略的事项", kind="task")
    ignored["state"] = "handled"
    ignored["candidate"].update(state="ignored", ignore_reason="重复事项")
    return [done, ignored]


def _run(run_id, state, stage, stages=None, **extra):
    row = {"run_id": run_id, "state": state, "stage": stage, "stages": stages or [], "elapsed_seconds": 42,
           "started_at": "2026-12-11T09:29:00", "finished_at": "2026-12-11T09:30:00", "last_progress_at": "2026-12-11T09:30:00",
           "outcomes": {"messages": 3, "watermark_before": None, "watermark_after": "2026-12-11T09:30:00"}}
    row.update(extra)
    return row


def _runs(active=(), recent=(), undo=None):
    watermark = {"end": "2026-12-11T09:30:00", "source": "file"}
    if undo:
        watermark["undo_run_id"] = undo
    return {"active_runs": list(active), "recent_runs": list(recent), "watermark": watermark}


class Stub:
    """Mutable stub state shared by the route handlers."""

    def __init__(self):
        self.removed: set[str] = set()
        self.inbox_status = 200
        self.analysis_finished = False
        self.parse_error = ""
        self.setup_patch = {"wechat_available": True, "wechat": True}
        self.runs = _runs(recent=[_run(RUN_A, "success", "brief")], undo=RUN_A)
        self.posts: list[tuple[str, dict]] = []
        self.gets: list[str] = []
        self.blocked: list[str] = []

    def last(self, suffix: str):
        return next(body for path, body in reversed(self.posts) if path.endswith(suffix))


def _install_routes(page, stub: Stub):
    def fulfill(route, payload, status=200):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(payload, ensure_ascii=False))

    def body_of(route):
        try:
            return json.loads(route.request.post_data or "{}")
        except ValueError:
            return {}

    def catch_all(route):  # safety net: nothing outside the stubs may reach the real backend
        stub.blocked.append(f"{route.request.method} {route.request.url}")
        route.abort()

    page.route(re.compile(r"/api/(wechat|llm)/"), catch_all)
    page.route(re.compile(r"/api/(dispatch-preferences|learning-suggestions)$"), catch_all)

    def inbox_get(route):
        stub.gets.append(route.request.url)
        if stub.inbox_status != 200:
            fulfill(route, {"error": "模拟的收件箱读取失败"}, stub.inbox_status)
            return
        query = parse_qs(urlparse(route.request.url).query)
        state = query.get("state", ["pending"])[0]
        kind = query.get("type", [""])[0]
        pool = _pending_items() if state == "pending" else _handled_items()
        items = [item for item in pool if item["id"] not in stub.removed and (not kind or item["type"] == kind)]
        counts = {name: 0 for name, _ in TYPES}
        for item in _pending_items():
            if item["id"] not in stub.removed:
                counts[item["type"]] += 1
        fulfill(route, {"types": [{"type": name, "label": label, "count": counts[name]} for name, label in TYPES], "items": items})

    page.route(re.compile(r"/api/inbox\?"), inbox_get)

    def inbox_post(route):
        body = body_of(route)
        stub.posts.append((urlparse(route.request.url).path, body))
        results = []
        for row in body.get("items", []):
            stub.removed.add(row["id"])
            results.append({"id": row["id"], "ok": True})
        fulfill(route, {"results": results})

    page.route(re.compile(r"/api/inbox/(candidates|verifications|proposals|suggestions|preferences)$"), inbox_post)

    def post_ok(payload):
        def handler(route):
            stub.posts.append((urlparse(route.request.url).path, body_of(route)))
            fulfill(route, payload)
        return handler

    # The settings page (opened by the "前往…" buttons) reads these two on load; both are harmless read-only stubs.
    page.route(re.compile(r"/api/wechat/scope$"), lambda route: fulfill(route, {"undo_available": False}))
    page.route(re.compile(r"/api/wechat/sessions$"), lambda route: fulfill(route, {"sessions": [], "counts": {}}))
    page.route(re.compile(r"/api/setup/messages$"), post_ok({"ok": True}))
    page.route(re.compile(r"/api/dispatch-preferences$"), post_ok({"created": 2, "reviewed": 5}))
    page.route(re.compile(r"/api/wechat/collect/status"), lambda route: fulfill(route, stub.runs))
    page.route(re.compile(r"/api/wechat/collect/start$"), post_ok({"job_id": "job-1", "state": "running", "elapsed_seconds": 0}))
    page.route(re.compile(r"/api/wechat/jobs/job-1$"), lambda route: fulfill(route, (
        {"job_id": "job-1", "state": "running", "elapsed_seconds": 1} if stub.runs["active_runs"] else
        {"job_id": "job-1", "state": "finished", "elapsed_seconds": 5, "result": {"total_messages": 3, "watermark_advanced": False}})))
    page.route(re.compile(r"/api/wechat/collect/undo-watermark$"), post_ok({"end": None}))
    page.route(re.compile(r"/api/wechat/recent-logs$"), lambda route: fulfill(route, {"logs": [
        {"filename": "2026-12-11_0930_wechat_raw.md", "md_path": ARCHIVE_PATH, "mtime": "2026-12-11 09:31",
         "window": {"start": "2026-12-10T09:30:00", "end": "2026-12-11T09:30:00", "hours": 24}, "messages": 3, "chats_count": 2,
         "analyzed": False}]}))
    page.route(re.compile(r"/api/wechat/archive\?"), lambda route: fulfill(route, {
        "archive": {"filename": "2026-12-11_0930_wechat_raw.md", "md_path": ARCHIVE_PATH,
                    "window": {"start": "2026-12-10T09:30:00", "end": "2026-12-11T09:30:00", "hours": 24},
                    "messages": 3, "chats": [{"chat": "示例群", "count": 2}], "chats_count": 2, "attachments": False, "analyzed": False},
        "analysis": None, "model_scope": {"sessions": ["示例群", "示例私聊"], "model_label": "示例模型"}}))
    def analyze_start(route):
        stub.posts.append((urlparse(route.request.url).path, body_of(route)))
        fulfill(route, {"job_id": "job-2", "state": "finished", "elapsed_seconds": 2, "archive": ARCHIVE_PATH,
                        "result": {"ok": True, "proposals": []}} if stub.analysis_finished else
                {"job_id": "job-2", "state": "running", "elapsed_seconds": 0, "archive": ARCHIVE_PATH})

    page.route(re.compile(r"/api/wechat/analyze/start$"), analyze_start)
    page.route(re.compile(r"/api/wechat/jobs/job-2$"),
               lambda route: fulfill(route, {"job_id": "job-2", "state": "running", "elapsed_seconds": 1, "archive": ARCHIVE_PATH}))
    def parse_text(route):
        stub.posts.append((urlparse(route.request.url).path, body_of(route)))
        fulfill(route, {"ok": False, "error": stub.parse_error} if stub.parse_error else {"ok": True, "proposals": [{"summary": "示例提案"}]})

    page.route(re.compile(r"/api/llm/parse-text-proposals$"), parse_text)

    def setup_get(route):
        response = route.fetch()
        data = response.json()
        data["wechat_available"] = stub.setup_patch["wechat_available"]
        data.setdefault("settings", {})["wechat"] = stub.setup_patch["wechat"]
        route.fulfill(response=response, json=data)

    page.route(re.compile(r"/api/setup$"), setup_get)


def run_suite(shots_dir: Path | None = None):
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
            ctx.add_init_script("localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({inbox: 'next'}))")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
            page.on("console", lambda msg: errors.append(f"console: {msg.text}")
                    if msg.type == "error" and "status of 500" not in msg.text else None)
            stub = Stub()
            _install_routes(page, stub)
            if shots_dir:
                shots_dir.mkdir(parents=True, exist_ok=True)

            page.goto(f"{base}/#/inbox", wait_until="networkidle")
            root = page.locator(".ui-inbox-next")
            expect(root).to_be_visible()
            expect(page.get_by_text("智能导入")).to_have_count(0)

            # INBOX-01.01 tabs + type filters: zero-count type is hidden, queue fills the width
            expect(page.get_by_role("tab", name=re.compile("^待处理"))).to_be_visible()
            expect(page.get_by_role("tab", name="已处理")).to_be_visible()
            filters = root.get_by_role("group", name="条目类型")
            expect(filters.get_by_role("button", name=re.compile("^候选卡"))).to_be_visible()
            expect(filters.get_by_role("button", name=re.compile("^学习回顾"))).to_have_count(0)
            queue_width = root.locator(".next-inbox-queue").bounding_box()["width"]
            main_width = page.locator("main").bounding_box()["width"]
            assert queue_width >= main_width * 0.9, f"queue should fill the page width: {queue_width} of {main_width}"
            expect(page.get_by_role("button", name="导入")).to_have_attribute("aria-haspopup", "dialog")

            # INBOX-01.02 batch bar only after something is selected, sticky to the top of the list
            expect(root.get_by_role("group", name="批量处理")).to_have_count(0)
            root.get_by_role("article", name="周五组会").get_by_role("checkbox", name="周五组会").check()
            bar = root.get_by_role("group", name="批量处理")
            expect(bar).to_be_visible()
            expect(bar).to_contain_text("已选 1 项")
            assert bar.evaluate("el => getComputedStyle(el.parentElement).position") == "sticky"
            bar.get_by_role("checkbox", name="全选").check()
            expect(bar).to_contain_text("已选 2 项")
            bar.get_by_role("button", name="确认所选").click()
            expect(root.get_by_role("article", name="周五组会")).to_have_count(0)
            batch = stub.last("/candidates")
            assert batch["action"] == "confirm" and [row["id"] for row in batch["items"]] == ["c1", "c2"], batch
            expect(root.get_by_role("group", name="批量处理")).to_have_count(0)
            expect(root.get_by_role("status", name="操作回执")).to_contain_text("已确认 2 项")

            # INBOX-02.01 / 02.02 candidate card: folded source, edit area holds the original text, confirm / ignore
            stub.removed.clear()
            page.reload(wait_until="networkidle")
            meeting = root.get_by_role("article", name="周五组会")
            expect(meeting.get_by_text("来源原话：周五上午开组会")).to_be_hidden()
            meeting.get_by_text("来源消息").click()
            expect(meeting.get_by_text("来源原话：周五上午开组会")).to_be_visible()
            expect(meeting).to_contain_text("微信")
            expect(meeting).not_to_contain_text("wechat")
            expect(meeting.get_by_label("原文")).to_have_count(0)
            meeting.get_by_role("button", name="编辑").click()
            expect(meeting.get_by_label("原文")).to_have_value("周五上午十点开组会")
            meeting.get_by_label("标题").fill("周五组会（改）")
            meeting.get_by_role("button", name="确认：建为日程").click()
            confirm = stub.last("/candidates")
            assert confirm["items"][0]["landing"]["action"] == "entry", confirm
            assert confirm["items"][0]["landing"]["fields"] == {"title": "周五组会（改）"}, confirm
            stub.removed.clear()
            page.reload(wait_until="networkidle")
            task = root.get_by_role("article", name="整理申报材料")
            task.get_by_label("忽略原因（可选）").fill("重复事项")
            task.get_by_role("button", name="忽略", exact=True).click()
            ignore = stub.last("/candidates")
            assert ignore["action"] == "ignore" and ignore["items"][0]["reason"] == "重复事项", ignore
            stub.removed.clear()

            # INBOX-03.01 verification: 待核验 badge, step text (no internal ids), return with reason, confirm
            page.reload(wait_until="networkidle")
            verification = root.get_by_role("article", name="助手回写")
            expect(verification.locator(".next-status-pill", has_text="待核验").first).to_be_visible()
            expect(verification).to_contain_text("实现三层精简卡片")
            expect(verification.get_by_text("disp-fixture-003")).to_be_hidden()
            verification.get_by_text("详情", exact=True).click()
            expect(verification.get_by_text("disp-fixture-003", exact=False)).to_be_visible()
            verification.get_by_role("button", name="退回", exact=True).click()
            verification.get_by_label("退回原因").fill("证据不足")
            verification.get_by_role("button", name="确认退回").click()
            returned = stub.last("/verifications")
            assert returned["action"] == "return" and returned["items"][0]["reason"] == "证据不足", returned
            stub.removed.clear()
            page.reload(wait_until="networkidle")
            root.get_by_role("article", name="助手回写").get_by_role("button", name="确认：应用到行动卡").click()
            assert stub.last("/verifications")["action"] == "confirm"
            stub.removed.clear()

            # INBOX-04.x proposal (action name, not the raw tool name), learning, preference, review
            page.reload(wait_until="networkidle")
            proposal = root.get_by_role("article", name="新建日程：路线图复盘")
            expect(proposal).not_to_contain_text("create_calendar_entry")
            proposal.get_by_role("button", name="修改", exact=True).click()
            expect(proposal.get_by_role("button", name="取消修改")).to_be_visible()
            proposal.get_by_role("button", name="取消修改").click()
            expect(proposal.get_by_role("button", name="修改", exact=True)).to_be_visible()
            proposal.get_by_role("button", name="应用", exact=True).click()
            assert stub.last("/proposals")["action"] == "apply"
            stub.removed.clear()
            page.reload(wait_until="networkidle")
            learning = root.get_by_role("region", name=re.compile("^学习建议"))
            learning.get_by_role("button", name="修改").click()
            learning.get_by_label("内容").fill("产品负责人")
            learning.get_by_role("button", name="收起").click()  # collapsed after editing: the edited value must still be submitted
            learning.get_by_role("button", name=re.compile("^采用")).click()
            accepted = stub.last("/suggestions")
            assert accepted["action"] == "accept" and accepted["items"][0]["change"]["value"] == "产品负责人", accepted
            preference = root.get_by_role("region", name=re.compile("^派单偏好建议"))
            preference.get_by_role("button", name="修改").click()
            preference.get_by_label("偏好内容").fill("先给方案，再动手")
            preference.get_by_role("button", name="收起").click()
            preference.get_by_role("button", name=re.compile("^采用")).click()
            adopted = stub.last("/preferences")
            assert adopted["action"] == "accept" and adopted["items"][0]["content"] == "先给方案，再动手", adopted
            stub.removed.clear()
            page.reload(wait_until="networkidle")
            root.get_by_role("region", name=re.compile("^派单偏好建议")).get_by_role("button", name="不要").click()
            assert stub.last("/preferences")["action"] == "dismiss"
            root.get_by_role("region", name="派单回顾").get_by_role("button", name="开始回顾").click()
            expect(root.get_by_role("status", name="操作回执")).to_contain_text("给出 2 条派单偏好建议")
            stub.removed.clear()

            # INBOX-05.01 / 01.03 new sessions: single decision and the sticky batch bar for sessions
            page.reload(wait_until="networkidle")
            root.get_by_role("article", name="示例新会话").get_by_role("checkbox", name="示例新会话").check()
            scope_bar = root.get_by_role("group", name="批量确认新会话")
            expect(scope_bar).to_contain_text("已选 1 个会话")
            scope_bar.get_by_role("button", name="采集并分析").click()
            decided = stub.last("/api/setup/messages")["scope_decision"]
            assert decided in ([{"id": "scope-1", "action": "collect"}], {"id": "scope-1", "action": "collect"}), decided
            stub.removed.clear()

            # Type filter reaches the API; handled tab lists records and keeps its own filters
            page.reload(wait_until="networkidle")
            root.get_by_role("group", name="条目类型").get_by_role("button", name=re.compile("^候选卡")).click()
            expect(root.locator("article")).to_have_count(2)
            assert any("type=candidate" in url for url in stub.gets), stub.gets
            page.get_by_role("tab", name="已处理").click()
            expect(root.get_by_role("article", name="已完成的会议")).to_contain_text("已建为日程")
            expect(root.get_by_role("article", name="已忽略的事项")).to_contain_text("已忽略")
            expect(root.get_by_role("article", name="已忽略的事项").get_by_role("button", name="恢复待处理")).to_be_visible()
            expect(root.get_by_role("article", name="已完成的会议").get_by_role("button", name="查看结果")).to_be_visible()
            expect(root.get_by_role("group", name="条目类型").get_by_role("button", name=re.compile("^待核验"))).to_have_count(0)
            page.get_by_role("tab", name=re.compile("^待处理")).click()

            # Load failure keeps the filters and offers a retry
            stub.inbox_status = 500
            page.get_by_role("tab", name="已处理").click()
            alert = root.get_by_role("alert")
            expect(alert).to_be_visible()
            expect(root.get_by_role("group", name="条目类型")).to_be_visible()
            stub.inbox_status = 200
            alert.get_by_role("button", name="重试").click()
            expect(root.get_by_role("article", name="已完成的会议")).to_be_visible()
            page.get_by_role("tab", name=re.compile("^待处理")).click()
            expect(root.get_by_role("article", name="周五组会")).to_be_visible()

            _run_axe(page, "inbox-queue-desktop")
            _assert_no_overflow(page, "inbox-queue-desktop")
            if shots_dir:
                page.screenshot(path=str(shots_dir / "queue-desktop.png"), full_page=True)

            # ---- import drawer, INBOX-06.01 ----
            page.get_by_role("button", name="导入").click()
            drawer = page.get_by_role("dialog", name="导入")
            expect(drawer).to_be_visible()
            expect(drawer.get_by_role("tab", name="文本提案")).to_have_attribute("aria-selected", "true")
            expect(drawer.get_by_role("tab", name="微信采集")).to_be_visible()
            parse = drawer.get_by_role("button", name="解析提案")
            expect(parse).to_be_disabled()
            expect(drawer.get_by_text("请先粘贴文本")).to_be_visible()
            drawer.get_by_label("待解析文本").fill("周五开会，请提前准备材料")
            expect(parse).to_be_enabled()
            _run_axe(page, "inbox-drawer-text")
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-text-desktop.png"))
            stub.parse_error = "wechat log not found or restricted"
            drawer.get_by_role("button", name="解析提案").click()
            expect(drawer.get_by_text("该归档位于受保护子树，工作台无法分析。")).to_be_visible()
            expect(drawer).not_to_contain_text("wechat log")
            stub.parse_error = ""
            page.keyboard.press("Escape")
            expect(drawer).to_be_hidden()
            page.get_by_role("button", name="导入").click()
            expect(drawer.get_by_label("待解析文本")).to_have_value("周五开会，请提前准备材料")
            drawer.get_by_role("button", name="解析提案").click()
            expect(drawer).to_be_hidden()
            assert stub.last("/parse-text-proposals") == {"text": "周五开会，请提前准备材料"}

            # WeChat tab: idle, one status line, secondary options folded, no internal terms
            page.get_by_role("button", name="导入").click()
            drawer.get_by_role("tab", name="微信采集").click()
            expect(drawer.get_by_label("采集状态")).to_contain_text("上次采集 2026-12-11 09:30 · 成功 · 耗时 42 秒")
            expect(drawer.get_by_role("link", name="设置里的模型")).to_have_attribute("href", "#/settings/models")
            collect = drawer.get_by_role("button", name="采集新消息")
            expect(collect).to_be_enabled()
            for term in ("水位线", "绑定附件", "未开始", "撤销最近一次推进", "本次采集保留"):
                expect(drawer).not_to_contain_text(term)
            keep = drawer.get_by_role("checkbox", name="这次采集后不前移进度")
            expect(keep).to_be_hidden()
            drawer.get_by_text("更多选项").click()
            expect(keep).to_be_visible()
            keep.check()

            # INBOX-07.02 undo with a second confirmation
            drawer.get_by_role("button", name="撤销上次采集进度").click()
            expect(drawer.get_by_text("撤销后采集进度回到")).to_be_visible()
            drawer.get_by_role("button", name="取消", exact=True).click()
            expect(drawer.get_by_text("撤销后采集进度回到")).to_have_count(0)
            assert not any(path.endswith("undo-watermark") for path, _ in stub.posts)
            drawer.get_by_role("button", name="撤销上次采集进度").click()
            drawer.get_by_role("button", name="确认撤销").click()
            expect(drawer.get_by_text("已撤销上次采集进度")).to_be_visible()
            assert stub.last("undo-watermark") == {"end": "2026-12-11T09:30:00", "run_id": RUN_A}

            # Recent runs list only the essentials; the run id sits under 详情
            runs_section = drawer.get_by_label("近期采集轮次")
            expect(runs_section).to_contain_text("2026-12-11 09:30 · 成功 · 3 条消息")
            expect(runs_section.get_by_text("run-aaaa", exact=False)).to_be_hidden()

            # INBOX-07.03 start collection (stub only): no_advance follows the option; running shows only overall progress
            stub.runs = _runs(active=[_run("run-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "running", "history",
                                           [{"stage": "prepare", "state": "success"}, {"stage": "discover", "state": "success"},
                                            {"stage": "history", "state": "running"}],
                                           last_progress_at="2026-12-11T09:31:00", finished_at=None)])
            collect.click()
            assert stub.last("collect/start") == {"mode": "since_last", "no_advance": True}
            expect(drawer.get_by_role("progressbar")).to_have_count(1)
            expect(drawer.get_by_text("当前阶段：读取历史消息")).to_be_visible()
            for term in ("发现会话", "写入归档", "隔离归档", "绑定附件", "未开始"):
                expect(drawer).not_to_contain_text(term)
            expect(drawer.get_by_role("button", name="采集中…")).to_be_disabled()
            expect(drawer.get_by_text("正在采集，请等待完成")).to_be_visible()
            expect(drawer).not_to_contain_text("AM")
            _run_axe(page, "inbox-drawer-wechat-running")
            _assert_no_overflow(page, "inbox-drawer-wechat-running")
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-wechat-running-desktop.png"))

            # stalled: hint and diagnostics pointer, no cancel button
            stalled = _run("run-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "stalled", "history", last_progress_at="2026-12-11T09:00:00", finished_at=None)
            stub.runs = _runs(active=[stalled])
            expect(drawer.get_by_text("没有进展")).to_be_visible(timeout=6000)
            expect(drawer.get_by_text("设置 → 诊断", exact=False)).to_be_visible()
            expect(drawer.get_by_role("button", name=re.compile("取消采集"))).to_have_count(0)

            # failed: failing stage and reason
            failed = _run("run-cccccccccccccccccccccccccccccccc", "failed", "history",
                          [{"stage": "discover", "state": "success"},
                           {"stage": "history", "state": "failed", "error_detail": "读取示例群历史消息超时"}],
                          error="读取示例群历史消息超时", outcomes=None)
            page.keyboard.press("Escape")  # close the drawer while the job is still tracked
            expect(drawer).to_be_hidden()
            gets_before = len(stub.gets)
            stub.runs = _runs(recent=[failed])
            expect(root.get_by_role("status", name="操作回执")).to_contain_text("已归档 3 条消息", timeout=8000)
            assert len(stub.gets) > gets_before, "finishing a collection must reload the queue"
            page.get_by_role("button", name="导入").click()
            expect(drawer.get_by_label("上次采集失败")).to_contain_text("在「读取历史消息」阶段失败：读取示例群历史消息超时", timeout=6000)
            expect(drawer.get_by_text("已归档 3 条消息，采集进度没有前移")).to_be_visible()
            drawer.get_by_role("tab", name="文本提案").click()
            expect(drawer.get_by_text("已归档 3 条消息，采集进度没有前移")).to_have_count(0)
            drawer.get_by_role("tab", name="微信采集").click()
            expect(drawer.get_by_role("progressbar")).to_have_count(0)
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-wechat-failed-desktop.png"))

            # tool missing: button disabled with a reason, link to settings
            stub.setup_patch = {"wechat_available": False, "wechat": True}
            page.reload(wait_until="networkidle")
            page.get_by_role("button", name="导入").click()
            drawer.get_by_role("tab", name="微信采集").click()
            expect(drawer.get_by_role("button", name="采集新消息")).to_be_disabled()
            expect(drawer.get_by_text("未检测到采集工具，请先到设置里检测")).to_be_visible()
            prerequisite = drawer.get_by_label("微信采集前置条件")
            expect(prerequisite).to_contain_text("本机未检测到采集工具")
            prerequisite.get_by_role("button", name="前往检测采集工具").click()
            expect(page).to_have_url(re.compile("#/settings/messages"))
            stub.setup_patch = {"wechat_available": True, "wechat": True}
            stub.runs = _runs(recent=[_run("run-dddddddddddddddddddddddddddddddd", "success", "brief")])

            # INBOX-07.04 / 07.05 archives: file name only, path under 详情, preview → confirm analysis (stub)
            page.goto(f"{base}/#/inbox", wait_until="networkidle")
            page.get_by_role("button", name="导入").click()
            drawer.get_by_role("tab", name="微信采集").click()
            drawer.get_by_role("button", name="查看近期归档").click()
            log = drawer.locator(".next-inbox-log")
            expect(log).to_contain_text("2026-12-11_0930_wechat_raw.md")
            log.get_by_role("button", name="查看分析结果").click()
            expect(log.get_by_text("C:/fixture/wechat", exact=False)).to_be_hidden()
            log.get_by_text("详情", exact=True).click()
            expect(log.get_by_text("C:/fixture/wechat", exact=False)).to_be_visible()
            log.get_by_role("button", name="分析", exact=True).click()
            preview = drawer.get_by_label("确认发送范围")
            expect(preview).to_contain_text("示例群")
            preview.get_by_role("button", name="取消").click()
            expect(preview).to_have_count(0)
            log.get_by_role("button", name="分析", exact=True).click()
            drawer.get_by_label("确认发送范围").get_by_role("button", name="确认分析").click()
            assert stub.last("analyze/start") == {"md_path": ARCHIVE_PATH}
            expect(drawer.get_by_role("button", name="取消分析")).to_be_visible()
            _run_axe(page, "inbox-drawer-wechat-archive")

            # An analysis that is already finished when it starts must not stay in sessionStorage (it would be resumed forever)
            page.evaluate("() => sessionStorage.clear()")
            page.reload(wait_until="networkidle")
            stub.analysis_finished = True
            page.get_by_role("button", name="导入").click()
            drawer.get_by_role("tab", name="微信采集").click()
            drawer.get_by_role("button", name="查看近期归档").click()
            drawer.locator(".next-inbox-log").get_by_role("button", name="分析", exact=True).click()
            drawer.get_by_label("确认发送范围").get_by_role("button", name="确认分析").click()
            expect(drawer.get_by_text("分析完成，没有发现可纳管的提案。")).to_be_visible()
            assert page.evaluate("() => sessionStorage.getItem('workbench-wechat-analysis')") is None
            stub.analysis_finished = False

            # Mobile: queue and drawer fill the width without horizontal scroll
            page.keyboard.press("Escape")
            page.evaluate("() => sessionStorage.clear()")
            stub.runs = _runs(recent=[_run(RUN_A, "success", "brief")], undo=RUN_A)
            page.set_viewport_size({"width": 390, "height": 844})
            page.reload(wait_until="networkidle")
            expect(root.get_by_role("article", name="周五组会")).to_be_visible()
            _assert_no_overflow(page, "inbox-queue-mobile")
            _run_axe(page, "inbox-queue-mobile")
            if shots_dir:
                page.screenshot(path=str(shots_dir / "queue-mobile.png"), full_page=True)
            page.get_by_role("button", name="导入").click()
            expect(drawer).to_be_visible()
            box = drawer.bounding_box()
            assert box and abs(box["width"] - 390) <= 1, f"mobile drawer should be full width: {box}"
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-text-mobile.png"))
            drawer.get_by_role("tab", name="微信采集").click()
            _assert_no_overflow(page, "inbox-drawer-mobile")
            stub.runs = _runs(active=[_run("run-eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "running", "archive",
                                           last_progress_at="2026-12-11T09:31:00", finished_at=None)])
            expect(drawer.get_by_role("progressbar")).to_have_count(1, timeout=6000)
            _assert_no_overflow(page, "inbox-drawer-mobile-running")
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-wechat-running-mobile.png"))
            stub.runs = _runs(recent=[failed])
            expect(drawer.get_by_label("上次采集失败")).to_be_visible(timeout=6000)
            if shots_dir:
                page.screenshot(path=str(shots_dir / "drawer-wechat-failed-mobile.png"))

            assert not stub.blocked, f"unexpected calls reached the catch-all stub: {stub.blocked}"
            assert not errors, errors
        finally:
            browser.close()


class NextInboxBrowserTest(unittest.TestCase):
    def test_next_inbox_contract(self):
        run_suite()


if __name__ == "__main__":
    run_suite(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
