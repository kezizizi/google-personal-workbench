#!/usr/bin/env python3
"""Browser acceptance for issue #142: global overlays (daily brief, command palette, setup wizard, Toast) in the new shell.

Chat uses WORKBENCH_FAKE_MODEL_SCRIPT (test mode only, no external service). Each live_server has its own temp data dir.
Set OVERLAYS_TEST_ARTIFACTS to a directory to keep screenshots.
"""

import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server
from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
SHELL_NEXT = "localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({shell: 'next', calendar: 'next', board:'legacy',card:'legacy',dispatch:'legacy',inbox:'legacy',settings:'legacy'}))"

LEGACY_ALL = "localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({shell:'legacy',calendar:'legacy',board:'legacy',card:'legacy',dispatch:'legacy',inbox:'legacy',settings:'legacy'}))"


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    from onboarding import update_settings
    import store_fixtures
    update_settings(complete=True)
    store_fixtures.seed(projects={"projects": [{
        "id": "CARD-OVERLAY-1", "name": "浮层验收卡", "category": "workbench", "status": "in_progress",
        "next_actions": ["核对浮层"], "action_graph": {"version": 1, "nodes": [], "edges": []}}]})
    store_fixtures.default_store().close()


def _page(browser, base, shots_name=None, width=1440, height=900, next_shell=True):
    ctx = browser.new_context(viewport={"width": width, "height": height}, timezone_id="Asia/Shanghai")
    ctx.add_init_script(SHELL_NEXT if next_shell else LEGACY_ALL)
    page = ctx.new_page()
    errors, http_errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    return ctx, page, errors, http_errors


def _no_overflow(page, label):
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0, f"{label} overflows"


def check_overlays(browser, base, shots):
    ctx, page, errors, http_errors = _page(browser, base)
    page.goto(base + "#/")
    expect(page.locator(".ui-shell-next")).to_have_count(1)

    # --- 每日简报抽屉：打开、刷新、Esc 关闭并归还焦点
    trigger = page.get_by_role("button", name="每日简报")
    trigger.click()
    drawer = page.locator("dialog.next-drawer[open]")
    expect(drawer).to_have_count(1)
    expect(drawer.get_by_role("heading", name="每日简报")).to_be_visible()
    expect(drawer).to_have_attribute("data-feature", re.compile("SHELL-03.01"))
    if shots:
        page.screenshot(path=shots / "brief-desktop.png")
    refresh = drawer.get_by_role("button", name=re.compile("手动刷新|正在生成"))
    refresh.click()
    expect(drawer.get_by_role("button", name="手动刷新")).to_be_visible(timeout=15000)
    expect(drawer.get_by_text(re.compile("基于当前行动卡"))).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_have_count(0)
    expect(trigger).to_be_focused()

    # 关闭按钮也能关
    trigger.click()
    page.locator("dialog.next-drawer[open]").get_by_role("button", name="关闭", exact=True).click()
    expect(page.locator("dialog[open]")).to_have_count(0)
    expect(trigger).to_be_focused()

    # --- 命令面板：Ctrl+K 打开、发送（mock 模型）、清空、再按 Ctrl+K 收起
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    expect(palette).to_be_visible()
    expect(palette).to_have_class(re.compile("next-modal-dialog"))
    expect(palette.get_by_text("模型未配置").or_(palette.locator(".next-inbox-tag").first)).to_be_visible()
    send = palette.get_by_role("button", name="发送")
    expect(send).to_be_disabled()
    palette.get_by_role("textbox", name="消息").fill("你好")
    send.click()
    expect(palette.get_by_text("好的，我记下了。")).to_be_visible(timeout=15000)
    if shots:
        page.screenshot(path=shots / "palette-desktop.png")
    palette.get_by_role("button", name="清空对话").click()
    expect(palette.get_by_text("直接说想做的事")).to_be_visible()
    page.keyboard.press("Control+k")
    expect(palette).to_have_count(0)

    # --- 疑点 8：已有弹窗或抽屉时 Ctrl+K 不叠出命令面板
    page.goto(base + "#/calendar")
    page.get_by_role("button", name="新建日程").click()
    entry = page.locator("dialog[open]")
    expect(entry).to_have_count(1)
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="命令面板")).to_have_count(0)
    expect(page.locator("dialog[open]")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(page.locator("dialog[open]")).to_have_count(0)
    page.get_by_role("button", name="每日简报").click()
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="命令面板")).to_have_count(0)
    expect(page.locator("dialog.next-drawer[open]")).to_have_count(1)
    page.keyboard.press("Escape")

    # --- 疑点 7：快捷指令按页面显示
    def shortcuts(route, tab=None):
        page.goto(base + route)
        page.reload()
        expect(page.get_by_role("navigation", name="工作台区域")).to_be_visible()
        if tab:
            page.get_by_role("tab", name=tab).click()
        page.keyboard.press("Control+k")
        dialog = page.get_by_role("dialog", name="命令面板")
        expect(dialog).to_be_visible()
        got = (dialog.get_by_role("button", name="起草身份档案").count(), dialog.get_by_role("button", name="设置微信采集范围").count())
        page.keyboard.press("Control+k")
        expect(dialog).to_have_count(0)
        return got

    assert shortcuts("#/") == (0, 0)
    assert shortcuts("#/calendar") == (0, 0)
    assert shortcuts("#/dispatch") == (0, 0)
    assert shortcuts("#/inbox") == (0, 1)
    assert shortcuts("#/settings", "消息来源") == (0, 1)
    assert shortcuts("#/settings", "模型") == (0, 0)
    assert shortcuts("#/settings", "身份档案") == (1, 0)
    page.goto(base + "#/card/CARD-OVERLAY-1")
    page.reload()
    expect(page.get_by_role("navigation", name="工作台区域")).to_be_visible()
    page.keyboard.press("Control+k")
    card_palette = page.get_by_role("dialog", name="命令面板")
    expect(card_palette.get_by_role("group", name="派单副驾驶")).to_be_visible()
    expect(card_palette.get_by_role("button", name="派单这张卡")).to_be_visible()
    expect(card_palette.get_by_role("button", name="设置微信采集范围")).to_have_count(0)
    page.keyboard.press("Escape")

    # --- Toast：弹窗外可关闭
    page.goto(base + "#/")
    page.reload()
    expect(page.get_by_role("navigation", name="工作台区域")).to_be_visible()
    page.get_by_role("button", name="置顶 浮层验收卡").click()
    toast = page.locator(".next-toast-item").filter(has_text="已置顶到此刻聚焦")
    expect(toast).to_be_visible()
    toast.get_by_role("button", name="关闭提示").click()
    expect(toast).to_have_count(0)

    # 旧版 Radix 弹窗打开时，Toast 挂进弹窗、可点击关闭
    page.get_by_role("button", name="取消置顶 浮层验收卡").click()
    toast = page.locator(".next-toast-item").filter(has_text="已取消置顶")
    expect(toast).to_be_visible()
    page.get_by_role("button", name="新建", exact=True).click()
    radix = page.locator("[role=dialog][data-state=open]")
    expect(radix).to_have_count(1)
    expect(radix.locator(".next-toast-item")).to_have_count(1)
    expect(toast.get_by_role("button", name="关闭提示")).to_be_visible()
    toast.get_by_role("button", name="关闭提示").click(timeout=3000)
    expect(toast).to_have_count(0)
    page.keyboard.press("Escape")
    expect(radix).to_have_count(0)

    # 手机宽度
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="每日简报").click()
    expect(page.locator("dialog.next-drawer[open]")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "brief-mobile.png")
    _no_overflow(page, "brief-mobile")
    page.keyboard.press("Escape")
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="命令面板")).to_be_visible()
    if shots:
        page.screenshot(path=shots / "palette-mobile.png")
    _no_overflow(page, "palette-mobile")
    page.keyboard.press("Escape")
    assert not errors, errors
    assert not [item for item in http_errors if "/api/llm/chat/history" not in item], http_errors
    ctx.close()


def check_legacy_dialogs(browser, base):
    """新框架 + 旧版页面：旧版 Radix 弹窗打开时 Ctrl+K 不叠出命令面板，也不丢表单。"""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
    ctx.add_init_script("localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({shell: 'next', calendar: 'legacy', board:'legacy',card:'legacy',dispatch:'legacy',inbox:'legacy',settings:'legacy'}))")
    page = ctx.new_page()
    page.goto(base + "#/calendar")
    expect(page.get_by_role("navigation", name="工作台区域")).to_be_visible()
    page.get_by_role("button", name="新建日程").click()
    form = page.locator("[role=dialog][data-state=open]")
    expect(form).to_have_count(1)
    title = form.get_by_label("名称")
    title.fill("写到一半的日程")
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="命令面板")).to_have_count(0)
    expect(form).to_have_count(1)
    expect(title).to_have_value("写到一半的日程")
    page.keyboard.press("Escape")
    # 其他浮层（如每日简报）打开时同样不叠出
    page.get_by_role("button", name="每日简报").click()
    page.keyboard.press("Control+k")
    expect(page.get_by_role("dialog", name="命令面板")).to_have_count(0)
    ctx.close()


def check_legacy(browser, base):
    ctx, page, errors, _http = _page(browser, base, next_shell=False)
    page.goto(base + "#/settings")
    expect(page.locator(".ui-shell-next")).to_have_count(0)
    page.get_by_role("tab", name="模型", exact=True).click()
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    expect(palette).to_be_visible()
    expect(palette.locator("dialog")).to_have_count(0)
    # 旧版规则不变：设置页任何标签都有「起草身份档案」，非卡片页都有「设置微信采集范围」
    expect(palette.get_by_role("button", name="起草身份档案")).to_be_visible()
    expect(palette.get_by_role("button", name="设置微信采集范围")).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="每日简报").click()
    expect(page.get_by_role("dialog", name="每日简报")).to_be_visible()
    expect(page.locator("dialog.next-drawer")).to_have_count(0)
    assert not errors, errors
    ctx.close()


def check_wizard(browser, base, shots):
    ctx, page, errors, http_errors = _page(browser, base)

    def stub_credential(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    page.route("**/api/setup/credential", stub_credential)
    page.goto(base + "#/")
    wizard = page.get_by_role("dialog", name="开始使用个人工作台")
    expect(wizard).to_be_visible()
    expect(wizard).to_have_class(re.compile("next-modal-dialog"))
    steps = wizard.get_by_role("list", name="配置步骤")
    expect(steps.locator("[aria-current=step]")).to_have_text("欢迎")
    # #147：向导打开时焦点在主按钮「开始配置」，而不是右上角的关闭按钮
    expect(wizard.get_by_role("button", name="开始配置")).to_be_focused()
    if shots:
        page.screenshot(path=shots / "wizard-desktop.png")
    wizard.get_by_role("button", name="开始配置").click()
    expect(steps.locator("[aria-current=step]")).to_have_text("消息来源")
    wizard.get_by_role("radio", name=re.compile("采集微信消息")).check()
    expect(wizard.get_by_role("combobox", name="采集频率")).to_be_visible()
    wizard.get_by_role("radio", name=re.compile("手动建卡")).check()
    wizard.get_by_role("button", name="上一步").click()
    expect(steps.locator("[aria-current=step]")).to_have_text("欢迎")
    wizard.get_by_role("button", name="开始配置").click()
    wizard.get_by_role("button", name="下一步，连接 AI").click()
    expect(steps.locator("[aria-current=step]")).to_contain_text("AI")
    # 空名称的自定义任务类别禁用下一步，并写明原因
    wizard.get_by_role("button", name="添加任务类别").click()
    next_ai = wizard.get_by_role("button", name="下一步，设置日程")
    expect(next_ai).to_be_disabled()
    expect(wizard.get_by_text("请先填写或删除空名称的任务类别")).to_be_visible()
    wizard.get_by_role("button", name="删除任务类别").click()
    # 内置模型：弹窗内的 Toast 可点击关闭
    wizard.get_by_text("配置内置模型").click()
    wizard.get_by_label("接口地址 Base URL").fill("https://api.example.test/v1")
    wizard.get_by_label("模型名称").fill("example-model")
    wizard.get_by_role("button", name="测试并保存模型").click()
    toast = page.get_by_role("status").filter(has_text="模型连接已保存").locator("xpath=ancestor-or-self::*[contains(@class,'next-toast-item')]")
    expect(toast.first).to_be_visible()
    toast.first.get_by_role("button", name="关闭提示").click(timeout=3000)
    expect(toast).to_have_count(0)
    expect(next_ai).to_be_enabled()
    next_ai.click()
    expect(steps.locator("[aria-current=step]")).to_have_text("日程方式")
    wizard.get_by_role("button", name="下一步", exact=True).click()
    expect(steps.locator("[aria-current=step]")).to_have_text("开始使用")
    # 第 5 步「新建日程」跳转日历页并打开新建日程弹窗，不再调用看板的新建日程
    wizard.get_by_role("button", name="新建日程").click()
    expect(wizard).to_have_count(0)
    page.wait_for_url(re.compile(r"#/calendar$"))
    expect(page.locator("dialog[open]")).to_have_count(1, timeout=5000)
    page.keyboard.press("Escape")
    assert not errors, errors
    assert not [item for item in http_errors if "/api/llm/chat/history" not in item], http_errors
    ctx.close()


def check_wizard_skip(browser, base, shots):
    ctx, page, errors, _http = _page(browser, base, width=390, height=844)
    page.goto(base + "#/")
    wizard = page.get_by_role("dialog", name="开始使用个人工作台")
    expect(wizard).to_be_visible()
    if shots:
        page.screenshot(path=shots / "wizard-mobile.png")
    _no_overflow(page, "wizard-mobile")
    wizard.get_by_role("button", name="跳过，直接使用").click()
    expect(wizard).to_have_count(0)
    page.reload()
    expect(page.get_by_role("dialog", name="开始使用个人工作台")).to_have_count(0)
    assert not errors, errors
    ctx.close()


def main():
    shots = Path(os.environ["OVERLAYS_TEST_ARTIFACTS"]) if os.environ.get("OVERLAYS_TEST_ARTIFACTS") else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with temp_directory() as scratch:
        script = Path(scratch) / "fake-model.json"
        script.write_text(json.dumps([{"text": "好的，我记下了。"}] * 4, ensure_ascii=False), encoding="utf-8")
        os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(script)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                try:
                    with live_server(_seed) as (port, _d, _s):
                        base = f"http://127.0.0.1:{port}/"
                        check_overlays(browser, base, shots)
                        check_legacy_dialogs(browser, base)
                        check_legacy(browser, base)
                    with live_server() as (port, _d, _s):
                        check_wizard(browser, f"http://127.0.0.1:{port}/", shots)
                    with live_server() as (port, _d, _s):
                        check_wizard_skip(browser, f"http://127.0.0.1:{port}/", shots)
                finally:
                    browser.close()
        finally:
            os.environ.pop("WORKBENCH_FAKE_MODEL_SCRIPT", None)
    print("next overlays browser test passed")


if __name__ == "__main__":
    sys.exit(main())
