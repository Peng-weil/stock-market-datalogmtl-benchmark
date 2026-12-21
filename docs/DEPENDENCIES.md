# Dependencies

Install the engines from the repositories linked below at the recorded versions. The MeTeoR installer checks its source package before installation.

| Component | Version |
|---|---|
| Python | 3.12; minimum 3.11 |
| [MeTeoR](https://github.com/Horizon12275/MeTeoR) | `d36ed60daf2fec8adfebf25003f791048e248819` |
| [Nemo](https://github.com/knowsys/nemo) | 0.7.1 |
| [Soufflé](https://github.com/souffle-lang/souffle) | 2.5 |
| [PostgreSQL](https://www.postgresql.org/) | 17.10 |
| [Magic Sets DMT](https://github.com/RoyalRaisins/Magic-Sets-for-DatalogMTL) | `0559597a4fd51ccbd212f73e56c855fbddbeab06` |
| [DRedMTL](https://github.com/Horizon12275/DREDmtl-for-DatalogMTL) | `a2a0960f11b0b9d4ba3bbd85128e644c5576ad7f` with the project patch |
| [KR author script](https://github.com/MathijsvN/DatalogMTL_Embedding_Experiments) (optional) | `75fd20e11b6e6daadf57f4587415c30cc4cccef2` |
| Plotting | Matplotlib 3.9.2; NumPy 1.26.4 |
| Market-data download | AKShare 1.18.64 |

## Nemo and Soufflé

`src/stockbench/engines/cells.py` rewrites DatalogMTL rules into Datalog for Nemo; the Soufflé adapter uses the same temporal relations. The method follows [Embedding DatalogMTL into Datalog](https://proceedings.kr.org/2026/73/kr2026-0073-van-noort-et-al.pdf). Optional method `author` runs that paper's original script, supplied with `--translator`.

Compiled Soufflé runs need `souffle-compile.py`, development headers, link libraries and a C++ compiler. For a local installation, pass its `usr` prefix with `--runtime`.

## Magic Sets

Build `DMT` from the upstream `DatalogMTL-MagicSet-Transformer` directory and pass the executable path with `--dmt`.

## DRedMTL

The installer downloads the recorded source and applies the patch in `third_party/DRedMTL/`.

```bash
python scripts/install_dred.py --output "$OUT/dependencies/DRedMTL"
```

Pass this directory with `--dred-source` when running window maintenance.
