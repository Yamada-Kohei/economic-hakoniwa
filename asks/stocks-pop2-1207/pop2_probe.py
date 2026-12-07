"""株式市場を入にした市場経済の島で、店が一度に閉じ、物価が上がり、人口の伸びが鈍る組が出るわけの
切り分け（stocks-pop2-1207。stocks-pop-1207 の続き）。版は stocks-s1b-1207 と同じ。台本が config の
raw と部品を書き換えて腕を作る（パッチ無し）:

- off: 株式市場が切。on: 入。
- on-nohh: 入。家計の層は株を買わない（stocks.weight_cap を 0）。
- on-nopledge: 入。株を担保にした借入の担保は、上場株も純資産で数える（時価で数えない）。
- on-nooffer: 入。公募増資をしない（stocks.offering_cap を 0）。

島ごとに 10 ターンおきに、数の統計の全部（10 ターンの平均）・文の種類ごとの件数・家計の層の預金と
上場株・建っている施設の数を残す。合格線はない（記録だけ）。

    python pop2_probe.py --arm on-nohh --scenario small --seed 2 --turns 500 --name pop2-on-nohh-small-s2
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import books, companies, household, households, stocks
from hakoniwa_core.economy.stats import inflation

EVERY = 10
ARMS = {"off": False, "on": True, "on-nohh": True, "on-nopledge": True, "on-nooffer": True}
LAYERS = ("owners", "engineers", "general", "jobless")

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
        if arm == "on-nohh":
            game.config.raw["stocks"]["weight_cap"] = 0
        if arm == "on-nooffer":
            game.config.raw["stocks"]["offering_cap"] = 0
        if arm == "on-nopledge":
            plain = companies.owners_collateral
            companies.owners_collateral = lambda island, listed=False: plain(island, False)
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
                    total[k] = total.get(k, 0.0) + v
                counts[key] = counts.get(key, 0) + 1
                seen = before.get(island.id, set())
                box = logs.setdefault(key, Counter())
                for e in island.log:
                    if id(e) not in seen:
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
    with open(f"{name}.pop2.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "every": EVERY, "rows": rows}, fh)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
