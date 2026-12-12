"""派单副驾驶（#61），真实浏览器 + 假模型脚本 + 假助手。

模型是 WORKBENCH_FAKE_MODEL_SCRIPT 脚本，助手是仓库内的假助手夹具（WORKBENCH_TEST_FAKE_ASSISTANT=1 才启用），
绝不调用真实助手、模型或网络；只用 live_server 的临时数据目录和非默认端口。
设 COPILOT_TEST_ARTIFACTS 指向目录可保存截图。
"""

import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page
from workspace_temp import temp_directory


def script_replies():
    def calls(*items):
        return {"tool_calls": [{"name": name, "arguments": args} for name, args in items]}
    return [
        calls(("start_dispatch", {"agent": "Claude", "reason": "你要派单"})), {"text": "我提议了派单，提示词在卡上，确认后才会发出。"},
        calls(("summarize_dispatch", {})), {"text": "派单已结束，没有待核验的进展。"},
    ]


def check(browser, url, work, shots):
    page = legacy_page(browser, viewport={"width": 1440, "height": 960}, timezone_id="Asia/Shanghai")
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

    card = api("api/store/cards", {"op": "create", "fields": {
        "name": "论文初稿", "status": "in_progress", "goal": "写完初稿 [[question]]",
        "completion_criteria": "三章齐全"}})["item"]
    api("api/projects/upsert", {"id": card["id"], "workspace_dir": str(work)})
    assert api("api/runs")["runs"] == []
    page.goto(f"{url}#/card/{card['id']}")
    page.reload()
    expect(page.get_by_role("heading", name="论文初稿").first).to_be_visible()
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    expect(palette).to_be_visible()

    # 1. 派单只在确认后发出：提议卡展示提示词预览，此时没有任何运行。
    palette.get_by_role("button", name="派单这张卡").click()
    proposal = palette.get_by_role("region", name=re.compile("^提议：派单给 Claude：「论文初稿」"))
    expect(proposal).to_be_visible()
    proposal.get_by_text("查看将发出的提示词").click()
    expect(proposal.get_by_label("派单提示词预览")).to_contain_text("三章齐全")
    assert api("api/runs")["runs"] == []
    if shots:
        page.screenshot(path=shots / "copilot-proposal.png")
    proposal.get_by_role("button", name="应用", exact=True).click()
    expect(proposal).to_contain_text("已应用")
    runs = api("api/runs")["runs"]
    assert len(runs) == 1 and runs[0]["agent"] == "Claude", runs
    run_id = runs[0]["id"]

    # 2. 助手的提问出现在派单栏，回答直接送达助手。
    board = palette.get_by_role("region", name="派单进展")
    expect(board.get_by_text("助手问：用哪个分支？")).to_be_visible(timeout=15000)
    if shots:
        page.screenshot(path=shots / "copilot-question.png")
    board.get_by_role("textbox", name="回答助手的提问").fill("用 main 分支")
    board.get_by_role("button", name="送达助手").click()
    deadline = time.monotonic() + 15
    while True:
        texts = [event.get("text", "") for event in api(f"api/runs/events?run_id={run_id}")["events"]
                 if event["kind"] == "message"]
        if any("用 main 分支" in text for text in texts):
            break
        assert time.monotonic() < deadline, texts
        time.sleep(0.1)

    # 3. 派单结束后给出结论，并说明待核验情况；助手也能总结。
    expect(board.locator("[aria-label=\"派单结果\"]")).to_be_visible(timeout=15000)
    expect(board.get_by_text("这次派单没有待核验的进展。")).to_be_visible()
    palette.get_by_role("button", name="总结最近派单").click()
    expect(palette.get_by_text("派单已结束，没有待核验的进展。")).to_be_visible(timeout=10000)
    if shots:
        page.screenshot(path=shots / "copilot-summary.png")
    assert len(api("api/runs")["runs"]) == 1
    assert not errors, errors
    assert not [item for item in http_errors if "/api/llm/chat/history" not in item], http_errors
    page.close()


def main():
    shots = Path(os.environ["COPILOT_TEST_ARTIFACTS"]) if os.environ.get("COPILOT_TEST_ARTIFACTS") else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with temp_directory() as scratch_dir:
        script = Path(scratch_dir) / "fake-model.json"
        script.write_text(json.dumps(script_replies(), ensure_ascii=False), encoding="utf-8")
        os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(script)
        try:
            with live_server() as (port, _data, scratch), sync_playwright() as playwright:
                work = scratch / "work"
                work.mkdir()
                browser = playwright.chromium.launch()
                try:
                    check(browser, f"http://127.0.0.1:{port}/", work, shots)
                finally:
                    browser.close()
        finally:
            os.environ.pop("WORKBENCH_FAKE_MODEL_SCRIPT", None)
            os.environ.pop("WORKBENCH_TEST_FAKE_ASSISTANT", None)
    print("dispatch copilot browser test passed")


if __name__ == "__main__":
    sys.exit(main())
