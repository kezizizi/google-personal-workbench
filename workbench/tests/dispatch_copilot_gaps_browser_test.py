"""派单副驾驶的两处缺口（#73，补 #61）：Orca 派单的助手提问在命令面板里转达与回答；待核验进展逐条确认或退回。

Orca 助手的提问走真实的回写通道（派单授权令牌 + /api/tools/call 的 ask_user），回答记回卡片动态、
助手经 read_card 的 user_answers 读到；待核验条目由夹具（假助手的运行 + 以助手身份登记的回写）产生。
服务跑在隔离的临时实例上，助手是仓库内的假助手夹具，绝不调用真实助手、模型或网络；设 COPILOT_GAPS_ARTIFACTS 可保存截图。
"""

import json
import os
import re
import sys
import time
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check(browser, url, port, data_dir, work, shots):
    import dispatch_grants
    import workbench_tool_client as client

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
        "name": "论文初稿", "status": "in_progress", "goal": "写完初稿", "completion_criteria": "三章齐全"}})["item"]
    api("api/projects/upsert", {"id": card["id"], "workspace_dir": str(work)})

    # ---- A. 待核验进展：假助手跑完一次派单，助手回写两条进展（夹具登记），面板里逐条确认 / 退回。
    run = api("api/runs", {"action": "start", "agent": "Claude", "card_id": card["id"], "workspace_dir": str(work),
                           "prompt": "整理本周进展 [[basic]]"})["run"]
    deadline = time.monotonic() + 30
    while api(f"api/runs?id={run['id']}")["run"]["state"] == "running":
        assert time.monotonic() < deadline, "假助手没有结束"
        time.sleep(0.2)
    confirm_me = api("api/projects/upsert", {"action": "update", "actor": "agent", "id": card["id"], "agent": "Claude",
                                             "dispatch_id": run["id"], "add_progress": "第一章写完"})["verification"]
    return_me = api("api/projects/upsert", {"action": "update", "actor": "agent", "id": card["id"], "agent": "Claude",
                                            "dispatch_id": run["id"], "add_progress": "全部完成，无需检查"})["verification"]
    page.goto(f"{url}#/card/{card['id']}")
    page.reload()
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    board = palette.get_by_role("region", name="派单进展")
    expect(board.get_by_text("待核验进展（2）")).to_be_visible()
    expect(board).to_contain_text(confirm_me["summary"])
    expect(board).to_contain_text(return_me["summary"])
    if shots:
        page.screenshot(path=shots / "copilot-pending.png")
    first = board.locator("div.rounded-md").filter(has_text=confirm_me["summary"]).last
    first.get_by_role("button", name="确认", exact=True).click()
    expect(board.get_by_text("待核验进展（1）")).to_be_visible()
    after = api(f"api/store/cards?id={card['id']}")["item"]
    assert any("第一章写完" in line for line in after["progress"]), after["progress"]
    second = board.locator("div.rounded-md").filter(has_text=return_me["summary"]).last
    second.get_by_role("textbox", name="退回原因").fill("还没有跑过测试，请补证据")
    second.get_by_role("button", name="退回", exact=True).click()
    expect(board.get_by_text("这次派单没有待核验的进展。")).to_be_visible()
    after = api(f"api/store/cards?id={card['id']}")["item"]
    assert not any("全部完成" in line for line in after["progress"]), after["progress"]  # 退回不改卡
    handled = api("api/inbox?state=handled&type=verification")["items"]
    assert sorted(item["state"] for item in handled) == ["confirmed", "returned"], handled
    assert next(item for item in handled if item["state"] == "returned")["verification"]["return_reason"].startswith("还没有跑过测试")
    page.keyboard.press("Escape")

    # ---- B. Orca 派单的助手提问：经回写通道提问，面板转达，回答送回助手。
    dispatch_id = "DSP-ORCA-1"
    logs = data_dir / "05_dispatch_logs"
    logs.mkdir(parents=True, exist_ok=True)
    row = {"id": dispatch_id, "timestamp": "2031-05-08T10:00:00+08:00", "channel": "orca", "project_id": card["id"],
           "project_name": card["name"], "agents": ["Codex"], "final_prompt": "fixture", "selected_node_ids": [],
           "selected_node_texts": [], "orca": {"launch": {"outcome": {"kind": "terminal", "handle": "fixture"},
                                                           "receipt": {}}}}
    (logs / "dispatch_history.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    with patch.object(dispatch_grants, "RUNTIME_DIR", data_dir / "runtime"):
        token = dispatch_grants.default_grants().mint(dispatch_id, card["id"], agent="Codex")
    asked = client.call_tool("ask_user", {"question": "导出用 PDF 还是 Word？"}, port=port, token=token)
    assert asked["asked"] and "user_answers" in asked["message"], asked  # Orca 里的助手被告知去哪里读答复

    page.goto(f"{url}#/card/{card['id']}")
    page.reload()
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="命令面板")
    orca = palette.get_by_role("region", name="Orca 派单的提问")
    expect(orca.get_by_text("助手问：导出用 PDF 还是 Word？")).to_be_visible(timeout=15000)
    if shots:
        page.screenshot(path=shots / "copilot-orca-question.png")
    assert client.call_tool("read_card", {}, port=port, token=token)["user_answers"] == []
    orca.get_by_role("textbox", name="回答 Orca 助手的提问").fill("用 PDF")
    orca.get_by_role("button", name="转达给助手").click()
    expect(palette.get_by_role("region", name="Orca 派单的提问")).to_have_count(0, timeout=15000)
    answers = client.call_tool("read_card", {}, port=port, token=token)["user_answers"]
    assert [item["answer"] for item in answers] == ["用 PDF"], answers
    activity = api(f"api/store/activity?card_id={card['id']}&entity=dispatch")["items"]
    assert {entry["action"] for entry in activity} >= {"asked", "answered"}, activity

    # 已结束的 Orca 派单不再接受回答。
    ended = page.request.post(f"{url}api/dispatch/orca/end", headers={"X-CSRF-Token": csrf},
                              data={"project_id": card["id"], "dispatch_id": dispatch_id})
    assert ended.ok, ended.text()
    late = page.request.post(f"{url}api/dispatch/orca/answer", headers={"X-CSRF-Token": csrf},
                             data={"project_id": card["id"], "dispatch_id": dispatch_id, "text": "太晚了"})
    assert late.status == 409, late.text()

    assert not errors, errors
    assert not [item for item in http_errors if "/api/llm/chat/history" not in item and "409" not in item], http_errors
    page.close()
    print("COPILOT_GAPS_OK pending-confirm-return orca-question-answer")


def main():
    artifacts = os.environ.get("COPILOT_GAPS_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    with live_server() as (port, data_dir, scratch), sync_playwright() as playwright:
        from onboarding import update_settings

        update_settings(complete=True, time_zone="Asia/Shanghai")
        work = scratch / "work"
        work.mkdir()
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        check(browser, f"http://127.0.0.1:{port}/", port, Path(data_dir), work, shots)
        browser.close()


if __name__ == "__main__":
    main()
