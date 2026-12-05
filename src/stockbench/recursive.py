
from __future__ import annotations

import csv
import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import combinations, groupby
from pathlib import Path
from statistics import correlation

RULES = Path(__file__).with_name("rules") / "recursive"
CALIBRATION_PAIRS = 60


def _program(out, name):
    
    source = (RULES / (name + ".datalogmtl")).read_text(encoding="utf-8")
    clauses = [
        line.strip().removesuffix(".").replace(" ", "")
        for line in source.splitlines()
        if line.strip() and not line.lstrip().startswith("%")
    ]
    (out / "program.rules").write_text("\n".join(clauses) + "\n", encoding="utf-8")


def _csv(stack, path, columns):
    stream = stack.enter_context(path.open("w", encoding="utf-8", newline=""))
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(columns)
    return writer


@contextmanager
def _fact_writer(out):
    with ExitStack() as stack:
        data = stack.enter_context((out / "facts.txt").open("w", encoding="utf-8", newline="\n"))
        sources = _csv(
            stack,
            out / "provenance.csv",
            ("fact", "source", "stock", "from_date", "to_date", "witness_date", "other_stock"),
        )

        def write(
            predicate,
            args,
            first,
            last,
            source,
            stock,
            from_date,
            to_date,
            witness="",
            other_stock="",
        ):
            fact = f"{predicate}({','.join(args)})@[{first},{last}]"
            data.write(fact + "\n")
            sources.writerow((fact, source, stock, from_date, to_date, witness, other_stock))

        yield write


def _check_dates(market, dates):
    if not dates:
        raise ValueError("递归任务的观察窗口没有市场交易日")
    start = bisect_left(market.calendar, dates[0])
    if list(market.calendar[start : start + len(dates)]) != list(dates):
        raise ValueError("观察窗口须为市场交易日历上的连续区间")
    return start


def build_cross(market, dates, out, *, origin=0):
    _check_dates(market, dates)
    _program(out, "cross")
    facts = 0
    with _fact_writer(out) as write:
        for stock, quotes in sorted(market.quotes.items()):
            stock_id, window_id = market.stock_id[stock], market.window_id(stock, dates)
            observed = sorted(quotes)
            
            first = max(0, bisect_left(observed, dates[0]) - 19)
            last = bisect_right(observed, dates[-1])
            history = observed[first:last]
            prefix = [Fraction(0)]
            for day in history:
                prefix.append(prefix[-1] + Fraction(str(quotes[day].close)))
            ends = {day: i for i, day in enumerate(history, 1)}
            for step, day in enumerate(dates, origin):
                end = ends.get(day, 0)
                if end < 20:
                    continue
                sum5, sum20 = prefix[end] - prefix[end - 5], prefix[end] - prefix[end - 20]
                diff = 4 * sum5 - sum20
                if diff:
                    predicate = "MA5AboveMA20" if diff > 0 else "MA5BelowMA20"
                    write(
                        predicate,
                        (stock_id, window_id),
                        step,
                        step,
                        "quotes.csv",
                        stock,
                        history[end - 20],
                        day,
                    )
                    facts += 1
    return {"direction_facts": facts}


def price_term(value):
    price = Decimal(str(value))
    digits = format(price, "f")
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    return "v" + digits.replace(".", "d").replace("-", "m")


def step_key(stock_id, window_id, step):
    return f"k{stock_id}_{window_id}_{step}"


def _comparison_runs(closes):
    """Maximal true/false comparison intervals, with gaps where there is no quote."""
    prices = sorted({p for p in closes if p is not None})
    for quoted, group in groupby(enumerate(closes), key=lambda item: item[1] is not None):
        if not quoted:
            continue
        step, close = next(group)
        
        starts = [step] * len(prices)
        split = bisect_right(prices, close)
        for step, close in group:
            new_split = bisect_right(prices, close)
            for i in range(min(split, new_split), max(split, new_split)):
                yield prices[i], i < split, starts[i], step - 1
                starts[i] = step
            split = new_split
        for i, price in enumerate(prices):
            yield price, i < split, starts[i], step


def build_drawdown(market, dates, out, *, origin=0):
    _check_dates(market, dates)
    _program(out, "drawdown")
    unavailable = 0
    with ExitStack() as stack:
        write = stack.enter_context(_fact_writer(out))
        coverage = _csv(stack, out / "coverage.csv", ("stock", "date", "coverage", "observation"))
        for stock, quotes in sorted(market.quotes.items()):
            x, w = market.stock_id[stock], market.window_id(stock, dates)
            observed = []
            witness = {}
            seed_allowed, known = True, True
            for step, date in enumerate(dates, origin):
                k, n = step_key(x, w, step), step_key(x, w, step + 1)
                quote = quotes.get(date)
                suspended = (stock, date) in market.suspensions
                if quote is not None and suspended:
                    raise ValueError(f"{stock} {date} 同时有收盘报价和全天停牌记录")
                close = None
                if quote is not None:
                    status = "quoted"
                    close = Decimal(str(quote.close))
                    witness.setdefault(close, date)
                    write(
                        "CloseAt",
                        (k, price_term(close), n),
                        step,
                        step,
                        "quotes.csv",
                        stock,
                        date,
                        date,
                    )
                    if seed_allowed:
                        write(
                            "FirstCloseInWindow",
                            (x, w, k),
                            step,
                            step,
                            "coverage.csv",
                            stock,
                            dates[0],
                            date,
                        )
                    seed_allowed = False
                elif suspended:
                    status = "suspended"
                    write("SuspendedStep", (k, n), step, step, "suspensions.csv", stock, date, date)
                else:
                    status = "unknown"
                    
                    seed_allowed, known = False, False
                observed.append(close)
                coverage.writerow((stock, date, "assessed" if known else "unassessable", status))
                unavailable += not known
            terms = {price: price_term(price) for price in witness}
            for p, ge, first, last in _comparison_runs(observed):
                write(
                    "CloseGE" if ge else "CloseLT",
                    (x, terms[p], w),
                    first + origin,
                    last + origin,
                    "quotes.csv",
                    stock,
                    dates[first],
                    dates[last],
                    witness[p],
                )
    return {"unassessable_stock_days": unavailable}


@dataclass(frozen=True)
class FittedTree:
    evaluation_start: str
    stocks: tuple
    pairs: tuple
    calibration: tuple
    weights: dict
    edges: tuple
    fingerprint: str


def _spanning_tree(stocks, weights):
    
    parent = {stock: stock for stock in stocks}

    def root(stock):
        while stock != parent[stock]:
            parent[stock] = parent[parent[stock]]
            stock = parent[stock]
        return stock

    edges = []
    for a, b in sorted(weights, key=lambda pair: (-weights[pair], pair)):
        left, right = root(a), root(b)
        if left != right:
            parent[right] = left
            edges.append((a, b))
            if len(edges) == len(stocks) - 1:
                break
    return tuple(sorted(edges))


def fit_tree(market, evaluation_start):
    stocks = tuple(sorted(market.quotes))
    if len(stocks) < 2:
        raise ValueError("股票关联树至少需要两只股票")
    cutoff = bisect_left(market.calendar, evaluation_start)
    
    pairs = []
    for i in range(cutoff - 1, 0, -1):
        a, b = market.calendar[i - 1], market.calendar[i]
        if all(a in quotes and b in quotes for quotes in market.quotes.values()):
            pairs.append((a, b))
            if len(pairs) == CALIBRATION_PAIRS:
                break
    if len(pairs) < CALIBRATION_PAIRS:
        raise ValueError(
            f"{evaluation_start} 前只有 {len(pairs)} 对所有股票均有收盘报价的"
            f"相邻市场交易日；固定股票关联树需要 {CALIBRATION_PAIRS} 对"
        )
    pairs.reverse()
    returns, evidence = {}, []
    for stock in stocks:
        quotes = market.quotes[stock]
        values = []
        for a, b in pairs:
            pa, pb = Decimal(str(quotes[a].close)), Decimal(str(quotes[b].close))
            growth = Fraction(pb) / Fraction(pa)
            try:
                value = math.log(float(growth))
            except (OverflowError, ValueError) as exc:
                raise ValueError(f"{stock} 从 {a} 到 {b} 的收益率无法按双精度计算") from exc
            values.append(value)
            evidence.append((stock, a, b, pa, pb, value))
        if min(values) == max(values):
            raise ValueError(f"{stock} 建树期日对数收益率无变化，无法计算皮尔逊相关系数")
        returns[stock] = values

    weights = {}
    for a, b in combinations(stocks, 2):
        weight = correlation(returns[a], returns[b])
        if not math.isfinite(weight):
            raise ValueError(f"{a} 与 {b} 的建树期相关系数无效")
        weights[a, b] = weight
    edges = _spanning_tree(stocks, weights)
    
    digest = hashlib.sha256()
    for stock, a, b, pa, pb, _ in evidence:
        record = [stock, a, b, price_term(pa), price_term(pb)]
        digest.update((json.dumps(record, ensure_ascii=False) + "\n").encode())
    digest.update(json.dumps(edges, ensure_ascii=False).encode())
    fingerprint = digest.hexdigest()
    return FittedTree(
        evaluation_start, stocks, tuple(pairs), tuple(evidence), weights, edges, fingerprint
    )


def anchor(stock_id, date):
    return "e" + stock_id + "D" + date.replace("-", "")


def build_tree(market, dates, out, *, tree=None, origin=0, scope_id=None):
    start = _check_dates(market, dates)
    tree = tree or fit_tree(market, dates[0])
    if tuple(sorted(market.quotes)) != tree.stocks or dates[0] < tree.evaluation_start:
        raise ValueError("拟合的股票关联树与当前股票集合或评估期不符")
    _program(out, "tree")
    scope = (
        scope_id
        or f"h{tree.fingerprint[:20]}_{dates[0].replace('-', '')}_{dates[-1].replace('-', '')}"
    )
    with ExitStack() as stack:
        write = stack.enter_context(_fact_writer(out))
        calibration = _csv(
            stack,
            out / "calibration.csv",
            ("stock", "previous", "date", "previous_close", "close", "log_return"),
        )
        calibration.writerows(tree.calibration)
        correlations = _csv(stack, out / "correlations.csv", ("left", "right", "correlation"))
        correlations.writerows((a, b, r) for (a, b), r in tree.weights.items())
        edges = _csv(stack, out / "tree.csv", ("left", "right", "correlation"))
        for a, b in tree.edges:
            edges.writerow((a, b, tree.weights[a, b]))
            for x, y in ((a, b), (b, a)):
                write(
                    "LinkedStock",
                    (market.stock_id[x], market.stock_id[y], scope),
                    origin,
                    origin + len(dates) - 1,
                    "tree.csv",
                    x,
                    tree.pairs[0][0],
                    tree.pairs[-1][1],
                    other_stock=y,
                )
        drops = missing = 0
        for step, day in enumerate(dates):
            prev = market.calendar[start + step - 1]
            for stock in tree.stocks:
                q = market.quotes[stock]
                if day not in q or prev not in q:
                    missing += 1
                    continue
                price, last = Fraction(str(q[day].close)), Fraction(str(q[prev].close))
                if price * 100 <= last * 98:
                    x = market.stock_id[stock]
                    write(
                        "StockDrop",
                        (x, scope),
                        step + origin,
                        step + origin,
                        "quotes.csv",
                        stock,
                        prev,
                        day,
                    )
                    write(
                        "QueryAnchor",
                        (anchor(x, day), x, scope),
                        step + origin,
                        step + origin,
                        "quotes.csv",
                        stock,
                        prev,
                        day,
                    )
                    drops += 1
    result = {
        "scope": scope,
        "evaluation_start": tree.evaluation_start,
        "calibration_first": tree.pairs[0][0],
        "calibration_last": tree.pairs[-1][1],
        "calibration_pairs": len(tree.pairs),
        "tree_sha256": tree.fingerprint,
        "edges": len(tree.edges),
        "drop_events": drops,
        "missing_pairs": missing,
    }
    (out / "tree.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
