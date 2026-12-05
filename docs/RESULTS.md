# Experimental Plots and Tables

The commands below export the archived measurements as plots and CSV tables.
Run them from the repository root in the Python environment used for the examples.

```bash
python -m pip install '.[plots]'
REPO="$PWD"
OUT="$(mktemp -d "$HOME/stockbench-results.XXXXXX")"
python scripts/audit_measurements.py --data "$REPO/measurements/data" \
  --output "$OUT/measurement-audit.json"
stockbench-results all --assets "$REPO/measurements" --output "$OUT/results"
```

Plots are written as PDF, SVG and PNG; tables are written as CSV.
To export one display, use its command below.

| Display | Content | Command |
|---|---|---|
| Figure 3 | Cumulative query times | stockbench-results figure 3 --assets measurements --output "$OUT/results" |
| Figure 4 | Materialisation costs by scale | stockbench-results figure 4 --assets measurements --output "$OUT/results" |
| Figure 5 | Window-maintenance costs | stockbench-results figure 5 --assets measurements --output "$OUT/results" |
| Figure 6 | Per-request query latency | stockbench-results figure 6 --assets measurements --output "$OUT/results" |
| Figure 7 | Recursive costs by horizon | stockbench-results figure 7 --assets measurements --output "$OUT/results" |
| Figure 8 | Output-interval changes | stockbench-results figure 8 --assets measurements --output "$OUT/results" |
| Table 5 | First answer, batch and replay | stockbench-results table 5 --assets measurements --output "$OUT/results" |
| Table 6 | Materialisation on 28 stocks | stockbench-results table 6 --assets measurements --output "$OUT/results" |
| Table 7 | Separate compilation costs | stockbench-results table 7 --assets measurements --output "$OUT/results" |
| Table 8 | Window-maintenance costs | stockbench-results table 8 --assets measurements --output "$OUT/results" |
| Table 9 | Independent instance validation | stockbench-results table 9 --assets measurements --output "$OUT/results" |
| Table 12 | Additional 7-/14-stock results | stockbench-results table 12 --assets measurements --output "$OUT/results" |
