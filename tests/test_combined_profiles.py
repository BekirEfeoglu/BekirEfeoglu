import sys
import unittest
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from generator import Day, fetch_calendar, plan_cycle
from profile_stats import contribution_runs, fetch_history


# Only the old account contributed on Dec 31; both contributed on Jan 1.
DAYS = {
    "befeogluu": [("2025-12-31", 2, "FIRST_QUARTILE"), ("2026-01-01", 3, "THIRD_QUARTILE")],
    "BekirEfeoglu": [("2025-12-30", 0, "NONE"), ("2026-01-01", 5, "SECOND_QUARTILE"),
                     ("2026-01-02", 7, "FOURTH_QUARTILE"),
                     ("2026-01-04", 0, "NONE")],
}


def calendar_reply(token, query, login="BekirEfeoglu", **bounds):
    if "createdAt" in query:
        joined = "2025-03-01" if login == "befeogluu" else "2025-12-01"
        return {"createdAt": joined + "T00:00:00Z", "contributionsCollection": {"contributionYears": [2025, 2026]}}
    weeks = defaultdict(list)
    for iso, count, level in DAYS[login]:
        if bounds and not bounds["from"][:10] <= iso <= bounds["to"][:10]:
            continue
        day = date.fromisoformat(iso)
        sunday = day - timedelta(days=(day.weekday() + 1) % 7)
        weeks[sunday.isoformat()].append({"date": iso, "contributionCount": count, "contributionLevel": level})
    total = sum(d["contributionCount"] for days in weeks.values() for d in days)
    return {"contributionsCollection": {"contributionCalendar": {"totalContributions": total, "weeks": [
        {"firstDay": start, "contributionDays": days} for start, days in weeks.items()
    ]}}}


class CombinedProfileTests(unittest.TestCase):
    def test_mismatched_github_total_rejects_calendar_and_history(self):
        def inconsistent(*args, **kwargs):
            reply = calendar_reply(*args, **kwargs)
            if "createdAt" not in reply:
                reply["contributionsCollection"]["contributionCalendar"]["totalContributions"] += 1
            return reply

        with patch("generator.query_user", side_effect=inconsistent), self.assertRaises(ValueError):
            fetch_calendar(None)
        with patch("profile_stats.query_user", side_effect=inconsistent), self.assertRaises(ValueError):
            fetch_history(None, datetime(2026, 1, 3, tzinfo=timezone.utc))

    def test_duplicate_day_in_one_account_cannot_silently_replace_history(self):
        login = "befeogluu"
        with patch.dict(DAYS, {login: DAYS[login] + [DAYS[login][0]]}), \
                patch("profile_stats.query_user", side_effect=calendar_reply), self.assertRaises(ValueError):
            fetch_history(None, datetime(2026, 1, 3, tzinfo=timezone.utc))

    @patch("generator.query_user", side_effect=calendar_reply)
    def test_cnc_merges_dates_across_differently_aligned_weeks(self, _query):
        cells = fetch_calendar(None)
        self.assertEqual(cells.get((50, 3)), Day(date(2025, 12, 31), 2, 1))
        self.assertEqual(cells[50, 4], Day(date(2026, 1, 1), 8, 3))
        self.assertEqual(cells[50, 5], Day(date(2026, 1, 2), 7, 4))
        self.assertEqual(sum(day.count for day in cells.values()), 17)
        self.assertEqual(sum(m.feed for m in plan_cycle(cells, "adaptive_contour")), 3)

    @patch("profile_stats.query_user", side_effect=calendar_reply)
    def test_daily_and_lifetime_totals_and_streak_bridge_the_accounts(self, _query):
        now = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)
        counts, joined = fetch_history(None, now)
        self.assertEqual(joined, date(2025, 3, 1))
        self.assertEqual(counts, {date(2025, 12, 30): 0, date(2025, 12, 31): 2,
                                  date(2026, 1, 1): 8, date(2026, 1, 2): 7})
        self.assertEqual(sum(counts.values()), 17)
        run = (date(2025, 12, 31), date(2026, 1, 2))
        self.assertEqual(contribution_runs(counts, now.date()), (run, run))
