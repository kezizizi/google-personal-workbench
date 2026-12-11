#!/usr/bin/env python3
"""Browser acceptance tests for the shared next-ui components (UX-02, issue #134).

Runs against the component catalog page (#/__next-ui): dialog re-open and focus return, menu keyboard,
disabled reasons, time picker typing / 15-minute stepping / offsets, toast, tabs, switch, axe.
"""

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


def _seed(_data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"


def _run_axe(page, label: str):
    assert AXE_PATH.is_file(), f"axe-core not found at {AXE_PATH}"
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("""async () => window.axe.run(document, {
        runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }
    })""")
    violations = results.get("violations", [])
    assert not violations, f"{label} axe violations: {[(v['id'], [n['target'] for n in v['nodes']]) for v in violations]}"


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.goto(f"http://127.0.0.1:{port}/#/__next-ui", wait_until="networkidle")
            expect(page.get_by_role("main", name="新版组件目录")).to_be_visible()

            # Dialog: open, Esc, re-open, close button, focus goes back to the opener each time.
            opener = page.get_by_role("button", name="打开弹窗")
            for how in ("Escape", "button", "Escape"):
                opener.focus()
                opener.click()
                dialog = page.get_by_role("dialog", name="示例弹窗")
                expect(dialog).to_be_visible()
                if how == "Escape":
                    page.keyboard.press("Escape")
                else:
                    dialog.get_by_role("button", name="关闭", exact=True).click()
                expect(dialog).to_be_hidden()
                assert page.evaluate("() => document.activeElement?.textContent") == "打开弹窗", "focus not returned to opener"

            # Menu: keyboard open/navigation/Esc, disabled item shows its reason inside the item.
            trigger = page.get_by_role("button", name="更多操作")
            trigger.focus()
            page.keyboard.press("ArrowDown")
            menu = page.get_by_role("menu")
            expect(menu).to_be_visible()
            items = menu.get_by_role("menuitem")
            expect(items.first).to_be_disabled()
            expect(items.first).to_contain_text("已在最前")
            expect(items.nth(1)).to_be_focused()  # first enabled item
            page.keyboard.press("End")
            expect(items.nth(2)).to_be_focused()
            page.keyboard.press("ArrowDown")
            expect(items.nth(1)).to_be_focused()  # wraps past the disabled one
            page.keyboard.press("Home")
            expect(items.nth(1)).to_be_focused()
            page.keyboard.press("Escape")
            expect(menu).to_be_hidden()
            expect(trigger).to_be_focused()
            trigger.focus()
            page.keyboard.press("ArrowUp")
            expect(items.nth(2)).to_be_focused()
            items.nth(2).press("Enter")
            expect(menu).to_be_hidden()
            expect(page.get_by_text("已置顶", exact=True).first).to_be_visible()

            # Disabled reasons: hover/focus tooltip + aria-describedby, and the persistent text variant.
            save = page.get_by_role("button", name="保存")
            reason_id = save.get_attribute("aria-describedby")
            assert reason_id, "disabled button has no aria-describedby"
            tip = page.locator(f"#{reason_id}")
            expect(tip).to_have_text("请先填写名称")
            expect(tip).to_be_hidden()
            page.locator(".next-reason").first.focus()
            expect(tip).to_be_visible()
            page.keyboard.press("Escape")
            expect(tip).to_be_hidden()
            export = page.get_by_role("button", name="导出")
            expect(export).to_have_attribute("aria-describedby", "catalog-reason")
            expect(page.locator("#catalog-reason")).to_be_visible()

            # Time picker: typing is normalised, arrows step by 15 minutes, list and offsets work.
            start = page.get_by_role("combobox", name="开始时间")
            value = page.get_by_test_id("time-value")
            expect(start).to_have_value("09:00")
            start.fill("930")
            start.press("Enter")
            expect(start).to_have_value("09:30")
            expect(value).to_contain_text("09:30")
            start.press("ArrowUp")
            expect(start).to_have_value("09:45")
            start.press("ArrowDown")
            start.press("ArrowDown")
            expect(start).to_have_value("09:15")
            start.fill("9:7")
            start.press("ArrowUp")  # off-grid values snap to the next slot
            expect(start).to_have_value("09:15")
            start.fill("25:99")
            start.press("Enter")
            expect(start).to_have_attribute("aria-invalid", "true")
            expect(page.get_by_role("alert")).to_contain_text("HH:MM")
            expect(value).to_contain_text("09:15")  # invalid input never commits
            start.fill("14")
            start.blur()
            expect(start).to_have_value("14:00")
            expect(start).not_to_have_attribute("aria-invalid", "true")
            offsets = page.get_by_role("group", name="开始时间偏移")
            offsets.get_by_role("button", name="+30 分钟").click()
            expect(start).to_have_value("14:30")
            offsets.get_by_role("button", name="+1 小时").click()
            expect(start).to_have_value("15:30")
            offsets.get_by_role("button", name="+2 小时").click()
            expect(start).to_have_value("17:30")
            page.get_by_role("button", name="开始时间：选择 15 分钟档位").click()
            listbox = page.get_by_role("listbox", name="开始时间档位")
            expect(listbox).to_be_visible()
            expect(listbox.get_by_role("option")).to_have_count(96)
            expect(page.get_by_role("button", name="开始时间：选择 15 分钟档位")).to_have_attribute("aria-expanded", "true")
            expect(start).to_have_attribute("aria-expanded", "true")
            changes_before = int(page.get_by_test_id("time-changes").inner_text().split("：")[1])
            start.fill("10:10")  # draft is dirty when the list option is clicked
            page.keyboard.press("Tab")  # (blur is ignored while the list is open)
            listbox.get_by_role("option", name="08:45").click()
            expect(start).to_have_value("08:45")
            expect(listbox).to_be_hidden()
            expect(start).to_have_attribute("aria-expanded", "false")
            changes_after = int(page.get_by_test_id("time-changes").inner_text().split("：")[1])
            assert changes_after == changes_before + 1, f"onChange fired {changes_after - changes_before} times for one pick"
            # Arrow keys move between list options; Esc closes and returns to the input.
            page.get_by_role("button", name="开始时间：选择 15 分钟档位").click()
            expect(listbox.get_by_role("option", name="08:45")).to_be_focused()  # opens on the selected slot
            page.keyboard.press("ArrowDown")
            expect(listbox.get_by_role("option", name="09:00")).to_be_focused()
            page.keyboard.press("Escape")
            expect(listbox).to_be_hidden()
            expect(start).to_be_focused()
            expect(start).to_have_value("08:45")
            # Empty second picker: offsets disabled with a reason.
            end_offsets = page.get_by_role("group", name="结束时间偏移")
            expect(end_offsets.get_by_role("button", name="+1 小时")).to_be_disabled()
            end = page.get_by_role("combobox", name="结束时间")
            end.fill("18:05")
            end.press("Enter")
            end_offsets.get_by_role("button", name="+1 小时").click()
            expect(end).to_have_value("19:05")

            # Toast (top layer) and danger tone.
            page.get_by_role("button", name="弹出错误提示").click()
            expect(page.locator(".next-toast.is-danger")).to_be_visible()

            # Tabs: arrow keys move selection; switch toggles aria-checked; segmented control.
            tabs = page.get_by_role("tablist", name="示例页签")
            first, second = tabs.get_by_role("tab", name="行动图"), tabs.get_by_role("tab", name="派单")
            first.focus()
            page.keyboard.press("ArrowRight")
            expect(page.get_by_role("tab", name="派单")).to_have_attribute("aria-selected", "true")
            expect(page.get_by_role("tab", name="派单")).to_be_focused()  # tab bar is re-mounted; focus must follow
            page.keyboard.press("ArrowLeft")
            expect(page.get_by_role("tab", name="行动图")).to_be_focused()
            switch = page.get_by_role("switch", name="示例开关")
            switch.click()
            expect(switch).to_have_attribute("aria-checked", "true")
            seg = page.get_by_role("radiogroup", name="运行方式")
            seg.get_by_role("radio", name="交给 Orca").click()
            expect(seg.get_by_role("radio", name="交给 Orca")).to_have_attribute("aria-checked", "true")

            # Disclosure shows its count.
            summary = page.locator("summary", has_text="进展记录")
            expect(summary).to_contain_text("（2 条）")

            # Programmatic close (parent sets open=false) must not call onClose again: the catalog dialog
            # button closes through state, and reopening still works.
            opener.click()
            page.get_by_role("dialog", name="示例弹窗").get_by_role("button", name="确定").click()
            expect(page.get_by_role("dialog", name="示例弹窗")).to_be_hidden()
            opener.click()
            expect(page.get_by_role("dialog", name="示例弹窗")).to_be_visible()
            page.keyboard.press("Escape")

            # Drawer: opens as a modal dialog, keeps its content mounted while closed, Esc closes and returns focus.
            drawer_opener = page.get_by_role("button", name="打开抽屉")
            drawer_opener.focus()
            drawer_opener.click()
            drawer = page.get_by_role("dialog", name="示例抽屉")
            expect(drawer).to_be_visible()
            drawer.get_by_label("抽屉里的输入").fill("保留的文字")
            page.keyboard.press("Escape")
            expect(drawer).to_be_hidden()
            assert page.evaluate("() => document.activeElement?.textContent") == "打开抽屉", "focus not returned to drawer opener"
            drawer_opener.click()
            expect(drawer.get_by_label("抽屉里的输入")).to_have_value("保留的文字")
            drawer.get_by_role("button", name="关闭", exact=True).click()
            expect(drawer).to_be_hidden()

            # Notice and progress.
            expect(page.locator(".next-notice.is-attention")).to_have_attribute("role", "status")
            expect(page.get_by_role("progressbar", name="示例进度")).to_have_count(1)

            # Checkbox and general popover (#137): label is the accessible name, popover closes on Esc and returns focus.
            check = page.get_by_role("checkbox", name="示例勾选")
            expect(check).to_be_checked()
            check.click()
            expect(check).not_to_be_checked()
            expect(page.get_by_role("checkbox", name="禁用勾选")).to_be_disabled()
            trigger = page.get_by_role("button", name="示例浮层")
            trigger.click()
            panel = page.get_by_role("group", name="示例浮层内容")
            expect(panel).to_be_visible()
            panel.get_by_role("checkbox", name="浮层内勾选").click()
            expect(check).to_be_checked()
            page.keyboard.press("Escape")
            expect(panel).to_be_hidden()
            expect(trigger).to_be_focused()
            trigger.click()
            panel.get_by_role("button", name="收起").click()
            expect(panel).to_be_hidden()

            page.wait_for_timeout(3600)  # let the toast expire before axe
            _run_axe(page, "next-ui catalog")
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 0, f"horizontal overflow {overflow}px"
            page.set_viewport_size({"width": 390, "height": 844})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 0, f"mobile horizontal overflow {overflow}px"
            assert not errors, errors
        finally:
            browser.close()


class NextUiBrowserTest(unittest.TestCase):
    def test_next_ui_components(self):
        run_suite()


if __name__ == "__main__":
    run_suite()
