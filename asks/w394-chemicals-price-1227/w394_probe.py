"""w394-chemicals-price-1227: 化学品の値段が何倍にもなる件（台帳 W-394）と、1% 高いだけの値札が何か月も 1 つも売れない件
（W-410）を直す切り替え 3 つを、入にする前に測る。game.yaml の値を替えるだけで、計算は変えない。読むだけ。

  - MK-61 `firms.recipe_steady_inputs`: 作り方の見直しで、切れると止まる原料は、続けて買えるかも見る
  - MK-62 `market.fertilizer_gain_limit`: 畑の肥料に払える値段は、肥料なしで作るより得になる値段まで
  - MK-63 `market.unsold_ask_falls`: 値札が高くて 1 つも売れなかった売り手は、値札を下げる

- 腕: --arm off（今の main と同じ）・recipe（MK-61 と MK-62 だけ入）・all（3 つとも入）
- 数える物（どの腕も同じ数え方。grp は計画経済 planned とほか other、期間は 1〜60・61〜120・121〜180・181〜300・301〜）:
  - 初めの値段の 2・3・5 倍を超えた財×島×ターン（線は化学品の 2 倍）
  - 買い手がいるのに、値札が高くて 1 つも売れない売り手が、同じ値札のまま 2 か月以上続いた月（財ごと、計画経済でない島）
  - 財ごとの足りない割合（買えなかった量 ÷ 欲しかった量）の和と、欲しい人のいた島×ターン
  - 化学品（とほかの原料）が切れて止まった施設×ターン、肥料を使う畑、作り方ごとの施設×ターン（消費財・加工食品・繊維の
    工場と農場）、化学品を作る施設の数と稼働率
  - 参入・倒産・閉鎖入り・閉鎖、財ごとの売れた量と産出
  - 食べられた割合が 0.95 未満の島×ターン、飢えで亡くなった人、実質 GDP（島の GDP ÷ 物価指数 × 100）、失業率、人口、物価指数
  - 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）

    python w394_probe.py --arm off|recipe|all --scenario plan --seed 29 --turns 500 --name w394-all-full-plan-s29
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk

SWITCHES = ("firms.recipe_steady_inputs", "market.fertilizer_gain_limit", "market.unsold_ask_falls")
ARMS = {"off": (False, False, False), "recipe": (True, True, False), "all": (True, True, True)}
CHEM = "chemicals"
HIGH = (2, 3, 5)  # 初めの値段のこの倍を超えた
KINDS = ("farm", "consumer_goods_factory", "food_factory", "textile_mill")  # 作り方を数える施設（化学品を使う物が多い）
EVENTS = (
    "private_entry",
    "private_entry_small",
    "facility_bankrupt",
    "facility_closing",
    "facility_closed",
)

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


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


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
        # main 591e1a6c（#959）から、市場の記録に残る dict は、注文に出さなかった量を足した別の物に
        # 替わる（_with_left_out）。数える物は前と同じ（注文した量と約定した量）なので、そのまま引き継ぐ
        late = getattr(market, "_with_left_out", None)
        if late is None:
            return

        def with_left_out(island, good, groups, *keys):
            res = late(island, good, groups, *keys)
            found = side.get(id(groups))
            if found is not None and found[0] is groups:
                side[id(res)] = (res, found[1])
            return res

        market._with_left_out = with_left_out

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        add(out["unmet_islands"], key, 1)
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
            add(out["unmet_sum"], k2, share)
            add(out["unmet_n"], k2, 1)
            add(out["unmet_want_real"], k2, want_v)
            add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    add(out[f"unmet_tail{tail}"], k2, 1)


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


PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|recipe|all と --name が要る")
    values = dict(zip(SWITCHES, ARMS[arm], strict=True))
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": values,
        "turns": 0,
        "high": {},  # "倍|good|grp|period" → 初めの値段のこの倍を超えた島×ターン
        "stuck": {},  # "good|period" → 同じ値札で 2 か月以上 1 つも売れない月（計画経済でない島）
        "lack": {},  # "good|grp|period" → 足りない割合の和
        "wanted": {},  # 同じ鍵 → 欲しい人のいた島×ターン
        "stop": {},  # "財|kind|grp|period" → 原料が切れて止まった施設×ターン
        "recipes": {},  # "kind|作り方|grp|period" → 施設×ターン
        "makers": {},  # "kind|grp|period" → 化学品を作る施設の施設×ターン
        "makers_rate": {},  # 同じ鍵 → 稼働率の和
        "events": {},  # "出来事|kind|grp|period" → 数
        "volume": {},  # "good|period" → 島の市で売れた量の和
        "production": {},  # "good|period" → 産出の和
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "starved_by": {},  # "grp|period" → 飢えで亡くなった人
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "unemployment": {},  # "grp|period" → 失業率の和
        "islands": {},  # "grp|period" → 島×ターン
        "price_ratio_end": {},  # good → 最後のターンの値段 ÷ 初めの値段（島の中央値）
        "log_kinds": {},
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    tags: dict[tuple, tuple] = {}  # (島, 施設, 財) → (値札, 1 つも売れないまま続いた月)
    ref = Unmet(mk)
    ref.install()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in values.items():
            set_switch(game.config.raw, key, value)
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def stuck_tags(island, recs, p):
            """買い手がいるのに、値札が約定価格や気配より高くて 1 つも売れない売り手が続いた月。"""
            for f in island.facilities:
                if not f.built:
                    continue
                for g, (offered, sold, priced_out) in f.economy.get("sales", {}).items():
                    key, m = (island.id, f.id, g), recs.get(g)
                    if m is None or offered <= 0 or sold or priced_out < offered or m.demand <= m.volume:
                        tags.pop(key, None)
                        continue
                    ask, before = f.economy.get("ask", {}).get(g), tags.get(key)
                    tags[key] = (ask, before[1] + 1 if before and before[0] == ask else 1)
                    if tags[key][1] >= 2:
                        add(out["stuck"], f"{g}|{p}", 1)

        def run_turn(world):
            ref.new_turn()
            report = run(world)
            p = period(world.turn)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i, s = island.id, island.stats
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                add(out["islands"], key, 1)
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                ref.island(island, key, start, food_goods)
                recs = {m.good: m for m in island.markets}
                for g, m in recs.items():
                    add(out["volume"], f"{g}|{p}", m.volume)
                    unmet = mk.unmet_demand(island, config, m)
                    if m.demand > 0:
                        add(out["wanted"], f"{g}|{key}", 1)
                        if unmet > 0:
                            add(out["lack"], f"{g}|{key}", unmet / m.demand)
                for g, now in island.economy.prices.items():
                    for times in HIGH:
                        if start.get(g) and now > times * start[g]:
                            add(out["high"], f"{times}|{g}|{key}", 1)
                if grp == "other":
                    stuck_tags(island, recs, p)
                for f in island.facilities:
                    if not f.built:
                        continue
                    status = f.status or ""
                    if status.startswith("input:"):
                        add(out["stop"], f"{status.split(':')[1]}|{f.kind}|{key}", 1)
                    if f.kind in KINDS:
                        add(out["recipes"], f"{f.kind}|{f.recipe}|{key}", 1)
                    if fac.outputs_of(defs, f).get(CHEM):
                        add(out["makers"], f"{f.kind}|{key}", 1)
                        add(out["makers_rate"], f"{f.kind}|{key}", f.operating_rate)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    if entry.kind in EVENTS:
                        add(out["events"], f"{entry.kind}|{(entry.args or {}).get('facility', '?')}|{key}", 1)
                for k, value in s.items():
                    if k.startswith("production.") and value:
                        add(out["production"], f"{k.removeprefix('production.')}|{p}", value)
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                dead = int(s.get("population.starved", 0) or 0)
                out["starved"] += dead
                add(out["starved_by"], key, dead)
                add(out["unemployment"], key, s.get("unemployment", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            ratios: dict[str, list] = {}
            for i, start in prices0.items():
                island = world.islands.get(i)
                for g, now in island.economy.prices.items() if island is not None and island.has_economy else ():
                    if now and start.get(g):
                        ratios.setdefault(g, []).append(now / start[g])
            out["price_ratio_end"] = {g: round(statistics.median(v), 4) for g, v in sorted(ratios.items())}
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
    with open(f"{name}.w394.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w394.json"]
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("starved", "population")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
