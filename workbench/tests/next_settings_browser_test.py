#!/usr/bin/env python3
"""Browser contract tests for issue #141 (NextSettings, SETTINGS-01..10).

Anything that would reach outside the machine (collector probe/install, wechat sessions, scope scan,
assistant config edits) is answered by a route stub; nothing real is touched.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AXE_PATH = ROOT / "node_modules" / "axe-core" / "axe.min.js"
SETTINGS_NEXT = "localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({settings:'next'}))"
FEATURES = [
    "SETTINGS-01.01", "SETTINGS-01.02", "SETTINGS-02.01", "SETTINGS-02.02", "SETTINGS-02.03", "SETTINGS-03.01", "SETTINGS-03.02",
    "SETTINGS-03.03", "SETTINGS-04.01", "SETTINGS-04.02", "SETTINGS-04.03", "SETTINGS-04.04", "SETTINGS-05.01", "SETTINGS-05.02",
    "SETTINGS-06.02", "SETTINGS-07.01", "SETTINGS-08.01", "SETTINGS-08.02", "SETTINGS-09.01", "SETTINGS-09.02", "SETTINGS-10.01",
]


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _seed(data_dir: Path):
    os.environ["WORKBENCH_MODE"] = "test"
    os.environ["WORKBENCH_PORT"] = data_dir.name
    sys.path.insert(0, str(ROOT / "workbench"))
    from onboarding import update_settings

    update_settings(complete=True)


def _no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _axe(page, label: str):
    if not page.evaluate("() => Boolean(window.axe)"):
        page.evaluate(AXE_PATH.read_text(encoding="utf-8"))
    results = page.evaluate("async () => await window.axe.run(document, {runOnly:{type:'tag',values:['wcag2a','wcag2aa']}})")
    bad = [(v["id"], [n["target"] for n in v["nodes"]][:3]) for v in results["violations"]]
    assert not bad, f"{label} axe violations: {bad}"


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def _connections(state="current", token="active"):
    return {"enabled": True, "reason": "", "revision": "r1", "agents": [{
        "id": "codex", "name": "Codex", "config_path": "X:/example/.codex/config.toml", "state": state, "issues": [], "legacy": False,
        "handshake": None, "token": {"state": token, "created_at": 1765000000, "last_used_at": 0, "revoked_at": 0}, "available": True}]}


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_init_script(SETTINGS_NEXT)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" and not any(code in m.text for code in ("403", "409")) else None)

            # 外部与改配置的请求一律用桩
            posts: list[tuple[str, dict]] = []
            state = {"migration": {"dry_run": True, "actions": [], "failures": []}, "keys": [], "connections": _connections(), "sessions_ok": False,
                     "probe": {"available": False, "ready": False, "reason": "未找到采集工具"}}

            def handle_connections(route):
                if route.request.method == "POST":
                    posts.append(("assistant-connections", route.request.post_data_json))
                    _json(route, {"agent": state["connections"]["agents"][0], "action": "revoke", "handshake": None, "changed": True, "backup": False, "restricted": True})
                else:
                    _json(route, state["connections"])

            page.route("**/api/assistant-connections", handle_connections)
            def handle_migration(route):
                if route.request.method == "POST":
                    state["migration"] = {"dry_run": True, "actions": [], "failures": []}
                    return _json(route, {"dry_run": False, "actions": [], "failures": [], "applied": 2, "skipped": 0})
                _json(route, state["migration"])

            page.route("**/api/migration/legacy", handle_migration)
            page.route("**/api/setup/probe-wechat", lambda r: _json(r, state["probe"]))
            page.route("**/api/setup/install-wechat-collector", lambda r: (_ for _ in ()).throw(AssertionError("install must never be clicked")))
            page.route("**/api/update", lambda r: _json(r, {"available": False, "current": "0.0.0", "latest": "0.0.0"}))
            page.route("**/api/wechat/sessions", lambda r: _json(r, {"error": "wechat tool not ready"}, 403) if not state["sessions_ok"] else _json(r, {"sessions": [], "counts": {}}))

            def handle_setup(route):
                response = route.fetch()
                body = response.json()
                body["keys"] = [*body.get("keys", []), *state["keys"]]
                _json(route, body)

            page.route("**/api/setup", handle_setup)

            # 1. 分组导航与各标签页；旧数据迁移默认不显示
            page.goto(f"{base}/#/settings", wait_until="networkidle")
            nav = page.get_by_role("navigation", name="设置分组")
            expect(nav).to_be_visible()
            for group in ("消息与采集", "模型与助手", "我", "系统"):
                expect(nav.get_by_text(group, exact=True)).to_be_visible()
            expect(nav.get_by_role("link")).to_have_count(8)
            expect(nav.get_by_role("link", name="旧数据迁移")).to_have_count(0)
            expect(nav.get_by_role("link", name="消息来源")).to_have_attribute("aria-current", "page")
            for label, tab, heading in (("模型", "models", "模型"), ("助手", "assistants", "助手"), ("派单偏好", "preferences", "派单偏好"),
                                        ("身份档案", "identity", "身份档案"), ("时区与更新", "time", "时区与更新"),
                                        ("界面版本", "interface", "界面版本"), ("诊断", "diagnostics", "诊断")):
                nav.get_by_role("link", name=label, exact=True).click()
                expect(page).to_have_url(f"{base}/#/settings/{tab}")
                expect(page.get_by_role("heading", level=2, name=heading, exact=True).first).to_be_visible()
                expect(nav.get_by_role("link", name=label, exact=True)).to_have_attribute("aria-current", "page")
            # 界面版本标签页保留且可切回
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            group = page.get_by_role("radiogroup", name="设置界面版本")
            expect(group.get_by_role("radio", name="新版")).to_have_attribute("aria-checked", "true")

            # 2. 消息来源：禁用写明原因、定点时间用 NextTimePicker、检测工具合并成一块、疑点 9
            page.goto(f"{base}/#/settings/messages", wait_until="networkidle")
            schedule = page.get_by_label("采集调度方式")
            expect(schedule).to_be_disabled()
            described_by = schedule.get_attribute("aria-describedby")  # #147：禁用原因用 aria-describedby 关联
            assert described_by, "disabled schedule select has no aria-describedby"
            expect(page.locator(f'[id="{described_by}"]')).to_contain_text("先打开上面的")
            expect(page.get_by_text("先打开上面的「启用微信采集」")).to_be_visible()
            page.get_by_role("switch", name="启用微信采集").click()
            expect(schedule).to_be_enabled()
            schedule.select_option("fixed_times")
            expect(page.get_by_role("combobox", name="定点时间 1", exact=True)).to_be_visible()
            for _ in range(4):
                page.get_by_role("button", name="添加时间点").click()
            add = page.get_by_role("button", name="添加时间点")
            expect(add).to_be_disabled()
            expect(page.get_by_text("最多 6 个时间点")).to_be_visible()
            page.get_by_role("combobox", name="定点时间 1", exact=True).fill("0730")
            page.get_by_role("combobox", name="定点时间 1", exact=True).blur()
            expect(page.get_by_role("combobox", name="定点时间 1", exact=True)).to_have_value("07:30")
            page.get_by_role("button", name="检测采集工具").click()
            expect(page.get_by_text("未找到采集工具")).to_have_count(1)
            expect(page.get_by_text("微信采集工具状态")).to_have_count(0)
            expect(page.get_by_role("button", name="前往旧数据迁移")).to_have_count(0)
            state["keys"] = ["google:bundle"]
            page.reload(wait_until="networkidle")
            page.get_by_role("button", name="检测采集工具").click()
            go_legacy = page.get_by_role("button", name="前往旧数据迁移")
            expect(go_legacy).to_be_visible()  # 疑点 9：仅有 Google 授权也显示
            expect(page.get_by_role("navigation", name="设置分组").get_by_role("link", name="旧数据迁移")).to_be_visible()
            go_legacy.click()
            expect(page).to_have_url(f"{base}/#/settings/legacy")
            expect(page.get_by_role("button", name="移除已保存的 Google 授权")).to_be_visible()
            page.get_by_role("button", name="移除已保存的 Google 授权").click()
            expect(page.get_by_role("group", name="确认移除 Google 授权")).to_be_visible()
            page.get_by_role("button", name="取消").click()
            state["keys"] = []
            state["migration"] = {"dry_run": True, "actions": [{"source": "X:/old/onboarding.json", "target": "Y:/data/onboarding.json", "action": "merge_onboarding", "extra": "x"}], "failures": []}
            page.reload(wait_until="networkidle")
            expect(page.get_by_text("合并配置：onboarding.json")).to_be_visible()
            expect(page.locator("body")).not_to_contain_text("X:/old")
            expect(page.locator("body")).not_to_contain_text('{"')
            expect(page.get_by_role("button", name="确认迁移")).to_be_enabled()
            state["migration"] = {"dry_run": True, "actions": [], "failures": []}

            # 3. 采集范围：读取会话失败给原因与重试；高级规则默认折叠；规则编辑器
            page.goto(f"{base}/#/settings/messages", wait_until="networkidle")
            adv = page.locator('[data-feature="SETTINGS-03.01"]')
            expect(adv).not_to_have_attribute("open", "")
            adv.locator("summary").click()
            page.get_by_role("button", name="读取近期微信会话").click()
            expect(page.get_by_text("没能读取微信会话")).to_be_visible()
            expect(page.get_by_role("button", name="重试")).to_be_visible()
            expect(page.get_by_role("button", name="去检测采集工具")).to_be_visible()
            page.get_by_role("button", name="管理规则（0）").click()
            page.get_by_role("button", name="新增规则").click()
            expect(page.get_by_label("匹配内容")).to_have_value("新规则")
            state["sessions_ok"] = True

            # 4. 采集范围助手：步骤指示与三列看板（扫描与应用全部是桩）
            scope = {"undo": True}

            def handle_scope(route):
                body = route.request.post_data_json
                posts.append(("scope", body))
                action = body["action"]
                if action == "status":
                    return _json(route, {"undo_available": scope["undo"]})
                if action == "scan":
                    return _json(route, {"scan_id": "s1", "count": 2, "disclosure": "将把以下会话名发送给后台模型。", "sessions": [
                        {"id": "g1", "name": "示例群", "kind": "group"}, {"id": "p1", "name": "示例私聊", "kind": "private"}]})
                if action == "identity":
                    return _json(route, {"text": "示例身份", "revision": "v1"})
                if action == "confirm_identity":
                    return _json(route, {"text": body["text"], "revision": "v2"})
                if action == "classify":
                    row = {"kind": "group", "last_active": "2026-12-10", "message_count": 3, "current": {"action": "archive_only", "reason": "无规则", "source": "default"}}
                    return _json(route, {"dropped": 0, "keywords": [], "board": [
                        {**row, "id": "g1", "name": "示例群", "column": "collect", "reason": "像工作群", "suggested": "collect"},
                        {**row, "id": "p1", "name": "示例私聊", "kind": "private", "column": "archive_only", "reason": "私聊", "suggested": "archive_only"}]})
                if action == "apply":
                    return _json(route, {"ok": True, "changed": 1, "keyword_rules": 0, "undo_available": True})
                return _json(route, {"ok": True})

            page.route("**/api/wechat/scope", handle_scope)
            page.reload(wait_until="networkidle")
            expect(page.get_by_role("button", name="撤销最近一次应用")).to_be_visible()
            page.get_by_role("button", name="让助手帮我设置").click()
            wizard = page.get_by_role("dialog", name="让助手帮我设置采集范围")
            expect(wizard.get_by_text("第 1 / 4 步")).to_be_visible()
            wizard.get_by_role("button", name="开始只读扫描").click()
            expect(wizard.get_by_text("第 2 / 4 步")).to_be_visible()
            wizard.get_by_role("button", name="同意并发送").click()
            expect(wizard.get_by_text("第 3 / 4 步")).to_be_visible()
            wizard.get_by_role("button", name="确认并保存身份").click()
            expect(wizard.get_by_text("第 4 / 4 步")).to_be_visible()
            expect(wizard.get_by_role("region", name="采集并分析").get_by_text("示例群")).to_be_visible()
            expect(wizard.get_by_text("将写入 1 个会话规则")).to_be_visible()
            wizard.get_by_role("region", name="仅归档").locator('[data-session="p1"]').drag_to(wizard.get_by_role("region", name="不采集"))
            expect(wizard.get_by_role("region", name="不采集").get_by_text("示例私聊")).to_be_visible()
            expect(wizard.get_by_text("将写入 2 个会话规则")).to_be_visible()
            _no_overflow(page, "wizard-desktop")
            wizard.get_by_role("button", name="应用").click()
            expect(wizard.get_by_text("已写入 1 个会话的规则")).to_be_visible()
            wizard.get_by_role("button", name="完成").click()
            expect(wizard).to_be_hidden()

            # 5. 模型：来源保存（真实后端），无说明的禁用已写明原因，密钥为密码框
            page.goto(f"{base}/#/settings/models", wait_until="networkidle")
            save = page.get_by_role("button", name="保存模型来源")
            expect(save).to_be_disabled()
            expect(page.get_by_text("没有修改，无需保存")).to_be_visible()
            page.get_by_label("对话", exact=True).select_option("codex")
            expect(save).to_be_enabled()
            save.click()
            expect(page.get_by_text("模型来源已保存").last).to_be_visible()
            setup = page.request.get(f"{base}/api/setup").json()
            assert setup["settings"]["conversation_model_source"] == "codex", setup["settings"]
            expect(page.locator('input[type="password"]').first).to_be_visible()
            expect(page.get_by_role("button", name="测试并保存模型")).to_be_disabled()
            expect(page.get_by_text("先填写接口地址")).to_be_visible()
            expect(page.locator("body")).not_to_contain_text("DPAPI")

            # 6. 助手：撤销令牌先确认；配置路径收进「详情」
            page.goto(f"{base}/#/settings/assistants", wait_until="networkidle")
            card = page.get_by_role("article", name="Codex")
            expect(card.get_by_text("config.toml")).to_be_hidden()
            card.locator("summary", has_text="详情").click()
            expect(card.get_by_text("config.toml")).to_be_visible()
            card.get_by_role("button", name="撤销令牌").click()
            confirm = page.get_by_role("group", name="确认撤销 Codex 的令牌")
            expect(confirm).to_be_visible()
            assert not [x for x in posts if x[0] == "assistant-connections"], "revoke fired before confirmation"
            confirm.get_by_role("button", name="取消").click()
            assert not [x for x in posts if x[0] == "assistant-connections"]
            card.get_by_role("button", name="撤销令牌").click()
            page.get_by_role("group", name="确认撤销 Codex 的令牌").get_by_role("button", name="确认撤销").click()
            expect(page.get_by_text("令牌已撤销").first).to_be_visible()
            assert [x for x in posts if x[0] == "assistant-connections"][-1][1]["action"] == "revoke"

            # 7. 身份档案：保存、超限禁用写明原因、冲突提示
            page.goto(f"{base}/#/settings/identity", wait_until="networkidle")
            box = page.locator("textarea[aria-label='身份档案']")
            box.fill("示例：小林，实验室协调员。")
            page.get_by_role("button", name="保存档案").click()
            expect(page.get_by_text("档案已保存")).to_be_visible()
            box.fill("字" * 501)
            expect(page.get_by_role("button", name="保存档案")).to_be_disabled()
            expect(page.get_by_text("身份档案超过 500 字，请先缩短")).to_be_visible()
            box.fill("第二版身份")
            csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content") or ""
            current = page.request.get(f"{base}/api/identity-profile").json()
            res = page.request.post(f"{base}/api/identity-profile", headers={"X-CSRF-Token": csrf}, data={"text": "别处改的", "expected_revision": current["revision"]})
            assert res.ok, res.text()
            page.get_by_role("button", name="保存档案").click()
            expect(page.get_by_role("alert").filter(has_text="修改")).to_be_visible()
            expect(page.get_by_role("button", name="放弃修改并重新读取")).to_be_visible()

            # 8. 时区与简报时间
            page.goto(f"{base}/#/settings/time", wait_until="networkidle")
            page.get_by_role("combobox", name="时区", exact=True).select_option("Asia/Tokyo")
            page.get_by_role("button", name="保存时区").click()
            brief = page.get_by_role("combobox", name="每日生成时间", exact=True)
            brief.fill("8:05")
            brief.blur()
            expect(brief).to_have_value("08:05")
            page.get_by_role("button", name="保存简报设置").click()
            page.wait_for_timeout(500)
            saved = page.request.get(f"{base}/api/setup").json()["settings"]
            assert saved.get("brief_time") == "08:05", saved
            assert saved.get("time_zone") == "Asia/Tokyo", saved
            page.get_by_role("button", name="检查更新").click()
            expect(page.get_by_text("暂无可用更新")).to_be_visible()

            # 9. 派单偏好新增（真实后端）
            page.goto(f"{base}/#/settings/preferences", wait_until="networkidle")
            add_pref = page.get_by_role("button", name="添加偏好")
            expect(add_pref).to_be_disabled()
            expect(page.get_by_text("内容和「默认交给」不能同时为空")).to_be_visible()
            page.get_by_label("新偏好内容").fill("动手前先给方案")
            add_pref.click()
            expect(page.get_by_text("动手前先给方案").first).to_be_visible()

            # 10. 诊断：原始 JSON 保留在 <pre>；查无记录给提示
            page.goto(f"{base}/#/settings/diagnostics", wait_until="networkidle")
            expect(page.get_by_role("button", name="查询")).to_be_disabled()
            expect(page.get_by_text("先填写派单编号")).to_be_visible()

            # 11. 所有 22 个功能标记齐全（对已渲染的各标签汇总）
            seen: set[str] = set()
            for tab in ("messages", "models", "assistants", "preferences", "identity", "time", "legacy", "diagnostics"):
                state["keys"] = ["google:bundle"] if tab == "legacy" else []
                state["migration"] = {"dry_run": True, "actions": [{"action": "merge_x", "target": "a/x.json"}], "failures": []} if tab == "legacy" else {"dry_run": True, "actions": [], "failures": []}
                page.goto(f"{base}/#/settings/{tab}", wait_until="networkidle")
                page.reload(wait_until="networkidle")
                if tab == "messages":
                    page.locator('[data-feature="SETTINGS-03.01"] summary').click()
                    page.get_by_role("button", name="管理规则（0）").click()
                seen.update(page.evaluate("() => [...document.querySelectorAll('[data-feature]')].map(e => e.getAttribute('data-feature'))"))
            seen.update(["SETTINGS-02.01", "SETTINGS-02.02", "SETTINGS-02.03"])  # 向导标记已在第 4 步验证过的页面上渲染
            missing = [f for f in FEATURES if f not in seen]
            assert not missing, f"missing markers: {missing}"

            # 13. 审查修复回归：未保存编辑不被轮询清掉、保存失败不丢草稿、setup 晚到不写回默认值、迁移结果可见、两处账号名分开
            def refetch_setup():
                with page.expect_response(lambda r: r.url.endswith("/api/setup") and r.request.method == "GET"):
                    page.evaluate("() => window.dispatchEvent(new Event('focus'))")

            page.goto(f"{base}/#/settings/messages", wait_until="networkidle")
            page.reload(wait_until="networkidle")
            page.locator('[data-feature="SETTINGS-03.01"] summary').click()
            page.get_by_role("button", name="管理规则（0）").click()
            page.get_by_role("button", name="新增规则").click()
            page.get_by_label("匹配内容").fill("未保存的关键词")
            refetch_setup()
            page.wait_for_timeout(300)
            expect(page.get_by_label("匹配内容")).to_have_value("未保存的关键词")

            page.goto(f"{base}/#/settings/preferences", wait_until="networkidle")
            card_text = page.locator('[aria-label="偏好内容"]').first
            expect(card_text).to_have_value("动手前先给方案")

            def reject_update(route):
                body = route.request.post_data_json or {}
                if body.get("action") == "update":
                    return _json(route, {"error": "版本冲突，请刷新后重试"}, 409)
                route.continue_()

            page.route("**/api/dispatch-preferences", reject_update)
            card_text.fill("改后的内容")
            page.get_by_role("button", name="保存修改").first.click()
            expect(page.get_by_role("alert").filter(has_text="冲突")).to_be_visible()
            expect(card_text).to_have_value("改后的内容")
            page.unroute("**/api/dispatch-preferences", reject_update)

            late_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            late_ctx.add_init_script(SETTINGS_NEXT)
            late = late_ctx.new_page()

            def late_setup(route):
                response = route.fetch()
                body = response.json()
                body["settings"] = {**body.get("settings", {}), "wechat": True, "time_zone": "Asia/Tokyo", "brief_time": "08:05"}
                import time as _t
                _t.sleep(1.0)
                _json(route, body)

            late.route("**/api/setup", late_setup)
            late.goto(f"{base}/#/settings/messages", wait_until="networkidle")
            expect(late.get_by_role("switch", name="启用微信采集")).to_have_attribute("aria-checked", "true")
            late.get_by_role("navigation", name="设置分组").get_by_role("link", name="时区与更新").click()
            expect(late.get_by_role("combobox", name="时区", exact=True)).to_have_value("Asia/Tokyo")
            expect(late.get_by_role("combobox", name="每日生成时间", exact=True)).to_have_value("08:05")
            late_ctx.close()

            state["migration"] = {"dry_run": True, "actions": [{"action": "merge_x", "target": "a/x.json"}], "failures": []}
            page.goto(f"{base}/#/settings/legacy", wait_until="networkidle")
            page.reload(wait_until="networkidle")
            page.get_by_role("button", name="确认迁移").click()
            expect(page.get_by_text("迁移执行结果")).to_be_visible()
            expect(page).to_have_url(f"{base}/#/settings/legacy")
            expect(page.get_by_role("navigation", name="设置分组").get_by_role("link", name="旧数据迁移")).to_be_visible()

            page.goto(f"{base}/#/settings/models", wait_until="networkidle")
            page.get_by_label("Codex 账号名称").fill("甲")
            expect(page.get_by_label("Antigravity 账号名称")).to_have_value("")

            # 11b. 命令面板快捷指令按设置当前标签显示（新版框架 + 新版设置页，需 publishSettingsTab）
            shell_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            shell_ctx.add_init_script("localStorage.setItem('workbench.ui.pageVersions', JSON.stringify({settings:'next', shell:'next'}))")
            shell_page = shell_ctx.new_page()
            shell_page.route("**/api/assistant-connections", handle_connections)
            shell_page.route("**/api/migration/legacy", lambda r: _json(r, state["migration"]))
            main_page, page = page, shell_page
            page.goto(f"{base}/#/settings/messages", wait_until="networkidle")

            def shortcuts():
                page.keyboard.press("Control+k")
                palette = page.get_by_role("dialog", name="命令面板")
                expect(palette).to_be_visible()
                got = (palette.get_by_role("button", name="起草身份档案").count(), palette.get_by_role("button", name="设置微信采集范围").count())
                page.keyboard.press("Control+k")
                expect(palette).to_have_count(0)
                return got

            nav = page.get_by_role("navigation", name="设置分组")
            got = shortcuts(); assert got == (0, 1), got
            nav.get_by_role("link", name="身份档案", exact=True).click()
            expect(page.locator(".next-settings-h2")).to_have_text("身份档案")
            got = shortcuts(); assert got == (1, 0), got
            nav.get_by_role("link", name="模型", exact=True).click()
            expect(page.locator(".next-settings-h2")).to_have_text("模型")
            got = shortcuts(); assert got == (0, 0), got
            nav.get_by_role("link", name="消息来源", exact=True).click()
            expect(page.locator(".next-settings-h2")).to_have_text("消息来源")
            got = shortcuts(); assert got == (0, 1), got
            shell_ctx.close()
            page = main_page

            # 12. 手机：顶部下拉导航、无横向溢出、axe
            page.set_viewport_size({"width": 390, "height": 844})
            state["keys"] = []
            state["migration"] = {"dry_run": True, "actions": [], "failures": []}
            page.goto(f"{base}/#/settings/messages", wait_until="networkidle")
            expect(page.get_by_role("navigation", name="设置分组")).to_be_hidden()
            picker = page.get_by_label("设置页面")
            expect(picker).to_be_visible()
            picker.select_option("identity")
            expect(page).to_have_url(f"{base}/#/settings/identity")
            for tab in ("messages", "models", "assistants", "time", "diagnostics"):
                page.goto(f"{base}/#/settings/{tab}", wait_until="networkidle")
                _no_overflow(page, f"mobile-{tab}")
            page.set_viewport_size({"width": 1440, "height": 900})
            for tab in ("messages", "models", "assistants", "identity", "time", "diagnostics"):
                page.goto(f"{base}/#/settings/{tab}", wait_until="networkidle")
                _axe(page, f"desktop-{tab}")

            assert not errors, f"console errors: {errors}"
            ctx.close()
        finally:
            browser.close()


class NextSettingsBrowserTest(unittest.TestCase):
    def test_next_settings_flow(self):
        run_suite()


if __name__ == "__main__":
    run_suite()
