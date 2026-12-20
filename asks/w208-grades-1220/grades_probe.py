"""牧場・漁港・林業場の段階の切り替え（firms.ranch_fishery_lumber_grades、FM-86・W-208）の切／入の測り。

切 = 今のまま（段階は農場だけ）、入 = 牧場・漁港・林業場にも農場と同じ形の段階（機械化・近代化）を足す。段階は
定義を読み込むときに入るので、台本が game.yaml の値を読み込みの前に切り替える（版は同じ）。simulate を
--gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 段階: 施設の種類（農場・牧場・漁港・林業場）× 段階 × 計画経済／ほか × 期間ごとの施設×ターン、段階の工事を始めた・
  済んだログの数、燃料が手元に足りない段階の施設×ターン（fuel_share）、機械の割合が 7 割を切った段階の施設×ターン
- 働き手と産出: 4 種類の施設の雇った働き手の和と、肉・魚・木材・穀物の産出を初めの値段で数えた額（期間ごと）
- 失業率（島×ターンの平均）、食料の充足率 1 未満の島×ターン、飢えで亡くなった人
- 倒産と撤退の数（施設の種類ごと・全部、計画経済／ほか・期間ごと）
- 実質の産出（measure の output.real と同じ）を計画経済／ほか・期間ごとと財ごと・期間ごと、実質 GDP（島の GDP ÷
  物価指数 × 100 の合計）を期間ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）
- 最後のターンの肉・魚・木材・穀物・燃料の値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）

    python grades_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name gr-on-full-plan-s1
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

SWITCH = "ranch_fishery_lumber_grades"
KINDS = ("farm", "ranch", "fishing_port", "lumber_camp")
PRIMARY = ("ranch", "fishing_port", "lumber_camp")  # 切り替えで段階が入る施設
GOODS = {"grain": "farm", "meat": "ranch", "fish": "fishing_port", "wood": "lumber_camp"}
PRICED = ("grain", "meat", "fish", "wood", "fuel")
LOGS = ("grade_started", "grade_done", "facility_closing", "facility_bankrupt")
WORN = 700  # 機械の割合（1000 分の 1）がこれを切った段階の施設を数える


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
        "grades": {},  # "kind|grade|grp|period" → 施設×ターン
        "grade_logs": {},  # "log|kind|grp|period" → 段階の工事のログの数
        "fuel_short": {},  # "kind|grp|period" → 燃料が手元に足りない段階の施設×ターン
        "worn": {},  # "kind|grp|period" → 機械の割合が 7 割を切った段階の施設×ターン
        "workers": {},  # "kind|grp|period" → 雇った働き手の和
        "output_value": {},  # "kind|grp|period" → その施設の作る物の産出 × 初めの値段
        "unemployment": {},  # "grp|period" → 失業率の和（島×ターン）
        "island_turns": {},  # "grp|period" → 島×ターン
        "food_short": {},  # "grp|period" → 食料の充足率 1 未満の島×ターン
        "failures": {},  # "log|kind|grp|period" → 倒産・撤退の数（kind は施設の種類か all）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_goods": {},  # "period|good" → 実質の産出の和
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
        # 段階は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        config.raw["firms"][SWITCH] = on
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        assert bool(fac.grade_steps(defs, "ranch")) == on
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios: dict[str, list[float]] = {g: [] for g in PRICED}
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
                food = s.get("food.ratio")
                if food is not None and food < 1:
                    add(out["food_short"], key, 1)
                for f in island.facilities:
                    if f.kind not in KINDS or not f.built or not fac.on_map(f):
                        continue
                    grade = fac.grade_of(f)
                    add(out["grades"], f"{f.kind}|{grade}|{key}", 1)
                    add(out["workers"], f"{f.kind}|{key}", f.workers)
                    if grade:
                        if f.economy.get(fac.FUEL_SHARE, fac.FULL) < fac.FULL:
                            add(out["fuel_short"], f"{f.kind}|{key}", 1)
                        if fac.machine_ratio(f) < WORN:
                            add(out["worn"], f"{f.kind}|{key}", 1)
                for good, kind in GOODS.items():
                    made = float(s.get(f"production.{good}", 0) or 0)
                    add(out["output_value"], f"{kind}|{key}", made * start.get(good, 0))
                for e in island.log:
                    if e.kind not in LOGS:
                        continue
                    kind = e.args.get("facility", "")
                    if e.kind.startswith("grade_"):
                        add(out["grade_logs"], f"{e.kind}|{kind}|{key}", 1)
                        continue
                    add(out["failures"], f"{e.kind}|all|{key}", 1)
                    if kind in KINDS:
                        add(out["failures"], f"{e.kind}|{kind}|{key}", 1)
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
                if grp == "other":
                    for g in PRICED:
                        now = island.economy.prices.get(g)
                        if now and start.get(g):
                            ratios[g].append(now / start[g])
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
    with open(f"{name}.grades.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.grades.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
