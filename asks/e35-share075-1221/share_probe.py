"""鉄くずと都市鉱山（recycling.enabled、FM-88・台帳 W-58 の E35）の回収業者の参入の割合
（recycling.entry_share）を 0.75 にした入の測り。台本は e35-recycling2-1221 の recycling_probe.py に
--share を足しただけ（数える物と出力の形は同じ）。

切 = 今のまま（捨てた設備・廃車・寿命の船の金属は消える）、入 = 捨てた物の金属を島の都市鉱山にため、民営の
回収業者が集めて鉄くず・銅くずとして売り、電炉と銅の精錬所の作り方 scrap が溶かす。新しい財と施設は定義を
読み込むときに入る（requires_setting）ので、台本が game.yaml の値を読み込みの前に切り替える（版は同じ）。
--share を付けると、入のときだけ recycling.entry_share をその値にする（切では使われない値なので変えない）。
simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 都市鉱山: くず（鉄くず・銅くず）ごと、計画経済／ほか・期間ごとの、捨てた量・集めた量・失われた量・使った量
  （電炉と銅くずの精錬）と、期間の終わりの都市鉱山の量
- 施設: 回収業者・電炉・製鉄所・銅の精錬所（作り方ごと）の施設×ターンと、電炉の稼働率の和（計画経済／ほか・
  期間ごと）
- 生産: 鋼鉄・銅・鉄鉱石・銅鉱石の産出（計画経済／ほか・期間ごと）
- 値段: 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比（期間ごとの和と島×ターンの数）と、最後のターンの中央値
- 失業率（島×ターンの平均）、倒産と撤退（回収業者・電炉・製鉄所・全部）
- 実質の産出（measure の output.real と同じ）と、くずを除いた実質の産出（集めたくずを産出に数えない）を
  計画経済／ほか・期間ごと、実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）を期間ごと、最後の 50 ターンの平均の
  実質 GDP、最後のターンの人口・物価指数（島の平均）
- 最後のターンの鋼鉄・銅・鉄鉱石・鉄くず・銅くずの値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）

    python share_probe.py --arm off|on [--share 0.75] --scenario plan --seed 1 --turns 500 --name s075-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.turn import Engine

SCRAPS = ("iron_scrap", "copper_scrap")
KINDS = ("scrap_yard", "electric_furnace", "steel_mill", "copper_smelter")
MADE = ("steel", "copper", "iron_ore", "copper_ore")
PRICED = ("steel", "copper", "iron_ore", "iron_scrap", "copper_scrap")
LOGS = ("facility_closing", "facility_bankrupt")


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str, default: str | None = None) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    share, rest = take(rest, "--share")
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "entry_share": None,  # 入で使った recycling.entry_share（切は None）
        "args": rest,
        "turns": 0,
        "discarded": {},  # "scrap|grp|period" → 都市鉱山に入った量
        "collected": {},  # "scrap|grp|period" → 回収業者が集めた量
        "lost": {},  # "scrap|grp|period" → 集めないまま失われた量
        "used": {},  # "scrap|grp|period" → 電炉と銅くずの精錬が使った量
        "mine_end": {},  # "scrap|grp|period" → 期間の終わりの都市鉱山の量（島の和）
        "facilities": {},  # "kind/recipe|grp|period" → 施設×ターン
        "furnace_rate": {},  # "grp|period" → 電炉の稼働率（1000 分の 1）の和
        "made": {},  # "good|grp|period" → 産出
        "scrap_ratio_sum": {},  # "period" → 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比の和
        "scrap_ratio_n": {},  # "period" → その島×ターン
        "scrap_ratio_end": None,  # 最後のターンの中央値
        "unemployment": {},  # "grp|period" → 失業率の和（島×ターン）
        "island_turns": {},  # "grp|period" → 島×ターン
        "failures": {},  # "log|kind|grp|period" → 倒産・撤退の数（kind は施設の種類か all）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_no_scrap": {},  # "grp|period" → くずを除いた実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "price_end": {},  # 財 → 最後のターンの値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}

    def load_game(path=None):
        # 新しい財と施設は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        config.raw["recycling"]["enabled"] = on
        if on and share is not None:
            config.raw["recycling"]["entry_share"] = float(share)
        if on:
            out["entry_share"] = config.get("recycling.entry_share")
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        assert ("scrap_yard" in defs.facilities) == on
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios: dict[str, list[float]] = {g: [] for g in PRICED}
            mine_now: dict[str, float] = {}
            scrap_end: list[float] = []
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
                add(out["island_turns"], key, 1)
                add(out["unemployment"], key, float(s.get("unemployment", 0) or 0))
                for scrap in SCRAPS:
                    k = f"{scrap}|{key}"
                    add(out["discarded"], k, float(s.get(f"recycling.discarded.{scrap}", 0) or 0))
                    add(out["collected"], k, float(s.get(f"production.{scrap}", 0) or 0))
                    add(out["lost"], k, float(s.get(f"recycling.lost.{scrap}", 0) or 0))
                    add(out["used"], k, float(s.get(f"use.{scrap}", 0) or 0))
                    add(mine_now, k, float(s.get(f"recycling.urban_mine.{scrap}", 0) or 0))
                for good in MADE:
                    add(out["made"], f"{good}|{key}", float(s.get(f"production.{good}", 0) or 0))
                furnace = False
                for f in island.facilities:
                    if f.kind not in KINDS or not f.built or not fac.on_map(f):
                        continue
                    add(out["facilities"], f"{f.kind}/{f.recipe}|{key}", 1)
                    if f.kind == "electric_furnace":
                        furnace = True
                        add(out["furnace_rate"], key, f.operating_rate)
                now = island.economy.prices
                if furnace and now.get("iron_scrap") and now.get("steel"):
                    ratio = now["iron_scrap"] / now["steel"]
                    add(out["scrap_ratio_sum"], p, ratio)
                    add(out["scrap_ratio_n"], p, 1)
                    scrap_end.append(ratio)
                for e in island.log:
                    if e.kind not in LOGS:
                        continue
                    kind = e.args.get("facility", "")
                    add(out["failures"], f"{e.kind}|all|{key}", 1)
                    if kind in KINDS:
                        add(out["failures"], f"{e.kind}|{kind}|{key}", 1)
                add(out["real_output"], key, gate.real_output(s, start))
                plain = {g: v for g, v in start.items() if g not in SCRAPS}
                add(out["real_output_no_scrap"], key, gate.real_output(s, plain))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                if grp == "other":
                    for g in PRICED:
                        if now.get(g) and start.get(g):
                            ratios[g].append(now[g] / start[g])
            for k, v in mine_now.items():
                out["mine_end"][k] = v  # 期間の終わりのターンの値が残る
            out["scrap_ratio_end"] = round(statistics.median(scrap_end), 4) if scrap_end else None
            out["price_end"] = {
                g: round(statistics.median(v), 4) for g, v in ratios.items() if v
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
    with open(f"{name}.recycling.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.recycling.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
