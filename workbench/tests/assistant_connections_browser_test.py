"""Browser acceptance for Settings > 助手连接 (ADR 0039), against fake assistant configs in a temporary home.

Usage: python workbench/tests/assistant_connections_browser_test.py [screenshot-dir]
"""
import json
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from live_server import live_server
from workspace_temp import temp_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
VIEWPORTS = {"desktop": (1440, 900), "mobile": (390, 844)}
LEGACY_CODEX = '[mcp_servers.personal-workbench]\ncommand = "C:/gone/python.exe"\n\n[mcp_servers.keep]\ncommand = "keep"\n'


def seed(data):
    from onboarding import update_settings

    with patch("onboarding.SETTINGS", data / "config" / "onboarding.json"):
        update_settings(complete=True)


def run(playwright, name, size, shots):
    with temp_directory() as home_dir:
        home = Path(home_dir) / "home"
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "config.toml").write_text(LEGACY_CODEX, encoding="utf-8", newline="")
        (home / ".claude.json").write_text(json.dumps({"mcpServers": {"x": {"command": "x"}}}), encoding="utf-8")
        os.environ["WORKBENCH_ASSISTANT_CONFIG_ROOT"] = str(home)
        try:
            with live_server(seed) as (port, _data, _scratch):
                edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
                use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
                browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
                page = browser.new_page(viewport={"width": size[0], "height": size[1]})
                problems = []
                page.on("pageerror", lambda error: problems.append(str(error)))
                page.on("console", lambda message: message.type == "error" and problems.append(message.text))
                page.goto(f"http://127.0.0.1:{port}/#/settings/tools")
                panel = page.get_by_role("region", name="助手连接", exact=True)
                expect(panel).to_be_visible()
                codex = panel.locator("div.rounded-md").filter(has_text="Codex").first
                claude = panel.locator("div.rounded-md").filter(has_text="Claude").first
                expect(panel.get_by_text("未检测到助手")).to_have_count(2)  # Antigravity and DeepSeek have no config here
                expect(codex.get_by_text("未安装")).to_be_visible()
                expect(codex.get_by_text("发现旧版遗留条目")).to_be_visible()
                expect(codex.get_by_text("尚未生成长期令牌")).to_be_visible()
                assert "工作台技能" not in panel.inner_text()

                # Confirmation names the file, what is kept, and that the token is stored there.
                codex.get_by_role("button", name="安装").click()
                confirm = codex.get_by_role("group", name="确认修改 Codex 的配置")
                expect(confirm).to_contain_text("令牌将保存在这个文件里")
                expect(confirm).to_contain_text("config.toml")
                assert "workbench" not in (home / ".codex" / "config.toml").read_text(encoding="utf-8").replace(
                    "personal-workbench", "")
                confirm.get_by_role("button", name="取消").click()
                expect(confirm).to_have_count(0)
                codex.get_by_role("button", name="安装").click()
                page.screenshot(path=str(shots / f"{name}-1-confirm.png"), full_page=True)
                confirm.get_by_role("button", name="确认修改").click()
                expect(codex.get_by_text("已是最新")).to_be_visible()
                expect(codex.get_by_text("握手成功")).to_be_visible()
                expect(codex.get_by_text("尚未使用")).to_be_visible()
                text = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
                token = re.search(r"pwl_[A-Za-z0-9_-]{43}", text)[0]
                assert token not in page.content() and token not in page.inner_text("body")
                assert 'command = "keep"' in text and "personal-workbench" in text  # legacy untouched until asked

                codex.get_by_role("button", name="移除旧条目").click()
                codex.get_by_role("button", name="确认修改").click()
                expect(codex.get_by_text("发现旧版遗留条目")).to_have_count(0)
                assert "personal-workbench" not in (home / ".codex" / "config.toml").read_text(encoding="utf-8")

                codex.get_by_role("button", name="撤销令牌").click()  # revoking needs no file edit, so no confirmation
                expect(codex.get_by_text("已于")).to_be_visible()
                expect(codex.get_by_text("需要更新")).to_be_visible()
                codex.get_by_role("button", name="更新").click()
                codex.get_by_role("button", name="确认修改").click()
                expect(codex.get_by_text("已是最新")).to_be_visible()
                page.screenshot(path=str(shots / f"{name}-2-installed.png"), full_page=True)

                claude.get_by_role("button", name="安装").click()
                claude.get_by_role("button", name="确认修改").click()
                expect(claude.get_by_text("已是最新")).to_be_visible()
                claude.get_by_role("button", name="移除", exact=True).click()
                claude.get_by_role("button", name="确认修改").click()
                expect(claude.get_by_text("未安装")).to_be_visible()
                assert json.loads((home / ".claude.json").read_text(encoding="utf-8")) == {"mcpServers": {"x": {"command": "x"}}}
                layout = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                assert layout <= 0, layout
                page.screenshot(path=str(shots / f"{name}-3-removed.png"), full_page=True)
                assert not problems, problems
                browser.close()
        finally:
            os.environ.pop("WORKBENCH_ASSISTANT_CONFIG_ROOT", None)


def main():
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    with temp_directory() as scratch:
        folder = shots or Path(scratch)
        folder.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            for name, size in VIEWPORTS.items():
                run(playwright, name, size, folder)
    print("ASSISTANT_CONNECTIONS_BROWSER_OK")


if __name__ == "__main__":
    main()
