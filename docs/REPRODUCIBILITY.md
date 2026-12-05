# Experiment protocol

Run the three tasks with `scripts/reproduce_paper.py`, using the commands in the [README](../README.md). Each task writes its configuration, event log and results to the selected output directory.

## Tasks and timing

| Task | Repeats | Timed work |
|---|---|---|
| Materialisation | One warm-up and five measured runs | Input loading, rule evaluation and canonical output |
| Queries | Three fresh sessions | Preparation, first response, batch completion and same-session replay |
| Window maintenance | Three runs per chain | Each update and its corresponding recomputation |

Materialisation workers use one CPU. Process-tree peak PSS is sampled every 20 ms, with a 5 GiB address-space limit. Soufflé compilation and PostgreSQL service startup are recorded separately.

## Answer checks

Answers are compared as canonical intervals, including the predicate, arguments, bounds and endpoint-closure flags. Query answers are checked against the corresponding reference list. Each window update is checked against fresh MeTeoR materialisation and the stored output digest.

The independent example checks recompute indicators from input prices and enumerate temporal paths. Run `stockbench-verify` for the 32-stock example and `python -m stockbench_verify.transfer` for the 64-stock scenario, as shown in the README.

## Results

New runs are written to the selected output directory. The archived readings in `measurements/data/` are used by the [plot and table commands](RESULTS.md).
