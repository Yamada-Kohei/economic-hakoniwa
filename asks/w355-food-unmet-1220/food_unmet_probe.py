"""取り分で止まった好みの食料を買えなかった量に数える切り替え（market.food_unmet_signal、MK-54・W-355）の
切／入の測り。

切 = 今のまま、入 = 市場経済の島の飢えていない家計が、売りに出た量の層の取り分で止まって注文しなかった好みの
食料を、ほかの層の使い残しで埋まらない分だけ買えなかった量に数える。台本が game.yaml の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない。切でも入と同じ式で「取り分で
止まった好みの食料の量」を数えるが、市場には渡さない）:
- 好みの食料の止まった量が約定量の 1 割以上の島×財×ターンと、そのうち次のターンの値段が 1% 以上上がらなかった物
- 穀物が買いたい量（入の止まった量の分は除く）の 15% 以上足りない島×ターンと、そのうち次のターンの値段が 2% 以上
  上がらなかった物（W-355 の形。市場経済と混合経済の島）
- 食品工場（建った物）の施設×ターンと、原料待ち・割高の施設×ターン（計画経済／ほか）
- 食べられた割合が 0.95 未満の島×ターン（計画経済／ほか）、飢えで亡くなった人
- 食料の財ごとの産出と値段（初めの値段との比）。初めの値段の 10 倍を超えた島×財×ターン
- 実質の産出（measure の output.real と同じ）を計画経済／ほか・期間ごとと財ごと・期間ごと、実質 GDP（島の GDP ÷
  物価指数 × 100 の合計）を期間ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）

    python food_unmet_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fu-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys

from hakoniwa_core import gate, simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk

SHARE = 0.10  # 好みの食料の止まった量が約定量のこの割合以上
RISE = 0.01  # 次のターンの値段がこの割合以上上がらなければ「動かない」
GRAIN = "grain"
GRAIN_SHORT = 0.15  # 穀物が買いたい量のこの割合以上足りない
GRAIN_RISE = 0.02
FACTORY = "food_factory"
RUNAWAY = 10  # 初めの値段のこの倍を超えた食料


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "pref_short": {},  # "good|period|grp" → 止まった量が約定量の 1 割以上の島×ターン
        "pref_stuck": {},  # 同じうち次のターンの値段が 1% 以上上がらなかった物
        "pref_extra": {},  # "good|period" → 止まった量の和
        "grain_short": {},  # "period" → 穀物が 15% 以上足りない島×ターン（計画経済を除く）
        "grain_stuck": {},  # 同じうち次のターンの値段が 2% 以上上がらなかった物
        "factory_turns": {},  # "grp|period" → 食品工場の施設×ターン
        "factory_input": {},  # "grp|period|input:grain" → 原料待ち・割高の施設×ターン
        "factory_rate": {},  # "grp|period" → 稼働率の和
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "food_production": {},  # "good|period" → 産出の和
        "runaway": {},  # "good|period" → 初めの値段の 10 倍を超えた島×ターン
        "price_ratio_end": {},  # good → 最後のターンの値段 ÷ 初めの値段（島の中央値）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_goods": {},  # "period|good" → 実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    captured: dict[int, dict[str, int]] = {}  # 島 → このターンの止まった量（財 → 量）
    last: dict[int, dict] = {}  # 島 → 前のターンの {財: (止まった量, 約定量, 値段)}・穀物

    original_unplaced = mk.Market._food_unplaced

    def food_unplaced(island, menu, more, ordered, left):
        got = {}
        for good, qty in more.items():
            extra = qty - max(0, left.get(good, 0) - ordered.get(good, 0))
            if extra > 0:
                got[good] = extra
        captured[island.id] = got
        if on:
            original_unplaced(island, menu, more, ordered, left)

    mk.Market._food_unplaced = staticmethod(food_unplaced)
    # 切でも止まった量を数える（記録だけ。_food_unplaced が市場に渡さない）
    mk.food_unmet_signal_on = lambda config: True

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["market"]["food_unmet_signal"] = on
        defs, config = game.defs, game.config
        foods = sorted(g for g, d in defs.goods.items() if "food" in d)
        run = game.engine.run_turn

        def run_turn(world):
            captured.clear()
            report = run(world)
            t = world.turn
            p = period(t)
            pp = period(t - 1) if t > 1 else p
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                s = island.stats
                recs = {r.good: r for r in island.markets if r.good in foods}
                ext = captured.get(i, {})
                prev = last.get(i, {})
                for g, (extra, volume, price) in prev.get("pref", {}).items():
                    now = recs.get(g)
                    if now is None or extra < SHARE * max(volume, 1):
                        continue
                    add(out["pref_short"], f"{g}|{pp}|{grp}", 1)
                    if now.price < price * (1 + RISE):
                        add(out["pref_stuck"], f"{g}|{pp}|{grp}", 1)
                grain_prev = prev.get("grain")
                if grain_prev is not None and GRAIN in recs:
                    add(out["grain_short"], pp, 1)
                    if recs[GRAIN].price < grain_prev * (1 + GRAIN_RISE):
                        add(out["grain_stuck"], pp, 1)
                state: dict = {"pref": {}}
                for g, r in recs.items():
                    extra = ext.get(g, 0)
                    if extra > 0:
                        state["pref"][g] = (extra, r.volume, r.price)
                        add(out["pref_extra"], f"{g}|{p}", extra)
                    if start.get(g) and r.price > RUNAWAY * start[g]:
                        add(out["runaway"], f"{g}|{p}", 1)
                g = recs.get(GRAIN)
                if g is not None and grp != "planned":
                    demand = g.demand - (ext.get(GRAIN, 0) if on else 0)
                    if demand > 0 and demand - g.supply >= GRAIN_SHORT * demand:
                        state["grain"] = g.price
                last[i] = state
                for f in island.facilities:
                    if f.kind != FACTORY or not f.built:
                        continue
                    add(out["factory_turns"], key, 1)
                    add(out["factory_rate"], key, f.operating_rate)
                    status = f.status or ""
                    if status.startswith(("input:", "input_price:")):
                        add(out["factory_input"], f"{key}|{status}", 1)
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                for good in foods:
                    add(out["food_production"], f"{good}|{p}", s.get(f"production.{good}", 0) or 0)
                add(out["real_output"], key, gate.real_output(s, start))
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        good = k.removeprefix("production.")
                        add(out["real_output_goods"], f"{p}|{good}", v * start.get(good, 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            ratios: dict[str, list] = {}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                start = prices0.get(island.id, {})
                for good in foods:
                    now = island.economy.prices.get(good)
                    if now and start.get(good):
                        ratios.setdefault(good, []).append(now / start[good])
            out["price_ratio_end"] = {
                good: round(statistics.median(v), 4) for good, v in ratios.items() if v
            }
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.food.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {k: out[k] for k in ("grain_short", "grain_stuck", "real_gdp", "population")},
            ensure_ascii=False,
        ),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return (
        0
        if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.food.json")
        else 1
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
