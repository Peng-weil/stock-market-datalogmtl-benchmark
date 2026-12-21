
import argparse
from pathlib import Path
from stockbench.engines import nemo, souffle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", choices=("meteor", "nemo", "author", "souffle", "compiled"))
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--runtime", type=Path, help="optional Soufflé usr prefix")
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--translator", type=Path)
    args = parser.parse_args()
    source, dest = args.input.resolve(), args.output.resolve()
    if args.method in ("souffle", "compiled"):
        if args.method == "compiled" and args.binary is None:
            parser.error("compiled execution requires --binary")
        souffle.execute(source, dest, args.binary, executable=args.executable, runtime=args.runtime)
    else:
        route = {"meteor": "meteor", "nemo": "project", "author": "author"}[args.method]
        nemo.run(source, dest, route, executable=args.executable, translator=args.translator)


if __name__ == "__main__":
    main()
