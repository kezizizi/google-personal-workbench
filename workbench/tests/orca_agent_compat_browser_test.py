import json
import sys
from pathlib import Path


def main():
    from playwright.sync_api import sync_playwright

    port = int(sys.argv[1])
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{port}"
    findings = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=sys.argv[3] if len(sys.argv) > 3 else "msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(base + "/", wait_until="networkidle")

        # 1) 设置页：Claude 只出现一次，且不存在「Claude Code」重复项
        page.click("#btn-settings")
        page.wait_for_selector("#settings-screen:not([hidden])", timeout=15000)
        page.click('[data-settings-panel="assistants"]')
        page.wait_for_selector("#settings-assistants", timeout=10000)
        labels = page.eval_on_selector_all(
            "#settings-assistants label.paper-chip span", "els => els.map(e => e.textContent.trim())")
        findings["assistant_labels"] = labels
        findings["claude_count"] = sum(1 for x in labels if x == "Claude")
        findings["claude_code_count"] = sum(1 for x in labels if "Claude Code" in x)

        # 2) 设置页「连接 Orca」：逐个 Agent 的兼容结论可见
        page.click('[data-settings-panel="orca"]')
        page.wait_for_selector("#settings-orca-agents li", timeout=25000)
        findings["orca_agents_html_present"] = page.eval_on_selector(
            "#settings-orca-agents", "el => el.innerText")
        findings["supported_but_not_installed"] = all(
            token in findings["orca_agents_html_present"] for token in ("Cursor", "Kimi", "本机未安装/未授权"))
        page.screenshot(path=str(out / "orca-agent-compat-settings.png"), full_page=False)

        # 3) 派单页：选 Orca 渠道后给出就地提示；不可直发时不给出可用组合
        page.click("#settings-close")
        page.wait_for_selector("#settings-screen", state="hidden", timeout=10000)
        page.click('[data-pid="CARD-ORCA-COMPAT"]')
        page.wait_for_selector("#project-drawer:not(.hidden)", timeout=15000)
        page.click('[data-dtab="dispatch"]')
        # 先在默认通道里多选 Claude + Gemini，再切到 Orca：只保留可直发的组合。
        page.click("#dispatch-agents .agent-chip:has-text('Claude')")
        page.click("#dispatch-agents .agent-chip:has-text('Gemini')")
        page.select_option("#dispatch-channel", "orca")
        page.wait_for_timeout(600)
        findings["after_switch_chips"] = page.eval_on_selector_all(
            "#dispatch-agents .agent-chip",
            "els => els.map(e => ({text: e.textContent.trim(), selected: e.classList.contains('selected')}))")
        page.wait_for_timeout(1000)
        findings["compat_note_present"] = page.eval_on_selector(
            "#dispatch-agent-compat", "el => !el.classList.contains('hidden')")
        findings["compat_note_text"] = page.eval_on_selector("#dispatch-agent-compat", "el => el.innerText")
        findings["send_disabled"] = page.eval_on_selector("#btn-send-orca", "el => el.disabled")
        findings["chips"] = page.eval_on_selector_all(
            "#dispatch-agents .agent-chip", "els => els.map(e => ({text: e.textContent.trim(), disabled: e.getAttribute('aria-disabled')}))")
        page.screenshot(path=str(out / "orca-agent-compat-dispatch.png"), full_page=False)
        findings["console_errors"] = errors
        browser.close()

    print(json.dumps(findings, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
