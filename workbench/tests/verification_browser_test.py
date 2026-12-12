"""待核验与卡片动态（#50）：助手回写进收件箱，确认/退回后卡片状态正确，卡片动态显示来源，真实浏览器。

只用 live_server 的临时数据目录和非默认端口。设 VERIFY_TEST_ARTIFACTS 指向目录可保存桌面与窄屏截图。
"""

import os
import re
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

    def api(path, body=None):
        if body is None:
            response = page.request.get(f"{url}{path}")
        else:
            response = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body)
        assert response.ok, response.text()
        return response.json()

    def create(collection, **fields):
        extra = {key: fields.pop(key) for key in ("card_id",) if key in fields}
        return api(f"api/store/{collection}", {"op": "create", "fields": fields, **extra})["item"]

    def card_of(card_id):
        return api(f"api/store/cards?id={card_id}")["item"]

    def report(card_id, **body):
        return api("api/projects/upsert", {"action": "update", "actor": "agent", "id": card_id, **body})["verification"]

    category = create("categories", name="研究", color="mist")["id"]
    card = create("cards", name="论文初稿", category=category, status="in_progress")
    step = create("steps", card_id=card["id"], text="写第二章")
    other = create("cards", name="申报材料", category=category, status="in_progress")

    # 用户自己的一条改动，之后候选确认追加进展，作为动态里「用户」「候选」的来源
    api("api/store/cards", {"op": "update", "id": card["id"], "expected_revision": card["revision"],
                            "fields": {"goal": "月底交初稿"}})
    candidate = create("candidates", summary="导师口头意见", mode="append", goal="结论部分需要补实验")
    api("api/inbox/candidates", {"action": "confirm", "items": [
        {"id": candidate["id"], "expected_revision": candidate["revision"],
         "landing": {"action": "append", "card_id": card["id"]}}]})

    done = report(card["id"], agent="Codex", dispatch_id="DSP-31", session_id="sess-codex-1",
                  add_progress="第二章写完，图表已补齐", status="done",
                  node_updates=[{"id": step["id"], "status": "done"}])
    refused = report(other["id"], agent="Claude", dispatch_id="DSP-32", session_id="sess-claude-2",
                     add_progress="申报表已全部填完", status="done")
    assert card_of(card["id"])["status"] == "in_progress" and card_of(other["id"])["status"] == "in_progress"

    page.get_by_role("link", name=re.compile("^收件箱")).click()
    queue = page.get_by_role("region", name="候选卡")
    expect(queue.get_by_role("button", name="待核验 2")).to_be_visible()
    queue.get_by_role("button", name="待核验 2").click()
    if shots:
        page.screenshot(path=shots / "verification-inbox-desktop.png", full_page=True)

    # 1. 确认：应用到卡片（进展、状态、步骤）
    first = queue.get_by_role("article", name=done["summary"])
    expect(first).to_contain_text("Codex")
    expect(first).to_contain_text("追加进展：第二章写完，图表已补齐")
    expect(first).to_contain_text("卡片状态改为：已完成（现为进行中）")
    expect(first).to_contain_text("步骤「写第二章」改为完成")
    expect(first).to_contain_text("派单 DSP-31 · 来源会话 sess-codex-1")
    first.get_by_role("button", name="确认：应用到行动卡").click()
    expect(queue.get_by_role("article", name=done["summary"])).to_have_count(0)
    after = card_of(card["id"])
    assert after["status"] == "done", after
    assert after["progress"][-1].endswith("[Codex] 第二章写完，图表已补齐"), after["progress"]
    assert api(f"api/store/steps?card_id={card['id']}&id={step['id']}")["item"]["status"] == "done"

    # 2. 退回：不改卡，原因记给助手
    second = queue.get_by_role("article", name=refused["summary"])
    second.get_by_role("button", name="退回", exact=True).click()
    second.get_by_role("textbox", name="退回原因").fill("没有附上填报截图，请补充后再报")
    second.get_by_role("button", name="确认退回").click()
    expect(queue.get_by_role("article", name=refused["summary"])).to_have_count(0)
    untouched = card_of(other["id"])
    assert untouched["status"] == "in_progress" and not untouched["progress"], untouched
    returned = api("api/inbox?state=handled&type=verification")["items"]
    assert sorted(item["state"] for item in returned) == ["confirmed", "returned"], returned
    assert next(item for item in returned if item["state"] == "returned")["verification"]["return_reason"].startswith("没有附上")
    expect(queue.get_by_text("收件箱里没有待处理的条目。")).to_be_visible()

    queue.get_by_role("tab", name="已处理").click()
    expect(queue.get_by_role("article", name=refused["summary"])).to_contain_text("已退回")
    expect(queue.get_by_role("article", name=refused["summary"])).to_contain_text("退回原因：没有附上填报截图")
    expect(queue.get_by_role("article", name=done["summary"])).to_contain_text("已确认")

    # 3. 卡片动态：谁、因为什么、来源
    queue.get_by_role("article", name=done["summary"]).get_by_role("button", name="论文初稿").click()
    page.get_by_role("button", name="动态").click()
    timeline = page.get_by_role("region", name="卡片动态")
    expect(timeline).to_be_visible()
    confirmed = timeline.get_by_role("listitem").filter(has_text="核验通过并应用")
    expect(confirmed).to_have_count(1)
    expect(confirmed).to_contain_text("派单助手 Codex")
    expect(confirmed).to_contain_text("派单 DSP-31 · 来源会话 sess-codex-1 · 经你在收件箱确认")
    expect(confirmed).to_contain_text("状态改为已完成")
    from_candidate = timeline.get_by_role("listitem").filter(has_text="确认的候选卡").filter(has_text="更新了进展")
    expect(timeline.get_by_role("listitem").filter(has_text="确认了候选卡")).to_have_count(1)
    expect(from_candidate).to_have_count(1)
    expect(from_candidate).to_contain_text("来源：候选卡「导师口头意见」")
    expect(timeline.get_by_role("listitem").filter(has_text="提交待核验")).to_have_count(1)
    mine = timeline.get_by_role("listitem").filter(has_text="更新了目标")
    expect(mine).to_contain_text("你")
    if shots:
        page.screenshot(path=shots / "card-activity-desktop.png", full_page=True)
    page.get_by_role("link", name=re.compile("^收件箱")).click()
    queue.get_by_role("tab", name="已处理").click()
    queue.get_by_role("article", name=refused["summary"]).get_by_role("button", name="申报材料").click()
    page.get_by_role("button", name="动态").click()
    returned_row = page.get_by_role("region", name="卡片动态").get_by_role("listitem").filter(has_text="退回待核验")
    expect(returned_row).to_contain_text("原因：没有附上填报截图，请补充后再报")
    expect(returned_row).to_contain_text("退回给 Claude · 来源会话 sess-claude-2")
    expect(page.get_by_role("region", name="卡片动态").get_by_role("listitem").filter(has_text="核验通过")).to_have_count(0)

    # 4. 窄屏不横向溢出
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    page.get_by_role("button", name="动态").click()
    expect(page.get_by_role("region", name="卡片动态")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "card-activity-narrow.png", full_page=True)
    report(card["id"], agent="Codex", session_id="sess-codex-3", add_progress="补充了第三章提纲")
    page.get_by_role("link", name=re.compile("^收件箱")).click()
    expect(page.get_by_role("region", name="候选卡").get_by_role("article", name="补充了第三章提纲")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if shots:
        page.screenshot(path=shots / "verification-inbox-narrow.png", full_page=True)

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("VERIFICATION_OK confirm return card-activity-sources narrow")


def main():
    artifacts = os.environ.get("VERIFY_TEST_ARTIFACTS")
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
