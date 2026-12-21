
from __future__ import annotations

import csv
import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from itertools import groupby
from operator import ge, gt, le, lt
from pathlib import Path
from statistics import median, variance

from .guarded_numbers import GUARDS, MA_DOWN, MA_UP, decimal_value, guarded_text


RULES = Path(__file__).parent / "rules" / "layered"
NUMERIC_COLUMNS = (
    "fact_id",
    "predicate",
    "entity",
    "sector",
    "value",
    "time_start",
    "time_end",
    "window_id",
)
SOURCE_COLUMNS = ("fact_id", "source_type", "formula", "sources")
RAW_FIELDS = (
    ("open", "OpenPrice"),
    ("high", "HighPrice"),
    ("low", "LowPrice"),
    ("close", "ClosePrice"),
    ("volume", "Volume"),
)

TESTS = {
    "WindowReturn": (
        ("GT_0", gt, "0"),
        ("LT_0", lt, "0"),
        ("GE_0p03", ge, ".03"),
        ("LE_m0p05", le, "-.05"),
    ),
    "WindowVolatility": (("GE_0p03", ge, ".03"),),
    "MaxDrawdown": (("GE_0p10", ge, ".10"),),
    "VolumeRatio20": (("GE_1p0", ge, "1"),),
    "SectorReturn": (("GE_0p02", ge, ".02"), ("LE_m0p02", le, "-.02")),
    "RelativeReturn": (("GE_0p02", ge, ".02"), ("LE_m0p02", le, "-.02")),
}
STEP_INPUTS = {MA_UP, MA_DOWN, "VolumeRatio20_GE_1p0"}


def fraction(value):
    """Convert source decimals to exact rational values before comparisons."""
    return Fraction(str(value)) if isinstance(value, float) else Fraction(value)


def number_text(predicate, value, *, square_root=False):
    shown = format(decimal_value(value, square_root=square_root), ".12g")
    if predicate in GUARDS:
        return guarded_text(predicate, shown, value, square_root=square_root)
    return shown


def source(file, entity, start=None, end=None, **keys):
    result = {"file": file, **entity, **keys}
    if start is not None:
        result.update(start=start, end=end or start)
    return result


def change(current, previous):
    return (current - previous) / previous


class FactTable:
    def __init__(self, facts, provenance):
        self.facts = csv.writer(facts, lineterminator="\n")
        self.sources = csv.writer(provenance, lineterminator="\n")
        self.facts.writerow(NUMERIC_COLUMNS)
        self.sources.writerow(SOURCE_COLUMNS)
        self.count = 0

    def add(self, predicate, entity, sector, value, start, end, window, kind, formula, refs):
        self.count += 1
        fid = f"F{self.count:09d}"
        self.facts.writerow((fid, predicate, entity, sector, value, start, end, window))
        self.sources.writerow(
            (fid, kind, formula, json.dumps(refs, ensure_ascii=False, separators=(",", ":")))
        )


def sector_facts(table, market, dates):
    
    active_sectors = sorted({s for sectors in market.memberships.values() for s in sectors})
    returns = {}
    calendar_set = set(dates)
    for sector in active_sectors:
        prices = market.indices[sector]
        history = sorted(prices)
        first = max(1, bisect_left(history, dates[0]))
        last = bisect_right(history, dates[-1])
        window = (
            f"W{market.sector_id[sector]}_{dates[0].replace('-', '')}_{dates[-1].replace('-', '')}"
        )
        for pos in range(first, last):
            day, previous = history[pos], history[pos - 1]
            if day not in calendar_set:
                continue
            ret = change(fraction(prices[day]), fraction(prices[previous]))
            refs = [source("indices.csv", {"sector": sector}, previous, day, column="close")]
            table.add(
                "SectorReturn",
                sector,
                sector,
                number_text("SectorReturn", ret),
                day,
                day,
                window,
                "indicator",
                "index_close / previous_quoted_index_close - 1",
                refs,
            )
            returns[sector, day] = (previous, ret)
    return returns


def stock_facts(table, market, stock, dates, previous_market, sector_returns):
    quotes = market.quotes[stock]
    history = sorted(quotes)
    first = bisect_left(history, dates[0])
    last = bisect_right(history, dates[-1])
    if first == last:
        return
    start, end = history[first], history[last - 1]
    window = market.window_id(stock, dates)
    sectors = sorted(market.memberships.get(stock, ()))
    stock_key = {"stock": stock}

    def prices_source(left, right, column="close"):
        return source("quotes.csv", stock_key, left, right, column=column)

    def emit(predicate, value, left, right, formula, refs, sector="", kind="indicator"):
        table.add(predicate, stock, sector, value, left, right, window, kind, formula, refs)

    for sector in sectors:
        ref = source("memberships.csv", stock_key, sector=sector)
        emit(
            "BelongsToSector", sector, start, end, "declared_membership", [ref], sector, "metadata"
        )

    
    warm_start = max(0, first - 20)
    days = history[warm_start:last]
    closes = [fraction(quotes[d].close) for d in days]
    volumes = [fraction(quotes[d].volume) for d in days]
    offset = first - warm_start
    peak = closes[offset]
    drawdown = Fraction(0)
    adjacent_returns = []
    for pos in range(offset, len(days)):
        day = days[pos]
        for field, predicate in RAW_FIELDS:
            emit(
                predicate,
                str(getattr(quotes[day], field)),
                day,
                day,
                field,
                [prices_source(day, day, field)],
                kind="raw",
            )
        close = closes[pos]
        peak = max(peak, close)
        drawdown = max(drawdown, (peak - close) / peak)
        means = {}
        for period in (5, 20):
            if pos + 1 < period:
                continue
            left = pos + 1 - period
            mean = sum(closes[left : pos + 1]) / period
            means[period] = mean
        shown = {p: number_text(f"MA{p}", v) for p, v in means.items()}
        if 20 in means and means[5] != means[20] and Decimal(shown[5]) == Decimal(shown[20]):
            
            precision = 24
            while Decimal(shown[5]) == Decimal(shown[20]):
                shown = {p: str(decimal_value(v, precision=precision)) for p, v in means.items()}
                precision *= 2
        for period, value in shown.items():
            left = pos + 1 - period
            emit(
                f"MA{period}",
                value,
                day,
                day,
                f"mean(last_{period}_quoted_closes_including_today)",
                [prices_source(days[left], day)],
            )
        if 20 in means and means[5] != means[20]:
            above = means[5] > means[20]
            emit(
                MA_UP if above else MA_DOWN,
                "true",
                day,
                day,
                "MA5 > MA20" if above else "MA5 < MA20",
                [prices_source(days[pos - 19], day)],
            )
        if pos >= 20:
            baseline = median(volumes[pos - 20 : pos])
            if baseline:
                emit(
                    "VolumeRatio20",
                    number_text("VolumeRatio20", volumes[pos] / baseline),
                    day,
                    day,
                    "volume / median(previous_20_quoted_volumes)",
                    [prices_source(days[pos - 20], day, "volume")],
                )
        if not pos:
            continue
        previous = days[pos - 1]
        ret = change(close, closes[pos - 1])
        stock_ref = prices_source(previous, day)
        emit(
            "DailyReturn",
            number_text("DailyReturn", ret),
            day,
            day,
            "close / previous_quoted_close - 1",
            [stock_ref],
        )
        if previous != previous_market.get(day):
            continue
        adjacent_returns.append(ret)
        for sector in sectors:
            index = sector_returns.get((sector, day))
            if index is None or index[0] != previous:
                continue
            refs = [
                stock_ref,
                source("indices.csv", {"sector": sector}, previous, day, column="close"),
                source("memberships.csv", stock_key, sector=sector),
            ]
            emit(
                "RelativeReturn",
                number_text("RelativeReturn", ret - index[1]),
                day,
                day,
                "stock_return - sector_return on the same adjacent market dates",
                refs,
                sector,
            )

    emit(
        "WindowReturn",
        number_text("WindowReturn", change(closes[-1], closes[offset])),
        start,
        end,
        "last_close / first_close - 1",
        [prices_source(start, start), prices_source(end, end)],
    )
    emit(
        "MaxDrawdown",
        number_text("MaxDrawdown", drawdown),
        start,
        end,
        "max((running_peak - close) / running_peak)",
        [prices_source(start, end)],
    )
    
    sample_variance = variance(adjacent_returns) if len(adjacent_returns) >= 2 else Fraction(0)
    prior = previous_market.get(start, start)
    emit(
        "WindowVolatility",
        number_text("WindowVolatility", sample_variance, square_root=True),
        start,
        end,
        "sample_stdev(adjacent_market_returns ending in window); fewer than two: 0",
        [prices_source(prior, end), source("indices.csv", {}, prior, end, column="date")],
    )


def program_files(out):
    clauses = []
    for layer in ("basic", "multihop", "deep"):
        text = (RULES / f"{layer}.datalogmtl").read_text(encoding="utf-8")
        clauses.extend(
            line for line in text.splitlines() if line.strip() and not line.startswith("%")
        )
        name = "program.rules" if layer == "deep" else f"{layer}.rules"
        (out / name).write_text("\n".join(clauses) + "\n", encoding="utf-8")


def adapt(market, dates, out, *, origin=0):
    steps = {day: i for i, day in enumerate(dates, origin)}
    atoms = {}
    daily_states = defaultdict(dict)
    memberships = defaultdict(list)
    events = defaultdict(list)

    def record(predicate, args, left, right, ids):
        key = f"{predicate}({','.join(args)})"
        atoms[f"{key}@[{left},{right}]"] = ids
        if predicate in STEP_INPUTS:
            daily_states[key][left] = ids[0]

    with (out / "numeric_facts.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            name, entity, sector, window = (
                row[k] for k in ("predicate", "entity", "sector", "window_id")
            )
            fid = row["fact_id"]
            left, right = steps[row["time_start"]], steps[row["time_end"]]
            if name == "BelongsToSector":
                sector_id = market.sector_id[sector]
                memberships[sector].append((window, left, right, fid))
                record(name, (market.stock_id[entity], sector_id, window), left, right, [fid])
            elif name in (MA_UP, MA_DOWN):
                record(name, (market.stock_id[entity], window), left, right, [fid])
            elif name in TESTS:
                value = Decimal(row["value"])
                for suffix, compare, limit in TESTS[name]:
                    if not compare(value, Decimal(limit)):
                        continue
                    guard = f"{name}_{suffix}"
                    if name == "SectorReturn":
                        events[sector].append((guard, left, fid))
                    else:
                        args = (market.stock_id[entity], window)
                        if name == "RelativeReturn":
                            args = (market.stock_id[entity], market.sector_id[sector], window)
                        record(guard, args, left, right, [fid])
    for sector, bounds in memberships.items():
        for window, left, right, member_id in bounds:
            for guard, day, event_id in events[sector]:
                if left <= day <= right:
                    record(
                        guard, (market.sector_id[sector], window), day, day, [member_id, event_id]
                    )

    
    for key, values in daily_states.items():
        predicate, args = key.split("(", 1)
        for _, group in groupby(enumerate(sorted(values)), key=lambda item: item[1] - item[0]):
            run = [day for _, day in group]
            atoms[f"{predicate}Step({args}@[{run[0]},{run[-1] + 1})"] = [values[d] for d in run]

    with (
        (out / "facts.txt").open("w", encoding="utf-8") as facts,
        (out / "adapted_sources.csv").open("w", encoding="utf-8", newline="") as sources,
    ):
        writer = csv.writer(sources, lineterminator="\n")
        writer.writerow(("atom", "source_fact_ids"))
        for atom in sorted(atoms):
            facts.write(atom + "\n")
            writer.writerow((atom, " ".join(atoms[atom])))
    return len(atoms)


def build(market, dates, out, *, origin=0):
    """Construct the 40 layered-rule inputs for a consecutive market-date window."""
    if not dates:
        raise ValueError("分层规则至少需要一个市场交易日")
    first = bisect_left(market.calendar, dates[0])
    if list(dates) != list(market.calendar[first : first + len(dates)]):
        raise ValueError("分层规则的窗口必须是连续的市场交易日序列")
    previous_market = dict(zip(market.calendar[1:], market.calendar))
    with (
        (out / "numeric_facts.csv").open("w", encoding="utf-8", newline="") as facts,
        (out / "provenance.csv").open("w", encoding="utf-8", newline="") as provenance,
    ):
        table = FactTable(facts, provenance)
        sector_returns = sector_facts(table, market, dates)
        for stock in sorted(market.quotes):
            stock_facts(table, market, stock, dates, previous_market, sector_returns)
    program_files(out)
    return {
        "numeric_facts": table.count,
        "adapted_facts": adapt(market, dates, out, origin=origin),
        "rules": 40,
    }
