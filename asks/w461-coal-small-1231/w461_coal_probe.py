"""w461-coal: 計画経済の国の発電所の備えの買い足しを国営の商社に見せる直し（FM-105 の下書き `power.fuel_reserve_in_plan`、台帳 W-461）と、
圏で足りない分を、輸出できる国の余り（作り手がふだん持つ在庫を超えた売れ残り）からすぐ引き受ける直し（FX-128 の下書き
`trade.export_picks_up_spares`、台帳 W-462）を、小さい世界で数える調べ。どちらも既定は切。game.yaml の値を替えるだけで、計算は変えない。

- 腕: --arm free（今の main と同じ直しが入。元）・plan（FM-105 を足す）・spare（FM-105 と FX-128 を足す）
- 数える物は w457_unsold_probe.py と同じで、次の物を足した: 石炭の産出（made）、圏の石炭の買い・売り・約定（bloc）、
  輸出に向けている国の石炭の売れ残りと余り（left）、島ごとの停電の月（dark。121 ターン目から）

    python w461_coal_probe.py --arm free|plan|spare --scenario small --seed 201 --turns 500 --name w461-plan-small-s201
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import export_plan
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules import production as pr
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import blocs, fx_priority, swap, traders

SWITCHES = (
    "planning.food_queue",
    "trade.plan_import_hold",
    "power.fuel_pays_ask",
    "trade.unsold_frees_capacity",
    "power.fuel_reserve_in_plan",
    "trade.export_picks_up_spares",
)
ARMS = {
    "free": (True, True, True, True, False, False),
    "plan": (True, True, True, True, True, False),
    "spare": (True, True, True, True, True, True),
}
SHORT = 0.02  # 買えなかった量が売りの量のこの割合を超えれば「足りない」
POWER_SHORT = 0.97  # 売りが買いたい量のこの割合を下回れば停電（w364 の測りと同じ）
MONEY = (
    "fx.holdings",
    "fx.reserves",
    "fx.swap.borrowed",
    "treasury",
    "fiscal.out.price_gap_subsidy",
)
MOOD = ("politics.support", "politics.stability", "happiness", "plan.queue", "plan.forced_saving")
EVENTS = (
    "private_entry",
    "private_entry_small",
    "private_growth",
    "grade_started",
    "facility_bankrupt",
    "facility_closed",
    "facility_closing",
)
PRICED = ("coal", "electricity", "meat", "food", "stone")  # 値段の倍率を数える財
BUILDERS = ("quarry", "building_materials_plant", "contractor")  # 建設の側（ネオン #10320 の見る物）
MADE = ("stone", "building_materials", "steel", "meat", "food", "coal")  # 産出を数える財
PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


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


def group(island: Any) -> str:
    return "planned" if island.regime.get("economy") == "planned" else "other"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm free|plan|spare と --name が要る")
    began = time.time()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": dict(zip(SWITCHES, ARMS[arm], strict=True)),
        "turns": 0,
        "bought": {},  # "good|grp|period" → 家計が買えた量の和
        "people": {},  # "grp|period" → 人口の和（島×ターン）
        "short": {},  # "good|grp|period" → 足りない島×ターン
        "depth": {},  # 同じ島×ターンの、足りない割合の和（売りが 1 つも無い物は 1）
        "no_offer": {},  # "good|grp|period" → 欲しい人がいるのに、売りが 1 つもない島×ターン
        "goods_depth": {},  # "good|grp" → 全部の財の、同じ見方の足りない割合の和（121 ターン目から）
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "starved": 0,
        "power": {},  # "grp|period" → {cells, short}
        "unplugged": {},  # "kind|owner|grp|period" → 発電のある送電網につながっていない施設×ターン
        "power_why": {},  # 停電の月の発電所: "kind|止まっているわけ|grp|period" → 施設×ターン（none は発電所なし）
        "trade": {},  # "import.財|grp|period"・"export.財|…" → 額の、年の GDP に対する割合の和
        "money": {},  # "名前|grp|period" → 年の GDP（そのターンの GDP × 12）に対する割合の和
        "mood": {},  # "名前|grp|period" → 和
        "loan": {},  # "period" → {cells, want, short, quota, guarded, late, late_gdp, paid, again}（計画経済の島×ターン。
        # paid は国営の商社の外貨を利子と古い元本に回した月、again はその同じ商社と通貨で借りもした月）
        "loan_end": {},  # 終わりのターンの、再編で減った借り・免除された利子の累計の、年の GDP に対する割合の和
        "held": {},  # "財|period" → [島×ターン, 狙う量, 持つ量, 手元と途中の荷, 持つ量 0 の島×ターン]（計画経済の輸入）
        "rates": {},  # "kind|period" → 稼働率の和（計画経済の島の建った施設。1 が全力）
        "starving": {},  # "kind|財|period" → 原料が無くて止まっている施設×ターン（計画経済の島）
        "tiers": {},  # 財 → 外貨を使う順の段（1 燃料と主食、2 設備、3 原料と部品、4 消費財）
        "prices": {},  # "good|grp|period" → [島×ターン, 初めの値段に対する倍率の和]
        "late": {},  # "good|grp|period" → [島×ターン, 量]（言い値で買い足した分）
        "whys": {},  # "向き|財|わけ|period" → 施設×ターン（計画経済の島の国営の商社）
        "builders": {},  # "kind|grp|period" → 建設の側の施設の稼働率の和（1 が全力）
        "made": {},  # "good|grp|period" → 産出の和（千単位）
        "jobless": {},  # "grp|period" → [島×ターン, 失業率 20% 超え, 失業率の和]
        "events": {},  # "event|kind|grp|period"
        "fac_turns": {},  # "kind|grp|period" → 建った施設の施設×ターン
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "bloc": {},  # "財|period" → [買い, 売り, 約定, 買えなかった量]（千単位。圏の合計）
        "left": {},  # "財|period" → [売れ残り, うち余り]（千単位。輸出に向けている国の合計）
        "dark": {},  # "島|grp" → 停電の月（121 ターン目から）
        "log_kinds": {},
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "seconds": 0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}  # 島 → 初めの値段
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for name_, value in zip(SWITCHES, ARMS[arm], strict=True):
            set_switch(game.config.raw, name_, value)
        defs, config = game.defs, game.config
        foods = {g for g, d in defs.goods.items() if "food" in d}
        power = config.get("power.good")
        run = game.engine.run_turn
        out["tiers"] = {g: fx_priority(defs, g) for g in defs.goods}  # 書いていない財は 3 段（ゲームの既定と同じ）

        def plants(island: Any) -> list[str]:
            """建った発電所ごとの「種類|止まっているわけ」（full は全力）。1 つもなければ none。"""
            return [
                f"{f.kind}|{f.status or 'full'}"
                for f in island.facilities
                if f.built and power in fac.recipe_of(defs, f)["outputs"]
            ] or ["none|-"]

        def look(island: Any, turn: int) -> tuple[float, int, float]:
            grp, p = group(island), period(turn)
            key = f"{grp}|{p}"
            s = island.stats
            for r in island.markets:
                if r.good == power:
                    row = out["power"].setdefault(key, {"cells": 0, "short": 0})
                    if r.demand > 0:
                        row["cells"] += 1
                        if r.supply < r.demand * POWER_SHORT:
                            row["short"] += 1
                            if turn > 120:
                                add(out["dark"], f"{island.id}|{grp}", 1)
                            for why in plants(island):
                                add(out["power_why"], f"{why}|{key}", 1)
                    continue
                unmet = mk.unmet_demand(island, config, r)
                lack = unmet - max(0, r.supply - r.volume)
                if r.supply <= 0 < unmet:
                    part = 1.0
                elif lack > SHORT * r.supply:
                    part = lack / (unmet + r.volume)
                else:
                    continue
                if turn > 120:
                    add(out["goods_depth"], f"{r.good}|{grp}", part)
                if r.good in foods:
                    add(out["depth"], f"{r.good}|{key}", part)
                    add(out["short"] if r.supply > 0 else out["no_offer"], f"{r.good}|{key}", 1)
            dark = pr.unplugged_users(island, defs, power)
            for f in island.facilities:
                if not f.built:
                    continue
                add(out["fac_turns"], f"{f.kind}|{key}", 1)
                if f.kind in BUILDERS:
                    add(out["builders"], f"{f.kind}|{key}", f.operating_rate / 1000)
                for g, q in fac.outputs_of(defs, f).items():
                    if g in MADE:
                        add(out["made"], f"{g}|{key}", fac.scale(q, f.operating_rate) / 1e6)
                if grp == "planned":
                    add(out["rates"], f"{f.kind}|{p}", f.operating_rate / 1000)
                    if (f.status or "").startswith("input:"):
                        add(out["starving"], f"{f.kind}|{f.status[6:]}|{p}", 1)
                if f.id in dark:
                    add(out["unplugged"], f"{f.kind}|{f.owner}|{key}", 1)
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
                if entry.kind in EVENTS:
                    add(
                        out["events"],
                        f"{entry.kind}|{(entry.args or {}).get('facility', '?')}|{key}",
                        1,
                    )
            got = island.scratch.get("household_bought") or {}
            for g in foods:
                if got.get(g):
                    add(out["bought"], f"{g}|{key}", got[g])
            first = prices0.setdefault(island.id, initial_prices(defs, config, island.resources))
            for g in PRICED:
                if first.get(g) and island.economy.prices.get(g):
                    row = out["prices"].setdefault(f"{g}|{key}", [0, 0.0])
                    row[0] += 1
                    row[1] += island.economy.prices[g] / first[g]
            for name_, value in s.items():
                if name_.startswith("power.fuel_late.") and value:
                    row = out["late"].setdefault(f"{name_[16:]}|{key}", [0, 0.0])
                    row[0] += 1
                    row[1] += value
            year = 12 * float(s.get("gdp", 0) or 0)
            for name_, value in s.items():
                if year > 0 and name_.startswith(("import.", "export.")) and value:
                    add(out["trade"], f"{name_}|{key}", value / year)
            for name_ in MONEY:
                if year > 0 and s.get(name_):
                    add(out["money"], f"{name_}|{key}", s[name_] / year)
            for name_ in MOOD:
                if s.get(name_):
                    add(out["mood"], f"{name_}|{key}", s[name_])
            if grp == "planned":
                names = ("cells", "want", "short", "quota", "guarded", "late", "late_gdp", "paid", "again")
                row = out["loan"].setdefault(p, dict.fromkeys(names, 0))
                for f in traders.traders_of(island, config):
                    for g, item in traders.goods_of(f).items():
                        if item.get("dir") in (traders.IMPORT, traders.EXPORT):
                            way = "import" if item["dir"] == traders.IMPORT else "export"
                            add(out["whys"], f"{way}|{g}|{item.get('why') or 'none'}|{p}", 1)
                        if item.get("dir") == traders.IMPORT:
                            cell = out["held"].setdefault(f"{g}|{p}", [0, 0, 0, 0, 0])
                            for n, v in enumerate(
                                (1, item.get("m", 0), item.get("hold") or 0, item["held"][0])
                            ):
                                cell[n] += v
                            cell[4] += not item.get("hold")
                state = export_plan.state_of(island)
                have, goal = state.get("held") or {}, state.get("reserve") or {}
                row["cells"] += 1
                row["want"] += any(s.get(f"{export_plan.BORROW}.want.{r}") for r in (1, 2))
                row["short"] += any(s.get(f"{export_plan.BORROW}.short.{r}") for r in (1, 2))
                row["quota"] += bool(s.get(f"{export_plan.BORROW}.stop.quota"))
                row["guarded"] += any(have.get(c, 0) < v for c, v in goal.items())
                row["paid"] += any(k[0] == island.id for k in paid)
                row["again"] += any(k[0] == island.id for k in paid & lent)
            ratio = s.get("food.ratio")
            if ratio is not None and ratio < 0.95:
                add(out["underfed"], key, 1)
            out["starved"] += int(s.get("population.starved", 0) or 0)
            idle = float(s.get("unemployment", 0) or 0)
            row = out["jobless"].setdefault(key, [0, 0, 0.0])
            row[0] += 1
            row[1] += idle > 0.2
            row[2] += idle
            cpi = float(s.get("cpi", 0) or 0)
            real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            add(out["real_gdp_by"], key, real)
            living = sum(tile.population for tile in island.tiles)
            add(out["people"], key, living)
            return real, living, cpi

        def loans(world: Any) -> None:
            """計画経済の島の、1 年を超えた元本と、再編・免除の累計（年の GDP に対する割合）。"""
            end = {"relieved": 0.0, "waived": 0.0, "waived_planned": 0.0}
            planned = {str(i.id) for i in world.islands.values() if group(i) == "planned"}
            for island in world.islands.values():
                year = 12 * float(island.stats.get("gdp", 0) or 0)
                if not island.has_economy or year <= 0:
                    continue
                end["waived"] += swap.waived_value(island) / year
                end["waived_planned"] += sum(  # うち、計画経済の島が借りた分
                    fxrates.to_own(island, int(c), sum(v for who, v in rows.items() if str(who) in planned))
                    for c, rows in swap.waived(island).items()
                ) / year
                if group(island) != "planned":
                    continue
                late = sum(
                    fxrates.to_own(island, int(c), swap.overdue(world, island, int(c)))
                    for c in list(swap.owed(island))
                )
                row = out["loan"][period(world.turn)]
                row["late"] += late > 0
                row["late_gdp"] += late / year
                end["relieved"] += swap.relieved_value(island, as_lender=False) / year
            out["loan_end"] = end

        def coal(world: Any) -> None:
            """圏の石炭の売り買いと、輸出に向けている国の石炭の売れ残り・余り（千単位）。"""
            p = period(world.turn)
            row = out["bloc"].setdefault(f"coal|{p}", [0.0, 0.0, 0.0, 0.0])
            for b in blocs.blocs(world):
                d, u, v = (b.get(k, {}).get("coal", 0) for k in ("demand", "supply", "volume"))
                for n, q in enumerate((d, u, v, max(0, d - v))):
                    row[n] += q / 1e6
            cell = out["left"].setdefault(f"coal|{p}", [0.0, 0.0])
            for island in world.islands.values():
                if not island.has_economy or "coal" not in traders.exporting_blocs(island, config, world.turn):
                    continue
                rec = next((r for r in island.markets if r.good == "coal"), None)
                cell[0] += traders.home_supply(island, rec)[1] / 1e6
                cell[1] += traders.spare_stock(island, defs, config, rec) / 1e6

        # このターンに、国営の商社の外貨を返済に回した（paid）・商社のために借りた（lent）、(島, 主体, 通貨)
        paid: set[tuple[int, str, int]] = set()
        lent: set[tuple[int, str, int]] = set()
        pay_, borrow_ = export_plan.pay_to_central_bank, export_plan.borrow_for_imports

        def pay(world, island, entity, currency, amount):
            moved = pay_(world, island, entity, currency, amount)
            if moved > 0:
                paid.add((island.id, entity, currency))
            return moved

        def borrow(world, island, config, entity, currency, *rest):
            got = borrow_(world, island, config, entity, currency, *rest)
            if got[0] > 0:
                lent.add((island.id, entity, currency))
            return got

        export_plan.pay_to_central_bank, export_plan.borrow_for_imports = pay, borrow

        def run_turn(world):
            paid.clear()
            lent.clear()
            report = run(world)
            out["turns"] += 1
            seen = [look(i, world.turn) for i in world.islands.values() if i.has_economy]
            loans(world)
            coal(world)
            gdp_history.append(sum(r for r, _, _ in seen))
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(sum(n for _, n, _ in seen))
            cpis = [c for _, _, c in seen if c]
            out["cpi_mean"] = sum(cpis) / len(cpis) if cpis else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["seconds"] = round(time.time() - began)
    with open(f"{name}.w461.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w461.json"]
    print(
        "simulate の戻り値",
        code,
        arm,
        out["turns"],
        "ターン",
        out["seconds"],
        "秒 人口",
        out["population"],
        "飢え",
        out["starved"],
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
