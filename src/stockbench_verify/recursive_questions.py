
import json
from decimal import Decimal
from fractions import Fraction

from .layered_reference import ensure, rows, symbol


def price(value):
    number = format(Decimal(value), "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return "v" + number.replace(".", "d")


def check_questions(raw, stocks, dates, group, folder, edges, scope):
    n = len(dates)
    days = {0, n // 4, n // 2, 3 * n // 4, n - 1}
    wanted = set()
    if group == "tree":
        adjacent = {x: set() for x in stocks}
        for a, b in edges:
            adjacent[a].add(b)
            adjacent[b].add(a)
        starts = []
        for s in stocks:
            prices = raw.quotes[s]
            for t, d in enumerate(dates):
                prev = raw.prior.get(d)
                if (
                    d in prices
                    and prev in prices
                    and Fraction(prices[d]["close"]) * 100 <= Fraction(prices[prev]["close"]) * 98
                ):
                    anchor = "e" + symbol(s, "S") + "D" + d.replace("-", "")
                    starts.append((anchor, s, t))
        starts.sort()
        skip = max(1, (len(starts) + 15) // 16)
        for anchor, s, t in starts[::skip]:
            two = {other for near in adjacent[s] for other in adjacent[near]} - adjacent[s] - {s}
            targets = {symbol(other, "S") for other in adjacent[s] | {s}}
            if two:
                targets.add(min(symbol(other, "S") for other in two))
            for target in targets:
                for j in {t, t + 1, t + 2, t + 5, t + 10}:
                    if j < n:
                        wanted.add(("ReachableStockDrop", (anchor, target, scope), j, j))
    else:
        for s in stocks:
            sid = symbol(s, "S")
            w = "W" + sid + "_" + dates[0].replace("-", "") + "_" + dates[-1].replace("-", "")
            if group == "cross":
                for t in days:
                    for end in (t, t + 1):
                        if end < n:
                            wanted.update(
                                (p, (sid, w), t, end) for p in ("GoldenCross", "CrossEpisode")
                            )
                continue
            last = peak = None
            for t, d in enumerate(dates):
                prev_peak = peak
                if d in raw.quotes[s]:
                    current = raw.quotes[s][d]["close"]
                    last = current
                    if peak is None or Fraction(current) > Fraction(peak):
                        peak = current
                if last is None or t not in days:
                    continue
                a, b = price(prev_peak or last), price(last)
                k = "k" + sid + "_" + w + "_" + str(t + 1)
                wanted.add(("DrawdownRecovery", (sid, a, b, w, k), t, t))
                for ref in {a, b}:
                    wanted.update(
                        (p, (sid, ref, w, k), t, t) for p in ("AtClosingPeak", "InDrawdown")
                    )
    supplied = {
        (r["predicate"], tuple(json.loads(r["arguments"])), int(r["start"]), int(r["end"]))
        for r in rows(folder / "queries.csv")
    }
    ensure(
        wanted == supplied,
        f"{group}: input-based candidate bindings differ: missing {sorted(wanted - supplied)[:1]}, extra {sorted(supplied - wanted)[:1]}",
    )
    return len(wanted)
