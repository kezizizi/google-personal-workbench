#!/usr/bin/env python3
"""Browser acceptance tests for issue #120 (NextCardPage, leave guard, right-rail memory, fullscreen, pin limit, axe-core)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402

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
                {"id": "work", "name": "工作", "icon": "briefcase", "color": "sky"},
            ],
            "projects": [
                {
                    "id": "CARD-NC-1",
                    "name": "整理季度产品路线图",
                    "category": "workbench",
                    "status": "in_progress",
                    "goal": "输出一页清晰的路线图与风险清单，并完成内部对齐。",
                    "background": "需要汇总各模块优先级与里程碑。",
                    "completion_criteria": "里程碑完整且阻塞项标明负责人。",
                    "completed": ["已完成初稿大纲整理"],
                    "workspace_dir": str(data_dir),
                    "action_graph": {
                        "version": 1,
                        "nodes": [
                            {"id": "n1", "text": "收集各子模块需求与排期", "owner": "human", "status": "done", "blocker": "", "x": 28, "y": 28, "w": 210},
                            {"id": "n2", "text": "编写路线图对比表与风险说明", "owner": "agent", "agents": ["Codex CLI"], "status": "in_progress", "blocker": "", "x": 270, "y": 28, "w": 210},
                        ],
                        "edges": [{"id": "e1", "from": "n1", "to": "n2", "style": "arrow", "label": ""}],
                    },
                },
                {"id": "CARD-PIN-1", "name": "置顶卡一", "category": "work", "status": "in_progress", "action_graph": {"version": 1, "nodes": [], "edges": []}},
                {"id": "CARD-PIN-2", "name": "置顶卡二", "category": "work", "status": "in_progress", "action_graph": {"version": 1, "nodes": [], "edges": []}},
                {"id": "CARD-PIN-3", "name": "置顶卡三", "category": "work", "status": "in_progress", "action_graph": {"version": 1, "nodes": [], "edges": []}},
            ],
        },
    )
    store_fixtures.default_store().close()


def _attach_error_listeners(page, console_errors: list[str], http_errors: list[str]):
    page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: console_errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("response", lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 else None)


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            http_errors: list[str] = []
            _attach_error_listeners(page, console_errors, http_errors)

            # 1. Enable shell=next and card=next, seed 3 pinned cards
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            page.evaluate("""() => {
                localStorage.setItem("workbench.view.pins", JSON.stringify(["CARD-PIN-1", "CARD-PIN-2", "CARD-PIN-3"]));
            }""")
            for group_name in ("导航框架界面版本", "行动卡界面版本"):
                group = page.get_by_role("radiogroup", name=group_name)
                group.get_by_role("radio", name="新版").click()
                expect(group.get_by_role("radio", name="新版")).to_have_attribute("aria-checked", "true")

            # 2. Open CARD-NC-1 at 1440x900
            page.goto(f"{base}/#/card/CARD-NC-1", wait_until="networkidle")
            card_root = page.locator(".ui-card-next").first
            expect(card_root).to_be_visible()

            # #147：页面有 sr-only 的 h1，值同卡片标题；行动图与工具栏地标不同名
            expect(card_root.get_by_role("heading", level=1)).to_have_count(1)
            expect(card_root.get_by_role("heading", level=1)).to_have_text(title_input_value := card_root.get_by_role("textbox", name="行动卡标题").input_value())
            assert title_input_value
            expect(card_root.get_by_role("region", name="行动图", exact=True)).to_have_count(1)

            # Verify butter-cream canvas background on shell
            shell_bg = page.locator(".ui-shell-next").evaluate("el => getComputedStyle(el).backgroundColor")
            assert shell_bg == "rgb(250, 244, 229)", f"Expected butter-cream #faf4e5, got {shell_bg}"

            # Verify Smiley Sans on inline title
            title_input = card_root.get_by_role("textbox", name="行动卡标题")
            title_font = title_input.evaluate("el => getComputedStyle(el).fontFamily")
            assert "Smiley Sans" in title_font, f"Expected Smiley Sans on card title, got {title_font}"

            # Verify first-screen visibility of top action graph node at 1440x900
            first_node = card_root.locator("[data-step-node='n1']")
            expect(first_node).to_be_visible()
            box_1440 = first_node.bounding_box()
            assert box_1440 is not None and box_1440["y"] + box_1440["height"] <= 900, f"Top node below fold at 1440x900: {box_1440}"

            # Verify right column expanded by default at 1440
            collapse_btn = card_root.get_by_role("button", name="收起右栏")
            expect(collapse_btn).to_be_visible()
            expect(collapse_btn).to_have_attribute("aria-expanded", "true")

            # Verify axe-core on desktop
            _run_axe(page, "next-card-desktop-1440")
            _assert_no_overflow(page, "next-card-desktop-1440")

            # 3. Right column collapse memory + 1280x720 default collapsed
            page.set_viewport_size({"width": 1280, "height": 720})
            page.reload(wait_until="networkidle")
            expand_rail = card_root.get_by_role("button", name="展开右侧属性栏")
            expect(expand_rail).to_be_visible()
            expect(expand_rail).to_have_attribute("aria-expanded", "false")
            # Top node still visible above the fold at 1280x720
            box_1280 = card_root.locator("[data-step-node='n1']").bounding_box()
            assert box_1280 is not None and box_1280["y"] + box_1280["height"] <= 720, f"Top node below fold at 1280x720: {box_1280}"

            # User manually expands at 1280 -> persisted in localStorage
            expand_rail.click()
            expect(card_root.get_by_role("button", name="收起右栏")).to_be_visible()
            page.reload(wait_until="networkidle")
            expect(card_root.get_by_role("button", name="收起右栏")).to_be_visible()
            page.evaluate("() => localStorage.removeItem('pw_card_right_collapsed')")
            page.set_viewport_size({"width": 1440, "height": 900})

            # 4. Fullscreen enter and exit (button + Esc)
            fs_btn = card_root.get_by_role("button", name="全屏")
            fs_btn.click()
            expect(card_root.get_by_role("button", name="退出全屏")).to_have_attribute("aria-pressed", "true")
            page.keyboard.press("Escape")
            expect(card_root.get_by_role("button", name="全屏")).to_have_attribute("aria-pressed", "false")

            # 5. Pin limit (3 pinned) triggers Top Layer Toast without disabling switch
            pin_switch = card_root.get_by_role("switch", name="置顶焦点")
            expect(pin_switch).to_be_enabled()
            pin_switch.click()
            expect(page.locator(".next-toast:popover-open").get_by_text("最多置顶 3 张，请先取消一张")).to_be_visible()

            # 6. Tab switch (行动图 / 派单) does NOT trigger leave guard even when dirty
            title_input.fill("整理季度产品路线图 · 已修改")
            expect(card_root.get_by_text("有未保存的修改")).to_be_visible()
            card_root.get_by_role("tab", name="派单").click()
            expect(page.locator("dialog[data-feature='CARD-01.03']")).to_be_hidden()
            # Check DISPATCH-01.01 assistant picker empty state has no blank overlay
            card_root.locator("[data-feature='DISPATCH-01.01']").click()
            expect(card_root.get_by_text("暂无可用执行助手")).to_be_visible()
            card_root.get_by_role("tab", name="行动图").click()

            # 7. CARD-01.03 leave guard: stay, Esc, discard-leave, save-leave
            page.get_by_role("link", name="返回看板").click()
            leave_dialog = page.locator("dialog[data-feature='CARD-01.03']")
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="留在这里").click()
            expect(leave_dialog).to_be_hidden()
            expect(title_input).to_have_value("整理季度产品路线图 · 已修改")

            # Esc = 留在这里
            page.get_by_role("link", name="返回看板").click()
            expect(leave_dialog).to_be_visible()
            page.keyboard.press("Escape")
            expect(leave_dialog).to_be_hidden()
            expect(title_input).to_have_value("整理季度产品路线图 · 已修改")

            # 不保存，离开
            page.get_by_role("navigation", name="工作台区域").get_by_role("link", name="日历").click()
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="不保存，离开").click()
            expect(page).to_have_url(f"{base}/#/calendar")

            # Re-open card, verify title was NOT saved, edit again and click 保存并离开
            page.goto(f"{base}/#/card/CARD-NC-1", wait_until="networkidle")
            title_input = page.locator(".ui-card-next").get_by_role("textbox", name="行动卡标题")
            expect(title_input).to_have_value("整理季度产品路线图")
            title_input.fill("整理季度产品路线图 · 已保存")
            page.get_by_role("link", name="返回看板").click()
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="保存并离开").click()
            expect(page).to_have_url(f"{base}/#/")

            # Re-open card to verify title persisted
            page.goto(f"{base}/#/card/CARD-NC-1", wait_until="networkidle")
            expect(page.locator(".ui-card-next").get_by_role("textbox", name="行动卡标题")).to_have_value("整理季度产品路线图 · 已保存")

            # 7b. NativeCardDialog reopen after Esc (delete confirmation dialog)
            card_root = page.locator(".ui-card-next").first
            card_root.get_by_role("button", name="删除行动卡").click()
            del_dialog = page.locator("dialog[data-feature='CARD-07.03']")
            expect(del_dialog).to_be_visible()
            page.keyboard.press("Escape")
            expect(del_dialog).to_be_hidden()
            card_root.get_by_role("button", name="删除行动卡").click()
            expect(del_dialog).to_be_visible()
            del_dialog.get_by_role("button", name="取消").click()
            expect(del_dialog).to_be_hidden()

            # 7c. Browser Back leave guard: stay preserves history stack, second Back still prompts, discard returns to board
            page.goto(f"{base}/#/", wait_until="networkidle")
            page.goto(f"{base}/#/card/CARD-NC-1", wait_until="networkidle")
            title_input = page.locator(".ui-card-next").get_by_role("textbox", name="行动卡标题")
            title_input.fill("后退测试未保存修改")
            page.go_back()
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="留在这里").click()
            expect(leave_dialog).to_be_hidden()
            expect(page).to_have_url(f"{base}/#/card/CARD-NC-1")
            page.go_back()
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="不保存，离开").click()
            expect(page).to_have_url(f"{base}/#/")

            # 7d. Card A -> Card B state isolation (key={card.id})
            page.goto(f"{base}/#/card/CARD-NC-1", wait_until="networkidle")
            page.locator(".ui-card-next").get_by_role("textbox", name="行动卡标题").fill("卡A临时未保存标题")
            page.evaluate("() => { location.hash = '#/card/CARD-PIN-1'; }")
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="不保存，离开").click()
            expect(page).to_have_url(f"{base}/#/card/CARD-PIN-1")
            card_b_title = page.locator(".ui-card-next").get_by_role("textbox", name="行动卡标题")
            expect(card_b_title).to_have_value("置顶卡一")
            expect(page.locator(".ui-card-next").get_by_text("有未保存的修改")).to_have_count(0)

            # 8. Mobile 390x844 check
            page.set_viewport_size({"width": 390, "height": 844})
            page.reload(wait_until="networkidle")
            _assert_no_overflow(page, "next-card-mobile-390")
            _run_axe(page, "next-card-mobile-390")

            assert not console_errors, f"Console/page errors: {console_errors}"
            assert not http_errors, f"HTTP >=400 errors: {http_errors}"
        finally:
            browser.close()


class NextCardBrowserTests(unittest.TestCase):
    def test_next_card_contract_and_a11y(self):
        run_suite()


if __name__ == "__main__":
    unittest.main()
