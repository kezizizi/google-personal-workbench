"""Contract tests for the four key user journeys (Board, Card, Dispatch, Calendar).

Locates elements exclusively via `data-feature` attributes or ARIA roles/labels,
without depending on DOM hierarchy or CSS class names.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server


def _feature(page_or_locator, feature_id: str):
    return page_or_locator.locator(f'[data-feature~="{feature_id}"]')


def _choose_select(page, combobox, option_name: str) -> None:
    combobox.click()
    page.get_by_role("option", name=option_name, exact=True).click()


def _drag_into(page, source, target) -> None:
    src_box = source.bounding_box()
    dst_box = target.bounding_box()
    assert src_box and dst_box, "Expected visible bounding boxes for drag"
    sx = src_box["x"] + src_box["width"] * 0.25
    sy = src_box["y"] + src_box["height"] * 0.5
    dx = dst_box["x"] + dst_box["width"] * 0.5
    dy = dst_box["y"] + dst_box["height"] * 0.5
    page.mouse.move(sx, sy)
    page.mouse.down()
    page.mouse.move(sx + 12, sy + 4, steps=4)
    page.mouse.move(dx, dy, steps=12)
    page.mouse.up()


def check(browser, url: str, work_dir: Path) -> None:
    page = browser.new_page(viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
    errors: list[str] = []
    http_errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda resp: http_errors.append(f"{resp.status} {resp.url}") if resp.status >= 400 else None)

    page.goto(url, wait_until="networkidle")
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    # Seed a category so category filter has an explicit target.
    cat_resp = page.request.post(
        f"{url}api/categories/upsert",
        headers={"X-CSRF-Token": csrf},
        data={"action": "create", "name": "契约测试分类", "icon": "leaf", "color": "sage"},
    )
    assert cat_resp.ok, cat_resp.text()
    page.reload(wait_until="networkidle")

    # 1. BOARD: 新建 / 拖入焦点区 / 筛选
    _feature(page, "BOARD-03.01").first.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("textbox", name="行动卡标题").fill("契约测试卡片")
    _choose_select(page, dialog.get_by_role("combobox", name="分类"), "契约测试分类")
    dialog.get_by_role("textbox", name="目标").fill("验证看板与详情契约")
    _feature(dialog, "BOARD-03.02").get_by_role("button", name="新建行动卡").click()

    workspace = page.get_by_role("article", name="行动卡编排")
    expect(workspace.get_by_role("heading", name="契约测试卡片")).to_be_visible()
    card_id = page.url.split("#/card/")[1].split("?")[0]

    # Set workspace_dir via API for the dispatch journey later.
    up_resp = page.request.post(
        f"{url}api/projects/upsert",
        headers={"X-CSRF-Token": csrf},
        data={"action": "update", "id": card_id, "workspace_dir": str(work_dir)},
    )
    assert up_resp.ok, up_resp.text()

    page.get_by_role("link", name="返回看板").click()
    expect(workspace).to_have_count(0)

    # Drag card from ongoing list into focus drop zone.
    ongoing_card = _feature(page, "BOARD-06.02").filter(has_text="契约测试卡片").first
    expect(ongoing_card).to_be_visible()
    focus_zone = page.locator('[data-drop-zone="pins"]')
    _drag_into(page, ongoing_card, focus_zone)
    expect(_feature(page, "BOARD-05.02").first).to_be_visible()

    # Filter by search and category.
    search_box = _feature(page, "BOARD-02.01")
    search_box.fill("不存在的关键词")
    expect(_feature(page, "BOARD-05.04")).to_have_count(0)
    search_box.fill("契约测试")
    expect(_feature(page, "BOARD-05.04")).to_have_count(1)
    search_box.fill("")

    _feature(page, "BOARD-01.01").get_by_role("button", name="契约测试分类").click()
    expect(_feature(page, "BOARD-05.04")).to_have_count(1)
    _choose_select(page, _feature(page, "BOARD-02.02"), "进行中")
    expect(_feature(page, "BOARD-05.04")).to_have_count(0)
    _choose_select(page, _feature(page, "BOARD-02.02"), "全部状态")

    # 2. CARD: 打开行动卡并编辑
    _feature(page, "BOARD-05.04").first.click()
    expect(workspace).to_be_visible()
    criteria = workspace.get_by_role("textbox", name="完成标准")
    criteria.fill("四条动线契约测试全部通过")
    _feature(workspace, "CARD-01.02").click()
    expect(workspace.get_by_text("已保存", exact=True)).to_be_visible()

    workspace.get_by_role("textbox", name="记录进展").fill("完成基本信息编辑")
    _feature(workspace, "CARD-02.01").get_by_role("button", name="记录").click()
    expect(workspace.get_by_text("进展已记录", exact=True)).to_be_visible()

    _feature(workspace, "CARD-04.01").click()
    step_box = workspace.get_by_role("textbox", name="步骤内容")
    expect(step_box).to_be_visible()
    step_box.fill("核对契约标记")
    step_box.blur()
    expect(workspace.get_by_text("行动步骤")).to_be_visible()

    # 3. DISPATCH: 派单从填写到发出（假助手测试替身）
    _feature(workspace, "CARD-05.01").get_by_role("tab", name="工作区").click()
    dispatch_panel = page.get_by_role("region", name="派单工作区")
    expect(dispatch_panel).to_be_visible()

    _feature(dispatch_panel, "DISPATCH-01.01").get_by_text(re.compile(r"选择执行助手|已选 \d+ 位助手")).click()
    dispatch_panel.get_by_role("checkbox", name=re.compile(r"^Claude")).check()
    dispatch_panel.get_by_role("textbox", name="补充交付要求").fill("请输出简短完成确认")
    _feature(dispatch_panel, "DISPATCH-02.02").click()
    prompt_box = dispatch_panel.get_by_role("textbox", name="派单提示词")
    expect(prompt_box).not_to_have_value("")
    _feature(dispatch_panel, "DISPATCH-03.01").click()

    timeline = page.get_by_role("region", name="Claude 运行时间线")
    expect(timeline).to_be_visible()
    expect(timeline.get_by_text("已完成", exact=True)).to_be_visible()

    # 4. CAL: 日历新建、编辑、完成日程
    page.get_by_role("navigation", name="工作台区域").get_by_role("link", name="日历").click()
    expect(page.get_by_role("heading", level=1, name="日历")).to_be_visible()

    _feature(page, "CAL-06.01").click()
    cal_dialog = page.get_by_role("dialog", name="新建日程")
    expect(cal_dialog).to_be_visible()
    cal_dialog.get_by_role("textbox", name="名称").fill("契约测试待办")
    _choose_select(page, cal_dialog.get_by_role("combobox", name="类型"), "待办")
    cal_dialog.get_by_role("button", name="保存").click()
    expect(cal_dialog).to_have_count(0)

    todo_btn = page.get_by_role("button", name="契约测试待办").first
    expect(todo_btn).to_be_visible()
    todo_btn.click()

    edit_dialog = page.get_by_role("dialog", name="编辑日程")
    expect(edit_dialog).to_be_visible()
    edit_dialog.get_by_role("textbox", name="名称").fill("契约测试待办-已完成")
    edit_dialog.get_by_role("checkbox", name="已完成").check()
    edit_dialog.get_by_role("button", name="保存").click()
    expect(edit_dialog).to_have_count(0)

    updated_btn = page.get_by_role("button", name="契约测试待办-已完成").first
    expect(updated_btn).to_be_visible()
    updated_btn.click()
    expect(page.get_by_role("dialog", name="编辑日程").get_by_role("checkbox", name="已完成")).to_be_checked()

    assert not errors, f"Console/page errors: {errors}"
    assert not http_errors, f"HTTP errors: {http_errors}"
    page.close()
    print("CONTRACT_MARKERS_OK board card dispatch calendar")


def main() -> None:
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server() as (port, _data_dir, scratch), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from onboarding import update_settings

        update_settings(complete=True, time_zone="Asia/Shanghai", tools=["Claude", "Codex CLI"])
        work_dir = scratch / "work"
        work_dir.mkdir()
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        try:
            check(browser, f"http://127.0.0.1:{port}/", work_dir)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
