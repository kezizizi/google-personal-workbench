"""Tests for scripts/check_codemap.py and docs/CODEMAP.md."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_codemap  # noqa: E402


class CodemapTest(unittest.TestCase):
    def test_every_path_in_codemap_exists(self) -> None:
        missing, total = check_codemap.check_codemap()
        self.assertGreater(total, 50)
        self.assertEqual(missing, [], f"CODEMAP 里不存在的路径：{missing}")

    def test_missing_path_is_reported(self) -> None:
        text = "有效 `src/App.tsx`，失效 `src/components/NoSuchFile.tsx`，通配 `src/components/Next*.tsx`，命令 `npm run build`，路由 `#/__next-ui`。"
        self.assertEqual(check_codemap.find_missing(text), ["src/components/NoSuchFile.tsx"])

    def test_unmatched_glob_is_reported(self) -> None:
        self.assertEqual(check_codemap.find_missing("`src/nope/*.tsx`"), ["src/nope/*.tsx"])


if __name__ == "__main__":
    unittest.main()
