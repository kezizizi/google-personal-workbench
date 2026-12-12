#!/usr/bin/env python3
"""Browser acceptance tests for issue #121 (NextDispatchDesk, DISPATCH-05.01..06, axe-core)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_context  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AXE_PATH = ROOT / "node_modules" / "axe-core" / "axe.min.js"


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _run_axe(page, label: str):
    assert AXE_PATH.is_file(), f"axe-core not found at {AXE_PATH}"
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("""async () => {
        return await window.axe.run(document, {
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }
        });
    }""")
    violations = results.get("violations", [])
    assert not violations, f"{label} axe violations: {[(v['id'], [n['target'] for n in v['nodes']]) for v in violations]}"


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    store_fixtures.seed(
        projects={
            "categories": [
                {"id": "workbench", "name": "工作台", "icon": "layers", "color": "teal"},
            ],
            "projects": [
                {
                    "id": "CARD-ND-ACTIVE",
                    "name": "已派单活跃卡",
                    "category": "workbench",
                    "status": "in_progress",
                    "goal": "验证派单工作台时间线",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-ND-UNTOUCHED",
                    "name": "未派单空白卡",
                    "category": "workbench",
                    "status": "pending",
                    "goal": "不应出现在左侧工作区列表",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-ND-ARCHIVED",
                    "name": "已归档派单卡",
                    "category": "workbench",
                    "status": "done",
                    "goal": "验证已归档记录打开行动卡",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
            ],
        },
    )
    store_fixtures.default_store().close()


def _attach_error_listeners(page, console_errors: list[str], http_errors: list[str]):
    page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: console_errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("response", lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 else None)


def _api_post(page, base: str, csrf: str, path: str, body: dict):
    res = page.request.post(f"{base}/{path}", headers={"X-CSRF-Token": csrf}, data=body)
    assert res.ok, f"POST {path} failed: {res.status} {res.text()}"
    return res.json()


def run_suite():
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server(_seed) as (port, data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = legacy_context(browser, viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            http_errors: list[str] = []
            _attach_error_listeners(page, console_errors, http_errors)

            # 1. Enable dispatch=next while shell=legacy (decoupling check)
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            dispatch_group = page.get_by_role("radiogroup", name="派单界面版本")
            dispatch_next = dispatch_group.get_by_role("radio", name="新版")
            expect(dispatch_next).to_be_enabled()
            dispatch_next.click()
            expect(dispatch_next).to_have_attribute("aria-checked", "true")

            # 2. Empty workspace state -> DISPATCH-05.01 "去行动卡派单"
            page.goto(f"{base}/#/dispatch", wait_until="networkidle")
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            desk_root = page.locator(".ui-dispatch-next").first
            expect(desk_root).to_be_visible()

            sidebar = desk_root.get_by_role("complementary", name="工作区列表")
            expect(sidebar).to_contain_text("暂无已派单的行动卡")
            expect(sidebar).not_to_contain_text("未派单空白卡")
            expect(sidebar).not_to_contain_text("已派单活跃卡")

            go_board_btn = desk_root.locator('[data-feature="DISPATCH-05.01"]', has_text="去看板选择行动卡")
            expect(go_board_btn).to_be_visible()
            go_board_btn.click()
            expect(page).to_have_url(f"{base}/#/")

            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE", wait_until="networkidle")
            go_dispatch_btn = desk_root.locator('[data-feature="DISPATCH-05.01"]', has_text="去行动卡派单")
            expect(go_dispatch_btn).to_be_visible()
            go_dispatch_btn.click()
            expect(page).to_have_url(f"{base}/#/card/CARD-ND-ACTIVE?dispatch")

            # 3. Seed runs via API (one active running+hold, one archived done)
            csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content") or ""
            work_dir = str(data_dir / "work-active")
            archived_work_dir = str(data_dir / "work-archived")
            held_work_dir = str(data_dir / "work-held")
            for d in (work_dir, archived_work_dir, held_work_dir):
                Path(d).mkdir(parents=True, exist_ok=True)
            active_run = _api_post(page, base, csrf, "api/runs", {
                "action": "start",
                "agent": "Claude",
                "card_id": "CARD-ND-ACTIVE",
                "workspace_dir": work_dir,
                "prompt": "请整理本周进展 [[hold]]",
            })["run"]
            archived_run = _api_post(page, base, csrf, "api/runs", {
                "action": "start",
                "agent": "Codex",
                "card_id": "CARD-ND-ARCHIVED",
                "workspace_dir": archived_work_dir,
                "prompt": "已归档测试运行",
            })["run"]

            # Wait for archived run to finish
            page.goto(f"{base}/#/dispatch/CARD-ND-ARCHIVED/{archived_run['id']}", wait_until="networkidle")
            archived_timeline = desk_root.get_by_role("region", name="Codex 运行时间线")
            expect(archived_timeline.get_by_text("已完成", exact=True)).to_be_visible()

            # Contract test: URL pointing to a run belonging to a different card must not mix header/events
            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE/{archived_run['id']}", wait_until="networkidle")
            expect(desk_root.get_by_role("heading", name="未找到对应的运行记录")).to_be_visible()
            expect(desk_root.get_by_role("region", name="Codex 运行时间线")).to_have_count(0)
            expect(desk_root.get_by_role("region", name="Claude 运行时间线")).to_have_count(0)

            # #147: a card that was never dispatched must not fall back to another card's run
            page.goto(f"{base}/#/dispatch/CARD-ND-UNTOUCHED", wait_until="networkidle")
            expect(desk_root.get_by_role("heading", name="这张卡还没有派单")).to_be_visible()
            expect(desk_root.get_by_role("region", name="Claude 运行时间线")).to_have_count(0)
            expect(desk_root.get_by_role("region", name="Codex 运行时间线")).to_have_count(0)
            expect(desk_root.get_by_role("button", name="发送")).to_have_count(0)
            go_untouched = desk_root.locator('[data-feature="DISPATCH-05.01"]', has_text="去行动卡派单")
            expect(go_untouched).to_be_visible()
            go_untouched.click()
            expect(page).to_have_url(f"{base}/#/card/CARD-ND-UNTOUCHED?dispatch")
            # #149：运行列表还没回来时不能闪错误空状态，回来后再给结论
            held_routes = []
            slow_runs = lambda route: held_routes.append(route)  # 先扣住运行列表的响应，检查完加载中的画面再放行
            page.route("**/api/runs", slow_runs)
            page.goto("about:blank")  # 只改 hash 不会重新读取运行列表，必须整页重新加载
            page.goto(f"{base}/#/dispatch/CARD-ND-UNTOUCHED")
            expect(desk_root.get_by_role("heading", name="正在读取派单记录…")).to_be_visible()
            expect(desk_root.get_by_role("heading", name="这张卡还没有派单")).to_have_count(0)
            expect(desk_root.get_by_role("heading", name="没有找到这张行动卡")).to_have_count(0)
            expect(desk_root.get_by_role("button", name="去行动卡派单")).to_have_count(0)
            for held in held_routes:
                held.continue_()
            page.unroute("**/api/runs", slow_runs)
            expect(desk_root.get_by_role("heading", name="这张卡还没有派单")).to_be_visible()
            page.goto(f"{base}/#/dispatch/CARD-ND-MISSING", wait_until="networkidle")
            expect(desk_root.get_by_role("heading", name="没有找到这张行动卡")).to_be_visible()
            expect(desk_root.get_by_role("region", name="Claude 运行时间线")).to_have_count(0)

            # Check archived view: "打开行动卡" exists and navigates to card
            page.goto(f"{base}/#/dispatch/CARD-ND-ARCHIVED/{archived_run['id']}", wait_until="networkidle")
            expect(sidebar).to_contain_text("已归档派单卡")
            open_card_btn = sidebar.locator('[data-feature="DISPATCH-05.01"]', has_text="打开行动卡").first
            expect(open_card_btn).to_be_visible()
            open_card_btn.click()
            expect(page).to_have_url(f"{base}/#/card/CARD-ND-ARCHIVED")

            # 4. Active workspace view: list filtering, terminology, details collapse, interrupt/continue, append message
            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE/{active_run['id']}", wait_until="networkidle")
            expect(sidebar).to_contain_text("已派单活跃卡")
            expect(sidebar).not_to_contain_text("未派单空白卡")
            expect(sidebar).not_to_contain_text("已归档派单卡")

            timeline = desk_root.get_by_role("region", name="Claude 运行时间线")
            expect(timeline).to_be_visible()
            expect(timeline).to_contain_text("本机运行")
            expect(timeline).not_to_contain_text("内置执行器")

            # "回行动卡派单" moved inside timeline header
            expect(timeline.locator('[data-feature="DISPATCH-05.01"]', has_text="回行动卡派单")).to_be_visible()

            # Internal IDs & workspace path hidden inside "详情" by default
            expect(timeline.get_by_text(active_run["id"])).to_be_hidden()
            details_summary = timeline.locator("details > summary", has_text="展开详情")
            expect(details_summary).to_be_visible()
            details_summary.click()
            expect(timeline.locator("details > summary", has_text="收起详情")).to_be_visible()
            expect(timeline).to_contain_text(work_dir)

            # Prompt details toggle changes label
            prompt_summary = timeline.locator("details > summary", has_text="展开提示词")
            expect(prompt_summary).to_be_visible()
            prompt_summary.click()
            expect(timeline.locator("details > summary", has_text="收起提示词")).to_be_visible()

            # Disabled send button shows reason
            send_form = timeline.locator('[data-feature="DISPATCH-05.06"]')
            send_btn = send_form.get_by_role("button", name="发送")
            expect(send_btn).to_be_disabled()
            expect(send_form).to_contain_text("输入内容后可发送")

            # Append message while running
            send_form.get_by_label("追加一句话").fill("继续补充一条消息")
            expect(send_btn).to_be_enabled()
            send_btn.click()
            expect(timeline.get_by_role("list", name="事件时间线")).to_contain_text("继续补充一条消息")
            expect(timeline.get_by_text("已完成", exact=True)).to_be_visible()

            # After done, "再来一轮" (or "继续" after interrupt) is visible; "中断" is hidden
            expect(timeline.locator('[data-feature="DISPATCH-05.04"]', has_text="中断")).to_have_count(0)
            expect(timeline.locator('[data-feature="DISPATCH-05.04"]', has_text="再来一轮")).to_be_visible()

            # Start another held run and test interrupt -> "继续"
            held_run = _api_post(page, base, csrf, "api/runs", {
                "action": "start",
                "agent": "Codex",
                "card_id": "CARD-ND-ACTIVE",
                "workspace_dir": held_work_dir,
                "prompt": "测试中断 [[slow]]",
            })["run"]
            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE/{held_run['id']}", wait_until="networkidle")
            codex_timeline = desk_root.get_by_role("region", name="Codex 运行时间线")
            interrupt_btn = codex_timeline.locator('[data-feature="DISPATCH-05.04"]', has_text="中断")
            expect(interrupt_btn).to_be_visible()
            interrupt_btn.click()
            expect(codex_timeline.locator(".next-run-pill", has_text="已中断")).to_be_visible()
            expect(codex_timeline.locator('[data-feature="DISPATCH-05.04"]', has_text="继续")).to_be_visible()

            _run_axe(page, "dispatch-desktop-legacy-shell")
            _assert_no_overflow(page, "dispatch-desktop-legacy-shell")

            # 5. Switch shell=next and verify desktop & mobile (390x844)
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            page.get_by_role("radiogroup", name="导航框架界面版本").get_by_role("radio", name="新版").click()
            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE/{active_run['id']}", wait_until="networkidle")
            expect(page.locator(".ui-shell-next")).to_be_visible()
            _run_axe(page, "dispatch-desktop-next-shell")
            _assert_no_overflow(page, "dispatch-desktop-next-shell")

            # Mobile viewport 390x844: verify bottom tabbar does not cover send button
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{base}/#/dispatch/CARD-ND-ACTIVE/{active_run['id']}", wait_until="networkidle")
            mobile_send = page.locator('[data-feature="DISPATCH-05.06"]').get_by_role("button", name="发送")
            mobile_send.scroll_into_view_if_needed()
            send_box = mobile_send.bounding_box()
            nav_box = page.locator(".next-region-nav").bounding_box()
            assert send_box and nav_box, f"Missing boxes: send={send_box}, nav={nav_box}"
            assert send_box["y"] + send_box["height"] <= nav_box["y"], (
                f"Mobile send button overlapped by bottom nav: send={send_box}, nav={nav_box}"
            )
            _run_axe(page, "dispatch-mobile-next-shell")
            _assert_no_overflow(page, "dispatch-mobile-next-shell")

            assert not console_errors, f"Console errors: {console_errors}"
            assert not http_errors, f"HTTP errors: {http_errors}"
            ctx.close()
        finally:
            browser.close()


class NextDispatchDeskBrowserTest(unittest.TestCase):
    def test_next_dispatch_desk_flow(self):
        run_suite()


if __name__ == "__main__":
    run_suite()
