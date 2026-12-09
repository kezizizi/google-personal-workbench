"""Browser acceptance for the React first-run wizard, setup controls and the WeChat prerequisite notice.

Usage: python workbench/tests/setup_wizard_browser_test.py [screenshot-dir]

The isolated test instance refuses the two install endpoints (403) on purpose, so the browser
stubs only those POSTs and asserts the request bodies the UI sends. Everything else hits the
real isolated server.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server

VIEWPORTS = {"desktop": (1440, 900), "mobile": (390, 844)}
OVERFLOW_JS = """() => {
  const doc = document.documentElement;
  const nodes = [...document.querySelectorAll('[role=dialog], [role=dialog] *')];
  // Scrolling and clipped (ellipsis) boxes are intentional; anything else wider than its box is overflow.
  const wide = nodes.filter(e => e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 1
    && !['auto', 'scroll', 'hidden', 'clip'].includes(getComputedStyle(e).overflowX)
    && !['INPUT', 'SELECT', 'TEXTAREA'].includes(e.tagName));
  return { page: doc.scrollWidth - doc.clientWidth, inside: wide.slice(-3).map(e => e.outerHTML.slice(0, 220)) };
}"""


def check_viewport(playwright, name, size, shots):
    with live_server() as (port, _data_dir, _scratch):
        base = f"http://127.0.0.1:{port}"
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(headless=True, executable_path=str(edge) if use_edge else None)
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        console, failures, installs = [], [], []
        page.on("console", lambda message: message.type == "error" and console.append(message.text))
        page.on("pageerror", lambda error: console.append(str(error)))
        page.on("response", lambda response: response.status >= 400 and failures.append(f"{response.status} {response.url}"))
        skill_answers = [{"ok": True, "state": "exists", "message": "已存在同名技能，未覆盖", "target": "C:/stub/skills/workbench-ops"},
                         {"ok": True, "state": "ready", "message": "工作台技能已覆盖升级", "target": "C:/stub/skills/workbench-ops"}]

        def stub(route):
            request = route.request
            installs.append((request.url.rsplit("/", 1)[-1], request.post_data_json))
            if request.url.endswith("install-skill"):
                body = skill_answers.pop(0)
            else:
                body = {"ok": True, "state": "unsupported", "message": "本机自动安装仅在 Windows 上可用", "tool": ""}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body, ensure_ascii=False))

        def without_collector(route):
            # wechat-cli may be on this machine's PATH; the scenario under test is a machine without it.
            response = route.fetch()
            body = response.json()
            body["wechat_available"] = False
            route.fulfill(response=response, body=json.dumps(body, ensure_ascii=False))

        page.route("**/api/setup", without_collector)
        page.route("**/api/setup/install-skill", stub)
        page.route("**/api/setup/install-wechat-collector", stub)

        def snap(label):
            page.wait_for_timeout(300)  # let colour transitions settle before evidence screenshots
            layout = page.evaluate(OVERFLOW_JS)
            assert layout["page"] <= 0 and not layout["inside"], (name, label, layout)
            page.screenshot(path=str(shots / f"{name}-{label}.png"), full_page=True)

        page.goto(base, wait_until="networkidle")
        assert page.locator("#root").count() == 1, "React shell expected"
        wizard = page.get_by_role("dialog", name="开始使用个人工作台")
        expect(wizard).to_be_visible()
        expect(wizard.locator("[aria-current=step]")).to_have_text("欢迎")
        snap("1-welcome")

        wizard.get_by_role("button", name="开始配置").click()
        expect(wizard.get_by_text("未安装微信采集工具")).to_be_visible()
        wizard.get_by_role("button", name="一键安装采集工具").click()
        expect(wizard.get_by_role("alert").filter(has_text="本机自动安装仅在 Windows 上可用")).to_be_visible()
        wizard.get_by_text("采集微信消息生成候选").click()
        expect(wizard.get_by_role("combobox", name="采集频率")).to_be_visible()
        snap("2-messages")
        wizard.get_by_text("先用手动建卡与粘贴").click()
        with page.expect_response(lambda r: r.url.endswith("/api/setup/messages") and r.status == 200):
            wizard.get_by_role("button", name="下一步，连接 AI").click()

        with page.expect_response(lambda r: r.url.endswith("/api/setup/detect-agents") and r.status == 200):
            wizard.get_by_role("button", name="检测本机助手").click()
        expect(wizard.get_by_text("本机助手", exact=False).first).to_be_visible()
        picker = wizard.locator("section").filter(has_text="常用 AI 助手")
        # v2 catalog: the picker offers exactly the four execution assistants, even on a
        # machine whose saved tools or PATH mention a removed one.
        expect(picker.get_by_role("checkbox")).to_have_count(4)
        for assistant in ("Codex", "Claude", "Antigravity", "DeepSeek"):
            expect(picker.get_by_role("checkbox", name=assistant, exact=True)).to_have_count(1)
        for box in picker.get_by_role("checkbox").all():
            if box.get_attribute("data-state") == "checked":
                box.click()
        picker.get_by_role("checkbox", name="Codex", exact=True).click()
        expect(wizard.get_by_text("只用一个助手时")).to_be_visible()
        install = wizard.get_by_role("button", name="一键安装工作台技能到本机助手")
        decoration = install.evaluate("e => [e, ...e.querySelectorAll('*')].map(n => getComputedStyle(n).textDecorationLine)")
        assert set(decoration) == {"none"}, decoration
        install.click()
        expect(wizard.get_by_text("已存在同名工作台技能，当前未覆盖")).to_be_visible()
        wizard.get_by_role("button", name="覆盖升级技能").click()
        expect(wizard.get_by_text("工作台技能已覆盖升级")).to_be_visible()
        routes = wizard.locator("section").filter(has_text="任务分工")
        routes.get_by_role("checkbox", name="Codex").first.click()
        routes.get_by_role("button", name="添加任务类别").click()
        expect(wizard.get_by_role("button", name="下一步，设置日程")).to_be_disabled()
        expect(routes.get_by_text("请填写新任务类别的名称")).to_be_visible()
        routes.get_by_role("button", name="删除任务类别").click()
        expect(wizard.get_by_role("button", name="下一步，设置日程")).to_be_enabled()
        wizard.get_by_text("配置内置模型").click()
        wizard.get_by_label("接口地址 Base URL").fill("https://api.deepseek.com/v1")
        wizard.get_by_label("模型名称").fill("deepseek-chat")
        with page.expect_response(lambda r: r.url.endswith("/api/setup/credential") and r.status == 200):
            wizard.get_by_role("button", name="测试并保存模型").click()
        expect(wizard.get_by_text("模型连接已保存")).to_be_visible()
        expect(wizard.get_by_role("button", name="测试并保存模型")).to_be_enabled()
        snap("3-ai")
        with page.expect_request(lambda r: r.url.endswith("/api/setup/ai")) as ai_request:
            wizard.get_by_role("button", name="下一步，设置日程").click()
        ai_body = ai_request.value.post_data_json
        assert ai_body["selected"] == ["Codex CLI"], ai_body
        assert ai_body["routing"]["code"]["agents"] == ["Codex CLI"], ai_body
        assert "builtin_model" not in ai_body and ai_body["preserve_routes"] is True

        expect(wizard.get_by_role("radio", name="Google 日程", exact=False)).to_be_disabled()
        snap("4-schedule")
        wizard.get_by_role("button", name="前往 Google 授权").click()
        settings = page.get_by_role("region", name="设置")
        expect(settings.get_by_role("tab", name="Google 与同步")).to_have_attribute("data-state", "active")
        page.get_by_role("button", name="继续设置向导").click()
        expect(wizard.locator("[aria-current=step]")).to_have_text("日程方式")
        with page.expect_request(lambda r: r.url.endswith("/api/setup/schedule")) as schedule_request:
            wizard.get_by_role("button", name="下一步", exact=True).click()
        assert schedule_request.value.post_data_json == {"mode": "local"}
        expect(wizard.get_by_text("deepseek-chat", exact=False)).to_be_visible()
        expect(wizard.locator("li").filter(has_text="常用助手")).to_contain_text("Codex")
        snap("5-start")
        with page.expect_response(lambda r: r.url.endswith("/api/setup/complete") and r.status == 200):
            wizard.get_by_role("button", name="稍后添加").click()
        expect(wizard).to_be_hidden()
        assert [item[0] for item in installs] == ["install-wechat-collector", "install-skill", "install-skill"], installs
        assert [item[1] for item in installs] == [{}, {}, {"overwrite": True}], installs

        page.get_by_role("navigation", name="工作台区域").get_by_role("link", name="收件箱").click()
        page.get_by_role("tab", name="微信采集").click()
        notice = page.get_by_role("region", name="微信采集前置条件")
        expect(notice).to_contain_text("当前为手动模式，且尚未安装微信采集工具")
        expect(page.get_by_role("button", name="采集增量消息")).to_be_disabled()
        layout = page.evaluate(OVERFLOW_JS)
        assert layout["page"] <= 0, layout
        page.screenshot(path=str(shots / f"{name}-6-import-prerequisite.png"), full_page=True)

        page.get_by_role("navigation", name="工作台区域").get_by_role("link", name="设置").click()
        settings = page.get_by_role("region", name="设置")
        expect(settings.get_by_text("未安装微信采集工具")).to_be_visible()
        settings.get_by_role("tab", name="AI 与分工").click()
        expect(settings.get_by_role("button", name="检测本机助手")).to_be_visible()
        expect(settings.get_by_role("checkbox", name="Codex", exact=True).first).to_have_attribute("data-state", "checked")
        ai_section = settings.locator("section").filter(has_text="外部派单与协作助手")
        for removed in ("Gemini", "Cursor", "Kimi", "WorkBuddy", "ChatGPT", "Muse"):
            expect(ai_section.get_by_role("checkbox", name=removed, exact=True)).to_have_count(0)
        snap("7-settings-ai")
        settings.get_by_role("tab", name="本机工具与技能").click()
        expect(settings.get_by_role("button", name="一键安装工作台技能到本机助手")).to_be_visible()
        expect(settings.get_by_text("正在读取各助手的 MCP 配置")).to_have_count(0)
        page.wait_for_timeout(300)
        snap("8-settings-tools")

        assert not console, console
        assert not failures, failures
        browser.close()


def main():
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    with sync_playwright() as playwright:
        for name, size in VIEWPORTS.items():
            if shots is None:
                from workspace_temp import temp_directory
                with temp_directory() as scratch:
                    check_viewport(playwright, name, size, Path(scratch))
            else:
                shots.mkdir(parents=True, exist_ok=True)
                check_viewport(playwright, name, size, shots)
    print("SETUP_WIZARD_BROWSER_OK viewports=1440x900,390x844 console_errors=0 http_errors=0 overflow=0")


if __name__ == "__main__":
    main()
