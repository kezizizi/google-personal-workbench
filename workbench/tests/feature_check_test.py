"""Tests for scripts/check_features.py contract marker verification."""

from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

from workspace_temp import temp_directory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_features  # noqa: E402


def _copy_dist_without_marker(dist_dir: Path, copied_dist: Path, target_id: str) -> bool:
    shutil.copytree(dist_dir, copied_dist)
    replaced = False
    for js_file in copied_dist.rglob("*.js"):
        text = js_file.read_text(encoding="utf-8")
        if target_id in text:
            js_file.write_text(text.replace(target_id, "REMOVED-00.00"), encoding="utf-8")
            replaced = True
    return replaced


class FeatureCheckTest(unittest.TestCase):
    def test_current_build_passes(self) -> None:
        missing, required, _deleted = check_features.check_features()
        self.assertGreater(len(required), 0)
        self.assertEqual(missing, [], f"Missing data-feature markers: {missing}")

    def test_intentionally_removed_marker_fails(self) -> None:
        dist_dir = ROOT / "workbench/static/dist"
        self.assertTrue(dist_dir.is_dir(), "Build artifacts must exist before running feature_check_test")
        with temp_directory() as scratch:
            copied_dist = Path(scratch) / "dist"
            target_id = "CARD-04.03"
            self.assertTrue(
                _copy_dist_without_marker(dist_dir, copied_dist, target_id),
                f"Expected {target_id} in built JS bundle",
            )
            missing, _required, _deleted = check_features.check_features(dist_dir=copied_dist)
            self.assertIn(target_id, missing)
            self.assertEqual(check_features.main(["--dist", str(copied_dist)]), 1)

    def test_approved_deletion_is_excluded(self) -> None:
        dist_dir = ROOT / "workbench/static/dist"
        with temp_directory() as scratch:
            copied_dist = Path(scratch) / "dist"
            target_id = "CARD-04.03"
            _copy_dist_without_marker(dist_dir, copied_dist, target_id)
            pages_dir = Path(scratch) / "pages"
            pages_dir.mkdir()
            (pages_dir / "card.md").write_text(
                "| 编号 | 结论 | 说明 |\n|---|---|---|\n| CARD-04.03 | 删除 | 测试批准删除 |\n",
                encoding="utf-8",
            )
            missing, _required, deleted = check_features.check_features(pages_dir=pages_dir, dist_dir=copied_dist)
            self.assertIn(target_id, deleted)
            self.assertNotIn(target_id, missing)

    def test_shell_is_checked_by_default(self) -> None:
        self.assertIn("SHELL", check_features.DEFAULT_PAGES)
        _missing, required, _deleted = check_features.check_features()
        self.assertIn("SHELL-04.04", required)
        self.assertIn("SHELL-05.05", required)

    def test_headless_feature_needs_no_marker(self) -> None:
        # SHELL-06.02 是后台通知，没有界面元素；页面决定文档写「保留（无界面）」后核对脚本不再要求标记。
        _missing, required, _deleted = check_features.check_features()
        self.assertNotIn("SHELL-06.02", required)
        with temp_directory() as scratch:
            pages_dir = Path(scratch) / "pages"
            pages_dir.mkdir()
            (pages_dir / "shell.md").write_text("| SHELL-06.02 | 通知 | 保留 | 无 |\n", encoding="utf-8")
            missing, required, _deleted = check_features.check_features(pages_dir=pages_dir)
            self.assertIn("SHELL-06.02", required)
            self.assertIn("SHELL-06.02", missing)

    def test_kept_without_ui_is_not_a_deletion(self) -> None:
        with temp_directory() as scratch:
            pages_dir = Path(scratch)
            (pages_dir / "x.md").write_text("| `SHELL-06.02` | 通知 | 保留（无界面） | 后台 |\n", encoding="utf-8")
            self.assertEqual(check_features.parse_headless_features(pages_dir), {"SHELL-06.02"})
            self.assertEqual(check_features.parse_deleted_features(pages_dir), set())

    def test_headless_exemption_only_covers_the_rows_own_id(self) -> None:
        with temp_directory() as scratch:
            pages_dir = Path(scratch)
            (pages_dir / "x.md").write_text(
                "| `SHELL-06.02` | 通知，不同于 SHELL-01.01 | 保留（无界面） | 与 SHELL-04.04 无关 |\n"
                "| `SHELL-01.01` | 品牌 | 保留 | 见 SHELL-06.02 |\n",
                encoding="utf-8",
            )
            self.assertEqual(check_features.parse_headless_features(pages_dir), {"SHELL-06.02"})


if __name__ == "__main__":
    unittest.main()
