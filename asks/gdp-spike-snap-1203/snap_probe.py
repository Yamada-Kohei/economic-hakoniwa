"""GDP が 1 ターンだけ桁違いに跳ねる島（plan 種 17 の島 22、1040・1070・1160 ターン）と、計画経済の島の GDP が
マイナスに続く件（同じ種の島 33、1110 ターンごろから）を手元で調べるため、跳ねる直前のターンの世界の写しを取る。

計算は変えない（simulate の --save をそのまま使い、書いた写しを gzip で縮めるだけ）。

    python snap_probe.py --scenario plan --seed 17 --turns 1039 --name snap-plan-s17-t1039
"""

from __future__ import annotations

import gzip
import os
import shutil
import sys

from hakoniwa_core import simulate


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    i = argv.index("--name")
    rest = argv[:i] + argv[i + 2 :]
    code = simulate.main(rest + ["--save", f"{name}.snap"])
    if not os.path.exists(f"{name}.snap"):
        return code or 1
    with open(f"{name}.snap", "rb") as src, gzip.open(f"{name}.snap.gz", "wb") as dst:
        shutil.copyfileobj(src, dst)
    os.remove(f"{name}.snap")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
