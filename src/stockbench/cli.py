
import argparse
import csv
import hashlib
import json
import platform
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from . import backend, layered, recursive
from .market import iso_day, read_market
from .workload import build_queries, write_answers

GROUPS = ("layered", "cross", "drawdown", "tree")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def json_file(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def csv_file(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def windows(market, days, size, stride, unit):
    if size is None:
        yield market, days, None
        return
    if unit == "market":
        for i in range(0, len(days) - size + 1, stride):
            yield market, days[i : i + size], None
        return
    
    for stock in market.stock_id:
        active = [i for i, day in enumerate(days) if day in market.quotes[stock]]
        small = replace(
            market,
            quotes={stock: market.quotes[stock]},
            stock_id={stock: market.stock_id[stock]},
            memberships={stock: market.memberships[stock]},
        )
        for i in range(0, len(active) - size + 1, stride):
            yield small, days[active[i] : active[i + size - 1] + 1], stock


def run(args):
    source, dest = args.input.resolve(strict=True), args.output.resolve()
    if not source.is_dir():
        raise ValueError("输入必须是含行情 CSV 的目录")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError(f"输出目录已含文件，请指定空目录或新目录：{dest}")
    if dest == source or dest in source.parents:
        raise ValueError("输出目录不能覆盖输入位置")
    if (
        args.start > args.end
        or args.stride < 1
        or (args.window_size is not None and args.window_size < 1)
    ):
        raise ValueError("日期须递增，窗口长度和步长须为正整数")
    if args.window_size is None and (args.stride != 1 or args.window_unit == "quotes"):
        raise ValueError("报价窗口或指定步长时需要 --window-size")
    if args.window_unit == "quotes" and "tree" in args.groups:
        raise ValueError("个股报价窗口不适用于跨股树，请指定 --groups layered cross drawdown")
    if len(set(args.groups)) != len(args.groups):
        raise ValueError("不能重复指定同一规则组")
    backend.check_backend()
    data_names = ["quotes.csv", "indices.csv", "memberships.csv"]
    if (source / "suspensions.csv").exists():
        data_names.append("suspensions.csv")
    fingerprints = {name: sha(source / name) for name in data_names}
    market = read_market(source)
    days = [day for day in market.calendar if args.start <= day <= args.end]
    if not days:
        raise ValueError("指定范围内没有市场交易日")
    tree = recursive.fit_tree(market, days[0]) if "tree" in args.groups else None
    dest.parent.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(prefix=".stockbench-", dir=dest.parent) as tmp:
        output = Path(tmp) / "instance"
        output.mkdir()
        identifiers = [
            (kind, raw, encoded)
            for kind, table in (("stock", market.stock_id), ("sector", market.sector_id))
            for raw, encoded in table.items()
        ]
        csv_file(output / "identifiers.csv", ("kind", "raw", "id"), identifiers)
        log = []
        for nth, (view, dates, stock) in enumerate(
            windows(market, days, args.window_size, args.stride, args.window_unit), 1
        ):
            block = output / "windows" / f"{nth:04d}"
            block.mkdir(parents=True)
            csv_file(block / "calendar.csv", ("step", "date"), enumerate(dates))
            window = {
                "window": nth,
                "stock": stock,
                "start": dates[0],
                "end": dates[-1],
                "steps": len(dates),
                "groups": {},
            }
            for name in args.groups:
                group_start = perf_counter()
                group = block / name
                group.mkdir()
                if name == "tree":
                    metrics = recursive.build_tree(view, dates, group, tree=tree)
                else:
                    builder = {
                        "layered": layered.build,
                        "cross": recursive.build_cross,
                        "drawdown": recursive.build_drawdown,
                    }[name]
                    metrics = builder(view, dates, group)
                rules = backend.rules_in(group)
                queries = build_queries(name, view, dates, group, backend.signatures(rules))
                query_hash = sha(group / "queries.csv")
                
                json_file(group / "query_freeze.json", {"sha256": query_hash, "queries": queries})
                closure = backend.materialise(group, rules, len(dates))
                coverage = None
                if name == "drawdown":
                    calendar_index = {day: i for i, day in enumerate(dates)}
                    with (group / "coverage.csv").open(newline="") as stream:
                        coverage = {
                            (view.stock_id[r["stock"]], calendar_index[r["date"]]): r["coverage"]
                            for r in csv.DictReader(stream)
                        }
                positives, unavailable = write_answers(group, closure, coverage)
                if sha(group / "queries.csv") != query_hash:
                    raise ValueError("物化期间查询清单发生变化")
                window["groups"][name] = {
                    "clauses": len(rules),
                    "queries": queries,
                    "true": positives,
                    "false": queries - positives,
                    "unassessable_queries": unavailable,
                    "derived_intervals": sum(map(len, closure.values())),
                    "seconds": round(perf_counter() - group_start, 4),
                    "input": metrics,
                }
            log.append(window)
        if not log:
            raise ValueError("没有满足指定长度的完整窗口")
        if ("suspensions.csv" in data_names) != (
            source / "suspensions.csv"
        ).exists() or fingerprints != {name: sha(source / name) for name in data_names}:
            raise ValueError("运行期间输入文件发生变化")
        artifact_hashes = {
            str(file.relative_to(output)): sha(file)
            for file in sorted(output.rglob("*"))
            if file.is_file()
        }
        module_dir = Path(__file__).parent
        sources = {
            str(p.relative_to(module_dir)): sha(p)
            for p in sorted(module_dir.rglob("*"))
            if p.is_file() and p.suffix in (".py", ".datalogmtl")
        }
        json_file(
            output / "manifest.json",
            {
                "format_version": 1,
                "started_utc": started,
                "python": platform.python_version(),
                "meteor_commit": backend.COMMIT,
                "meteor_source_sha256": backend.SOURCE_DIGEST,
                "generator_files": sources,
                "input_files": fingerprints,
                "arguments": sys.argv[1:],
                "stocks": len(market.stock_id),
                "sectors": len(market.sector_id),
                "windows": log,
                "window_unit": args.window_unit,
                "elapsed_seconds": round(perf_counter() - start, 4),
                "outputs": artifact_hashes,
            },
        )
        output.rename(dest)
    print(f"{dest}: {len(log)} 个窗口，{len(market.stock_id)} 只输入股票；完整清单见 manifest.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    gen = sub.add_parser("generate", help="生成事实、规则、查询及 MeTeoR 参考答案")
    gen.add_argument("--input", required=True, type=Path)
    gen.add_argument("--output", required=True, type=Path)
    gen.add_argument("--start", required=True, type=iso_day)
    gen.add_argument("--end", required=True, type=iso_day)
    gen.add_argument("--window-size", type=int, help="每窗包含的交易步或有效报价数")
    gen.add_argument("--stride", type=int, default=1)
    gen.add_argument("--window-unit", choices=("market", "quotes"), default="market")
    gen.add_argument("--groups", choices=GROUPS, nargs="+", default=list(GROUPS))
    args = parser.parse_args()
    try:
        run(args)
    except (ValueError, OSError, csv.Error, ArithmeticError) as exc:
        parser.exit(2, f"生成失败：{exc}\n")


if __name__ == "__main__":
    main()
