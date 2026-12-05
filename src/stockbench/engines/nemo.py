
import csv
import json
import re
import subprocess
import sys
import time
from contextlib import ExitStack

from .cells import Compiler
from .intervals import coalesce, read_facts, rules, write_closure


def csv_atom(value):
    if value.startswith('"'):
        return json.loads(value)
    return value


def prepare(src, dest, method, program, translator=None):
    if method == "author" and translator is None:
        raise ValueError("author route requires an explicit upstream translator")
    heads = {h.name for h, _, _ in program}
    arities = {}
    for head, body, _ in program:
        for atom in [head, *(a for cond in body for a in cond.atoms)]:
            if arities.setdefault(atom.name, len(atom.args)) != len(atom.args):
                raise ValueError(f"元数冲突 {atom.name}")
    files = {}
    limits = [None, None]
    with ExitStack() as streams:

        def table(name):
            if name not in files:
                f = streams.enter_context((dest / (name + ".in.csv")).open("w", newline=""))
                files[name] = csv.writer(f, lineterminator="\n")
            return files[name]

        for name, args, start, end in read_facts(src / "facts.txt"):
            arities.setdefault(name, len(args))
            if start > end or len(args) != arities[name]:
                raise ValueError(name)
            if method == "author":
                if start % 2 or end % 2:
                    raise ValueError("AUTHOR_OPEN_ENDPOINT " + name)
                table(name).writerow((*args, start // 2, end // 2))
            else:
                table(name).writerows((*args, k) for k in range(start, end + 1))
            limits[0] = start if limits[0] is None else min(limits[0], start)
            limits[1] = end if limits[1] is None else max(limits[1], end)
        for name in arities.keys() - heads:
            table(name)
        if method == "project" and any(
            c.op in ("Since", "Until") for _, body, _ in program for c in body
        ):
            
            
            pad = 2 * sum(c.hi for _, body, _ in program for c in body)
            for k in range((limits[0] or 0) - pad, (limits[1] or 0) + pad + 1):
                table("NBGap" if k % 2 else "NBPoint").writerow((k,))
    directives = ["% add by weip: 导入相同数据的目标表示并只导出源规则头。"]
    for name in sorted(files):
        if name in {"NBGap", "NBPoint"}:
            types = ["int"]
        else:
            types = ["string"] * arities[name] + ["int"] * (2 if method == "author" else 1)
        fmt = ", format=(" + ",".join(types) + ")" if len(types) > 1 else ""
        directives.append(f'@import {name} :- csv {{ resource="{name}.in.csv"{fmt} }} .')
    for name in sorted(heads):
        directives.append(f'@export {name} :- csv {{ resource="{name}.csv" }} .')
    if method == "author":
        trans = [
            sys.executable,
            str(translator),
            "--input",
            str(src / "program.rules"),
            "--output",
            str(dest / "author.rules"),
        ]
        with (dest / "translation.log").open("w") as log:
            subprocess.run(trans, stdout=log, stderr=subprocess.STDOUT, check=True)
        body = (dest / "author.rules").read_text(encoding="utf-8")
    else:
        body = Compiler().compile(program)
    (dest / "program.rls").write_text("\n".join(directives) + "\n" + body)
    return heads


def results(dest, heads, method):
    for name in sorted(heads):
        path = dest / "raw" / (name + ".csv")
        if not path.exists():
            continue
        with path.open(newline="") as stream:
            for row in csv.reader(stream):
                cut = -2 if method == "author" else -1
                args = tuple(csv_atom(x) for x in row[:cut])
                ends = [int(re.sub(r'^"(-?\d+)"\^\^<[^>]+>$', r"\1", x)) for x in row[cut:]]
                if method == "author":
                    start, end = (2 * n for n in ends)
                    if end < start:
                        raise ValueError(f"作者导出无效区间 {row}")
                else:
                    start = end = ends[0]
                yield name, args, start, end


def run(src, dest, method, *, executable=None, translator=None):
    t0 = time.monotonic()
    dest.mkdir(parents=True)
    program = rules(src / "program.rules")
    if method == "meteor":
        from stockbench import backend

        (dest / "facts.txt").symlink_to(src / "facts.txt")
        t1 = time.monotonic()
        
        bounds = [0]
        for _, _, lo, hi in read_facts(src / "facts.txt"):
            bounds[0] = max(bounds[0], abs(lo), abs(hi))
        backend.materialise(dest, [r for _, _, r in program], bounds[0] + 16)
        t2 = time.monotonic()
    else:
        if executable is None:
            raise ValueError("Nemo executable is required")
        heads = prepare(src, dest, method, program, translator)
        t1 = time.monotonic()
        command = [
            str(executable),
            "-I",
            str(dest),
            "-D",
            str(dest / "raw"),
            str(dest / "program.rls"),
        ]
        (dest / "nemo_command.json").write_text(json.dumps(command))
        with (dest / "nemo.log").open("w") as log:
            child = subprocess.run(command, cwd=dest, stdout=log, stderr=subprocess.STDOUT)
        if child.returncode:
            raise RuntimeError(f"NEMO_EXIT {child.returncode}; 见 nemo.log")
        t2 = time.monotonic()
        write_closure(dest / "closure.csv", coalesce(results(dest, heads, method)))
    (dest / "phases.json").write_text(
        json.dumps(dict(prepare=t1 - t0, execute_export=t2 - t1, normalize=time.monotonic() - t2))
    )
