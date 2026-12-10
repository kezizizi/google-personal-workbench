"""收件箱候选一步落地（#49）：三种落地各一条、预选与可改、附件随确认挂上、批量确认与忽略，真实浏览器。

只用 live_server 的临时数据目录和非默认端口。设 INBOX_TEST_ARTIFACTS 指向目录可保存桌面与窄屏截图。
"""

import json
import os
import re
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

    def api(path, body=None):
        if body is None:
            response = page.request.get(f"{url}{path}")
        else:
            response = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body)
        assert response.ok, response.text()
        return response.json()

    def create(collection, **fields):
        return api(f"api/store/{collection}", {"op": "create", "fields": fields})["item"]

    category = create("categories", name="研究", color="mist")["id"]
    card = create("cards", name="论文初稿", category=category)
    create("candidates", summary="周五组会", kind="event", start_at="2031-05-09T10:00",
           end_at="2031-05-09T11:00", location="会议室 A", category=category,
           attachments=["C:/fixture/agenda.pdf", "C:/fixture/draft.docx"])
    create("candidates", summary="整理申报材料", mode="ongoing", background="年度申报", goal="本月提交",
           category=category, attachments=["C:/fixture/申报表.xlsx"])
    create("candidates", summary="论文初稿", mode="append", goal="第二章写完，等导师反馈")
    create("candidates", summary="导师口头意见", mode="append", goal="结论部分需要补实验",
           attachments=["C:/fixture/notes.txt"])
    for index, due in enumerate(("2031-05-12", "2031-05-13", "2031-05-14")):
        create("candidates", summary=f"批量待办{index + 1}", kind="task", due_at=due, category=category)
    create("candidates", summary="缺开始时间的活动", kind="event", category=category)

    # 0. 未确认的候选不出现在看板与日历
    page.get_by_role("link", name="看板", exact=True).click()
    expect(page.get_by_text("论文初稿").first).to_be_visible()
    for title in ("整理申报材料", "周五组会"):
        expect(page.get_by_text(title)).to_have_count(0)
    page.get_by_role("link", name="日历", exact=True).click()
    grid = page.get_by_role("region", name="每周日程网格")
    expect(grid).to_be_visible()
    expect(grid.get_by_role("button", name="周五组会")).to_have_count(0)
    assert api("api/store/calendar-entries")["items"] == []

    page.get_by_role("link", name=re.compile("^收件箱")).click()
    queue = page.get_by_role("region", name="候选卡")
    expect(queue.get_by_role("button", name="候选卡 8")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "inbox-desktop.png", full_page=True)

    # 1. 建为日程：预选「建为日程」并写明理由，取消勾选一个附件后一步确认
    meeting = queue.get_by_role("article", name="周五组会")
    expect(meeting.get_by_role("combobox", name="落地方式")).to_contain_text("建为日程")
    expect(meeting).to_contain_text("建议：有明确开始与结束时间")
    meeting.get_by_role("checkbox", name="draft.docx（随确认挂上）").click()
    meeting.get_by_role("button", name="确认：建为日程").click()
    expect(queue.get_by_role("article", name="周五组会")).to_have_count(0)
    entry = next(item for item in api("api/store/calendar-entries")["items"] if item["title"] == "周五组会")
    assert entry["attachments"] == ["C:/fixture/agenda.pdf"], entry
    assert entry["location"] == "会议室 A", entry
    page.get_by_role("link", name="日历", exact=True).click()
    expect(grid.get_by_role("button", name="周五组会")).to_be_visible()
    page.get_by_role("link", name=re.compile("^收件箱")).click()

    # 2. 建为行动卡：预选「建为行动卡」，附件随卡挂上
    project = queue.get_by_role("article", name="整理申报材料")
    expect(project.get_by_role("combobox", name="落地方式")).to_contain_text("建为行动卡")
    project.get_by_role("button", name="确认：建为行动卡").click()
    expect(queue.get_by_role("article", name="整理申报材料")).to_have_count(0)
    created = next(item for item in api("api/store/cards")["items"] if item["name"] == "整理申报材料")
    assert (created["background"], created["goal"]) == ("年度申报", "本月提交"), created
    on_board = {item["id"]: item for item in api("api/overview")["projects"]}
    assert on_board[created["id"]]["attachments"] == ["C:/fixture/申报表.xlsx"], on_board[created["id"]]
    trail = api(f"api/store/activity?card_id={created['id']}")["items"]
    assert any(row["actor"]["kind"] == "candidate" and row["action"] == "created" for row in trail), trail

    # 3. 追加到某张卡：标题与已有卡同名，预选追加并显示理由
    progress = queue.get_by_role("article", name="论文初稿")
    expect(progress.get_by_role("combobox", name="落地方式")).to_contain_text("追加到某张卡")
    expect(progress.get_by_role("combobox", name="目标行动卡")).to_contain_text("论文初稿")
    expect(progress).to_contain_text("建议：标题与已有行动卡《论文初稿》相近")
    progress.get_by_role("button", name="确认：追加到某张卡").click()
    expect(queue.get_by_role("article", name="论文初稿")).to_have_count(0)
    assert any("第二章写完" in line for line in api(f"api/store/cards?id={card['id']}")["item"]["progress"])

    # 3b. 系统没有把握时没有预选，必须由用户选择；附件随追加挂到所选的卡
    opinion = queue.get_by_role("article", name="导师口头意见")
    expect(opinion.get_by_role("button", name="确认")).to_be_disabled()
    expect(opinion).to_contain_text("没有找到对应的行动卡")
    opinion.get_by_role("combobox", name="落地方式").click()
    page.get_by_role("option", name="追加到某张卡").click()
    opinion.get_by_role("combobox", name="目标行动卡").click()
    page.get_by_role("option", name="论文初稿").click()
    opinion.get_by_role("button", name="确认：追加到某张卡").click()
    expect(queue.get_by_role("article", name="导师口头意见")).to_have_count(0)
    context = api(f"api/store/cards?id={card['id']}")["item"]
    assert len(context["progress"]) == 2, context
    assert api("api/overview")["projects"][0] is not None
    assert "C:/fixture/notes.txt" in {path for item in api("api/overview")["projects"] if item["id"] == card["id"]
                                      for path in item["attachments"]}

    # 4. 批量：确认两条待办，忽略一条；缺开始时间的活动整批确认时单独报错并保留
    for title in ("批量待办1", "批量待办2", "批量待办3", "缺开始时间的活动"):
        queue.get_by_role("article", name=title).get_by_role("checkbox", name=title).click()
    expect(queue.get_by_text("已选 4 项")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "inbox-batch-desktop.png", full_page=True)
    queue.get_by_role("checkbox", name="批量待办3").click()
    queue.get_by_role("button", name="确认所选").click()
    expect(queue.get_by_role("article", name="批量待办1")).to_have_count(0)
    expect(queue.get_by_role("article", name="批量待办2")).to_have_count(0)
    failed = queue.get_by_role("article", name="缺开始时间的活动")
    expect(failed).to_contain_text("活动需要开始时间")
    expect(queue.get_by_role("status").filter(has_text="已确认 2 项，1 项未处理")).to_be_visible()
    titles = {item["title"] for item in api("api/store/calendar-entries")["items"]}
    assert {"批量待办1", "批量待办2"} <= titles and "批量待办3" not in titles and "缺开始时间的活动" not in titles

    expect(queue.get_by_text("已选 1 项")).to_be_visible()  # 报错的条目仍保持选中
    failed.get_by_role("checkbox", name="缺开始时间的活动").click()
    queue.get_by_role("article", name="批量待办3").get_by_role("checkbox", name="批量待办3").click()
    queue.get_by_role("button", name="忽略所选").click()
    expect(queue.get_by_role("article", name="批量待办3")).to_have_count(0)
    assert "批量待办3" not in {item["title"] for item in api("api/store/calendar-entries")["items"]}
    assert not any(item["name"] == "批量待办3" for item in api("api/store/cards")["items"])

    # 5. 已处理里能看到结果，忽略的可以恢复
    queue.get_by_role("tab", name="已处理").click()
    ignored = queue.get_by_role("article", name="批量待办3")
    expect(ignored).to_contain_text("已忽略")
    expect(queue.get_by_role("article", name="周五组会")).to_contain_text("已建为日程")
    ignored.get_by_role("button", name="恢复待处理").click()
    expect(queue.get_by_role("article", name="批量待办3")).to_have_count(0)
    queue.get_by_role("tab", name="待处理").click()
    expect(queue.get_by_role("article", name="批量待办3")).to_be_visible()
    expect(queue.get_by_role("article", name="缺开始时间的活动")).to_be_visible()

    # 6. 窄屏不横向溢出
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(page.get_by_role("region", name="候选卡").get_by_role("article", name="批量待办3")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "inbox-narrow.png", full_page=True)

    # 7. 新会话：单个选择“仅归档”不分析；批量确认为“采集并分析”后显示“等待补分析”和结果（ADR 0040）
    queue.get_by_role("button", name="新会话 3").click()
    review = queue.get_by_role("article", name="示例新会话", exact=True)
    expect(review).to_contain_text("确认为“采集并分析”后，已经保存的消息会补分析；其他选择不会分析这些消息")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    review.get_by_role("button", name="保留仅归档").click()
    expect(review).to_have_count(0)
    expect(page.get_by_role("region", name="新会话补分析")).to_have_count(0)
    queue.get_by_role("checkbox", name="全选新会话").click()
    expect(queue).to_contain_text("已选 2 个会话")
    if shots:
        page.screenshot(path=shots / "inbox-scope-narrow.png", full_page=True)
    queue.get_by_label("批量确认新会话").get_by_role("button", name="采集并分析").click()
    backfill = page.get_by_role("region", name="新会话补分析")
    expect(backfill).to_contain_text("已保存的 3 条消息等待补分析")
    expect(backfill).to_contain_text("补分析失败")  # 隔离实例没有模型：如实显示原因，可重试
    expect(backfill.get_by_role("button", name="重试补分析")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "inbox-backfill-narrow.png", full_page=True)
    page.set_viewport_size({"width": 1440, "height": 960})
    expect(backfill).to_be_visible()
    if shots:
        page.screenshot(path=shots / "inbox-backfill-desktop.png", full_page=True)
    page.reload()
    expect(queue.get_by_role("button", name="新会话 0")).to_be_visible()
    expect(page.get_by_role("region", name="新会话补分析")).to_contain_text("已保存的 3 条消息等待补分析")

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("INBOX_ONE_STEP_OK entry card append preselect-and-change attachments batch ignore-restore narrow")


def main():
    artifacts = os.environ.get("INBOX_TEST_ARTIFACTS")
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
        names = {"fixture-new": "示例新会话", "fixture-two": "示例新会话二", "fixture-three": "示例新会话三"}
        pending.write_text(json.dumps({sid: {"username": sid, "chat": name, "is_group": True}
                                       for sid, name in names.items()}, ensure_ascii=False), encoding="utf-8")
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        for index, (sid, count) in enumerate((("fixture-new", 1), ("fixture-two", 1), ("fixture-three", 2)), start=1):
            rows = [f"[{now}] 张三: 示例消息{number}" for number in range(count)]
            (pending.parent / f"20300101_isolated_{index}.json").write_text(json.dumps({
                "window": {"end": f"{now}:00"}, "result": {"chat": sid, "ok": True, "count": count, "messages": rows}},
                ensure_ascii=False), encoding="utf-8")
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", shots)
        browser.close()


if __name__ == "__main__":
    main()
