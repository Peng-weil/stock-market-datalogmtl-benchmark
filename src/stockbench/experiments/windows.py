
import argparse
import csv
from contextlib import redirect_stdout, redirect_stderr
import gzip
import json
import os
from pathlib import Path
import sys
import time

from stockbench.engines import dred as da
from stockbench.engines.canonical import canonical, digest
from .io import event, save as write, sha


def clauses(path):
    return [
        line.strip().removesuffix(".").replace(" ", "")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith(("%", "#"))
    ]


def worker(args):
    allowed = os.sched_getaffinity(0)
    core = 0 if 0 in allowed else min(allowed)
    os.sched_setaffinity(0, {core})
    be = da.load_backends(args.dred_source.resolve())
    (
        DRED,
        has_cycle,
        Representation,
        find_periods,
        coalesce,
        materialize,
        load_dataset,
        load_program,
    ) = be
    source = args.chain.resolve()
    if args.expected_sha256 and sha(source) != args.expected_sha256:
        raise ValueError("Window chain differs from its frozen digest")
    out = args.output.resolve()
    out.mkdir(parents=True)
    event(
        out,
        "start",
        group=args.group,
        stock=args.stock,
        trial=args.trial,
        cpu=core,
        input_sha256=sha(source),
        command=sys.argv,
    )
    
    lines = clauses(args.program)
    inc_program, fresh_program = load_program(lines), load_program(lines)
    heads = {r.head.get_predicate() for r in inc_program}
    previous = None
    previous_keys = None
    cap = 1000
    fields = [
        "group",
        "stock",
        "trial",
        "window",
        "update",
        "order",
        "maintenance_s",
        "recompute_s",
        "maintenance_core_s",
        "recompute_core_s",
        "deleted_inputs",
        "inserted_inputs",
        "full_intervals",
        "derived_intervals",
        "removed_outputs",
        "added_outputs",
        "full_sha256",
        "maintained_sha256",
        "reference_sha256",
        "missing",
        "extra",
    ]
    completed = 0
    expected_sequence = 0
    with (
        gzip.open(source, "rt") if source.suffix == ".gz" else source.open() as inp,
        (out / "timings.csv").open("w", newline="", buffering=1) as csvfile,
        (out / "engine.log").open("w", buffering=1) as log,
    ):
        writer = csv.DictWriter(csvfile, fieldnames=fields)
        writer.writeheader()
        for line in inp:
            row = json.loads(line)
            if args.limit and row["sequence"] > args.limit:
                break
            expected_keys = {tuple(k) for k in row["expected"]}
            if digest(expected_keys) != row["full_sha256"]:
                raise ValueError("Window reference digest differs")
            seq = row["sequence"]
            if seq != expected_sequence:
                raise ValueError("Non-consecutive window chain sequence")
            expected_sequence += 1
            if seq == 0:
                tick = time.perf_counter()
                with redirect_stdout(log), redirect_stderr(log):
                    dataset, _ = da.full_materialisation(
                        row["lines"], inc_program, load_dataset, materialize, cap
                    )
                    
                    cr = Representation(dataset, inc_program)
                    cr.initilization()
                    previous = (load_dataset(row["lines"]), cr, (None,) * 6)
                initial_keys = canonical(cr.D)
                if initial_keys != expected_keys:
                    raise ValueError(f"首窗核验失败 {row['window']}")
                previous_keys = initial_keys
                event(
                    out,
                    "initialisation",
                    seconds=time.perf_counter() - tick,
                    window=row["window"],
                    full_sha256=digest(initial_keys),
                )
                continue

            def maintain():
                nonlocal previous
                tick = time.perf_counter()
                with redirect_stdout(log), redirect_stderr(log):
                    value = da.incremental_update(
                        *previous[:1],
                        row["lines"],
                        *previous[1:],
                        DRED,
                        has_cycle,
                        load_dataset,
                        inc_program,
                    )
                    previous = value[:3]
                    keys = canonical(previous[1].D)
                return (
                    keys,
                    time.perf_counter() - tick,
                    value[5],
                    len(canonical(value[3])),
                    len(canonical(value[4])),
                )

            def fresh():
                tick = time.perf_counter()
                with redirect_stdout(log), redirect_stderr(log):
                    dataset = load_dataset(row["lines"])
                    start = time.perf_counter()
                    if not materialize(dataset, fresh_program, mode="seminaive", K=cap):
                        raise RuntimeError("完整物化未达到不动点")
                    core_s = time.perf_counter() - start
                    keys = canonical(dataset)
                return keys, time.perf_counter() - tick, core_s

            
            if (seq + args.trial) % 2:
                inc = maintain()
                cold = fresh()
                order = "maintenance_first"
            else:
                cold = fresh()
                inc = maintain()
                order = "recompute_first"
            maintained, inc_s, inc_core, deleted, inserted = inc
            full, full_s, full_core = cold
            missing, extra = expected_keys - maintained, maintained - expected_keys
            if full != expected_keys or missing or extra:
                write(
                    out / "difference.json",
                    dict(
                        window=row["window"],
                        missing=sorted(missing),
                        extra=sorted(extra),
                        full_missing=sorted(expected_keys - full),
                        full_extra=sorted(full - expected_keys),
                    ),
                )
                raise ValueError(f"完整闭包核验失败 {row['window']}")
            derived = {k for k in full if k[0] in heads}
            old_derived = {k for k in previous_keys if k[0] in heads}
            result = dict(
                group=args.group,
                stock=args.stock,
                trial=args.trial,
                window=row["window"],
                update=seq,
                order=order,
                maintenance_s=inc_s,
                recompute_s=full_s,
                maintenance_core_s=inc_core,
                recompute_core_s=full_core,
                deleted_inputs=deleted,
                inserted_inputs=inserted,
                full_intervals=len(full),
                derived_intervals=len(derived),
                removed_outputs=len(old_derived - derived),
                added_outputs=len(derived - old_derived),
                full_sha256=digest(full),
                maintained_sha256=digest(maintained),
                reference_sha256=row["full_sha256"],
                missing=0,
                extra=0,
            )
            writer.writerow(result)
            event(out, "update_complete", **result)
            previous_keys = full
            completed += 1
    if completed == 0:
        raise ValueError("Window chain contains no update")
    write(
        out / "complete.json",
        dict(
            passed=True,
            updates=completed,
            group=args.group,
            stock=args.stock,
            trial=args.trial,
            worker_sha256=sha(Path(__file__)),
            input_sha256=sha(source),
            timings_sha256=sha(out / "timings.csv"),
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chain", type=Path, required=True)
    parser.add_argument("--program", type=Path, required=True)
    parser.add_argument("--dred-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--group", default="cross")
    parser.add_argument("--stock", default="synthetic")
    parser.add_argument("--trial", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.limit < 0 or args.trial < 1:
        parser.error("limit must be non-negative and trial must be positive")
    worker(args)


if __name__ == "__main__":
    main()
