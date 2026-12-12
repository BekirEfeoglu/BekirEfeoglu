import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
STRATEGIES = ("adaptive_contour", "zigzag")
NS = {"s": "http://www.w3.org/2000/svg"}


class GeneratorTests(unittest.TestCase):
    def test_equal_combined_counts_stay_the_same_color_after_milling(self):
        from generator import Day, plan_cycle, render_svg

        cells = {(0, 0): Day(date(2026, 1, 4), 30, 1), (0, 1): Day(date(2026, 1, 5), 30, 2),
                 (0, 2): Day(date(2026, 1, 6), 80, 4)}
        moves = plan_cycle(cells, "adaptive_contour")
        for theme in ("dark", "light"):
            tree = ET.fromstring(render_svg(cells, moves, theme, "adaptive_contour", "MOCK"))
            stock = tree.findall(".//s:use[@href='#stock']", NS)
            self.assertEqual(stock[0].get("fill"), stock[1].get("fill"))
            self.assertNotEqual(stock[0].get("fill"), stock[2].get("fill"))
            for node in stock:
                opacity = node.find("s:animate[@attributeName='opacity']", NS)
                self.assertEqual(float(opacity.get("values").split(";")[-1]), 1)
            self.assertIn("prefers-reduced-motion", tree.find("s:style", NS).text)

    def test_progress_reaches_100_only_when_the_last_cut_finishes(self):
        from generator import Day, plan_cycle, render_svg

        cells = {(0, 0): Day(date(2026, 1, 4), 999, 4), (0, 1): Day(date(2026, 1, 5), 1, 1)}
        moves = plan_cycle(cells, "adaptive_contour")
        tree = ET.fromstring(render_svg(cells, moves, "dark", "adaptive_contour", "MOCK"))
        bar = tree.find(".//s:rect[@id='removed']/s:animate", NS)
        times = [float(t) * 26 for t in bar.get("keyTimes").split(";")]
        widths = list(map(float, bar.get("values").split(";")))
        self.assertAlmostEqual(times[widths.index(max(widths))], max(m.end for m in moves if m.feed), places=4)

    def test_single_contributing_day_does_not_stretch_one_cut_over_the_cycle(self):
        from generator import Day, plan_cycle

        moves = plan_cycle({(0, 0): Day(date(2026, 1, 4), 4, 1)}, "adaptive_contour")
        cut = next(m for m in moves if m.feed)
        self.assertLess(cut.end - cut.start, 1)
        self.assertEqual(moves[-1].end, 26)

    def test_offline_cli_writes_two_standalone_images(self):
        for strategy in STRATEGIES:
            with self.subTest(strategy=strategy), tempfile.TemporaryDirectory() as folder:
                run = subprocess.run(
                    [sys.executable, str(ROOT / "src/generator.py"), "--mock",
                     "--strategy", strategy, "--out-dir", folder],
                    capture_output=True, text=True,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                for theme in ("dark", "light"):
                    raw = (Path(folder) / f"cnc-toolpath-{theme}.svg").read_bytes()
                    tree = ET.fromstring(raw)
                    self.assertEqual(tree.get("viewBox"), "0 0 960 285")
                    self.assertLess(len(raw), 350_000)
                    self.assertIsNone(tree.find(".//s:script", NS))
                    self.assertIsNone(tree.find(".//s:image", NS))
                    self.assertNotIn(b"@import", raw)
                    for node in tree.iter():
                        if "href" in node.attrib:
                            self.assertTrue(node.get("href").startswith("#"))
                    self.assertIn("26s", {node.get("dur") for node in tree.iter()})
                    self.assertIn("MOCK", "".join(tree.itertext()))

    def test_live_failure_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            before = Path(folder) / "cnc-toolpath-dark.svg"
            before.write_bytes(b"previous")
            env = {k: v for k, v in os.environ.items() if k not in {"GH_PAT", "GITHUB_TOKEN"}}
            run = subprocess.run([sys.executable, str(ROOT / "src/generator.py"), "--out-dir", folder],
                                 env=env, capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("GITHUB_TOKEN", run.stderr)
            self.assertEqual(before.read_bytes(), b"previous")

    def test_partial_week_keeps_weekdays_and_drops_oldest_column(self):
        from generator import parse_weeks

        start = date(2025, 1, 5)
        weeks = []
        for i in range(53):
            sunday = start + timedelta(weeks=i)
            days = [{"date": (sunday + timedelta(days=d)).isoformat(), "contributionCount": i,
                     "contributionLevel": "FIRST_QUARTILE" if i else "NONE"}
                    for d in range(2 if i == 52 else 7)]
            weeks.append({"firstDay": sunday.isoformat(), "contributionDays": days})
        cells = parse_weeks(weeks)
        self.assertEqual(len(cells), 359)
        self.assertEqual(cells[0, 0].count, 1)
        self.assertEqual(cells[51, 1].count, 52)
        self.assertNotIn((51, 2), cells)
        with self.assertRaises(ValueError):
            parse_weeks([])

    def test_cut_schedule_and_byte_budget_at_extremes(self):
        from generator import Day, plan_cycle, render_svg

        for strategy in STRATEGIES:
            for n in (0, 1, 364):
                with self.subTest(strategy=strategy, cells=n):
                    cells = {(i // 7, i % 7): Day(date(2025, 1, 5) + timedelta(days=i), 7, 4)
                             for i in range(n)}
                    moves = plan_cycle(cells, strategy)
                    hits = [m for m in moves if m.cell is not None]
                    self.assertEqual({m.cell for m in hits}, set(cells))
                    self.assertEqual(len(hits), n)
                    self.assertEqual(moves[0].start, 0)
                    self.assertEqual(moves[-1].end, 26)
                    for a, b in zip(moves, moves[1:]):
                        self.assertEqual(a.end, b.start)
                        self.assertEqual(a.dest, b.origin)
                    for hit in hits:
                        self.assertTrue(hit.feed)
                    for theme in ("dark", "light"):
                        raw = render_svg(cells, moves, theme, strategy, "MOCK").encode()
                        self.assertLess(len(raw), 350_000)
                        tree = ET.fromstring(raw)
                        stock = tree.findall(".//s:use[@href='#stock']", NS)
                        self.assertEqual(len(stock), n)
                        self.assertEqual(sorted(round(float(s.find("s:animate", NS)
                                                            .get("keyTimes").split(";")[1]) * 26, 4)
                                                for s in stock),
                                         sorted(round(round(m.start / 26, 7) * 26, 4) for m in hits))

    def test_zigzag_crosses_empty_rows_and_adaptive_skips_them(self):
        from generator import Day, plan_cycle

        cells = {(0, 0): Day(date(2025, 1, 5), 3, 2)}
        zigzag = plan_cycle(cells, "zigzag")
        adaptive = plan_cycle(cells, "adaptive_contour")
        self.assertGreater(max(m.dest[1] for m in zigzag), max(m.dest[1] for m in adaptive))
        self.assertGreater(max(m.dest[0] for m in zigzag), max(m.dest[0] for m in adaptive))
