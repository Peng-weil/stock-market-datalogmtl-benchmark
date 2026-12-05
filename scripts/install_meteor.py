
"""Usage: python scripts/install_meteor.py /path/to/MeTeoR"""

import argparse
import shutil
import sys
import sysconfig
import tempfile
from pathlib import Path

from stockbench.backend import SOURCE_DIGEST, package_digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="已解压的固定版本源码目录")
    root = parser.parse_args().source
    if sys.prefix == sys.base_prefix:
        parser.error("请先建立独立 venv 并使用其中的 Python")
    source = root / "meteor_reasoner"
    if not source.is_dir() or package_digest(source) != SOURCE_DIGEST:
        parser.error("源码版本不符，请核对 README 所列版本")
    target = Path(sysconfig.get_path("purelib")) / "meteor_reasoner"
    if target.exists():
        if package_digest(target) == SOURCE_DIGEST:
            print("MeTeoR 已安装，源码核验通过")
            return
        parser.error("此环境已有另一版本，请选择新的 venv")
    
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        pkg = Path(tmp) / "meteor_reasoner"
        shutil.copytree(source, pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copy2(root / "LICENSE", pkg / "UPSTREAM-LICENSE")
        pkg.rename(target)
    print("已安装指定版本 MeTeoR，源码核验通过")


if __name__ == "__main__":
    main()
