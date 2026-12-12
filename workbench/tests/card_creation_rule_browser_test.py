#!/usr/bin/env python3
"""浏览器端到端验收（#82）：日程设为行动卡后日历与总览只出现一次；看板新建只有持续推进且无时间；无已停用。"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_page  # noqa: E402


def run_browser_checks(url: str, csrf: str, shots: Path | None = None) -> None:
    with sync_playwright() as playwright:
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(headless=True, executable_path=str(edge) if use_edge else None)
        page = legacy_page(browser, viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("console", lambda msg: msg.type == "error" and errors.append(msg.text))

        def api_post(path: str, data: dict) -> dict:
            resp = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=data)
            assert resp.ok, resp.text()
            return resp.json()

        page.goto(url, wait_until="networkidle")
        if not csrf:
            csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content") or ""

        cat_id = api_post("api/store/categories", {"op": "create", "fields": {"name": "学院事务", "color": "mist"}})["item"]["id"]
        # 1) 新建一条待办日程和一条未关联日程
        api_post("api/store/calendar-entries", {
            "op": "create",
            "fields": {"kind": "todo", "title": "准备PPE「青年说·北大学科故事」", "due_at": "2031-05-08", "category": cat_id},
        })
        api_post("api/store/calendar-entries", {
            "op": "create",
            "fields": {"kind": "event", "title": "院系周会", "start_at": "2031-05-09T14:00", "end_at": "2031-05-09T15:00", "category": cat_id},
        })

        # 2) 在日历里将其设为行动卡
        page.get_by_role("link", name="日历", exact=True).click()
        today_str = page.evaluate("new Date().toISOString().slice(0, 10)")
        api_post("api/store/calendar-entries", {
            "op": "create",
            "fields": {"kind": "todo", "title": "今日待办转卡", "due_at": today_str, "category": cat_id},
        })
        page.reload(wait_until="networkidle")
        grid = page.get_by_role("region", name="每周日程网格")
        entry_btn = grid.get_by_role("button", name="今日待办转卡")
        expect(entry_btn).to_have_count(1)
        entry_btn.click()
        dialog = page.get_by_role("dialog", name="编辑日程")
        dialog.get_by_role("button", name="设为行动卡").click()
        expect(dialog.get_by_role("button", name="查看行动卡")).to_be_visible()
        dialog.get_by_role("button", name="保存").click()

        # 日历上该事项只出现一次，且没有「截止行动卡」按钮
        expect(grid.get_by_text("今日待办转卡")).to_have_count(1)
        expect(grid.get_by_role("button", name=re.compile("^截止行动卡"))).to_have_count(0)
        if shots:
            page.screenshot(path=shots / "calendar-desktop.png")

        # 3) 回到总览/看板：看板只显示行动卡，不显示「近期日程事务」与未关联日程
        page.goto(f"{url}#/", wait_until="networkidle")
        expect(page.get_by_text("今日待办转卡")).to_have_count(1)
        expect(page.get_by_text("院系周会")).to_have_count(0)
        expect(page.get_by_text("近期日程事务")).to_have_count(0)
        expect(page.get_by_role("region", name="近期日程事务列表")).to_have_count(0)
        if shots:
            page.screenshot(path=shots / "board-desktop.png")

        # 4) 看板新建行动卡：只有持续推进，没有时间输入
        page.get_by_role("banner").get_by_role("button", name="新建", exact=True).click()
        create_dialog = page.get_by_role("dialog")
        expect(create_dialog).to_contain_text("持续推进")
        expect(create_dialog.get_by_label("行动卡截止日期")).to_have_count(0)
        expect(create_dialog.get_by_label("截止日期")).to_have_count(0)
        expect(create_dialog.get_by_label("开始时间")).to_have_count(0)
        create_dialog.get_by_role("button", name="关闭").click()

        # 5) 状态下拉不含「已停用」
        status_select = page.get_by_role("combobox", name="行动卡状态")
        expect(status_select).not_to_contain_text("已停用")

        # 进卡片详情检查状态下拉也不含「已停用」与「行动卡截止日期」
        page.locator("article").filter(has_text="今日待办转卡").get_by_role("button", name="展开").click()
        expect(page.locator("h1")).to_have_text("今日待办转卡")
        expect(page.get_by_label("行动卡截止日期")).to_have_count(0)
        expect(page.get_by_role("combobox", name="状态")).not_to_contain_text("已停用")

        # 6) 窄屏（390px）不横向溢出并截图
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{url}#/", wait_until="networkidle")
        expect(page.get_by_text("近期日程事务")).to_have_count(0)
        expect(page.get_by_text("院系周会")).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if shots:
            page.screenshot(path=shots / "board-narrow.png")
        page.goto(f"{url}#/calendar", wait_until="networkidle")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if shots:
            page.screenshot(path=shots / "calendar-narrow.png")

        assert not errors, errors
        browser.close()


def main() -> None:
    shots_env = os.environ.get("CARD_RULE_SHOTS")
    shots = Path(shots_env) if shots_env else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with live_server() as (port, data_dir, _):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from config import DATA_DIR
        from onboarding import update_settings

        assert DATA_DIR == data_dir
        update_settings(complete=True, time_zone="Asia/Shanghai")
        url = f"http://127.0.0.1:{port}/"
        run_browser_checks(url, "", shots)
    print("CARD_CREATION_RULE_BROWSER_OK")


if __name__ == "__main__":
    main()
