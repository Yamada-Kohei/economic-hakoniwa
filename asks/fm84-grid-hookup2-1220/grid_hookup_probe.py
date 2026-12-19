"""民営の工場の引き込みの送電線（firms.grid_hookup、FM-84。W-200 の残り・台帳 C6）の切／入の測り。

切 = 今のまま（民営の工場は送電線を引かない）、入 = 電力を使う民営の工場を発電所のある送電網から離れたマスに
建てるとき、つなぐ送電線の資材と人手を工事に足して完成のときに引き、居抜きの売りでつながっていない施設を
買わない。台本が game.yaml の値を切り替える（版は同じ）。simulate を --gate --out つきで回し、毎ターン数える
（読むだけで、計算は変えない）:
- 建った施設のうち状態が「送電網につながっていない」（no_grid）の施設×ターンを、持ち主（民営／国営）・期間
  （1〜60・61〜120・121〜）ごとに。民営の no_grid の施設の数と、そのうち一度も動かなかった数
- 撤退（_exit_signal が真）のうち、そのときの状態が no_grid だった数（持ち主ごと）
- 民営の参入の工事のうち引き込みの送電線を持つ物の数と線のマスの数、それが建ち終えた数
- 参入しなかったわけが no_grid の島×ターン、店が入らなかったわけが no_grid_town（枠の空いた町がどれも発電所のある
  送電網につながっていない。2 版）の島×ターン
- no_grid の施設×ターンを、島に発電所（建っているもの）が 1 つでもあるか（plants）、1 つもないか（plantless。島じゅうの
  停電）で分けた数。施設ごとの記録の 6 番目は、そのうち島に発電所が 1 つもなかったターン数
- 居抜きの売りに出ていて、発電所のある送電網につながっていない、電力を使う施設×ターン
- 財ごとの産出（期間ごと）、実質の産出（作った量を島の初めの値段で数えた額。measure の output.real と同じ）
- 実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）: 最後の 50 ターンの平均。最後のターンの人口・物価指数（島の
  平均）、飢えで亡くなった人

    python grid_hookup_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name gh-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

import hakoniwa_core.modules.firms as firms_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate
from hakoniwa_core.economy import is_on_sale
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules.production import unplugged_users
from hakoniwa_core.state import OWNER_PRIVATE

NO_GRID = "no_grid"
NO_GRID_TOWN = "no_grid_town"


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def owner_of(f) -> str:
    return "private" if f.owner == OWNER_PRIVATE else "state"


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
        "no_grid_turns": {},  # "private|t1_60" → 施設×ターン
        "no_grid_facilities": {},  # "島:施設" → [持ち主, 種類, 初めのターン, ターン数, 動いたことがあるか]
        "no_grid_exits": {},  # "private" → 撤退の数（そのときの状態が no_grid）
        "exits": {},  # "private" → 撤退の数（全部）
        "hookup_sites": 0,  # 引き込みの送電線を持つ民営の参入の工事
        "hookup_tiles": {},  # 線のマスの数 → 工事の数
        "hookup_built": 0,  # そのうち建ち終えた数
        "block_no_grid": 0,  # 参入しなかったわけが no_grid の島×ターン
        "block_no_grid_town": 0,  # 店が入らなかったわけが no_grid_town の島×ターン（2 版）
        "no_grid_split": {},  # "private|plantless" / "private|plants" → 施設×ターン
        "sale_unplugged": 0,  # 居抜きの売りに出ている、つながっていない、電力を使う施設×ターン
        "private_entries": 0,  # 民営の参入の工事（初めて見た数）
        "goods": {},  # "t1_60|good" → 産出の量の和
        "real_output": {},  # "t1_60" → 実質の産出の和
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    ran: set[str] = set()
    sites: dict[str, bool] = {}  # "島:施設" → 引き込みの送電線を持つか（工事を初めて見たとき）
    built_seen: set[str] = set()

    original_exit = firms_mod.EntryExit._exit_signal

    def exit_signal(island, ctx, f, rate, waiting=False, *, actual_books=None):
        result = original_exit(island, ctx, f, rate, waiting, actual_books=actual_books)
        if result:
            who = owner_of(f)
            add(out["exits"], who, 1)
            if (f.status or "").startswith(NO_GRID):
                add(out["no_grid_exits"], who, 1)
        return result

    firms_mod.EntryExit._exit_signal = staticmethod(exit_signal)

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["grid_hookup"] = on
        defs, config = game.defs, game.config
        power = config.get("power.good")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                block = island.economy.finance.get("entry_block") or {}
                if block.get("reason") == NO_GRID:
                    out["block_no_grid"] += 1
                elif block.get("reason") == NO_GRID_TOWN:
                    out["block_no_grid_town"] += 1
                has_plant = any(
                    f.built and fac.located(f) and fac.recipe_of(defs, f)["outputs"].get(power)
                    for f in island.facilities
                )
                unplugged = None
                for f in island.facilities:
                    key = f"{i}:{f.id}"
                    if not f.built:
                        if f.ext.get("private_entry") and key not in sites:
                            hookup = f.ext.get(fac.HOOKUP)
                            sites[key] = bool(hookup)
                            out["private_entries"] += 1
                            if hookup:
                                out["hookup_sites"] += 1
                                add(out["hookup_tiles"], str(len(hookup.get("tiles", ()))), 1)
                        continue
                    if key not in built_seen:
                        built_seen.add(key)
                        if sites.get(key):
                            out["hookup_built"] += 1
                    if f.operating_rate > 0:
                        ran.add(key)
                    if (f.status or "").startswith(NO_GRID):
                        who = owner_of(f)
                        add(out["no_grid_turns"], f"{who}|{p}", 1)
                        rec = out["no_grid_facilities"].get(key)
                        if rec is None:
                            rec = out["no_grid_facilities"][key] = [who, f.kind, t, 0, False, 0]
                        rec[3] += 1
                        rec[4] = rec[4] or key in ran
                        split = "plants" if has_plant else "plantless"
                        add(out["no_grid_split"], f"{who}|{split}", 1)
                        if not has_plant:
                            rec[5] += 1
                    if is_on_sale(f) and fac.on_map(f):
                        if unplugged is None:
                            unplugged = unplugged_users(island, defs, power)
                        if f.id in unplugged:
                            out["sale_unplugged"] += 1
                s = island.stats
                prices = prices0[i]
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        add(out["goods"], f"{p}|{k.removeprefix('production.')}", v)
                add(out["real_output"], p, gate.real_output(s, prices))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.grid.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {k: out[k] for k in ("no_grid_turns", "hookup_sites", "real_gdp", "population")},
            ensure_ascii=False,
        ),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.grid.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
