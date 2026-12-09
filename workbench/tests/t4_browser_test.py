"""Exercise issue #20 through React against a disposable test server."""
import argparse
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from live_server import live_server


ROOT = Path(__file__).resolve().parents[2]
CARD = "T4-ACCEPTANCE"
EMPTY_CARD = "T4-EMPTY"


def seed(data_dir):
    sys.path.insert(0, str(ROOT / "workbench"))
    from config import DATA_DIR, PROJECTS_JSON
    from dispatch_adapters import _write_run_state
    from dispatch_history import record_dispatch_history
    from onboarding import update_settings
    from storage import atomic_write_json

    assert DATA_DIR == data_dir
    update_settings(complete=True)
    atomic_write_json(PROJECTS_JSON, {"projects": [
        {"id": CARD, "name": "发布准备验收卡", "category": "workbench", "status": "in_progress"},
        {"id": EMPTY_CARD, "name": "空历史验收卡", "category": "workbench", "status": "in_progress"},
    ]})
    record_dispatch_history({
        "id": "DSP-T4-ORCA", "project_id": CARD, "channel": "orca", "agents": ["Codex"],
        "timestamp": "2026-12-08T12:30:00+08:00",
        "final_prompt": "核对发行清单与验收记录。\n" + "long-log-token" * 25,
        "orca": {"launch": {"outcome": {"kind": "structured", "handle": "fixture-chat"}}},
    }, sync_drive=False)
    record_dispatch_history({
        "id": "DSP-T4-CLI", "project_id": CARD, "channel": "local_cli", "agents": ["Codex"],
        "timestamp": "2026-12-08T12:00:00+08:00", "final_prompt": "核对测试报告。",
    }, sync_drive=False)
    _write_run_state("DSP-T4-CLI", {"state": "done", "exit_code": 0, "output": "测试报告核对完毕。"})


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    dialog = page.get_by_role("dialog")
    if dialog.count():
        assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
        assert dialog.locator(".overflow-auto").evaluate("el => el.scrollWidth <= el.clientWidth")


def updates(page, url, artifacts):
    page.goto(url)
    page.get_by_role("button", name="设置", exact=True).click()
    page.get_by_role("tab", name="时区与更新").click()
    check = page.get_by_role("button", name="检查更新", exact=True)
    check.scroll_into_view_if_needed()
    with page.expect_response("**/api/update") as response:
        check.click()
    assert response.value.json()["available"] is False
    expect(page.get_by_text("暂无可用更新", exact=True)).to_be_visible()

    requests = []

    def update_fixture(route):
        body = route.request.post_data_json
        requests.append(body)
        route.fulfill(json={
            "ok": True, "current": "1.0.0", "latest": "1.1.0", "available": True,
            "staged": body.get("stage") is True,
        })

    page.route("**/api/update", update_fixture)
    check.click()
    expect(page.get_by_text("当前版本 1.0.0", exact=True)).to_be_visible()
    expect(page.get_by_text("可更新到 1.1.0", exact=True)).to_be_visible()
    page.get_by_role("button", name="下载并校验").click()
    expect(page.get_by_text("下载和校验完成", exact=False)).to_be_visible()
    assert requests == [{}, {"stage": True}], requests
    no_overflow(page)
    if artifacts:
        page.screenshot(path=artifacts / f"update-{page.viewport_size['width']}.png")


def history(page, url, artifacts):
    page.goto(f"{url}#/card/{CARD}?dispatch")
    page.get_by_role("button", name="派单历史", exact=True).click()
    region = page.get_by_role("region", name="派单历史")
    expect(page.get_by_text("Orca", exact=True)).to_be_visible()
    region.get_by_role("article").filter(has=page.get_by_text("Orca", exact=True)).get_by_role(
        "button", name="查看派单日志",
    ).click()
    expect(page.get_by_text("核对发行清单与验收记录。", exact=False)).to_be_visible()
    expect(page.get_by_text("已启动", exact=True)).to_be_visible()
    expect(page.get_by_text("fixture-chat", exact=True)).to_be_visible()
    no_overflow(page)
    if artifacts:
        region.scroll_into_view_if_needed()
        page.screenshot(path=artifacts / f"history-{page.viewport_size['width']}.png")
    log = region.locator('pre[aria-label="派单终稿"]')
    if page.viewport_size["width"] == 390:
        log.press("End")
        page.wait_for_function(
            """() => {
                const log = document.querySelector('pre[aria-label="派单终稿"]');
                return log.scrollTop > 0 && Math.abs(log.scrollHeight - log.clientHeight - log.scrollTop) < 2;
            }"""
        )
    region.get_by_role("article").filter(has=page.get_by_text("本机 CLI", exact=True)).get_by_role(
        "button", name="查看派单日志",
    ).click()
    expect(page.get_by_text("测试报告核对完毕。", exact=True)).to_be_visible()
    expect(page.get_by_text("退出码 0", exact=True)).to_be_visible()
    page.goto(f"{url}#/card/{EMPTY_CARD}?dispatch")
    page.get_by_role("button", name="派单历史", exact=True).click()
    expect(page.get_by_text("暂无派单记录", exact=True)).to_be_visible()
    expect(page.get_by_text("fixture-chat", exact=True)).to_have_count(0)


def update_failure(page, url):
    page.goto(url)
    page.get_by_role("button", name="设置", exact=True).click()
    page.get_by_role("tab", name="时区与更新").click()
    page.route("**/api/update", lambda route: route.fulfill(
        status=400, json={"error": "No update source is reachable: fixture"},
    ))
    page.get_by_role("button", name="检查更新", exact=True).click()
    expect(page.get_by_role("alert")).to_have_text("无法连接更新源，请检查网络后重试。")
    no_overflow(page)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--flow", choices=("updates", "history"))
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.artifacts:
        args.artifacts.mkdir(parents=True, exist_ok=True)

    with live_server() as (port, data_dir, _):
        seed(data_dir)
        url = f"http://127.0.0.1:{port}/"
        with sync_playwright() as playwright:
            edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
            browser = playwright.chromium.launch(executable_path=str(edge) if edge.is_file() else None)
            flows = {"updates": updates, "history": history}
            for width, height in ((1440, 960), (390, 844)):
                for name, flow in flows.items():
                    if args.flow and args.flow != name:
                        continue
                    page = browser.new_page(viewport={"width": width, "height": height})
                    page.set_default_timeout(10000)
                    errors = []
                    http_errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda entry: errors.append(entry.text) if entry.type == "error" else None)
                    page.on("response", lambda response: http_errors.append(response.url) if response.status >= 400 else None)
                    flow(page, url, args.artifacts)
                    assert not errors, errors
                    assert not http_errors, http_errors
                    print(f"{name} {width}x{height}: console=0 HTTP 4xx/5xx=0 overflow=0")
                    if name == "updates":
                        update_failure(page, url)
                        assert http_errors == [url + "api/update"], http_errors
                        assert len(errors) == 1 and "400" in errors[0], errors
                        print(f"update failure {width}x{height}: injected HTTP 400, Chinese error visible")
                    page.close()
            browser.close()


if __name__ == "__main__":
    main()
