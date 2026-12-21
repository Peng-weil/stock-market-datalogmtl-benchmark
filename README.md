# Stock Market DatalogMTL Benchmark

A benchmark for DatalogMTL reasoning over daily stock data and stock–sector relationships. It provides temporal facts with construction provenance, 52 non-recursive and recursive rules, an instance generator and experiment scripts.

## Files

| Directory | Contents |
|---|---|
| `src/stockbench/` | Fact construction, rule programs and experiment drivers |
| `src/stockbench_verify/` | Independent answer checks |
| `examples/` | Synthetic 32-stock and 64-stock examples |
| `configs/a-share/` | Stock–sector assignments, index configuration and query set |
| `verification/cases/` | Rule and temporal-operator test cases |
| `measurements/` | Experiment readings |
| `scripts/` | Installation and reproduction scripts |
| `tests/` | Unit tests |
| `docs/` | Input formats and usage guides |

## Reproduction

### Install

Use Ubuntu, Python 3.11 or later, and Git.

```bash
git clone https://github.com/Peng-weil/stock-market-datalogmtl-benchmark.git
cd stock-market-datalogmtl-benchmark
python3 -m venv .venv
. .venv/bin/activate
python -m pip install '.[plots,market-data]'

REPO="$PWD"
OUT="$(mktemp -d "$HOME/stockbench-results.XXXXXX")"
mkdir -p "$OUT/dependencies"
git clone https://github.com/Horizon12275/MeTeoR.git "$OUT/dependencies/MeTeoR"
git -C "$OUT/dependencies/MeTeoR" checkout d36ed60daf2fec8adfebf25003f791048e248819
python scripts/install_meteor.py "$OUT/dependencies/MeTeoR"
```

### Run the examples

Generate and verify the 32-stock example:

```bash
stockbench generate --input "$REPO/examples/synthetic32/input" \
  --start 2032-04-19 --end 2032-05-12 --output "$OUT/synthetic32"
stockbench-verify --input "$REPO/examples/synthetic32/input" --output "$OUT/synthetic32"
```

The example produces 2,410 derived intervals and 12,671 query answers.

Run the tests and the 64-stock example:

```bash
python -m unittest discover -s tests -v
python -m stockbench_verify.transfer --plan "$REPO/examples/synthetic64/plan.json" \
  --output "$OUT/synthetic64"
```

### Prepare the A-share inputs

```bash
python scripts/fetch_a_share.py --memberships configs/a-share/memberships.csv \
  --indices configs/a-share/indices.csv --start 20210104 --end 20251231 \
  --output "$OUT/acquisition"
python -B -m stockbench.paper_inputs --input "$OUT/acquisition/input" \
  --output "$OUT/paper-inputs" --plan "$REPO/configs/a-share/paper-plan.json" \
  --questions "$REPO/configs/a-share/questions192.csv" \
  --suspensions "$REPO/configs/a-share/suspensions.toml" --workers 2
```

### Run the experiments

Install the comparison engines using [the dependency instructions](docs/DEPENDENCIES.md), then replace the executable paths below with your installations.

```bash
python scripts/install_dred.py --output "$OUT/dependencies/DRedMTL"
python scripts/reproduce_paper.py materialisation --inputs "$OUT/paper-inputs" \
  --output "$OUT/materialisation" --methods meteor nemo souffle compiled \
  --nemo /path/to/nmo --souffle /path/to/souffle --runtime /path/to/souffle/usr
python scripts/reproduce_paper.py queries --inputs "$OUT/paper-inputs" \
  --output "$OUT/queries" --strategies full magic postgresql \
  --dmt /path/to/DMT --postgres-bin /path/to/postgresql/bin
python scripts/reproduce_paper.py windows --inputs "$OUT/paper-inputs" \
  --output "$OUT/windows" --dred-source "$OUT/dependencies/DRedMTL"
```
