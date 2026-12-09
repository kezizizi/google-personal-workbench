"""Smoke the React-only shell on a disposable test server: home, board, card and settings open cleanly."""
import argparse
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server


ROOT = Path(__file__).resolve().parents[2]
CARD = "SMOKE-CARD"


def seed(data_dir):
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR, PROJECTS_JSON
    from onboarding import update_settings
    from storage import atomic_write_json

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    atomic_write_json(PROJECTS_JSON, {"projects": [
        {"id": CARD, "name": "冒烟验收卡", "category": "workbench", "status": "in_progress",
         "next_actions": ["核对发行包"], "action_graph": {"version": 1, "nodes": [], "edges": []}},
    ]})


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def check(page, url, width, shots):
    page.goto(url, wait_until="networkidle")
    # Home: the React root rendered the focus stream, not a build hint or a legacy page.
    expect(page.get_by_role("button", name="个人工作台")).to_be_visible()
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
    no_overflow(page)
    page.screenshot(path=str(shots / f"card-{width}.png"), full_page=True)
    page.get_by_role("banner").get_by_role("button", name="返回聚焦流").click()
    expect(workspace).to_have_count(0)

    # Settings: the dialog opens on its first tab (not the assistant accounts panel, see #26).
    page.get_by_role("button", name="设置", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("tab", name="消息来源")).to_be_visible()
    dialog.evaluate("e => Promise.all(e.getAnimations({subtree: true}).map(a => a.finished))")
    no_overflow(page)
    page.screenshot(path=str(shots / f"settings-{width}.png"))
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)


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
