
"""Check the released example without importing stockbench or the reasoner."""

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from itertools import combinations, pairwise
from pathlib import Path

from . import instance_integrity as integrity
from .layered_reference import RawMarket, check_layered, input_rows
from .recursive_questions import check_questions


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def require(test, message):
    if not test:
        raise ValueError(message)


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def point_days(window):
    return [row["date"] for row in rows(window / "calendar.csv")]


def token(price):
    digits = format(price, "f")
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
    digits = digits.replace(".", "d")
    return "v" + digits


def market_reference(input_path):
    quotes = defaultdict(dict)
    for row in input_rows(input_path / "quotes.csv"):
        quotes[row["stock"]][row["date"]] = Decimal(row["close"])
    market_days = sorted({row["date"] for row in input_rows(input_path / "indices.csv")})
    suspension_file = input_path / "suspensions.csv"
    suspended = (
        {(row["stock"], row["date"]) for row in input_rows(suspension_file)}
        if suspension_file.exists()
        else set()
    )
    states = {}
    for stock, series in quotes.items():
        history = sorted(series)
        for index, day in enumerate(history[19:], 19):
            
            twenty = [Fraction(series[d]) for d in history[index - 19 : index + 1]]
            diff = 4 * sum(twenty[-5:]) - sum(twenty)
            states[stock, day] = (diff > 0) - (diff < 0)
    return quotes, market_days, suspended, states


def tree_reference(quotes, market_days, start):
    pairs = [
        (a, b)
        for a, b in pairwise(market_days)
        if b < start and all(a in q and b in q for q in quotes.values())
    ][-60:]
    require(len(pairs) == 60, "fixture has insufficient calibration history")
    vectors = {}
    for stock, prices in quotes.items():
        logs = [math.log(float(Fraction(prices[b]) / Fraction(prices[a]))) for a, b in pairs]
        avg = sum(logs) / len(logs)
        norm = math.sqrt(sum((v - avg) ** 2 for v in logs))
        vectors[stock] = [(v - avg) / norm for v in logs]
    weights = {
        (a, b): sum(x * y for x, y in zip(vectors[a], vectors[b]))
        for a, b in combinations(sorted(quotes), 2)
    }
    
    reached = {min(quotes)}
    edges = set()
    while len(reached) != len(quotes):
        candidates = (pair for pair in weights if (pair[0] in reached) != (pair[1] in reached))
        chosen = min(candidates, key=lambda pair: (-weights[pair], pair))
        reached.update(chosen)
        edges.add(chosen)
    return edges, weights


def add_stock_states(stock, prices, dates, sid, window_id, states, suspended, expected):
    prior = None
    golden_dates = set()
    peak = last = None
    known = True
    for t, day in enumerate(dates):
        above = states.get((stock, day))
        if prior == -1 and above == 1:
            golden_dates.add(t)
            expected["GoldenCross"].add(((sid, window_id), t))
        if prior == 1 and above == -1:
            expected["DeathCross"].add(((sid, window_id), t))
        
        if above != 1:
            golden_dates.clear()
        if golden_dates:
            expected["CrossEpisode"].add(((sid, window_id), t))
        prior = above
        k = "k" + sid + "_" + window_id + "_" + str(t + 1)
        if day not in prices and (stock, day) not in suspended:
            known = False
        if not known:
            continue
        if day in prices:
            value = prices[day]
            if last is not None and last < peak <= value:
                args = (sid, token(peak), token(value), window_id, k)
                expected["DrawdownRecovery"].add((args, t))
            peak = value if peak is None else max(peak, value)
            last = value
        if last is not None:
            state = "AtClosingPeak" if last == peak else "InDrawdown"
            expected[state].add(((sid, token(peak), window_id, k), t))


def add_reachability(quotes, market_days, dates, ids, scope, edges, expected):
    neighbors = defaultdict(set)
    for a, b in edges:
        neighbors[a].add(b)
        neighbors[b].add(a)
    previous = {b: a for a, b in pairwise(market_days)}
    drops = []
    for date in dates:
        drops.append(
            {
                stock
                for stock, prices in quotes.items()
                if date in prices
                and previous.get(date) in prices
                and Fraction(prices[date]) <= Fraction(98, 100) * Fraction(prices[previous[date]])
            }
        )
    for start, stocks in enumerate(drops):
        for stock in stocks:
            anchor = "e" + ids[stock] + "D" + dates[start].replace("-", "")
            
            frontier = [(stock, start)]
            visited = set(frontier)
            while frontier:
                here, t = frontier.pop()
                expected["ReachableStockDrop"].add(((anchor, ids[here], scope), t))
                for u in range(t + 1, min(t + 6, len(dates))):
                    for there in neighbors[here] & drops[u]:
                        event = (there, u)
                        if event not in visited:
                            visited.add(event)
                            frontier.append(event)


def check_group(path, predicates, expected):
    actual = defaultdict(set)
    for row in rows(path / "closure.csv"):
        pred = row["predicate"]
        if pred in predicates:
            require(
                row["start"] == row["end"]
                and all(row[k].lower() == "true" for k in ("left_closed", "right_closed")),
                f"{path.name}: non-point result for {pred}: {row}",
            )
            actual[pred].add((tuple(json.loads(row["arguments"])), int(row["start"])))
    for pred in predicates:
        missing, extra = expected[pred] - actual[pred], actual[pred] - expected[pred]
        require(
            not missing and not extra,
            f"{path.name}/{pred}: missing {list(missing)[:3]}, extra {list(extra)[:3]}",
        )
    tested = 0
    for row in rows(path / "answers.csv"):
        if row["predicate"] in predicates:
            key = (tuple(json.loads(row["arguments"])), int(row["start"]))
            
            truth = (row["start"] == row["end"]) and key in expected[row["predicate"]]
            require(
                (row["answer"].lower() == "true") == truth,
                f"wrong query {row['query_id']} in {path.name}",
            )
            tested += 1
    counts = {"derived_points": {p: len(actual[p]) for p in predicates}, "queries_compared": tested}
    return counts, actual


def frozen_cases(expected, observed, cases, dates, ids, scope):
    details = []
    for n, row in enumerate(cases, 1):
        sid = ids[row["stock"]]
        w = "W" + sid + "_" + dates[0].replace("-", "") + "_" + dates[-1].replace("-", "")
        step = dates.index(row["date"])
        args = (sid, w)
        if row["group"] == "drawdown":
            k = "k" + sid + "_" + w + "_" + str(step + 1)
            args = (sid, token(Decimal(row["peak"])), token(Decimal(row["close"])), w, k)
        elif row["group"] == "tree":
            anchor = "e" + sid + "D" + row["anchor_date"].replace("-", "")
            args = (anchor, sid, scope)
        truth = row["expected"] == "true"
        from_prices = (args, step) in expected[row["predicate"]]
        
        from_engine = (args, step) in observed[row["group"]][row["predicate"]]
        require(from_prices == truth == from_engine, f"frozen case {n} disagrees: {row}")
        details.append(
            {
                "case": n,
                "group": row["group"],
                "predicate": row["predicate"],
                "stock": row["stock"],
                "date": row["date"],
                "peak": row["peak"] or None,
                "close": row["close"] or None,
                "anchor_date": row["anchor_date"] or None,
                "engine_arguments": args,
                "step": step,
                "expected": truth,
                "from_closure": from_engine,
                "from_independent_prices": from_prices,
                "basis": row["basis"],
            }
        )
    return details


def verify_freeze(input_path):
    freeze = json.loads((input_path.parent / "freeze.json").read_text(encoding="utf-8"))
    for name, digest in freeze["sha256"].items():
        source = (
            input_path / Path(name).name if name.startswith("input/") else input_path.parent / name
        )
        require(file_sha(source) == digest, f"frozen file differs: {name}")
    return freeze


def check(input_path, output, *, frozen_example=True):
    freeze = verify_freeze(input_path) if frozen_example else None
    raw = RawMarket(input_path)
    manifest = integrity.check_manifest(input_path, output, raw)
    quotes, market_days, suspended, states = market_reference(input_path)
    ids = {r["raw"]: r["id"] for r in rows(output / "identifiers.csv") if r["kind"] == "stock"}
    require(set(ids) == set(quotes) and (not freeze or len(ids) == 32), "stock coverage")
    groups = {
        "layered": ("GoldenCross", "DeathCross"),
        "cross": ("CrossEpisode", "GoldenCross"),
        "drawdown": ("AtClosingPeak", "InDrawdown", "DrawdownRecovery"),
        "tree": ("ReachableStockDrop",),
    }
    argv = manifest["arguments"]

    def arg(flag):
        return argv[argv.index(flag) + 1]

    asked_days = [d for d in market_days if arg("--start") <= d <= arg("--end")]
    edges = None
    if any("tree" in m["groups"] for m in manifest["windows"]):
        edges, weights = tree_reference(quotes, market_days, asked_days[0])
    artifacts = {}
    by_name = {f"{m['window']:04d}": m for m in manifest["windows"]}
    require({p.name for p in (output / "windows").iterdir()} == by_name.keys(), "window inventory")
    plan = []
    if "--window-size" not in argv:
        plan.append((None, asked_days))
    else:
        width = int(arg("--window-size"))
        stride = int(arg("--stride")) if "--stride" in argv else 1
        by_stock = manifest["window_unit"] == "quotes"
        for asset in sorted(quotes) if by_stock else [None]:
            positions = [i for i, d in enumerate(asked_days) if asset is None or d in quotes[asset]]
            for p in range(0, len(positions) - width + 1, stride):
                plan.append((asset, asked_days[positions[p] : positions[p + width - 1] + 1]))
    require(len(plan) == len(by_name), "requested window count")
    checks = {}
    case_details = []
    total_queries = 0
    selected_groups = set(groups)
    if "--groups" in argv:
        chosen = argv[argv.index("--groups") + 1 :]
        selected_groups = set()
        for item in chosen:
            if item.startswith("--"):
                break
            selected_groups.add(item)
    for window in sorted((output / "windows").iterdir()):
        dates = point_days(window)
        meta = by_name[window.name]
        require(set(meta["groups"]) == selected_groups, "requested groups and output differ")
        asset, wanted_dates = plan[meta["window"] - 1]
        require(
            dates == wanted_dates
            and asset == meta["stock"]
            and [int(r["step"]) for r in rows(window / "calendar.csv")] == list(range(len(dates))),
            "market calendar/window",
        )
        stocks = sorted(quotes) if asset is None else [asset]
        scope = None
        if "tree" in meta["groups"]:
            observed_edges = {
                tuple(sorted((r["left"], r["right"]))) for r in rows(window / "tree/tree.csv")
            }
            require(observed_edges == edges, f"{window.name}: independent spanning tree differs")
            tree = json.loads((window / "tree/tree.json").read_text(encoding="utf-8"))
            scope = tree["scope"]
            pairs = [
                (a, b)
                for a, b in pairwise(market_days)
                if b < asked_days[0] and all(a in q and b in q for q in quotes.values())
            ][-60:]
            cal = integrity.unique(
                rows(window / "tree/calibration.csv"),
                lambda r: (r["stock"], r["previous"], r["date"]),
                "calibration",
            )
            require(
                set(cal) == {(s, a, b) for s in stocks for a, b in pairs},
                "tree calibration selection",
            )
            for (s, a, b), r in cal.items():
                require(
                    Decimal(r["previous_close"]) == quotes[s][a]
                    and Decimal(r["close"]) == quotes[s][b],
                    "tree calibration quote",
                )
            pair_table = integrity.unique(
                rows(window / "tree/correlations.csv"),
                lambda r: (r["left"], r["right"]),
                "tree weights",
            )
            require(
                pair_table.keys() == weights.keys()
                and all(
                    math.isclose(
                        float(pair_table[p]["correlation"]), v, rel_tol=1e-12, abs_tol=1e-12
                    )
                    for p, v in weights.items()
                ),
                "raw pairwise correlations",
            )
            require(
                all(
                    math.isclose(
                        float(row["log_return"]),
                        math.log(float(Fraction(quotes[s][b]) / Fraction(quotes[s][a]))),
                        rel_tol=1e-12,
                        abs_tol=1e-12,
                    )
                    for (s, a, b), row in cal.items()
                ),
                "raw calibration returns",
            )
            require(
                tree["evaluation_start"] == asked_days[0]
                and tree["calibration_last"] == pairs[-1][1],
                "tree cutoff",
            )
        expected = defaultdict(set)
        for stock in stocks:
            prices, sid = quotes[stock], ids[stock]
            w = "W" + sid + "_" + dates[0].replace("-", "") + "_" + dates[-1].replace("-", "")
            add_stock_states(stock, prices, dates, sid, w, states, suspended, expected)
        if scope is not None:
            add_reachability(quotes, market_days, dates, ids, scope, edges, expected)
        observed = {}
        checks[window.name] = {}
        artifacts[window.name] = {}
        for group, stats in meta["groups"].items():
            folder = window / group
            cov = integrity.coverage(raw, stocks, dates, folder) if group == "drawdown" else None
            artifacts[window.name][group] = {
                **integrity.check_workload(folder, stats, dates, cov),
                **integrity.check_provenance(raw, dates, folder),
            }
            checks[window.name][group], observed[group] = check_group(
                folder, groups[group], expected
            )
            if group == "layered":
                checks[window.name][group] = check_layered(raw, stocks, dates, folder)
            else:
                check_questions(raw, stocks, dates, group, folder, edges, scope)
        total_queries += sum(g["queries_compared"] for g in checks[window.name].values())
        if freeze and [dates[0], dates[-1]] == freeze["assessment"]:
            case_details.extend(
                frozen_cases(
                    expected, observed, rows(input_path.parent / "expected.csv"), dates, ids, scope
                )
            )
    if freeze:
        require(
            len(case_details) == freeze["case_count"],
            "run full window to check the frozen expectations",
        )
    require(
        total_queries == sum(g["queries"] for a in artifacts.values() for g in a.values()),
        "unverified queries",
    )
    return {
        "status": "passed",
        "queries_compared": total_queries,
        "artifacts": artifacts,
        "freeze_sha256": file_sha(input_path.parent / "freeze.json") if freeze else None,
        "hand_cases": len(case_details),
        "case_details": case_details,
        "independent_tree_edges": len(edges) if edges is not None else None,
        "windows": checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--custom", action="store_true", help="核对自备输入；冻结手算题仅适用随附示例"
    )
    args = parser.parse_args()
    print(json.dumps(check(args.input, args.output, frozen_example=not args.custom), indent=2))


if __name__ == "__main__":
    main()
