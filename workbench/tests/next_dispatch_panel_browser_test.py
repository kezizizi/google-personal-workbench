#!/usr/bin/env python3
"""Browser contract tests for issue #126 (NextDispatchPanel inside NextCardPage)."""

from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AXE_PATH = ROOT / "node_modules" / "axe-core" / "axe.min.js"


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _run_axe(page, label: str):
    assert AXE_PATH.is_file(), f"axe-core not found at {AXE_PATH}"
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("""async () => {
        return await window.axe.run(document, {
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] }
        });
    }""")
    violations = results.get("violations", [])
    assert not violations, f"{label} axe violations: {[(v['id'], [n['target'] for n in v['nodes']]) for v in violations]}"


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(
        complete=True,
        tools=["Claude", "Codex"],
    )
    store_fixtures.seed(
        projects={
            "categories": [
                {"id": "workbench", "name": "工作台", "icon": "layers", "color": "teal"},
            ],
            "projects": [
                {
                    "id": "CARD-DP-1",
                    "name": "实现新版派单面板",
                    "category": "workbench",
                    "status": "in_progress",
                    "goal": "",
                    "background": "需要重做派单面板布局与交互。",
                    "completion_criteria": "",
                    "completed": [],
                    "workspace_dir": str(data_dir),
                    "action_graph": {
                        "version": 1,
                        "nodes": [
                            {"id": "n1", "text": "重构派单面板组件", "owner": "agent", "agents": ["Claude"], "status": "in_progress", "blocker": "", "x": 28, "y": 28, "w": 210},
                        ],
                        "edges": [],
                    },
                },
            ],
        },
    )
    store_fixtures.default_store().close()


def _attach_error_listeners(page, console_errors: list[str], http_errors: list[str]):
    page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: console_errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("response", lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 and "/api/dispatch/orca/options" not in res.url else None)


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            http_errors: list[str] = []
            _attach_error_listeners(page, console_errors, http_errors)

            # Mock assistant accounts/status, generate-prompt, runs, orca, history
            orca_mode = {"ok": False}
            sent_runs: list[dict] = []

            def handle_assistant_accounts(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "Codex": {
                            "models_known": True,
                            "models": {"gpt-5": ["low", "medium", "high"]},
                            "quota": [],
                            "accounts": [],
                        }
                    }),
                )

            def handle_orca_options(route):
                if not orca_mode["ok"]:
                    route.fulfill(
                        status=503,
                        content_type="application/json",
                        body=json.dumps({"error": "Orca 未运行"}),
                    )
                    return
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "agents": ["Claude", "Codex"],
                        "worktrees": [
                            {"selector": "ws-1", "name": "personal-workbench", "branch": "main", "path": "C:/mock/secret/path/repo"},
                        ],
                    }),
                )

            def handle_generate_prompt(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "prompt": "一、核心目标\n- 目标：完成新版派单面板\n- 完成标准：全部契约测试通过\n- 截止时间：今天\n\n二、执行要求\n请按规范实现。",
                        "brief": {
                            "goal": "完成新版派单面板",
                            "completion_criteria": "全部契约测试通过",
                            "recommended_agents": ["Claude"],
                            "preference_ids": [],
                        },
                        "validation": {"status": "ok"},
                        "matched_skills": [],
                        "model_used": "模拟模型",
                        "notice": "",
                    }),
                )

            def handle_runs(route):
                if route.request.method == "POST":
                    payload = json.loads(route.request.post_data or "{}")
                    sent_runs.append(payload)
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"run": {"id": "run-mock-1", "card_id": "CARD-DP-1", "state": "running"}}),
                    )
                    return
                if "/events" in route.request.url:
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"events": []}),
                    )
                    return
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"runs": [{"id": "run-mock-1", "card_id": "CARD-DP-1", "agent": "Claude", "role": "lead", "state": "running"}]}),
                )

            def handle_history(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "items": [
                            {
                                "id": "disp-mock-1",
                                "timestamp": "2026-12-11T10:00:00",
                                "channel": "local_cli",
                                "agents": ["Claude"],
                                "generated_prompt": "生成原稿测试文本",
                                "final_prompt": "派单终稿测试文本",
                                "outcome": {"state": "done", "last_summary": "已完成"},
                            }
                        ]
                    }),
                )

            def handle_status(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"state": "done"}),
                )

            page.route("**/api/assistant-accounts*", handle_assistant_accounts)
            page.route("**/api/dispatch/orca/options*", handle_orca_options)
            page.route("**/api/llm/generate-prompt*", handle_generate_prompt)
            page.route(re.compile(r"/api/runs"), handle_runs)
            page.route("**/api/dispatch/history*", handle_history)
            page.route("**/api/dispatch/status*", handle_status)

            # 1. Enable shell=next and card=next
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            for group_name in ("导航框架界面版本", "行动卡界面版本"):
                group = page.get_by_role("radiogroup", name=group_name)
                group.get_by_role("radio", name="新版").click()
                expect(group.get_by_role("radio", name="新版")).to_have_attribute("aria-checked", "true")

            # 2. Open CARD-DP-1 and switch to 派单 tab, collapse right column first to test auto-expand
            page.goto(f"{base}/#/card/CARD-DP-1", wait_until="networkidle")
            card_root = page.locator(".ui-card-next").first
            expect(card_root).to_be_visible()
            card_root.get_by_role("button", name="收起右栏").click()
            expect(card_root.get_by_role("button", name="展开右侧属性栏")).to_be_visible()

            card_root.get_by_role("tab", name="派单").click()
            panel = card_root.locator("#next-panel-dispatch")
            expect(panel).to_be_visible()

            # Verify no goal/completion_criteria inputs inside dispatch panel (DISPATCH-02.03)
            assert panel.get_by_role("textbox", name="目标").count() == 0
            assert panel.get_by_role("textbox", name="完成标准").count() == 0

            # Verify DISPATCH-01.05: 用模型润色指令 is visible next to primary button; 更多设置 is collapsed with tags
            expect(panel.get_by_role("switch", name="用模型润色指令")).to_be_visible()
            more_details = panel.locator("details[data-feature='DISPATCH-01.05']")
            expect(more_details).not_to_have_attribute("open", "")
            more_details.locator("summary").click()
            more_details.get_by_role("switch", name="先出方案").click()
            more_details.locator("summary").click()
            expect(more_details.locator("summary")).to_contain_text("先出方案")

            # 3. DISPATCH-01.01 & DISPATCH-01.04: Select two assistants, verify lead selection & disabled send reason
            picker_btn = panel.locator("[data-feature='DISPATCH-01.01']")
            picker_btn.click()
            picker_popover = panel.get_by_role("dialog", name="选择执行助手")
            expect(picker_popover).to_be_visible()
            picker_popover.get_by_role("checkbox", name="Claude").check()
            picker_popover.get_by_role("checkbox", name="Codex").check()
            page.keyboard.press("Escape")
            expect(picker_popover).to_be_hidden()

            # DISPATCH-01.04: 多助手未设主导时，生成被拦下并写明原因；非主导助手不显示模型选择
            primary_btn = panel.locator("[data-feature='DISPATCH-03.01']")
            expect(primary_btn).to_be_disabled()
            expect(panel.get_by_text("多助手派单需先设一位主导助手").first).to_be_visible()
            assert panel.get_by_label("Codex 模型").count() == 0
            set_lead_btns = panel.locator("[data-feature='DISPATCH-01.04']").get_by_role("button", name="设为主导")
            expect(set_lead_btns.first).to_be_visible()
            set_lead_btns.first.click()
            expect(panel.locator("[data-feature='DISPATCH-01.04']").get_by_text("主导", exact=True)).to_be_visible()

            # DISPATCH-01.03: 模型与推理强度常驻在主导助手旁（后端只用主导助手的选择），额度单行
            expect(panel.get_by_label("Claude 模型")).to_be_visible()
            assert panel.get_by_label("Codex 模型").count() == 0
            expect(panel.get_by_text("多助手时只有主导助手可选模型").first).to_be_visible()
            expect(panel.get_by_text("额度未接入").first).to_be_visible()

            # 4. DISPATCH-02.02 & DISPATCH-03.01: Primary button shows 生成指令, generates, writes back goal/criteria, auto-expands right rail, triggers leave guard
            primary_btn = panel.locator("[data-feature='DISPATCH-03.01']")
            expect(primary_btn).to_contain_text("生成指令")
            primary_btn.click()

            # After generation: goal & completion_criteria written to card, right column auto-expanded, dirty state active
            expect(card_root.get_by_role("textbox", name="目标")).to_have_value("完成新版派单面板")
            expect(card_root.get_by_role("button", name="收起右栏")).to_be_visible()
            expect(card_root.get_by_role("textbox", name="完成标准")).to_have_value("全部契约测试通过")
            expect(card_root.get_by_text("有未保存的修改")).to_be_visible()

            # Primary button now shows 发给助手, secondary 重新生成 visible
            expect(primary_btn).to_contain_text("发给助手")
            regen_btn = panel.get_by_role("button", name="重新生成")
            expect(regen_btn).to_be_visible()
            expect(regen_btn).to_have_attribute("data-feature", "DISPATCH-02.02")

            # Verify leave guard triggers when navigating away with unsaved generated fields
            page.get_by_role("link", name="返回看板").click()
            leave_dialog = page.locator("dialog[data-feature='CARD-01.03']")
            expect(leave_dialog).to_be_visible()
            leave_dialog.get_by_role("button", name="留在这里").click()
            expect(leave_dialog).to_be_hidden()

            # 5. DISPATCH-01.02: Switch to 交给 Orca -> Orca unavailable state, no "Orca 首发助手" select
            channel_group = panel.locator("[data-feature='DISPATCH-01.02']").first
            channel_group.get_by_role("radio", name="交给 Orca").click()
            expect(panel.get_by_role("status").filter(has_text="Orca 未运行")).to_be_visible()
            assert panel.get_by_label("Orca 首发助手").count() == 0
            # Re-generate for Orca channel -> primary button becomes 发送到 Orca and is disabled while Orca is down
            expect(primary_btn).to_contain_text("生成指令")
            primary_btn.click()
            expect(primary_btn).to_contain_text("发送到 Orca")
            expect(primary_btn).to_be_disabled()

            # Make Orca available -> workspace dropdown shows project name & branch, NOT local path
            orca_mode["ok"] = True
            panel.get_by_role("button", name="重试").click()
            ws_select = panel.get_by_label("Orca 工作区")
            expect(ws_select).to_be_enabled()
            ws_text = ws_select.inner_text()
            assert "personal-workbench" in ws_text and "main" in ws_text
            assert "C:/mock/secret/path" not in ws_text
            expect(primary_btn).to_be_enabled()

            # Switch back to 本机运行, generate & send (mocked) -> auto-saves card and starts run
            channel_group.get_by_role("radio", name="本机运行").click()
            primary_btn.click()
            expect(primary_btn).to_contain_text("发给助手")
            expect(primary_btn).to_be_enabled()
            primary_btn.click()
            expect(page).to_have_url(re.compile(r"#/dispatch/"))
            assert len(sent_runs) == 1, f"Expected 1 mocked run, got {len(sent_runs)}"

            # 6. Navigate back to card dispatch tab to test DISPATCH-04.01 & DISPATCH-04.02 + axe + mobile
            page.goto(f"{base}/#/card/CARD-DP-1", wait_until="networkidle")
            card_root.get_by_role("tab", name="派单").click()
            panel = card_root.locator("#next-panel-dispatch")
            expect(panel.locator("[data-feature='CARD-05.03']")).to_be_visible()
            panel.locator("[data-feature='DISPATCH-04.01']").get_by_role("button", name="派单历史").click()
            expect(panel.get_by_role("article").get_by_text("本机运行")).to_be_visible()
            expect(panel.get_by_role("button", name="在工作台查看")).to_be_visible()
            panel.get_by_role("button", name="查看派单日志").first.click()
            expect(panel.get_by_label("派单终稿")).to_be_visible()

            _run_axe(page, "next-dispatch-panel-desktop-1440")
            _assert_no_overflow(page, "next-dispatch-panel-desktop-1440")

            page.set_viewport_size({"width": 390, "height": 844})
            _run_axe(page, "next-dispatch-panel-mobile-390")
            _assert_no_overflow(page, "next-dispatch-panel-mobile-390")

            unexpected_console = [e for e in console_errors if "503 (Service Unavailable)" not in e]
            assert not unexpected_console, f"Console errors: {unexpected_console}"
            assert not http_errors, f"HTTP >=400 errors: {http_errors}"
        finally:
            browser.close()


class NextDispatchPanelBrowserTests(unittest.TestCase):
    def test_next_dispatch_panel_contract_and_a11y(self):
        run_suite()


if __name__ == "__main__":
    unittest.main()
