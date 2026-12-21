
import argparse
import csv
import hashlib
import json
import random
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from .check_example import check, token
from .layered_reference import ensure, rows, symbol

SECTORS = ["同名,组", "S/045", "对象;3", "005", "IDX δ"]
STOCKS = ["00123", "同名,组"] + [f"Q/{n:03d}" for n in range(2, 64)]
FIELDS = {
    "quotes.csv": ("stock", "date", "open", "high", "low", "close", "volume"),
    "indices.csv": ("sector", "date", "close"),
    "memberships.csv": ("stock", "sector"),
    "suspensions.csv": ("stock", "date"),
}
PATH = (100, 95, 99, 100, 101, 98, 103, 102, 101, 102, 104, 105)


def calendar():
    current = date(2041, 1, 1)
    days = []
    while len(days) < 84:
        if current.weekday() in (0, 1, 3, 4) and current.day not in (4, 19):
            days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def write_market(dest, *, alias=False, reverse=False, later=False, subset=None):
    selected = STOCKS if subset is None else subset

    def name(value):
        return "外部/" + value if alias else value

    unit = 10 if alias else 1
    days = calendar()
    tab = {f: [] for f in FIELDS}
    for k, stock in enumerate(STOCKS):
        if stock not in selected:
            continue
        rng = random.Random(41_063 + k)
        cents = 9700 + 33 * k
        if k != 63:
            tab["memberships.csv"].append((name(stock), name(SECTORS[k % 5])))
        if k == 0:
            tab["memberships.csv"].append((name(stock), name(SECTORS[3])))
        for i, d in enumerate(days):
            cents = max(2000, cents + rng.randrange(-430, 431))
            p = Decimal(cents) / 100
            if i >= 72 and k == 0:
                p = Decimal(PATH[i - 72])
            if later and k == 8 and i == 77:
                p *= 3
            if (k, i) in {(2, 72), (1, 74), (3, 74)}:
                if k != 3:
                    tab["suspensions.csv"].append((name(stock), d))
                continue
            p *= unit
            tab["quotes.csv"].append((name(stock), d, p, p, p, p, 100 + 17 * ((i + 5 * k) % 19)))
    for j, s in enumerate(SECTORS):
        cents = 10000 + 60 * j
        rng = random.Random(87_001 + j)
        for i, d in enumerate(days):
            if j == 3 and i == 76:
                continue
            cents += rng.randrange(-385, 386)
            tab["indices.csv"].append((name(s), d, Decimal(cents) * unit / 100))
    dest.mkdir()
    for filename, header in FIELDS.items():
        with (dest / filename).open("w", newline="", encoding="utf-8") as stream:
            table = csv.writer(stream, lineterminator="\n")
            table.writerow(header)
            table.writerows(reversed(tab[filename]) if reverse else tab[filename])
    return days[72:]


def normalised_closure(out, alias):
    
    ids = {
        r["id"]: (r["kind"], r["raw"].removeprefix("外部/") if alias else r["raw"])
        for r in rows(out / "identifiers.csv")
    }
    snapshots = set()
    for block in sorted((out / "windows").iterdir()):
        days = [r["date"] for r in rows(block / "calendar.csv")]

        def normal(arg):
            if arg in ids:
                return ids[arg]
            if arg.startswith("W"):
                return ("window", ids[arg[1:].split("_")[0]], tuple(days))
            if arg.startswith("h"):
                return ("tree", tuple(days))
            if arg.startswith("v"):
                return ("price", Decimal(arg[1:].replace("d", ".")) / (10 if alias else 1))
            if arg.startswith("k"):
                return ("step", ids[arg[1:].split("_")[0]], tuple(days), int(arg.rsplit("_", 1)[1]))
            if arg.startswith("e"):
                stock, day = arg[1:].split("D")
                return ("anchor", ids[stock], day)
            raise ValueError(arg)

        for p in block.glob("*/closure.csv"):
            for r in rows(p):
                args = tuple(normal(a) for a in json.loads(r["arguments"]))
                snapshots.add(
                    (
                        block.name,
                        p.parent.name,
                        r["predicate"],
                        args,
                        r["start"],
                        r["end"],
                        r["left_closed"],
                        r["right_closed"],
                    )
                )
    return snapshots


def run(plan_path, output):
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    logs = {}

    def execute(work, label, dataset, days, options=()):
        dest = work / label
        cmd = [
            sys.executable,
            "-m",
            "stockbench",
            "generate",
            "--input",
            str(dataset),
            "--output",
            str(dest),
            "--start",
            days[0],
            "--end",
            days[-1],
            *options,
        ]
        with (work / (label + ".log")).open("w", encoding="utf-8") as stream:
            subprocess.run(cmd, check=True, stdout=stream, stderr=subprocess.STDOUT)
        audit = check(dataset, dest, frozen_example=False)
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        logs[label] = {
            "command": [a.replace(str(work), "<temp>") for a in cmd],
            "stocks": manifest["stocks"],
            "sectors": manifest["sectors"],
            "windows": len(manifest["windows"]),
            "queries_compared": audit["queries_compared"],
            "tree_edges": audit["independent_tree_edges"],
            "derived_intervals": sum(
                g["derived_intervals"] for w in manifest["windows"] for g in w["groups"].values()
            ),
            "positive_layered_heads": sorted(
                set().union(
                    *(
                        set(w.get("layered", {}).get("positive_heads", []))
                        for w in audit["windows"].values()
                    )
                )
            ),
            "input_sha256": manifest["input_files"],
        }
        return dest, manifest

    output.mkdir(parents=True)
    work = output
    inputs = work / "raw"
    dates = write_market(inputs)
    ensure(
        len(STOCKS) == plan["stocks"]
        and len(SECTORS) == plan["sectors"]
        and dates == plan["assessment_dates"],
        "scenario differs from plan",
    )
    base, mb = execute(work, "base", inputs, dates)
    w = base / "windows/0001"
    stock = symbol("00123", "S")
    events = {
        (int(r["start"]), tuple(json.loads(r["arguments"])[1:3]))
        for r in rows(w / "drawdown/closure.csv")
        if r["predicate"] == "DrawdownRecovery" and json.loads(r["arguments"])[0] == stock
    }
    wanted = {
        (r["step"], (token(Decimal(r["peak"])), token(Decimal(r["close"]))))
        for r in plan["recoveries"]
    }
    ensure(events == wanted, f"predeclared recovery mismatch: {events ^ wanted}")
    availability = {
        (r["stock"], int(dates.index(r["date"]))): r["coverage"]
        for r in rows(w / "drawdown/coverage.csv")
    }
    ensure(
        [availability[STOCKS[3], t] for t in range(12)] == ["assessed"] * 2 + ["unassessable"] * 10,
        "unknown gap",
    )
    ensure(all(availability[STOCKS[2], t] == "assessed" for t in range(12)), "opening suspension")
    ensure(logs["base"]["tree_edges"] == plan["tree_edges"], "wrong number of tree edges")
    changed = work / "reverse-input"
    write_market(changed, reverse=True)
    _, mr = execute(work, "reordered", changed, dates)
    ensure(mr["outputs"] == mb["outputs"], "raw CSV order changed formal artifacts")
    alias_input = work / "alias-input"
    write_market(alias_input, alias=True)
    aliased, _ = execute(work, "renamed_scaled", alias_input, dates)
    canonical = normalised_closure(base, False)
    ensure(
        canonical == normalised_closure(aliased, True), "names/price units changed derived meaning"
    )
    altered = work / "post-calibration"
    write_market(altered, later=True)
    changed_dates, _ = execute(work, "late_price", altered, dates, ["--groups", "tree"])
    tree1 = w / "tree"
    tree2 = changed_dates / "windows/0001/tree"
    for f in ("calibration.csv", "correlations.csv", "tree.csv"):
        ensure((tree1 / f).read_bytes() == (tree2 / f).read_bytes(), "future quote affected " + f)
    ensure(
        (tree1 / "facts.txt").read_bytes() != (tree2 / "facts.txt").read_bytes(),
        "future change did not exercise events",
    )
    rolling, _ = execute(
        work, "moving_market", inputs, dates, ["--window-size", "5", "--stride", "4"]
    )
    ensure(logs["moving_market"]["windows"] == 2, "market windows")
    subset = work / "one-stock"
    write_market(subset, subset=[STOCKS[1]])
    one, _ = execute(
        work,
        "moving_quotes",
        subset,
        dates,
        [
            "--window-size",
            "3",
            "--stride",
            "4",
            "--window-unit",
            "quotes",
            "--groups",
            "layered",
            "cross",
            "drawdown",
        ],
    )
    ensure(
        [r["date"] for r in rows(one / "windows/0001/calendar.csv")] == dates[:4],
        "missing quote compressed time",
    )
    return dict(
        passed=True,
        plan_sha256=hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        runs=logs,
        irregular_market_calendar=True,
        leading_zero_identity=True,
        shared_stock_sector_name=True,
        hand_checked_recoveries=len(wanted),
        unknown_days=10,
        market_window_count=2,
        first_quote_window_market_steps=4,
        file_order_identical=len(mb["outputs"]),
        rename_and_unit_intervals=len(canonical),
        unchanged_calibration_after_later_price=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.plan, args.output.resolve())
    (args.output / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
