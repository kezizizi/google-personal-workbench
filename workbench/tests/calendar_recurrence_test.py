"""Calendar recurrence rules through the pure expansion interface."""

from datetime import date, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from calendar_recurrence import expand_occurrences
from config import named_time_zone


class CalendarRecurrenceTest(unittest.TestCase):
    def expand(self, rule, first, last, *, start="2032-01-31", end="", zone=timezone.utc):
        return list(expand_occurrences(
            rule, start, end, date.fromisoformat(first), date.fromisoformat(last), zone, zone))

    def test_daily_crosses_month_with_inclusive_end(self):
        rows = self.expand({"frequency": "daily", "until": "2032-02-02"}, "2032-01-30", "2032-02-04")
        self.assertEqual([str(row.day) for row in rows], ["2032-01-31", "2032-02-01", "2032-02-02"])

    def test_weekly_uses_selected_weekdays_and_exclusive_query_end(self):
        rows = self.expand({"frequency": "weekly", "weekdays": [0, 2]}, "2032-01-30", "2032-02-09")
        self.assertEqual([str(row.day) for row in rows], ["2032-02-02", "2032-02-04"])

    def test_monthly_skips_missing_day_31(self):
        rows = self.expand({"frequency": "monthly", "month_day": 31}, "2032-01-01", "2032-05-01")
        self.assertEqual([str(row.day) for row in rows], ["2032-01-31", "2032-03-31"])

    def test_february_29_only_in_leap_year(self):
        rule = {"frequency": "monthly", "month_day": 29}
        rows = self.expand(rule, "2032-02-01", "2032-03-01", start="2031-01-29")
        self.assertEqual([str(row.day) for row in rows], ["2032-02-29"])
        self.assertEqual(self.expand(rule, "2031-02-01", "2031-03-01", start="2031-01-29"), [])

    def test_timed_occurrence_preserves_local_hour_across_dst(self):
        rows = self.expand({"frequency": "daily"}, "2032-03-13", "2032-03-16",
                           start="2032-03-13T09:00:00-05:00", end="2032-03-13T10:00:00-05:00",
                           zone=named_time_zone("America/New_York"))
        self.assertEqual([row.start for row in rows], [
            "2032-03-13T09:00:00-05:00", "2032-03-14T09:00:00-04:00", "2032-03-15T09:00:00-04:00"])
        self.assertTrue(all(row.end[11:16] == "10:00" for row in rows))

    def test_ongoing_occurrence_can_start_before_query(self):
        rows = self.expand({"frequency": "weekly", "weekdays": [0]}, "2032-02-03", "2032-02-04",
                           start="2032-02-02", end="2032-02-04")
        self.assertEqual([(row.start, row.end) for row in rows], [("2032-02-02", "2032-02-04")])

    def test_nonexistent_local_time_moves_forward_in_dst_gap(self):
        rows = self.expand({"frequency": "daily"}, "2032-03-14", "2032-03-15",
                           start="2032-03-13T02:30:00-05:00", zone=named_time_zone("America/New_York"))
        self.assertEqual([(row.day.isoformat(), row.start) for row in rows],
                         [("2032-03-14", "2032-03-14T03:30:00-04:00")])

    def test_occurrence_date_uses_series_zone_even_in_another_display_zone(self):
        rows = list(expand_occurrences(
            {"frequency": "daily"}, "2032-02-02T01:00:00+08:00", "",
            date(2032, 2, 1), date(2032, 2, 2), timezone(timedelta(hours=8)), timezone.utc))
        self.assertEqual([row.day.isoformat() for row in rows], ["2032-02-02"])


if __name__ == "__main__":
    unittest.main()
