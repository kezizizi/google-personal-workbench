"""1900–2100 年农历换算模块单元测试。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workbench"))

from lunar_calendar import (  # noqa: E402
    MAX_SOLAR_DATE,
    MIN_SOLAR_DATE,
    LunarDate,
    lunar_display_text,
    lunar_texts_for_range,
    solar_to_lunar,
)


class LunarCalendarTest(unittest.TestCase):
    def test_known_dates_boundaries_year_transitions_and_leap_months(self) -> None:
        cases = [
            # 1900 边界与年界
            ("1900-01-01", LunarDate(1899, 12, 1, False, "腊月", "初一", "腊月")),
            ("1900-01-30", LunarDate(1899, 12, 30, False, "腊月", "三十", "三十")),
            ("1900-01-31", LunarDate(1900, 1, 1, False, "正月", "初一", "正月")),
            ("1900-09-24", LunarDate(1900, 8, 1, True, "闰八月", "初一", "闰八月")),
            # 历史与世纪节点
            ("1949-10-01", LunarDate(1949, 8, 10, False, "八月", "初十", "初十")),
            ("2000-02-05", LunarDate(2000, 1, 1, False, "正月", "初一", "正月")),
            # 闰月与年界（含小月腊月廿九除夕）
            ("2020-05-22", LunarDate(2020, 4, 30, False, "四月", "三十", "三十")),
            ("2020-05-23", LunarDate(2020, 4, 1, True, "闰四月", "初一", "闰四月")),
            ("2023-03-22", LunarDate(2023, 2, 1, True, "闰二月", "初一", "闰二月")),
            ("2024-02-09", LunarDate(2023, 12, 30, False, "腊月", "三十", "三十")),
            ("2024-02-10", LunarDate(2024, 1, 1, False, "正月", "初一", "正月")),
            ("2025-07-25", LunarDate(2025, 6, 1, True, "闰六月", "初一", "闰六月")),
            ("2026-02-16", LunarDate(2025, 12, 29, False, "腊月", "廿九", "廿九")),
            ("2026-02-17", LunarDate(2026, 1, 1, False, "正月", "初一", "正月")),
            ("2033-12-22", LunarDate(2033, 11, 1, True, "闰冬月", "初一", "闰冬月")),
            # 2100 边界与年界
            ("2100-02-08", LunarDate(2099, 12, 30, False, "腊月", "三十", "三十")),
            ("2100-02-09", LunarDate(2100, 1, 1, False, "正月", "初一", "正月")),
            ("2100-12-31", LunarDate(2100, 12, 1, False, "腊月", "初一", "腊月")),
        ]
        for solar_str, expected in cases:
            with self.subTest(solar=solar_str):
                self.assertEqual(solar_to_lunar(solar_str), expected)
                self.assertEqual(solar_to_lunar(dt.date.fromisoformat(solar_str)), expected)
                self.assertEqual(lunar_display_text(solar_str), expected.display_text)

    def test_accepts_datetime_and_rejects_invalid_inputs(self) -> None:
        dt_value = dt.datetime(2026, 2, 17, 15, 30)
        self.assertEqual(solar_to_lunar(dt_value).display_text, "正月")

        with self.assertRaises(ValueError):
            solar_to_lunar("1899-12-31")
        with self.assertRaises(ValueError):
            solar_to_lunar("2101-01-01")
        with self.assertRaises(ValueError):
            solar_to_lunar("2026-02-30")
        with self.assertRaises(TypeError):
            solar_to_lunar(20260217)  # type: ignore[arg-type]

    def test_lunar_texts_for_range(self) -> None:
        self.assertEqual(
            lunar_texts_for_range("2026-02-15", "2026-02-19"),
            {
                "2026-02-15": "廿八",
                "2026-02-16": "廿九",
                "2026-02-17": "正月",
                "2026-02-18": "初二",
                "2026-02-19": "初三",
            },
        )
        self.assertEqual(
            lunar_texts_for_range(dt.date(2020, 5, 22), dt.date(2020, 5, 24)),
            {
                "2020-05-22": "三十",
                "2020-05-23": "闰四月",
                "2020-05-24": "初二",
            },
        )
        self.assertEqual(
            lunar_texts_for_range("1900-01-01", "1900-01-01"),
            {"1900-01-01": "腊月"},
        )
        self.assertEqual(
            lunar_texts_for_range("2100-12-30", "2100-12-31"),
            {"2100-12-30": "三十", "2100-12-31": "腊月"},
        )
        with self.assertRaises(ValueError):
            lunar_texts_for_range("2026-02-18", "2026-02-17")
        with self.assertRaises(ValueError):
            lunar_texts_for_range("1899-12-31", "1900-01-02")

    def test_full_span_continuity_1900_to_2100(self) -> None:
        current = MIN_SOLAR_DATE
        one_day = dt.timedelta(days=1)
        prev = None
        count = 0
        while current <= MAX_SOLAR_DATE:
            cur_lunar = solar_to_lunar(current)
            self.assertGreaterEqual(cur_lunar.month, 1)
            self.assertLessEqual(cur_lunar.month, 12)
            self.assertGreaterEqual(cur_lunar.day, 1)
            self.assertLessEqual(cur_lunar.day, 30)
            if prev is not None:
                if cur_lunar.day == 1:
                    self.assertIn(prev.day, (29, 30))
                else:
                    self.assertEqual(cur_lunar.day, prev.day + 1)
                    self.assertEqual(cur_lunar.month, prev.month)
                    self.assertEqual(cur_lunar.year, prev.year)
                    self.assertEqual(cur_lunar.is_leap, prev.is_leap)
            prev = cur_lunar
            current += one_day
            count += 1
        self.assertEqual(count, (MAX_SOLAR_DATE - MIN_SOLAR_DATE).days + 1)


if __name__ == "__main__":
    unittest.main()
