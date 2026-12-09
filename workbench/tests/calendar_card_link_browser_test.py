"""Exercise card-calendar linking, deadline cards, bidirectional jump, and card deletion in a real browser."""

import os
from datetime import datetime, timezone
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server


def check(browser, url, shots):
    page = browser.new_page(viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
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

    category = create("categories", name="研究", color="mist")["id"]
    card = create("cards", name="论文初稿", category=category, due_at="2031-05-08")
    create("cards", name="答辩准备", category=category)

    # 1. 截止日卡片显示在日历全天行并可点开
    page.get_by_role("link", name="日历", exact=True).click()
    grid = page.get_by_role("region", name="每周日程网格")
    deadline_btn = grid.get_by_role("button", name="截止行动卡：论文初稿")
    expect(deadline_btn).to_be_visible()
    expect(deadline_btn).to_contain_text("截止")
    if shots:
        page.screenshot(path=shots / "calendar-deadline-card.png")

    deadline_btn.click()
    expect(page.locator("h1")).to_have_text("论文初稿")
    assert f"#/card/{card['id']}" in page.url

    # 2. 日程关联行动卡，并支持双向跳转
    page.get_by_role("link", name="日历", exact=True).click()
    page.get_by_role("button", name="新建日程").click()
    dialog = page.get_by_role("dialog", name="新建日程")
    dialog.get_by_label("名称").fill("导师组会")
    dialog.get_by_role("combobox", name="关联行动卡").click()
    page.get_by_role("option", name="论文初稿").click()
    dialog.get_by_role("button", name="保存").click()

    entry_btn = grid.get_by_role("button", name="导师组会")
    expect(entry_btn).to_be_visible()
    entry_btn.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    if shots:
        page.screenshot(path=shots / "calendar-entry-linked-card.png")
    dialog.get_by_role("button", name="查看行动卡").click()
    expect(page.locator("h1")).to_have_text("论文初稿")

    linked_section = page.get_by_role("region", name="关联日程")
    expect(linked_section).to_be_visible()
    expect(linked_section).to_contain_text("1 条")
    linked_entry = linked_section.get_by_role("button", name="活动 导师组会")
    expect(linked_entry).to_be_visible()
    if shots:
        page.screenshot(path=shots / "card-linked-schedules.png")

    # 从卡片详情的关联日程跳回日历并打开该日程
    linked_entry.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    expect(dialog.get_by_label("名称")).to_have_value("导师组会")
    dialog.get_by_role("button", name="查看行动卡").click()
    expect(page.locator("h1")).to_have_text("论文初稿")

    # 3. 删除卡片不删除日程，日程失去关联并给出提示
    page.get_by_role("button", name="删除行动卡").click()
    page.get_by_role("button", name="确认删除").click()
    page.get_by_role("link", name="日历", exact=True).click()
    expect(grid.get_by_role("button", name="截止行动卡：论文初稿")).to_have_count(0)
    expect(entry_btn).to_be_visible()
    entry_btn.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    expect(dialog.get_by_text("原关联的行动卡已删除，此日程已失去关联。")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "calendar-entry-card-deleted.png")
    dialog.get_by_role("button", name="取消").click()

    # 4. 窄屏无横向溢出
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(entry_btn).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("CALENDAR_CARD_LINK_OK deadline-card link bidirectional-jump delete-card-keeps-entry narrow")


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
