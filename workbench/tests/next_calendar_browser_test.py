#!/usr/bin/env python3
"""Browser contract test for the next calendar page (#137).

Runs against a private server with synthetic data; the page switch `calendar` is turned on through localStorage.
Elements are located by data-feature marker or accessibility role, not by DOM nesting.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AXE_PATH = ROOT / "node_modules" / "axe-core" / "axe.min.js"
VERSIONS = json.dumps({"calendar": "next"})
ALL_CAL = [
    "CAL-01.01", "CAL-01.02", "CAL-02.01", "CAL-02.02", "CAL-02.03", "CAL-03.01", "CAL-03.02", "CAL-03.03",
    "CAL-04.01", "CAL-05.01", "CAL-06.01", "CAL-06.02", "CAL-06.03", "CAL-06.04", "CAL-06.05",
]


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _run_axe(page, label: str):
    assert AXE_PATH.is_file(), f"axe-core not found at {AXE_PATH}"
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("""async () => await window.axe.run(document, {
        runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] } })""")
    violations = results.get("violations", [])
    assert not violations, f"{label} axe violations: {[(v['id'], [n['target'] for n in v['nodes']]) for v in violations]}"


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _rgb(value: str):
    """Parse computed rgb()/rgba()/color(srgb ...) into 0..255 floats."""
    numbers = [float(n) for n in re.findall(r"[-\d.]+", value.split("/")[0])]
    if value.startswith("color(srgb"):
        return [n * 255 for n in numbers[:3]]
    return numbers[:3]


def _luminance(rgb):
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _markers(page) -> set[str]:
    """Every data-feature token currently in the next calendar page, the shell header and open dialogs."""
    found = page.evaluate("""() => {
        const roots = [...document.querySelectorAll('.ui-calendar-next, dialog[open], header')];
        const tokens = new Set();
        for (const root of roots) {
            if (root.dataset && root.dataset.feature) root.dataset.feature.split(/\\s+/).forEach(t => tokens.add(t));
            root.querySelectorAll('[data-feature]').forEach(el => el.dataset.feature.split(/\\s+/).forEach(t => tokens.add(t)));
        }
        return [...tokens];
    }""")
    return set(found)


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(complete=True, time_zone="Asia/Shanghai")  # fixed server zone: the test must not depend on the machine zone
    store_fixtures.seed(projects={
        "categories": [{"id": "course", "name": "课程", "icon": "layers", "color": "mist"}],
        "projects": [{"id": "CARD-CAL-1", "name": "论文初稿", "category": "course", "status": "in_progress", "goal": "写完初稿",
                      "action_graph": {"version": 1, "nodes": [], "edges": []}}],
    })
    store_fixtures.default_store().close()


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            url = f"http://127.0.0.1:{port}/"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
            ctx.add_init_script(f"if (!sessionStorage.getItem('seeded')) {{ localStorage.clear(); sessionStorage.setItem('seeded', '1'); "
                                f"localStorage.setItem('workbench.ui.pageVersions', '{VERSIONS}'); }}")
            page = ctx.new_page()
            page.clock.set_fixed_time(datetime(2031, 5, 8, 3, 15, tzinfo=timezone.utc))  # 2031-05-08 11:15 (+08)
            errors, http_errors = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            page.goto(url)
            csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

            def api(collection, body):
                response = page.request.post(f"{url}api/store/{collection}", headers={"X-CSRF-Token": csrf}, data=body)
                assert response.ok, response.text()
                return response.json()["item"]

            def create(collection, **fields):
                return api(collection, {"op": "create", "fields": fields})

            course = "course"
            card = {"id": "CARD-CAL-1"}
            create("calendar-entries", kind="event", title="小组讨论", category=course,
                   start_at="2031-05-08T02:00:00Z", end_at="2031-05-08T03:00:00Z")
            create("calendar-entries", kind="event", title="答疑", start_at="2031-05-08T10:30", end_at="2031-05-08T11:30")
            create("calendar-entries", kind="todo", title="提交作业", category=course, due_at="2031-05-08")
            create("calendar-entries", kind="todo", title="整理笔记")
            create("calendar-entries", kind="todo", title="补交报告", due_at="2031-05-02")
            repeat = create("calendar-entries", kind="todo", title="每日核对", due_at="2031-05-04",
                            recurrence={"frequency": "daily"}, card_id=card["id"])
            for date in ("2031-05-04", "2031-05-08"):  # 5/5–5/7 stay open: the nearest open occurrence is 5/7
                repeat = api("calendar-entries", {"op": "update", "id": repeat["id"], "expected_revision": repeat["revision"],
                                                  "fields": {"occurrence_completion": {"date": date, "done": True}}})

            seen: set[str] = set()
            root = page.locator(".ui-calendar-next")

            # 1. next page is used; the legacy category list in the left column is gone
            page.goto(url + "#/calendar", wait_until="networkidle")
            expect(root).to_be_visible()
            expect(page.get_by_role("group", name="显示的分类")).to_have_count(0)  # collapsed by default, not in the left column
            expect(page.get_by_role("button", name="分类").first).to_be_visible()
            grid = page.get_by_role("region", name="每周日程网格")
            expect(grid.locator("time")).to_have_count(7)
            expect(grid.get_by_role("img", name="当前时间 11:15")).to_be_in_viewport()
            seen |= _markers(page)

            # 2. view switch + remembered view
            views = page.get_by_role("radiogroup", name="日历视图")
            views.get_by_role("radio", name="日视图").click()
            expect(page.get_by_role("region", name="每日日程网格")).to_be_visible()
            views.get_by_role("radio", name="月视图").click()
            month = page.get_by_role("region", name="每月日程网格")
            expect(month).to_be_visible()
            seen |= _markers(page)
            month.get_by_role("button", name="查看5月8日").click()
            expect(page.get_by_role("region", name="每日日程网格")).to_be_visible()
            views.get_by_role("radio", name="月视图").click()
            page.reload()
            expect(page.get_by_role("radiogroup", name="日历视图").get_by_role("radio", name="月视图")).to_have_attribute("aria-checked", "true")
            page.get_by_role("radiogroup", name="日历视图").get_by_role("radio", name="周视图").click()
            grid = page.get_by_role("region", name="每周日程网格")
            expect(grid).to_be_visible()

            # 3. category colors: events get a tinted background and a colored left bar; todos are pills
            discussion = grid.get_by_role("button", name="小组讨论")
            expect(discussion).to_be_visible()
            bg = discussion.evaluate("el => getComputedStyle(el).backgroundColor")
            assert _rgb(bg) not in ([255, 255, 255], [255, 251, 242]), f"event background should be tinted, got {bg}"
            bar = discussion.evaluate("el => getComputedStyle(el).borderLeftColor")
            assert [round(c) for c in _rgb(bar)] == [2, 132, 199], f"left bar should be the sky category color, got {bar}"
            text = discussion.locator(".ncal-entry-title").evaluate("el => getComputedStyle(el).color")
            assert _contrast(_rgb(text), _rgb(bg)) >= 4.5, f"entry contrast too low: {text} on {bg}"
            uncategorized = grid.get_by_role("button", name="答疑")
            assert _rgb(uncategorized.evaluate("el => getComputedStyle(el).backgroundColor")) != [255, 251, 242]
            todo = grid.get_by_role("button", name="提交作业")
            expect(todo).to_have_class(re.compile(r"is-todo"))
            assert float(todo.evaluate("el => parseFloat(getComputedStyle(el).borderTopLeftRadius)")) > 100, "todo should be a pill"
            expect(discussion).not_to_have_class(re.compile(r"is-todo"))
            # accessible name carries the visible time and title (axe label-content-name-mismatch)
            expect(discussion).to_contain_text("10:00")

            # 4. category popover: default collapsed, hide / remember / badge, manage categories entry
            popover_btn = page.get_by_role("button", name="分类", exact=True)
            panel = page.get_by_role("group", name="日历分类", exact=True)
            expect(panel).to_be_hidden()
            popover_btn.click()
            expect(panel).to_be_visible()
            seen |= _markers(page)
            panel.get_by_role("checkbox", name="课程").uncheck()
            expect(grid.get_by_role("button", name="小组讨论")).to_have_count(0)
            expect(grid.get_by_role("button", name="提交作业")).to_have_count(0)
            expect(page.get_by_role("button", name="分类，已隐藏 1 个")).to_contain_text("已隐藏 1")
            page.keyboard.press("Escape")
            page.reload()
            expect(page.get_by_role("button", name="分类，已隐藏 1 个")).to_be_visible()
            page.get_by_role("button", name="分类，已隐藏 1 个").click()
            expect(page.get_by_role("group", name="日历分类", exact=True).get_by_role("checkbox", name="课程")).not_to_be_checked()
            page.get_by_role("group", name="日历分类", exact=True).get_by_role("checkbox", name="课程").check()
            expect(page.get_by_role("button", name="分类", exact=True)).to_be_visible()
            expect(grid.get_by_role("button", name="小组讨论")).to_be_visible()
            page.get_by_role("button", name="管理分类").click()
            manage = page.get_by_role("dialog", name="管理分类")
            expect(manage).to_be_visible()
            expect(manage.locator(".next-color-choice")).to_have_count(8)
            manage.get_by_role("button", name="关闭", exact=True).click()
            expect(manage).to_have_count(0)

            # 5. left column: to-dos moved out of the grid area, collapsible, recurring overdue occurrences included
            overdue = page.get_by_role("region", name="逾期的待办")
            expect(overdue.get_by_role("button", name="补交报告")).to_be_visible()
            expect(overdue.get_by_role("button", name="每日核对")).to_have_count(3)  # 5/5, 5/6, 5/7 (5/4 and 5/8 are done)
            expect(overdue).to_contain_text("逾期 3 天")
            expect(overdue).to_contain_text("逾期 1 天")
            undated = page.get_by_role("region", name="无截止日期的待办")
            expect(undated.get_by_role("button", name="整理笔记")).to_be_visible()
            overdue.locator("summary").click()
            expect(overdue.get_by_role("button", name="补交报告")).to_be_hidden()
            overdue.locator("summary").click()
            expect(overdue.get_by_role("button", name="补交报告")).to_be_visible()
            side = page.get_by_role("complementary", name="日历导航")
            assert side.evaluate("el => el.getBoundingClientRect().right") <= page.get_by_role("region", name="每周日程网格").evaluate(
                "el => el.getBoundingClientRect().left") + 1, "to-do lists belong in the left column"
            seen |= _markers(page)

            # 6. dialog: time picker, recurrence fields collapse, disabled reasons, today's weekday preselected
            page.get_by_role("button", name="新建日程").click()
            dialog = page.get_by_role("dialog", name="新建日程")
            expect(dialog).to_be_visible()
            seen |= _markers(page)
            expect(dialog.get_by_role("button", name="保存")).to_be_disabled()
            expect(dialog.get_by_text("请先填写名称")).to_be_visible()
            expect(dialog.get_by_role("button", name="设为行动卡")).to_be_disabled()
            expect(dialog.get_by_text("先保存日程，才能设为行动卡。")).to_be_visible()
            expect(dialog.get_by_label("重复结束日期（可选）")).to_have_count(0)
            expect(dialog.get_by_role("group", name="每周重复日期")).to_have_count(0)
            dialog.get_by_label("名称").fill("资料核对")
            start_time = dialog.get_by_role("combobox", name="开始时间")
            start_time.fill("9:5")
            start_time.blur()
            expect(start_time).to_have_value("09:05")
            dialog.get_by_role("button", name="开始时间：选择 15 分钟档位").click()
            page.get_by_role("option", name="10:15").click()
            expect(start_time).to_have_value("10:15")
            dialog.get_by_role("button", name="+1 小时").click()
            expect(dialog.get_by_role("combobox", name="结束时间")).to_have_value("11:15")
            dialog.get_by_label("重复", exact=True).select_option("weekly")
            weekdays = dialog.get_by_role("group", name="每周重复日期")
            expect(weekdays.get_by_role("checkbox", name="周四")).to_be_checked()  # 2031-05-08 is a Thursday
            expect(dialog.get_by_label("重复结束日期（可选）")).to_be_visible()
            dialog.get_by_label("重复", exact=True).select_option("none")
            expect(dialog.get_by_label("重复结束日期（可选）")).to_have_count(0)
            expect(weekdays).to_have_count(0)
            _run_axe(page, "calendar-dialog")
            dialog.get_by_role("button", name="保存").click()
            expect(dialog).to_have_count(0)
            expect(grid.get_by_role("button", name="资料核对")).to_contain_text("10:15")

            # edit dialog: type locked with a reason; delete confirm uses the danger color
            grid.get_by_role("button", name="资料核对").click()
            dialog = page.get_by_role("dialog", name="编辑日程")
            expect(dialog.get_by_role("combobox", name="类型")).to_be_disabled()
            expect(dialog.get_by_text("创建后不能改类型")).to_be_visible()
            seen |= _markers(page)
            dialog.get_by_role("button", name="删除", exact=True).click()
            confirm = page.get_by_role("dialog", name="删除日程").get_by_role("button", name="确认删除")
            expect(confirm).to_have_css("background-color", "rgb(184, 37, 50)")
            confirm.click()
            expect(grid.get_by_role("button", name="资料核对")).to_have_count(0)

            # 6b. review fixes: same-day end follows the start date, all-day off keeps start + 1h, busy dialog cannot be dismissed
            page.get_by_role("button", name="新建日程").click()
            dialog = page.get_by_role("dialog", name="新建日程")
            dialog.get_by_label("名称").fill("跨日检查")
            dialog.get_by_label("开始", exact=True).fill("2031-05-12")
            dialog.get_by_role("combobox", name="开始时间").fill("14:00")
            dialog.get_by_role("combobox", name="开始时间").blur()
            dialog.get_by_role("button", name="+1 小时").click()
            expect(dialog.get_by_role("combobox", name="结束时间")).to_have_value("15:00")
            dialog.get_by_role("checkbox", name="全天").check()
            dialog.get_by_role("checkbox", name="全天").uncheck()
            expect(dialog.get_by_role("combobox", name="开始时间")).to_have_value("14:00")
            dialog.get_by_label("开始", exact=True).fill("2031-05-13")
            dialog.get_by_role("button", name="保存").click()  # no "end before start" error: end date is left empty
            expect(dialog).to_have_count(0)
            page.get_by_role("button", name="下一周").click()
            expect(page.get_by_role("region", name="每周日程网格").get_by_role("button", name="跨日检查")).to_contain_text("14:00")
            page.get_by_role("button", name="今天").click()
            page.get_by_role("button", name="新建日程").click()
            dialog = page.get_by_role("dialog", name="新建日程")
            dialog.get_by_label("名称").fill("慢请求")
            page.route("**/api/store/calendar-entries", lambda route: (page.wait_for_timeout(1200), route.continue_())
                       if route.request.method == "POST" else route.continue_())
            dialog.get_by_role("button", name="保存").click()
            expect(dialog.get_by_role("button", name="关闭", exact=True)).to_be_disabled()
            page.keyboard.press("Escape")
            expect(dialog).to_be_visible()
            expect(dialog).to_have_count(0)  # closes once the request finishes
            page.unroute("**/api/store/calendar-entries")

            # 7. recurring to-do opened from the action card lands on the nearest open occurrence and can be completed
            page.goto(url + f"#/card/{card['id']}", wait_until="networkidle")
            linked = page.get_by_role("region", name="关联日程")
            linked.get_by_role("button", name="每日核对").click()
            dialog = page.get_by_role("dialog", name="编辑日程")
            expect(dialog).to_be_visible()
            expect(dialog.get_by_text("本次发生于 2031-05-07", exact=False)).to_be_visible()
            complete = dialog.get_by_role("button", name="完成本次")
            expect(complete).to_be_in_viewport()
            seen |= _markers(page)
            complete.click()
            expect(dialog).to_have_count(0)
            overdue = page.get_by_role("region", name="逾期的待办")
            expect(overdue.get_by_role("button", name="每日核对")).to_have_count(2)
            overdue.get_by_role("button", name="每日核对").first.click()
            dialog = page.get_by_role("dialog", name="编辑日程")
            expect(dialog.get_by_text("本次发生于 2031-05-05", exact=False)).to_be_visible()
            dialog.get_by_role("button", name="关闭", exact=True).click()

            # 8. drag to create, drag to move
            grid = page.get_by_role("region", name="每周日程网格")
            column = grid.locator('[data-day-column="2031-05-09"]')
            column.scroll_into_view_if_needed()
            box = column.bounding_box()
            hour = box["height"] / 24
            visible = grid.bounding_box()
            grid.evaluate("el => { el.scrollTop = 12 * (el.querySelector('.ncal-hour').offsetHeight) }")
            box = column.bounding_box()
            y14 = box["y"] + hour * 14
            page.mouse.move(box["x"] + box["width"] / 2, y14 + 2)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2, y14 + hour * 1 + 2, steps=6)
            page.mouse.up()
            dialog = page.get_by_role("dialog", name="新建日程")
            expect(dialog).to_be_visible()
            expect(dialog.get_by_role("combobox", name="开始时间")).to_have_value("14:00")
            expect(dialog.get_by_role("combobox", name="结束时间")).to_have_value("15:00")
            dialog.get_by_label("名称").fill("拖拽新建")
            dialog.get_by_role("button", name="保存").click()
            created = grid.get_by_role("button", name="拖拽新建")
            expect(created).to_be_visible()
            expect(created).to_have_attribute("data-draggable", "true")
            expect(created.locator("[data-resize-handle]")).to_have_count(1)
            seen |= _markers(page)

            entry_box = created.bounding_box()
            page.mouse.move(entry_box["x"] + entry_box["width"] / 2, entry_box["y"] + 6)
            page.mouse.down()
            page.mouse.move(entry_box["x"] + entry_box["width"] / 2, entry_box["y"] + 6 + hour * 2, steps=6)
            expect(page.locator("[data-drag-preview]")).to_be_visible()
            page.mouse.up()
            expect(grid.get_by_role("button", name="拖拽新建")).to_contain_text("16:00")

            # 9. every CAL marker is reachable on the next page
            missing = [fid for fid in ALL_CAL if fid not in seen]
            assert not missing, f"missing data-feature markers on the next calendar: {missing}"

            # 10. axe + no overflow on desktop, then mobile (mini calendar and to-do lists collapsed, no overflow)
            page.goto(url + "#/calendar", wait_until="networkidle")
            _run_axe(page, "calendar-week-desktop")
            _assert_no_overflow(page, "calendar-desktop")
            views = page.get_by_role("radiogroup", name="日历视图")
            for name, label in (("日视图", "calendar-day-desktop"), ("月视图", "calendar-month-desktop"), ("周视图", "calendar-week-again")):
                views.get_by_role("radio", name=name).click()
                _run_axe(page, label)
            page.set_viewport_size({"width": 390, "height": 844})
            page.reload(wait_until="networkidle")
            _assert_no_overflow(page, "calendar-mobile")
            expect(page.get_by_text("迷你月历").first).to_be_visible()
            assert page.locator("details.next-disclosure[open]").count() == 0, "mobile left column should start collapsed"
            _run_axe(page, "calendar-week-mobile")
            page.get_by_role("button", name="新建日程").click()
            mobile_dialog = page.get_by_role("dialog", name="新建日程")
            expect(mobile_dialog).to_be_visible()
            box = mobile_dialog.bounding_box()
            assert box and box["y"] >= 0 and box["height"] <= 844, f"mobile dialog clipped: {box}"
            expect(mobile_dialog.get_by_role("button", name="保存")).to_be_in_viewport()
            _assert_no_overflow(page, "calendar-dialog-mobile")

            assert not errors, errors
            assert not http_errors, http_errors
        finally:
            browser.close()


class NextCalendarBrowserTest(unittest.TestCase):
    def test_next_calendar_contract(self):
        run_suite()


if __name__ == "__main__":
    run_suite()
