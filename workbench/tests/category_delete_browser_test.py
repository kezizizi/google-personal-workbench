"""删除分类（#72）：看板分类管理与日历分类列表两处删除、两种做法、刷新与隐藏列表清理。

在隔离的临时实例上经真实浏览器操作；设置 CATEGORY_DELETE_ARTIFACTS 目录时保存截图。
"""

import os
from datetime import datetime, timezone
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page


def check(browser, url, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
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

    def shot(name):
        if shots:
            page.screenshot(path=shots / name)

    holiday = create("categories", name="节假日")["id"]
    course = create("categories", name="课程")["id"]
    card = create("cards", name="节假日安排", category=holiday)
    create("cards", name="课程卡", category=course)
    for day in ("08", "09", "10"):
        create("calendar-entries", kind="event", title=f"假日{day}", category=holiday,
               start_at=f"2031-05-{day}T10:00", end_at=f"2031-05-{day}T11:00")
    create("calendar-entries", kind="event", title="课程讨论", category=course,
           start_at="2031-05-08T14:00", end_at="2031-05-08T15:00")

    # 日历旁的分类列表：隐藏“节假日”，再删除“课程”：默认只删分类，日程转入未分类。
    page.get_by_role("link", name="日历", exact=True).click()
    grid = page.get_by_role("region", name="每周日程网格")
    page.get_by_role("checkbox", name="节假日").click()
    expect(grid.get_by_role("button", name="假日08")).to_have_count(0)
    page.get_by_role("button", name="删除分类 课程").click()
    dialog = page.get_by_role("dialog", name="删除分类")
    expect(dialog).to_contain_text("「课程」")
    expect(dialog).to_contain_text("1 张行动卡、1 条日程")
    expect(dialog.get_by_test_id("delete-category-only")).to_have_attribute("aria-checked", "true")
    expect(dialog.get_by_test_id("delete-with-entries")).to_have_attribute("aria-checked", "false")
    shot("category-delete-default-desktop.png")
    page.set_viewport_size({"width": 390, "height": 844})
    shot("category-delete-default-narrow.png")
    page.set_viewport_size({"width": 1440, "height": 960})
    dialog.get_by_role("button", name="删除分类", exact=True).click()
    expect(page.get_by_role("dialog", name="删除分类")).to_have_count(0)
    expect(grid.get_by_role("button", name="课程讨论")).to_be_visible()  # 转入未分类，仍可见
    expect(page.get_by_role("checkbox", name="课程")).to_have_count(0)
    expect(page.get_by_role("checkbox", name="未分类")).to_be_checked()

    # 删除“节假日”并同时删除其下日程：每次重新选择，文案写明条数，行动卡保留。
    page.get_by_role("button", name="删除分类 节假日").click()
    dialog = page.get_by_role("dialog", name="删除分类")
    dialog.get_by_test_id("delete-with-entries").click()
    expect(dialog.get_by_test_id("delete-with-entries")).to_have_attribute("aria-checked", "true")
    expect(dialog).to_contain_text("将永久删除 3 条日程")
    expect(dialog.get_by_role("button", name="删除分类和日程")).to_be_visible()
    shot("category-delete-with-entries-desktop.png")
    page.set_viewport_size({"width": 390, "height": 844})
    shot("category-delete-with-entries-narrow.png")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1440, "height": 960})
    dialog.get_by_role("button", name="删除分类和日程").click()
    expect(page.get_by_role("dialog", name="删除分类")).to_have_count(0)
    page.get_by_role("button", name="下一周").click()
    page.get_by_role("button", name="今天").click()
    expect(page.get_by_role("checkbox", name="节假日")).to_have_count(0)
    page.reload()
    expect(page.get_by_role("group", name="日历分类").get_by_role("checkbox", name="节假日")).to_have_count(0)
    hidden = page.evaluate("localStorage.getItem('workbench.calendar.hidden')")
    assert holiday not in (hidden or ""), hidden
    response = page.request.get(f"{url}api/store/cards?id={card['id']}")
    assert response.json()["item"]["category"] == "", response.text()  # 行动卡保留并转入未分类

    # 看板分类管理：另建分类并删除，再回到看板，卡片出现在“未分类”筛选里。
    extra = create("categories", name="临时")["id"]
    create("cards", name="临时卡", category=extra)
    page.get_by_role("link", name="看板", exact=True).click()
    watcher = legacy_page(browser, viewport={"width": 1440, "height": 960})  # 另一个打开着的页面：不刷新也要跟着变
    watcher.goto(url)
    expect(watcher.get_by_role("button", name="临时", exact=True)).to_be_visible()
    page.get_by_role("button", name="分类", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("combobox").click()
    page.get_by_role("option", name="临时").click()
    dialog.get_by_role("button", name="删除分类", exact=True).click()
    confirm = page.get_by_role("dialog", name="删除分类")
    expect(confirm).to_contain_text("1 张行动卡、0 条日程")
    confirm.get_by_role("button", name="删除分类", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(watcher.get_by_role("button", name="临时", exact=True)).to_have_count(0)
    watcher.get_by_role("button", name="未分类", exact=True).click()
    expect(watcher.get_by_text("临时卡").first).to_be_visible()
    watcher.get_by_role("link", name="日历", exact=True).click()
    expect(watcher.get_by_role("group", name="日历分类").get_by_role("checkbox", name="临时")).to_have_count(0)
    watcher.close()
    page.get_by_role("button", name="未分类", exact=True).click()
    expect(page.get_by_text("临时卡").first).to_be_visible()
    expect(page.get_by_text("节假日安排").first).to_be_visible()
    shot("board-uncategorized-desktop.png")
    page.set_viewport_size({"width": 390, "height": 844})
    shot("board-uncategorized-narrow.png")
    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("CATEGORY_DELETE_BROWSER_OK calendar-list board-form both-modes counts uncategorized hidden-cleanup")


def main():
    artifacts = os.environ.get("CATEGORY_DELETE_ARTIFACTS")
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
