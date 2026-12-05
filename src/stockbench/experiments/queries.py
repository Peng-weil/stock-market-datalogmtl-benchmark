
import argparse
from collections import defaultdict
import csv
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from time import perf_counter_ns

from stockbench import backend
from stockbench.engines.magic import QueryTarget, magic_seed, rewrite_program
from stockbench.engines.postgres import PgSession
from .io import event, save, sha


def table(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def evaluate(lines, clauses, steps):
    from meteor_reasoner.materialization.coalesce import coalescing_d
    from meteor_reasoner.materialization.materialize import materialize
    from meteor_reasoner.utils.loader import load_program
    from meteor_reasoner.utils.parser import parse_str_fact

    dataset = defaultdict(lambda: defaultdict(list))
    for line in lines:
        pred, args, span = parse_str_fact(line)
        dataset[pred][args].append(span)
    coalescing_d(dataset)
    if not materialize(
        dataset, load_program(clauses), mode="seminaive", K=4 * steps + len(clauses) + 8
    ):
        raise RuntimeError("Query materialisation did not reach a fixpoint")
    return dataset


def answer_from(dataset, question):
    args = tuple(json.loads(question["arguments"]))
    start, end = int(question["start_step"]), int(question["end_step"])
    for entities, spans in dataset.get(question["predicate"], {}).items():
        if tuple(term.name for term in entities) == args:
            return any(
                (span.left_value < start or span.left_value == start and not span.left_open)
                and (end < span.right_value or end == span.right_value and not span.right_open)
                for span in spans
            )
    return False


class MeteorSession:
    def __init__(self, strategy, source, dmt):
        self.strategy, self.source, self.dmt = strategy, source, dmt
        self.cache = {}
        self.builds = 0

    def prepare(self, questions):
        self.lines = (self.source / "facts.txt").read_text(encoding="utf-8").splitlines()
        self.clauses = backend.rules_in(self.source)
        self.steps = 1 + max(int(q["end_step"]) for q in questions)
        if self.strategy == "full":
            self.data = evaluate(self.lines, self.clauses, self.steps)

    def answer(self, question):
        if self.strategy == "full":
            return answer_from(self.data, question)
        args = tuple(json.loads(question["arguments"]))
        pred = question["predicate"]
        key = pred, args
        if key not in self.cache:
            target = QueryTarget(
                question["id"],
                pred,
                args[0],
                str(question["start_step"]),
                str(question["end_step"]),
                args[-1],
                args,
            )
            clauses, _, _, _ = rewrite_program(self.dmt, target, self.clauses)
            dataset = evaluate([*self.lines, magic_seed(target)], clauses, self.steps)
            self.cache[key] = {
                pred: {
                    entity: spans
                    for entity, spans in dataset.get(pred, {}).items()
                    if tuple(t.name for t in entity) == args
                }
            }
            self.builds += 1
        return answer_from(self.cache[key], question)


def run(args):
    source, out = args.input.resolve(), args.output.resolve()
    questions = table(args.questions)
    
    fields = {"id", "predicate", "arguments", "start_step", "end_step"}
    if not questions or any(not fields <= q.keys() for q in questions):
        raise ValueError("questions require id,predicate,arguments,start_step,end_step")
    if any(not re.fullmatch(r"[A-Za-z0-9_]+", q["id"]) for q in questions):
        raise ValueError("Query identifiers must be alphanumeric or underscore")
    if len({q["id"] for q in questions}) != len(questions):
        raise ValueError("Duplicate query identifiers")
    references = table(args.reference)
    expected = {r["id"]: int(r["reference"]) for r in references}
    if len(expected) != len(references) or expected.keys() != {q["id"] for q in questions}:
        raise ValueError("Query/reference identifiers differ")
    if not set(expected.values()) <= {0, 1}:
        raise ValueError("References must be 0 or 1")
    if not args.worker:
        out.mkdir(parents=True)
    frozen = {
        "facts": sha(source / "facts.txt"),
        "rules": sha(source / "program.rules"),
        "questions": sha(args.questions),
        "reference": sha(args.reference),
    }
    cpu = min(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    if not args.worker:
        save(
            out / "protocol.json",
            {
                "files": frozen,
                "strategies": args.strategies,
                "repeats": args.repeats,
                "questions": len(questions),
                "cpu": cpu,
                "python": platform.python_version(),
                "first_answer": "preparation start to first fixed query response",
                "postgres_service": "bootstrap excluded and reported separately",
                "replay": "same process, session and binding caches; fixed order",
                "trials": "fresh Python process and engine state for each strategy and repeat",
            },
        )
        event(out, "campaign_start", command=sys.argv, **frozen)
        for repeat in range(args.repeats):
            offset = repeat % len(args.strategies)
            for strategy in args.strategies[offset:] + args.strategies[:offset]:
                command = [
                    sys.executable,
                    "-B",
                    "-m",
                    "stockbench.experiments.queries",
                    *sys.argv[1:],
                    "--worker",
                    "--worker-repeat",
                    str(repeat + 1),
                    "--worker-strategy",
                    strategy,
                ]
                event(out, "trial_launch", command=command, repeat=repeat + 1, strategy=strategy)
                with (out / f"r{repeat + 1}_{strategy}.log").open("w") as log:
                    result = subprocess.run(
                        command,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        env={**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"},
                    )
                if result.returncode:
                    raise RuntimeError(f"Query trial failed: r{repeat + 1}_{strategy}.log")
        current = {
            "facts": sha(source / "facts.txt"),
            "rules": sha(source / "program.rules"),
            "questions": sha(args.questions),
            "reference": sha(args.reference),
        }
        if current != frozen:
            raise ValueError("Query inputs changed between trials")
        event(out, "campaign_end", status="passed")
        return
    for repeat in [args.worker_repeat - 1]:
        for strategy in [args.worker_strategy]:
            folder = out / f"r{repeat + 1}_{strategy}"
            folder.mkdir()
            event(out, "trial_start", repeat=repeat + 1, strategy=strategy)
            session = (
                PgSession(folder, source, args.postgres_bin)
                if strategy == "postgresql"
                else MeteorSession(strategy, source, args.dmt)
            )
            service_ns = 0
            trace = []
            try:
                if strategy == "postgresql":
                    before = perf_counter_ns()
                    session.start()
                    service_ns = perf_counter_ns() - before
                started = perf_counter_ns()
                session.prepare(questions)
                ready = perf_counter_ns()
                for pass_name in ("first", "replay"):
                    begin = perf_counter_ns()
                    for position, question in enumerate(questions, 1):
                        builds = session.builds
                        tick = perf_counter_ns()
                        answer = session.answer(question)
                        done = perf_counter_ns()
                        trace.append(
                            {
                                "pass": pass_name,
                                "position": position,
                                "id": question["id"],
                                "answer": int(answer),
                                "request_ns": done - tick,
                                "pass_elapsed_ns": done - begin,
                                "elapsed_ns": done - started
                                if pass_name == "first"
                                else done - begin,
                                "magic_new_binding": session.builds - builds,
                            }
                        )
            finally:
                if strategy == "postgresql":
                    session.close()
            with (folder / "trace.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(trace[0]))
                writer.writeheader()
                writer.writerows(trace)
            differences = [r for r in trace if r["answer"] != expected[r["id"]]]
            result = {
                "strategy": strategy,
                "repeat": repeat + 1,
                "responses": len(trace),
                "service_ns": service_ns,
                "preparation_ns": ready - started,
                "first_answer_ns": trace[0]["elapsed_ns"],
                "first_batch_ns": trace[len(questions) - 1]["elapsed_ns"],
                "replay_batch_ns": trace[-1]["elapsed_ns"],
                "differences": differences,
            }
            save(folder / "metrics.json", result)
            event(out, "trial_end", **result)
            if differences:
                raise ValueError(f"Query answers differ: {folder}")
    current = {
        "facts": sha(source / "facts.txt"),
        "rules": sha(source / "program.rules"),
        "questions": sha(args.questions),
        "reference": sha(args.reference),
    }
    if current != frozen:
        raise ValueError("Query inputs changed during run")
    event(out, "campaign_end", status="passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "questions", "reference", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument(
        "--strategies", nargs="+", choices=("full", "magic", "postgresql"), default=["full"]
    )
    parser.add_argument("--dmt", type=Path)
    parser.add_argument("--postgres-bin", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker-repeat", type=int, help=argparse.SUPPRESS)
    parser.add_argument(
        "--worker-strategy", choices=("full", "magic", "postgresql"), help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if args.repeats < 1 or len(set(args.strategies)) != len(args.strategies):
        parser.error("positive repeats and distinct strategies required")
    if "magic" in args.strategies and args.dmt is None:
        parser.error("--dmt is required for Magic Sets")
    if "postgresql" in args.strategies and args.postgres_bin is None:
        parser.error("--postgres-bin is required for PostgreSQL")
    for name in ("input", "questions", "reference", "output", "dmt", "postgres_bin"):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, value.resolve())
    backend.check_backend()
    run(args)


if __name__ == "__main__":
    main()
