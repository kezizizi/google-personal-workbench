"""Browser acceptance for source delete confirmations and responsive drawer layout."""
import json
import datetime as dt
from pathlib import Path
import re
from playwright.sync_api import expect, sync_playwright
from live_server import live_server

ROOT = Path(__file__).resolve().parents[2]


def seed_synthetic_preview(port, data_dir):
    sys_path = str(ROOT / "workbench")
    import sys
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    import config
    import onboarding
    import server
    import local_schedules  # noqa: E402

    assert config.TEST_MODE and config.RUNTIME_PROFILE == "public" and config.PORT == port
    assert config.DATA_DIR.resolve() == data_dir
    onboarding.save_step("complete", {})
    doc = server.load_json(config.PROJECTS_JSON)
    projects = doc.setdefault("projects", [])
    fixture_id = "CARD-UI-19065-CALENDAR-DELETED"
    projects[:] = [project for project in projects if project.get("id") != fixture_id]
    projects.append({
        "id": fixture_id,
        "name": "Synthetic bound calendar card",
        "category": "workbench",
        "status": "in_progress",
        "background": "synthetic browser fixture",
        "goal": "verify deleted calendar warning",
        "completed": [],
        "next_actions": ["synthetic check"],
        "blockers": [],
        "action_graph": {"version": 1, "nodes": [], "edges": []},
        "linked_source": {
            "kind": "event", "item_id": "synthetic-deleted-event", "container_id": "synthetic-cal",
            "source_name": "Synthetic calendar", "due_at": "2099-01-02T10:00:00+08:00",
            "local": False, "calendar_event_deleted": True,
        },
    })
    server.atomic_write_json(config.PROJECTS_JSON, doc)
    schedules = (server.load_json(local_schedules.LOCAL_SCHEDULES_JSON) if local_schedules.LOCAL_SCHEDULES_JSON.exists()
                 else {"items": []})
    items = schedules.setdefault("items", [])
    items[:] = [item for item in items if item.get("id") != "LS-UI-FIXTURE"]
    now = local_schedules.workbench_now()
    date = (now.date() + dt.timedelta(days=1)).isoformat()
    items.append({
        "id": "LS-UI-FIXTURE", "kind": "event", "name": "Synthetic source deletion check",
        "category": "workbench", "status": "in_progress", "start_at": date,
        "end_at": (now.date() + dt.timedelta(days=2)).isoformat(),
        "due_at": date, "created_at": now.isoformat(),
    })
    server.atomic_write_json(local_schedules.LOCAL_SCHEDULES_JSON, schedules)
    config.BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    titles = (
        "① 今日与 48h 日程速览", "② 今日行动建议", "③ 需你拍板 / 回复",
        "④ 新增硬 DDL / 突发变动", "⑤ 自动执行回执",
    )
    (config.BRIEFS_DIR / f"{now.date().isoformat()}_human.md").write_text(
        "\n\n".join(f"## {title}\n\n合成验收内容" for title in titles), encoding="utf-8")


def no_horizontal_overflow(page, width):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    dialog = page.get_by_role("dialog")
    if dialog.count():
        # Measure after the slide-in animation has settled.
        dialog.evaluate("e => Promise.all(e.getAnimations({subtree: true}).map(a => a.finished))")
        box = dialog.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, box
        assert dialog.evaluate("e => e.scrollWidth <= e.clientWidth")


def check_browser(port, artifacts):
    base_url = f"http://127.0.0.1:{port}"
    with sync_playwright() as playwright:
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(headless=True, executable_path=str(edge) if use_edge else None)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: message.type == "error" and errors.append(message.text))
        page.goto(base_url, wait_until="networkidle")

        # A card whose Google calendar event was deleted keeps the card and says so, without overflow.
        card = page.locator("article", has_text="Synthetic bound calendar card")
        for width, height, name in ((1440, 960, "desktop"), (390, 844, "mobile")):
            page.set_viewport_size({"width": width, "height": height})
            card.get_by_role("button", name="进入协作").click()
            workspace = page.get_by_role("article", name="行动卡编排")
            warning = workspace.get_by_role("status").filter(has_text="来源已删除")
            expect(warning).to_be_visible()
            expect(warning).to_contain_text("行动卡已保留")
            box = warning.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, box
            no_horizontal_overflow(page, width)
            page.screenshot(path=str(artifacts / f"bound-calendar-warning-{name}.png"), full_page=True)
            page.get_by_role("banner").get_by_role("button", name="返回聚焦流").click()
            expect(workspace).to_have_count(0)

        old_prompt = (
            "Draft fixture\n\n【固定格式回执模板】\n[回执｜卡片ID：FIXTURE｜Agent：Codex]\n"
            "- 本次进展：<一句话结论>\n- 下一步：<更新后的动作，无则填暂无>\n"
            "- 卡点：<具体阻塞，无则填暂无>\n- 产出正文：<关键交付说明>"
        )
        page.evaluate("""prompt => localStorage.setItem(
            'workbench.dispatchDraft.v1.CARD-UI-19065-CALENDAR-DELETED',
            JSON.stringify({channel: 'direct_chat', prompt})
        )""", old_prompt)
        page.goto(f"{base_url}/#/card/CARD-UI-19065-CALENDAR-DELETED?dispatch", wait_until="networkidle")
        page.reload(wait_until="networkidle")
        channels = page.get_by_role("combobox", name="派单通道")
        expect(channels).to_have_text("卡内会话")
        expect(page.get_by_role("textbox", name="派单提示词")).to_have_value("Draft fixture")
        channels.click()
        expect(page.get_by_role("option")).to_have_text(["卡内会话", "发送到 Orca"])
        page.keyboard.press("Escape")
        expect(page.get_by_role("button", name="打开派单工作台")).to_be_visible()
        expect(page.get_by_text("展开终端", exact=True)).to_have_count(0)
        page.get_by_role("banner").get_by_role("button", name="返回聚焦流").click()

        # The daily brief shows exactly the five structured sections and no detail tab.
        for width, height, name in ((1440, 960, "desktop"), (390, 844, "mobile")):
            page.set_viewport_size({"width": width, "height": height})
            page.get_by_role("button", name="每日简报", exact=True).click()
            brief = page.get_by_role("dialog")
            expect(brief).to_be_visible()
            expect(brief.locator("section > h3")).to_have_count(5)
            assert page.get_by_text("完整明细", exact=True).count() == 0
            assert brief.get_by_role("tab").count() == 0
            no_horizontal_overflow(page, width)
            page.screenshot(path=str(artifacts / f"brief-drawer-{name}.png"), full_page=True)
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog")).to_have_count(0)

        # Deleting a local schedule needs a second, explicit confirmation; cancelling keeps it.
        page.set_viewport_size({"width": 1440, "height": 960})
        row = page.get_by_role("button", name=re.compile("Synthetic source deletion check"))
        row.click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="删除", exact=True).click()
        expect(dialog.get_by_role("status").filter(has_text="确认从本机删除此事项")).to_be_visible()
        expect(dialog.get_by_role("button", name="确认删除", exact=True)).to_be_visible()
        no_horizontal_overflow(page, 1440)
        page.screenshot(path=str(artifacts / "source-delete-desktop.png"), full_page=True)
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(row).to_have_count(1)
        assert page.request.get(f"{base_url}/api/overview?local_only=1").ok

        page.set_viewport_size({"width": 390, "height": 844})
        row.click()
        dialog.get_by_role("button", name="删除", exact=True).click()
        expect(dialog.get_by_role("button", name="确认删除", exact=True)).to_be_visible()
        no_horizontal_overflow(page, 390)
        page.screenshot(path=str(artifacts / "source-delete-mobile.png"), full_page=True)
        with page.expect_response(lambda response: response.url.endswith("/api/source/delete") and response.status == 200):
            dialog.get_by_role("button", name="确认删除", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(row).to_have_count(0)
        assert not errors, errors
        browser.close()
    print("FEEDBACK_19065_BROWSER_ACCEPTANCE_OK desktop=1440x960 mobile=390x844 brief=five-sections warning=visible-no-overflow cancel=preserved confirm=deleted")


if __name__ == "__main__":
    with live_server() as (port, data_dir, artifacts):
        seed_synthetic_preview(port, data_dir)
        check_browser(port, artifacts)
