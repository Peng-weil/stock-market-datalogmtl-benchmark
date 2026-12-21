
import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def load_table(path):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def save(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        table = csv.DictWriter(stream, fields, lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def change(folder, kind):
    base = folder / "windows/0001"
    paths = {
        "missing_answer": "layered/answers.csv",
        "duplicate_answer": "cross/answers.csv",
        "changed_stock_state": "layered/closure.csv",
        "flipped_other_head": "layered/answers.csv",
        "flipped_gold": "layered/answers.csv",
        "bad_coverage": "drawdown/answers.csv",
        "dangling_input": "layered/adapted_sources.csv",
        "wrong_quote_source": "layered/provenance.csv",
        "invalid_boolean": "tree/answers.csv",
        "duplicate_interval": "drawdown/closure.csv",
    }
    path = base / paths[kind]
    fields, rows = load_table(path)
    if kind == "missing_answer":
        rows.pop(0)
    elif kind in ("duplicate_answer", "duplicate_interval"):
        rows.append(dict(rows[0]))
    elif kind == "changed_stock_state":
        idx = next(i for i, row in enumerate(rows) if row["predicate"] == "HighVolatility")
        rows.pop(idx)
    elif kind in ("flipped_gold", "flipped_other_head"):
        name = "GoldenCross" if kind == "flipped_gold" else "UpTrend"
        row = next(row for row in rows if row["predicate"] == name)
        row["answer"] = "false" if row["answer"] == "true" else "true"
    elif kind == "bad_coverage":
        row = next(r for r in rows if r["coverage"] == "unassessable")
        row["coverage"] = "assessed"
    elif kind == "invalid_boolean":
        row = next(r for r in rows if r["answer"] == "false")
        row["answer"] = "unrecorded"
    elif kind == "dangling_input":
        rows[0]["source_fact_ids"] = "F000000000"
    elif kind == "wrong_quote_source":
        row = next(r for r in rows if r["formula"] == "open")
        refs = json.loads(row["sources"])
        refs[0]["stock"] = "DEMO-02" if refs[0]["stock"] == "DEMO-01" else "DEMO-01"
        row["sources"] = json.dumps(refs)
    save(path, fields, rows)
    
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["outputs"][str(path.relative_to(folder))] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(data, ensure_ascii=False))


def coherent_change(folder, kind):
    
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = folder / "windows/0001"
    stats = manifest["windows"][0]["groups"]

    def write(path, fields, records):
        save(path, fields, records)
        manifest["outputs"][str(path.relative_to(folder))] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()

    if kind.startswith("lost_pair_"):
        group = kind.removeprefix("lost_pair_")
        path = base / group / "queries.csv"
        fields, table = load_table(path)
        lost = table.pop(0)["query_id"]
        write(path, fields, table)
        freeze = path.parent / "query_freeze.json"
        freeze.write_text(
            json.dumps(
                {
                    "sha256": manifest["outputs"][str(path.relative_to(folder))],
                    "queries": len(table),
                }
            )
        )
        manifest["outputs"][str(freeze.relative_to(folder))] = hashlib.sha256(
            freeze.read_bytes()
        ).hexdigest()
        path = base / group / "answers.csv"
        fields, table = load_table(path)
        row = next(r for r in table if r["query_id"] == lost)
        table.remove(row)
        write(path, fields, table)
        stats[group]["queries"] -= 1
        stats[group][row["answer"]] -= 1
        stats[group]["unassessable_queries"] -= int(row.get("coverage") == "unassessable")
    elif kind == "coherent_closure":
        path = base / "layered" / "closure.csv"
        fields, table = load_table(path)
        row = next(r for r in table if r["predicate"] == "HighVolatility")
        table.remove(row)
        write(path, fields, table)
        stats["layered"]["derived_intervals"] -= 1
        path = path.parent / "answers.csv"
        fields, table = load_table(path)
        for r in table:
            if (
                r["predicate"] == row["predicate"]
                and r["arguments"] == row["arguments"]
                and r["answer"] == "true"
            ):
                r["answer"] = "false"
                stats["layered"]["true"] -= 1
                stats["layered"]["false"] += 1
        write(path, fields, table)
    elif kind == "recursive_source_stock":
        path = base / "cross" / "provenance.csv"
        fields, table = load_table(path)
        table[0]["stock"] = "DEMO-02" if table[0]["stock"] == "DEMO-01" else "DEMO-01"
        write(path, fields, table)
    else:
        path = base / "tree" / "correlations.csv"
        fields, table = load_table(path)
        table[0]["correlation"] = "0.5"
        write(path, fields, table)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--extended", action="store_true", help="另测题答一起遗漏及自洽的错误结论")
    args = parser.parse_args()
    kinds = (
        "unchanged",
        "flipped_gold",
        "missing_answer",
        "duplicate_answer",
        "changed_stock_state",
        "flipped_other_head",
        "bad_coverage",
        "dangling_input",
        "wrong_quote_source",
        "invalid_boolean",
        "duplicate_interval",
    )
    extra = (
        "lost_pair_layered",
        "lost_pair_cross",
        "lost_pair_drawdown",
        "lost_pair_tree",
        "coherent_closure",
        "recursive_source_stock",
        "wrong_correlation",
    )
    if args.extended:
        kinds += extra
    results = []
    for kind in kinds:
        with tempfile.TemporaryDirectory(prefix="stockbench-control-") as tmp:
            folder = Path(tmp) / "output"
            shutil.copytree(args.reference, folder)
            if kind in extra:
                coherent_change(folder, kind)
            elif kind != "unchanged":
                change(folder, kind)
            cmd = [
                sys.executable,
                "-m",
                "stockbench_verify",
                "--input",
                str(args.input.resolve()),
                "--output",
                str(folder),
            ]
            run = subprocess.run(cmd, capture_output=True, text=True)
            expected = "accept" if kind == "unchanged" else "reject"
            observed = "accept" if run.returncode == 0 else "reject"
            reason = run.stderr.strip().splitlines()[-1] if run.stderr.strip() else ""
            results.append(
                {
                    "case": kind,
                    "expected": expected,
                    "observed": observed,
                    "as_expected": expected == observed,
                    "diagnostic": reason,
                }
            )
    passed = all(r["as_expected"] for r in results)
    report = {
        "passed": passed,
        "cases": results,
        "controls": len(kinds) - 1,
        "detected": sum(r["observed"] == "reject" for r in results[1:]),
    }
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(
        f"{report['detected']}/{report['controls']} errors detected; unchanged {results[0]['observed']}"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
