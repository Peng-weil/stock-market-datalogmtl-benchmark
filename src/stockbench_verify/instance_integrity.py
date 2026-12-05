
import hashlib
import json
import re
from collections import defaultdict
from fractions import Fraction

from .layered_reference import ensure, key, rows, symbol


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unique(records, get_key, label):
    result = {}
    for row in records:
        value = get_key(row)
        ensure(value not in result, f"{label}: duplicate {value}")
        result[value] = row
    return result


def check_manifest(folder, output, raw):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    inputs = {"quotes.csv", "indices.csv", "memberships.csv"}
    if (folder / "suspensions.csv").exists():
        inputs.add("suspensions.csv")
    ensure(
        {p: digest(folder / p) for p in inputs} == manifest["input_files"],
        "input file inventory/digest",
    )
    files = {
        str(p.relative_to(output)): digest(p)
        for p in output.rglob("*")
        if p.is_file() and p != output / "manifest.json"
    }
    ensure(files == manifest["outputs"], "output file inventory/digest")
    ids = unique(rows(output / "identifiers.csv"), lambda r: (r["kind"], r["raw"]), "identifiers")
    expected = {("stock", s): symbol(s, "S") for s in raw.quotes}
    expected.update({("sector", s): symbol(s, "I") for s in raw.indices})
    ensure({k: r["id"] for k, r in ids.items()} == expected, "stock or sector identifiers")
    return manifest


def coverage(raw, stocks, dates, folder):
    expected = {}
    by_id = {}
    for stock in stocks:
        known = True
        for t, day in enumerate(dates):
            observation = (
                "quoted"
                if day in raw.quotes[stock]
                else ("suspended" if (stock, day) in raw.suspended else "unknown")
            )
            known = known and observation != "unknown"
            status = "assessed" if known else "unassessable"
            expected[stock, day] = status, observation
            by_id[symbol(stock, "S"), t] = status
    actual = unique(rows(folder / "coverage.csv"), lambda r: (r["stock"], r["date"]), "coverage")
    ensure(
        {k: (r["coverage"], r["observation"]) for k, r in actual.items()} == expected,
        "raw coverage: stock/date",
    )
    return by_id


def check_workload(folder, stats, dates, validity=None):
    questions = unique(rows(folder / "queries.csv"), lambda r: r["query_id"], "questions")
    answers = unique(rows(folder / "answers.csv"), lambda r: r["query_id"], "answers")
    ensure(answers.keys() == questions.keys(), f"{folder.name}: questions/answers differ")
    freeze = json.loads((folder / "query_freeze.json").read_text(encoding="utf-8"))
    ensure(
        freeze == {"sha256": digest(folder / "queries.csv"), "queries": len(questions)},
        "query freeze",
    )
    spans = defaultdict(set)
    for row in rows(folder / "closure.csv"):
        lo, hi = int(row["start"]), int(row["end"])
        left, right = row["left_closed"], row["right_closed"]
        ensure(
            left in {"true", "false"} and right in {"true", "false"} and 0 <= lo <= hi < len(dates),
            "interval bounds",
        )
        ensure(lo != hi or left == right == "true", "empty interval")
        span = (lo, hi, left == "true", right == "true")
        bucket = spans[key(row)]
        ensure(span not in bucket, f"{folder.name}: duplicate interval {key(row)}")
        bucket.add(span)
    ground = set()
    positives = unknown = 0
    for qid, q in questions.items():
        r = answers[qid]
        ensure(all(r[k] == v for k, v in q.items()), f"question binding differs: {qid}")
        lo, hi = int(q["start"]), int(q["end"])
        ensure(0 <= lo <= hi < len(dates), f"question range: {qid}")
        instance = (*key(q), lo, hi)
        ensure(instance not in ground, "duplicate ground question")
        ground.add(instance)
        truth = any(
            (a < lo or a == lo and lc) and (hi < b or hi == b and rc)
            for a, b, lc, rc in spans[key(q)]
        )
        ensure(r["answer"] == str(truth).lower(), f"{folder.name}: answer/closure mismatch {qid}")
        positives += truth
        if validity is not None:
            status = validity[key(q)[1][0], lo]
            ensure(r["coverage"] == status, f"raw coverage of answer {qid}")
            unknown += status == "unassessable"
    counts = dict(
        queries=len(answers),
        true=positives,
        false=len(answers) - positives,
        unassessable_queries=unknown,
        derived_intervals=sum(map(len, spans.values())),
    )
    ensure(all(stats[k] == v for k, v in counts.items()), f"{folder.name}: manifest counts")
    return counts


RAW_FIELDS = {
    "OpenPrice": "open",
    "HighPrice": "high",
    "LowPrice": "low",
    "ClosePrice": "close",
    "Volume": "volume",
}


def check_provenance(raw, dates, folder):
    facts = (folder / "facts.txt").read_text(encoding="utf-8").splitlines()
    ensure(len(facts) == len(set(facts)), "duplicate input atoms")
    if folder.name != "layered":
        sources = unique(rows(folder / "provenance.csv"), lambda r: r["fact"], "recursive sources")
        ensure(set(facts) == sources.keys(), "recursive provenance inventory")
        edges = (
            {frozenset((r["left"], r["right"])) for r in rows(folder / "tree.csv")}
            if folder.name == "tree"
            else set()
        )
        for fact, r in sources.items():
            s, a, b = r["stock"], r["from_date"], r["to_date"]
            ensure(
                s in raw.quotes and a in raw.calendar and b in raw.calendar and a <= b,
                "recursive source/date",
            )
            name, tail = fact.split("(", 1)
            parameters, interval = tail.split(")@", 1)
            arguments = parameters.split(",")
            sid = symbol(s, "S")
            left, right = map(int, interval[1:-1].split(","))
            if name in {"CloseAt", "SuspendedStep"}:
                ensure(arguments[0].startswith("k" + sid + "_"), f"wrong step/source stock {fact}")
            elif name == "QueryAnchor":
                ensure(
                    arguments[1] == sid and arguments[0] == "e" + sid + "D" + b.replace("-", ""),
                    f"wrong anchor/source stock {fact}",
                )
            else:
                ensure(arguments[0] == sid, f"wrong recursive source stock {fact}")
            if r["source"] == "tree.csv":
                ensure(arguments[1] == symbol(r["other_stock"], "S"), "wrong recorded neighbour")
                ensure(frozenset((s, r["other_stock"])) in edges and b < dates[0], "edge source")
            elif r["source"] == "quotes.csv":
                ensure(a in raw.quotes[s] and b in raw.quotes[s], "recursive quote dates")
                ensure(b == dates[right], "source end differs from evaluation date")
                if name.startswith("MA5"):
                    history = sorted(d for d in raw.quotes[s] if a <= d <= b)
                    ensure(len(history) == 20, "mean direction source requires 20 quoted closes")
                    prices = [Fraction(raw.quotes[s][d]["close"]) for d in history]
                    diff = 4 * sum(prices[-5:]) - sum(prices)
                    ensure(
                        diff != 0 and (diff > 0) == (name == "MA5AboveMA20"),
                        "wrong mean direction source",
                    )
                if name in {"StockDrop", "QueryAnchor"}:
                    ensure(
                        a == raw.prior[b]
                        and Fraction(raw.quotes[s][b]["close"]) * 100
                        <= Fraction(raw.quotes[s][a]["close"]) * 98,
                        "source does not support the recorded drop",
                    )
                if r["witness_date"]:
                    ensure(r["witness_date"] in raw.quotes[s], "drawdown witness")
            elif r["source"] == "suspensions.csv":
                ensure((s, a) in raw.suspended and a == b, "suspension source")
            else:
                ensure(
                    r["source"] == "coverage.csv" and fact.startswith("FirstCloseInWindow("),
                    "unknown source",
                )
        return {"raw_linked_atoms": len(facts)}
    numeric = unique(rows(folder / "numeric_facts.csv"), lambda r: r["fact_id"], "numeric facts")
    sources = unique(rows(folder / "provenance.csv"), lambda r: r["fact_id"], "numeric sources")
    ensure(numeric.keys() == sources.keys(), "numeric sources inventory")
    for fid, v in numeric.items():
        predicate, entity, sector = v["predicate"], v["entity"], v["sector"]
        refs = json.loads(sources[fid]["sources"])
        ensure(bool(refs), f"empty source {fid}")
        for ref in refs:
            file = ref["file"]
            if file == "memberships.csv":
                ensure(
                    (ref["stock"], ref["sector"]) == (entity, sector)
                    and sector in raw.links[entity],
                    f"membership source {fid}",
                )
                continue
            a, b = ref["start"], ref["end"]
            ensure(a <= b and a in raw.calendar and b in raw.calendar, f"source dates {fid}")
            if file == "quotes.csv":
                ensure(ref["stock"] == entity and entity in raw.quotes, f"wrong source stock {fid}")
                ensure(
                    b in raw.quotes[entity]
                    and (a in raw.quotes[entity] or predicate == "WindowVolatility"),
                    f"source quote missing {fid}",
                )
                if predicate in RAW_FIELDS:
                    field = RAW_FIELDS[predicate]
                    ensure(
                        a == b == v["time_start"] == v["time_end"]
                        and ref["column"] == field
                        and Fraction(raw.quotes[entity][a][field]) == Fraction(v["value"]),
                        f"raw value {fid}",
                    )
            else:
                ensure(file == "indices.csv", f"unknown source {file}")
                if ref["column"] == "date":
                    ensure(predicate == "WindowVolatility", "unexpected date source")
                else:
                    ensure(
                        ref["sector"] == sector
                        and a in raw.indices[sector]
                        and b in raw.indices[sector],
                        f"index source {fid}",
                    )
    adapted = unique(rows(folder / "adapted_sources.csv"), lambda r: r["atom"], "adapted sources")
    ensure(set(facts) == adapted.keys(), "adapted sources inventory")
    for atom, r in adapted.items():
        predicate, args, lo, hi, bracket = re.fullmatch(
            r"([A-Za-z0-9_]+)\(([^)]+)\)@\[(\d+),(\d+)([)\]])", atom
        ).groups()
        ids = r["source_fact_ids"].split()
        ensure(ids and all(fid in numeric for fid in ids), f"dangling numeric source: {atom}")
        bound = args.split(",")
        source_rows = [numeric[fid] for fid in ids]
        primitive = predicate.removesuffix("Step").split("_")[0]
        relevant = [v for v in source_rows if v["predicate"] == primitive]
        ensure(relevant, f"wrong source predicate {atom}")
        if primitive == "SectorReturn":
            v = relevant[0]
            ensure(
                symbol(v["entity"], "I") == bound[0]
                and any(
                    x["predicate"] == "BelongsToSector"
                    and x["sector"] == v["entity"]
                    and x["window_id"] == bound[-1]
                    for x in source_rows
                ),
                f"sector projection {atom}",
            )
        else:
            ensure(
                all(
                    symbol(v["entity"], "S") == bound[0] and v["window_id"] == bound[-1]
                    for v in relevant
                ),
                f"stock/window source {atom}",
            )
            if len(bound) == 3:
                ensure(
                    all(symbol(v["sector"], "I") == bound[1] for v in relevant),
                    f"sector binding {atom}",
                )
        if bracket == ")":
            ensure(
                [v["time_start"] for v in relevant] == dates[int(lo) : int(hi)],
                f"step sources {atom}",
            )
        else:
            ensure(
                any(
                    v["time_start"] == dates[int(lo)] and v["time_end"] == dates[int(hi)]
                    for v in relevant
                ),
                f"atom dates {atom}",
            )
    return {"numeric_sources": len(numeric), "raw_linked_atoms": len(adapted)}
