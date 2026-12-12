#!/usr/bin/env python3
"""Browser acceptance tests for issue #93 (per-page legacy/next switch & settings UI)."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_context  # noqa: E402


def _launch_browser(playwright):
    edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
    use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
    return playwright.chromium.launch(executable_path=str(edge) if use_edge else None)


def _assert_no_overflow(page, label: str):
    overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"{label} horizontal overflow: {overflow}px"


def _seed(data_dir: Path):
    cfg = data_dir / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "onboarding.json").write_text(json.dumps({
        "complete": True,
        "step": 4,
        "tools": ["Codex CLI"],
        "time_zone": "Asia/Shanghai",
    }), encoding="utf-8")


def run_suite(shots_dir: Path | None = None):
    units = ["导航框架", "看板", "行动卡", "派单", "日历", "收件箱", "设置"]
    available_units = {"导航框架", "看板", "行动卡", "派单", "日历", "收件箱", "设置"}

    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"

            # 1. Default state: all 7 items are next (#151); every unit has a next page so none is marked "尚未提供"
            ctx_default = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx_default.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

            page.goto(f"{base}/#/settings/interface")
            section = page.get_by_role("region", name="界面版本")
            expect(section).to_be_visible()
            for label in units:
                group = section.get_by_role("radiogroup", name=f"{label}界面版本")
                expect(group).to_be_visible()
                expect(group.get_by_role("radio", name="旧版")).to_have_attribute("aria-checked", "false")
                next_btn = group.get_by_role("radio", name="新版")
                if label in available_units:
                    expect(next_btn).to_be_enabled()
                else:
                    expect(next_btn).to_be_disabled()
                expect(next_btn).to_have_attribute("aria-checked", "true")
            expect(section.get_by_text("尚未提供")).to_have_count(len(units) - len(available_units))
            _assert_no_overflow(page, "interface-version-desktop")
            if shots_dir:
                shots_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(shots_dir / "settings-interface-version-desktop.png"), full_page=True)

            page.set_viewport_size({"width": 390, "height": 844})
            _assert_no_overflow(page, "interface-version-narrow")
            assert not errors, f"default errors: {errors}"
            ctx_default.close()

            # 1b. Explicit legacy in storage is respected for every unit; the default only applies when nothing is stored
            ctx_legacy = legacy_context(browser, viewport={"width": 1280, "height": 800})
            page = ctx_legacy.new_page()
            page.goto(f"{base}/#/settings/interface")
            section = page.get_by_role("region", name="界面版本")
            for label in units:
                group = section.get_by_role("radiogroup", name=f"{label}界面版本")
                expect(group.get_by_role("radio", name="旧版")).to_have_attribute("aria-checked", "true")
                expect(group.get_by_role("radio", name="新版")).to_have_attribute("aria-checked", "false")
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            ctx_legacy.close()

            # 2. Switchable placeholders (test-only flag): switch board & shell to next, then back
            ctx_switch = legacy_context(browser, viewport={"width": 1280, "height": 800})  # legacy 起点：点「新版」才是真正的切换
            ctx_switch.add_init_script("window.__WORKBENCH_ENABLE_NEXT_PLACEHOLDERS__ = true;")
            page = ctx_switch.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

            # The settings page hosts the switch itself: enable the real next page through storage, then leave via its 界面版本 tab.
            page.goto(f"{base}/#/settings/interface")
            expect(page.locator(".ui-settings-next")).to_have_count(0)
            expect(page.get_by_role("radiogroup", name="设置界面版本").get_by_role("radio", name="旧版")).to_have_attribute("aria-checked", "true")
            page.get_by_role("radiogroup", name="设置界面版本").get_by_role("radio", name="新版").click()
            expect(page.locator(".ui-settings-next")).to_be_visible()
            page.get_by_role("radiogroup", name="设置界面版本").get_by_role("radio", name="旧版").click()
            expect(page.locator(".ui-settings-next")).to_have_count(0)
            expect(page.get_by_role("region", name="设置")).to_be_visible()

            # Switch shell to next (real NextShell), then restore via settings
            page.goto(f"{base}/#/settings/interface")
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            page.get_by_role("radiogroup", name="导航框架界面版本").get_by_role("radio", name="新版").click()
            expect(page.locator(".ui-shell-next")).to_have_count(1)
            page.get_by_role("radiogroup", name="导航框架界面版本").get_by_role("radio", name="旧版").click()
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            expect(page.get_by_role("navigation", name="工作台区域")).to_be_visible()
            assert not errors, f"switch errors: {errors}"
            ctx_switch.close()

            # 3. Storage unavailable: throws SecurityError -> falls back cleanly to the default (next)
            ctx_broken = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx_broken.add_init_script("""
                window.__WORKBENCH_ENABLE_NEXT_PLACEHOLDERS__ = true;
                Storage.prototype.getItem = () => { throw new Error("SecurityError"); };
                Storage.prototype.setItem = () => { throw new Error("SecurityError"); };
            """)
            page = ctx_broken.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

            page.goto(f"{base}/#/settings/interface")
            # 写入失败：点「旧版」不会生效，界面仍是默认新版，且不报错
            page.get_by_role("radiogroup", name="看板界面版本").get_by_role("radio", name="旧版").click()
            page.goto(f"{base}/#/")
            expect(page.locator('[data-testid="next-page-placeholder"]')).to_have_count(0)
            expect(page.locator(".ui-shell-next")).to_have_count(1)
            expect(page.locator(".ui-board-next").first).to_be_visible()
            assert not errors, f"broken storage errors: {errors}"
            ctx_broken.close()
        finally:
            browser.close()


class PageSwitchBrowserTest(unittest.TestCase):
    def test_page_switch_flow(self):
        run_suite()


if __name__ == "__main__":
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    run_suite(shots)
