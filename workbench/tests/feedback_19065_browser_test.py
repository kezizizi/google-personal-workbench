"""Browser acceptance for source delete confirmations and responsive drawer layout."""
import json
import os
import datetime as dt
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "docs" / "acceptance-19065"


def seed_synthetic_preview():
    os.environ.setdefault("WORKBENCH_MODE", "test")
    os.environ.setdefault("WORKBENCH_PROFILE", "private")
    os.environ.setdefault("WORKBENCH_PORT", "18920")
    sys_path = str(ROOT / "workbench")
    import sys
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    import config
    import server

    expected = ROOT / ".workbench-test" / "18920"
    assert config.TEST_MODE and config.WORKBENCH_PROFILE == "private" and config.PORT == 18920
    assert config.DATA_DIR.resolve() == expected.resolve()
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
    schedules = server.load_json(server.LOCAL_SCHEDULES_JSON)
    items = schedules.setdefault("items", [])
    items[:] = [item for item in items if item.get("id") != "LS-UI-FIXTURE"]
    date = (server.workbench_now().date() + dt.timedelta(days=1)).isoformat()
    items.append({
        "id": "LS-UI-FIXTURE", "kind": "event", "name": "Synthetic source deletion check",
        "category": "workbench", "status": "in_progress", "start_at": date,
        "end_at": (server.workbench_now().date() + dt.timedelta(days=2)).isoformat(),
        "due_at": date, "created_at": server.workbench_now().isoformat(),
    })
    server.atomic_write_json(server.LOCAL_SCHEDULES_JSON, schedules)
    config.BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    titles = (
        "① 今日与 48h 日程速览", "② 今日行动建议", "③ 需你拍板 / 回复",
        "④ 新增硬 DDL / 突发变动", "⑤ 自动执行回执",
    )
    (config.BRIEFS_DIR / "2099-01-01_human.md").write_text(
        "\n\n".join(f"## {title}\n\n合成验收内容" for title in titles), encoding="utf-8")


def main():
    seed_synthetic_preview()
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        browser = playwright.chromium.launch(headless=True, executable_path=str(edge) if edge.is_file() else None)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("localStorage.setItem('workbench_overview_cache_v1', JSON.stringify({projects: [], agent_brief: {content: 'synthetic legacy fixture'}}))")
        page.goto("http://127.0.0.1:18920/", wait_until="networkidle")
        assert not page.evaluate("Object.hasOwn(JSON.parse(localStorage.getItem('workbench_overview_cache_v1')), 'agent_brief')")
        warning = page.locator('[data-pid="CARD-UI-19065-CALENDAR-DELETED"] .card-source-warning')
        warning.wait_for()
        assert warning.inner_text() == "关联的 Google 日程已删除，事务卡仍保留。"
        warning_box = warning.bounding_box()
        assert warning_box and warning_box["x"] >= 0 and warning_box["x"] + warning_box["width"] <= 1440
        page.screenshot(path=str(ARTIFACTS / "bound-calendar-warning-desktop.png"), full_page=True)
        page.locator("#btn-brief").click()
        brief = page.locator("#brief-drawer")
        assert brief.is_visible()
        assert page.locator("#brief-drawer #brief-content h2").count() == 5
        assert page.get_by_text("完整明细", exact=True).count() == 0
        assert page.locator("#brief-drawer .btab").count() == 0
        page.screenshot(path=str(ARTIFACTS / "brief-drawer-desktop.png"), full_page=True)
        page.locator('#brief-drawer button[data-close="brief-drawer"]').click()
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(100)
        mobile_warning = page.locator('[data-pid="CARD-UI-19065-CALENDAR-DELETED"] .card-source-warning')
        mobile_box = mobile_warning.bounding_box()
        assert mobile_box and mobile_box["x"] >= 0 and mobile_box["x"] + mobile_box["width"] <= 390
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(ARTIFACTS / "bound-calendar-warning-mobile.png"), full_page=True)
        page.locator("#btn-brief").click()
        assert page.locator("#brief-drawer").is_visible()
        assert page.locator("#brief-drawer #brief-content h2").count() == 5
        assert page.locator("#brief-drawer .drawer-panel").evaluate("e => e.scrollWidth <= e.clientWidth")
        assert page.get_by_text("完整明细", exact=True).count() == 0
        page.screenshot(path=str(ARTIFACTS / "brief-drawer-mobile.png"), full_page=True)
        page.locator('#brief-drawer button[data-close="brief-drawer"]').click()
        page.set_viewport_size({"width": 1440, "height": 960})
        row = page.locator('.tl-item[data-tl-id="LS-UI-FIXTURE"]')
        row.wait_for()
        row.click()
        modal = page.locator("#source-detail-modal")
        modal.wait_for(state="visible")

        def layout():
            return page.evaluate("""() => {
              const ids = ['#source-detail-modal', '#source-detail-modal .modal-card',
                '#source-detail-modal .drawer-actions', '.source-detail-leading-actions',
                '.source-detail-actions', '#src-title-trigger'];
              const boxes = Object.fromEntries(ids.map((s) => {
                const e = document.querySelector(s), r = e.getBoundingClientRect();
                return [s, {x:r.x, width:r.width, right:r.right, scrollWidth:e.scrollWidth, clientWidth:e.clientWidth}];
              }));
              boxes.icons = [...document.querySelectorAll('#src-title-trigger .icon')].map(e => {
                const r=e.getBoundingClientRect(); return {width:r.width,height:r.height};
              });
              boxes.window = {width:innerWidth, scrollWidth:document.documentElement.scrollWidth};
              return boxes;
            }""")

        desktop = layout()
        assert desktop[".source-detail-leading-actions"]["x"] < desktop[".source-detail-actions"]["x"]
        assert all(icon["width"] >= 18 and icon["height"] >= 18 for icon in desktop["icons"])
        page.screenshot(path=str(ARTIFACTS / "source-delete-desktop.png"), full_page=True)

        dialogs = []
        page.once("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
        page.locator("#btn-src-delete").click()
        assert dialogs == ["确认从工作台删除「Synthetic source deletion check」？"], dialogs
        assert page.locator("#source-detail-modal").is_visible()
        assert page.request.get("http://127.0.0.1:18920/api/overview?local_only=1").ok

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(200)
        mobile = layout()
        assert mobile["window"]["scrollWidth"] <= mobile["window"]["width"], mobile
        assert mobile["#source-detail-modal .drawer-actions"]["scrollWidth"] <= mobile["#source-detail-modal .drawer-actions"]["clientWidth"], mobile
        page.screenshot(path=str(ARTIFACTS / "source-delete-mobile.png"), full_page=True)

        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(lambda response: response.url.endswith("/api/source/delete") and response.status == 200):
            page.locator("#btn-src-delete").click()
        assert page.locator("#source-detail-modal").evaluate("e => e.classList.contains('hidden')")
        assert not page.locator('.tl-item[data-tl-id="LS-UI-FIXTURE"]').count()
        assert not errors, errors
        browser.close()
    print("FEEDBACK_19065_BROWSER_ACCEPTANCE_OK desktop=1440x960 mobile=390x844 brief=five-sections warning=visible-no-overflow cancel=preserved confirm=deleted")


if __name__ == "__main__":
    main()
