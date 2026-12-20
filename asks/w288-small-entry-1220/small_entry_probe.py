"""小さく建てる切り替え（firms.small_entry、FM-85・W-288）の切／入の測り。

建国の繊維工場と綿の作り方の農場を置かない形（PO-72 より前に建国した公開世界の島の形。台本が建国の施設の表から
除く。--shape standard なら除かない）で、切 = 今のまま、入 = 全力の工場では半分も売れず島に作り手のいない品を、
島の需要に合う大きさで建てる。台本が game.yaml の値を切り替える（版は同じ）。simulate を --gate --out つきで回し、
毎ターン数える（読むだけで、計算は変えない）:
- 衣料: 市場経済・混合経済の島×ターンのうち、買いたい量があって約定が買いたい量の 6 割未満の物と約定 0 の物（期間ごと）。
  衣料の産出、最後の値段 ÷ 初めの値段（島の中央値）
- 小さく建てた施設（ext["part"]）: 建った施設×ターンと、その状態（種類ごと）、参入（private_entry_small）・建て増し
  （private_growth）・大きくなった（facility_grown）・撤退（facility_closing）・倒産（facility_bankrupt）の数（種類ごと）
- 倒産と撤退の数（計画経済／ほか・期間ごと）
- 実質の産出（measure の output.real と同じ）を計画経済／ほか・期間ごとと財ごと・期間ごと、実質 GDP（島の GDP ÷
  物価指数 × 100 の合計）を期間ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）、
  飢えで亡くなった人

    python small_entry_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name se-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from types import MappingProxyType

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate
from hakoniwa_core.defs import defs as defs_mod
from hakoniwa_core.economy.prices import initial_prices

CLOTHING = "clothing"
SHORT = 0.6  # 約定が買いたい量のこの割合未満の島×ターン
LOGS = ("private_entry_small", "private_growth", "facility_grown", "facility_closing", "facility_bankrupt")


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str, default: str | None = None) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def without_mills(table):
    """建国の施設の表から、繊維工場と綿の作り方の農場を除く。"""
    out = {}
    for name, entry in table.items():
        e = dict(entry)
        e["facilities"] = tuple(
            f
            for f in entry["facilities"]
            if not (f["kind"] == "textile_mill" or (f["kind"] == "farm" and f.get("recipe") == "cotton"))
        )
        out[name] = MappingProxyType(e)
    return MappingProxyType(out)


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    shape, rest = take(rest, "--shape", "nomill")
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "shape": shape,
        "args": rest,
        "turns": 0,
        "cloth_turns": {},  # "grp|period" → 衣料の買いたい量がある島×ターン
        "cloth_short": {},  # 同じうち約定が買いたい量の 6 割未満
        "cloth_zero": {},  # 同じうち約定 0
        "cloth_demand": {},  # "grp|period" → 買いたい量の和
        "cloth_volume": {},  # "grp|period" → 約定量の和
        "cloth_production": {},  # "period" → 衣料の産出の和
        "cloth_price_end": 0.0,  # 最後のターンの衣料の値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）
        "small_turns": {},  # "kind|recipe" → 建った小さな施設×ターン
        "small_status": {},  # "kind|状態" → 同じ（状態は status の : の前。input: と input_price: は財まで）
        "small_logs": {},  # "log|kind" → 小さな施設のログの数（撤退・倒産は小さな施設の分）
        "failures": {},  # "log|grp|period" → 倒産・撤退の数（全部の施設）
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

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["small_entry"]["enabled"] = on
        if shape == "nomill":
            patched = without_mills(game.defs.tables["start_island"])
            defs_mod.Defs.start_island = property(lambda self: patched)
        defs, config = game.defs, game.config
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios = []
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
                rec = next((r for r in island.markets if r.good == CLOTHING), None)
                if rec is not None and rec.demand > 0:
                    add(out["cloth_turns"], key, 1)
                    add(out["cloth_demand"], key, rec.demand)
                    add(out["cloth_volume"], key, rec.volume)
                    if rec.volume < SHORT * rec.demand:
                        add(out["cloth_short"], key, 1)
                    if rec.volume <= 0:
                        add(out["cloth_zero"], key, 1)
                add(out["cloth_production"], p, s.get(f"production.{CLOTHING}", 0) or 0)
                now = island.economy.prices.get(CLOTHING)
                if grp == "other" and now and start.get(CLOTHING):
                    ratios.append(now / start[CLOTHING])
                for f in island.facilities:
                    if fac.PART not in f.ext or not f.built:
                        continue
                    add(out["small_turns"], f"{f.kind}|{f.recipe}", 1)
                    status = f.status or "full"
                    if not status.startswith(("input:", "input_price:")):
                        status = status.split(":")[0]
                    add(out["small_status"], f"{f.kind}|{status}", 1)
                for e in island.log:
                    if e.kind not in LOGS:
                        continue
                    kind = e.args.get("facility", "")
                    if e.kind in ("facility_closing", "facility_bankrupt"):
                        add(out["failures"], f"{e.kind}|{grp}|{p}", 1)
                        x, y = e.args.get("x", -1), e.args.get("y", -1)
                        at = island.facility_at(x, y) if x >= 0 and y >= 0 else None
                        if at is None or at.kind != kind or fac.PART not in at.ext:
                            continue
                    add(out["small_logs"], f"{e.kind}|{kind}", 1)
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
            if ratios:
                out["cloth_price_end"] = round(statistics.median(ratios), 4)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.small.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {k: out[k] for k in ("cloth_short", "real_gdp", "population")}, ensure_ascii=False
        ),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.small.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
