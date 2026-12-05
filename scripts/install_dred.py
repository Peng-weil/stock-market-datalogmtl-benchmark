"""Fetch the pinned DRedMTL sources and apply the executable-code patch."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tokenize
from urllib.request import urlopen

from stockbench.experiments.io import event, save, sha

COMMIT = "a2a0960f11b0b9d4ba3bbd85128e644c5576ad7f"
BASE = "https://raw.githubusercontent.com/Horizon12275/DREDmtl-for-DatalogMTL/"

def without_comments(text):
    tokens = [t._replace(string="") if t.type == tokenize.COMMENT else t
              for t in tokenize.generate_tokens(io.StringIO(text).readline)]
    return tokenize.untokenize(tokens)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--patch-dir", type=Path,
                        default=Path(__file__).resolve().parents[1] / "third_party/DRedMTL")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True)
    (root / "code").mkdir()
    spec = json.loads((args.patch_dir / "sources.json").read_text())
    event(root, "download_start", commit=COMMIT)
    for name, record in spec["files"].items():
        url = BASE + COMMIT + "/code/" + name
        with urlopen(url, timeout=90) as response:
            raw = response.read()
        if hashlib.sha256(raw).hexdigest() != record["upstream_sha256"]:
            raise ValueError(f"Upstream source digest differs: {name}")
        (root / "code" / name).write_text(without_comments(raw.decode("utf-8-sig")))
        event(root, "download_finish", file=name, url=url, upstream_sha256=record["upstream_sha256"])
    patch = (args.patch_dir / "attachment.patch").resolve()
    if sha(patch) != spec["patch_sha256"]:
        raise ValueError("The patch differs from its recorded digest")
    subprocess.run(["git", "apply", "--check", str(patch)], cwd=root, check=True)
    subprocess.run(["git", "apply", str(patch)], cwd=root, check=True)
    for name, record in spec["files"].items():
        if sha(root / "code" / name) != record["runtime_sha256"]:
            raise ValueError(f"Patched runtime source differs: {name}")
    save(root / "installation.json", {
        "commit": COMMIT, "patch_sha256": sha(patch),
        "files": {n: sha(root / "code" / n) for n in spec["files"]}})
    event(root, "installation_finish", status="passed")
    print("DRedMTL runtime files verified")

if __name__ == "__main__":
    main()
