"""株式市場を入にした市場経済の島で人口の伸びが少し鈍るわけの切り分け（stocks-pop-1207）。
stocks-s1b-1207 と同じ版・同じ腕（台本が config の raw の stocks.enabled を書き換える）で、
島ごとに 10 ターンおきの統計（生まれた人・亡くなった人・食事の質・上下水道・住まい・賃金・
政府の支出・家計の預金と上場株）を残す。合格線はない（記録だけ）。

    python pop_probe.py --arm off|on --scenario small --seed 1 --turns 500 --name pop-off-small-s1
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import books, household, households, stocks
from hakoniwa_core.economy.stats import inflation

EVERY = 10
ARMS = {"off": False, "on": True}
LAYERS = ("owners", "engineers", "general", "jobless")
PREFIXES = (
    "population",
    "migration.",
    "happiness",
    "infra.",
    "housing.",
    "food.",
    "wage.",
    "cpi",
    "unemployment",
    "employed",
    "labor",
    "layer.",
    "gdp",
    "fiscal.",
    "net_public_debt",
    "stocks.",
    "inequality",
    "subsistence",
    "engineers.",
    "power.",
    "pollution",
    "education",
)
LOG_KINDS = (
    "public_works_auto",
    "population_hunger_deaths",
    "settlement_grew",
    "settlement_needs_water",
    "grade_started",
    "grade_done",
    "facility_closed",
    "facility_bankrupt",
    "private_entry_blocked",
    "construction_no_materials",
    "construction_no_workers",
    "construction_no_funds",
    "infrastructure_stalled_materials",
    "infrastructure_stalled_workers",
)


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    on = ARMS[arm]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []
    sums: dict[str, dict[str, float]] = {}  # 島 → 統計の名前 → この 10 ターンの合計
    counts: dict[str, int] = {}  # 島 → 数えたターン数
    logs: dict[str, Counter] = {}  # 島 → 文の種類 → この 10 ターンの件数
    spent: dict[str, float] = {}  # 島 → この 10 ターンの家計の実質の買い物

    def load_game(path=None):
        game = original(path)
        game.config.raw["stocks"]["enabled"] = on
        config = game.config
        run = game.engine.run_turn

        def run_turn(world):
            before = {i.id: {id(e) for e in i.log} for i in world.islands.values()}
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                key = str(island.id)
                s = island.stats
                total = sums.setdefault(key, {})
                for k, v in s.items():
                    if isinstance(v, bool) or not isinstance(v, (int, float)):
                        continue
                    if k.startswith(PREFIXES):
                        total[k] = total.get(k, 0.0) + v
                counts[key] = counts.get(key, 0) + 1
                seen = before.get(island.id, set())
                box = logs.setdefault(key, Counter())
                for e in island.log:
                    if id(e) not in seen and e.kind in LOG_KINDS:
                        box[e.kind] += 1
                cpi = s.get("cpi", 0) or 0
                if cpi:
                    hh = books.sector(island, books.HOUSEHOLDS)
                    bought = sum(hh.get(k, 0) for k in ("goods", "electricity", "freight"))
                    spent[key] = spent.get(key, 0.0) + bought * 100.0 / cpi
                if t % EVERY:
                    continue
                n = max(1, counts.get(key, 1))
                layers = {}
                for layer in LAYERS:
                    h = island.economy.households.get(layer)
                    if h is None:
                        continue
                    holder = household(layer)
                    plan = 0
                    if h["persons"] > 0:
                        plan = households.consumption(island, layer, config, inflation(island.economy))
                    layers[layer] = {
                        "persons": h["persons"],
                        "deposits": ledger.money(island, holder),
                        "listed": stocks.listed_value(island, holder) if on else 0,
                        "plan": plan,
                    }
                kinds = Counter(f.kind for f in island.facilities if f.built)
                rows.append({
                    "turn": t,
                    "island": island.id,
                    "regime": island.regime.get("economy", "?"),
                    "people": sum(tile.population for tile in island.tiles),
                    "mean": {k: v / n for k, v in total.items()},
                    "logs": dict(box),
                    "real_spend": spent.get(key, 0.0),
                    "layers": layers,
                    "facilities": dict(kinds),
                    "treasury": ledger.money(island, ledger.GOV),
                })
                sums[key] = {}
                counts[key] = 0
                logs[key] = Counter()
                spent[key] = 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.pop.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "every": EVERY, "rows": rows}, fh)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
