"""標準の計画の財政再建（autoplan.fiscal_consolidation。既定は切）の切／入の測り。

simulate を --gate --out つきで回し（崩れの数え）、10 ターンおきに島ごとの財政と物価を
<名前>.fiscal.json に書く（経済の形・中央銀行の独立・物価指数・GDP・人口・返す力の比・短い国債の
利回り・政策金利・借金（全部と市場の分）・市場の借金の対年収入比・税率・失業率・物価上昇率・国庫）。

    python fc_probe.py --switch off|on --scenario plan --seed 1 --turns 1200 --name fc-on-long-plan-s1
"""

from __future__ import annotations

import json
import math
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.economy import debt
from hakoniwa_core.units import BASIS

EVERY = 10
FIELDS = (
    "turn", "island", "economy", "independent", "cpi", "gdp", "population", "burden", "yield",
    "policy_rate", "debt", "market_debt", "debt_revenue", "income_tax", "consumption_tax",
    "unemployment", "inflation", "treasury",
)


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
    rows: list[list] = []

    def load_game(path=None):
        game = original(path)
        game.config.raw.setdefault("autoplan", {})["fiscal_consolidation"] = switch == "on"
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            if world.turn % EVERY == 0:
                rows.extend(_rows(world))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.fiscal.json", "w", encoding="utf-8") as fh:
        json.dump({"switch": switch, "args": rest, "every": EVERY, "fields": FIELDS, "rows": rows}, fh)
    # 崩れがあると simulate は 0 以外を返す。結果のファイルができていれば測りとしては済み
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fiscal.json") else 1


def _num(x):
    if x is None:
        return None
    x = float(x)
    if math.isinf(x) or math.isnan(x):
        return 1e9
    return round(x, 6)


def _rows(world) -> list[list]:
    out = []
    for iid, island in sorted(world.islands.items()):
        if not island.has_economy:
            continue
        s, e = island.stats, island.economy
        yields = e.finance.get("yields") or [0]
        out.append([
            world.turn,
            iid,
            island.regime.get("economy", "?"),
            bool(island.policy.cb_independent),
            _num(s.get("cpi", 0)),
            _num(s.get("gdp", 0)),
            sum(t.population for t in island.tiles),
            _num(debt.burden(island)),
            yields[0] / BASIS,
            island.policy.policy_rate / BASIS,
            debt.total_debt(island),
            debt.market_debt(island),
            _num(debt.debt_to_revenue(island)),
            island.policy.income_tax * 100 / BASIS,
            island.policy.consumption_tax * 100 / BASIS,
            _num(s.get("unemployment", 0)),
            _num(s.get("inflation", 0)),
            _num(s.get("treasury", 0)),
        ])
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
