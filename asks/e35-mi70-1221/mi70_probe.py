"""鉄くずと都市鉱山（recycling.enabled、FM-88・台帳 W-58 の E35）を、アルミ版の自動化（MI-70、
automation.aluminium_versions。既定は入で main に入った）が入の土台で、入と切で比べる測り。台本は
e35-share075-1221 の share_probe.py から --share を除き、数える物を足した物（読むだけで、計算は変えない）。

切 = 鉄くずと都市鉱山だけ切（MI-70 は入。今の main と同じ動き）、入 = 両方入。新しい財と施設は定義を
読み込むときに入る（requires_setting）ので、台本が game.yaml の値を読み込みの前に切り替える（版は同じ）。
MI-70 はどちらの腕も game.yaml の既定（入）のままで、入でなければ止める。

simulate を --gate --out つきで回し、毎ターン数える（share_probe.py と同じ物に、下の印の物を足した）:
- 都市鉱山: くずごと、計画経済／ほか・期間ごとの、捨てた量・集めた量・失われた量・使った量と、期間の終わりの量
- ＊都市鉱山に入れた物を、捨てた財ごとに（recycling.discard に渡った財と量。電子機器・設備の財・自動車・
  トラック・重機・船など。アルミ版の自動化で使い終えた電子機器はこの電子機器の分に入る）
- 施設: 回収業者・電炉・製鉄所・銅の精錬所と、＊造船所・自動車部品工場の、作り方ごとの施設×ターン
  （アルミ版の自動化 aluminium_automated がどれだけ使われたか）と電炉の稼働率の和
- 生産: 鋼鉄・銅・鉄鉱石・銅鉱石と＊アルミ・電子機器の産出
- 値段: 電炉のある島の 鉄くず ÷ 鋼鉄 の値段の比と、最後のターンの財ごとの値段 ÷ 初めの値段（市場経済・混合
  経済の島の中央値。＊アルミと電子機器を足した）
- 失業率、倒産と撤退、実質の産出、くずを除いた実質の産出、実質 GDP、最後の 50 ターンの平均の実質 GDP、
  最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人
- ＊参考の欄「買いたい量のうち買えなかった割合」（崩れの数え方の会議 #9482 の結論 #9614。部品
  unmet_reference.py をそのまま使う。キーは unmet_*）

    python mi70_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name mi70-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from unmet_reference import Unmet  # noqa: E402

from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core import gate, simulate  # noqa: E402
from hakoniwa_core.config import default_config_path, load_config  # noqa: E402
from hakoniwa_core.dates import world_calendar  # noqa: E402
from hakoniwa_core.defs import load_defs  # noqa: E402
from hakoniwa_core.economy import recycling  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.game import Game  # noqa: E402
from hakoniwa_core.modules import build_registry  # noqa: E402
from hakoniwa_core.modules import market as market_mod  # noqa: E402
from hakoniwa_core.turn import Engine  # noqa: E402

SCRAPS = ("iron_scrap", "copper_scrap")
KINDS = (
    "scrap_yard",
    "electric_furnace",
    "steel_mill",
    "copper_smelter",
    "shipyard",
    "auto_parts_plant",
)
MADE = ("steel", "copper", "iron_ore", "copper_ore", "aluminium", "electronics")
PRICED = (
    "steel",
    "copper",
    "iron_ore",
    "iron_scrap",
    "copper_scrap",
    "aluminium",
    "electronics",
)
LOGS = ("facility_closing", "facility_bankrupt")
ALU_AUTO = "aluminium_automated"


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
    if arm not in ("off", "on") or not name:
        print("--arm off|on と --name が要る", file=sys.stderr)
        return 2
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "recycling": None,  # 読み込んだ recycling.enabled
        "aluminium_versions": None,  # 読み込んだ automation.aluminium_versions（どちらの腕も入）
        "args": rest,
        "turns": 0,
        "discarded": {},  # "scrap|grp|period" → 都市鉱山に入った量
        "discarded_from": {},  # "捨てた財|grp|period" → recycling.discard に渡った量（単位）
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
    now_period = {"p": period(1)}
    ref = Unmet(market_mod)
    ref.install()  # market._by_group を包む（同じ注文を分けて足すだけ）

    original_discard = recycling.discard

    def discard(island, config, goods):
        # 都市鉱山に入れる物を、捨てた財ごとに数える（入のときだけ。渡った物をそのまま元へ渡す）
        if recycling.enabled(config):
            grp = "planned" if island.regime.get("economy") == "planned" else "other"
            for good, qty in goods.items():
                if qty > 0:
                    add(out["discarded_from"], f"{good}|{grp}|{now_period['p']}", qty / 1000)
        return original_discard(island, config, goods)

    # 呼ぶ側はどれもモジュールの名前 recycling.discard を引く（recycling.py の中は大域の名前）
    recycling.discard = discard

    def load_game(path=None):
        # 新しい財と施設は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        config.raw["recycling"]["enabled"] = on
        out["recycling"] = config.get("recycling.enabled")
        out["aluminium_versions"] = config.get("automation.aluminium_versions")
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
        # MI-70 はどちらの腕も入（入でない版なら、この測りは意味がないので止める）
        assert out["aluminium_versions"] is True
        assert ALU_AUTO in defs.facilities["shipyard"]["recipes"]
        assert ALU_AUTO in defs.facilities["auto_parts_plant"]["recipes"]
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            now_period["p"] = period(world.turn + 1)
            ref.new_turn()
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
                ref.island(island, key, start, food_goods)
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
    out.update(ref.out)
    with open(f"{name}.mi70.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.mi70.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
