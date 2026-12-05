
import csv
from datetime import date, timedelta
from decimal import Decimal
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stockbench.backend import materialise, rules_in
from stockbench.market import Market, Quote
from stockbench.recursive import (
    _comparison_runs,
    anchor,
    build_cross,
    build_drawdown,
    build_tree,
    fit_tree,
    step_key,
)


def market_of(prices, suspended=()):
    days = [
        (date(2010, 1, 1) + timedelta(days=i)).isoformat()
        for i in range(len(next(iter(prices.values()))))
    ]
    quotes = {}
    for stock, series in prices.items():
        quotes[stock] = {}
        for day, price in zip(days, series, strict=True):
            if price is not None:
                p = Decimal(str(price))
                quotes[stock][day] = Quote(p, p, p, p, Decimal(1))
    ids = {stock: "S" + stock.encode().hex() for stock in prices}
    return Market(
        quotes,
        {},
        {stock: () for stock in prices},
        {(s, days[i]) for s, i in suspended},
        days,
        ids,
        {},
    )


def point(closure, predicate, arguments, step):
    return (step, step, True, True) in closure.get((predicate, arguments), ())


class RecursiveInputs(unittest.TestCase):
    def test_price_comparison_intervals(self):
        prices = [3, 5, 1, None, 1, 1, 4, None, None, 5, 5]
        actual = set()
        for price, ge, start, end in _comparison_runs(prices):
            for day in range(start, end + 1):
                item = day, price, ge
                self.assertNotIn(item, actual)
                actual.add(item)
            self.assertTrue(
                start == 0 or prices[start - 1] is None or (prices[start - 1] >= price) != ge
            )
            self.assertTrue(
                end + 1 == len(prices)
                or prices[end + 1] is None
                or (prices[end + 1] >= price) != ge
            )
        expected = {
            (day, p, close >= p)
            for day, close in enumerate(prices)
            if close is not None
            for p in set(prices) - {None}
        }
        self.assertEqual(actual, expected)

    def test_common_adjacent_pairs_and_variance(self):
        varied = [100 + i % 3 for i in range(70)]
        missing = varied[:]
        missing[10] = None
        market = market_of({"A": varied, "B": missing})
        dates = market.calendar
        fit = fit_tree(market, dates[65])
        self.assertEqual(len(fit.pairs), 60)
        self.assertEqual(fit.pairs[-1], (dates[63], dates[64]))
        self.assertTrue(all(dates[10] not in pair for pair in fit.pairs))
        self.assertNotIn((dates[9], dates[11]), fit.pairs)
        with self.assertRaisesRegex(ValueError, "60 对"):
            fit_tree(market, dates[60])
        flat = market_of({"A": varied, "C": [100] * 70})
        with self.assertRaisesRegex(ValueError, "C .*相关系数"):
            fit_tree(flat, dates[65])

    @unittest.skipUnless(find_spec("meteor_reasoner"), "需要安装固定版本的 MeTeoR")
    def test_golden_cross_requires_adjacent_window_steps(self):
        prices = [100] * 15 + [90] * 5 + [150, 150, None, 150]
        market = market_of({"A": prices})
        x = market.stock_id["A"]
        with TemporaryDirectory() as temp:
            for first, expected in [(19, {1, 2}), (20, set())]:
                out = Path(temp) / str(first)
                out.mkdir()
                dates = market.calendar[first:]
                w = market.window_id("A", dates)
                build_cross(market, dates, out)
                results = materialise(out, rules_in(out), len(dates))
                observed = {
                    i for i in range(len(dates)) if point(results, "CrossEpisode", (x, w), i)
                }
                self.assertEqual(observed, expected)

    @unittest.skipUnless(find_spec("meteor_reasoner"), "需要安装固定版本的 MeTeoR")
    def test_missing_quote_recovery(self):
        quotes = [None, 100, 95, None, 102, 101, 102]
        market = market_of({k: quotes for k in ("A", "B", "C")}, [("A", 0), ("A", 3), ("C", 0)])
        dates = market.calendar
        with TemporaryDirectory() as temp:
            out = Path(temp)
            build_drawdown(market, dates, out)
            result = materialise(out, rules_in(out), len(dates))
            with (out / "coverage.csv").open() as stream:
                status = {(r["stock"], r["date"]): r["coverage"] for r in csv.DictReader(stream)}
            for stock in market.quotes:
                x, w = market.stock_id[stock], market.window_id(stock, dates)
                actual = {
                    (args[1], args[2], day)
                    for (pred, args), spans in result.items()
                    if pred == "DrawdownRecovery" and args[0] == x
                    for day, end, lo, hi in spans
                }
                expected = {("v100", "v102", 4), ("v102", "v102", 6)} if stock == "A" else set()
                self.assertEqual(actual, expected)
                for p, q, day in expected:
                    self.assertTrue(
                        point(
                            result, "DrawdownRecovery", (x, p, q, w, step_key(x, w, day + 1)), day
                        )
                    )
            self.assertEqual(status["A", dates[-1]], "assessed")
            self.assertEqual(status["B", dates[0]], "unassessable")
            self.assertEqual(status["C", dates[2]], "assessed")
            self.assertEqual(status["C", dates[3]], "unassessable")

    @unittest.skipUnless(find_spec("meteor_reasoner"), "需要安装固定版本的 MeTeoR")
    def test_stock_tree_zero_one_five_and_two_hops(self):
        history = [100 + i % 3 for i in range(63)] + [100]
        market = market_of(
            {
                "A": history + [98, 98, 98, 98, 98, 98, "96.04"],
                "B": history + [100, 100, 100, 100, 100, 98, 98],
            }
        )
        dates = market.calendar[64:]
        fitted = fit_tree(market, dates[0])
        with TemporaryDirectory() as temp:
            out = Path(temp)
            meta = build_tree(market, dates, out, tree=fitted)
            result = materialise(out, rules_in(out), len(dates))
            h, x, y = meta["scope"], market.stock_id["A"], market.stock_id["B"]
            event = anchor(x, dates[0])
            self.assertTrue(point(result, "ReachableStockDrop", (event, x, h), 0))
            self.assertTrue(point(result, "ReachableStockDrop", (event, y, h), 5))
            self.assertTrue(point(result, "ReachableStockDrop", (event, x, h), 6))
            self.assertFalse(point(result, "ReachableStockDrop", (event, y, h), 4))
            sub = out / "later"
            sub.mkdir()
            moved = build_tree(market, dates[1:], sub, tree=fitted)
            self.assertEqual(moved["tree_sha256"], meta["tree_sha256"])
            self.assertNotEqual(moved["scope"], h)
            self.assertNotIn(event, (sub / "facts.txt").read_text())


if __name__ == "__main__":
    unittest.main()
