# 64-stock example

`plan.json` specifies 64 fictional stocks, five sectors and 12 evaluation steps. Checks cover answers from raw observations, identifier changes, price scaling, row order, quotation gaps, suspensions, tree calibration and moving windows.

Run from the repository root:

```bash
python -m stockbench_verify.transfer --plan examples/synthetic64/plan.json \
  --output /path/to/new/results
```

Expected output for the base instance: 5,149 derived intervals and 24,710 query answers.
