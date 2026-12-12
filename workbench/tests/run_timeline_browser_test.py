"""内置执行器的时间线（#53）：真实浏览器里看事件逐条出现、中断、追加、恢复与浏览器通知。

服务跑在隔离的临时实例上，助手是仓库内的假助手夹具（WORKBENCH_TEST_FAKE_ASSISTANT=1 才启用，
绝不调用真实助手、模型或网络）。设 RUN_TIMELINE_ARTIFACTS 指向目录可保存桌面与窄屏截图。
"""

import os
import re
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page

NOTIFICATION_STUB = """
window.__notes = [];
window.Notification = class { static permission = "granted"; static requestPermission() { return Promise.resolve("granted"); }
  constructor(title, options) { window.__notes.push([title, options && options.body]); } };
"""


def check(browser, url, work, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960})
    page.add_init_script(NOTIFICATION_STUB)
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

    card = api("api/store/cards", {"op": "create", "fields": {"name": "写周报", "status": "in_progress"}})["item"]

    def start(agent, marker="", **extra):
        return api("api/runs", {"action": "start", "agent": agent, "card_id": card["id"], "workspace_dir": str(work),
                                "prompt": f"请整理本周进展 {marker}", **extra})["run"]

    def open_run(run):
        page.goto(f"{url}#/dispatch/{card['id']}/{run['id']}")
        return page.get_by_role("region", name=f"{run['agent']} 运行时间线")

    def shot(name):
        if shots:
            page.screenshot(path=shots / name)

    # 1. Claude 一轮：思考、改文件、测试、结论按顺序可读地出现。
    run = start("Claude")
    panel = open_run(run)
    timeline = panel.get_by_role("list", name="事件时间线")
    expect(panel.get_by_text("已完成", exact=True)).to_be_visible()
    for text in ("思考", "改动文件 · 修改", "src/app.py", "测试通过", "pytest -q", "结论"):
        expect(timeline).to_contain_text(text)
    expect(timeline.locator("[data-kind=tool_call]")).to_have_count(2)  # 跑测试、读文件
    kinds = timeline.locator("li[data-kind]").evaluate_all("items => items.map(item => item.dataset.kind)")
    assert kinds.index("thinking") < kinds.index("file_change") < kinds.index("test") < kinds.index("turn_ended"), kinds
    shot("run-timeline-desktop.png")

    # 2. 运行中追加一句话：直送进程，时间线出现追加内容，最终完成。
    run = start("Claude", "[[hold]]")
    panel = open_run(run)
    expect(panel.get_by_role("button", name="中断")).to_be_visible()
    panel.get_by_label("追加一句话").fill("再加一句")
    panel.get_by_role("button", name="发送").click()
    expect(panel.get_by_role("list", name="事件时间线")).to_contain_text("追加：再加一句")
    expect(panel.get_by_text("已完成", exact=True)).to_be_visible()

    # 3. 中断后可继续（用助手自己的会话恢复）。
    run = start("Codex", "[[slow]]", plan_mode=True)
    panel = open_run(run)
    expect(panel.get_by_text("先出方案", exact=True)).to_be_visible()
    expect(panel.get_by_text("运行中", exact=True)).to_be_visible()
    panel.get_by_role("button", name="中断").click()
    expect(panel.get_by_text("已中断", exact=True).first).to_be_visible()
    expect(panel.get_by_role("list", name="事件时间线")).to_contain_text("已中断")
    panel.get_by_role("button", name="继续").click()
    expect(panel.get_by_role("list", name="事件时间线")).to_contain_text("请从中断的地方继续")

    # 4. 提问与结束都弹浏览器通知（页面里的 Notification 被桩替换）。
    run = start("Codex", "[[question]]")
    panel = open_run(run)
    expect(panel.get_by_role("list", name="事件时间线")).to_contain_text("助手向你提问")
    expect(panel.get_by_text("已完成", exact=True)).to_be_visible()
    notes = page.evaluate("window.__notes")
    titles = [title for title, _ in notes]
    assert "Codex 向你提问" in titles and "Codex 派单已完成" in titles, notes

    # 5. 窄屏不出现横向滚动。
    page.set_viewport_size({"width": 390, "height": 844})
    shot("run-timeline-narrow.png")
    offenders = page.evaluate("""[...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1)
        .slice(0, 6).map(e => e.tagName + '.' + String(e.className).slice(0, 80) + ' ' + Math.round(e.getBoundingClientRect().right))""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), offenders

    # 6. 派单页侧栏列出这些运行。
    page.set_viewport_size({"width": 1440, "height": 960})
    expect(page.get_by_label("工作区列表").get_by_role("button", name=re.compile("Codex 内置执行"))).to_have_count(2)
    expect(page.get_by_label("工作区列表").get_by_role("button", name=re.compile("Claude 内置执行"))).to_have_count(2)

    # 7. 多助手派单（#55）：主导经工具启动分工，主导的时间线显示启动了谁、交代了什么，分工的时间线回指主导。
    lead = start("", "[[lead]] 协调周报", agents=["Claude", "Codex"], lead_agent="Claude")
    assert lead["role"] == "lead", lead
    panel = open_run(lead)
    timeline = panel.get_by_role("list", name="事件时间线")
    expect(panel.get_by_text("主导 · Claude、Codex")).to_be_visible()
    expect(panel.get_by_text("已完成", exact=True)).to_be_visible()
    expect(timeline).to_contain_text("启动分工 · Codex")
    expect(timeline).to_contain_text("整理资料 [[basic]]")
    expect(timeline).to_contain_text("分工已完成 · Codex")
    sidebar = page.get_by_label("工作区列表")
    expect(sidebar.get_by_role("button", name=re.compile("内置执行 · 主导"))).to_have_count(1)
    expect(sidebar.get_by_role("button", name=re.compile("Codex 分工"))).to_have_count(1)
    shot("run-timeline-lead.png")
    timeline.get_by_role("button", name="查看分工时间线").first.click()
    child = page.get_by_role("region", name=re.compile("运行时间线")).filter(has_text="分工指令")
    expect(child).to_be_visible()
    expect(child.get_by_role("button", name="回到主导助手的时间线")).to_be_visible()
    child.get_by_role("button", name="回到主导助手的时间线").click()
    expect(page.get_by_text("主导 · Claude、Codex")).to_be_visible()

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("RUN_TIMELINE_OK timeline append interrupt-resume notifications narrow lead-assignments")


def main():
    artifacts = os.environ.get("RUN_TIMELINE_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server() as (port, data_dir, scratch), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from onboarding import update_settings

        update_settings(complete=True, time_zone="Asia/Shanghai")
        work = scratch / "work"
        work.mkdir()
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", work, shots)
        browser.close()


if __name__ == "__main__":
    main()
