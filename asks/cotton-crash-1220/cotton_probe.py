"""台帳 C4 の残り「綿花の値段が初めの 0.2 倍を割る」件の、読むだけの記録（計算は変えない）。

    python cotton_probe.py --scenario plan --seed 3 --turns 500 --name cc-plan-s3

main と同じ動き（切り替えは触らない）。書く物:
- <name>.json: simulate --gate --out の結果（指紋と関門）
- <name>.cotton.jsonl.gz: ターンごと・綿花に関わる島ごとの 1 行（COLS の順の配列）
- <name>.others.jsonl.gz: ターンごと・島ごとの嗜好品とボーキサイトの [t, 島, 財, 値段の比, 売り, 買い, 約定]
- <name>.events.json: 農場と繊維工場の生まれ・作り方を替えると決めたターン・建ち終わり・なくなった施設

COLS: t, 島, 体制, 綿花の値段の比（初めの値段との比）, 約定の値段, 売り, 買い, 約定, 売り手の別ごと [注文, 約定],
買い手の別ごと [注文, 約定], 綿花を取っている畑（民営・国営。規模を掛けた農場の数）, 蒔いてまだ取れない綿花の畑,
綿花へ替える途中の農場（民営・国営）, 綿花から替える途中の農場, 綿花の農場の工事, 綿の作り方の繊維工場（規模を
掛けた数）, 化学の作り方の繊維工場, 繊維工場の工事, 綿の作り方で止まっている繊維工場, 国の倉庫の綿花,
衣料の値段の比, 綿花の農場の手元の綿花, 綿花の農場のうち操業目標が 0 の数
"""

from __future__ import annotations

import gzip
import json
import os
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.state import OWNER_PRIVATE

GOOD = "cotton"
OTHERS = ("luxury_crop", "bauxite")


def take(argv, flag):
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv):
    name, rest = take(argv, "--name")
    rows_fh = gzip.open(f"{name}.cotton.jsonl.gz", "wt", encoding="utf-8")
    others_fh = gzip.open(f"{name}.others.jsonl.gz", "wt", encoding="utf-8")
    events = []
    prices0 = {}
    seen = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        defs, config = game.defs, game.config
        run = game.engine.run_turn

        def makes(kind, recipe):
            r = defs.facilities[kind]["recipes"].get(recipe)
            return bool(r) and GOOD in r["outputs"]

        def uses(kind, recipe):
            r = defs.facilities[kind]["recipes"].get(recipe)
            return bool(r) and GOOD in r["inputs"]

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                start = prices0[island.id]
                farm_priv = farm_state = sown = 0.0
                to_priv = to_state = away = sites = 0
                mills = mills_syn = mill_sites = mills_stop = 0
                farm_stock = farms_idle = 0
                present = set()
                for f in island.facilities:
                    key = (island.id, f.id)
                    present.add(key)
                    size = fac.size_of(f)
                    pending = f.ext.get(fac.RECIPE_NEXT)
                    if f.kind == "farm":
                        if not f.built:
                            if makes(f.kind, f.recipe):
                                sites += 1
                        else:
                            fields = f.economy.get(fac.FIELDS)
                            if fields:
                                share = sum(v for n, v in fields.items() if makes(f.kind, n)) / 1000.0
                                sown += sum(
                                    row[1] for row in f.economy.get(fac.SOWN, []) if makes(f.kind, row[0])
                                ) / 1000.0 * size
                            else:
                                share = 1.0 if makes(f.kind, f.recipe) else 0.0
                            if f.owner == OWNER_PRIVATE:
                                farm_priv += share * size
                            else:
                                farm_state += share * size
                            if share > 0:
                                farm_stock += stock.total(f.stock, GOOD)
                                if f.economy.get("target", 1) == 0:
                                    farms_idle += 1
                            if pending and makes(f.kind, pending) and not makes(f.kind, f.recipe):
                                if f.owner == OWNER_PRIVATE:
                                    to_priv += 1
                                else:
                                    to_state += 1
                            if pending and makes(f.kind, f.recipe) and not makes(f.kind, pending):
                                away += 1
                    elif f.kind == "textile_mill":
                        if not f.built:
                            mill_sites += 1
                        elif uses(f.kind, f.recipe):
                            mills += size
                            if f.status and f.status != "running":
                                mills_stop += size
                        else:
                            mills_syn += size
                    if f.kind in ("farm", "textile_mill"):
                        now = (f.recipe, pending, bool(f.built))
                        before = seen.get(key)
                        if before is None:
                            events.append([t, island.id, f.id, f.kind, f.owner, "new", f.recipe, bool(f.built)])
                        else:
                            if before[1] != pending and pending:
                                events.append([t, island.id, f.id, f.kind, f.owner, "switch", f.recipe, pending])
                            if not before[2] and f.built:
                                events.append([t, island.id, f.id, f.kind, f.owner, "built", f.recipe, None])
                        seen[key] = now
                for key in [k for k in seen if k[0] == island.id and k not in present]:
                    events.append([t, key[0], key[1], None, None, "gone", seen[key][0], None])
                    del seen[key]
                prices = island.economy.prices
                for good in OTHERS:
                    m = next((r for r in island.markets if r.good == good), None)
                    p = prices.get(good)
                    if m is None and not p:
                        continue
                    others_fh.write(
                        json.dumps(
                            [t, island.id, good, round(p / start[good], 4) if p and start.get(good) else None,
                             m.supply if m else 0, m.demand if m else 0, m.volume if m else 0]
                        )
                        + "\n"
                    )
                m = next((r for r in island.markets if r.good == GOOD), None)
                price = prices.get(GOOD)
                cloth = prices.get("clothing")
                if not (m or farm_priv or farm_state or sites or mills or mills_syn or mill_sites):
                    continue
                row = [
                    t,
                    island.id,
                    island.regime.get("economy", ""),
                    round(price / start[GOOD], 4) if price and start.get(GOOD) else None,
                    m.price if m else None,
                    m.supply if m else 0,
                    m.demand if m else 0,
                    m.volume if m else 0,
                    {k: list(v) for k, v in (m.sellers.items() if m else [])},
                    {k: list(v) for k, v in (m.buyers.items() if m else [])},
                    round(farm_priv, 3),
                    round(farm_state, 3),
                    round(sown, 3),
                    to_priv,
                    to_state,
                    away,
                    sites,
                    mills,
                    mills_syn,
                    mill_sites,
                    mills_stop,
                    stock.total(island.warehouse, GOOD),
                    round(cloth / start["clothing"], 4) if cloth and start.get("clothing") else None,
                    farm_stock,
                    farms_idle,
                ]
                rows_fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    rows_fh.close()
    others_fh.close()
    with open(f"{name}.events.json", "w", encoding="utf-8") as fh:
        json.dump(events, fh, ensure_ascii=False)
    print("simulate の戻り値", code, "events", len(events))
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる（関門の外れは記録だけ）
    names = (f"{name}.json", f"{name}.cotton.jsonl.gz", f"{name}.others.jsonl.gz", f"{name}.events.json")
    return 0 if all(os.path.exists(n) for n in names) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
