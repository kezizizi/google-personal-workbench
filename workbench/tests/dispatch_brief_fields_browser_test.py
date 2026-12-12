"""派单简报内联目标与完成标准（#86）：删除旧 readiness 表单，模型起草或失败留空可手填，缺项禁用发送。

服务跑在隔离的临时实例上，假模型由 WORKBENCH_FAKE_MODEL_SCRIPT 控制，假助手由 WORKBENCH_TEST_FAKE_ASSISTANT=1 启用。
设 DISPATCH_BRIEF_ARTIFACTS 指向目录可保存桌面与窄屏截图。
"""

import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from live_server import live_server, legacy_page


def check(browser, url, work, shots):
    for width, height, tag in ((1440, 960, "desktop"), (390, 844, "narrow")):
        page = legacy_page(browser, viewport={"width": width, "height": height}, timezone_id="Asia/Shanghai")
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

        api("api/setup/ai", {"selected": ["Claude"], "preserve_routes": True})
        api("api/setup/model-sources", {"conversation_model_source": "api", "background_model_source": "api"})

        def shot(name):
            if shots:
                page.screenshot(path=shots / f"{name}-{tag}.png")

        def open_dispatch(card_id):
            page.goto(f"{url}#/card/{card_id}?dispatch")
            page.reload()
            region = page.get_by_role("region", name="派单工作区")
            expect(region).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"overflow at {width}"
            return region

        def choose_claude(region):
            region.get_by_text(re.compile(r"已选 \d+ 位助手|选择执行助手")).click()
            region.get_by_role("checkbox", name=re.compile(r"^Claude")).check()
            page.keyboard.press("Escape")

        # 1. 缺目标和完成标准的卡片：无旧表单；发送禁用且写明缺什么；模型成功起草后可编辑并派单。
        card_ok = api("api/store/cards", {"op": "create", "fields": {
            "name": f"草稿卡-{tag}", "status": "in_progress"}})["item"]
        api("api/projects/upsert", {"id": card_ok["id"], "workspace_dir": str(work)})
        region = open_dispatch(card_ok["id"])
        choose_claude(region)

        for retired in ("派单前请确认目标和完成标准", "保存目标", "起草完成标准"):
            expect(region.get_by_text(retired)).to_have_count(0)

        send_btn = region.get_by_role("button", name="发给助手")
        expect(send_btn).to_be_disabled()
        expect(region.get_by_text("缺目标、完成标准")).to_be_visible()
        shot("01-initial-missing")

        online_switch = region.get_by_role("switch", name="使用内置助手生成")
        if online_switch.get_attribute("aria-checked") != "true":
            online_switch.click()
        region.get_by_role("button", name="生成指令").click()

        goal_box = region.get_by_role("textbox", name="目标")
        criteria_box = region.get_by_role("textbox", name="完成标准")
        expect(goal_box).to_have_value("完成周报汇总")
        expect(criteria_box).to_have_value("输出三段结构")
        expect(send_btn).to_be_enabled()
        expect(region.get_by_text("缺目标")).to_have_count(0)

        criteria_box.fill("输出三段结构并附数据")
        expect(region.get_by_role("textbox", name="派单提示词")).to_contain_text("输出三段结构并附数据")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"overflow after generate at {width}"
        shot("02-drafted-editable")

        send_btn.click()
        expect(page.get_by_role("region", name="Claude 运行时间线")).to_be_visible()
        saved_card = api(f"api/store/cards?id={card_ok['id']}")["item"]
        assert saved_card["goal"] == "完成周报汇总", saved_card
        assert saved_card["completion_criteria"] == "输出三段结构并附数据", saved_card

        # 2. 模型失败时：两栏留空，显示真实原因和“请填写目标和完成标准”，手填补齐后发送按钮立即可用。
        card_fail = api("api/store/cards", {"op": "create", "fields": {
            "name": f"失败兜底卡-{tag}", "status": "in_progress"}})["item"]
        api("api/projects/upsert", {"id": card_fail["id"], "workspace_dir": str(work)})
        region = open_dispatch(card_fail["id"])
        choose_claude(region)

        online_switch = region.get_by_role("switch", name="使用内置助手生成")
        if online_switch.get_attribute("aria-checked") != "true":
            online_switch.click()
        region.get_by_role("button", name="生成指令").click()

        goal_box = region.get_by_role("textbox", name="目标")
        criteria_box = region.get_by_role("textbox", name="完成标准")
        expect(goal_box).to_have_value("")
        expect(criteria_box).to_have_value("")
        expect(region.get_by_text("请填写目标和完成标准")).to_be_visible()
        expect(region.get_by_text(re.compile(r"HTTP 401: invalid api key"))).to_be_visible()

        send_btn = region.get_by_role("button", name="发给助手")
        expect(send_btn).to_be_disabled()
        expect(region.get_by_text("缺目标、完成标准")).to_be_visible()
        shot("03-model-failed")

        goal_box.fill("补齐目标")
        expect(send_btn).to_be_disabled()
        expect(region.get_by_text("缺完成标准")).to_be_visible()

        criteria_box.fill("补齐完成标准")
        expect(send_btn).to_be_enabled()
        expect(region.get_by_text("缺目标")).to_have_count(0)
        expect(region.get_by_text("缺完成标准")).to_have_count(0)

        send_btn.click()
        expect(page.get_by_role("region", name="Claude 运行时间线")).to_be_visible()

        assert not errors, errors
        assert not http_errors, http_errors
        page.close()
    print("DISPATCH_BRIEF_FIELDS_OK desktop narrow")


def main():
    artifacts = os.environ.get("DISPATCH_BRIEF_ARTIFACTS")
    shots = Path(artifacts) if artifacts else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    previous_fake = os.environ.get("WORKBENCH_TEST_FAKE_ASSISTANT")
    os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = "1"
    import tempfile
    with tempfile.TemporaryDirectory() as script_dir:
        script = Path(script_dir) / "model.json"
        draft_reply = json.dumps({
            "task_wording": "按卡片整理交付",
            "selected_skills": [],
            "goal": "完成周报汇总",
            "completion_criteria": "输出三段结构",
        }, ensure_ascii=False)
        script.write_text(json.dumps([
            {"text": draft_reply},
            {"error": "HTTP 401: invalid api key"},
            {"text": draft_reply},
            {"error": "HTTP 401: invalid api key"},
        ], ensure_ascii=False), encoding="utf-8")
        os.environ["WORKBENCH_FAKE_MODEL_SCRIPT"] = str(script)

        try:
            with live_server() as (port, _data_dir, scratch), sync_playwright() as playwright:
                work = scratch / "work"
                work.mkdir()
                edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
                use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
                browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
                check(browser, f"http://127.0.0.1:{port}/", work, shots)
                browser.close()
        finally:
            os.environ.pop("WORKBENCH_FAKE_MODEL_SCRIPT", None)
            if previous_fake is None:
                os.environ.pop("WORKBENCH_TEST_FAKE_ASSISTANT", None)
            else:
                os.environ["WORKBENCH_TEST_FAKE_ASSISTANT"] = previous_fake


if __name__ == "__main__":
    main()
