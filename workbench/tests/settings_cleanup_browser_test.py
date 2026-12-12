#!/usr/bin/env python3
"""Browser acceptance tests for issue #87 (settings cleanup, assistants merge, task_type/default_agent, legacy memory)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_page  # noqa: E402
from workspace_temp import temp_directory  # noqa: E402


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def run_suite(shots_dir: Path | None = None):
    def seed(data_dir: Path):
        cfg = data_dir / "config"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "onboarding.json").write_text(json.dumps({
            "complete": True,
            "step": 4,
            "tools": ["Codex CLI", "Claude"],
            "time_zone": "Asia/Shanghai",
        }), encoding="utf-8")
        (cfg / "memory.md").write_text("旧记忆第一条\n旧记忆第二条", encoding="utf-8")

    with temp_directory() as fake_home_str:
        fake_home = Path(fake_home_str)
        (fake_home / ".codex").mkdir(parents=True, exist_ok=True)
        (fake_home / ".codex" / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")
        previous_root = os.environ.get("WORKBENCH_ASSISTANT_CONFIG_ROOT")
        os.environ["WORKBENCH_ASSISTANT_CONFIG_ROOT"] = str(fake_home)
        try:
            with live_server(seed) as (port, data_dir, _scratch), sync_playwright() as p:
                browser = _launch_browser(p)
                try:
                    page = legacy_page(browser, viewport={"width": 1280, "height": 800})
                    errors = []
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

                    base = f"http://127.0.0.1:{port}"
                    page.goto(f"{base}/#/settings")
                    expected_tabs = ["消息来源", "模型", "助手", "派单偏好", "身份档案", "时区与更新", "诊断"]
                    for label in expected_tabs:
                        expect(page.get_by_role("tab", name=label, exact=True)).to_be_visible()
                    for removed in ("AI 与分工", "助手连接", "本机工具与技能", "个人记忆", "旧数据迁移"):
                        expect(page.get_by_role("tab", name=removed, exact=True)).to_have_count(0)

                    # 1. Assistants tab: 1 row per assistant, Codex normalized, desktop & narrow
                    page.get_by_role("tab", name="助手", exact=True).click()
                    panel = page.get_by_role("tabpanel")
                    for name in ("Codex", "Claude", "Antigravity", "DeepSeek"):
                        expect(panel.get_by_role("article", name=name)).to_be_visible()
                    expect(panel.get_by_role("checkbox", name="Codex", exact=True)).to_have_attribute("data-state", "checked")
                    expect(panel.get_by_text("（当前值）")).to_have_count(0)
                    _assert_no_overflow(page, "assistants-desktop")
                    if shots_dir:
                        page.screenshot(path=str(shots_dir / "settings-assistants-desktop.png"), full_page=True)

                    page.set_viewport_size({"width": 390, "height": 844})
                    _assert_no_overflow(page, "assistants-narrow")
                    if shots_dir:
                        page.screenshot(path=str(shots_dir / "settings-assistants-narrow.png"), full_page=True)
                    page.set_viewport_size({"width": 1280, "height": 800})

                    # 2. Dispatch Preferences tab: legacy memory once + dismiss, task_type + default_agent
                    page.get_by_role("tab", name="派单偏好", exact=True).click()
                    legacy_summary = page.get_by_text("旧记忆（只读，可复制）")
                    expect(legacy_summary).to_be_visible()
                    legacy_summary.click()
                    expect(page.get_by_role("textbox", name="旧记忆内容")).to_have_value("旧记忆第一条\n旧记忆第二条")
                    page.get_by_role("button", name="已处理，不再显示").click()
                    expect(legacy_summary).to_have_count(0)
                    assert (data_dir / "config" / "memory.md").read_text(encoding="utf-8") == "旧记忆第一条\n旧记忆第二条"

                    page.reload()
                    page.get_by_role("tab", name="派单偏好", exact=True).click()
                    expect(page.get_by_text("旧记忆（只读，可复制）")).to_have_count(0)

                    # Add a task_type rule with default_agent only (empty content)
                    add_box = page.get_by_role("region", name="新增派单偏好")
                    add_box.get_by_role("combobox", name="偏好范围").click()
                    page.get_by_role("option", name="任务类型", exact=True).click()
                    add_box.get_by_role("combobox", name="任务类型").click()
                    page.get_by_role("option", name="工程实现", exact=True).click()
                    add_box.get_by_role("combobox", name="新偏好默认交给").click()
                    page.get_by_role("option", name="Codex", exact=True).click()
                    add_box.get_by_role("button", name="添加偏好").click()
                    expect(page.get_by_text("任务类型·工程实现")).to_be_visible()
                    expect(page.get_by_text("默认交给 · Codex")).to_be_visible()
                    expect(page.get_by_text("（当前值）")).to_have_count(0)

                    # Also add a global rule -> "Claude"
                    add_box.get_by_role("combobox", name="偏好范围").click()
                    page.get_by_role("option", name="全局", exact=True).click()
                    add_box.get_by_role("combobox", name="新偏好默认交给").click()
                    page.get_by_role("option", name="Claude", exact=True).click()
                    add_box.get_by_role("button", name="添加偏好").click()
                    expect(page.get_by_text("默认交给 · Claude")).to_be_visible()
                    _assert_no_overflow(page, "preferences-desktop")
                    if shots_dir:
                        page.screenshot(path=str(shots_dir / "settings-preferences-desktop.png"), full_page=True)

                    page.set_viewport_size({"width": 390, "height": 844})
                    _assert_no_overflow(page, "preferences-narrow")
                    if shots_dir:
                        page.screenshot(path=str(shots_dir / "settings-preferences-narrow.png"), full_page=True)
                    page.set_viewport_size({"width": 1280, "height": 800})

                    # 3. Dispatch UI pre-selects default_agent from matching rule
                    csrf = page.locator('meta[name="workbench-csrf"]').get_attribute("content")
                    cat_res = page.request.post(
                        f"{base}/api/store/categories",
                        headers={"X-CSRF-Token": csrf},
                        data={"op": "create", "fields": {"name": "工程实现", "color": "sage"}},
                    )
                    assert cat_res.ok, cat_res.text()
                    cat_id = cat_res.json()["item"]["id"]
                    created = page.request.post(
                        f"{base}/api/store/cards",
                        headers={"X-CSRF-Token": csrf},
                        data={"op": "create", "fields": {"name": "验证预选助手", "category": cat_id}},
                    )
                    assert created.ok, created.text()
                    card_id = created.json()["item"]["id"]
                    page.goto(f"{base}/#/card/{card_id}")
                    page.get_by_role("tab", name="工作区").click()
                    expect(page.get_by_text("已选 1 位助手")).to_be_visible()

                    assert not errors, f"Console/page errors: {errors}"
                finally:
                    browser.close()
        finally:
            if previous_root is None:
                os.environ.pop("WORKBENCH_ASSISTANT_CONFIG_ROOT", None)
            else:
                os.environ["WORKBENCH_ASSISTANT_CONFIG_ROOT"] = previous_root


def main():
    shots = os.environ.get("WORKBENCH_SHOTS_DIR", "").strip()
    run_suite(Path(shots) if shots else None)


if __name__ == "__main__":
    main()
