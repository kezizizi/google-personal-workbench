"""命令面板与提议卡（#59），真实浏览器 + 假模型脚本。

假模型脚本（WORKBENCH_FAKE_MODEL_SCRIPT）只在测试模式生效，不调用任何真实模型或网络；
只用 live_server 的临时数据目录和非默认端口。设 PALETTE_TEST_ARTIFACTS 指向目录可保存截图。
"""

import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page
from workspace_temp import temp_directory


def script_replies():
    def calls(*items):
        return {"tool_calls": [{"name": name, "arguments": args} for name, args in items]}
    return [
        # 1. “这张卡”：不写 card_id，由当前打开的卡片解析
        calls(("update_card", {"add_progress": "写完第二章", "reason": "你说第二章写完了"})), {"text": "我给出了一张进展提议。"},
        # 2. 日程提议（用户修改后应用）与记忆提议（用户拒绝）
        calls(("upsert_schedule", {"action": "create", "name": "组会", "kind": "event",
                                   "start_at": "2031-05-14T15:00", "end_at": "2031-05-14T16:00", "reason": "每周组会"}),
              ("save_memory", {"content": "组会都排在周三下午", "reason": "这是第二次提到"})), {"text": "日程和记忆各一张提议。"},
        # 3. 面板关闭时没答复的提议
        calls(("update_card", {"card_id": "current", "add_progress": "没来得及答复的进展"})), {"text": "再给一张。"},
        # 4. 身份档案起草先问用户，再生成待确认的提议。
        {"text": "大家怎么称呼你？"},
        calls(("save_identity_profile", {"text": "示例同学，示例实验室组员。",
                                          "reason": "根据你贴的本人消息"})), {"text": "请确认这份档案提议。"},
    ]


def check(browser, url, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
    errors, http_errors, chats = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
            if response.status >= 400 else None)
    page.on("request", lambda request: chats.append(request.post_data_json)
            if request.url.endswith("/api/llm/chat") and request.method == "POST" else None)
    page.goto(url)
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    def api(path, body=None):
        if body is None:
            response = page.request.get(f"{url}{path}")
        else:
            response = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body)
        assert response.ok, response.text()
        return response.json()

    # Fresh Settings before there are cards, proposals or identity data.
    api("api/setup/complete", {})
    page.goto(f"{url}#/settings")
    page.reload()
    expect(page.get_by_role("tab", name="旧数据迁移")).to_have_count(0)
    identity_tab = page.get_by_role("tab", name="身份档案")
    identity_tab.click()
    expect(identity_tab).to_have_attribute("aria-selected", "true")
    editor = page.get_by_role("textbox", name="身份档案")
    expect(editor).to_have_value("")
    expect(page.get_by_role("textbox")).to_have_count(1)
    expect(page.get_by_text("0 / 500 字")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "identity-desktop.png", animations="disabled")
        page.set_viewport_size({"width": 390, "height": 800})
        page.screenshot(path=shots / "identity-narrow.png", animations="disabled")
        page.set_viewport_size({"width": 1440, "height": 960})

    card = api("api/store/cards", {"op": "create", "fields": {"name": "论文初稿"}})["item"]
    other = api("api/store/cards", {"op": "create", "fields": {"name": "报销"}})["item"]

    def progress(card_id):
        project = next(item for item in api("api/overview")["projects"] if item["id"] == card_id)
        return json.dumps(project.get("completed") or [], ensure_ascii=False)

    palette = page.get_by_role("dialog", name="命令面板")

    def ask(text):
        palette.get_by_role("textbox", name="消息").fill(text)
        palette.get_by_role("button", name="发送").click()

    # 1. 全局快捷键在任何页面唤出；提问附带上下文；“这张卡”按打开的卡片解析
    page.goto(f"{url}#/card/{card['id']}")
    page.reload()
    expect(page.get_by_role("heading", name="论文初稿").first).to_be_visible()
    page.keyboard.press("Control+k")
    expect(palette).to_be_visible()
    ask("这张卡第二章写完了")
    proposal = palette.get_by_role("region", name=re.compile("^提议：更新行动卡「论文初稿」"))
    expect(proposal).to_be_visible()
    expect(proposal).to_contain_text("理由：你说第二章写完了")
    context = chats[0]["context"]
    assert (context["view"], context["card_id"]) == ("board", card["id"]), context
    assert "写完第二章" not in progress(card["id"]), "提议不应写入数据"
    if shots:
        page.screenshot(path=shots / "palette-proposal.png")
    proposal.get_by_role("button", name="应用", exact=True).click()
    expect(proposal).to_contain_text("已应用")
    assert "写完第二章" in progress(card["id"])
    assert "写完第二章" not in progress(other["id"])

    # 2. 修改后应用日程提议；拒绝记忆提议
    ask("下周三下午三点组会，每周重复")
    schedule = palette.get_by_role("region", name=re.compile("^提议：新建日程「组会」"))
    memory = palette.get_by_role("region", name=re.compile("^提议：提议写入全局派单偏好：组会都排在周三下午"))
    expect(schedule).to_be_visible()
    expect(memory).to_be_visible()
    assert api("api/store/calendar-entries")["items"] == []
    schedule.get_by_role("button", name="修改", exact=True).click()
    schedule.get_by_role("textbox", name="名称").fill("课题组周会")
    schedule.get_by_role("button", name="应用修改").click()
    expect(schedule).to_contain_text("已应用")
    assert [item["title"] for item in api("api/store/calendar-entries")["items"]] == ["课题组周会"]
    memory.get_by_role("button", name="不要").click()
    expect(memory).to_contain_text("已拒绝")
    assert api("api/memory")["content"].strip() == ""

    # 3. 关闭面板时没答复的提议进收件箱，不改数据
    ask("再记一笔")
    expect(palette.get_by_role("region", name=re.compile("没来得及答复"))).to_be_visible()
    page.keyboard.press("Escape")
    expect(palette).to_have_count(0)
    assert "没来得及答复" not in progress(card["id"])
    page.get_by_role("link", name=re.compile("^收件箱")).click()
    queue = page.get_by_role("region", name="候选卡")
    expect(queue.get_by_role("button", name=re.compile("^未答复提议 1"))).to_be_visible(timeout=10000)
    left = queue.get_by_role("region", name=re.compile("^提议：更新行动卡「论文初稿」"))
    expect(left).to_be_visible()
    if shots:
        page.screenshot(path=shots / "inbox-proposal.png", full_page=True)
    left.get_by_role("button", name="应用", exact=True).click()
    expect(left).to_have_count(0)
    assert "没来得及答复" in progress(card["id"])

    # 4. 再次唤出（日历页），上下文带日历区间；Ctrl+K 再按一次收起
    page.get_by_role("link", name="日历", exact=True).click()
    page.keyboard.press("Control+k")
    expect(palette).to_be_visible()
    page.keyboard.press("Control+k")
    expect(palette).to_have_count(0)
    page.goto(f"{url}#/settings")
    page.get_by_role("tab", name="身份档案").click()
    page.set_viewport_size({"width": 390, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    editor.fill("甲" * 501)
    expect(page.get_by_role("button", name="保存档案")).to_be_disabled()
    expect(page.get_by_text("请缩短至 500 字以内")).to_be_visible()
    editor.fill("示例实验室协调员")
    page.get_by_role("button", name="保存档案").click()
    expect(page.get_by_text("档案已保存", exact=True)).to_be_visible()
    page.reload()
    page.get_by_role("tab", name="身份档案").click()
    expect(editor).to_have_value("示例实验室协调员")
    page.get_by_role("button", name="命令面板").click()
    palette.get_by_role("button", name="起草身份档案").click()
    expect(palette.get_by_text("大家怎么称呼你？")).to_be_visible()
    ask("别人叫我示例同学。本人消息：我来确认时间。")
    identity = palette.get_by_role("region", name="提议：保存身份档案")
    draft = identity.get_by_role("textbox", name="身份档案")
    expect(draft).to_have_value("示例同学，示例实验室组员。")
    assert api("api/identity-profile")["text"] == "示例实验室协调员"
    draft.fill("甲" * 501)
    expect(identity.get_by_role("button", name="应用", exact=True)).to_be_disabled()
    draft.fill("示例同学，示例实验室协调员。")
    apply_identity = identity.get_by_role("button", name="应用", exact=True)
    if shots:
        apply_identity.scroll_into_view_if_needed()
        expect(apply_identity).to_be_in_viewport()
        page.screenshot(path=shots / "identity-proposal-narrow.png", animations="disabled")
    apply_identity.click()
    expect(identity).to_contain_text("已应用")
    expect(identity.get_by_text("示例同学，示例实验室协调员。")).to_be_visible()
    page.keyboard.press("Escape")
    expect(editor).to_have_value("示例同学，示例实验室协调员。")
    assert not errors, errors
    assert not [item for item in http_errors if "/api/llm/chat/history" not in item], http_errors
    page.close()


def main():
    shots = Path(os.environ["PALETTE_TEST_ARTIFACTS"]) if os.environ.get("PALETTE_TEST_ARTIFACTS") else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with temp_directory() as scratch:
        script = Path(scratch) / "fake-model.json"
        script.write_text(json.dumps(script_replies(), ensure_ascii=False), encoding="utf-8")
        os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(script)
        try:
            with live_server() as (port, _data, _scratch), sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                try:
                    check(browser, f"http://127.0.0.1:{port}/", shots)
                finally:
                    browser.close()
        finally:
            os.environ.pop("WORKBENCH_FAKE_MODEL_SCRIPT", None)
    print("command palette browser test passed")


if __name__ == "__main__":
    sys.exit(main())
