
import argparse
import csv
from datetime import datetime, timezone
import importlib.metadata
from pathlib import Path
import sys

from stockbench.experiments.io import event, save, sha
from stockbench.import_market import convert, rows


def write_frame(path, frame, mapping):
    
    columns = set(frame.columns)
    if frame.empty or not set(mapping.values()) <= columns:
        raise ValueError(f"Provider returned empty or incompatible data: {sorted(columns)}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(mapping)
        for record in frame.to_dict("records"):
            values = [record[field] for field in mapping.values()]
            values[0] = values[0].isoformat()[:10]
            writer.writerow(values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memberships", type=Path, required=True)
    parser.add_argument("--indices", type=Path, required=True)
    parser.add_argument("--start", default="20210104")
    parser.add_argument("--end", default="20251231")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if importlib.metadata.version("akshare") != "1.18.64":
        parser.error("Install the recorded AKShare 1.18.64 version")
    import akshare as ak

    out = args.output.resolve()
    out.mkdir(parents=True)
    (out / "stocks").mkdir()
    (out / "indices").mkdir()
    event(
        out,
        "acquisition_start",
        command=sys.argv,
        stock_source="sina",
        adjust="qfq",
        index_source="csindex",
        start=args.start,
        end=args.end,
        akshare="1.18.64",
    )
    files = {}
    for stock in sorted({r["stock_code"] for r in rows(args.memberships)}):
        if stock.startswith(("6", "9")):
            symbol = "sh" + stock
        elif stock.startswith(("0", "2", "3")):
            symbol = "sz" + stock
        else:
            raise ValueError(f"Unsupported exchange symbol: {stock}")
        event(out, "request_start", provider="sina", symbol=symbol)
        frame = ak.stock_zh_a_daily(
            symbol=symbol, start_date=args.start, end_date=args.end, adjust="qfq"
        )
        dest = out / "stocks" / (stock + ".csv")
        write_frame(
            dest, frame, {key: key for key in ("date", "open", "high", "low", "close", "volume")}
        )
        files[str(dest.relative_to(out))] = sha(dest)
        event(
            out, "request_end", file=str(dest.relative_to(out)), sha256=sha(dest), rows=len(frame)
        )
    for index in rows(args.indices):
        code = index["index_code"]
        event(out, "request_start", provider="csindex", symbol=code)
        frame = ak.stock_zh_index_hist_csindex(
            symbol=code, start_date=args.start, end_date=args.end
        )
        dest = out / "indices" / (code + ".csv")
        write_frame(dest, frame, {"date": "日期", "close": "收盘"})
        files[str(dest.relative_to(out))] = sha(dest)
        event(
            out, "request_end", file=str(dest.relative_to(out)), sha256=sha(dest), rows=len(frame)
        )
    convert(out / "stocks", out / "indices", args.memberships, args.indices, out / "input")
    save(
        out / "acquisition.json",
        {
            "files": files,
            "acquired_utc": datetime.now(timezone.utc).isoformat(),
            "note": "New source download. Historical forward adjustment may change; compare to frozen hashes before treating as paper inputs.",
        },
    )
    event(out, "acquisition_end", status="passed")


if __name__ == "__main__":
    main()
