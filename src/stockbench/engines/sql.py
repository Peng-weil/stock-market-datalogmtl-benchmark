
from __future__ import annotations
import csv
from dataclasses import dataclass
import json
import re
from typing import NamedTuple
from .intervals import rules as read_rules


class Atom(NamedTuple):
    pred: str
    args: tuple


class Term(NamedTuple):
    op: str
    a: int
    b: int
    left: Atom
    right: Atom | None


@dataclass(frozen=True)
class Clause:
    id: str
    head: Atom
    body: tuple


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def program(path):
    groups = {}
    for index, (head, body, _) in enumerate(read_rules(path), 1):
        converted = tuple(
            Term(
                c.op,
                c.lo,
                c.hi,
                Atom(c.atoms[0].name, c.atoms[0].args),
                Atom(c.atoms[1].name, c.atoms[1].args) if len(c.atoms) == 2 else None,
            )
            for c in body
        )
        groups.setdefault(head.name, []).append(
            Clause(str(index), Atom(head.name, head.args), converted)
        )
    ordered = {}
    while len(ordered) < len(groups):
        added = 0
        for pred, clauses in groups.items():
            if pred in ordered:
                continue
            dependencies = {
                atom.pred
                for rule in clauses
                for term in rule.body
                for atom in (term.left, term.right)
                if atom is not None
            }
            if (dependencies & groups.keys()) <= ordered.keys():
                ordered[pred] = clauses
                added += 1
        if not added:
            raise ValueError("The SQL strategy supports non-recursive programs only")
    return ordered


FACT_LINE = re.compile(r"([A-Za-z]\w*)\(([\w,]+)\)@([\[(])(\d+),(\d+)([\])])")

SETUP = r"""
\set ON_ERROR_STOP on
SET jit=off;
SET statement_timeout='8min';
CREATE TEMP TABLE input_rows(pred text, args jsonb, first_step int, last_step int, bounds text);
\copy input_rows FROM 'edb.csv' WITH (FORMAT csv)
CREATE TEMP TABLE conditions(pred text, args text[], spans nummultirange NOT NULL, PRIMARY KEY(pred,args));
INSERT INTO conditions
SELECT pred, a,range_agg(numrange(first_step,last_step,bounds))
FROM (SELECT *,ARRAY(SELECT jsonb_array_elements_text(args)) AS a FROM input_rows) q
GROUP BY pred,a;
ANALYZE conditions;
CREATE TEMP TABLE questions(id text PRIMARY KEY, pred text, args jsonb, first_step int,last_step int);
\copy questions FROM 'sql_questions.csv' WITH (FORMAT csv)
"""


def args_sql(atom, bindings):
    if not re.fullmatch(r"[A-Za-z]\w*", atom.pred):
        raise ValueError(atom)
    try:
        return "ARRAY[" + ",".join(bindings[var] for var in atom.args) + "]"
    except KeyError as exc:
        raise ValueError(f"规则头变量未绑定: {atom}") from exc


def metric_condition(term, left, right, step):
    k = f"({step})"
    if not term.op:
        return f"{left}.spans @> {k}::numeric"
    if term.right:
        if term.a < 1 or term.op not in ("Since", "Until"):
            raise ValueError(term)
        mark = f"({k}-j)" if term.op == "Since" else f"({k}+j)"
        begin, end = (mark, k) if term.op == "Since" else (k, mark)
        return (
            f"EXISTS (SELECT 1 FROM generate_series({term.a},{term.b}) AS g(j) "
            f"WHERE {right}.spans @> {mark}::numeric AND {left}.spans @> numrange({begin},{end},'()'))"
        )
    if term.op.endswith("minus"):
        lo, hi = f"{k}-{term.b}", f"{k}-{term.a}"
    elif term.op.endswith("plus"):
        lo, hi = f"{k}+{term.a}", f"{k}+{term.b}"
    else:
        raise ValueError(term.op)
    op = "&&" if term.op.startswith("Diamond") else "@>" if term.op.startswith("Box") else None
    if not op:
        raise ValueError(term.op)
    return f"{left}.spans {op} numrange({lo},{hi},'[]')"


def sql_rule(rule, points):
    atoms = [a for t in rule.body for a in (t.left, t.right) if a]
    aliases = {a: "b" + str(i) for i, a in enumerate(dict.fromkeys(atoms))}
    bindings = {}
    joins = []
    
    for atom, alias in aliases.items():
        if not set(atom.args) <= {"X", "S", "W"} or not re.fullmatch(r"[A-Za-z]\w*", atom.pred):
            raise ValueError(atom)
        filters = [f"{alias}.pred='{atom.pred}'"]
        if all(var in bindings for var in atom.args):
            filters.append(f"{alias}.args={args_sql(atom, bindings)}")
        else:
            filters.append(f"cardinality({alias}.args)={len(atom.args)}")
            for position, var in enumerate(atom.args, start=1):
                column = f"{alias}.args[{position}]"
                if var in bindings:
                    filters.append(f"{column}={bindings[var]}")
                else:
                    bindings[var] = column
        if joins:
            joins.append(f"JOIN conditions {alias} ON " + " AND ".join(filters))
        else:
            
            joins.append(
                f"FROM (SELECT * FROM conditions {alias} WHERE "
                + " AND ".join(filters)
                + f") {alias}"
            )
    scope = "\n  ".join(joins)
    if any(t.op for t in rule.body):
        
        anchor = next((t.left for t in rule.body if not t.op and t.left.pred in points), None)
        if anchor is None:
            raise ValueError(f"时态规则缺少经核验的点锚 {rule.id}")
        scope += f"\n  CROSS JOIN LATERAL unnest({aliases[anchor]}.spans) AS witness(piece)"
        step = "lower(witness.piece)::integer"
        tests = [
            metric_condition(t, aliases[t.left], aliases.get(t.right), step)
            for t in rule.body
            if t.op or t.left != anchor
        ]
        expr = f"nummultirange(numrange({step},{step},'[]'))"
        if tests:
            scope += "\n  WHERE " + "\n    AND ".join(tests)
    else:
        
        expr = " * ".join(a + ".spans" for a in aliases.values())
    return (
        f"-- {rule.id}\nWITH pieces AS (\n  SELECT {args_sql(rule.head, bindings)} AS args, {expr} AS span\n  {scope}\n)\n"
        f"INSERT INTO conditions(pred,args,spans)\nSELECT '{rule.head.pred}',args,range_agg(span) FROM pieces\n"
        "WHERE NOT isempty(span) GROUP BY args\nON CONFLICT(pred,args) DO UPDATE SET spans=conditions.spans+EXCLUDED.spans;\n"
    )


def prepare_files(folder, questions, source):
    rules = program(source / "program.rules")
    kinds = {}
    with (
        (folder / "edb.csv").open("w", newline="", encoding="utf-8") as dst,
        (source / "facts.txt").open() as inp,
    ):
        writer = csv.writer(dst, lineterminator="\n")
        for line in inp:
            m = FACT_LINE.fullmatch(line.strip())
            if not m:
                raise ValueError(line)
            p, args, lo, a, b, hi = m.groups()
            kinds.setdefault(p, set()).add(a == b and lo == "[" and hi == "]")
            writer.writerow([p, compact(args.split(",")), a, b, lo + hi])
    if kinds.keys() & rules.keys():
        raise ValueError("SQL 输入包含派生谓词")
    with (folder / "sql_questions.csv").open("w", encoding="utf-8", newline="") as dst:
        w = csv.writer(dst, lineterminator="\n")
        for q in questions:
            w.writerow([q["id"], q["predicate"], q["arguments"], q["start_step"], q["end_step"]])
    points = {p for p, k in kinds.items() if k == {True}}
    parts = ["-- add by weip: 从原输入构造时态区间并独立执行正式查询。\n", SETUP]
    for pred, rs in rules.items():
        for r in rs:
            parts.append(sql_rule(r, points))
        if all(any(not t.op and t.left.pred in points for t in r.body) for r in rs):
            points.add(pred)
    heads = ",".join("'" + p + "'" for p in rules)
    parts.append(f"""
ANALYZE conditions;
CREATE TEMP VIEW sql_answers AS
SELECT q.id,coalesce(c.spans @> numrange(q.first_step,q.last_step,'[]'),false) AS answer,
       CASE WHEN c.spans @> numrange(q.first_step,q.last_step,'[]') THEN 'full'
            WHEN c.spans && numrange(q.first_step,q.last_step,'[]') THEN 'partial' ELSE 'disjoint' END AS overlap
FROM questions q LEFT JOIN conditions c ON c.pred=q.pred AND c.args=ARRAY(SELECT jsonb_array_elements_text(q.args));
CREATE TEMP VIEW target_intervals AS
SELECT pred AS predicate,array_to_json(args) AS arguments,lower(r) AS left,upper(r) AS right,
       NOT lower_inc(r) AS left_open,NOT upper_inc(r) AS right_open
FROM conditions CROSS JOIN LATERAL unnest(spans) AS t(r) WHERE pred IN ({heads});
""")
    parts.append(r"""\copy (SELECT * FROM sql_answers ORDER BY id) TO 'answers.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT * FROM target_intervals ORDER BY predicate,arguments::text,"left","right") TO 'target_intervals.csv' WITH (FORMAT csv, HEADER true)
""")
    (folder / "session.psql").write_text("\n".join(parts))
