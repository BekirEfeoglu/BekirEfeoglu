import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import generator
import profile_stats

NS = {"s": "http://www.w3.org/2000/svg"}
# 00:30 on 1 January in Türkiye, still 31 December in UTC.
NEW_YEAR = datetime(2025, 12, 31, 21, 30, tzinfo=timezone.utc)


class TurkishDayTests(unittest.TestCase):
    def test_github_is_asked_to_group_days_in_turkish_time(self):
        reply = io.BytesIO(json.dumps({"data": {"user": {"id": "1"}}}).encode())
        with patch("urllib.request.urlopen", return_value=reply) as urlopen:
            generator.query_user("token", "query")
        self.assertEqual(urlopen.call_args.args[0].get_header("Time-zone"), "Europe/Istanbul")

    def test_year_ranges_start_at_turkish_midnight_and_never_run_backwards(self):
        ranges = []

        def reply(token, query, login, **bounds):
            if not bounds:
                return {"createdAt": "2025-03-01T00:00:00Z", "contributionsCollection": {"contributionYears": [2025]}}
            ranges.append((datetime.fromisoformat(bounds["from"]), datetime.fromisoformat(bounds["to"])))
            day = {"date": bounds["to"][:10], "contributionCount": 1}
            return {"contributionsCollection": {"contributionCalendar": {
                "totalContributions": 1, "weeks": [{"contributionDays": [day]}]}}}

        now = NEW_YEAR.astimezone(timezone(timedelta(hours=3)))
        with patch("profile_stats.query_user", side_effect=reply):
            counts, _ = profile_stats.account_history(None, now, "BekirEfeoglu")
        self.assertEqual([start.astimezone(timezone.utc).isoformat() for start, _ in ranges],
                         ["2024-12-31T21:00:00+00:00", "2025-12-31T21:00:00+00:00"])
        self.assertTrue(all(start <= end for start, end in ranges))
        self.assertEqual(counts, {date(2025, 12, 31): 1, date(2026, 1, 1): 1})

    def test_today_changes_at_turkish_midnight(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch("generator.datetime") as calendar_clock, patch("profile_stats.datetime") as chart_clock, \
                patch.object(sys, "argv", ["profile_stats.py", "--mock", "--out-dir", folder]):
            calendar_clock.now.side_effect = chart_clock.now.side_effect = NEW_YEAR.astimezone
            self.assertEqual(max(day.date for day in generator.mock_calendar().values()), date(2026, 1, 1))
            profile_stats.main()
            chart = ET.parse(Path(folder) / "activity-dark.svg")
        self.assertTrue(chart.findall(".//s:circle/s:title", NS)[-1].text.startswith("2026-01-01:"))
