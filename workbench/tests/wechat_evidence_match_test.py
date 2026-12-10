#!/usr/bin/env python3
"""回归：模型引用证据行时常去掉行首的「- 」或多出空白，不能因此丢掉整条提案。

真实事故：微信归档分析 15 片都成功，模型给出了提案，但证据行少了「- 」前缀，
逐字比对失败 → 证据被清空 → 审核环节丢弃无证据提案 → 界面只显示“没有提案”。
合成夹具，不含真实数据。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))

import llm_service  # noqa: E402

LINES = [
    "### 测试群（2 条）",
    "",
    "- [2030-01-06 21:19] 甲: [文件] 议程.docx",
    "- [2030-01-06 21:20] 乙: 请大家查收",
    "  ↳ 回复 甲: 议程",
]


class EvidenceMatchTest(unittest.TestCase):
    def resolve(self, quote):
        return llm_service.resolve_evidence_line(LINES, quote)

    def test_exact_line_still_matches(self):
        self.assertEqual(self.resolve(LINES[2]), LINES[2])

    def test_missing_list_prefix_maps_to_original_line(self):
        self.assertEqual(self.resolve("[2030-01-06 21:19] 甲: [文件] 议程.docx"), LINES[2])

    def test_extra_whitespace_is_tolerated(self):
        self.assertEqual(self.resolve("  -  [2030-01-06 21:20] 乙: 请大家查收  "), LINES[3])

    def test_invented_text_does_not_match(self):
        self.assertEqual(self.resolve("[2030-01-06 21:19] 甲: 完全不同的话"), "")

    def test_empty_quote_does_not_match(self):
        self.assertEqual(self.resolve(""), "")


if __name__ == "__main__":
    unittest.main()
