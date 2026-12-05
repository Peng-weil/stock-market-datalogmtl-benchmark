
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile

from .market import read_market
from .experiments.io import sha


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_file(path, fields, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def convert(stocks_dir, indices_dir, memberships, index_config, output, suspensions=None):
    assignments = rows(memberships)
    indices = rows(index_config)
    stocks = sorted({r["stock_code"] for r in assignments})
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    sources = {}
    with tempfile.TemporaryDirectory(prefix=".stockbench-import-", dir=output.parent) as temp:
        folder = Path(temp) / "input"
        folder.mkdir()
        quotes, series = [], []
        for stock in stocks:
            path = stocks_dir / (stock + ".csv")
            sources["stocks/" + path.name] = sha(path)
            for row in rows(path):
                quotes.append(
                    {
                        "stock": stock,
                        **{
                            name: row[name]
                            for name in ("date", "open", "high", "low", "close", "volume")
                        },
                    }
                )
        for entry in indices:
            path = indices_dir / (entry["index_code"] + ".csv")
            sources["indices/" + path.name] = sha(path)
            series.extend(
                {"sector": entry["sector_name"], "date": row["date"], "close": row["close"]}
                for row in rows(path)
            )
        csv_file(
            folder / "quotes.csv",
            ("stock", "date", "open", "high", "low", "close", "volume"),
            quotes,
        )
        csv_file(folder / "indices.csv", ("sector", "date", "close"), series)
        csv_file(
            folder / "memberships.csv",
            ("stock", "sector"),
            ({"stock": r["stock_code"], "sector": r["sector"]} for r in assignments),
        )
        if suspensions is not None:
            csv_file(folder / "suspensions.csv", ("stock", "date"), rows(suspensions))
            sources["suspensions.csv"] = sha(suspensions)
        data = read_market(folder)
        manifest = {
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "sources": sources,
            "memberships_sha256": sha(memberships),
            "indices_config_sha256": sha(index_config),
            "stocks": len(data.quotes),
            "sectors": len(data.indices),
            "policy": "explicit supplied inputs; no interpolation or provider fallback",
        }
        (folder / "import.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
        folder.rename(output)
    print(f"Imported {len(data.quotes)} stocks and {len(data.indices)} indices into {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stocks-dir", "indices-dir", "memberships", "indices", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--suspensions", type=Path)
    args = parser.parse_args()
    convert(
        args.stocks_dir,
        args.indices_dir,
        args.memberships,
        args.indices,
        args.output.resolve(),
        args.suspensions,
    )


if __name__ == "__main__":
    main()
