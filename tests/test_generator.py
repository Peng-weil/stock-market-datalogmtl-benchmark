
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from stockbench.market import read_market
from stockbench.workload import write_answers
from stockbench.cli import windows

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/synthetic32/input"


class GeneratorTests(unittest.TestCase):
    def test_quote_and_calendar_window(self):
        market = read_market(EXAMPLE)
        dates = [d for d in market.calendar if "2032-04-19" <= d <= "2032-05-12"]
        ms = list(windows(market, dates, 12, 6, "market"))
        self.assertEqual([len(block[1]) for block in ms], [12, 12])
        qs = list(windows(market, dates, 12, 6, "quotes"))
        self.assertTrue(any(len(days) > 12 for _, days, _ in qs))
        for view, days, stock in qs:
            self.assertEqual(list(view.quotes), [stock])
            self.assertEqual(sum(d in view.quotes[stock] for d in days), 12)

    def test_failed_tree_leaves_empty_destination(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "existing"
            out.mkdir()
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "stockbench",
                    "generate",
                    "--input",
                    str(EXAMPLE),
                    "--output",
                    str(out),
                    "--start",
                    "2032-01-05",
                    "--end",
                    "2032-01-09",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("60", res.stderr)
            self.assertEqual(list(out.iterdir()), [])

    def test_cli_two_windows_and_quote_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for unit in ("market", "quotes"):
                target = base / unit
                command = [
                    sys.executable,
                    "-m",
                    "stockbench",
                    "generate",
                    "--input",
                    str(EXAMPLE),
                    "--start",
                    "2032-04-19",
                    "--end",
                    "2032-05-12",
                    "--window-size",
                    "12",
                    "--stride",
                    "6",
                    "--window-unit",
                    unit,
                    "--output",
                    str(target),
                ]
                if unit == "quotes":
                    command.extend(["--groups", "layered", "cross", "drawdown"])
                subprocess.run(command, cwd=ROOT, check=True, capture_output=True)
                report = json.loads((target / "manifest.json").read_text())
                blocks = report["windows"]
                if unit == "market":
                    self.assertEqual([w["steps"] for w in blocks], [12, 12])
                    trees = [w["groups"]["tree"]["input"]["tree_sha256"] for w in blocks]
                    self.assertEqual(trees[0], trees[1])
                else:
                    self.assertEqual(len(blocks), 62)
                    self.assertTrue(any(w["steps"] > 12 for w in blocks))
                    self.assertEqual(len({w["stock"] for w in blocks}), 32)
                for name, expected in report["outputs"].items():
                    self.assertEqual(
                        hashlib.sha256((target / name).read_bytes()).hexdigest(), expected
                    )

    def test_query_interval_and_unknown(self):
        with tempfile.TemporaryDirectory() as t:
            folder = Path(t)
            with (folder / "queries.csv").open("w", newline="") as stream:
                w = csv.writer(stream)
                w.writerow(("query_id", "predicate", "arguments", "start", "end"))
                for i, (lo, hi) in enumerate(((0, 0), (1, 1), (0, 1), (1, 2), (3, 3))):
                    w.writerow((i, "Sample", json.dumps(["X"]), lo, hi))
            coverage = {("X", 0): "assessed", ("X", 1): "assessed", ("X", 3): "unassessable"}
            closure = {("Sample", ("X",)): [(0, 1, True, False), (2, 2, True, True)]}
            self.assertEqual(write_answers(folder, closure, coverage), (1, 1))
            with (folder / "answers.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(
                [r["answer"] for r in rows], ["true", "false", "false", "false", "false"]
            )
            self.assertEqual(rows[-1]["coverage"], "unassessable")


if __name__ == "__main__":
    unittest.main()
