"""1900–2100 年内置农历数据表与公历→农历换算（纯标准库，无外部依赖）。"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import datetime as dt

__all__ = [
    "LunarDate",
    "MAX_SOLAR_DATE",
    "MIN_SOLAR_DATE",
    "lunar_display_text",
    "lunar_texts_for_range",
    "solar_to_lunar",
]

MIN_SOLAR_DATE = dt.date(1900, 1, 1)
MAX_SOLAR_DATE = dt.date(2100, 12, 31)
_FIRST_LUNAR_NEW_YEAR = dt.date(1900, 1, 31)

# 1900–2100 年农历年表（共 201 项，每年一个 20 位编码整数）：
# - 低 4 位 (0x0F)：闰月月份（0 表示无闰月，1–12 表示闰该月）
# - 高 12 位 (0x8000 >> (month - 1))：1–12 月大小月标志（1=30 天，0=29 天）
# - 第 17 位 (0x10000)：闰月大小月标志（1=30 天，0=29 天）
_LUNAR_INFO: tuple[int, ...] = (
    0x04BD8, 0x04AE0, 0x0A570, 0x054D5, 0x0D260, 0x0D950, 0x16554, 0x056A0, 0x09AD0, 0x055D2,  # 1900-1909
    0x04AE0, 0x0A5B6, 0x0A4D0, 0x0D250, 0x1D255, 0x0B540, 0x0D6A0, 0x0ADA2, 0x095B0, 0x14977,  # 1910-1919
    0x04970, 0x0A4B0, 0x0B4B5, 0x06A50, 0x06D40, 0x1AB54, 0x02B60, 0x09570, 0x052F2, 0x04970,  # 1920-1929
    0x06566, 0x0D4A0, 0x0EA50, 0x06E95, 0x05AD0, 0x02B60, 0x186E3, 0x092E0, 0x1C8D7, 0x0C950,  # 1930-1939
    0x0D4A0, 0x1D8A6, 0x0B550, 0x056A0, 0x1A5B4, 0x025D0, 0x092D0, 0x0D2B2, 0x0A950, 0x0B557,  # 1940-1949
    0x06CA0, 0x0B550, 0x15355, 0x04DA0, 0x0A5B0, 0x14573, 0x052B0, 0x0A9A8, 0x0E950, 0x06AA0,  # 1950-1959
    0x0AEA6, 0x0AB50, 0x04B60, 0x0AAE4, 0x0A570, 0x05260, 0x0F263, 0x0D950, 0x05B57, 0x056A0,  # 1960-1969
    0x096D0, 0x04DD5, 0x04AD0, 0x0A4D0, 0x0D4D4, 0x0D250, 0x0D558, 0x0B540, 0x0B6A0, 0x195A6,  # 1970-1979
    0x095B0, 0x049B0, 0x0A974, 0x0A4B0, 0x0B27A, 0x06A50, 0x06D40, 0x0AF46, 0x0AB60, 0x09570,  # 1980-1989
    0x04AF5, 0x04970, 0x064B0, 0x074A3, 0x0EA50, 0x06B58, 0x055C0, 0x0AB60, 0x096D5, 0x092E0,  # 1990-1999
    0x0C960, 0x0D954, 0x0D4A0, 0x0DA50, 0x07552, 0x056A0, 0x0ABB7, 0x025D0, 0x092D0, 0x0CAB5,  # 2000-2009
    0x0A950, 0x0B4A0, 0x0BAA4, 0x0AD50, 0x055D9, 0x04BA0, 0x0A5B0, 0x15176, 0x052B0, 0x0A930,  # 2010-2019
    0x07954, 0x06AA0, 0x0AD50, 0x05B52, 0x04B60, 0x0A6E6, 0x0A4E0, 0x0D260, 0x0EA65, 0x0D530,  # 2020-2029
    0x05AA0, 0x076A3, 0x096D0, 0x04AFB, 0x04AD0, 0x0A4D0, 0x1D0B6, 0x0D250, 0x0D520, 0x0DD45,  # 2030-2039
    0x0B5A0, 0x056D0, 0x055B2, 0x049B0, 0x0A577, 0x0A4B0, 0x0AA50, 0x1B255, 0x06D20, 0x0ADA0,  # 2040-2049
    0x14B63, 0x09370, 0x049F8, 0x04970, 0x064B0, 0x168A6, 0x0EA50, 0x06B20, 0x1A6C4, 0x0AAE0,  # 2050-2059
    0x0A2E0, 0x0D2E3, 0x0C960, 0x0D557, 0x0D4A0, 0x0DA50, 0x05D55, 0x056A0, 0x0A6D0, 0x055D4,  # 2060-2069
    0x052D0, 0x0A9B8, 0x0A950, 0x0B4A0, 0x0B6A6, 0x0AD50, 0x055A0, 0x0ABA4, 0x0A5B0, 0x052B0,  # 2070-2079
    0x0B273, 0x06930, 0x07337, 0x06AA0, 0x0AD50, 0x14B55, 0x04B60, 0x0A570, 0x054E4, 0x0D160,  # 2080-2089
    0x0E968, 0x0D520, 0x0DAA0, 0x16AA6, 0x056D0, 0x04AE0, 0x0A9D4, 0x0A2D0, 0x0D150, 0x0F252,  # 2090-2099
    0x0D520,  # 2100
)

_MONTH_NAMES: tuple[str, ...] = (
    "正月", "二月", "三月", "四月", "五月", "六月",
    "七月", "八月", "九月", "十月", "冬月", "腊月",
)

_DAY_NAMES: tuple[str, ...] = (
    "初一", "初二", "初三", "初四", "初五", "初六", "初七", "初八", "初九", "初十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
    "廿一", "廿二", "廿三", "廿四", "廿五", "廿六", "廿七", "廿八", "廿九", "三十",
)


@dataclass(frozen=True, slots=True)
class LunarDate:
    """公历日期对应的农历结构化结果与中文显示文本。"""

    year: int
    month: int
    day: int
    is_leap: bool
    month_text: str
    day_text: str
    display_text: str


def _leap_month(year: int) -> int:
    return _LUNAR_INFO[year - 1900] & 0x0F


def _leap_month_days(year: int) -> int:
    if not _leap_month(year):
        return 0
    return 30 if (_LUNAR_INFO[year - 1900] & 0x10000) else 29


def _month_days(year: int, month: int) -> int:
    return 30 if (_LUNAR_INFO[year - 1900] & (0x10000 >> month)) else 29


def _year_days(year: int) -> int:
    return sum(_month_days(year, m) for m in range(1, 13)) + _leap_month_days(year)


def _build_year_starts() -> tuple[int, ...]:
    starts: list[int] = []
    ordinal = _FIRST_LUNAR_NEW_YEAR.toordinal()
    for year in range(1900, 2101):
        starts.append(ordinal)
        ordinal += _year_days(year)
    return tuple(starts)


_LUNAR_YEAR_STARTS: tuple[int, ...] = _build_year_starts()


def _coerce_date(value: dt.date | str) -> dt.date:
    if isinstance(value, dt.datetime):
        parsed = value.date()
    elif isinstance(value, dt.date):
        parsed = value
    elif isinstance(value, str):
        parsed = dt.date.fromisoformat(value.strip())
    else:
        raise TypeError(f"期望 datetime.date 或 YYYY-MM-DD 字符串，收到 {type(value).__name__}")
    if parsed < MIN_SOLAR_DATE or parsed > MAX_SOLAR_DATE:
        raise ValueError(
            f"仅支持 {MIN_SOLAR_DATE.isoformat()} 至 {MAX_SOLAR_DATE.isoformat()} 之间的公历日期: {parsed.isoformat()}"
        )
    return parsed


def _format_lunar(year: int, month: int, day: int, is_leap: bool) -> LunarDate:
    month_text = f"{'闰' if is_leap else ''}{_MONTH_NAMES[month - 1]}"
    day_text = _DAY_NAMES[day - 1]
    display_text = month_text if day == 1 else day_text
    return LunarDate(
        year=year,
        month=month,
        day=day,
        is_leap=is_leap,
        month_text=month_text,
        day_text=day_text,
        display_text=display_text,
    )


def solar_to_lunar(value: dt.date | str) -> LunarDate:
    """将 1900-01-01 至 2100-12-31 的公历日期换算为农历日期。"""
    solar = _coerce_date(value)
    if solar < _FIRST_LUNAR_NEW_YEAR:
        # 1900-01-01 为农历己亥年（1899）腊月初一，1900-01-30 为腊月三十。
        return _format_lunar(1899, 12, (solar - MIN_SOLAR_DATE).days + 1, False)

    idx = bisect_right(_LUNAR_YEAR_STARTS, solar.toordinal()) - 1
    lunar_year = 1900 + idx
    offset = solar.toordinal() - _LUNAR_YEAR_STARTS[idx]
    leap = _leap_month(lunar_year)

    for month in range(1, 13):
        days = _month_days(lunar_year, month)
        if offset < days:
            return _format_lunar(lunar_year, month, offset + 1, False)
        offset -= days

        if leap == month:
            leap_days = _leap_month_days(lunar_year)
            if offset < leap_days:
                return _format_lunar(lunar_year, month, offset + 1, True)
            offset -= leap_days

    raise RuntimeError(f"农历换算越界: {solar.isoformat()}")  # pragma: no cover


def lunar_display_text(value: dt.date | str) -> str:
    """返回单个公历日期对应的农历日历格显示文本（初一显示月份名）。"""
    return solar_to_lunar(value).display_text


def lunar_texts_for_range(start: dt.date | str, end: dt.date | str) -> dict[str, str]:
    """按公历闭区间 [start, end] 批量返回 YYYY-MM-DD -> 农历显示文本映射。"""
    start_date = _coerce_date(start)
    end_date = _coerce_date(end)
    if end_date < start_date:
        raise ValueError("结束日期不能早于开始日期")

    result: dict[str, str] = {}
    current = start_date
    one_day = dt.timedelta(days=1)
    while current <= end_date:
        result[current.isoformat()] = solar_to_lunar(current).display_text
        current += one_day
    return result
