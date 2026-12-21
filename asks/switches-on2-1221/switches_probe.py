"""既定が切の切り替えを入にする前の組み合わせの測り（2026-12-21 本人「適切なタイミングでオンにしてください」）。

switches-on2-1221。switches-on-1221 の土台を、FX-102（W-352 `fx.import_due_bid`、PR #903。既定を入にする予定）を
入にした形に替えた版。ネオンの見直し #9665 の 2 節「FX-102 が入ると為替・貿易の土台が動くので、ほかの切り替えを
入にする判定は FX-102 入の main で比べ直すのが安全（W-354 の FX-103 は要る、W-349 の FX-101 は勧める、W-351 の
FM-83 は入にする直前に最新の main で）」に合わせた。

スレッド「台帳の次の作業を進める」で作り、測りの線と見直しが済んだ（か済む見込みの）切り替え 13 個を全部入にした
世界（入）と、全部切の世界（切）を比べる。どちらの腕も下の BASE（FX-102）を入にする（切は「FX-102 を入にした後の
main」と同じ動き）。1 つずつの測りは済んでいて、ここでは一緒に入れたときに世界の線（崩れ・実質 GDP・人口・物価・
飢え）が崩れないかを見る。game.yaml の値を切り替えるだけで、計算は変えない。

- 腕: --arm off（全部切）、on（下の SWITCHES を全部入）、w279（household.food_share_pass だけ入。W-279 の
  ネオンの見直し #9577 の「入にする前に物価が上に寄ったわけを見る」の記録の回し）
- --records を付けると、島ごとの物価指数・GDP・人口を毎ターン、島の市場の財ごとの値段を 3 ターンおきに
  <name>.rec.json.gz に書く（W-279 の切と入の離れ始めを島・財・ターンで探す）
- 数える物（読むだけ）:
  - 線: 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数
    （島の平均）、飢えで亡くなった人。崩れの数は simulate の出力。数え方は fx105-reexport-unsold2-1221 の台本と同じ
  - 参考の欄「買いたい量のうち買えなかった割合」（崩れの数え方の会議 #9482 の結論 #9614、ネオンの返事 #9623）:
    下の Unmet。部品 unmet_reference.py と同じ数え方（市場の _by_group に W-346 の引数 result が足されたのに
    合わせて、その引数をそのまま渡す）
  - ログの種類ごとの数（切り替えが動いたかを見る）
  - 見張り（#9665 の「計画経済の輸入の線 0.95 に近い」）: 島の輸入の額（trade.imports）を島の物価指数で割った
    値の和を、計画経済の島とそうでない島に分け、前半と後半（--turns の半分より後）に分けて数える。W-352 の測りの
    「届いた輸入」（決まった値段で重みづけた量）とは数え方が違う
  - PO-73 のネオンの見直し #9583 の「入にする前に見る物」の 2: 繊維工場が化学品を使わない作り方（綿）のときに
    持っている化学品（施設×ターンと量）、そのとき手元から減った量（売ったか、ほかへ出た量）と、そのときの島の
    化学品の値段の初めの値段に対する比、化学繊維から綿へ替えた回とそのときの手元の化学品

    python switches_probe.py --arm off|on|w279 [--records] --scenario plan --seed 1 --turns 500 --name so2-on-full-plan-s1
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate, stock
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as market_mod

# どの腕でも入にする土台（名前, 入の値, 台帳の番号）。FX-102 を入にした後の main に合わせる
BASE = (("fx.import_due_bid", True, "W-352 FX-102（PR #903、入にする予定）"),)

# 入にする切り替え（名前, 入の値, 台帳の番号）
SWITCHES = (
    ("firms.receiver_awaits_cargo", True, "W-351 FM-83"),
    ("trade.bloc_average_buyers", True, "W-349 FX-101"),
    ("trade.order_funding", True, "W-354 FX-103"),
    ("loans.pledge_keep_food", True, "W-238 BK-58"),
    ("household.food_within_budget", True, "W-238 MK-55"),
    ("power.owners_keep_food", True, "W-238 LB-50"),
    ("firms.small_entry.enabled", True, "W-288 FM-85"),
    ("household.food_share_pass", True, "W-279 LB-49"),
    ("firms.closing_repay.enabled", True, "W-80 FM-89"),
    ("firms.grid_hookup", True, "W-356 FM-84"),
    ("founding.carried_inputs.chemicals", 30, "PO-73"),
    ("housing.eviction.enabled", True, "W-287 PO-74"),
    ("trade.reexport_unsold_imports", True, "台帳 C4 FX-105"),
)
ARMS = {
    "off": (),
    "on": tuple((name, value) for name, value, _ in SWITCHES),
    "w279": (("household.food_share_pass", True),),
}
MILL = "textile_mill"
CHEM = "chemicals"
PRICE_EVERY = 3  # --records の財ごとの値段を書く間隔（ターン）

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


# --- 切り替えと数え ---------------------------------------------------------------------------


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無い・型が違えば止める（書き間違いで切のまま回さないように）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    old = d[keys[-1]]
    if isinstance(old, bool) != isinstance(value, bool) or not isinstance(value, type(old)):
        raise TypeError(f"{path}: {old!r} → {value!r}")
    d[keys[-1]] = value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    records = "--records" in rest
    rest = [a for a in rest if a != "--records"]
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on|w279 と --name が要る")
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "base": [[name, value] for name, value, _ in BASE],
        "switches": [list(x) for x in ARMS[arm]],
        "turns": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "log_kinds": {},  # ログの種類 → 数（島 × ターンの和）
        "imp_real": {},  # "体制の分け|前半か後半" → 輸入の額 ÷ 物価指数 × 100 の和（見張り）
        "imp_cells": {},  # 同じ分けの島×ターンの数
        # PO-73 の 2（"体制の分け|期間" ごと）
        "chem_idle_cells": {},  # 化学品を使わない作り方の繊維工場が化学品を持っていた施設×ターン
        "chem_idle_qty": {},  # そのときの手元の化学品の和（量×ターン）
        "chem_idle_out": {},  # そのとき前のターンより手元が減った量
        "chem_idle_out_price": {},  # 減った量 × その島の化学品の値段の初めの値段に対する比 の和
        "chem_switch": {},  # 化学繊維から綿へ替えた回（手元に化学品があった回）
        "chem_switch_qty": {},  # そのときの手元の化学品
    }
    rec: dict[str, Any] = {"price_every": PRICE_EVERY, "islands": {}}
    gdp_history: list[float] = []
    ref = Unmet(market_mod)
    ref.install()
    prices0: dict[int, dict] = {}
    last_mill: dict[tuple[int, int], tuple[int, bool]] = {}  # (島, 施設) → (手元の化学品, 化学品を使う作り方か)
    turns_arg, _ = take(rest, "--turns")
    half = int(turns_arg) // 2 if turns_arg else 0
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value, _ in BASE:
            set_switch(game.config.raw, key, value)
        for key, value in ARMS[arm]:
            set_switch(game.config.raw, key, value)
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            ref.new_turn()
            report = run(world)
            out["turns"] += 1
            t = world.turn
            p = period(t)
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                ref.island(island, key, prices0[island.id], food_goods)
                for entry in island.log:
                    _add(out["log_kinds"], entry.kind, 1)
                chem0 = prices0[island.id].get(CHEM) or 0
                chem_ratio = (island.economy.prices.get(CHEM, 0) / chem0) if chem0 else 0.0
                for f in island.facilities:
                    if f.kind != MILL or not f.built:
                        continue
                    recipe = defs.facilities[f.kind]["recipes"].get(f.recipe) or {}
                    uses = CHEM in (recipe.get("inputs") or {})
                    held = stock.total(f.stock, CHEM)
                    prev = last_mill.get((island.id, f.id))
                    if not uses and held > 0:
                        _add(out["chem_idle_cells"], key, 1)
                        _add(out["chem_idle_qty"], key, held)
                    if not uses and prev is not None and held < prev[0]:
                        _add(out["chem_idle_out"], key, prev[0] - held)
                        _add(out["chem_idle_out_price"], key, (prev[0] - held) * chem_ratio)
                    if prev is not None and prev[1] and not uses and prev[0] > 0:
                        _add(out["chem_switch"], key, 1)
                        _add(out["chem_switch_qty"], key, prev[0])
                    last_mill[(island.id, f.id)] = (held, uses)
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                people = sum(tile.population for tile in island.tiles)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                    seg = f"{grp}|{'late' if t > half else 'early'}"
                    _add(out["imp_real"], seg, float(s.get("trade.imports", 0) or 0) * 100.0 / cpi)
                    _add(out["imp_cells"], seg, 1)
                pop += people
                if records:
                    row = rec["islands"].setdefault(
                        str(island.id),
                        {"economy": island.regime.get("economy"), "from": t, "cpi": [], "gdp": [],
                         "pop": [], "prices": {}, "price_turns": []},
                    )
                    row["cpi"].append(round(cpi, 3))
                    row["gdp"].append(int(s.get("gdp", 0) or 0))
                    row["pop"].append(int(people))
                    if t % PRICE_EVERY == 0:
                        row["price_turns"].append(t)
                        for good, price in island.economy.prices.items():
                            row["prices"].setdefault(good, {})[str(t)] = round(float(price), 2)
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
    with open(f"{name}.so.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.so.json"]
    if records:
        with gzip.open(f"{name}.rec.json.gz", "wt", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
        wanted.append(f"{name}.rec.json.gz")
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("starved", "population")}))
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
