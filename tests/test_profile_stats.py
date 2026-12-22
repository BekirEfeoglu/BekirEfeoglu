import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
NS = {"s": "http://www.w3.org/2000/svg"}


class ProfileStatsTests(unittest.TestCase):
    def test_visible_activity_summary_excludes_the_day_before_the_window(self):
        from profile_stats import activity_svg

        last = date(2026, 1, 3)
        counts = {last - timedelta(days=31): 500, last - timedelta(days=30): 301, last: 700}
        doc = ET.fromstring(activity_svg(counts, last, "light"))
        visible = " ".join(t.text or "" for t in doc.findall(".//s:text", NS))
        self.assertIn("1.001 katkı", visible)

    def test_mock_cli_builds_four_cards(self):
        with tempfile.TemporaryDirectory() as temp:
            run = subprocess.run([sys.executable, str(ROOT / "src/profile_stats.py"),
                                  "--mock", "--out-dir", temp], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            for theme in ("dark", "light"):
                for kind in ("streak", "activity"):
                    doc = ET.parse(Path(temp) / f"{kind}-{theme}.svg")
                    self.assertEqual(doc.getroot().get("width"), "960")
                    self.assertIn("Örnek veri", "".join(doc.getroot().itertext()))

    def test_current_streak_survives_midnight_and_crosses_years(self):
        from profile_stats import contribution_runs

        today = date(2026, 1, 3)
        counts = {date(2025, 12, 31): 12, date(2026, 1, 1): 1, date(2026, 1, 2): 4, today: 0}
        expected = (date(2025, 12, 31), date(2026, 1, 2))
        self.assertEqual(contribution_runs(counts, today), (expected, expected))
        self.assertEqual(contribution_runs(counts, today + timedelta(days=1)), (None, expected))
        self.assertEqual(contribution_runs({}, today), (None, None))

    def test_longest_run_is_distinct_from_current_run(self):
        from profile_stats import contribution_runs

        day = date(2026, 4, 1)
        counts = {day + timedelta(days=i): 3 for i in (0, 1, 2, 5, 6)}
        current, longest = contribution_runs(counts, day + timedelta(days=6))
        self.assertEqual(current, (day + timedelta(days=5), day + timedelta(days=6)))
        self.assertEqual(longest, (day, day + timedelta(days=2)))

    def test_chart_includes_only_the_latest_31_calendar_days(self):
        from profile_stats import activity_svg

        last = date(2026, 1, 3)
        first = last - timedelta(days=30)
        counts = {first - timedelta(days=1): 800, first: 2, last: 17}
        for data in (counts, {}):
            chart = ET.fromstring(activity_svg(data, last, "dark"))
            points = chart.findall(".//s:circle/s:title", NS)
            self.assertEqual(len(points), 31)
            self.assertEqual(points[0].text, f"{first}: {data.get(first, 0)} katkı")
            self.assertEqual(points[-1].text, f"{last}: {data.get(last, 0)} katkı")
            self.assertTrue(all("800 katkı" not in p.text for p in points))

    def test_busiest_day_fills_at_least_two_thirds_of_the_chart(self):
        from profile_stats import activity_svg

        today = date(2026, 1, 3)
        for peak in range(2, 700):
            chart = ET.fromstring(activity_svg({today: peak}, today, "dark"))
            ticks = [int(t.text) for t in chart.findall(".//s:text[@x='47']", NS)]
            self.assertEqual(ticks, [i * ticks[1] for i in range(4)])
            self.assertLessEqual(peak, ticks[-1])
            self.assertGreaterEqual(peak / ticks[-1], 2 / 3, f"peak {peak}, axis {ticks}")
