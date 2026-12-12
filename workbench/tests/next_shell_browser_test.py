#!/usr/bin/env python3
"""Browser acceptance tests for issue #105 (design tokens, fonts, and NextShell)."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_server import live_server, legacy_context  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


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
    from store import Actor, Store
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    store_fixtures.seed(
        projects={
            "projects": [
                {
                    "id": "CARD-NEXT-SHELL-1",
                    "name": "导航框架验收卡",
                    "category": "workbench",
                    "status": "in_progress",
                    "next_actions": ["核对侧栏选中态"],
                    "action_graph": {"version": 1, "nodes": [], "edges": []},
                },
            ],
        },
    )
    store_fixtures.default_store().close()
    store = Store(data_dir=data_dir)
    store.create_candidate({"summary": "待处理候选卡", "kind": "event", "category": "workbench", "start_at": "2031-05-09T10:00"}, Actor(source="微信"))
    store.create_candidate({"summary": "待处理候选卡二", "kind": "event", "category": "workbench", "start_at": "2031-05-10T10:00"}, Actor(source="微信"))
    store.close()


def _attach_error_listeners(page, console_errors: list[str], http_errors: list[str]):
    page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
    page.on("console", lambda msg: console_errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
    page.on("response", lambda res: http_errors.append(f"{res.status} {res.url}") if res.status >= 400 else None)


def run_suite():
    with live_server(_seed) as (port, _data_dir, _scratch), sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            base = f"http://127.0.0.1:{port}"

            # 1. Default state: shell is legacy, settings shows "导航框架" available (no "尚未提供")
            ctx = legacy_context(browser, viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors: list[str] = []
            http_errors: list[str] = []
            _attach_error_listeners(page, console_errors, http_errors)

            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            section = page.get_by_role("region", name="界面版本")
            expect(section).to_be_visible()

            shell_group = section.get_by_role("radiogroup", name="导航框架界面版本")
            expect(shell_group.get_by_role("radio", name="旧版")).to_have_attribute("aria-checked", "true")
            shell_next = shell_group.get_by_role("radio", name="新版")
            expect(shell_next).to_be_enabled()
            expect(shell_next).to_have_attribute("aria-checked", "false")
            expect(section.locator("#shell-unavailable")).to_have_count(0)

            # Verify legacy shell does not have .ui-shell-next
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            _assert_no_overflow(page, "legacy-desktop")

            # 2. Switch shell to next
            shell_next.click()
            expect(shell_next).to_have_attribute("aria-checked", "true")
            expect(page.locator(".ui-shell-next")).to_have_count(1)

            # #147：可访问名称以可见文字开头（语音控制说出可见文字能点中）
            inbox_link = page.get_by_role("navigation", name="工作台区域").get_by_role("link", name="收件箱")
            visible_text = " ".join(inbox_link.inner_text().split())
            assert inbox_link.get_attribute("aria-label").startswith(visible_text.split(" ")[0]), visible_text
            assert visible_text in inbox_link.get_attribute("aria-label"), (visible_text, inbox_link.get_attribute("aria-label"))
            palette_button = page.locator('[data-feature="SHELL-04.01"]').first
            assert palette_button.get_attribute("aria-label") == "命令面板 Ctrl+K"

            # Verify fonts loaded (Smiley Sans 400 & Noto Sans SC 400/700)
            fonts_info = page.evaluate("""async () => {
                await document.fonts.ready;
                const loaded = [];
                for (const f of document.fonts) {
                    if (f.status === 'loaded') loaded.push({ family: f.family.replace(/["']/g, ''), weight: String(f.weight) });
                }
                return loaded;
            }""")
            families = {item["family"] for item in fonts_info}
            assert "Smiley Sans" in families, f"Smiley Sans not loaded: {fonts_info}"
            assert "Noto Sans SC" in families, f"Noto Sans SC not loaded: {fonts_info}"

            # Verify tabular-nums: "1111" and "8888" have identical rendered width
            tnum_widths = page.evaluate("""() => {
                const mk = (txt) => {
                    const s = document.createElement('span');
                    s.textContent = txt;
                    s.style.cssText = 'position:absolute;visibility:hidden;font-family:"Noto Sans SC",sans-serif;font-size:15px;font-variant-numeric:tabular-nums;';
                    document.body.appendChild(s);
                    const w = s.getBoundingClientRect().width;
                    s.remove();
                    return w;
                };
                return { w1: mk('1111'), w8: mk('8888') };
            }""")
            assert abs(tnum_widths["w1"] - tnum_widths["w8"]) <= 0.1, f"tnum width mismatch: {tnum_widths}"

            # Verify no monospace font is used on body/code/kbd
            kbd_font = page.evaluate("""() => {
                const el = document.querySelector('.ui-shell-next .next-kbd-hint');
                return el ? getComputedStyle(el).fontFamily : '';
            }""")
            assert "monospace" not in kbd_font.lower() and "consolas" not in kbd_font.lower(), f"Unexpected monospace font: {kbd_font}"

            # Navigate to Board (#/) on Desktop 1440x900
            page.goto(f"{base}/#/", wait_until="networkidle")
            shell_root = page.locator(".ui-shell-next")
            expect(shell_root).to_be_visible()

            # Sidebar width 244px, butter-cream background #FAF4E5 -> rgb(250, 244, 229)
            sidebar = shell_root.locator("aside")
            sidebar_box = sidebar.bounding_box()
            assert sidebar_box and abs(sidebar_box["width"] - 244) <= 1, f"Expected sidebar width 244px, got {sidebar_box}"
            sidebar_bg = sidebar.evaluate("el => getComputedStyle(el).backgroundColor")
            assert sidebar_bg == "rgb(250, 244, 229)", f"Expected butter-cream sidebar bg, got {sidebar_bg}"

            # Brand link visible on desktop, uses Smiley Sans, no fake user block
            brand = shell_root.locator('[data-feature="SHELL-01.01"]')
            expect(brand).to_be_visible()
            expect(brand).to_have_text("个人工作台")
            brand_font = brand.evaluate("el => getComputedStyle(el).fontFamily")
            assert "Smiley Sans" in brand_font, f"Brand font should use Smiley Sans, got {brand_font}"

            # 5 fixed region links & active state (#E4D8BB = rgb(228, 216, 187))
            nav = shell_root.get_by_role("navigation", name="工作台区域")
            links = nav.get_by_role("link")
            expect(links).to_have_count(5)
            expect(links.nth(0)).to_have_attribute("aria-current", "page")
            expect(links.nth(0)).to_have_css("background-color", "rgb(228, 216, 187)")

            # Inbox badge shows candidate_count (2)
            badge = nav.locator('[data-feature="SHELL-01.03"]')
            expect(badge).to_be_visible()
            expect(badge).to_have_text("2")

            # PageHeader: h1 is 32px Smiley Sans, headerActions + 每日简报 + 命令面板 visible
            h1 = shell_root.get_by_role("heading", level=1, name="看板")
            expect(h1).to_be_visible()
            h1_style = h1.evaluate("el => ({ fontSize: getComputedStyle(el).fontSize, fontFamily: getComputedStyle(el).fontFamily })")
            assert h1_style["fontSize"] == "32px", f"Expected h1 32px, got {h1_style}"
            assert "Smiley Sans" in h1_style["fontFamily"], f"Expected h1 Smiley Sans, got {h1_style}"

            expect(shell_root.locator('[data-feature="BOARD-02.01"]')).to_be_visible()
            expect(shell_root.locator('[data-feature="BOARD-02.02"]')).to_be_visible()
            expect(shell_root.locator('[data-feature="BOARD-03.01"]')).to_be_visible()

            brief_btn = shell_root.locator('[data-feature="SHELL-03.01"]')
            palette_btn = shell_root.locator('[data-feature="SHELL-04.01"]')
            expect(brief_btn).to_be_visible()
            expect(palette_btn).to_be_visible()
            expect(brief_btn.locator(".next-header-label")).to_be_visible()
            expect(palette_btn.locator(".next-header-label")).to_be_visible()
            _assert_no_overflow(page, "next-board-desktop")

            # Open Daily Brief & Command Palette
            brief_btn.click()
            expect(page.get_by_role("dialog", name="每日简报")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog", name="每日简报")).to_have_count(0)

            palette_btn.click()
            expect(page.get_by_role("dialog", name="命令面板")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog", name="命令面板")).to_have_count(0)

            # Card detail page: back link visible, no aria-current="page" on nav links
            page.goto(f"{base}/#/card/CARD-NEXT-SHELL-1", wait_until="networkidle")
            back_link = shell_root.locator('[data-feature="SHELL-02.01"]')
            expect(back_link).to_be_visible()
            expect(back_link).to_contain_text("返回看板")
            for idx in range(5):
                assert links.nth(idx).get_attribute("aria-current") is None, "Nav link should not have aria-current on card detail"
            _assert_no_overflow(page, "next-card-desktop")

            # Brand link returns to board
            brand.click()
            expect(shell_root.get_by_role("heading", level=1, name="看板")).to_be_visible()

            # 2b. Compact desktop (1024x768) & mid-screen narrow sidebar (800x900)
            page.set_viewport_size({"width": 1024, "height": 768})
            _assert_no_overflow(page, "next-board-1024")
            mid_sidebar_box = sidebar.bounding_box()
            assert mid_sidebar_box and abs(mid_sidebar_box["width"] - 244) <= 1, f"Expected 244px at 1024px, got {mid_sidebar_box}"

            page.set_viewport_size({"width": 800, "height": 900})
            _assert_no_overflow(page, "next-board-800")
            narrow_box = sidebar.bounding_box()
            assert narrow_box and abs(narrow_box["width"] - 72) <= 1, f"Expected 72px narrow sidebar at 800px, got {narrow_box}"
            expect(links.nth(0).locator(".next-nav-label")).to_be_hidden()
            assert links.nth(0).get_attribute("title") == "看板"

            # 3. Mobile viewport (390x844)
            page.set_viewport_size({"width": 390, "height": 844})
            expect(brand).to_be_hidden()
            nav_box = nav.bounding_box()
            assert nav_box and abs(nav_box["height"] - 64) <= 1, f"Expected mobile tabbar height 64px, got {nav_box}"
            expect(brief_btn.locator(".next-header-label")).to_be_hidden()
            expect(palette_btn.locator(".next-header-label")).to_be_hidden()
            expect(brief_btn).to_have_attribute("aria-label", "每日简报")
            expect(brief_btn).to_have_attribute("title", "每日简报")
            expect(palette_btn).to_have_attribute("aria-label", "命令面板 Ctrl+K")
            assert palette_btn.get_attribute("title"), "Command palette button must have title on mobile"
            _assert_no_overflow(page, "next-board-mobile")

            # Switch back to legacy and verify zero leftover .ui-shell-next
            page.goto(f"{base}/#/settings/interface", wait_until="networkidle")
            _assert_no_overflow(page, "next-settings-mobile")
            page.get_by_role("radiogroup", name="导航框架界面版本").get_by_role("radio", name="旧版").click()
            expect(page.locator(".ui-shell-next")).to_have_count(0)
            _assert_no_overflow(page, "restored-legacy-mobile")

            page.set_viewport_size({"width": 1024, "height": 768})
            _assert_no_overflow(page, "restored-legacy-1024")

            assert not console_errors, f"Console/page errors: {console_errors}"
            assert not http_errors, f"HTTP 4xx/5xx errors: {http_errors}"
            ctx.close()
        finally:
            browser.close()


class NextShellBrowserTest(unittest.TestCase):
    def test_next_shell_e2e(self):
        run_suite()


if __name__ == "__main__":
    run_suite()
