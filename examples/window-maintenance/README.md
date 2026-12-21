# Window-maintenance example

The second window removes the initial golden cross and its dependent continuation. Run from the repository root:

```bash
python -m stockbench.experiments.windows \
  --chain examples/window-maintenance/chain.jsonl \
  --program examples/window-maintenance/program.rules \
  --dred-source /path/to/DRedMTL \
  --group cross --stock example --trial 1 --output /path/to/new/window-results
```

Install DRedMTL using the [dependency instructions](../../docs/DEPENDENCIES.md) and replace its path above. Each update is checked against fresh MeTeoR materialisation and the expected output digest.
