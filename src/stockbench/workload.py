
import csv
import json

FIELDS = ("query_id", "predicate", "arguments", "start", "end")


def build_queries(group, market, dates, folder, heads):
    n = len(dates)
    
    steps = sorted({0, n // 4, n // 2, 3 * n // 4, n - 1})
    spans = [(i, i) for i in steps] + [(i, i + 1) for i in steps if i + 1 < n]
    rows = set()
    if group in ("layered", "cross"):
        for stock, stock_id in market.stock_id.items():
            window = market.window_id(stock, dates)
            for pred, variables in heads.items():
                if "S" in variables:
                    bindings = [(market.sector_id[s],) for s in market.memberships[stock]]
                else:
                    bindings = [()]
                for sector in bindings:
                    lookup = {"X": stock_id, "W": window}
                    if sector:
                        lookup["S"] = sector[0]
                    arguments = tuple(lookup[var] for var in variables)
                    rows.update((pred, arguments, lo, hi) for lo, hi in spans)
    elif group == "drawdown":
        from .recursive import price_term, step_key

        for stock, stock_id in market.stock_id.items():
            peak = previous = None
            window = market.window_id(stock, dates)
            for i, day in enumerate(dates):
                quote = market.quotes[stock].get(day)
                close = quote.close if quote else previous
                if i in steps and close is not None:
                    prior = peak if peak is not None else close
                    key = step_key(stock_id, window, i + 1)
                    p, q = price_term(prior), price_term(close)
                    for pred in ("AtClosingPeak", "InDrawdown"):
                        for ref in {p, q}:
                            rows.add((pred, (stock_id, ref, window, key), i, i))
                    rows.add(("DrawdownRecovery", (stock_id, p, q, window, key), i, i))
                if quote:
                    previous = quote.close
                    peak = quote.close if peak is None else max(peak, quote.close)
    elif group == "tree":
        
        with (folder / "facts.txt").open() as stream:
            anchors = sorted(line.strip() for line in stream if line.startswith("QueryAnchor("))
        with (folder / "tree.csv").open(newline="") as stream:
            edges = [
                (market.stock_id[e["left"]], market.stock_id[e["right"]])
                for e in csv.DictReader(stream)
            ]
        neighbors = {identifier: set() for identifier in market.stock_id.values()}
        for a, b in edges:
            neighbors[a].add(b)
            neighbors[b].add(a)
        for fact in anchors[:: max(1, (len(anchors) + 15) // 16)]:
            atom, span = fact.split("@")
            event, stock_id, scope = atom.removeprefix("QueryAnchor(").removesuffix(")").split(",")
            day = int(span.strip("[]()").split(",")[0])
            direct = neighbors[stock_id]
            two_away = set().union(*(neighbors[s] for s in direct)) - direct - {stock_id}
            targets = {stock_id} | direct
            if two_away:
                
                targets.add(min(two_away))
            for dest in targets:
                for i in (day, day + 1, day + 2, day + 5, day + 10):
                    if i < n:
                        rows.add(("ReachableStockDrop", (event, dest, scope), i, i))
    else:
        raise ValueError(f"未知规则组 {group}")
    with (folder / "queries.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(FIELDS)
        for index, (pred, args, lo, hi) in enumerate(sorted(rows), 1):
            writer.writerow(
                (f"Q{index:06d}", pred, json.dumps(args, separators=(",", ":")), lo, hi)
            )
    return len(rows)


def write_answers(folder, closure, coverage=None):
    positives = unassessable = 0
    fields = (*FIELDS, "answer", "coverage") if coverage is not None else (*FIELDS, "answer")
    with (
        (folder / "queries.csv").open(newline="") as src,
        (folder / "answers.csv").open("w", newline="") as dest,
    ):
        writer = csv.DictWriter(dest, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in csv.DictReader(src):
            lo, hi = int(row["start"]), int(row["end"])
            spans = closure.get((row["predicate"], tuple(json.loads(row["arguments"]))), ())
            
            entailed = any(
                (a < lo or (a == lo and left_closed)) and (b > hi or (b == hi and right_closed))
                for a, b, left_closed, right_closed in spans
            )
            if coverage is not None:
                key = (json.loads(row["arguments"])[0], lo)
                row["coverage"] = coverage[key]
                unassessable += int(row["coverage"] == "unassessable")
            writer.writerow({**row, "answer": str(entailed).lower()})
            positives += int(entailed)
    return positives, unassessable
