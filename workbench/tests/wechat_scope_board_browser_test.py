"""助手引导的采集范围（#78，ADR-0044）：全新安装从入口走完整条流程，桌面与窄屏，真实浏览器 + 假模型脚本 + 假会话文件。

假会话文件（WORKBENCH_FAKE_WECHAT_SESSIONS）与假模型脚本（WORKBENCH_FAKE_MODEL_SCRIPT）只在测试模式生效，
不读本机微信、不调用任何真实模型；只用 live_server 的临时数据目录和非默认端口。
设 SCOPE_TEST_ARTIFACTS 指向目录可保存截图。
"""

import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server
from workspace_temp import temp_directory

SENTINEL = "哨兵消息正文甲乙丙"
NOW = time.time()
SESSIONS = [
    {"username": "g-course@chatroom", "chat": "示例课程群", "is_group": True, "timestamp": NOW - 60,
     "message_count": 40, "last_msg": SENTINEL},
    {"username": "g-food@chatroom", "chat": "示例外卖福利群", "is_group": True, "timestamp": NOW - 3600,
     "message_count": 300, "last_msg": SENTINEL},
    {"username": "p-friend", "chat": "示例朋友", "is_group": False, "timestamp": NOW - 86400, "message_count": 7},
    {"username": "g-lab@chatroom", "chat": "示例实验室群", "is_group": True, "timestamp": NOW - 7200, "message_count": 55},
]
# 助手按“最近活跃”排序后的编号：课程群 s1、外卖福利群 s2、实验室群 s3、朋友 s4。
CLASSIFICATION = {
    "sessions": [
        {"id": "s1", "column": "collect", "reason": "课程通知，你是助教"},
        {"id": "s2", "column": "exclude", "reason": "外卖福利推送"},
        {"id": "s3", "column": "collect", "reason": "实验室事务"},
        {"id": "s4", "column": "archive_only", "reason": "私聊，先留存"},
    ],
    "keywords": [{"pattern": "外卖|福利群", "reason": "促销类群聊"}],
}
DRAFT = "模型草稿：示例课程助教，同时在示例实验室工作。"
MY_IDENTITY = "示例课程助教，示例实验室成员。"


def shot(page, shots, name):
    if shots:
        page.screenshot(path=shots / name, animations="disabled")


def check(browser, url, shots, viewport, tag):
    page = browser.new_page(viewport=viewport, timezone_id="Asia/Shanghai")
    errors, http_errors, scope_posts = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
            if response.status >= 400 else None)
    page.on("request", lambda request: scope_posts.append(request.post_data_json)
            if request.url.endswith("/api/wechat/scope") and request.method == "POST" else None)
    page.goto(url)
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    def api(path, body=None):
        response = (page.request.get(f"{url}{path}") if body is None
                    else page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body))
        assert response.ok, response.text()
        return response.json()

    api("api/setup/complete", {})
    page.goto(f"{url}#/settings")
    page.reload()

    # 全新安装：只有一个入口，没有 0 行的规则表，高级规则默认折叠。
    entry = page.get_by_role("button", name="让助手帮我设置")
    expect(entry).to_be_visible()
    expect(page.get_by_role("button", name="高级规则")).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_text("管理规则")).to_have_count(0)
    expect(page.get_by_role("button", name="撤销最近一次应用")).to_have_count(0)
    shot(page, shots, f"{tag}-1-entry.png")

    entry.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="开始只读扫描").click()
    expect(dialog.get_by_text("将发送这 4 个会话的名称、类型、最近活跃时间和消息条数给模型，不含聊天内容。")).to_be_visible()
    actions = lambda: [post["action"] for post in scope_posts if post["action"] != "status"]  # noqa: E731
    assert actions() == ["scan"], scope_posts  # 同意之前没有任何别的请求（没有身份草稿、没有分类）
    assert SENTINEL not in dialog.inner_text()
    shot(page, shots, f"{tag}-2-disclosure.png")

    dialog.get_by_role("button", name="同意并发送").click()
    editor = dialog.get_by_role("textbox", name="身份档案")
    expect(editor).to_have_value(DRAFT, timeout=15000)
    assert api("api/identity-profile")["text"] == ""  # 确认之前不写入
    shot(page, shots, f"{tag}-3-identity.png")
    editor.fill(MY_IDENTITY)
    dialog.get_by_role("button", name="确认并保存身份").click()

    collect = dialog.get_by_role("region", name="采集并分析")
    archive = dialog.get_by_role("region", name="仅归档")
    exclude = dialog.get_by_role("region", name="不采集")
    expect(collect).to_be_visible(timeout=15000)
    assert api("api/identity-profile")["text"] == MY_IDENTITY
    count = lambda column: dialog.get_by_test_id(f"count-{column}")  # noqa: E731
    expect(count("collect")).to_have_text("2")
    expect(count("archive_only")).to_have_text("1")
    expect(count("exclude")).to_have_text("1")
    expect(collect.get_by_text("课程通知，你是助教")).to_be_visible()
    shot(page, shots, f"{tag}-4-board.png")

    # 「移到…」菜单（不依赖拖拽）：键盘也能操作。
    mover = dialog.get_by_role("combobox", name="移动「示例朋友」")
    mover.focus()
    page.keyboard.press("Enter")
    page.get_by_role("option", name="采集并分析").click()
    expect(count("collect")).to_have_text("3")
    expect(count("archive_only")).to_have_text("0")
    expect(collect.get_by_text("示例朋友")).to_be_visible()

    # 搜索与计数
    dialog.get_by_role("textbox", name="搜索会话").fill("实验室")
    expect(count("collect")).to_have_text("1/3")
    expect(dialog.get_by_text("示例课程群")).to_have_count(0)
    dialog.get_by_role("textbox", name="搜索会话").fill("")

    # 多选批量移动
    dialog.get_by_role("checkbox", name="示例课程群").click()
    dialog.get_by_role("checkbox", name="示例实验室群").click()
    expect(dialog.get_by_text("已选 2 个")).to_be_visible()
    dialog.get_by_role("combobox", name="把所选会话移到…").click()
    page.get_by_role("option", name="仅归档").click()
    expect(count("archive_only")).to_have_text("2")
    expect(count("collect")).to_have_text("1")

    # 拖动
    if viewport["width"] >= 1024:
        dialog.locator('[data-session="g-lab@chatroom"]').drag_to(collect)
        expect(count("collect")).to_have_text("2")
        expect(count("archive_only")).to_have_text("1")
    else:
        mover = dialog.get_by_role("combobox", name="移动「示例实验室群」")
        mover.click()
        page.get_by_role("option", name="采集并分析").click()
        expect(count("collect")).to_have_text("2")
    dialog.get_by_role("combobox", name="移动「示例课程群」").click()
    page.get_by_role("option", name="采集并分析").click()
    expect(count("collect")).to_have_text("3")
    expect(count("archive_only")).to_have_text("0")

    # 关键词建议：接受后命中的会话在「不采集」，并存一条关键词规则。
    suggestions = dialog.get_by_role("region", name="屏蔽关键词建议")
    expect(suggestions.get_by_text("命中 1 个：示例外卖福利群")).to_be_visible()
    suggestions.scroll_into_view_if_needed()
    shot(page, shots, f"{tag}-5-board-moved.png")
    suggestions.get_by_role("button", name="接受并移到不采集").click()
    expect(suggestions.get_by_text("已接受")).to_be_visible()
    expect(exclude.get_by_text("示例外卖福利群")).to_be_visible()
    # 用户又把命中的会话挪进「采集并分析」：这条建议立刻不再推荐。
    dialog.get_by_role("combobox", name="移动「示例外卖福利群」").click()
    page.get_by_role("option", name="采集并分析").click()
    expect(dialog.get_by_role("region", name="屏蔽关键词建议")).to_have_count(0)
    dialog.get_by_role("combobox", name="移动「示例外卖福利群」").click()
    page.get_by_role("option", name="不采集").click()
    expect(dialog.get_by_role("region", name="屏蔽关键词建议").get_by_text("已接受")).to_be_visible()

    dialog.get_by_role("button", name="应用", exact=True).click()
    expect(dialog.get_by_text("已写入 4 个会话的规则，另有 1 条关键词规则")).to_be_visible(timeout=15000)
    shot(page, shots, f"{tag}-6-applied.png")
    dialog.get_by_role("button", name="完成").click()

    setup = api("api/setup")
    filters = setup["wechat_filters"] if "wechat_filters" in setup else next(
        value for value in setup.values() if isinstance(value, dict) and "wechat_filters" in value)["wechat_filters"]
    by_id = {rule["value"]: rule["action"] for rule in filters["rules"] if rule["match"] == "id"}
    assert by_id == {"g-course@chatroom": "collect", "g-food@chatroom": "exclude",
                     "g-lab@chatroom": "collect", "p-friend": "collect"}, by_id
    assert [(r["value"], r["action"]) for r in filters["rules"] if r["match"] == "keyword"] == [("外卖|福利群", "exclude")]
    assert actions() == ["scan", "identity", "confirm_identity", "classify", "apply"], scope_posts

    # 高级规则里仍能看到这些规则；撤销最近一次应用。
    page.get_by_role("button", name="高级规则").click()
    expect(page.get_by_role("button", name="管理规则（5）")).to_be_visible()
    undo = page.get_by_role("button", name="撤销最近一次应用")
    undo.click()
    expect(page.get_by_text("已撤销最近一次助手设置")).to_be_visible()
    expect(page.get_by_role("button", name="撤销最近一次应用")).to_have_count(0)
    expect(page.get_by_role("button", name="管理规则（0）")).to_be_visible()

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()


def main():
    shots = Path(os.environ["SCOPE_TEST_ARTIFACTS"]) if os.environ.get("SCOPE_TEST_ARTIFACTS") else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for tag, viewport in (("desktop", {"width": 1440, "height": 960}), ("narrow", {"width": 390, "height": 844})):
                with temp_directory() as scratch:
                    scratch = Path(scratch)
                    (scratch / "sessions.json").write_text(json.dumps(SESSIONS, ensure_ascii=False), encoding="utf-8")
                    (scratch / "model.json").write_text(json.dumps(
                        [{"text": DRAFT}, {"text": json.dumps(CLASSIFICATION, ensure_ascii=False)}], ensure_ascii=False),
                        encoding="utf-8")
                    os.environ["WORKBENCH_FAKE_WECHAT_SESSIONS"] = str(scratch / "sessions.json")
                    os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(scratch / "model.json")
                    try:
                        with live_server() as (port, _data, _scratch):
                            check(browser, f"http://127.0.0.1:{port}/", shots, viewport, tag)
                    finally:
                        os.environ.pop("WORKBENCH_FAKE_WECHAT_SESSIONS", None)
                        os.environ.pop("WORKBENCH_FAKE_MODEL_SCRIPT", None)
        finally:
            browser.close()
    print("wechat scope board browser test passed")


if __name__ == "__main__":
    sys.exit(main())
