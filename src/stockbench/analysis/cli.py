"""Regenerate experimental plots and CSV summaries from archived measurements."""
import argparse
import json
from pathlib import Path
from stockbench.experiments.io import save, sha

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("figure", "table", "all"))
    parser.add_argument("number", nargs="?", type=int)
    parser.add_argument("--assets", type=Path, default=Path("measurements"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    spec = json.loads((assets / "manifest.json").read_text())
    if args.kind != "all" and str(args.number) not in spec[args.kind + "s"]:
        parser.error("Experimental figures: 3-8; CSV tables: 5-9 and 12")
    if output == assets or assets in output.parents:
        parser.error("Choose an output outside the archived measurements")
    for name, expected in spec["data_sha256"].items():
        if sha(assets / "data" / name) != expected:
            raise ValueError(f"Archived input changed: {name}")
    output.mkdir(parents=True, exist_ok=True)
    generated = []
    if args.kind in ("figure", "all"):
        from .figures import draw
        numbers = sorted(map(int, spec["figures"])) if args.kind == "all" else [args.number]
        for number in numbers:
            draw(number, assets, output)
            generated.append(f"figure-{number}")
    if args.kind in ("table", "all"):
        from .tables import render
        numbers = sorted(map(int, spec["tables"])) if args.kind == "all" else [args.number]
        for number in numbers:
            render(number, assets, output)
            generated.append(f"table-{number}")
    save(output / "generation.json", {
        "assets_sha256": sha(assets / "manifest.json"), "generated": generated,
        "files": {str(p.relative_to(output)): sha(p) for p in sorted(output.rglob("*"))
                  if p.is_file() and p.name != "generation.json"}})

if __name__ == "__main__":
    main()
