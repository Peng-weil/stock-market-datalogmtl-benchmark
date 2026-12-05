
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

COMMIT = "d36ed60daf2fec8adfebf25003f791048e248819"
SOURCE_DIGEST = "04c0af556f16ddfd291ceb128b497603baf5c01b03f89aa3fa913d3d7eb86855"


def package_digest(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.py")):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def check_backend():
    try:
        import meteor_reasoner
    except ImportError as exc:
        raise ValueError("请先按 README 在专用环境内安装固定版本的 MeTeoR") from exc
    if package_digest(Path(meteor_reasoner.__file__).parent) != SOURCE_DIGEST:
        raise ValueError("MeTeoR 源码指纹与本工具验证过的版本不同，请按 README 安装")


def rules_in(folder):
    return [
        line.strip().rstrip(".").replace(" ", "")
        for line in (folder / "program.rules").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith(("%", "#"))
    ]


def signatures(rules):
    heads = {}
    for rule in rules:
        head = rule.split(":-", 1)[0]
        name, variables = head.removesuffix(")").split("(", 1)
        heads.setdefault(name, tuple(variables.split(",")))
    return heads


def materialise(folder, rules, nsteps):
    from meteor_reasoner.utils.parser import parse_str_fact
    from meteor_reasoner.utils.loader import load_program
    from meteor_reasoner.materialization.coalesce import coalescing_d
    from meteor_reasoner.materialization.materialize import materialize

    dataset = defaultdict(lambda: defaultdict(list))
    
    with (folder / "facts.txt").open() as stream:
        for line_num, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                pred, args, interval = parse_str_fact(line.strip())
                dataset[pred][args].append(interval)
            except (ValueError, TypeError, ArithmeticError) as exc:
                raise ValueError(f"{folder.name}/facts.txt:{line_num}: {line.strip()}") from exc
    program = load_program(rules)
    coalescing_d(dataset)
    if not materialize(dataset, program, mode="seminaive", K=4 * nsteps + len(rules) + 8):
        raise ValueError(f"{folder.name}: 未达到不动点，未发布部分答案")
    result = {}
    with (folder / "closure.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("predicate", "arguments", "start", "end", "left_closed", "right_closed"))
        for pred in sorted(signatures(rules)):
            entries = dataset.get(pred, {})
            for args, spans in sorted(
                entries.items(), key=lambda entry: tuple(t.name for t in entry[0])
            ):
                values = tuple(term.name for term in args)
                args_json = json.dumps(values, separators=(",", ":"))
                intervals = []
                for span in sorted(spans, key=lambda v: (v.left_value, v.left_open, v.right_value)):
                    left, right = span.left_value, span.right_value
                    if left != int(left) or right != int(right):
                        raise ValueError("当前交易步协议要求整数端点")
                    lo, hi = not span.left_open, not span.right_open
                    intervals.append((int(left), int(right), lo, hi))
                    writer.writerow(
                        (pred, args_json, int(left), int(right), str(lo).lower(), str(hi).lower())
                    )
                result[pred, values] = intervals
    return result
