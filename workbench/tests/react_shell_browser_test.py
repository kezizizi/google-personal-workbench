"""Smoke the React-only shell on a disposable test server: home, board, card and settings open cleanly."""
import argparse
import os
from pathlib import Path
import re
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server


ROOT = Path(__file__).resolve().parents[2]
CARD = "SMOKE-CARD"


def seed(data_dir):
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR
    from onboarding import update_settings
    sys.path.insert(0, str(ROOT / "workbench" / "tests"))
    import store_fixtures

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    store_fixtures.seed(projects={"projects": [
        {"id": CARD, "name": "冒烟验收卡", "category": "workbench", "status": "in_progress",
         "next_actions": ["核对发行包"], "action_graph": {"version": 1, "nodes": [], "edges": []}},
    ]})
    store_fixtures.default_store().close()


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def check(page, url, width, shots):
    page.goto(url, wait_until="networkidle")
    # Home: the React root rendered the focus stream, not a build hint or a legacy page.
    if width >= 768:  # the brand lives in the sidebar; narrow screens show the tab bar only
        expect(page.get_by_role("link", name="个人工作台")).to_be_visible()
    # Five fixed regions, one navigation, the board is current.
    regions = page.get_by_role("navigation", name="工作台区域").get_by_role("link")
    expect(regions).to_have_text(["看板", "日历", "收件箱", "派单", "设置"])
    expect(regions.first).to_have_attribute("aria-current", "page")
    assert page.locator("#root").count() == 1
    assert page.get_by_text("React 前端尚未构建").count() == 0
    no_overflow(page)
    page.screenshot(path=str(shots / f"home-{width}.png"))

    # Board: the card column lists the seeded card.
    card = page.locator("article", has_text="冒烟验收卡")
    card.scroll_into_view_if_needed()
    expect(card).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(shots / f"board-{width}.png"), full_page=True)

    # Card: the workspace opens and returns to the focus stream.
    card.get_by_role("button", name="展开").click()
    workspace = page.get_by_role("article", name="行动卡编排")
    expect(workspace.get_by_role("heading", name="冒烟验收卡")).to_be_visible()
    criteria = workspace.get_by_role("textbox", name="完成标准")
    value = f"验收记录已归档 {width}"
    criteria.fill(value)
    workspace.get_by_role("button", name="保存修改").click()
    expect(workspace.get_by_text("已保存", exact=True)).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(shots / f"card-{width}.png"), full_page=True)
    page.get_by_role("banner").get_by_role("link", name="返回看板").click()
    expect(workspace).to_have_count(0)
    page.reload(wait_until="networkidle")
    card.get_by_role("button", name="展开").click()
    expect(criteria).to_have_value(value)
    page.get_by_role("banner").get_by_role("link", name="返回看板").click()

    retired_ui = re.compile("Google|Drive|同步预览|手动同步")
    expect(page.get_by_text(retired_ui)).to_have_count(0)

    # Calendar, Inbox and Dispatch are pages of their own, not dialogs.
    for label in ("日历", "收件箱", "派单"):
        regions.get_by_text(label, exact=True).click()
        expect(page.get_by_role("heading", level=1, name=label)).to_be_visible()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_text(retired_ui)).to_have_count(0)
        no_overflow(page)
        page.screenshot(path=str(shots / f"{label}-{width}.png"))

    # Settings: a page that opens on its first tab (not the assistant accounts panel, see #26).
    regions.get_by_text("设置", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="设置")).to_be_visible()
    expect(page.get_by_role("tab", name="消息来源")).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)
    no_overflow(page)
    page.screenshot(path=str(shots / f"settings-{width}.png"))
    for label in ("消息来源", "AI 与分工", "本机工具与技能", "时区与更新"):
        tab = page.get_by_role("tab", name=label, exact=True)
        tab.click()
        expect(page.get_by_text(retired_ui)).to_have_count(0)
    page.get_by_role("tab", name="模型", exact=True).click()
    source = page.get_by_role("region", name="模型来源")
    source.get_by_role("combobox", name="对话", exact=True).click()
    page.get_by_role("option", name="Claude Code 订阅").click()
    source.get_by_role("combobox", name="后台工作", exact=True).click()
    page.get_by_role("option", name="Codex 订阅").click()
    expect(source.get_by_text(re.compile("发送对话.*Anthropic"))).to_be_visible()
    expect(source.get_by_text(re.compile("发送分析.*OpenAI"))).to_be_visible()
    save_sources = source.get_by_role("button", name="保存模型来源")
    if save_sources.is_enabled():
        with page.expect_response(lambda response: response.url.endswith("/api/setup/model-sources")
                                  and response.request.method == "POST") as saved:
            save_sources.click()
        assert saved.value.ok
    expect(save_sources).to_be_disabled()
    current = page.request.get(url + "api/settings").json()["settings"]
    assert current["conversation_model_source"] == "claude"
    assert current["background_model_source"] == "codex"
    no_overflow(page)
    page.screenshot(path=str(shots / f"models-{width}.png"), full_page=True)
    page.get_by_role("tab", name="旧数据迁移").click()
    google_import = page.get_by_role("region", name="Google 一次性导入")
    with page.expect_response(lambda response: response.url.endswith("/api/settings/google-import")
                              and response.request.method == "POST"):
        google_import.get_by_role("button", name=re.compile("导入 Google 日历与任务|重新导入")).click()
    expect(google_import.get_by_role("alert")).to_contain_text("无法使用已保存的 Google 授权")
    with page.expect_response(lambda response: response.url.endswith("/api/settings/google-import")
                              and response.request.method == "POST") as retry:
        google_import.get_by_role("button", name="重新导入").click()
    expect(google_import.get_by_role("button", name="重新导入")).to_be_enabled()
    assert retry.value.json()["errors"]
    assert page.request.get(url + "api/settings").json()["google_import"] == retry.value.json()
    no_overflow(page)
    page.screenshot(path=str(shots / f"google-import-{width}.png"), full_page=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", type=Path, help="Keep screenshots here instead of the disposable directory.")
    args = parser.parse_args()
    with live_server() as (port, data_dir, scratch):
        seed(data_dir)
        shots = args.artifacts or scratch
        shots.mkdir(parents=True, exist_ok=True)
        url = f"http://127.0.0.1:{port}/"
        with sync_playwright() as playwright:
            edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
            use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
            browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
            for width, height in ((1440, 960), (390, 844)):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.set_default_timeout(10000)
                errors, http_errors = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda entry: errors.append(entry.text) if entry.type == "error" else None)
                page.on("response", lambda response: http_errors.append(f"{response.status} {response.url}")
                        if response.status >= 400 else None)
                check(page, url, width, shots)
                assert not errors, errors
                assert not http_errors, http_errors
                print(f"REACT_SHELL_OK {width}x{height} home board card settings console=0 http4xx5xx=0 overflow=0")
                page.close()
            browser.close()
        if args.artifacts:
            print(f"screenshots: {shots}")


if __name__ == "__main__":
    main()
