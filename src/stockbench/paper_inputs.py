
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
import gzip
import io
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import tomllib

from stockbench import backend, layered, recursive
from stockbench.engines.canonical import argstr, canonical, digest
from stockbench.experiments.io import event, save, sha
from stockbench.experiments.queries import evaluate
from stockbench.market import read_market

SECTORS = {
    "电子": "sec_electronics",
    "计算机": "sec_computer",
    "金融": "sec_finance",
    "新能源": "sec_new_energy",
    "医药": "sec_medicine",
    "消费": "sec_consumer",
}
LAYERS = ("basic", "multihop", "deep")


def load_paper_market(folder, config):
    market = read_market(folder)
    first, last = config["market_start"], config["market_end"]
    calendar = [d for d in market.calendar if first <= d <= last]
    quotes = {
        s: {d: q for d, q in rows.items() if first <= d <= last}
        for s, rows in market.quotes.items()
    }
    indices = {
        s: {d: q for d, q in rows.items() if first <= d <= last}
        for s, rows in market.indices.items()
    }
    suspended = set(market.suspensions)
    for record in config["suspensions"]:
        stock = record["stock"]
        for day in calendar:
            if record["start"] <= day <= record["end"]:
                if day in quotes[stock]:
                    raise ValueError(
                        f"Quoted price conflicts with documented suspension: {stock}, {day}"
                    )
                suspended.add((stock, day))
    if set(indices) != set(SECTORS):
        raise ValueError("Paper reconstruction requires the six configured sector series")
    return replace(
        market,
        quotes=quotes,
        indices=indices,
        calendar=calendar,
        suspensions=suspended,
        stock_id={s: "s" + s for s in quotes},
        sector_id=SECTORS.copy(),
    )


def view(market, stocks, windows):
    return replace(
        market,
        quotes={s: market.quotes[s] for s in stocks},
        memberships={s: market.memberships[s] for s in stocks},
        stock_id={s: market.stock_id[s] for s in stocks},
        window_names=windows,
    )


def select_program(folder, layer):
    if layer != "deep":
        shutil.copyfile(folder / (layer + ".rules"), folder / "program.rules")


def write_calendar(folder, dates, origin=0):
    with (folder / "calendar.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("step", "date"))
        writer.writerows(enumerate(dates, origin))


def build_case(job):
    market, name, spec, root, fitted = job
    out = Path(root) / "materialisation" / name
    out.mkdir(parents=True)
    dates = [d for d in market.calendar if spec["first"] <= d <= spec["last"]]
    if len(dates) != spec["steps"] or dates[0] != spec["first"] or dates[-1] != spec["last"]:
        raise ValueError(f"Market calendar differs from fixed paper configuration: {name}")
    stocks = spec["stock_codes"]
    scoped = view(market, stocks, {s: "w" + s + "_" + spec["horizon"].lower() for s in stocks})
    event(out, "construction_start", case=name)
    if spec["kind"] == "layered":
        layered.build(scoped, dates, out)
        select_program(out, spec["program"])
    elif spec["program"] == "cross":
        recursive.build_cross(scoped, dates, out)
    elif spec["program"] == "drawdown":
        recursive.build_drawdown(scoped, dates, out)
    else:
        recursive.build_tree(scoped, dates, out, tree=fitted, scope_id=spec["scope"])
    write_calendar(out, dates)
    clauses = backend.rules_in(out)
    if len(clauses) != spec["rule_count"]:
        raise ValueError(f"Rule count changed: {name}")
    event(out, "reference_start", rules=len(clauses), steps=len(dates))
    result = backend.materialise(out, clauses, len(dates))
    (out / "closure.csv").rename(out / "reference.csv")
    event(
        out,
        "reference_finish",
        intervals=sum(map(len, result.values())),
        sha256=sha(out / "reference.csv"),
    )
    print("case finished:", name, flush=True)
    return name, {
        k: spec[k] for k in ("kind", "horizon", "stocks", "program", "steps", "first", "last")
    }


def parse_lines(lines):
    from meteor_reasoner.utils.parser import parse_str_fact

    data = defaultdict(lambda: defaultdict(list))
    for line in lines:
        pred, args, interval = parse_str_fact(line)
        data[pred][args].append(interval)
    return data


def quote_windows(market, stock):
    dates = [d for d in market.calendar if d >= "2025-01-02"]
    quoted = [i for i, d in enumerate(dates) if d in market.quotes[stock]]
    return dates, [(quoted[i], quoted[i + 29]) for i in range(len(quoted) - 29)]


def tree_windows(market, scratch, spec):
    dates = [d for d in market.calendar if spec["first"] <= d <= spec["last"]]
    if len(dates) != 182:
        raise ValueError("Tree sliding protocol requires its 182 evaluation steps")
    fitted = recursive.fit_tree(market, dates[0])
    recursive.build_tree(market, dates, scratch, tree=fitted, scope_id="market_fixed_1y")
    lines = (scratch / "facts.txt").read_text().splitlines()
    
    fixed = [s for s in lines if s.startswith("LinkedStock(")]
    points = defaultdict(list)
    for line in lines:
        if not line.startswith("LinkedStock("):
            points[int(line.rsplit("@[", 1)[1].split(",", 1)[0])].append(line)
    return dates, [(i, i + 29) for i in range(len(dates) - 29)], fixed, points


def build_chain(job):
    market, group, stock, root, limit = job
    out = Path(root)
    key = group + "_" + stock
    log = out / "windows" / "logs" / key
    log.mkdir(parents=True)
    target = out / "windows" / (key + ".jsonl.gz")
    event(log, "chain_start", group=group, stock=stock)
    with TemporaryDirectory(dir=log, prefix="construct-") as tmp:
        scratch = Path(tmp)
        if group == "reachability":
            dates, windows, fixed, points = tree_windows(
                market, scratch, {"first": "2025-04-08", "last": "2025-12-31"}
            )
            clauses = backend.rules_in(scratch)
        else:
            dates, windows = quote_windows(market, stock)
            if group in LAYERS:
                windows = windows[:101]
            market = view(market, [stock], {stock: "wactive"})
        if limit is not None:
            windows = windows[: limit + 1]
        with target.open("wb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
                with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as stream:
                    for sequence, (start, end) in enumerate(windows):
                        current_dates = dates[start : end + 1]
                        if group in LAYERS:
                            layered.build(market, current_dates, scratch, origin=start)
                            select_program(scratch, group)
                        elif group == "cross":
                            recursive.build_cross(market, current_dates, scratch, origin=start)
                        elif group == "drawdown":
                            recursive.build_drawdown(market, current_dates, scratch, origin=start)
                        if group == "reachability":
                            lines = [*fixed, *(s for i in range(start, end + 1) for s in points[i])]
                        else:
                            lines = (scratch / "facts.txt").read_text().splitlines()
                            clauses = backend.rules_in(scratch)
                        ext = canonical(parse_lines(lines))
                        full = canonical(evaluate(lines, clauses, end + 1))
                        if not ext <= full:
                            raise ValueError(
                                f"Extensional facts lost in reference: {key}/{sequence}"
                            )
                        record = {
                            "window": (
                                f"{stock}_DRED_W{sequence + 1:04d}"
                                if group != "reachability"
                                else f"tree_W{sequence + 1:04d}"
                            ),
                            "sequence": sequence,
                            "lines": lines,
                            "expected": sorted(full),
                            "full_sha256": digest(full),
                            "input_sha256": digest(ext),
                            "derived_sha256": digest(full - ext),
                        }
                        stream.write(
                            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                        )
                        stream.flush()
                        event(
                            log,
                            "window_finish",
                            sequence=sequence,
                            start=start,
                            end=end,
                            full_sha256=record["full_sha256"],
                            intervals=len(full),
                        )
    info = {
        "group": group,
        "stock": stock,
        "windows": len(windows),
        "updates": len(windows) - 1,
        "sha256": sha(target),
        "file": str(target.relative_to(out)),
    }
    event(log, "chain_finish", **info)
    print("chain finished:", key, len(windows), flush=True)
    return info


def query_answers(root):
    folder = root / "queries"
    source = root / "materialisation/layered_5y_28_deep/reference.csv"
    intervals = defaultdict(list)
    with source.open(newline="") as stream:
        for row in csv.DictReader(stream):
            intervals[row["predicate"], row["arguments"]].append(
                (
                    int(row["start"]),
                    int(row["end"]),
                    row["left_closed"] == "true",
                    row["right_closed"] == "true",
                )
            )
    with (folder / "questions.csv").open(newline="") as stream:
        questions = list(csv.DictReader(stream))
    with (folder / "reference.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("id", "reference", "overlap"))
        for question in questions:
            a, b = int(question["start_step"]), int(question["end_step"])
            spans = intervals[question["predicate"], argstr(json.loads(question["arguments"]))]
            full = any(
                (left < a or left == a and lc) and (b < r or b == r and rc)
                for left, r, lc, rc in spans
            )
            overlaps = any(
                (left < b or left == b and lc) and (a < r or a == r and rc)
                for left, r, lc, rc in spans
            )
            writer.writerow(
                (
                    question["id"],
                    int(full),
                    "full" if full else "partial" if overlaps else "disjoint",
                )
            )
    return len(questions)


def build(args):
    backend.check_backend()
    root = args.output.resolve()
    root.mkdir(parents=True)
    config = json.loads(args.plan.read_text())
    suspensions = tomllib.loads(args.suspensions.read_text())["suspension"]
    config["suspensions"] = suspensions
    input_files = sorted(args.input.glob("*.csv"))
    source_hashes = {p.name: sha(p) for p in input_files}
    if not {"quotes.csv", "indices.csv", "memberships.csv"} <= set(source_hashes):
        raise ValueError("Input directory requires quotes.csv, indices.csv and memberships.csv")
    save(
        root / "construction.json",
        {
            "inputs": source_hashes,
            "plan_sha256": sha(args.plan),
            "suspensions_sha256": sha(args.suspensions),
            "smoke": args.smoke,
            "reference": "MeTeoR seminaive on this acquisition; not the historical price snapshot",
            "timing": "construction and validation only; not a paper performance rerun",
        },
    )
    event(root, "start", phase=args.phase, workers=args.workers)
    market = load_paper_market(args.input, config)
    materialisation, chains, query_spec = {}, [], None
    if args.phase in ("all", "materialisation"):
        (root / "queries").mkdir()
        
        shutil.copyfile(args.questions, root / "queries/questions.csv")
        cases = config["cases"]
        if args.smoke:
            names = ["layered_1y_7_" + layer for layer in LAYERS] + [
                "recursive_1y_28_" + group for group in ("cross", "drawdown", "tree")
            ]
            cases = {n: cases[n] for n in names}
        fitted = recursive.fit_tree(view(market, config["cohorts"]["28"], {}), "2021-04-07")
        jobs = [(market, n, spec, root, fitted) for n, spec in cases.items()]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            materialisation = dict(pool.map(build_case, jobs))
        if "layered_5y_28_deep" in materialisation:
            query_spec = {
                "input_case": "layered_5y_28_deep",
                "questions": query_answers(root),
                "order": "fixed published 192-question order",
            }
    if args.phase in ("all", "windows"):
        (root / "windows").mkdir(exist_ok=True)
        programs = root / "programs"
        programs.mkdir()
        layered.program_files(programs)
        (programs / "program.rules").rename(programs / "deep.rules")
        for group in ("cross", "drawdown", "tree"):
            recursive._program(programs, group)
            (programs / "program.rules").rename(
                programs / (("reachability" if group == "tree" else group) + ".rules")
            )
        if args.smoke:
            stocks, limit = ["002371"], 3
        else:
            stocks, limit = sorted(market.quotes), None
        jobs = [
            (market, group, s, root, limit)
            for group in (*LAYERS, "cross", "drawdown")
            for s in stocks
        ]
        jobs.append((market, "reachability", "market", root, limit))
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            chains = list(pool.map(build_chain, jobs))
    if source_hashes != {p.name: sha(p) for p in input_files}:
        raise ValueError("Source files changed during construction")
    files = {
        str(p.relative_to(root)): sha(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name not in ("manifest.json", "events.jsonl")
    }
    save(
        root / "manifest.json",
        {
            "format_version": 1,
            "source": "reconstructed_from_supplied_market_data",
            "smoke": args.smoke,
            "materialisation": materialisation,
            "queries": query_spec,
            "windows": chains,
            "files": files,
        },
    )
    event(
        root,
        "finish",
        cases=len(materialisation),
        chains=len(chains),
        updates=sum(c["updates"] for c in chains),
        status="passed",
    )
    print(
        json.dumps(
            {
                "cases": len(materialisation),
                "chains": len(chains),
                "updates": sum(c["updates"] for c in chains),
            },
            indent=2,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--suspensions", type=Path, required=True)
    parser.add_argument("--phase", choices=("all", "materialisation", "windows"), default="all")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--smoke", action="store_true")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
