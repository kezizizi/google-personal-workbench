"""派单界面接通内置执行器（#73）：单助手与多助手（含主导）派单都经 /api/runs 发出，时间线可见分工关系。

服务跑在隔离的临时实例上，助手是仓库内的假助手夹具（WORKBENCH_TEST_FAKE_ASSISTANT=1 才启用，
绝不调用真实助手、模型或网络）。设 DISPATCH_WIRING_ARTIFACTS 指向目录可保存截图。
"""

import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page


def check(browser, url, work, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
    errors, http_errors, run_requests, legacy = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
            if response.status >= 400 else None)
    page.on("request", lambda request: (run_requests.append(request.post_data_json)
                                         if request.method == "POST" and request.url.endswith("/api/runs") else None))
    page.on("request", lambda request: legacy.append(request.url) if "/api/sessions" in request.url else None)
    page.goto(url)
    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

    def api(path, body=None):
        if body is None:
            response = page.request.get(f"{url}{path}")
        else:
            response = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body)
        assert response.ok, response.text()
        return response.json()

    card = api("api/store/cards", {"op": "create", "fields": {
        "name": "写周报", "status": "in_progress", "goal": "整理本周进展", "completion_criteria": "三段齐全"}})["item"]
    api("api/projects/upsert", {"id": card["id"], "workspace_dir": str(work)})

    def shot(name):
        if shots:
            page.screenshot(path=shots / name)

    def panel():
        page.goto(f"{url}#/card/{card['id']}?dispatch")
        page.reload()
        region = page.get_by_role("region", name="派单工作区")
        expect(region).to_be_visible()
        return region

    def choose(region, *names):
        region.get_by_text(re.compile(r"已选 \d+ 位助手|选择执行助手")).click()
        for name in names:
            region.get_by_role("checkbox", name=re.compile(f"^{name}")).check()
        page.keyboard.press("Escape")

    def dispatch(region, objective=""):
        if objective:
            region.get_by_label("补充交付要求").fill(objective)
        region.get_by_role("button", name="生成指令").click()
        expect(region.get_by_role("textbox", name="派单提示词")).not_to_have_value("")
        region.get_by_role("button", name="发给助手").click()

    # 1. 单助手：经 /api/runs 发出，直接进入内置执行器的时间线，没有旧会话请求。
    region = panel()
    expect(region.get_by_role("combobox", name="派单通道")).to_have_text("内置执行器")
    choose(region, "Claude")
    expect(region.get_by_role("combobox", name="主导助手")).to_have_count(0)  # 单助手没有主导
    dispatch(region)
    timeline = page.get_by_role("region", name="Claude 运行时间线")
    expect(timeline).to_be_visible()
    expect(timeline.get_by_text("已完成", exact=True)).to_be_visible()
    sent = run_requests[-1]
    assert sent["action"] == "start" and sent["agent"] == "Claude" and "agents" not in sent and "lead_agent" not in sent, sent
    runs = api("api/runs")["runs"]
    assert [run["role"] for run in runs] == ["solo"], runs
    shot("wiring-single.png")

    # 2. 多助手：必须有主导（默认第一位，可改），发出的请求带 agents 与 lead_agent，时间线可见分工关系。
    region = panel()
    choose(region, "Claude", "Codex")
    lead_pick = region.get_by_role("combobox", name="主导助手")
    expect(lead_pick).to_have_text("Claude")  # 默认第一位
    lead_pick.click()
    page.get_by_role("option", name="Codex").click()
    expect(lead_pick).to_have_text("Codex")
    lead_pick.click()
    page.get_by_role("option", name="Claude").click()
    expect(lead_pick).to_have_text("Claude")
    shot("wiring-lead-picker.png")
    dispatch(region, "[[lead]] 协调周报")
    expect(page.get_by_role("region", name="Claude 运行时间线")).to_be_visible()
    sent = run_requests[-1]
    assert (sent["agents"], sent["lead_agent"], sent["agent"]) == (["Claude", "Codex"], "Claude", "Claude"), sent
    assert "主导" in sent["prompt"] and "start_assignment" in sent["prompt"], sent["prompt"][:300]
    lead = next(run for run in api("api/runs")["runs"] if run["role"] == "lead")
    timeline = page.get_by_role("region", name="Claude 运行时间线")
    expect(timeline.get_by_text("主导 · Claude、Codex")).to_be_visible()
    expect(timeline.get_by_text("已完成", exact=True)).to_be_visible(timeout=30000)
    events = timeline.get_by_role("list", name="事件时间线")
    expect(events).to_contain_text("启动分工 · Codex")
    expect(events).to_contain_text("分工已完成 · Codex")
    sidebar = page.get_by_label("工作区列表")
    expect(sidebar.get_by_role("button", name=re.compile("内置执行 · 主导"))).to_have_count(1)
    expect(sidebar.get_by_role("button", name=re.compile("Codex 分工"))).to_have_count(1)
    children = [run for run in api("api/runs")["runs"] if run["role"] == "assignment"]
    assert children and all(run["dispatch_id"] == lead["id"] and run["parent_run_id"] == lead["id"] for run in children), children
    shot("wiring-lead-timeline.png")

    # 3. 主导被用户中断：同一派单里还没结束的分工自动停止，时间线记着原因。
    plan = json.dumps([["Codex", "慢 [[slow]]"]], ensure_ascii=False)
    slow = api("api/runs", {"action": "start", "agent": "Claude", "card_id": card["id"], "workspace_dir": str(work),
                            "prompt": f"[[lead]] 协调\nFAKE_PLAN={plan}", "agents": ["Claude", "Codex"],
                            "lead_agent": "Claude"})["run"]
    page.goto(f"{url}#/dispatch/{card['id']}/{slow['id']}")
    timeline = page.get_by_role("region", name="Claude 运行时间线")
    expect(timeline.get_by_role("list", name="事件时间线")).to_contain_text("启动分工 · Codex", timeout=30000)
    timeline.get_by_role("button", name="中断").click()
    expect(timeline.get_by_role("list", name="事件时间线")).to_contain_text("分工已自动停止")
    expect(timeline.get_by_role("list", name="事件时间线")).to_contain_text("主导助手被中断")
    child = next(run for run in api(f"api/runs")["runs"] if run["parent_run_id"] == slow["id"])
    page.goto(f"{url}#/dispatch/{card['id']}/{child['id']}")
    expect(page.get_by_role("region", name="Codex 运行时间线").get_by_text("已中断", exact=True).first).to_be_visible()
    expect(page.get_by_role("region", name="Codex 运行时间线").get_by_role("list", name="事件时间线")).to_contain_text("自动停止")
    shot("wiring-lead-stopped.png")

    # 4. 同目录排队（#56）：目录被占用时界面发出的派单排队，时间线显示位次，可取消排队。
    holder = api("api/runs", {"action": "start", "agent": "Codex", "card_id": card["id"], "workspace_dir": str(work),
                              "prompt": "占着目录 [[slow]]"})["run"]
    region = panel()
    choose(region, "Claude")
    dispatch(region)
    queued = page.get_by_role("region", name="Claude 运行时间线")
    expect(queued.get_by_text("排队中 · 第 1 位")).to_be_visible()
    expect(page.get_by_label("工作区列表").get_by_text("排队中 · 第 1 位")).to_be_visible()
    shot("wiring-queued.png")
    queued.get_by_role("button", name="取消排队").click()
    expect(queued.get_by_text("已中断", exact=True).first).to_be_visible()
    api("api/runs", {"action": "interrupt", "run_id": holder["id"]})

    # 5. 隔离工作区开关（默认关）：打开后发出的请求带 isolate，运行在隔离目录里。
    import subprocess
    repo = work.parent / "iso-repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run([*git, *command], check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    api("api/projects/upsert", {"id": card["id"], "workspace_dir": str(repo)})
    region = panel()
    isolate = region.get_by_role("switch", name="隔离工作区")
    expect(isolate).not_to_be_checked()
    isolate.click()
    choose(region, "Claude")
    dispatch(region)
    expect(page.get_by_role("region", name="Claude 运行时间线").get_by_text("隔离工作区", exact=True)).to_be_visible()
    assert run_requests[-1].get("isolate") is True, run_requests[-1]
    assert [run for run in api("api/runs")["runs"] if run.get("isolated")], "没有隔离运行"
    api("api/projects/upsert", {"id": card["id"], "workspace_dir": str(work)})

    # 6. 内置执行器不支持的助手不能发出（只能走 Orca），且界面不再出现旧编排入口。
    region = panel()
    expect(region.get_by_text("编排助手")).to_have_count(0)
    expect(region.get_by_text("独立 Git 工作树")).to_have_count(0)
    assert not legacy, legacy

    assert not errors, errors
    assert not http_errors, http_errors
    page.close()
    print("DISPATCH_WIRING_OK single multi-lead lead-stop queue isolate no-legacy")


def main():
    artifacts = os.environ.get("DISPATCH_WIRING_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server() as (port, data_dir, scratch), sync_playwright() as playwright:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from onboarding import update_settings

        update_settings(complete=True, time_zone="Asia/Shanghai", tools=["Claude", "Codex CLI", "Antigravity", "DeepSeek"])
        work = scratch / "work"
        work.mkdir()
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", work, shots)
        browser.close()


if __name__ == "__main__":
    main()
