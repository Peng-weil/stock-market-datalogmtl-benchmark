
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .nemo import prepare
from .intervals import coalesce, rules, write_closure

INPUT = re.compile(r'@import (\w+) :- csv \{ resource="([\w.]+)"(?:, format=\(([\w,]+)\))? \} \.')
VAR = re.compile(r"\?([A-Za-z]\w*)")
ATOM = re.compile(r"([A-Za-z]\w*)\((\?\w+(?:,\?\w+)*)\)")


def environment(runtime=None):
    env = dict(
        os.environ,
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        RAYON_NUM_THREADS="1",
        PYTHONHASHSEED="0",
        PYTHONDONTWRITEBYTECODE="1",
    )
    if runtime is not None:
        usr = Path(runtime)
        for key, paths in (
            ("PATH", [usr / "bin"]),
            ("LD_LIBRARY_PATH", [usr / "lib/x86_64-linux-gnu"]),
            ("LIBRARY_PATH", [usr / "lib/x86_64-linux-gnu"]),
            ("CPLUS_INCLUDE_PATH", [usr / "include", usr / "include/x86_64-linux-gnu"]),
        ):
            env[key] = os.pathsep.join(
                [*(str(p) for p in paths), *([env[key]] if env.get(key) else [])]
            )
    return env


def adapt(source, work):
    program = rules(source / "program.rules")
    
    heads = prepare(source, work, "project", program)
    arity, inputs, clauses = {}, {}, []
    for line in (work / "program.rls").read_text(encoding="utf-8").splitlines():
        if line.startswith("@import"):
            form = INPUT.fullmatch(line)
            if not form:
                raise ValueError("未识别输入声明 " + line)
            name, filename, types = form.groups()
            arity[name] = len(types.split(",")) if types else 1
            inputs[name] = filename
        elif line.startswith("@export") or line.startswith("%") or not line.strip():
            continue
        else:
            for name, args in ATOM.findall(line):
                size = len(args.split(","))
                if arity.setdefault(name, size) != size:
                    raise ValueError("关系元数冲突 " + name)
            if not ATOM.match(line) or not line.endswith(".") or " :- " not in line:
                raise ValueError("未识别规则 " + line)
            clauses.append(VAR.sub(r"\1", line))
    dl = ["// add by weip: 同一时态单元程序的 Soufflé 关系、文件接口和规则。"]
    for name, size in sorted(arity.items()):
        fields = [f"k{i}:symbol" for i in range(size - 1)] + ["step:number"]
        dl.append(f".decl {name}({', '.join(fields)})")
    for name, filename in sorted(inputs.items()):
        dl.append(f'.input {name}(IO=file, filename="{filename}", delimiter=",")')
    for name in sorted(heads):
        dl.append(f".output {name}")
    (work / "program.dl").write_text("\n".join(dl + clauses) + "\n")
    return {name: arity[name] - 1 for name in heads}


def exported(raw, outputs):
    for pred, nargs in sorted(outputs.items()):
        
        with (raw / (pred + ".csv")).open(newline="") as stream:
            for row in csv.reader(stream, delimiter="\t"):
                if len(row) != nargs + 1:
                    raise ValueError((pred, row))
                instant = int(row[-1])
                yield pred, tuple(row[:-1]), instant, instant


def execute(source, dest, binary=None, *, executable=None, runtime=None):
    import hashlib

    dest.mkdir(parents=True)
    head_types = adapt(source, dest)
    raw = dest / "raw"
    raw.mkdir()
    if binary:
        actual = hashlib.sha256((dest / "program.dl").read_bytes()).hexdigest()
        if actual != binary.with_suffix(".sha256").read_text(encoding="utf-8").strip():
            raise ValueError("可执行文件的规则与当前规则不同")
        cmd = [str(binary), "-j", "1", "-F", str(dest), "-D", str(raw)]
    else:
        if executable is None:
            raise ValueError("Soufflé executable is required")
        cmd = [
            str(executable),
            "-j",
            "1",
            "-F",
            str(dest),
            "-D",
            str(raw),
            str(dest / "program.dl"),
        ]
    (dest / "engine_command.json").write_text(json.dumps(cmd) + "\n")
    with (dest / "engine.log").open("w") as log:
        proc = subprocess.run(
            cmd, cwd=dest, env=environment(runtime), stdout=log, stderr=subprocess.STDOUT
        )
    if proc.returncode:
        print((dest / "engine.log").read_text(encoding="utf-8")[-2400:], file=sys.stderr)
        raise RuntimeError(("Soufflé 退出", proc.returncode))
    write_closure(dest / "closure.csv", coalesce(exported(raw, head_types)))
