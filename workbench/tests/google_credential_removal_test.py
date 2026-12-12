#!/usr/bin/env python3
"""移除已保存的 Google 授权（#63）：只在用户确认后删除 google:bundle 一个条目，不显示凭据内容。

后端用临时凭据目录；浏览器部分用隔离实例与非默认端口，不读写真实数据目录。
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workspace_temp import temp_directory  # noqa: E402

SECRET = "fixture-google-secret"


class BackendTest(unittest.TestCase):
    def test_removes_only_the_google_entry_and_is_idempotent(self):
        import onboarding
        from onboarding_preferences import save_step

        with temp_directory() as tmp, patch.multiple(onboarding, CONFIG=Path(tmp)), \
                patch.object(onboarding, "_use_dpapi", return_value=False):
            onboarding.save_credential("google:bundle", SECRET)
            onboarding.save_credential("Gemini", "other-key")
            self.assertEqual(save_step("remove-google-credential", {}), {"removed": True})
            self.assertEqual(set(onboarding.credential_names()), {"Gemini"})
            self.assertEqual(onboarding.credential("Gemini"), "other-key")
            self.assertEqual(save_step("remove-google-credential", {}), {"removed": False})

    def test_status_lists_the_name_without_the_content(self):
        import onboarding

        with temp_directory() as tmp, patch.multiple(onboarding, CONFIG=Path(tmp)), \
                patch.object(onboarding, "_use_dpapi", return_value=False):
            onboarding.save_credential("google:bundle", SECRET)
            status = onboarding.status()
            self.assertIn("google:bundle", status["keys"])
            self.assertNotIn(SECRET, repr(status))


def browser_check():
    from playwright.sync_api import expect, sync_playwright
    from live_server import live_server, legacy_page

    def seed(data_dir):
        import onboarding

        config = data_dir / "config"  # 本进程可能已导入过别的数据目录，这里直接指向实例的目录
        with patch.multiple(onboarding, CONFIG=config, SETTINGS=config / "onboarding.json"):
            onboarding.update_settings(complete=True)
            onboarding.save_credential("google:bundle", SECRET)

    with live_server() as (port, data_dir, _), sync_playwright() as playwright:
        seed(data_dir)
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        use_edge = not Path(playwright.chromium.executable_path).is_file() and edge.is_file()
        browser = playwright.chromium.launch(executable_path=str(edge) if use_edge else None)
        page = legacy_page(browser)
        page.set_default_timeout(10000)
        page.goto(f"http://127.0.0.1:{port}/#/settings/legacy", wait_until="networkidle")
        page.get_by_role("tab", name="旧数据迁移").click()
        region = page.get_by_role("region", name="已保存的 Google 授权")
        expect(region).to_be_visible()
        expect(page.get_by_text(SECRET)).to_have_count(0)
        # 第一步只出现确认，不会自动删除
        region.get_by_role("button", name="移除已保存的 Google 授权").click()
        assert "google:bundle" in page.request.get(f"http://127.0.0.1:{port}/api/setup").json()["keys"]
        region.get_by_role("button", name="取消").click()
        assert "google:bundle" in page.request.get(f"http://127.0.0.1:{port}/api/setup").json()["keys"]
        region.get_by_role("button", name="移除已保存的 Google 授权").click()
        region.get_by_role("button", name="确认移除").click()
        expect(page.get_by_role("region", name="已保存的 Google 授权")).to_have_count(0)
        assert "google:bundle" not in page.request.get(f"http://127.0.0.1:{port}/api/setup").json()["keys"]
        browser.close()


class BrowserTest(unittest.TestCase):
    def test_remove_requires_confirmation(self):
        browser_check()


if __name__ == "__main__":
    unittest.main(verbosity=2)
