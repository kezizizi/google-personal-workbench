"""日程一键设为行动卡（#80）的浏览器验收：桌面与窄屏。

从日程打开对话框 → 改标题（未保存）→ 设为行动卡 → 看到“已创建并关联行动卡”与“查看行动卡”
→ 打开该卡；已关联的日程不再显示按钮；新建未保存的日程按钮禁用并提示先保存。
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page


def run(browser, url, shots, viewport, tag, title):
    page = legacy_page(browser, viewport=viewport, timezone_id="Asia/Shanghai")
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

    category = create("categories", name=f"研究{tag}", color="mist")["id"]
    create("calendar-entries", kind="event", title=title, category=category, start_at="2031-05-08T09:00",
           end_at="2031-05-08T10:30", location="三楼会议室", notes="带上周报")

    page.get_by_role("link", name="日历", exact=True).click()
    grid = page.get_by_role("region", name="每周日程网格")
    # 新建、未保存：按钮禁用并说明先保存
    page.get_by_role("button", name="新建日程").click()
    fresh = page.get_by_role("dialog", name="新建日程")
    expect(fresh.get_by_role("button", name="设为行动卡")).to_be_disabled()
    expect(fresh.get_by_text("先保存日程，才能设为行动卡。")).to_be_visible()
    fresh.get_by_role("button", name="取消").click()

    grid.get_by_role("button", name=title).first.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    if shots:
        page.screenshot(path=shots / f"{tag}-1-before.png")
    new_title = title + "（改）"
    dialog.get_by_label("名称").fill(new_title)  # 未保存的修改
    dialog.get_by_role("button", name="设为行动卡").click()
    expect(dialog.get_by_text("已创建并关联行动卡")).to_be_visible()
    expect(dialog.get_by_role("button", name="设为行动卡")).to_have_count(0)
    expect(dialog.get_by_role("combobox", name="关联行动卡")).to_contain_text(new_title)
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()  # 不自动关闭
    assert "#/calendar" in page.url or page.url.endswith("/#/calendar") or "calendar" in page.url
    if shots:
        page.screenshot(path=shots / f"{tag}-2-after.png")
    # 选“不关联”并保存要真的解除关联；解除前按钮不会冒出来重复建卡
    dialog.get_by_role("combobox", name="关联行动卡").click()
    page.get_by_role("option", name="不关联").click()
    expect(dialog.get_by_role("button", name="设为行动卡")).to_have_count(0)
    dialog.get_by_role("combobox", name="关联行动卡").click()
    page.get_by_role("option", name=new_title).click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    dialog.get_by_role("button", name="查看行动卡").click()
    expect(page.locator("h1")).to_have_text(new_title)
    expect(page.get_by_text("三楼会议室").first).to_be_visible()
    if shots:
        page.screenshot(path=shots / f"{tag}-3-card.png")

    # 回到日历：日程已用修改后的标题保存并关联，按钮不再出现
    page.get_by_role("link", name="日历", exact=True).click()
    grid.get_by_role("button", name=new_title).first.click()
    dialog = page.get_by_role("dialog", name="编辑日程")
    expect(dialog.get_by_label("名称")).to_have_value(new_title)
    expect(dialog.get_by_role("button", name="查看行动卡")).to_be_visible()
    expect(dialog.get_by_role("button", name="设为行动卡")).to_have_count(0)
    dialog.get_by_role("button", name="取消").click()

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()


def main():
    artifacts = os.environ.get("CALENDAR_TEST_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with live_server() as (port, data_dir, _), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from config import DATA_DIR, TEST_MODE

        if not TEST_MODE or DATA_DIR.name == ".personal-workbench":
            raise RuntimeError("拒绝运行：需要隔离的测试数据目录（建议用 run_all.py）")
        from onboarding import update_settings

        assert DATA_DIR == data_dir
        update_settings(complete=True, time_zone="Asia/Shanghai")
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        url = f"http://127.0.0.1:{port}/"
        run(browser, url, shots, {"width": 1440, "height": 960}, "desktop", "导师组会")
        run(browser, url, shots, {"width": 390, "height": 844}, "narrow", "课题讨论")
        browser.close()
    print("CALENDAR_ENTRY_CARD_OK unsaved-edits create-and-link no-autoclose view-card hidden-when-linked narrow")


if __name__ == "__main__":
    main()
