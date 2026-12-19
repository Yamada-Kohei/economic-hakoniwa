"""建国の工場が持つ化学品（founding.carried_inputs、PO-73。W-200 の残り・台帳 C6）の切／入の測り。

切 = 今のまま（初めの施設は化学品を持たない）、入 = 化学品を使う初めの施設（寒い島の化学繊維の繊維工場）が
化学品を 30 ターン分、自分の在庫として持って建国する。台本が game.yaml の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 島ごとの衣料の充足率（家計の持つ衣料 ÷ 人数 × 目安。PO-72 の測り w269-po72-1206 と同じ数え方）。寒い島と
  温帯・熱帯の島に分けて、期間（1〜60・61〜120・121〜）ごとに 6 割未満の島×ターン・充足率の和・島×ターン
- 繊維工場（建った物）と動いている物の数（寒い島／ほか × 計画経済／ほか）を 6 ターンごと。消えた繊維工場の数
- 建国の化学繊維の繊維工場ごとの、消えたターン（最後まで残れば null）と体制
- 寒い島の繊維工場の化学品の在庫、世界の化学品の産出と製油所の数（6 ターンごと）
- 衣料の産出・輸出・輸入（寒い島／ほか、期間ごと）、財ごとの産出（期間ごと）
- 実質の産出（作った量を島の初めの値段で数えた額。measure の output.real と同じ）を寒い島／ほか・期間ごとと、
  財ごと・期間ごと
- 実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）: 最後の 50 ターンの平均、寒い島／ほか・期間ごとの和
- 最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人

    python founding_chem_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fc-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import gate, nature, simulate, stock
from hakoniwa_core.economy import needs
from hakoniwa_core.economy.prices import initial_prices

TURNS_ON = 30
CLOTHING = "clothing"
CHEMICALS = "chemicals"
MILL = "textile_mill"
REFINERY = "refinery"
EVERY = 6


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
        "carried_chemicals_turns": TURNS_ON if on else 0,
        "turns": 0,
        "under60": {},  # "cold|t1_60" → 6 割未満の島×ターン
        "fill_sum": {},  # "cold|t1_60" → 充足率の和
        "island_turns": {},  # "cold|t1_60" → 島×ターン
        "mills_vanished": {},  # "cold|planned" → 消えた繊維工場
        "founding_mills": {},  # 建国の化学繊維の繊維工場 id → [島, 体制, 消えたターン]
        "cloth": {},  # "cold|t1_60|production" → 量の和
        "goods": {},  # "t1_60|good" → 産出の量の和
        "real_output": {},  # "cold|t1_60" → 実質の産出の和
        "real_output_goods": {},  # "t1_60|good" → 実質の産出の和
        "real_gdp_by": {},  # "cold|t1_60" → 実質 GDP の和
        "by_turn": {},
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    mills_seen: dict[int, set] = {}

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        founding = game.config.raw["founding"]
        founding["carried_inputs"] = {
            **founding.get("carried_inputs", {}),
            CHEMICALS: TURNS_ON if on else 0,
        }
        defs, config = game.defs, game.config
        target = needs.target_of(config, CLOTHING)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            snap = t % EVERY == 0
            row = (
                {
                    "mills": {},
                    "running": {},
                    "cold_mill_chemicals": 0,
                    "chemicals_made": 0,
                    "refineries": 0,
                    "fill_median": {},
                }
                if snap
                else None
            )
            fills: dict[str, list] = {"cold": [], "warm": []}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "cold" if nature.climate_of(island) == "cold" else "warm"
                regime = (
                    "planned" if island.regime.get("economy") == "planned" else "other"
                )
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                held = full = 0
                for h in island.economy.households.values():
                    if h.get("persons", 0) > 0:
                        held += needs.clothes_held(config, h, CLOTHING)
                        full += h["persons"] * target * 1000
                fill = held / full if full else 1.0
                fills[grp].append(fill)
                key = f"{grp}|{p}"
                add(out["fill_sum"], key, fill)
                add(out["island_turns"], key, 1)
                if fill < 0.6:
                    add(out["under60"], key, 1)
                now = set()
                for f in island.facilities:
                    if f.kind == MILL:
                        now.add(f.id)
                        if t == 1 and f.recipe == "synthetic":
                            out["founding_mills"][f"{i}:{f.id}"] = [i, regime, None]
                        if snap and f.built:
                            add(row["mills"], f"{grp}|{regime}", 1)
                            if f.operating_rate > 0:
                                add(row["running"], f"{grp}|{regime}", 1)
                            if grp == "cold":
                                row["cold_mill_chemicals"] += stock.total(
                                    f.stock, CHEMICALS
                                )
                    elif snap and f.kind == REFINERY and f.built:
                        row["refineries"] += 1
                gone = mills_seen.get(i, set()) - now
                if gone:
                    add(out["mills_vanished"], f"{grp}|{regime}", len(gone))
                    for fid in gone:
                        rec = out["founding_mills"].get(f"{i}:{fid}")
                        if rec is not None and rec[2] is None:
                            rec[2] = t
                mills_seen[i] = now
                s = island.stats
                for kind in ("production", "export", "import"):
                    add(
                        out["cloth"],
                        f"{grp}|{p}|{kind}",
                        s.get(f"{kind}.{CLOTHING}", 0) or 0,
                    )
                prices = prices0[i]
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        g = k.removeprefix("production.")
                        add(out["goods"], f"{p}|{g}", v)
                        add(out["real_output_goods"], f"{p}|{g}", v * prices.get(g, 0))
                add(out["real_output"], key, gate.real_output(s, prices))
                if snap:
                    row["chemicals_made"] += s.get(f"production.{CHEMICALS}", 0) or 0
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            if snap:
                for grp, vals in fills.items():
                    if vals:
                        vals.sort()
                        row["fill_median"][grp] = round(vals[len(vals) // 2], 3)
                out["by_turn"][t] = row
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.chem.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {k: out[k] for k in ("under60", "real_gdp", "population")},
            ensure_ascii=False,
        ),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return (
        0
        if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.chem.json")
        else 1
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
