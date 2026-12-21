"""fm91-entry-spare-1221: W-355 の残り（MK-54 を入にすると食品工場が建ちすぎる件）の直し FM-91
`firms.entry_spare`（今ある施設の使い残しの力を見る参入、既定は切）を、MK-54 `market.food_unmet_signal` と
一緒に入にする前に測る。game.yaml の値を替えるだけで、計算は変えない。読むだけ。

- 腕: --arm off（MK-54・FM-91 とも切）・mk（MK-54 だけ入。w355-food-unmet-1220 の入と同じ形）・both（MK-54 と
  FM-91 を入）・fm（FM-91 だけ入。手元の試しだけで使い、この包みでは回さない）
- どの腕も下の BASE を入にする（FX-102 `fx.import_due_bid`、#903。入にする PR #915 が出ている。switches-on2-1221
  と同じ土台）
- 数える物（数え方は w355-food-unmet-1220 の台本 food_unmet_probe.py と同じ。切でも MK-54 の式で「取り分で
  止まった好みの食料の量」を数えるが、市場には渡さない）:
  - 好みの食料の止まった量が約定量の 1 割以上の島×財×ターンと、そのうち次のターンの値段が 1% 以上上がらな
    かった物。穀物が買いたい量（MK-54 入の止まった量の分は除く）の 15% 以上足りない島×ターンと、そのうち次の
    ターンの値段が 2% 以上上がらなかった物（W-355 の形。市場経済と混合経済の島）
  - 食品工場（建った物）の施設×ターン・稼働率の和・原料待ちと割高の施設×ターン（計画経済／ほか・期間ごと）
  - 施設の種類ごとの施設×ターンと稼働率の和（建った物、計画経済／ほか・期間ごと）と民営の参入（ログ
    private_entry）の数。FM-91 は食品工場だけでなくどの施設の参入にも効くので、ほかの種類も見る
  - 食べられた割合が 0.95 未満の島×ターン、飢えで亡くなった人、食料の財ごとの産出、最後の値段の初めの値段に
    対する比（島の中央値）、初めの値段の 10 倍を超えた島×財×ターン
  - 実質の産出（measure の output.real と同じ）と実質 GDP（島の GDP ÷ 物価指数 × 100）を計画経済／ほか・期間
    ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）
  - 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）

    python fm91_probe.py --arm off|mk|both --scenario plan --seed 1 --turns 500 --name fm91-both-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import gate, simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk

BASE = (("fx.import_due_bid", True),)  # W-352 FX-102（#903、入にする PR #915）
MK54 = "market.food_unmet_signal"
FM91 = "firms.entry_spare"
ARMS = {
    "off": {MK54: False, FM91: False},
    "mk": {MK54: True, FM91: False},
    "both": {MK54: True, FM91: True},
    "fm": {MK54: False, FM91: True},
}
SHARE = 0.10  # 好みの食料の止まった量が約定量のこの割合以上
RISE = 0.01  # 次のターンの値段がこの割合以上上がらなければ「動かない」
GRAIN = "grain"
GRAIN_SHORT = 0.15  # 穀物が買いたい量のこの割合以上足りない
GRAIN_RISE = 0.02
FACTORY = "food_factory"
RUNAWAY = 10  # 初めの値段のこの倍を超えた食料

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


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|mk|both|fm と --name が要る")
    switches = ARMS[arm]
    mk54 = switches[MK54]
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "base": [list(b) for b in BASE],
        "switches": switches,
        "turns": 0,
        "pref_short": {},  # "good|period|grp" → 止まった量が約定量の 1 割以上の島×ターン
        "pref_stuck": {},  # 同じうち次のターンの値段が 1% 以上上がらなかった物
        "pref_extra": {},  # "good|period" → 止まった量の和
        "grain_short": {},  # "period" → 穀物が 15% 以上足りない島×ターン（計画経済を除く）
        "grain_stuck": {},  # 同じうち次のターンの値段が 2% 以上上がらなかった物
        "factory_turns": {},  # "grp|period" → 食品工場の施設×ターン
        "factory_input": {},  # "grp|period|input:grain" → 原料待ち・割高の施設×ターン
        "factory_rate": {},  # "grp|period" → 稼働率の和
        "fac_turns": {},  # "kind|grp|period" → 施設×ターン（建った物）
        "fac_rate": {},  # "kind|grp|period" → 稼働率の和
        "entries": {},  # "kind|grp|period" → 民営の参入（ログ private_entry）
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "food_production": {},  # "good|period" → 産出の和
        "runaway": {},  # "good|period" → 初めの値段の 10 倍を超えた島×ターン
        "price_ratio_end": {},  # good → 最後のターンの値段 ÷ 初めの値段（島の中央値）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_goods": {},  # "period|good" → 実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "log_kinds": {},  # ログの種類 → 数
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    captured: dict[int, dict[str, int]] = {}  # 島 → このターンの止まった量（財 → 量）
    last: dict[int, dict] = {}  # 島 → 前のターンの {財: (止まった量, 約定量, 値段)}・穀物
    ref = Unmet(mk)
    ref.install()

    original_unplaced = mk.Market._food_unplaced

    def food_unplaced(island, menu, more, ordered, left):
        got = {}
        for good, qty in more.items():
            extra = qty - max(0, left.get(good, 0) - ordered.get(good, 0))
            if extra > 0:
                got[good] = extra
        captured[island.id] = got
        if mk54:
            original_unplaced(island, menu, more, ordered, left)

    mk.Market._food_unplaced = staticmethod(food_unplaced)
    # 切でも止まった量を数える（記録だけ。_food_unplaced が市場に渡さない）
    mk.food_unmet_signal_on = lambda config: True

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in BASE:
            set_switch(game.config.raw, key, value)
        for key, value in switches.items():
            set_switch(game.config.raw, key, value)
        defs, config = game.defs, game.config
        foods = sorted(g for g, d in defs.goods.items() if "food" in d)
        food_goods = set(foods)
        run = game.engine.run_turn

        def run_turn(world):
            captured.clear()
            ref.new_turn()
            report = run(world)
            t = world.turn
            p = period(t)
            pp = period(t - 1) if t > 1 else p
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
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
                recs = {r.good: r for r in island.markets if r.good in food_goods}
                ext = captured.get(i, {})
                prev = last.get(i, {})
                for g, (extra, volume, price) in prev.get("pref", {}).items():
                    now = recs.get(g)
                    if now is None or extra < SHARE * max(volume, 1):
                        continue
                    add(out["pref_short"], f"{g}|{pp}|{grp}", 1)
                    if now.price < price * (1 + RISE):
                        add(out["pref_stuck"], f"{g}|{pp}|{grp}", 1)
                grain_prev = prev.get("grain")
                if grain_prev is not None and GRAIN in recs:
                    add(out["grain_short"], pp, 1)
                    if recs[GRAIN].price < grain_prev * (1 + GRAIN_RISE):
                        add(out["grain_stuck"], pp, 1)
                state: dict = {"pref": {}}
                for g, r in recs.items():
                    extra = ext.get(g, 0)
                    if extra > 0:
                        state["pref"][g] = (extra, r.volume, r.price)
                        add(out["pref_extra"], f"{g}|{p}", extra)
                    if start.get(g) and r.price > RUNAWAY * start[g]:
                        add(out["runaway"], f"{g}|{p}", 1)
                g = recs.get(GRAIN)
                if g is not None and grp != "planned":
                    demand = g.demand - (ext.get(GRAIN, 0) if mk54 else 0)
                    if demand > 0 and demand - g.supply >= GRAIN_SHORT * demand:
                        state["grain"] = g.price
                last[i] = state
                for f in island.facilities:
                    if not f.built:
                        continue
                    k3 = f"{f.kind}|{key}"
                    add(out["fac_turns"], k3, 1)
                    add(out["fac_rate"], k3, f.operating_rate)
                    if f.kind != FACTORY:
                        continue
                    add(out["factory_turns"], key, 1)
                    add(out["factory_rate"], key, f.operating_rate)
                    status = f.status or ""
                    if status.startswith(("input:", "input_price:")):
                        add(out["factory_input"], f"{key}|{status}", 1)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    if entry.kind == "private_entry":
                        kind = (entry.args or {}).get("facility", "?")
                        add(out["entries"], f"{kind}|{key}", 1)
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                for good in foods:
                    add(out["food_production"], f"{good}|{p}", s.get(f"production.{good}", 0) or 0)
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
            ratios: dict[str, list] = {}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                start = prices0.get(island.id, {})
                for good in foods:
                    now = island.economy.prices.get(good)
                    if now and start.get(good):
                        ratios.setdefault(good, []).append(now / start[good])
            out["price_ratio_end"] = {good: round(statistics.median(v), 4) for good, v in ratios.items() if v}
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
    with open(f"{name}.fm91.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.fm91.json"]
    print(
        "simulate の戻り値",
        code,
        arm,
        json.dumps({k: out[k] for k in ("starved", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
