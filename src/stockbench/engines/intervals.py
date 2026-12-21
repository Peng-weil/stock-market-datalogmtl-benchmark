
import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

ATOM = r"([A-Za-z]\w*)\(([\w,]+)\)"
FACT = re.compile(ATOM + r"@(\[|\()(-?\d+),(-?\d+)(\]|\))")
INTERVAL = r"\[(\d+),(\d+)\]"
UNARY = re.compile(r"(Diamondplus|Diamondminus|Boxplus|Boxminus)" + INTERVAL + ATOM)
BINARY = re.compile(ATOM + r"(Since|Until)" + INTERVAL + ATOM)
HEADER = ("predicate", "arguments", "start", "end", "left_closed", "right_closed")


@dataclass(frozen=True)
class Atom:
    name: str
    args: tuple

    @classmethod
    def read(cls, pred, args):
        return cls(pred, tuple(args.split(",")))

    def bind(self, time):
        return f"{self.name}({','.join('?' + x for x in self.args)},{time})"


@dataclass(frozen=True)
class Condition:
    atoms: tuple
    op: str = ""
    lo: int = 0
    hi: int = 0


def condition(text):
    match = re.fullmatch(ATOM, text)
    if match:
        return Condition((Atom.read(*match.groups()),))
    match = UNARY.fullmatch(text)
    if match:
        op, lo, hi, p, args = match.groups()
        atoms = (Atom.read(p, args),)
    else:
        match = BINARY.fullmatch(text)
        if not match:
            raise ValueError(f"不支持的规则前件 {text}")
        p, args, op, lo, hi, q, other = match.groups()
        atoms = (Atom.read(p, args), Atom.read(q, other))
    if not 1 <= int(lo) <= int(hi):
        raise ValueError(f"定稿规则的时间界应为正整数闭区间 {text}")
    return Condition(atoms, op, int(lo), int(hi))


def rules(path):
    parsed = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip().rstrip(".").replace(" ", "")
        if not line or line.startswith(("%", "#")):
            continue
        head, body = line.split(":-")
        match = re.fullmatch(ATOM, head)
        if not match:
            raise ValueError(head)
        
        clauses = re.split(r",(?![^()\[\]]*[\]\)])", body)
        parsed.append((Atom.read(*match.groups()), [condition(c) for c in clauses], line))
    return parsed


def read_facts(path):
    with Path(path).open() as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            match = FACT.fullmatch(line.strip())
            if not match:
                raise ValueError(f"{path}:{number}: {line.strip()}")
            name, args, left, lo, hi, right = match.groups()
            start, end = 2 * int(lo) + (left == "("), 2 * int(hi) - (right == ")")
            if start > end:
                raise ValueError(f"空区间 {line.strip()}")
            yield name, tuple(args.split(",")), start, end


def fact_text(key):
    name, args, start, end = key
    return (
        f"{name}({','.join(args)})@{'(' if start % 2 else '['}{start // 2},"
        f"{(end + 1) // 2}{')' if end % 2 else ']'}"
    )


def read_closure(path):
    records = set()
    with Path(path).open(newline="") as stream:
        for row in csv.DictReader(stream):
            args = tuple(json.loads(row["arguments"]))
            start = 2 * int(row["start"]) + (row["left_closed"].lower() == "false")
            end = 2 * int(row["end"]) - (row["right_closed"].lower() == "false")
            key = row["predicate"], args, start, end
            if key in records or start > end:
                raise ValueError(f"重复或空区间 {key}")
            records.add(key)
    return records


def coalesce(rows):
    result = []
    for name, args, start, end in sorted(rows):
        if result and (name, args) == result[-1][:2] and start <= result[-1][3] + 1:
            old = result[-1]
            result[-1] = (name, args, old[2], max(old[3], end))
        else:
            result.append((name, args, start, end))
    return result


def write_closure(path, rows):
    with Path(path).open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        for name, args, start, end in rows:
            writer.writerow(
                (
                    name,
                    json.dumps(args, separators=(",", ":")),
                    start // 2,
                    (end + 1) // 2,
                    "false" if start % 2 else "true",
                    "false" if end % 2 else "true",
                )
            )
