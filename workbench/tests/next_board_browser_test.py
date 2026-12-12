#!/usr/bin/env python3
"""Browser acceptance tests for issue #109 (NextBoardPage, native dialogs, top-layer toast, axe-core)."""

from __future__ import annotations

import re
import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_context, versions_context  # noqa: E402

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
    from store import Actor, Store
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    store_fixtures.seed(
        projects={
            "categories": [
                {"id": "workbench", "name": "工作台", "icon": "layers", "color": "teal"},
                {"id": "work", "name": "工作", "icon": "briefcase", "color": "sky"},
            ],
            "projects": [
                {
                    "id": "CARD-NB-1",
                    "name": "梳理看板重构需求",
                    "category": "workbench",
                    "status": "in_progress",
                    "goal": "完成新版看板的卡片精简与无障碍修复",
                    "completed": ["不应该展示的旧进展流水"],
                    "attachments": ["/tmp/a.md"],
                    "action_graph": {
                        "version": 1,
                        "nodes": [
                            {"id": "n1", "text": "实现三层精简卡片", "owner": "agent", "agents": ["Codex CLI"], "status": "in_progress", "blocker": "", "x": 10, "y": 10, "w": 200},
                            {"id": "n2", "text": "运行双视口巡检", "owner": "human", "status": "todo", "blocker": "", "x": 240, "y": 10, "w": 200},
                        ],
                        "edges": [],
                    },
                },
                {
                    "id": "CARD-NB-2",
                    "name": "核对接口契约测试",
                    "category": "work",
                    "status": "blocked",
                    "goal": "补齐契约用例并消除违规",
                    "blockers": ["等待上游夹具"],
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-NB-3",
                    "name": "待核验卡片示例",
                    "category": "workbench",
                    "status": "needs_verification",
                    "goal": "等待人工核验产出",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-NB-4",
                    "name": "第四张推进卡",
                    "category": "work",
                    "status": "pending",
                    "goal": "用于测试置顶上限 3 张",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-NB-NOGOAL",
                    "name": "无目标测试卡",
                    "category": "work",
                    "status": "pending",
                    "goal": "",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
                {
                    "id": "CARD-NB-DONE",
                    "name": "已完成归档示例",
                    "category": "workbench",
                    "status": "done",
                    "goal": "已完成的任务目标",
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
            ],
        },
    )
    store_fixtures.default_store().close()
    store = Store(data_dir=data_dir)
    store.create_candidate({"summary": "待处理候选卡", "kind": "event", "category": "workbench", "start_at": "2031-05-09T10:00"}, Actor(source="微信"))
    store.close()


def _attach_error_listeners(page, console_errors: list[str], http_errors: list[str]):
    page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: console_errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("response", lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 else None)


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = legacy_context(browser, viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            http_errors: list[str] = []
            _attach_error_listeners(page, console_errors, http_errors)

            # 1. Enable board=next while shell=legacy (decoupling check)
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            board_group = page.get_by_role("radiogroup", name="看板界面版本")
            board_next = board_group.get_by_role("radio", name="新版")
            expect(board_next).to_be_enabled()
            board_next.click()
            expect(board_next).to_have_attribute("aria-checked", "true")

            page.goto(f"{base}/#/", wait_until="networkidle")
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            board_root = page.locator(".ui-board-next").first
            expect(board_root).to_be_visible()

            # Verify fonts and pending summary bar work even with legacy shell
            summary = board_root.get_by_role("region", name="待处理摘要")
            # #148: 数字与收件箱同源（只有 1 条候选卡；状态为「待核验」的行动卡不是收件箱条目）
            expect(summary).to_contain_text("1 件事")
            expect(summary).to_contain_text("1 条候选卡")
            expect(summary.get_by_role("link", name="1 件事")).to_have_attribute("href", "#/inbox")

            # Verify removed clutter: no completed.at(-1), no 进展 N 条, no 原件 N 份
            expect(board_root).not_to_contain_text("不应该展示的旧进展流水")
            expect(board_root).not_to_contain_text("进展 1 条")
            expect(board_root).not_to_contain_text("原件 1 份")
            expect(board_root).to_contain_text("完成新版看板的卡片精简与无障碍修复")

            # Verify Smiley Sans on card title
            title_font = board_root.locator(".next-card-title").first.evaluate("el => getComputedStyle(el).fontFamily")
            assert "Smiley Sans" in title_font, f"Expected Smiley Sans on card title, got {title_font}"

            # Verify top row only has category and status (no action buttons)
            expect(board_root.locator(".next-card-top-row button")).to_have_count(0)

            # Verify empty goal renders no .next-card-goal
            no_goal_card = board_root.locator("article.next-surface-card", has_text="无目标测试卡")
            expect(no_goal_card.locator(".next-card-goal")).to_have_count(0)

            # Verify ongoing card footer button order: 完成, 置顶, 更多操作, 打开
            first_ongoing = board_root.locator(".next-ongoing-grid article.next-surface-card").first
            ongoing_btns = first_ongoing.locator(".next-card-footer-row > button, .next-card-footer-row .next-card-footer-actions > button")
            expect(ongoing_btns.nth(0)).to_have_attribute("data-feature", "BOARD-06.01")
            expect(ongoing_btns.nth(1)).to_have_attribute("data-feature", "BOARD-05.01")
            expect(ongoing_btns.nth(2)).to_have_attribute("aria-label", "更多操作")
            expect(ongoing_btns.nth(3)).to_have_attribute("data-feature", "BOARD-06.03")

            # 2. Pin up to 3 cards, 4th triggers Top Layer Toast + aria-live
            board_root.get_by_role("button", name="置顶 梳理看板重构需求").click()
            board_root.get_by_role("button", name="置顶 核对接口契约测试").click()
            board_root.get_by_role("button", name="置顶 待核验卡片示例").click()
            expect(board_root.get_by_text("已置顶 3 / 3")).to_be_visible()

            # Focus card shows permanent single-line goal with title attribute
            focus_section = board_root.get_by_role("region", name="此刻聚焦")
            nb1_focus_card = focus_section.locator("article.next-surface-card", has_text="梳理看板重构需求")
            focus_goal = nb1_focus_card.locator(".next-card-goal")
            expect(focus_goal).to_be_visible()
            expect(focus_goal).to_have_text("完成新版看板的卡片精简与无障碍修复")
            expect(focus_goal).to_have_attribute("title", "完成新版看板的卡片精简与无障碍修复")

            # Focus card footer button order: 完成, 取消置顶, 更多操作, 打开
            first_focus_card = focus_section.locator("article.next-surface-card").first
            focus_btns = first_focus_card.locator(".next-card-footer-row .next-card-footer-actions > button")
            expect(focus_btns.nth(0)).to_have_attribute("data-feature", "BOARD-06.01")
            expect(focus_btns.nth(1)).to_have_attribute("data-feature", "BOARD-05.02")
            expect(focus_btns.nth(2)).to_have_attribute("aria-label", "更多操作")
            expect(focus_btns.nth(3)).to_have_attribute("data-feature", "BOARD-05.04")

            # 4th pin shows Top Layer Toast
            board_root.get_by_role("button", name="置顶 第四张推进卡").click()
            toast_region = board_root.get_by_role("region", name="看板操作提示")
            expect(toast_region).to_contain_text("此刻聚焦最多置顶 3 张卡片")

            # BOARD-05.03 keyboard reorder via native popover "更多" menu
            first_title_before = focus_section.locator(".next-card-title").first.inner_text()
            more_trigger = first_focus_card.get_by_role("button", name="更多操作")
            expect(more_trigger).to_have_attribute("aria-haspopup", "menu")
            more_trigger.click()
            open_menu = page.locator("[popover]:popover-open [role='menu']")
            expect(open_menu).to_be_visible()
            disabled_up = open_menu.get_by_role("menuitem", name=re.compile("^上移 已在最前 " + re.escape(first_title_before)))
            expect(disabled_up).to_be_disabled()
            expect(open_menu).to_contain_text("已在最前")
            move_down_item = open_menu.get_by_role("menuitem", name=f"下移 {first_title_before}")
            expect(move_down_item).to_be_enabled()
            expect(move_down_item).to_have_attribute("data-feature", "BOARD-05.03")

            # Keyboard Escape closes menu and restores focus to trigger
            page.keyboard.press("Escape")
            expect(open_menu).to_be_hidden()
            expect(more_trigger).to_be_focused()

            # Open with keyboard ArrowDown and activate move down
            more_trigger.press("ArrowDown")
            expect(open_menu).to_be_visible()
            expect(move_down_item).to_be_focused()
            move_down_item.click()
            expect(open_menu).to_be_hidden()
            first_title_after = focus_section.locator(".next-card-title").first.inner_text()
            assert first_title_before != first_title_after, "Menu move down should reorder focus cards"

            # Last focus card has 下移 disabled with reason
            last_focus_card = focus_section.locator("article.next-surface-card").last
            last_title = last_focus_card.locator(".next-card-title").inner_text()
            last_focus_card.get_by_role("button", name="更多操作").click()
            expect(open_menu).to_be_visible()
            expect(open_menu.get_by_role("menuitem", name=re.compile("^下移 已在最后 " + re.escape(last_title)))).to_be_disabled()
            expect(open_menu).to_contain_text("已在最后")
            page.keyboard.press("Escape")

            # BOARD-05.02 unpin
            board_root.get_by_role("button", name="取消置顶 核对接口契约测试").click()
            expect(board_root.get_by_text("已置顶 2 / 3")).to_be_visible()

            # BOARD-02.02 native <select> status filter + axe-core check
            status_select = page.get_by_role("combobox", name="行动卡状态")
            status_select.select_option("blocked")
            expect(board_root.locator(".next-card-title")).to_have_count(1)
            status_select.select_option("")
            _run_axe(page, "board-desktop-legacy-shell")
            _assert_no_overflow(page, "board-desktop-legacy-shell")

            # 3. Switch shell to next as well, verify axe-core on dialogs & mobile
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            page.get_by_role("radiogroup", name="导航框架界面版本").get_by_role("radio", name="新版").click()
            page.goto(f"{base}/#/", wait_until="networkidle")
            _run_axe(page, "board-desktop-next-shell")

            # BOARD-03.01 / BOARD-03.02 native <dialog> create card (no 日程与待办 tab)
            page.locator('[data-feature="BOARD-03.01"]').first.click()
            create_dialog = page.locator("dialog[open]")
            expect(create_dialog).to_be_visible()
            expect(create_dialog).not_to_contain_text("日程与待办")
            submit_btn = create_dialog.get_by_role("button", name="新建行动卡")
            expect(submit_btn).to_be_disabled()
            expect(create_dialog.get_by_text("填写行动卡标题后可创建")).to_be_visible()
            _run_axe(page, "create-card-dialog")
            create_dialog.get_by_role("button", name="关闭", exact=True).click()
            expect(create_dialog).to_have_count(0)

            # BOARD-04.01 / BOARD-04.02 native <dialog> manage & inline delete category
            board_root.locator('[data-feature="BOARD-04.01"]').click()
            cat_dialog = page.locator("dialog[open]")
            expect(cat_dialog).to_be_visible()
            expect(cat_dialog.locator(".next-icon-choice")).to_have_count(20)
            expect(cat_dialog.locator(".next-color-choice")).to_have_count(8)
            cat_dialog.get_by_label("分类", exact=True).select_option("work")
            cat_dialog.get_by_role("button", name="删除分类").click()
            expect(cat_dialog.get_by_test_id("category-delete-dialog")).to_be_visible()
            expect(cat_dialog.get_by_test_id("delete-category-only")).to_be_visible()
            delete_confirm = cat_dialog.get_by_role("button", name="删除分类")
            expect(delete_confirm).to_be_enabled()
            expect(delete_confirm).to_have_css("background-color", "rgb(184, 37, 50)")
            _run_axe(page, "category-delete-dialog")
            cat_dialog.get_by_role("button", name="取消").click()
            cat_dialog.get_by_role("button", name="关闭", exact=True).click()

            # BOARD-05.04 open card from focus section
            board_root.locator('[data-feature="BOARD-05.04"]').first.click()
            expect(page.get_by_role("article", name="行动卡编排")).to_be_visible()

            # Mobile viewport 390x844
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{base}/#/", wait_until="networkidle")
            expect(page.locator(".ui-board-next .next-card-action-label").first).to_be_hidden()
            _assert_no_overflow(page, "board-mobile")
            _run_axe(page, "board-mobile")

            # Mobile dialog should not overflow, clip header, or wrap footer buttons
            page.locator('[data-feature="BOARD-03.01"]').first.click()
            mobile_dialog = page.locator("dialog[open]")
            expect(mobile_dialog).to_be_visible()
            # Toast should be auto-dismissed when dialog opens
            expect(page.locator(".next-toast:popover-open")).to_have_count(0)
            box = mobile_dialog.bounding_box()
            assert box and box["y"] >= 0 and box["height"] <= 844, f"Mobile dialog clipped: {box}"
            cancel_box = mobile_dialog.get_by_role("button", name="取消").bounding_box()
            submit_box = mobile_dialog.get_by_role("button", name="新建行动卡").bounding_box()
            assert cancel_box and submit_box and abs(cancel_box["y"] - submit_box["y"]) <= 2, (
                f"Mobile dialog footer buttons wrapped: cancel={cancel_box}, submit={submit_box}"
            )
            mobile_dialog.get_by_role("button", name="关闭", exact=True).click()

            # Mobile manage category dialog: 4x2 color grid and cancel button
            page.locator('[data-feature="BOARD-04.01"]').click()
            mobile_cat = page.locator("dialog[open]")
            expect(mobile_cat.get_by_role("button", name="取消")).to_be_visible()
            color_ys = mobile_cat.locator(".next-color-choice").evaluate_all(
                "els => els.map(e => Math.round(e.getBoundingClientRect().top))"
            )
            assert len(color_ys) == 8 and len(set(color_ys)) == 2, f"Expected 4x2 color grid, got tops={color_ys}"
            mobile_cat.get_by_role("button", name="取消").click()

            assert not console_errors, f"Console errors: {console_errors}"
            assert not http_errors, f"HTTP errors: {http_errors}"
            ctx.close()
        finally:
            browser.close()


def _seed_incomplete(data_dir: Path):
    import json
    cfg = data_dir / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "onboarding.json").write_text(json.dumps({
        "complete": False,
        "step": 4,
        "tools": ["Codex CLI"],
        "time_zone": "Asia/Shanghai",
    }), encoding="utf-8")


def run_setup_wizard_schedule_redirect():
    with live_server(_seed_incomplete) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            page = versions_context(browser, "next", viewport={"width": 1440, "height": 900}).new_page()  # 测新版看板上的首次设置向导
            page.goto(f"http://127.0.0.1:{port}/#/", wait_until="networkidle")
            wizard = page.get_by_role("dialog", name="开始使用个人工作台")
            expect(wizard).to_be_visible()
            wizard.get_by_role("button", name="新建日程").click()
            expect(wizard).to_be_hidden()
            assert "#/calendar" in page.url, f"Expected redirect to #/calendar, got {page.url}"
            expect(page.get_by_role("dialog", name="新建日程")).to_be_visible()
        finally:
            browser.close()


class NextBoardBrowserTest(unittest.TestCase):
    def test_next_board_flow(self):
        run_suite()

    def test_setup_wizard_schedule_redirect(self):
        run_setup_wizard_schedule_redirect()


if __name__ == "__main__":
    run_suite()
    run_setup_wizard_schedule_redirect()
