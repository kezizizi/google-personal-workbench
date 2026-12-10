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
            shutil.copytree(dist_dir, copied_dist)
            target_id = "CARD-04.03"
            replaced = False
            for js_file in copied_dist.rglob("*.js"):
                text = js_file.read_text(encoding="utf-8")
                if target_id in text:
                    js_file.write_text(text.replace(target_id, "REMOVED-00.00"), encoding="utf-8")
                    replaced = True
            self.assertTrue(replaced, f"Expected {target_id} in built JS bundle")
            missing, _required, _deleted = check_features.check_features(dist_dir=copied_dist)
            self.assertIn(target_id, missing)
            self.assertEqual(check_features.main(["--dist", str(copied_dist)]), 1)

    def test_approved_deletion_is_excluded(self) -> None:
        dist_dir = ROOT / "workbench/static/dist"
        with temp_directory() as scratch:
            copied_dist = Path(scratch) / "dist"
            shutil.copytree(dist_dir, copied_dist)
            target_id = "CARD-04.03"
            for js_file in copied_dist.rglob("*.js"):
                text = js_file.read_text(encoding="utf-8")
                if target_id in text:
                    js_file.write_text(text.replace(target_id, "REMOVED-00.00"), encoding="utf-8")
            pages_dir = Path(scratch) / "pages"
            pages_dir.mkdir()
            (pages_dir / "card.md").write_text(
                "| 编号 | 结论 | 说明 |\n|---|---|---|\n| CARD-04.03 | 删除 | 测试批准删除 |\n",
                encoding="utf-8",
            )
            missing, _required, deleted = check_features.check_features(pages_dir=pages_dir, dist_dir=copied_dist)
            self.assertIn(target_id, deleted)
            self.assertNotIn(target_id, missing)


if __name__ == "__main__":
    unittest.main()
