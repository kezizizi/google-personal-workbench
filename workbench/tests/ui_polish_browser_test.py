"""End-to-end browser tests for #83 UI polish (desktop & narrow viewports)."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402


def _shot(page, shots: Path | None, name: str):
    if shots:
        page.screenshot(path=str(shots / f"{name}.png"), full_page=False)


def check(browser, url: str, shots: Path | None = None):
    page = browser.new_page(viewport={"width": 1280, "height": 800}, timezone_id="Asia/Shanghai")
    page.clock.set_fixed_time(datetime(2031, 5, 8, 9, 0, tzinfo=timezone.utc))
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

    # 1. Seed 8 upcoming entries for overview list height + overdue todos + undated todo
    for idx in range(1, 9):
        create("calendar-entries", kind="event", title=f"近期活动{idx}",
               start_at=f"2031-05-{8 + (idx % 3):02d}T{9 + idx:02d}:00",
               end_at=f"2031-05-{8 + (idx % 3):02d}T{10 + idx:02d}:00")
    for idx in range(1, 9):
        create("calendar-entries", kind="event", title=f"全天事项{idx}",
               start_at="2031-05-08", end_at="2031-05-09")

    overdue_old = create("calendar-entries", kind="todo", title="逾期五天待办", due_at="2031-05-03")
    overdue_new = create("calendar-entries", kind="todo", title="逾期二天待办", due_at="2031-05-06")
    create("calendar-entries", kind="todo", title="已完成旧待办", due_at="2031-05-01", status="done")
    create("calendar-entries", kind="todo", title="无日期待办")

    # Reload board to see seeded items
    page.reload()
    _shot(page, shots, "01-board-desktop")

    # Verify Item 2: Board 近期日程事务 shows at least 5 items and scrolls when 8 items
    recent_list = page.get_by_role("region", name="近期日程事务列表")
    expect(recent_list).to_be_visible()
    dims = recent_list.evaluate("""el => {
        const rect = el.getBoundingClientRect();
        const cards = [...el.querySelectorAll('article')];
        const visibleCount = cards.filter(c => c.getBoundingClientRect().bottom <= rect.bottom + 2).length;
        return { scrollHeight: el.scrollHeight, clientHeight: el.clientHeight, cards: cards.length, visibleCount };
    }""")
    assert dims["cards"] >= 8, dims
    assert dims["visibleCount"] >= 5, f"Expected at least 5 visible cards: {dims}"
    assert dims["scrollHeight"] > dims["clientHeight"], f"Expected 8-item list to scroll: {dims}"

    # Verify Item 1: CalendarEntryDialog quick time buttons & offsets
    page.get_by_role("link", name="日历", exact=True).click()
    page.get_by_role("button", name="新建日程").click()
    dialog = page.get_by_role("dialog", name="新建日程")
    expect(dialog).to_be_visible()

    dialog.get_by_role("group", name="开始常用时间").get_by_role("button", name="14:00").click()
    expect(dialog.get_by_label("开始时间")).to_have_value("2031-05-08T14:00")
    dialog.get_by_role("button", name="+1 小时").click()
    expect(dialog.get_by_label("结束时间（可选）")).to_have_value("2031-05-08T15:00")
    dialog.get_by_role("group", name="结束常用时间").get_by_role("button", name="18:00").click()
    expect(dialog.get_by_label("结束时间（可选）")).to_have_value("2031-05-08T18:00")

    # Manual input still works
    dialog.get_by_label("开始时间").fill("2031-05-08T09:30")
    expect(dialog.get_by_label("开始时间")).to_have_value("2031-05-08T09:30")

    # Todo due time quick-pick
    dialog.get_by_role("combobox", name="类型").click()
    page.get_by_role("option", name="待办").click()
    dialog.get_by_role("group", name="截止常用时间").get_by_role("button", name="10:00").click()
    expect(dialog.get_by_label("截止时间（可选）")).to_have_value("10:00")
    _shot(page, shots, "02-dialog-desktop")
    dialog.get_by_role("button", name="取消").click()

    # Verify Item 2 (AllDayCell): fixed 3-item height across days and scrolls when >3 items
    all_day_box = page.locator("[data-all-day-list]").filter(has_text="全天事项1").first.evaluate("""el => {
        const rect = el.getBoundingClientRect();
        const items = [...el.querySelectorAll('button')];
        const visibleCount = items.filter(b => b.getBoundingClientRect().bottom <= rect.bottom + 2).length;
        return { scrollHeight: el.scrollHeight, clientHeight: el.clientHeight, visibleCount };
    }""")
    assert all_day_box["visibleCount"] == 3, f"AllDayCell should show exactly 3 items: {all_day_box}"
    assert all_day_box["scrollHeight"] > all_day_box["clientHeight"], all_day_box

    # Verify Item 3: Overdue todos above undated todos, sorted oldest first, with days, hidden when empty
    overdue_region = page.get_by_label("逾期的待办")
    undated_region = page.get_by_label("无截止日期的待办")
    expect(overdue_region).to_be_visible()
    expect(undated_region).to_be_visible()
    assert overdue_region.bounding_box()["y"] < undated_region.bounding_box()["y"]
    overdue_texts = overdue_region.locator("button").all_inner_texts()
    assert len(overdue_texts) == 2, overdue_texts
    assert "逾期五天待办" in overdue_texts[0] and "逾期 5 天" in overdue_texts[0]
    assert "逾期二天待办" in overdue_texts[1] and "逾期 2 天" in overdue_texts[1]
    _shot(page, shots, "03-calendar-overdue-desktop")

    # Complete both overdue todos -> overdue block disappears
    for item in (overdue_old, overdue_new):
        resp = page.request.post(f"{url}api/store/calendar-entries", headers={"X-CSRF-Token": csrf},
                                 data={"op": "update", "id": item["id"], "expected_revision": item["revision"],
                                       "fields": {"status": "done"}})
        assert resp.ok, resp.text()
    page.reload()
    expect(page.get_by_label("逾期的待办")).to_have_count(0)

    # Verify Item 4: Inbox new session -> handled
    page.get_by_role("link", name="收件箱").click()
    expect(page.get_by_text("示例新会话甲")).to_be_visible()
    card = page.get_by_role("article", name="示例新会话甲")
    card.get_by_role("button", name="采集并分析").click()
    expect(page.get_by_role("article", name="示例新会话甲")).to_have_count(0)
    page.get_by_role("tab", name="已处理").click()
    expect(page.get_by_text("示例新会话甲")).to_be_visible()
    expect(page.get_by_role("article", name="示例新会话甲").get_by_text("采集并分析")).to_be_visible()
    _shot(page, shots, "04-inbox-handled-desktop")

    # Verify Item 5: Settings single session removal without affecting sibling
    sessions_state = [
        {"id": "g-a", "name": "测试群一", "kind": "group", "action": "collect", "reason": "由规则「测试群」采集（关键词）", "source": "rule"},
        {"id": "g-b", "name": "测试群二", "kind": "group", "action": "collect", "reason": "由规则「测试群」采集（关键词）", "source": "rule"},
    ]

    def handle_sessions(route):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"sessions": sessions_state, "counts": {"collect": 2, "archive_only": 0, "exclude": 0}, "total": 2}))

    page.route("**/api/wechat/sessions", handle_sessions)
    page.goto(f"{url}#/settings/messages")
    page.get_by_role("button", name="高级规则").click()
    page.get_by_role("button", name="读取近期微信会话").click()
    expect(page.get_by_text("测试群一")).to_be_visible()
    expect(page.get_by_text("测试群二")).to_be_visible()

    # Mock next reload after removal so we verify the state persisted & UI updates cleanly
    sessions_state[0] = {"id": "g-a", "name": "测试群一", "kind": "group", "action": "archive_only", "reason": "已从规则移除，待确认", "source": "pending"}
    page.get_by_role("button", name="移除 测试群一").click()
    expect(page.get_by_text("已从规则移除，待确认")).to_be_visible()
    expect(page.get_by_text("由规则「测试群」采集（关键词）")).to_have_count(1)
    _shot(page, shots, "05-settings-remove-desktop")

    # Narrow viewport check (390x844)
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("link", name="日历", exact=True).click()
    page.get_by_role("button", name="新建日程").click()
    narrow_dialog = page.get_by_role("dialog", name="新建日程")
    expect(narrow_dialog).to_be_visible()
    narrow_dialog.get_by_role("group", name="开始常用时间").get_by_role("button", name="09:00").click()
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
    assert not overflow, "Horizontal overflow on narrow viewport"
    _shot(page, shots, "06-dialog-narrow")
    narrow_dialog.get_by_role("button", name="取消").click()

    assert not errors, f"Console/page errors: {errors}"
    assert not http_errors, f"HTTP errors: {http_errors}"
    page.close()


def main():
    artifacts = os.environ.get("UI_POLISH_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with live_server() as (port, data_dir, _), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from config import DATA_DIR, WECHAT_DIR
        from onboarding import update_settings

        assert DATA_DIR == data_dir
        update_settings(complete=True, time_zone="Asia/Shanghai")
        pending = WECHAT_DIR / "_archive_only" / "pending_sessions.json"
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(json.dumps({
            "s-inbox-1": {"username": "s-inbox-1", "chat": "示例新会话甲", "is_group": True},
            "s-inbox-2": {"username": "s-inbox-2", "chat": "示例新会话乙", "is_group": False},
        }, ensure_ascii=False), encoding="utf-8")

        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", shots)
        browser.close()


if __name__ == "__main__":
    main()
