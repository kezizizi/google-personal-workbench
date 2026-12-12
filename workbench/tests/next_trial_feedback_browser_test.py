#!/usr/bin/env python3
"""Browser contract tests for issue #148 (trial feedback: calendar todo actions, board summary, card right rail, dispatch default assistants).

Runs against a private server with synthetic data; pages are switched to the new version through localStorage.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, versions_script  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = versions_script("next", settings="legacy")
LONG_BACKGROUND = "背景很长很长的一段说明。" * 80
LONG_DIR_NAME = "非常非常长的执行目录名称" * 6


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures
    from store import Actor

    assert DATA_DIR == data_dir
    update_settings(complete=True, time_zone="Asia/Shanghai", tools=["Claude", "Codex"])
    empty_graph = {"version": 1, "nodes": [], "edges": []}
    long_dir = data_dir / LONG_DIR_NAME / LONG_DIR_NAME
    long_dir.mkdir(parents=True, exist_ok=True)
    store_fixtures.seed(projects={
        "categories": [{"id": "course", "name": "课程", "icon": "layers", "color": "mist"}],
        "projects": [
            {"id": "CARD-FB-1", "name": "论文初稿", "category": "course", "status": "needs_verification", "goal": "写完初稿",
             "background": LONG_BACKGROUND, "completion_criteria": LONG_BACKGROUND, "workspace_dir": str(long_dir),
             "action_graph": empty_graph},
            {"id": "CARD-FB-2", "name": "路线图", "category": "course", "status": "in_progress", "goal": "对齐",
             "background": "短背景", "action_graph": {"version": 1, "nodes": [
                 {"id": "n1", "text": "第一步", "owner": "agent", "agents": ["Claude"], "status": "in_progress", "blocker": "", "x": 28, "y": 28, "w": 210},
                 {"id": "n2", "text": "第二步", "owner": "agent", "agents": ["Codex"], "status": "in_progress", "blocker": "", "x": 270, "y": 28, "w": 210},
                 {"id": "n3", "text": "第三步", "owner": "human", "status": "in_progress", "blocker": "", "x": 28, "y": 160, "w": 210},
             ], "edges": []}},
        ],
    })
    store = store_fixtures.default_store()
    store.create_candidate({"summary": "候选甲", "kind": "task"}, Actor())
    store.create_candidate({"summary": "候选乙", "kind": "task"}, Actor())
    store.close()


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            url = f"http://127.0.0.1:{port}/"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="Asia/Shanghai")
            ctx.add_init_script("if (!sessionStorage.getItem('seeded')) { localStorage.clear(); sessionStorage.setItem('seeded', '1'); "
                                + VERSIONS + " }")
            page = ctx.new_page()
            page.clock.set_fixed_time(datetime(2031, 5, 8, 3, 15, tzinfo=timezone.utc))
            errors, http_errors = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            page.goto(url)
            csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")

            def post(path, body):
                response = page.request.post(f"{url}{path}", headers={"X-CSRF-Token": csrf}, data=body)
                assert response.ok, response.text()
                return response.json()

            def create(**fields):
                return post("api/store/calendar-entries", {"op": "create", "fields": fields})["item"]

            def entries():
                return page.request.get(f"{url}api/store/calendar-entries").json()["items"]

            def entry(title):
                return next(item for item in entries() if item["title"] == title)

            # ---- 6. Board summary equals the inbox (badge) and updates on return -------------------------------
            page.goto(url + "#/")
            summary = page.get_by_role("region", name="待处理摘要")
            expect(summary).to_contain_text("2 件事")
            expect(summary).to_contain_text("2 条候选卡")
            expect(summary).not_to_contain_text("待核验")  # the needs_verification CARD is not an inbox item
            page_total = page.evaluate("async () => (await (await fetch('/api/overview')).json()).candidate_count")
            assert page_total == 2, page_total
            candidates = page.request.get(f"{url}api/inbox?state=pending&type=candidate").json()["items"]
            assert len(candidates) == 2, candidates
            page.goto(url + "#/inbox")
            expect(page.get_by_role("tab", name=re.compile(r"待处理 2"))).to_be_visible()
            target = candidates[0]["candidate"]
            post("api/inbox/candidates", {"action": "ignore", "items": [{"id": target["id"], "expected_revision": target["revision"], "reason": "测试"}]})
            page.goto(url + "#/")
            expect(summary).to_contain_text("1 件事")
            expect(summary).to_contain_text("1 条候选卡")

            # ---- 7. Card right rail never leaves the viewport -------------------------------------------------
            for width, height in ((1440, 900), (1280, 720), (1024, 640)):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(url + "#/card/CARD-FB-1")
                page.evaluate("() => localStorage.setItem('pw_card_right_collapsed', '0')")
                page.reload()
                rail = page.locator(".next-card-side-col")
                expect(rail).to_be_visible()
                for index in range(4):
                    create(kind="event", title=f"关联日程{index}", card_id="CARD-FB-1", start_at=f"2031-05-1{index}T10:00", end_at=f"2031-05-1{index}T11:00")
                page.reload()
                expect(rail).to_be_visible()
                box = rail.bounding_box()
                assert box and box["y"] >= 0 and box["y"] + box["height"] <= height + 0.5, f"rail outside viewport at {width}x{height}: {box}"
                assert box["x"] + box["width"] <= width + 0.5, f"rail wider than viewport at {width}: {box}"
                _assert_no_overflow(page, f"card-{width}")
                page.mouse.wheel(0, 1200)  # scrolling the page keeps the sticky rail inside the viewport
                page.wait_for_timeout(150)
                box = rail.bounding_box()
                assert box and box["y"] + box["height"] <= height + 0.5, f"rail outside viewport after scroll at {width}x{height}: {box}"
            page.set_viewport_size({"width": 1440, "height": 900})

            # ---- 7b. Over-long schedule title / working directory stay inside the rail (user feedback round 2) ----
            long_title = "超长日程标题" + "A" * 40 + "/" + "B" * 30
            long_entry = create(kind="event", title=long_title, card_id="CARD-FB-1", start_at="2031-05-20T10:00", end_at="2031-05-20T11:00")
            for width, height in ((1440, 900), (1280, 720)):
                page.set_viewport_size({"width": width, "height": height})
                page.goto(url + "#/card/CARD-FB-1")
                page.evaluate("() => localStorage.setItem('pw_card_right_collapsed', '0')")
                page.reload()
                rail = page.locator(".next-card-side-col")
                linked = rail.locator(".next-side-panel-card", has_text="关联日程")
                row = linked.get_by_role("button", name=re.compile("超长日程标题")).first
                expect(row).to_be_visible()
                assert row.locator(".next-linked-title").get_attribute("title") == long_title
                workdir = rail.get_by_label("执行目录", exact=True)
                assert workdir.get_attribute("title") == page.evaluate("el => el.value", workdir.element_handle()), "workdir title must be the full path"
                # 首次渲染就滚到末尾：末段文件夹名可见，不用先失焦
                at_end = page.evaluate("el => el.scrollLeft + el.clientWidth >= el.scrollWidth - 1", workdir.element_handle())
                assert at_end, ("long workdir should show its tail on first render", page.evaluate("el => [el.scrollLeft, el.clientWidth, el.scrollWidth, el.value.length, document.activeElement === el]", workdir.element_handle()))
                sizes = page.evaluate("""() => [...document.querySelectorAll('.next-card-side-col, .next-card-side-col .next-side-panel-card')]
                    .map(el => [el.className, el.scrollWidth, el.clientWidth])""")
                for name, scroll_w, client_w in sizes:
                    assert scroll_w <= client_w, f"rail element overflows at {width}: {name} {scroll_w}>{client_w}"
                title_box = row.locator(".next-linked-title").bounding_box()
                line_h = page.evaluate("""el => {
                    const probe = el.cloneNode(false);
                    probe.textContent = "测";
                    probe.style.cssText = "position:absolute;visibility:hidden;display:block;width:auto;-webkit-line-clamp:none;line-clamp:none";
                    el.parentElement.appendChild(probe);
                    const h = probe.getBoundingClientRect().height;
                    probe.remove();
                    return h;
                }""", row.locator(".next-linked-title").element_handle())
                assert line_h > 8, line_h
                assert title_box["height"] <= line_h * 2 + 2, f"title not clamped to two lines: {title_box} line={line_h}"
                _assert_no_overflow(page, f"card-long-{width}")
            post("api/store/calendar-entries", {"op": "delete", "id": long_entry["id"], "expected_revision": long_entry["revision"]})
            page.set_viewport_size({"width": 1440, "height": 900})

            # ---- 8. Dispatch default assistants ---------------------------------------------------------------
            page.goto(url + "#/card/CARD-FB-2")
            card = page.locator(".ui-card-next")
            card.get_by_role("tab", name="派单").click()
            picker = card.get_by_role("button", name=re.compile(r"已选 \d 位助手|选择执行助手"))
            expect(picker).to_have_text(re.compile(r"已选 2 位助手"))  # nothing selected -> union over the whole card

            def checked(name):
                picker.click()
                state = card.get_by_role("checkbox", name=name).is_checked()
                page.keyboard.press("Escape")
                return state

            card.get_by_role("tab", name="行动图").click()
            card.locator("[data-step-node='n1']").click()
            card.get_by_role("tab", name="派单").click()
            expect(picker).to_have_text(re.compile(r"已选 1 位助手"))
            assert checked("Claude") and not checked("Codex")
            card.get_by_role("tab", name="行动图").click()
            card.locator("[data-step-node='n2']").click()  # new selection context -> follows the step's assistant
            card.get_by_role("tab", name="派单").click()
            expect(picker).to_have_text(re.compile(r"已选 1 位助手"))
            assert checked("Codex") and not checked("Claude")
            # manual change wins and survives a reload (draft in localStorage > step assistants)
            picker.click()
            card.get_by_role("checkbox", name="Codex").uncheck()
            card.get_by_role("checkbox", name="Claude").check()
            page.keyboard.press("Escape")
            page.reload()
            card.get_by_role("tab", name="派单").click()
            expect(picker).to_have_text(re.compile(r"已选 1 位助手"))
            assert checked("Claude") and not checked("Codex")

            # ---- calendar ------------------------------------------------------------------------------------
            create(kind="todo", title="提交作业", category="course", due_at="2031-05-08")
            create(kind="todo", title="整理笔记")
            create(kind="todo", title="已做完的杂事", status="done")
            create(kind="todo", title="补交报告", due_at="2031-05-02")
            create(kind="todo", title="每日核对", due_at="2031-05-08", recurrence={"frequency": "daily"})
            create(kind="todo", title="带时间待办", due_at="2031-05-08T14:00")
            create(kind="event", title="小组讨论", start_at="2031-05-08T10:00", end_at="2031-05-08T11:00")
            page.goto(url + "#/calendar")
            grid = page.get_by_role("region", name="每周日程网格")
            expect(grid).to_be_visible()

            # 1-3: todo dialog layout
            grid.get_by_role("button", name="提交作业", exact=False).first.click()
            dialog = page.locator("dialog[open]")
            expect(dialog).to_be_visible()
            expect(dialog.get_by_role("button", name="取消", exact=True)).to_have_count(0)
            expect(dialog.get_by_role("button", name="关闭")).to_be_visible()
            foot = dialog.locator(".ncal-foot")
            done_box = foot.get_by_role("button", name="已完成")
            expect(done_box).to_be_visible()
            expect(done_box).to_have_attribute("aria-pressed", "false")
            done_box.click()
            expect(done_box).to_have_attribute("aria-pressed", "true")
            page.wait_for_timeout(500)  # transition + pop animation
            assert done_box.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(36, 120, 43)"
            done_box.click()
            expect(done_box).to_have_attribute("aria-pressed", "false")
            save_box = foot.get_by_role("button", name="保存").bounding_box()
            done_pos = done_box.bounding_box()
            assert done_pos["x"] < save_box["x"] and abs((done_pos["y"] + done_pos["height"] / 2) - (save_box["y"] + save_box["height"] / 2)) < 24, (done_pos, save_box)
            expect(dialog.locator("fieldset").get_by_role("button", name="已完成")).to_have_count(0)
            due = dialog.locator("label", has_text="截止日期").bounding_box()
            time_btn = dialog.get_by_text("截止时间（可选）").bounding_box()
            assert abs(due["y"] - time_btn["y"]) < 6, f"due date and time should share a row: {due} {time_btn}"
            link = dialog.locator(".ncal-link-row").bounding_box()
            repeat_label = dialog.get_by_label("重复", exact=True).bounding_box()
            assert link["y"] < repeat_label["y"], f"link row should sit above repeat: {link} {repeat_label}"
            page.keyboard.press("Escape")
            expect(dialog).to_be_hidden()

            # event dialog keeps delete + save, still no cancel
            grid.get_by_role("button", name="小组讨论").click()
            expect(dialog.get_by_role("button", name="删除", exact=True)).to_be_visible()
            expect(dialog.get_by_role("button", name="保存", exact=True)).to_be_visible()
            expect(dialog.get_by_role("button", name="取消", exact=True)).to_have_count(0)
            dialog.get_by_role("button", name="关闭").click()
            expect(dialog).to_be_hidden()

            # narrow width: due date / time may wrap, no horizontal overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(url + "#/calendar")
            page.set_viewport_size({"width": 1440, "height": 900})

            # 带具体时间的待办：圆圈包裹层不能让条目塌陷，仍在 5/8 当天列里，宽高正常，并与同日活动处于同一列范围
            timed = grid.locator(".ncal-todo-wrap", has_text="带时间待办")
            expect(timed).to_have_count(1)
            tbox, cbox = timed.bounding_box(), grid.locator("[data-day-column='2031-05-08']").bounding_box()
            assert tbox["width"] > 40 and tbox["height"] > 10, tbox
            assert cbox["x"] - 2 <= tbox["x"] and tbox["x"] + tbox["width"] <= cbox["x"] + cbox["width"] + 2, (tbox, cbox)
            # 4: circle toggles without opening the dialog
            circle = grid.locator(".ncal-todo-wrap", has_text="提交作业").get_by_role("button", name="完成", exact=True)
            expect(circle).to_have_attribute("aria-pressed", "false")
            circle.focus()
            page.keyboard.press("Enter")
            expect(dialog).to_have_count(0)
            expect(circle).to_have_attribute("aria-pressed", "true")
            assert entry("提交作业")["status"] == "done"
            circle.click()
            expect(circle).to_have_attribute("aria-pressed", "false")
            assert entry("提交作业")["status"] == "open"
            expect(dialog).to_have_count(0)
            # recurring todo: completes only that occurrence
            series = grid.locator(".ncal-todo-wrap", has_text="每日核对").first
            series.get_by_role("button", name="完成", exact=True).click()
            expect(series.get_by_role("button", name="完成", exact=True)).to_have_attribute("aria-pressed", "true")
            assert entry("每日核对")["status"] != "done"
            assert "2031-05-08" in entry("每日核对")["completed_occurrence_dates"], entry("每日核对")

            # 5: undated list hides done by default, toggle remembered, badge counts open only
            undated = page.locator('[aria-label="无截止日期的待办"]')
            expect(undated.get_by_role("button", name="整理笔记")).to_be_visible()
            expect(undated.get_by_role("button", name="已做完的杂事")).to_have_count(0)
            expect(undated.locator(".ncal-count")).to_have_text("1")
            expect(undated.get_by_role("checkbox", name="显示已完成")).to_have_count(0)
            undated.get_by_role("button", name="更多（无截止日期的待办）", exact=True).click()
            page.get_by_role("checkbox", name="显示已完成").click()
            page.keyboard.press("Escape")
            expect(undated.get_by_role("button", name="已做完的杂事")).to_be_visible()
            expect(undated.locator(".ncal-count")).to_have_text("1")
            page.reload()
            expect(page.locator('[aria-label="无截止日期的待办"]').get_by_role("button", name="已做完的杂事")).to_be_visible()
            # 没有已完成项时入口消失且不影响列表；出现已完成项后按已记住的选择显示，并仍能在浮层里关掉
            done_entry = entry("已做完的杂事")
            post("api/store/calendar-entries", {"op": "update", "id": done_entry["id"], "expected_revision": done_entry["revision"], "fields": {"status": "open"}})
            page.reload()
            undated = page.locator('[aria-label="无截止日期的待办"]')
            expect(undated.get_by_role("button", name="已做完的杂事")).to_be_visible()
            expect(undated.get_by_role("button", name="更多（无截止日期的待办）", exact=True)).to_have_count(0)
            done_entry = entry("已做完的杂事")
            post("api/store/calendar-entries", {"op": "update", "id": done_entry["id"], "expected_revision": done_entry["revision"], "fields": {"status": "done"}})
            page.reload()
            undated = page.locator('[aria-label="无截止日期的待办"]')
            expect(undated.get_by_role("button", name="已做完的杂事")).to_be_visible()  # 记住的选择仍生效
            more = undated.get_by_role("button", name="更多（无截止日期的待办）", exact=True)
            more.click()
            page.get_by_role("checkbox", name="显示已完成").click()
            page.keyboard.press("Escape")
            expect(undated.get_by_role("button", name="已做完的杂事")).to_have_count(0)
            # 键盘顺序：折叠头先于「更多」按钮；按钮与折叠头同一行、不遮挡
            order = page.evaluate("""() => {
                const sec = document.querySelector('.ncal-undated');
                const items = [...sec.querySelectorAll('summary, button.next-btn, button')];
                const s = sec.querySelector('summary').getBoundingClientRect();
                const b = sec.querySelector('.ncal-more button').getBoundingClientRect();
                return {summaryFirst: items[0].tagName === 'SUMMARY', overlap: !(b.left >= s.right - 1 || b.right <= s.left + 1 || b.top >= s.bottom || b.bottom <= s.top)};
            }""")
            assert order["summaryFirst"] and not order["overlap"], order
            overdue = page.locator('[aria-label="逾期的待办"]')
            expect(overdue.get_by_role("button", name="补交报告")).to_be_visible()

            assert not errors, f"Console/page errors: {errors}"
            assert not http_errors, f"HTTP >=400 errors: {http_errors}"
        finally:
            browser.close()


class NextTrialFeedbackBrowserTests(unittest.TestCase):
    def test_trial_feedback_contract(self):
        run_suite()


if __name__ == "__main__":
    unittest.main()
