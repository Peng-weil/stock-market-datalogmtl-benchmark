
import csv
import json
from collections import defaultdict
from fractions import Fraction
from itertools import pairwise
from statistics import median


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def input_rows(path):
    for row in rows(path):
        yield {field: value.strip() for field, value in row.items()}


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def symbol(raw, kind):
    return kind + raw.encode().hex()



STOCK = """UpTrend DownTrend HighVolatility RiskState GoldenCross DeathCross MomentumLongSignal
AnyAboveAfterActiveVolume MAAboveLastFive AllAboveAfterActiveVolume MAAboveSinceVolume
ActiveVolumeUntilMAAbove PersistentUpTrend PersistentDownTrend StrongMomentum ElevatedRisk RecoveryCandidate
DeathCrossAfterGolden GoldenCrossAfterFiveBelow AllAboveAfterGoldenCross CompoundRiskState
GoldenCrossWithFiveBelowAndAbove DeathCrossAfterRecoveryCandidate""".split()
SECTOR = ["SectorRally", "SectorDrop"]
BOTH = """ConsistentUp ConsistentDown DivergentStock SectorSupportedTrend SectorDropBeforeDeathCross
CrossOnSustainedVolume MAHeldUntilSectorRally ResilientOnSectorDrop ConfirmedMomentum SustainedSectorMomentum
SectorContagionRisk DivergenceWarning ResilientDropWithMAHold""".split()
HEADS = set(STOCK + SECTOR + BOTH)


class RawMarket:
    def __init__(self, folder):
        self.quotes = defaultdict(dict)
        self.indices = defaultdict(dict)
        self.links = defaultdict(set)
        for row in input_rows(folder / "quotes.csv"):
            self.quotes[row["stock"]][row["date"]] = row
        for row in input_rows(folder / "indices.csv"):
            self.indices[row["sector"]][row["date"]] = Fraction(row["close"])
        for row in input_rows(folder / "memberships.csv"):
            self.links[row["stock"]].add(row["sector"])
        path = folder / "suspensions.csv"
        self.suspended = (
            {(r["stock"], r["date"]) for r in input_rows(path)} if path.exists() else set()
        )
        self.calendar = sorted({day for series in self.indices.values() for day in series})
        self.prior = {day: previous for previous, day in pairwise(self.calendar)}
        self.sector_returns = {}
        for sector, series in self.indices.items():
            for a, b in pairwise(sorted(series)):
                self.sector_returns[sector, b] = a, series[b] / series[a] - 1


def observations(raw, stock, dates):
    source = raw.quotes[stock]
    history = sorted(source)
    location = {day: i for i, day in enumerate(history)}
    close = {d: Fraction(r["close"]) for d, r in source.items()}
    volumes = [Fraction(source[d]["volume"]) for d in history]
    above, below, active, returns = set(), set(), set(), {}
    for t, day in enumerate(dates):
        if day not in source:
            continue
        i = location[day]
        if i >= 19:
            prices = [close[d] for d in history[i - 19 : i + 1]]
            diff = 4 * sum(prices[-5:]) - sum(prices)
            if diff > 0:
                above.add(t)
            if diff < 0:
                below.add(t)
        if i >= 20:
            base = median(volumes[i - 20 : i])
            if base > 0 and volumes[i] >= base:
                active.add(t)
        prev = raw.prior.get(day)
        if prev in close:
            returns[t] = close[day] / close[prev] - 1
    return close, above, below, active, returns


def shifted(points, *steps):
    return {t + k for t in points for k in steps}


def witness(t, events, directions, forward):
    
    for delta in range(1, 6):
        j = t + delta if forward else t - delta
        required = range(t, j) if forward else range(j, t + 1)
        if j in events and all(k in directions for k in required):
            return True
    return False


def expected_window(raw, stocks, dates):
    expected = defaultdict(set)
    bindings = set()

    def put(name, args, points):
        expected[name, args].update((t, t) for t in points)

    for stock in stocks:
        x = symbol(stock, "S")
        w = "W" + x + "_" + dates[0].replace("-", "") + "_" + dates[-1].replace("-", "")
        args = (x, w)
        bindings.update((p, args) for p in STOCK)
        for s in raw.links[stock]:
            sector = symbol(s, "I")
            bindings.update((p, (sector, w)) for p in SECTOR)
            bindings.update((p, (x, sector, w)) for p in BOTH)
        close, above, below, active, returns = observations(raw, stock, dates)
        valid = [t for t, d in enumerate(dates) if d in close]
        if not valid:
            continue
        first, last = valid[0], valid[-1]
        rr = close[dates[last]] / close[dates[first]] - 1
        n = len(returns)
        variance = (
            (sum(v * v for v in returns.values()) - sum(returns.values()) ** 2 / n) / (n - 1)
            if n >= 2
            else 0
        )
        peak = close[dates[first]]
        drawdown = Fraction(0)
        for t in valid:
            price = close[dates[t]]
            peak = max(peak, price)
            drawdown = max(drawdown, 1 - price / peak)
        high = variance >= Fraction(3, 100) ** 2
        risk = high and (drawdown >= Fraction(1, 10) or rr <= Fraction(-5, 100))
        for name, flag in (("HighVolatility", high), ("RiskState", risk)):
            if flag:
                expected[name, args].add((first, last))
        up, down = (above if rr > 0 else set()), (below if rr < 0 else set())
        gold, death = above & shifted(below, 1), below & shifted(above, 1)
        long = up & active if rr >= Fraction(3, 100) else set()
        persist_up, persist_down = up & shifted(up, 1), down & shifted(down, 1)
        strong = persist_up & long
        elevated = persist_down if risk else set()
        recovery = gold & shifted(elevated, 1)
        last_five = {t for t in above if all(k in above for k in range(t - 4, t))}
        next_five = {t for t in range(len(dates)) if all(k in above for k in range(t + 1, t + 6))}
        since = {t for t in above if witness(t, active, above, False)}
        five_before = {t for t in gold if all(k in below for k in range(t - 5, t))}
        stock_points = dict(
            UpTrend=up,
            DownTrend=down,
            GoldenCross=gold,
            DeathCross=death,
            MomentumLongSignal=long,
            AnyAboveAfterActiveVolume=active & shifted(above, -1, -2, -3, -4, -5),
            MAAboveLastFive=last_five,
            AllAboveAfterActiveVolume=active & next_five,
            MAAboveSinceVolume=since,
            ActiveVolumeUntilMAAbove={t for t in below if witness(t, above, active, True)},
            PersistentUpTrend=persist_up,
            PersistentDownTrend=persist_down,
            StrongMomentum=strong,
            ElevatedRisk=elevated,
            RecoveryCandidate=recovery,
            DeathCrossAfterGolden=death & shifted(gold, 1, 2, 3, 4, 5),
            GoldenCrossAfterFiveBelow=five_before,
            AllAboveAfterGoldenCross=gold & next_five,
            GoldenCrossWithFiveBelowAndAbove=five_before & next_five,
            DeathCrossAfterRecoveryCandidate=death & shifted(recovery, 1, 2, 3, 4, 5),
        )
        for name, points in stock_points.items():
            put(name, args, points)

        sectors = {}
        for s in raw.links[stock]:
            rally, drop, divergent = set(), set(), set()
            for t in range(first, last + 1):
                day = dates[t]
                if (s, day) not in raw.sector_returns:
                    continue
                prior, index_return = raw.sector_returns[s, day]
                limit = Fraction(2, 100)
                if index_return >= limit:
                    rally.add(t)
                if index_return <= -limit:
                    drop.add(t)
                if t in returns and raw.prior[day] == prior:
                    relative = returns[t] - index_return
                    if (t in rally and relative <= -limit) or (t in drop and relative >= limit):
                        divergent.add(t)
            sector = symbol(s, "I")
            put("SectorRally", (sector, w), rally)
            put("SectorDrop", (sector, w), drop)
            sectors[sector] = (rally, drop, divergent)
        
        compound = elevated & set().union(*(d for _, _, d in sectors.values()))
        put("CompoundRiskState", args, compound)
        for sector, (rally, drop, divergent) in sectors.items():
            cons_up, cons_down = (rally if rr > 0 else set()), (drop if rr < 0 else set())
            support = cons_up & persist_up
            confirmed = support & strong
            held = {t for t in drop & last_five if witness(t, rally, above, True)}
            resilient = drop & divergent & since
            contagion = compound & cons_down
            sector_points = dict(
                ConsistentUp=cons_up,
                ConsistentDown=cons_down,
                DivergentStock=divergent,
                SectorSupportedTrend=support,
                SectorDropBeforeDeathCross=drop & last_five & shifted(death, -1, -2, -3, -4, -5),
                CrossOnSustainedVolume={
                    t for t in gold & active if witness(t, rally, active, False)
                },
                MAHeldUntilSectorRally=held,
                ResilientOnSectorDrop=resilient,
                ConfirmedMomentum=confirmed,
                SustainedSectorMomentum=confirmed & shifted(confirmed, 1),
                SectorContagionRisk=contagion,
                DivergenceWarning=contagion & divergent,
                ResilientDropWithMAHold=resilient & held,
            )
            for name, points in sector_points.items():
                put(name, (x, sector, w), points)
    return expected, bindings


def key(row):
    return row["predicate"], tuple(json.loads(row["arguments"]))


def check_layered(raw, stocks, dates, folder):
    expected, bindings = expected_window(raw, stocks, dates)
    wanted = {(p, a, lo, hi) for (p, a), spans in expected.items() for lo, hi in spans}
    observed = set()
    for row in rows(folder / "closure.csv"):
        ensure(row["left_closed"] == row["right_closed"] == "true", "unexpected layered endpoint")
        item = (*key(row), int(row["start"]), int(row["end"]))
        ensure(item not in observed, f"duplicate derived interval {item}")
        observed.add(item)
    ensure(
        observed == wanted,
        f"layered: missing {sorted(wanted - observed)[:2]}, extra {sorted(observed - wanted)[:2]}",
    )
    n = len(dates)
    days = {0, n // 4, n // 2, 3 * n // 4, n - 1}
    spans = {(i, i) for i in days} | {(i, i + 1) for i in days if i + 1 < n}
    planned = {(p, a, lo, hi) for p, a in bindings for lo, hi in spans}
    supplied = {(*key(r), int(r["start"]), int(r["end"])) for r in rows(folder / "queries.csv")}
    ensure(
        supplied == planned, "layered: query selection differs from raw stocks/sectors and dates"
    )
    count = 0
    for row in rows(folder / "answers.csv"):
        lo, hi = int(row["start"]), int(row["end"])
        truth = any(a <= lo and hi <= b for a, b in expected[key(row)])
        ensure(row["answer"] == str(truth).lower(), f"raw layered query differs: {row['query_id']}")
        count += 1
    positive = sorted({p for p, _, _, _ in wanted})
    return dict(
        heads=len(HEADS),
        positive_heads=positive,
        heads_without_positive=sorted(HEADS - set(positive)),
        intervals=len(observed),
        queries_compared=count,
    )
