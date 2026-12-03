"""plan 種 2 の実質 GDP が、止まった工場の直し（autoplan.stalled_inputs・stalled_power、PR #713）の入で
切より約 3 割低かった件（autoplan-restrain-1202・1202b・1202c、726 億 → 505・513・485 億）を、島ごとの
数え方（tools/measure/real_gdp.py）で読み直すための、島×ターンの時系列を取る。

計算は変えない。切り替えを腕どおりに置き（unsold_stop・power_room はどの腕でも切）、simulate を
--series つきで回し、書いた JSON Lines から読み直しに使う欄（t・island・gdp・cpi・population）だけを
残して gzip で縮めるだけ（全部の欄だと 1 本 25MB ほどになるため）。

    python series_probe.py --switch off|on --scenario plan --seed 2 --turns 1200 --name gr-on-plan-s2
"""

from __future__ import annotations

import gzip
import json
import os
import sys

from hakoniwa_core import simulate

SWITCHES = ("stalled_inputs", "stalled_power", "unsold_stop", "power_room")
KEEP = ("t", "island", "gdp", "cpi", "population")
ARMS = {"off": (), "on": ("stalled_inputs", "stalled_power")}  # on は 1202b の 2 回目の形


def main(argv: list[str]) -> int:
    switch = argv[argv.index("--switch") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--switch", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key in SWITCHES:
            game.config.raw["autoplan"][key] = key in ARMS[switch]
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--series", f"{name}.jsonl"])
    if not os.path.exists(f"{name}.jsonl"):
        return code or 1
    with open(f"{name}.jsonl", encoding="utf-8") as src, gzip.open(
        f"{name}.jsonl.gz", "wt", encoding="utf-8"
    ) as dst:
        for line in src:
            if line.strip():
                row = json.loads(line)
                dst.write(json.dumps({k: row.get(k) for k in KEEP}) + "\n")
    os.remove(f"{name}.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
