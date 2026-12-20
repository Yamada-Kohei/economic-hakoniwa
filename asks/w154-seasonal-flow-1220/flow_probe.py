"""水力発電所の季節の流れとダムの湖の切り替え（climate.seasonal_flow、FM-87・W-154）の切／入の測り。

切 = 今のまま（湖が季節の流れを全部ならしたものとみて、年に 1 度の雨のぶれだけを見る）、入 = 気候帯の
月ごとの川の流れとダムの湖（全力の水の 2 か月分）。流れと湖は定義を読み込むときに入るので、台本が
game.yaml の値を読み込みの前に切り替える（版は同じ）。simulate を --gate --out つきで回し、毎ターン
数える（読むだけで、計算は変えない）:
- 電気: 不足（power.shortage）と、売れて届かなかった割合（power.short_supply）の島×ターンの和、不足が
  5% 以上の島×ターン（計画経済／ほか × 期間ごと、気候帯 × 月ごと）、発電量（production.electricity）
- 水力: 発電所×月の数・その月に使う水（全力の水を 1000）・湖の水・湖が空の発電所×月（気候帯 × 月ごと。
  入だけ）
- 発電所: 種類ごとの施設×ターン（期間ごと）と最後の数、工事を始めた・済んだ・閉鎖・倒産のログの数
- 実質の産出（measure の output.real と同じ）と実質 GDP（島の GDP ÷ 物価指数 × 100）を計画経済／ほか ×
  期間ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）、失業率、飢えで
  亡くなった人

    python flow_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fl-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import gate, nature, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import month_of, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.turn import Engine

HYDRO = "hydro_power_plant"
POWER = (HYDRO, "thermal_power_plant", "nuclear_power_plant")
LOGS = ("construction_started", "construction_done", "facility_closing", "facility_bankrupt")
BLACKOUT = 0.05  # 電気の不足がこれ以上の島×ターンを数える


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
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "island_turns": {},  # "grp|period" → 島×ターン
        "shortage": {},  # "grp|period" → 電気の不足の和
        "short_supply": {},  # "grp|period" → 売れて届かなかった割合の和
        "blackout": {},  # "grp|period" → 不足が 5% 以上の島×ターン
        "climate_turns": {},  # "climate|month" → 島×ターン（13 ターン目から）
        "climate_shortage": {},  # "climate|month" → 電気の不足の和（13 ターン目から）
        "climate_blackout": {},  # "climate|month" → 不足が 5% 以上の島×ターン（13 ターン目から）
        "electricity": {},  # "grp|period" → 発電量の和
        "hydro_months": {},  # "climate|month" → 水力発電所×月（13 ターン目から）
        "hydro_release": {},  # "climate|month" → その月に使う水の和（全力の水を 1000）
        "hydro_lake": {},  # "climate|month" → 湖の水の和（全力の水の 1 か月分を 1000）
        "hydro_dry": {},  # "climate|month" → 湖が空の水力発電所×月
        "plant_turns": {},  # "kind|period" → 発電所×ターン
        "plants_end": {},  # 種類 → 最後のターンの数
        "plant_logs": {},  # "log|kind|period" → ログの数
        "unemployment": {},  # "grp|period" → 失業率の和
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}

    def load_game(path=None):
        # 流れと湖は読み込みで定義に入る（切なら外す）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        config.raw["climate"]["seasonal_flow"] = on
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        water = defs.facilities[HYDRO]["recipes"]["default"]["water"]
        assert ("storage" in water) == on
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            m = month_of(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                zone = f"{nature.climate_of(island)}|{m}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                s = island.stats
                short = float(s.get("power.shortage", 0) or 0)
                add(out["island_turns"], key, 1)
                add(out["shortage"], key, short)
                add(out["short_supply"], key, float(s.get("power.short_supply", 0) or 0))
                add(out["blackout"], key, 1 if short >= BLACKOUT else 0)
                add(out["electricity"], key, float(s.get("production.electricity", 0) or 0))
                if t > 12:
                    add(out["climate_turns"], zone, 1)
                    add(out["climate_shortage"], zone, short)
                    add(out["climate_blackout"], zone, 1 if short >= BLACKOUT else 0)
                add(out["unemployment"], key, float(s.get("unemployment", 0) or 0))
                for f in island.facilities:
                    if f.kind not in POWER or not f.built:
                        continue
                    add(out["plant_turns"], f"{f.kind}|{p}", 1)
                    if f.kind == HYDRO and t > 12 and nature.FLOW in f.ext:
                        add(out["hydro_months"], zone, 1)
                        add(out["hydro_release"], zone, f.ext[nature.FLOW]["release"])
                        lake = f.ext.get(nature.LAKE, 0)
                        add(out["hydro_lake"], zone, lake)
                        add(out["hydro_dry"], zone, 1 if lake == 0 else 0)
                for e in island.log:
                    kind = e.args.get("facility", "")
                    if e.kind in LOGS and kind in POWER:
                        add(out["plant_logs"], f"{e.kind}|{kind}|{p}", 1)
                add(out["real_output"], key, gate.real_output(s, start))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            ends: dict[str, int] = {}
            for island in world.islands.values():
                for f in island.facilities:
                    if f.kind in POWER and f.built:
                        ends[f.kind] = ends.get(f.kind, 0) + 1
            out["plants_end"] = ends
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.flow.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.flow.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
