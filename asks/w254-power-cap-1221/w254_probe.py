"""W-254（台帳 9b、倒れた発電所の後の停電）の直しの測り: 標準の計画の電気料金の上限の見直し
`autoplan.power_cap_review`（GT-51、既定は切）の切と入を full 16 組で比べる。game.yaml の値を替えるだけで、
計算は変えない。読むだけ。

- 腕: --arm off（切）・on（入）
- 数える物:
  - 線: 市場経済の島の電気の作れる量（市場に出た量 supply）が買いたい量の 95% に届かない島×ターン。崩れは
    simulate の出力。最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・
    物価指数（島の平均）。数え方は switches-on2-1221 の台本と同じ
  - 参考: 体制ごと（市場・混合・計画）に、電気の作れる量の不足・買えた量の不足（売れた量が買いたい量の 95% 未満）の
    島×ターン（全部と後半）、電気の値段の初めの値段に対する比の和、上限のある島×ターンと上限の比の和・最大、
    上限が初めの 2 倍より上の島×ターン、上限を付けた・替えた回（ログ price_cap_set）、火力の民営の参入・倒産・
    閉鎖のログ、最後の火力の数（民営・国営）。ログの種類ごとの数。参考の欄「買いたい量のうち買えなかった割合」
    （会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）、飢えで亡くなった人

    python w254_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name w254-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules import market as market_mod

SWITCH = "autoplan.power_cap_review"
THERMAL = "thermal_power_plant"
POWER_CAP = 2.0  # 標準の計画が初めに付ける上限（autoplan.POWER_CAP と同じ）
SHORT = 0.95  # 作れる量・買えた量が買いたい量のこの割合に届かないターンを「足りない」と数える

# --- 参考の欄の部品（unmet_reference.py と同じ） -------------------------------------------------

UNMET_TOP = {
    "food": ("household",),
    "hh_other": ("household",),
    "inputs": ("factory",),
    "build": ("factory", "equipment"),
    "repair": ("factory", "equipment"),
    "fac_other": ("factory",),
}
TAILS = (20, 50)  # 裾: 買えなかった割合がこの % 以上の島×ターン（境目は仮）
UNMET_KEYS = (
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)


def _add(d: dict, k: Any, v: float) -> None:
    d[k] = d.get(k, 0) + v


class Unmet:
    def __init__(self, market: Any) -> None:
        self.market = market
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, orders, filled, result=None):
            if result is None:
                res = original(config, orders, filled)
            else:
                res = original(config, orders, filled, result)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market.party_group(config, party)
                if g == market.GROUP_HOUSEHOLD:
                    cat = "hh"
                elif g in (market.GROUP_PRIVATE, market.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        market._by_group = by_group

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        _add(out["unmet_islands"], key, 1)
        vals: dict[str, list[float]] = {}
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price0 = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                if cat == "hh":
                    cat = "food" if m.good in food_goods else "hh_other"
                for c in (cat, *UNMET_TOP.get(cat, ())):
                    row = vals.setdefault(c, [0.0, 0.0])
                    row[0] += want * price0
                    row[1] += bought * price0
        for c, (want_v, got_v) in vals.items():
            if want_v <= 0:
                continue
            share = max(0.0, want_v - got_v) / want_v
            k2 = f"{c}|{key}"
            _add(out["unmet_sum"], k2, share)
            _add(out["unmet_n"], k2, 1)
            _add(out["unmet_want_real"], k2, want_v)
            _add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    _add(out[f"unmet_tail{tail}"], k2, 1)


# --- 数え ---------------------------------------------------------------------------------------


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無い・型が違えば止める（書き間違いで切のまま回さないように）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    if not isinstance(d[keys[-1]], type(value)):
        raise TypeError(f"{path}: {d[keys[-1]]!r} → {value!r}")
    d[keys[-1]] = value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def group_of(island: Any) -> str:
    economy = island.regime.get("economy")
    return economy if economy in ("market", "mixed", "planned") else "other"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ("off", "on") or not name:
        raise SystemExit("--arm off|on と --name が要る")
    turns_arg, _ = take(rest, "--turns")
    half = int(turns_arg) // 2 if turns_arg else 0
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": [SWITCH, arm == "on"],
        "turns": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "log_kinds": {},
        "power": {},  # "体制|全部か後半" → {数えの名前: 値}
        "cap_max": {},  # 体制 → 上限の初めの値段に対する比の一番大きい値
        "thermal_end": {},  # "体制|private か state" → 最後のターンの火力の数
    }
    gdp_history: list[float] = []
    ref = Unmet(market_mod)
    ref.install()
    prices0: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        set_switch(game.config.raw, SWITCH, arm == "on")
        defs, config = game.defs, game.config
        power = config.get("power.good")
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def add_power(key: str, k: str, v: float) -> None:
            row = out["power"].setdefault(key, {})
            row[k] = row.get(k, 0) + v

        def run_turn(world):
            ref.new_turn()
            report = run(world)
            out["turns"] += 1
            t = world.turn
            p = period(t)
            gdp = pop = cpi_sum = 0.0
            n = 0
            thermal: dict[str, int] = {}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                grp = group_of(island)
                plan_grp = "planned" if grp == "planned" else "other"
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                ref.island(island, f"{plan_grp}|{p}", prices0[island.id], food_goods)
                for entry in island.log:
                    _add(out["log_kinds"], entry.kind, 1)
                    args = entry.args or {}
                    if args.get("facility") == THERMAL and entry.kind in (
                        "private_entry",
                        "facility_bankrupt",
                        "facility_closing",
                        "facility_closed",
                    ):
                        _add(out["power"].setdefault(f"{grp}|all", {}), f"thermal_{entry.kind}", 1)
                    if entry.kind == "price_cap_set" and args.get("good") == power:
                        _add(out["power"].setdefault(f"{grp}|all", {}), "cap_set", 1)
                init = initial_prices(defs, config, base_resources(island)).get(power, 0)
                m = next((m for m in island.markets if m.good == power), None)
                cap = island.policy.price_cap.get(power)
                for seg in ("all", "late") if t > half else ("all",):
                    key = f"{grp}|{seg}"
                    add_power(key, "cells", 1)
                    if m is not None and m.demand > 0:
                        add_power(key, "demand_cells", 1)
                        if m.supply < m.demand * SHORT:
                            add_power(key, "cap_short", 1)
                        if m.volume < m.demand * SHORT:
                            add_power(key, "unmet", 1)
                    if init > 0:
                        add_power(key, "price_ratio", island.economy.prices.get(power, 0) / init)
                        if cap:
                            add_power(key, "capped", 1)
                            add_power(key, "cap_ratio", cap / init)
                            if cap > int(init * POWER_CAP):
                                add_power(key, "cap_raised", 1)
                if init > 0 and cap:
                    out["cap_max"][grp] = max(out["cap_max"].get(grp, 0.0), cap / init)
                for f in island.facilities:
                    if f.kind == THERMAL and f.built:
                        _add(thermal, f"{grp}|{f.owner}", 1)
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                people = sum(tile.population for tile in island.tiles)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += people
            out["thermal_end"] = thermal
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
    with open(f"{name}.w254.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w254.json"]
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("starved", "population")}))
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
