"""Pure validation and civil-date expansion for Calendar Entry recurrence."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Iterator


@dataclass(frozen=True)
class Occurrence:
    day: date
    start: str
    end: str


def calendar_date(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("请输入 YYYY-MM-DD 格式的日期")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("请输入 YYYY-MM-DD 格式的日期")
    return result


def normalize_recurrence(value: object, anchor_day: date) -> dict:
    if not isinstance(value, dict):
        raise ValueError("请选择有效的重复规则")
    frequency = value.get("frequency")
    selectors = {"daily": None, "weekly": "weekdays", "monthly": "month_day"}
    if not isinstance(frequency, str) or frequency not in selectors:
        raise ValueError("请选择每天、每周或每月重复")
    selector = selectors[frequency]
    allowed = {"frequency", "until"}
    if selector:
        allowed.add(selector)
    if value.keys() - allowed:
        raise ValueError("重复规则包含不支持的设置")
    rule = {"frequency": frequency}
    if frequency == "weekly":
        weekdays = value.get("weekdays")
        if not isinstance(weekdays, list) or not weekdays or any(
            type(day) is not int or not 0 <= day <= 6 for day in weekdays
        ):
            raise ValueError("请至少选择一个重复星期")
        rule["weekdays"] = sorted(set(weekdays))
    if frequency == "monthly":
        day = value.get("month_day")
        if type(day) is not int or not 1 <= day <= 31:
            raise ValueError("每月重复日期必须在 1 至 31 日之间")
        rule["month_day"] = day
    if value.get("until") is not None:
        until = calendar_date(value["until"])
        if until < anchor_day:
            raise ValueError("重复结束日期不能早于日程开始日期")
        rule["until"] = until.isoformat()
    return rule


def occurs_on(rule: dict, anchor_day: date, day: date) -> bool:
    if day < anchor_day or (rule.get("until") and day.isoformat() > rule["until"]):
        return False
    frequency = rule["frequency"]
    if frequency == "weekly":
        return day.weekday() in rule["weekdays"]
    if frequency == "monthly":
        return day.day == rule["month_day"]
    return frequency == "daily"


def _local(value: str, zone: tzinfo) -> datetime:
    timestamp = datetime.fromisoformat(value)
    return timestamp.astimezone(zone) if timestamp.tzinfo else timestamp.replace(tzinfo=zone)


def anchor_date(value: str, zone: tzinfo) -> date:
    return calendar_date(value) if len(value) == 10 else _local(value, zone).date()


def _shift_time(value: datetime, offset: timedelta) -> datetime:
    if not offset:
        return value
    shifted = value + offset
    # Round-trip through UTC to resolve a wall time in a DST gap.
    return shifted.astimezone(timezone.utc).astimezone(value.tzinfo)


def expand_occurrences(rule: dict | None, start: str, end: str, first: date, stop: date,
                       series_zone: tzinfo, display_zone: tzinfo) -> Iterator[Occurrence]:
    """Yield starts in [first, stop) and events overlapping it in the display zone."""
    all_day = len(start) == 10
    start_local = _local(start, series_zone)
    end_local = _local(end, series_zone) if end else start_local
    anchor = start_local.date()
    if all_day:
        first_candidate, last_candidate = first, stop - timedelta(days=1)
    else:
        lower = datetime.combine(first, time.min, display_zone).astimezone(timezone.utc)
        upper = datetime.combine(stop, time.min, display_zone).astimezone(timezone.utc)
        first_candidate = lower.astimezone(series_zone).date()
        last_candidate = upper.astimezone(series_zone).date()
    span = max(0, (end_local.date() - anchor).days)
    if rule:
        first_ordinal = max(anchor.toordinal(), first_candidate.toordinal() - span)
        last_ordinal = last_candidate.toordinal()
        if rule.get("until"):
            last_ordinal = min(last_ordinal, calendar_date(rule["until"]).toordinal())
        days = (date.fromordinal(n) for n in range(first_ordinal, last_ordinal + 1))
    else:
        days = (anchor,)
    for day in days:
        if rule and not occurs_on(rule, anchor, day):
            continue
        offset = day - anchor
        try:
            if all_day:
                last_day = end_local.date() + offset
                if day < stop and (day >= first or last_day > first):
                    yield Occurrence(day, day.isoformat(), last_day.isoformat() if end else "")
                continue
            shifted_start = _shift_time(start_local, offset)
            shifted_end = _shift_time(end_local, offset)
            begins = shifted_start.astimezone(timezone.utc)
            ends = shifted_end.astimezone(timezone.utc)
        except OverflowError:
            continue
        if rule and ends < begins:
            shifted_end = shifted_start
            ends = begins
        if begins >= upper or (begins < lower and ends <= lower):
            continue
        if not rule:
            yield Occurrence(day, start, end)
        else:
            yield Occurrence(day, shifted_start.isoformat(), shifted_end.isoformat() if end else "")
