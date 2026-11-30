"""Browser acceptance for source delete confirmations and responsive drawer layout."""
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "docs" / "acceptance-19065"


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        browser = playwright.chromium.launch(headless=True, executable_path=str(edge) if edge.is_file() else None)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:18920/", wait_until="networkidle")
        row = page.locator('.tl-item[data-tl-id="LS-UI-FIXTURE"]')
        row.wait_for()
        row.click()
        modal = page.locator("#source-detail-modal")
        modal.wait_for(state="visible")

        def layout():
            return page.evaluate("""() => {
              const ids = ['#source-detail-modal', '#source-detail-modal .modal-card',
                '#source-detail-modal .drawer-actions', '.source-detail-leading-actions',
                '.source-detail-actions', '#src-title-trigger'];
              const boxes = Object.fromEntries(ids.map((s) => {
                const e = document.querySelector(s), r = e.getBoundingClientRect();
                return [s, {x:r.x, width:r.width, right:r.right, scrollWidth:e.scrollWidth, clientWidth:e.clientWidth}];
              }));
              boxes.icons = [...document.querySelectorAll('#src-title-trigger .icon')].map(e => {
                const r=e.getBoundingClientRect(); return {width:r.width,height:r.height};
              });
              boxes.window = {width:innerWidth, scrollWidth:document.documentElement.scrollWidth};
              return boxes;
            }""")

        desktop = layout()
        assert desktop[".source-detail-leading-actions"]["x"] < desktop[".source-detail-actions"]["x"]
        assert all(icon["width"] >= 18 and icon["height"] >= 18 for icon in desktop["icons"])
        page.screenshot(path=str(ARTIFACTS / "source-delete-desktop.png"), full_page=True)

        dialogs = []
        page.once("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
        page.locator("#btn-src-delete").click()
        assert dialogs == ["确认从工作台删除「Synthetic source deletion check」？"], dialogs
        assert page.locator("#source-detail-modal").is_visible()
        assert page.request.get("http://127.0.0.1:18920/api/overview?local_only=1").ok

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(200)
        mobile = layout()
        assert mobile["window"]["scrollWidth"] <= mobile["window"]["width"], mobile
        assert mobile["#source-detail-modal .drawer-actions"]["scrollWidth"] <= mobile["#source-detail-modal .drawer-actions"]["clientWidth"], mobile
        page.screenshot(path=str(ARTIFACTS / "source-delete-mobile.png"), full_page=True)

        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(lambda response: response.url.endswith("/api/source/delete") and response.status == 200):
            page.locator("#btn-src-delete").click()
        assert page.locator("#source-detail-modal").evaluate("e => e.classList.contains('hidden')")
        assert not page.locator('.tl-item[data-tl-id="LS-UI-FIXTURE"]').count()
        assert not errors, errors
        browser.close()
    print("FEEDBACK_19065_BROWSER_ACCEPTANCE_OK desktop=1440x960 mobile=390x844 cancel=preserved confirm=deleted")


if __name__ == "__main__":
    main()
