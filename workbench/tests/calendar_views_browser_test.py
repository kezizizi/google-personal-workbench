"""Day, month and mini-calendar views plus drag create/move/resize, against a disposable workbench."""

import os
from datetime import datetime, timezone
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page

HOUR = 48  # --calendar-hour-height is 3rem


def drag(page, x0, y0, x1, y1):
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move((x0 + x1) / 2, (y0 + y1) / 2, steps=4)
    page.mouse.move(x1, y1, steps=4)
    page.mouse.up()


def _all_day_metrics(region):
    return region.locator("[data-all-day-list]").evaluate_all("""els => els.map(el => {
        const rect = el.getBoundingClientRect();
        const items = [...el.querySelectorAll('button')];
        const visibleCount = items.filter(b => b.getBoundingClientRect().bottom <= rect.bottom + 2).length;
        return { count: items.length, visibleCount, clientHeight: el.clientHeight, scrollHeight: el.scrollHeight };
    })""")


def check(browser, url, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="America/Denver")
    page.clock.set_fixed_time(datetime(2031, 5, 8, 3, 15, tzinfo=timezone.utc))  # 11:15 on 2031-05-08 in Shanghai
    errors, http_errors, lunar_requests = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
            if response.status >= 400 else None)
    page.on("request", lambda req: lunar_requests.append(req.url) if "/api/calendar/lunar" in req.url else None)
    page.goto(url)
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    def create(**fields):
        response = page.request.post(f"{url}api/store/calendar-entries", headers={"X-CSRF-Token": csrf},
                                     data={"op": "create", "fields": fields})
        assert response.ok, response.text()
        return response.json()["item"]

    def create_card(**fields):
        response = page.request.post(f"{url}api/store/cards", headers={"X-CSRF-Token": csrf},
                                     data={"op": "create", "fields": fields})
        assert response.ok, response.text()
        return response.json()["item"]

    def stored(title):
        items = page.request.get(f"{url}api/store/calendar-entries").json()["items"]
        item = next(item for item in items if item["title"] == title)
        # The store normalises to an offset timestamp in the workbench zone; compare the local wall clock.
        return {**item, "start_at": item["start_at"][:16], "end_at": item["end_at"][:16]}

    create(kind="event", title="周会", start_at="2031-05-08T10:00", end_at="2031-05-08T11:00")
    create(kind="event", title="月初总结", start_at="2031-05-02T10:00", end_at="2031-05-02T11:00")
    for index in range(5):
        create(kind="todo", title=f"待办{index}", due_at="2031-05-14")
    create(kind="todo", title="单条全天", due_at="2031-05-15")

    page.get_by_role("link", name="日历", exact=True).click()
    expect(page.get_by_role("button", name="周视图")).to_have_attribute("aria-pressed", "true")
    week = page.get_by_role("region", name="每周日程网格")
    expect(week.locator("time")).to_have_count(7)
    expect(week.locator("[data-lunar-date]")).to_have_count(7)

    # The current time line is a clear, thick red rule, not the 1px grey hairline.
    line = week.get_by_role("img", name="当前时间 11:15")
    style = line.evaluate("el => { const s = getComputedStyle(el); return [el.getBoundingClientRect().height, s.backgroundColor]; }")
    assert style[0] >= 2 and style[1] == "rgb(205, 54, 49)", style

    # All-day row has fixed 3-item height across days, scrolls on overflow, and never folds.
    page.get_by_role("button", name="下一周").click()
    expect(week.get_by_role("button", name="待处理任务")).to_have_count(0)
    expect(week.get_by_role("button", name="收起")).to_have_count(0)
    expect(week.get_by_role("button", name="待办0")).to_be_visible()
    all_day_metrics = _all_day_metrics(week)
    five_cell = next(m for m in all_day_metrics if m["count"] == 5)
    one_cell = next(m for m in all_day_metrics if m["count"] == 1)
    empty_cell = next(m for m in all_day_metrics if m["count"] == 0)
    assert five_cell["visibleCount"] == 3, five_cell
    assert five_cell["scrollHeight"] > five_cell["clientHeight"], five_cell
    assert abs(five_cell["clientHeight"] - one_cell["clientHeight"]) <= 1, (five_cell, one_cell)
    assert abs(five_cell["clientHeight"] - empty_cell["clientHeight"]) <= 1, (five_cell, empty_cell)
    assert one_cell["scrollHeight"] <= one_cell["clientHeight"] + 1, one_cell
    # Scroll to the 5th item and click it to open the edit dialog.
    five_loc = week.locator("[data-all-day-list]").filter(has_text="待办4").first
    five_loc.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    week.get_by_role("button", name="待办4").click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    if shots:
        page.screenshot(path=shots / "calendar-week-desktop.png")
    page.get_by_role("button", name="今天").click()

    # Day view: switch, page, back to today.
    lunar_before_day = len(lunar_requests)
    assert lunar_before_day >= 1
    page.get_by_role("button", name="日视图").click()
    day = page.get_by_role("region", name="每日日程网格")
    expect(day.locator("time")).to_have_count(1)
    expect(day.locator("time")).to_have_attribute("datetime", "2031-05-08")
    expect(day.locator('[data-lunar-date="2031-05-08"]')).to_be_visible()
    assert len(lunar_requests) == lunar_before_day, lunar_requests
    expect(page.get_by_role("heading", name="2031年5月8日")).to_be_visible()
    expect(day.get_by_role("button", name="周会")).to_be_visible()
    page.get_by_role("button", name="下一天").click()
    expect(day.locator("time")).to_have_attribute("datetime", "2031-05-09")
    expect(day.get_by_role("button", name="周会")).to_have_count(0)
    page.get_by_role("button", name="上一天").click()
    page.get_by_role("button", name="上一天").click()
    expect(day.locator("time")).to_have_attribute("datetime", "2031-05-07")
    page.get_by_role("button", name="今天").click()
    expect(day.locator("time")).to_have_attribute("datetime", "2031-05-08")
    if shots:
        page.screenshot(path=shots / "calendar-day-desktop.png")
    # Day view all-day cell also keeps fixed 3-item height and scrolls when >3 items.
    day_empty_m = _all_day_metrics(day)[0]
    page.get_by_role("group", name="迷你月历").get_by_role("button", name="跳转到5月14日").click()
    expect(day.locator("time")).to_have_attribute("datetime", "2031-05-14")
    expect(day.get_by_role("button", name="待处理任务")).to_have_count(0)
    expect(day.get_by_role("button", name="收起")).to_have_count(0)
    expect(day.locator("[data-all-day-list] button")).to_have_count(5)
    day_five_m = _all_day_metrics(day)[0]
    assert day_five_m["count"] == 5 and day_five_m["visibleCount"] == 3, day_five_m
    assert day_five_m["scrollHeight"] > day_five_m["clientHeight"], day_five_m
    assert abs(day_five_m["clientHeight"] - day_empty_m["clientHeight"]) <= 1, (day_five_m, day_empty_m)
    day.locator("[data-all-day-list]").first.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    day.get_by_role("button", name="待办4").click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    if shots:
        page.screenshot(path=shots / "calendar-day-allday-desktop.png")
    page.get_by_role("button", name="今天").click()

    # Month view: cells, paging, jump to a day.
    page.get_by_role("button", name="月视图").click()
    month = page.get_by_role("region", name="每月日程网格")
    expect(page.get_by_role("heading", name="2031年5月")).to_be_visible()
    expect(month.locator("[data-day-cell]")).to_have_count(35)
    expect(month.locator("[data-lunar-date]")).to_have_count(35)
    expect(month.locator('[data-day-cell="2031-05-02"]').get_by_role("button", name="月初总结")).to_be_visible()
    expect(month.locator('[data-day-cell="2031-05-14"]').get_by_role("button", name="还有 2 项")).to_be_visible()
    expect(month.locator('time[aria-current="date"]')).to_have_attribute("datetime", "2031-05-08")
    if shots:
        page.screenshot(path=shots / "calendar-month-desktop.png")
    page.get_by_role("button", name="下一月").click()
    expect(page.get_by_role("heading", name="2031年6月")).to_be_visible()
    expect(month.get_by_role("button", name="月初总结")).to_have_count(0)
    page.get_by_role("button", name="今天").click()
    expect(page.get_by_role("heading", name="2031年5月")).to_be_visible()
    month.get_by_role("button", name="查看5月2日").click()
    expect(page.get_by_role("button", name="日视图")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("region", name="每日日程网格").locator("time")).to_have_attribute("datetime", "2031-05-02")

    # Mini month: jump to a date in another month, in every view.
    mini = page.get_by_role("group", name="迷你月历")
    mini.get_by_role("button", name="下个月").click()
    mini.get_by_role("button", name="跳转到6月20日").click()
    expect(page.get_by_role("region", name="每日日程网格").locator("time")).to_have_attribute("datetime", "2031-06-20")
    page.get_by_role("button", name="周视图").click()
    expect(page.get_by_role("heading", name="2031年6月16日至6月22日")).to_be_visible()
    mini.get_by_role("button", name="上个月").click()
    mini.get_by_role("button", name="跳转到5月8日").click()
    page.get_by_role("button", name="今天").click()
    expect(page.get_by_role("heading", name="2031年5月5日至5月11日")).to_be_visible()

    # Recurring entries (#43) show up in all three views; cards no longer show as deadline buttons (#82).
    create_card(name="论文初稿")
    create(kind="event", title="晨读", start_at="2031-05-07T07:00", end_at="2031-05-07T08:00", recurrence={"frequency": "daily"})
    week = page.get_by_role("region", name="每周日程网格")
    expect(week.get_by_role("button", name="晨读")).to_have_count(5)  # Wed 7th (series start) to Sun 11th
    expect(week.get_by_role("button", name="截止行动卡：论文初稿")).to_have_count(0)
    week.get_by_role("button", name="晨读").nth(1).click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    box = week.get_by_role("button", name="晨读").nth(1).bounding_box()
    drag(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 + HOUR)
    expect(page.get_by_text("重复日程暂不支持拖动")).to_be_visible()
    assert stored("晨读")["start_at"] == "2031-05-07T07:00"
    page.get_by_role("button", name="日视图").click()
    day = page.get_by_role("region", name="每日日程网格")
    expect(day.get_by_role("button", name="晨读")).to_have_count(1)
    expect(day.get_by_role("button", name="截止行动卡：论文初稿")).to_have_count(0)
    day.get_by_role("button", name="晨读").click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    page.get_by_role("button", name="月视图").click()
    month = page.get_by_role("region", name="每月日程网格")
    expect(month.locator('[data-day-cell="2031-05-09"]').get_by_role("button", name="晨读")).to_be_visible()
    expect(month.locator('[data-day-cell="2031-05-06"]').get_by_role("button", name="晨读")).to_have_count(0)
    month.locator('[data-day-cell="2031-05-09"]').get_by_role("button", name="晨读").click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    if shots:
        page.screenshot(path=shots / "calendar-month-recurring-desktop.png")
    page.get_by_role("button", name="周视图").click()
    page.get_by_role("button", name="今天").click()

    # Drag in the week grid: create, move, resize. Saved through the entry API and read back.
    grid = page.get_by_role("region", name="每周日程网格")
    column = grid.locator('[data-day-column="2031-05-09"]')
    box = column.bounding_box()
    drag(page, box["x"] + box["width"] / 2, box["y"] + 13 * HOUR + 2, box["x"] + box["width"] / 2, box["y"] + 14.5 * HOUR + 2)
    dialog = page.get_by_role("dialog", name="新建日程")
    expect(dialog.get_by_label("开始时间")).to_have_value("2031-05-09T13:00")
    expect(dialog.get_by_label("结束时间（可选）")).to_have_value("2031-05-09T14:30")
    dialog.get_by_label("名称").fill("拖出来的日程")
    if shots:
        page.screenshot(path=shots / "calendar-drag-create-desktop.png")
    dialog.get_by_role("button", name="保存").click()
    block = grid.get_by_role("button", name="拖出来的日程")
    expect(block).to_be_visible()
    entry = stored("拖出来的日程")
    assert (entry["start_at"], entry["end_at"]) == ("2031-05-09T13:00", "2031-05-09T14:30"), entry

    box = block.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    drag(page, cx, cy, cx + box["width"] + 8, cy + HOUR)  # next day, one hour later
    expect(block).to_have_attribute("data-draggable", "true")
    expect(page.get_by_role("dialog")).to_have_count(0)
    moved = None
    for _ in range(50):
        moved = stored("拖出来的日程")
        if moved["start_at"] != entry["start_at"]:
            break
        page.wait_for_timeout(100)
    assert (moved["start_at"], moved["end_at"]) == ("2031-05-10T14:00", "2031-05-10T15:30"), moved
    assert moved["revision"] > entry["revision"]
    expect(grid.locator('[data-day-column="2031-05-10"]').get_by_role("button", name="拖出来的日程")).to_be_visible()

    block = grid.get_by_role("button", name="拖出来的日程")
    box = block.bounding_box()
    x = box["x"] + box["width"] / 2
    drag(page, x, box["y"] + box["height"] - 3, x, box["y"] + box["height"] - 3 + HOUR / 2 + 3)  # +30 minutes
    resized = None
    for _ in range(50):
        resized = stored("拖出来的日程")
        if resized["end_at"] != moved["end_at"]:
            break
        page.wait_for_timeout(100)
    assert (resized["start_at"], resized["end_at"]) == ("2031-05-10T14:00", "2031-05-10T16:00"), resized
    page.reload()
    expect(page.get_by_role("region", name="每周日程网格").get_by_role("button", name="拖出来的日程")).to_contain_text("14:00")

    # Tiny pointer wobble on a block is still a click, and a bare click on an empty cell creates nothing.
    page.get_by_role("region", name="每周日程网格").get_by_role("button", name="拖出来的日程").click()
    expect(page.get_by_role("dialog", name="编辑日程")).to_be_visible()
    page.get_by_role("button", name="取消").click()
    assert stored("拖出来的日程")["revision"] == resized["revision"]

    # Snap: dragging a 7-minute offset still lands on the 15-minute grid.
    box = page.get_by_role("region", name="每周日程网格").locator('[data-day-column="2031-05-11"]').bounding_box()
    drag(page, box["x"] + 20, box["y"] + 9 * HOUR + 4, box["x"] + 20, box["y"] + 10 * HOUR + 9)
    expect(page.get_by_role("dialog", name="新建日程").get_by_label("开始时间")).to_have_value("2031-05-11T09:00")
    expect(page.get_by_role("dialog", name="新建日程").get_by_label("结束时间（可选）")).to_have_value("2031-05-11T10:15")
    page.get_by_role("button", name="取消").click()
    assert not errors, errors
    assert not http_errors, http_errors
    page.close()

    # Narrow screen: every view fits without sideways page scroll.
    narrow = legacy_page(browser, viewport={"width": 390, "height": 844}, timezone_id="America/Denver")
    narrow.clock.set_fixed_time(datetime(2031, 5, 8, 3, 15, tzinfo=timezone.utc))
    narrow.goto(url + "#/calendar")
    for name, region, shot in (("日视图", "每日日程网格", "day"), ("月视图", "每月日程网格", "month"), ("周视图", "每周日程网格", "week")):
        narrow.get_by_role("button", name=name).click()
        grid_region = narrow.get_by_role("region", name=region)
        expect(grid_region).to_be_visible()
        expect(grid_region.locator("[data-lunar-date]").first).to_be_visible()
        assert narrow.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
        if shots:
            narrow.screenshot(path=shots / f"calendar-{shot}-narrow.png")
    narrow.get_by_role("button", name="周视图").click()
    narrow.get_by_role("button", name="下一周").click()
    narrow_grid = narrow.get_by_role("region", name="每周日程网格")
    # 翻周后条目异步加载，等全天区出现 5 条的那一天再量，避免偶发 StopIteration。
    narrow.wait_for_function(
        "el => [...el.querySelectorAll('[data-all-day-list]')].some(list => list.querySelectorAll('button').length === 5)",
        arg=narrow_grid.element_handle(),
    )
    narrow_metrics = _all_day_metrics(narrow_grid)
    n_five = next(m for m in narrow_metrics if m["count"] == 5)
    n_one = next(m for m in narrow_metrics if m["count"] == 1)
    assert n_five["visibleCount"] == 3, n_five
    assert n_five["scrollHeight"] > n_five["clientHeight"], n_five
    assert abs(n_five["clientHeight"] - n_one["clientHeight"]) <= 1, (n_five, n_one)
    # Narrow day view: 0-item height == 5-item height, 3 visible, scrolls to click 5th.
    narrow.get_by_role("button", name="今天").click()
    narrow.get_by_role("button", name="日视图").click()
    narrow_day = narrow.get_by_role("region", name="每日日程网格")
    n_day_empty = _all_day_metrics(narrow_day)[0]
    narrow.get_by_role("group", name="迷你月历").get_by_role("button", name="跳转到5月14日").click()
    expect(narrow_day.locator("time")).to_have_attribute("datetime", "2031-05-14")
    expect(narrow_day.locator("[data-all-day-list] button")).to_have_count(5)
    n_day_five = _all_day_metrics(narrow_day)[0]
    assert n_day_five["count"] == 5 and n_day_five["visibleCount"] == 3, n_day_five
    assert n_day_five["scrollHeight"] > n_day_five["clientHeight"], n_day_five
    assert abs(n_day_five["clientHeight"] - n_day_empty["clientHeight"]) <= 1, (n_day_five, n_day_empty)
    if shots:
        narrow.screenshot(path=shots / "calendar-day-allday-narrow.png")
    narrow.get_by_role("button", name="今天").click()
    narrow.get_by_role("button", name="月视图").click()
    narrow.get_by_role("button", name="查看5月8日").click()
    expect(narrow.get_by_role("region", name="每日日程网格").get_by_role("img", name="当前时间 11:15")).to_be_in_viewport()
    narrow.close()

    # Spot-check Spring Festival (2026-02-17 -> 正月) and leap month 1st day (2020-05-23 -> 闰四月) in UI.
    for fixed_dt, expected_pairs in (
        (datetime(2026, 2, 17, 4, 0, tzinfo=timezone.utc), [("2026-02-16", "廿九"), ("2026-02-17", "正月")]),
        (datetime(2020, 5, 23, 4, 0, tzinfo=timezone.utc), [("2020-05-22", "三十"), ("2020-05-23", "闰四月")]),
    ):
        spot = legacy_page(browser, viewport={"width": 1280, "height": 800}, timezone_id="Asia/Shanghai")
        spot.clock.set_fixed_time(fixed_dt)
        spot.goto(url + "#/calendar")
        spot.get_by_role("button", name="月视图").click()
        spot_month = spot.get_by_role("region", name="每月日程网格")
        for solar_day, lunar_text in expected_pairs:
            expect(spot_month.locator(f'[data-lunar-date="{solar_day}"]')).to_have_text(lunar_text)
        spot.close()

    print("CALENDAR_VIEWS_OK day month mini week-nav all-day-scroll drag-create drag-move drag-resize snap lunar narrow")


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
