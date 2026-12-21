
import csv
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from stockbench import backend, layered, recursive
from stockbench.engines.intervals import FACT
from stockbench.market import Market, Quote
from stockbench.paper_inputs import query_answers


class PaperConstructionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.days = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(25)]
        prices = [100] * 20 + [98, 110, 105, 97, 90]
        quotes = {
            d: Quote(*(Decimal(str(p)) for _ in range(4)), Decimal(100))
            for d, p in zip(self.days, prices)
        }
        self.market = Market(
            {"A": quotes},
            {"电子": dict.fromkeys(self.days, Decimal(100))},
            {"A": ("电子",)},
            set(),
            self.days,
            {"A": "sA"},
            {"电子": "sec_electronics"},
            {"A": "wactive"},
        )

    def folder(self, name):
        folder = self.root / name
        folder.mkdir()
        return folder

    def test_layered_absolute_coordinates(self):
        
        dates = self.days[20:]
        first, shifted = self.folder("first"), self.folder("shifted")
        layered.build(self.market, dates, first)
        layered.build(self.market, dates, shifted, origin=73)
        expected = set()
        for line in (first / "facts.txt").read_text().splitlines():
            p, args, lc, a, b, rc = FACT.fullmatch(line).groups()
            expected.add(f"{p}({args})@{lc}{int(a) + 73},{int(b) + 73}{rc}")
        self.assertEqual(expected, set((shifted / "facts.txt").read_text().splitlines()))
        self.assertEqual(
            (first / "numeric_facts.csv").read_bytes(), (shifted / "numeric_facts.csv").read_bytes()
        )

    def test_cross_relative_semantics_survive_time_shift(self):
        dates = self.days[20:]
        first, shifted = self.folder("cross0"), self.folder("cross73")
        recursive.build_cross(self.market, dates, first)
        recursive.build_cross(self.market, dates, shifted, origin=73)
        a = backend.materialise(first, backend.rules_in(first), len(dates))
        b = backend.materialise(shifted, backend.rules_in(shifted), 73 + len(dates))
        self.assertTrue(a)
        self.assertEqual(
            {
                k: [(left + 73, r + 73, lc, rc) for left, r, lc, rc in spans]
                for k, spans in a.items()
            },
            b,
        )

    def test_drawdown_uses_absolute_keys(self):
        target = self.folder("drawdown")
        recursive.build_drawdown(self.market, self.days[20:], target, origin=73)
        lines = (target / "facts.txt").read_text().splitlines()
        key = recursive.step_key("sA", "wactive", 73)
        self.assertTrue(
            any(s.startswith(f"FirstCloseInWindow(sA,wactive,{key})@[73,73]") for s in lines)
        )
        self.assertFalse(any("@[0," in s for s in lines))

    def test_window_override_does_not_change_default_generator(self):
        self.assertEqual(self.market.window_id("A", self.days), "wactive")
        default = replace(self.market, window_names=None)
        self.assertEqual(default.window_id("A", self.days), "WsA_20200101_20200125")

    def test_query_reference_closed_and_open_boundaries(self):
        source = self.root / "materialisation/layered_5y_28_deep"
        source.mkdir(parents=True)
        with (source / "reference.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                ("predicate", "arguments", "start", "end", "left_closed", "right_closed")
            )
            writer.writerow(("P", '["sA","w"]', 2, 4, "true", "false"))
        folder = self.folder("queries")
        with (folder / "questions.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("id", "predicate", "arguments", "start_step", "end_step"))
            for label, first, last in (
                ("closed", 2, 2),
                ("open", 4, 4),
                ("partial", 3, 4),
                ("disjoint", 0, 1),
            ):
                writer.writerow((label, "P", '["sA","w"]', first, last))
        self.assertEqual(query_answers(self.root), 4)
        with (folder / "reference.csv").open(newline="") as stream:
            actual = {r["id"]: (r["reference"], r["overlap"]) for r in csv.DictReader(stream)}
        self.assertEqual(
            actual,
            {
                "closed": ("1", "full"),
                "open": ("0", "disjoint"),
                "partial": ("0", "partial"),
                "disjoint": ("0", "disjoint"),
            },
        )


if __name__ == "__main__":
    unittest.main()
