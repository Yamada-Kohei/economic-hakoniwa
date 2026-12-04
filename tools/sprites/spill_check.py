"""絵がマスからはみ出して描いている所を点検する（docs/map-art.md「見直しの観点」）。

    python tools/sprites/spill_check.py

theme.yaml の建物・住宅・首都・工事中・重ねる印・地形の絵を、基準点でマスに置いたとき、
上面のひし形の手前の縁より下・マスの横に描いた画素があれば並べ、あれば終わりの値 1 を返す。
数えるのは spill_check.mjs（Playwright の Chromium で描く。node と playwright が要る）。
12-04 本人: 港の横の緑の箱のような絵に描き込まれた崩れは、他の建物の絵も横並びで全部確かめる。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
THEME = ROOT / "server" / "static" / "themes" / "default"
KINDS = ("facility/", "housing/", "capital/", "construction", "overlay/", "terrain/")


def entries() -> list[dict]:
    with (THEME / "theme.yaml").open(encoding="utf-8") as fh:
        theme = yaml.safe_load(fh)
    coastal_front = {}
    out = []
    for key, spec in theme["sprites"].items():
        if not key.startswith(KINDS):
            continue
        s = spec if isinstance(spec, dict) else {"file": spec}
        out.append({"key": key, "file": str(THEME / s["file"]), "anchor": s.get("anchor")})
    # 海が手前の海沿いの絵（anchor のある facility/<名> と @sw）は、海の側のはみ出しを数えない
    for item in out:
        key = item["key"]
        if not key.startswith("facility/") or item["anchor"] is None:
            continue
        marks = key.split("@")[1:]
        if "ne" in marks or "nw" in marks:
            continue
        coastal_front[key] = "left" if "sw" in marks else "right"
    for item in out:
        if item["key"] in coastal_front:
            item["sea_side"] = coastal_front[item["key"]]
    return out


def main() -> int:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(entries(), fh)
    script = Path(__file__).with_name("spill_check.mjs")
    return subprocess.run(["node", str(script), fh.name], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
