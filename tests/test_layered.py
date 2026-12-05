
import csv
import json
import unittest
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from stockbench.layered import TESTS, build, number_text


def rows(folder, name):
    with (folder / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


class LayeredTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        self.calendar = [(date(2001, 1, 1) + timedelta(days=i)).isoformat() for i in range(24)]
        closes = [100] * 20 + [104, None, 103, 90]
        self.quotes = {
            day: SimpleNamespace(open=price, high=price, low=price, close=price, volume=100)
            for day, price in zip(self.calendar, closes)
            if price is not None
        }
        sector = dict(zip(self.calendar, [100] * 20 + [102, 90, 90, 96]))
        second = dict.fromkeys(self.calendar, 100)
        del second[self.calendar[22]]
        self.market = SimpleNamespace(
            calendar=self.calendar,
            quotes={"A": self.quotes},
            indices={"Metal": sector, "Tech": second},
            memberships={"A": ("Metal", "Tech")},
            stock_id={"A": "s1"},
            sector_id={"Metal": "i1", "Tech": "i2"},
            window_id=lambda stock, dates: "w1",
        )

    def generate(self, first=20):
        build(self.market, self.calendar[first:], self.out)
        facts = rows(self.out, "numeric_facts.csv")
        return {(f["predicate"], f["entity"], f["sector"], f["time_start"]): f for f in facts}

    def test_stock_and_index_gaps(self):
        facts = self.generate()
        start, gap, resumed, end = self.calendar[20:]

        def value(name, day=start, sector=""):
            return Decimal(facts[name, "A", sector, day]["value"])

        
        self.assertAlmostEqual(float(value("DailyReturn", resumed)), -1 / 104, places=12)
        self.assertNotIn(("RelativeReturn", "A", "Metal", resumed), facts)
        self.assertNotIn(("RelativeReturn", "A", "Tech", end), facts)
        self.assertEqual(value("RelativeReturn", sector="Metal"), Decimal(".02"))
        self.assertEqual(Decimal(facts["SectorReturn", "Tech", "Tech", end]["value"]), 0)
        self.assertNotIn(("ClosePrice", "A", "", gap), facts)
        self.assertAlmostEqual(
            float(value("WindowVolatility")), abs(0.04 + 13 / 103) / 2**0.5, places=12
        )
        self.assertAlmostEqual(float(value("MaxDrawdown")), 14 / 104, places=12)
        self.assertAlmostEqual(float(value("WindowReturn")), -14 / 104, places=12)

    def test_warmup_signed_guards_and_half_open_states(self):
        facts = self.generate()
        self.assertEqual(
            Decimal(facts["MA5", "A", "", self.calendar[20]]["value"]), Decimal("100.8")
        )
        self.assertEqual(
            Decimal(facts["MA20", "A", "", self.calendar[20]]["value"]), Decimal("100.2")
        )
        atoms = set((self.out / "facts.txt").read_text().splitlines())
        for atom in (
            "RelativeReturn_GE_0p02(s1,i1,w1)@[0,0]",
            "VolumeRatio20_GE_1p0Step(s1,w1)@[0,1)",
            "VolumeRatio20_GE_1p0Step(s1,w1)@[2,4)",
            "SectorReturn_LE_m0p02(i1,w1)@[1,1]",
            "MA5AboveMA20Step(s1,w1)@[0,1)",
        ):
            self.assertIn(atom, atoms)
        self.assertNotIn("VolumeRatio20_GE_1p0Step(s1,w1)@[0,4)", atoms)
        self.assertNotIn("MA5AboveMA20(s1,w1)@[-1,-1]", atoms)

    def test_zero_median_equal_averages_and_insufficient_history(self):
        for q in self.quotes.values():
            q.volume = Decimal(0)
            q.close = Decimal(100)
        facts = self.generate(0)
        names = {row["predicate"] for row in facts.values()}
        self.assertFalse(names & {"VolumeRatio20", "MA5AboveMA20", "MA5BelowMA20"})
        self.assertNotIn(("MA20", "A", "", self.calendar[18]), facts)
        self.assertIn(("MA20", "A", "", self.calendar[19]), facts)
        self.assertNotIn(("DailyReturn", "A", "", self.calendar[0]), facts)

    def test_sources_resolve_to_exact_atoms(self):
        facts = self.generate()
        raw = {f["fact_id"]: f for f in facts.values()}
        provenance = {
            r["fact_id"]: json.loads(r["sources"]) for r in rows(self.out, "provenance.csv")
        }
        self.assertEqual(provenance.keys(), raw.keys())
        for refs in provenance.values():
            self.assertTrue(refs)
            for ref in refs:
                self.assertIn(ref["file"], {"quotes.csv", "memberships.csv", "indices.csv"})
        event = facts["RelativeReturn", "A", "Metal", self.calendar[20]]
        self.assertEqual(
            provenance[event["fact_id"]][0],
            {
                "file": "quotes.csv",
                "stock": "A",
                "start": self.calendar[19],
                "end": self.calendar[20],
                "column": "close",
            },
        )
        adapted = {
            r["atom"]: r["source_fact_ids"].split() for r in rows(self.out, "adapted_sources.csv")
        }
        self.assertEqual(set(adapted), set((self.out / "facts.txt").read_text().splitlines()))
        self.assertTrue(all(fid in raw for ids in adapted.values() for fid in ids))
        projected = [raw[fid] for fid in adapted["SectorReturn_GE_0p02(i1,w1)@[0,0]"]]
        self.assertEqual(
            {(r["predicate"], r["sector"]) for r in projected},
            {("SectorReturn", "Metal"), ("BelongsToSector", "Metal")},
        )

    def test_rule_files_and_no_observation(self):
        build(self.market, [self.calendar[21]], self.out)
        facts = rows(self.out, "numeric_facts.csv")
        self.assertFalse(any(f["entity"] == "A" for f in facts))
        self.assertEqual((self.out / "facts.txt").read_text(), "")
        levels = [
            (self.out / p).read_text().splitlines()
            for p in ("basic.rules", "multihop.rules", "program.rules")
        ]
        self.assertEqual([len(lines) for lines in levels], [19, 32, 40])
        self.assertEqual(levels[1][:19], levels[0])
        self.assertEqual(levels[2][:32], levels[1])
        self.assertEqual(len({line.split("(", 1)[0] for line in levels[2]}), 38)
        with self.assertRaisesRegex(ValueError, "连续的市场交易日"):
            build(self.market, [self.calendar[19], self.calendar[21]], self.out)

    def test_decimal_thresholds_survive_serialisation(self):
        
        epsilon = Fraction(1, 10**70)
        for name, guards in TESTS.items():
            for _, compare, text in guards:
                threshold = Fraction(text)
                for offset in (-epsilon, Fraction(0), epsilon):
                    actual = threshold + offset
                    is_root = name == "WindowVolatility"
                    stored = actual * actual if is_root else actual
                    shown = number_text(name, stored, square_root=is_root)
                    self.assertEqual(
                        compare(Fraction(shown), threshold), compare(actual, threshold)
                    )
