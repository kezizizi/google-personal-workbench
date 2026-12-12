"""Unit tests for patrol deterministic detectors and target guardrails."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))

import patrol  # noqa: E402
import patrol_detectors as det  # noqa: E402


class PatrolGuardrailTests(unittest.TestCase):
    def test_rejects_production_port_19065_and_reserved_ports(self):
        for bad_url in (
            "http://127.0.0.1:19065",
            "http://localhost:19065/",
            "http://127.0.0.1:18765",
            "http://127.0.0.1:8000",
            "http://example.com:19066",
        ):
            with self.subTest(url=bad_url):
                with self.assertRaises(ValueError):
                    patrol.validate_patrol_target(bad_url)

    def test_rejects_real_data_dir(self):
        real_dir = (Path.home() / ".personal-workbench").resolve()
        for bad_dir in (real_dir, real_dir / "nested"):
            with self.subTest(data_dir=bad_dir):
                with self.assertRaises(ValueError):
                    patrol.validate_patrol_target("http://127.0.0.1:19066", data_dir=bad_dir)

    def test_accepts_fixture_port_19066(self):
        target = patrol.validate_patrol_target("http://127.0.0.1:19066")
        self.assertEqual(target["port"], 19066)
        self.assertEqual(target["base_url"], "http://127.0.0.1:19066")


class PatrolDetectorTests(unittest.TestCase):
    def test_duplicate_or_similar_text(self):
        bad_html = """
        <section class="surface-panel">
          <p>请确认本周季度路线图评审材料并及时同步。</p>
          <p>请确认本周季度路线图评审材料并及时同步！</p>
        </section>
        """
        snap = det.snapshot_from_html(bad_html)
        findings = det.detect_duplicate_or_similar_text(snap)
        self.assertTrue(findings, "Expected duplicate/similar text finding")
        self.assertEqual(findings[0]["detector"], "duplicate_or_similar_text")

        ok_html = """
        <section class="surface-panel">
          <p>整理季度产品路线图</p>
          <p>核对接口契约测试</p>
        </section>
        """
        self.assertEqual(det.detect_duplicate_or_similar_text(det.snapshot_from_html(ok_html)), [])

    def test_internal_token_leak(self):
        bad_html = """
        <main>
          <div>任务编号：550e8400-e29b-41d4-a716-446655440000</div>
          <div>哈希：deadbeefcafebabe12345678</div>
          <div>路径：C:\\Users\\example\\workspace\\notes.md</div>
          <div>时间：2026-12-10T09:30:00+08:00</div>
          <div>状态：needs_verification</div>
        </main>
        """
        findings = det.detect_internal_token_leak(det.snapshot_from_html(bad_html))
        kinds = {f["detail"].split(":")[0] for f in findings}
        self.assertTrue({"uuid", "hex", "local_path", "raw_timestamp", "internal_enum"}.issubset(kinds), kinds)

        ok_html = "<main><p>整理季度产品路线图 · 进行中 · 今天 09:30</p></main>"
        self.assertEqual(det.detect_internal_token_leak(det.snapshot_from_html(ok_html)), [])

    def test_internal_token_leak_allows_path_inside_details(self):
        path = "C:/Users/example/notes.md".replace("/", chr(92))
        snapshot = {"visible_text": f"详情 归档文件：{path}", "detail_texts": [f"归档文件：{path}"]}
        self.assertEqual(det.detect_internal_token_leak(snapshot), [])
        outside = {"visible_text": f"路径 {path}", "detail_texts": ["别的内容"]}
        self.assertEqual([f["detail"].split(":")[0] for f in det.detect_internal_token_leak(outside)], ["local_path"])

    def test_zero_count_chip_and_empty_section(self):
        bad_html = """
        <main>
          <div role="tablist">
            <button role="tab" class="chip">已完成 <span>0</span></button>
          </div>
          <section aria-label="关联日程">
            <h3>关联日程</h3>
            <div></div>
          </section>
        </main>
        """
        findings = det.detect_zero_count_chip_or_empty_section(det.snapshot_from_html(bad_html))
        subtypes = {f.get("subtype") for f in findings}
        self.assertEqual(subtypes, {"zero_count_chip", "empty_section"})

        ok_html = """
        <main>
          <div role="tablist">
            <button role="tab" class="chip">待处理 <span>3</span></button>
          </div>
          <section aria-label="关联日程">
            <h3>关联日程</h3>
            <p>季度路线图评审会</p>
          </section>
        </main>
        """
        self.assertEqual(det.detect_zero_count_chip_or_empty_section(det.snapshot_from_html(ok_html)), [])

    def test_oversized_panel(self):
        bad_html = '<section class="surface-panel" data-rect-height="2050"><h3>超长面板</h3><p>内容</p></section>'
        findings = det.detect_oversized_panel(det.snapshot_from_html(bad_html, viewport={"width": 1440, "height": 900}))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "oversized_panel")

        ok_html = '<section class="surface-panel" data-rect-height="600"><h3>正常面板</h3><p>内容</p></section>'
        self.assertEqual(det.detect_oversized_panel(det.snapshot_from_html(ok_html, viewport={"width": 1440, "height": 900})), [])

    def test_scrollable_textarea_overflow(self):
        bad_html = '<textarea aria-label="背景" data-scroll-height="240" data-client-height="120">很长的内容</textarea>'
        findings = det.detect_scrollable_textarea_overflow(det.snapshot_from_html(bad_html))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "scrollable_textarea_overflow")

        ok_html = '<textarea aria-label="背景" data-scroll-height="120" data-client-height="120">简短内容</textarea>'
        self.assertEqual(det.detect_scrollable_textarea_overflow(det.snapshot_from_html(ok_html)), [])

    def test_unexplained_disabled_control(self):
        bad_html = '<button type="button" disabled>保存修改</button>'
        findings = det.detect_unexplained_disabled_control(det.snapshot_from_html(bad_html))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "unexplained_disabled_control")

        ok_html = """
        <div>
          <button type="button" disabled title="没有未保存的修改">保存修改</button>
          <button type="button" disabled aria-describedby="why-disabled">提交</button>
          <span id="why-disabled">请先填写标题</span>
        </div>
        """
        self.assertEqual(det.detect_unexplained_disabled_control(det.snapshot_from_html(ok_html)), [])

    def test_console_or_network_error(self):
        snap = det.snapshot_from_html(
            "<main><p>ok</p></main>",
            console_errors=["Uncaught TypeError: cannot read property 'id'"],
            failed_requests=[{"url": "/api/overview", "status": 500}],
        )
        findings = det.detect_console_or_network_error(snap)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f["detector"] == "console_or_network_error" for f in findings))

    def test_unstyled_native_select(self):
        bad = det.snapshot_from_html('<select aria-label="小时"><option>00</option></select>')
        findings = det.detect_unstyled_native_select(bad)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["detector"], "unstyled_native_select")

        ok = det.snapshot_from_html(
            '<select aria-label="状态" class="next-field-select" data-appearance="base-select"><option>全部</option></select>'
            '<select aria-hidden="true" aria-label="隐藏表单值"><option>x</option></select>'
        )
        self.assertEqual(det.detect_unstyled_native_select(ok), [])

        legacy_browser = {"supports_base_select": False,
                          "native_selects": [{"label": "状态", "class_name": "next-pill-select", "appearance": "auto"}]}
        self.assertEqual(det.detect_unstyled_native_select(legacy_browser), [])

    def test_patrol_versions_init_script(self):
        import patrol
        self.assertIsNone(patrol.page_versions_init_script("default"))
        script = patrol.page_versions_init_script("next")
        self.assertIn("workbench.ui.pageVersions", script)
        for page_id in ("shell", "board", "card", "dispatch", "calendar", "inbox", "settings"):
            self.assertIn(page_id, script)
        with self.assertRaises(ValueError):
            patrol.page_versions_init_script("bogus")


class PatrolRunnerTests(unittest.TestCase):
    def test_optional_step_uses_normal_dispatch_and_swallows_only_failures(self):
        calls = []

        class FakePage:
            def wait_for_timeout(self, ms):
                pass

            def get_by_role(self, role, name="", exact=False):
                page = self

                class Loc:
                    def fill(self, value, timeout=0):
                        calls.append(("fill", value, timeout))
                        raise RuntimeError("control is not on this viewport")
                return Loc()

        patrol._perform_actions(FakePage(), [{"type": "fill", "role": "textbox", "name": "x", "value": "v", "optional": True}])
        self.assertEqual(calls, [("fill", "v", 1500)])  # fill was really attempted, then the failure was swallowed

    def test_unreachable_result_is_flagged_not_counted_as_clean(self):
        row = patrol._unreachable_result("desktop", {"width": 1, "height": 1}, "X-01", "boom")
        self.assertTrue(row["unreachable"])
        self.assertEqual(row["error"], "boom")

    def test_next_only_state_named_by_ids_without_next_is_reported(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            states = Path(tmp) / "states.json"
            states.write_text(json.dumps({"states": [{"id": "CARD-07", "page": "card", "title": "t", "next_only": True}]}), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                patrol.run_patrol(base_url="http://127.0.0.1:19099", states_file=states, out_dir=Path(tmp) / "out", state_ids="CARD-07")
            self.assertIn("--versions next", str(ctx.exception))


class PatrolRealDomTests(unittest.TestCase):
    """Run the real DOM collector in a browser, then the detector on its snapshot."""

    def _snapshot(self, body: str):
        from playwright.sync_api import sync_playwright
        import os
        with sync_playwright() as p:
            edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
            use_edge = not Path(p.chromium.executable_path).is_file() and edge.is_file()
            browser = p.chromium.launch(executable_path=str(edge) if use_edge else None)
            try:
                page = browser.new_page()
                page.set_content(f"<main>{body}</main>")
                snapshot = page.evaluate(patrol.DOM_COLLECTOR_JS)
            finally:
                browser.close()
        return snapshot

    def test_path_inside_open_details_is_allowed_for_both_summary_titles(self):
        path = "C:/Users/example/notes.md".replace("/", chr(92))
        for title in ("详情", "查看详情"):
            with self.subTest(title=title):
                snapshot = self._snapshot(f"<details open><summary>{title}</summary><p>归档文件：{path}</p></details>")
                self.assertEqual(det.detect_internal_token_leak(snapshot), [])

    def test_path_outside_details_or_in_other_disclosure_is_reported(self):
        path = "C:/Users/example/notes.md".replace("/", chr(92))
        snapshot = self._snapshot(f"<p>路径：{path}</p><details open><summary>更多选项</summary><p>{path}</p></details>")
        self.assertEqual([f["detail"].split(":")[0] for f in det.detect_internal_token_leak(snapshot)], ["local_path"])

    def test_aborted_requests_are_not_reported(self):
        snapshot = {"failed_requests": [{"url": "http://x/api/inbox", "status": None, "error": "net::ERR_ABORTED"},
                                         {"url": "http://x/api/y", "status": 500, "error": None}]}
        details = [f["detail"] for f in det.detect_console_or_network_error(snapshot)]
        self.assertEqual(len(details), 1)
        self.assertIn("HTTP 500", details[0])


if __name__ == "__main__":
    unittest.main()
