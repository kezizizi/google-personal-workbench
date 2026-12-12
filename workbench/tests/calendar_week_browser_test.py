"""Exercise the calendar region against a disposable workbench over HTTP and WebSocket."""

import os
from datetime import datetime, timezone
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page


def check(browser, url, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="America/Denver")
    page.clock.set_fixed_time(datetime(2031, 5, 8, 3, 15, tzinfo=timezone.utc))
    errors, http_errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
            if response.status >= 400 else None)
    page.goto(url)
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    def create(collection, **fields):
        response = page.request.post(f"{url}api/store/{collection}", headers={"X-CSRF-Token": csrf},
                                     data={"op": "create", "fields": fields})
        assert response.ok, response.text()
        return response.json()["item"]

    category = create("categories", name="课程", color="mist")["id"]
    create("calendar-entries", kind="event", title="小组讨论", category=category,
           start_at="2031-05-08T02:00:00Z", end_at="2031-05-08T03:00:00Z")
    create("calendar-entries", kind="event", title="答疑",
           start_at="2031-05-08T10:30", end_at="2031-05-08T11:30")
    create("calendar-entries", kind="event", title="实地调研", category=category,
           start_at="2031-05-06", end_at="2031-05-08")
    create("calendar-entries", kind="todo", title="提交作业", category=category, due_at="2031-05-08")
    create("calendar-entries", kind="todo", title="整理笔记")
    create("calendar-entries", kind="event", title="读书会",
           start_at="2031-05-09T10:30", end_at="2031-05-09T11:30")

    page.get_by_role("link", name="日历", exact=True).click()
    grid = page.get_by_role("region", name="每周日程网格")
    expect(grid.locator("time")).to_have_count(7)
    expect(grid.locator('time[aria-current="date"]')).to_have_attribute("datetime", "2031-05-08")
    expect(grid.get_by_role("img", name="当前时间 11:15")).to_be_in_viewport()
    expect(grid.get_by_role("button", name="小组讨论")).to_contain_text("10:00")
    discussion = grid.get_by_role("button", name="小组讨论").bounding_box()
    overlapping = grid.get_by_role("button", name="答疑").bounding_box()
    assert discussion and overlapping and discussion["x"] + discussion["width"] <= overlapping["x"] + 1
    expect(grid.get_by_role("button", name="实地调研")).to_have_count(2)
    expect(grid.get_by_role("button", name="提交作业")).to_be_visible()
    expect(page.get_by_role("button", name="整理笔记")).to_be_visible()
    expect(page.get_by_role("checkbox", name="课程")).to_be_checked()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "calendar-week-desktop.png")

    page.get_by_role("checkbox", name="课程").click()
    expect(grid.get_by_role("button", name="小组讨论")).to_have_count(0)
    expect(grid.get_by_role("button", name="提交作业")).to_have_count(0)
    page.reload()
    expect(page.get_by_role("checkbox", name="课程")).not_to_be_checked()
    page.get_by_role("checkbox", name="课程").click()
    expect(grid.get_by_role("button", name="小组讨论")).to_be_visible()
    page.get_by_role("button", name="下一周").click()
    expect(grid.get_by_role("button", name="小组讨论")).to_have_count(0)
    page.get_by_role("button", name="今天").click()
    expect(grid.get_by_role("button", name="小组讨论")).to_be_visible()

    create("calendar-entries", kind="todo", title="外部新增待办", due_at="2031-05-09")
    expect(grid.get_by_role("button", name="外部新增待办")).to_be_visible()
    page.get_by_role("button", name="新建日程").click()
    dialog = page.get_by_role("dialog", name="新建日程")
    dialog.get_by_label("名称").fill("资料核对")
    dialog.get_by_role("combobox", name="分类").click()
    page.get_by_role("option", name="课程").click()
    dialog.get_by_role("checkbox", name="全天").click()
    expect(dialog.get_by_label("开始日期")).to_have_value("2031-05-08")
    if shots:
        page.screenshot(path=shots / "calendar-create-desktop.png")
    dialog.get_by_role("button", name="保存").click()
    entry = grid.get_by_role("button", name="资料核对")
    expect(entry).to_be_visible()

    entry.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    dialog.get_by_label("名称").fill("复核资料")
    dialog.get_by_role("button", name="保存").click()
    expect(entry).to_have_count(0)
    revised = grid.get_by_role("button", name="复核资料")
    expect(revised).to_be_visible()
    page.reload()
    revised.click()
    page.get_by_role("button", name="删除", exact=True).click()
    page.get_by_role("button", name="确认删除").click()
    expect(revised).to_have_count(0)

    grid.get_by_role("button", name="提交作业").click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    dialog.get_by_label("截止日期（可选）").fill("")
    dialog.get_by_role("checkbox", name="已完成").click()
    dialog.get_by_role("button", name="保存").click()
    expect(grid.get_by_role("button", name="提交作业")).to_have_count(0)
    expect(page.locator('[aria-label="无截止日期的待办"]').get_by_role("button", name="提交作业")).to_be_visible()

    page.get_by_role("button", name="新建日程").click()
    dialog = page.get_by_role("dialog", name="新建日程")
    dialog.get_by_label("名称").fill("每周核对")
    dialog.get_by_role("combobox", name="类型").click()
    page.get_by_role("option", name="待办").click()
    dialog.get_by_role("combobox", name="重复").click()
    page.get_by_role("option", name="每周", exact=True).click()
    dialog.get_by_role("checkbox", name="周四").click()
    dialog.get_by_role("checkbox", name="周五").click()
    dialog.get_by_label("重复结束日期（可选）").fill("2031-05-16")
    dialog.get_by_role("button", name="保存").click()
    occurrences = grid.get_by_role("button", name="每周核对")
    expect(occurrences).to_have_count(2)
    with page.expect_response(lambda response: "/api/store/calendar-entries?start=2031-05-12" in response.url):
        page.get_by_role("button", name="下一周").click()
    expect(occurrences).to_have_count(2)
    occurrences.first.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    expect(dialog.get_by_label("截止日期", exact=True)).to_have_value("2031-05-08")
    expect(dialog.get_by_text("本次发生于 2031-05-15", exact=False)).to_be_visible()
    dialog.get_by_role("button", name="完成本次").click()
    expect(occurrences.first.locator(".line-through")).to_have_count(1)
    expect(occurrences.last.locator(".line-through")).to_have_count(0)
    page.reload()
    page.get_by_role("button", name="下一周").click()
    expect(occurrences.first.locator(".line-through")).to_have_count(1)
    occurrences.first.click()
    dialog.get_by_role("button", name="撤销本次完成").click()
    expect(occurrences.first.locator(".line-through")).to_have_count(0)
    occurrences.first.click()
    dialog.get_by_label("重复结束日期（可选）").fill("2031-05-15")
    dialog.get_by_role("button", name="保存").click()
    expect(occurrences).to_have_count(1)
    page.get_by_role("button", name="下一周").click()
    expect(occurrences).to_have_count(0)
    page.get_by_role("button", name="今天").click()

    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(grid.locator('time[aria-current="date"]')).to_be_in_viewport()
    expect(grid.get_by_role("img", name="当前时间 11:15")).to_be_in_viewport()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "calendar-week-narrow.png")
    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("CALENDAR_WEEK_OK render category-filter week-nav WS create edit delete undated recurrence narrow")


def main():
    artifacts = os.environ.get("CALENDAR_TEST_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with live_server() as (port, data_dir, _), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from config import DATA_DIR
        from onboarding import update_settings

        assert DATA_DIR == data_dir
        update_settings(complete=True, time_zone="Asia/Shanghai")
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", shots)
        browser.close()


if __name__ == "__main__":
    main()
