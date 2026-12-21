# 32-stock example

Four fictional sectors and 32 stocks are evaluated from 19 April to 12 May 2032. Earlier observations supply moving-average and correlation history.

`expected.csv` contains 14 independently specified checks. `freeze.json` records the input and builder hashes. Expected output: 2,410 derived intervals and 12,671 query answers.

The [root README](../../README.md) gives the generation and verification commands. To rebuild the raw inputs:

```bash
python examples/synthetic32/make_example.py --output /path/to/new/input
```
