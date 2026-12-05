# A-share inputs

The configuration contains 30 stocks, six CSI sector indices and 35 stock–sector pairs. Downloads use AKShare 1.18.64: Sina forward-adjusted stock prices and CSI index closing levels.

Run the commands from the repository root after the [README installation](../README.md). `REPO` and `OUT` refer to the repository and results directories defined there.

## Download

```bash
python -m pip install '.[market-data]'
python scripts/fetch_a_share.py --memberships configs/a-share/memberships.csv \
  --indices configs/a-share/indices.csv --start 20210104 --end 20251231 \
  --output "$OUT/acquisition"
```

Normalised input files are written to `$OUT/acquisition/input`.

## Build the experiment inputs

```bash
python -B -m stockbench.paper_inputs \
  --input "$OUT/acquisition/input" --output "$OUT/paper-inputs" \
  --plan "$REPO/configs/a-share/paper-plan.json" \
  --questions "$REPO/configs/a-share/questions192.csv" \
  --suspensions "$REPO/configs/a-share/suspensions.toml" --workers 2
```

Use a new output directory. This creates 36 materialisation configurations, 192 queries and 151 window chains, with reference answers computed from the supplied observations.

| Configuration | Contents |
|---|---|
| `paper-plan.json` | Stock groups, observation periods and window settings |
| `questions192.csv` | The query list |
| `suspensions.toml` | Documented suspension periods |

Use `--phase materialisation` or `--phase windows` to build one part. For installation checks, `--smoke` builds six 1Y cases and six short window chains. Query experiments use the full build.

## Import local observations

```bash
python -m stockbench.import_market --stocks-dir /path/to/stocks \
  --indices-dir /path/to/sector_indices --memberships configs/a-share/memberships.csv \
  --indices configs/a-share/indices.csv --output "$OUT/imported-input"
```

Replace the two source paths with your stock and index directories. Include earlier observations for moving averages and tree calibration. Use `$OUT/imported-input` as `--input` in the build command above.
