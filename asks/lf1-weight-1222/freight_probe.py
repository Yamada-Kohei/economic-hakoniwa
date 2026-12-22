"""lf1-weight-1222: 運賃を荷の重さ × 道のりで数える形（freight.weight、設計書 18 の段 1、既定は切）を、切・入・
途中から入で比べる。

- 腕: --arm off（切。今の「値段 × 道のり」）・on（建国から入）・mid（T0＝150 ターン目まで切、その次のターンから入。
  公開世界は途中から入にするので）
- 数える物（読むだけで、計算は変えない）:
  - 荷: SAMPLE（6）ターンごとに、約定の組の全部で「重さ × 道のり（トン × マス）」と「払った運賃（買い手と売り手）」
    を財ごとに足し、島×ターンごとに割合を出す。目当ての線は、2 つの割合の差の絶対値を全部の財で足した数
    （gap。0 なら、運んだ重さ × 道のりのとおりに運賃を払っている。2 が一番大きい）
  - 率の上限（freight.max_rate）で止まった荷の、重さ × 道のりの割合（参考）
  - 世界の線: 食べられた割合・実質 GDP・人口・物価指数・崩れ（simulate --gate）
  - 島ごとの窓（off と mid）: 切り替えの前の 12 ターンと後の 5 つの窓で、運賃・GDP・食べ物の値段・食べられた割合・
    食べ物を作る施設の数と赤字・割り増し・運転手
  - 運送業（割り増し・運転手の足りた割合・赤字）、食べ物を作る施設の数と閉じた数（拠点からの道のりで 3 つに分ける）、
    体制ごとの家計（食費の割合・食べられた割合・行列・強制貯蓄）（参考。ネオンの見直し #9751）
  - 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。unmet_reference.py と同じ数え方）。家計と工場の
    原料は、入で運賃が上がる重い財と、下がる軽い財にも分ける

    python freight_probe.py --arm off|on|mid --scenario plan --seed 1 --turns 500 --name lf1-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate
from hakoniwa_core.economy import freight as fr
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk
from hakoniwa_core.trade import unit_tons
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, part, to_basis

T0 = 150  # mid の腕は、このターンの次から入にする（手元の試しでは --t0 で早められる）
SAMPLE = 6  # 荷を数えるターンの間隔
# 島ごとの窓（T0 からのターン数。両端を入れる）。w1 は切り替えの直後、w5 は最後まで
WINDOWS = (
    ("pre", -11, 0),
    ("w1", 1, 6),
    ("w2", 7, 24),
    ("w3", 25, 60),
    ("w4", 61, 100),
    ("w5", 101, 10**9),
)
MAKERS = ("farm", "ranch", "fishing_port")  # 食べ物を作る施設（赤字を見る）
BANDS = ((4, "near"), (8, "middle"), (10**9, "far"))  # 拠点からの道のり（マス）の分け。陸で行けなければ none
UNFED = 0.95


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int, t0: int) -> str:
    """期間: 建国の後・切り替えまで・切り替えの後の 100 ターン・その後。"""
    return "p1" if t <= min(60, t0) else "p2" if t <= t0 else "p3" if t <= t0 + 100 else "p4"


def window(t: int, t0: int) -> str | None:
    return next((name for name, a, b in WINDOWS if a <= t - t0 <= b), None)


# --- 参考の欄の部品（unmet_reference.py と同じ） -------------------------------------------------

# 分け → まとめ（家計の全部・工場の全部・工場の設備）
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


class Unmet:
    """島×ターンごとの、買いたい量（初めの値段で数えた額）のうち買えなかった割合。読むだけで、計算は変えない。"""

    def __init__(self) -> None:
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        original = mk._by_group
        side = self.side
        kinds = {mk.FACILITY: "inputs", mk.SITE: "build", mk.REPAIR: "repair"}

        def by_group(config, orders, filled, *more):
            res = original(config, orders, filled, *more)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = mk.party_group(config, party)
                if g == mk.GROUP_HOUSEHOLD:
                    cat = "hh"  # 食料かどうかは、読むときに財で分ける
                elif g in (mk.GROUP_PRIVATE, mk.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        mk._by_group = by_group

    def island(self, island: Any, key: str, start: dict, food_goods: set[str], weight: dict[str, str]) -> None:
        """weight: 重さのある財 → heavy（入で運賃の率が上がる財）か light（下がる財）。"""
        out = self.out
        add(out["unmet_islands"], key, 1)
        vals: dict[str, list[float]] = {}
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price0 = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                side = {"hh": "hh", "inputs": "in"}.get(cat)
                if cat == "hh":
                    cat = "food" if m.good in food_goods else "hh_other"
                split = (f"{side}_{weight[m.good]}",) if side and m.good in weight else ()
                for c in (cat, *UNMET_TOP.get(cat, ()), *split):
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


# --- 荷 -----------------------------------------------------------------------------------------


class Loads:
    """約定の組ごとの、重さ × 道のりと払った運賃。数えるだけで、計算は変えない。"""

    def __init__(self) -> None:
        self.on = False  # このターンに数えるか
        self.good = ""
        self.price = 0
        self.top = BASIS
        self.defs: Any = None
        # 島 → 財 → [払った運賃, 重さ × 道のり, 上限で止まった重さ × 道のり, 金額, 上限で止まった金額]
        self.rows: dict[int, dict[str, list[float]]] = {}
        self.foods: set[str] = set()
        self.homes: dict[int, list[int]] = {}  # 島 → [家計が食料に払った額, 家計が市場で払った額]（運賃・税込み）

    def install(self) -> None:
        loads = self
        settle, pairs = mk.Market._settle, mk.Market._pairs

        def settle_with_good(self, island, ctx, good, book, result, *rest):
            loads.good, loads.price = good, result.price
            return settle(self, island, ctx, good, book, result, *rest)

        def counted_pairs(island, book, result, routes):
            found = pairs(island, book, result, routes)
            if loads.on:
                loads.count(island, book, routes, found)
            return found

        mk.Market._settle = settle_with_good
        mk.Market._pairs = staticmethod(counted_pairs)

    @staticmethod
    def _where(island: Any, p: Any) -> Any:
        """Market._pairs と同じ、当事者のマス（家計は住んでいるマスのどこか）。"""
        if p.sites:
            return list(p.sites)
        if p.site is not None:
            return [p.site]
        if p.facility is not None and fac.located(p.facility):
            return [fac.position(p.facility)]
        if p.kind == mk.HOUSEHOLD:
            return "homes"
        return [island.capital] if island.capital is not None else None

    def count(self, island: Any, book: Any, routes: Any, found: list) -> None:
        tons = unit_tons(self.defs, self.good) / QUANTITY_SCALE
        surcharge = island.economy.freight.get("surcharge", BASIS)
        cap = part(self.top, surcharge)
        row = self.rows.setdefault(island.id, {}).setdefault(self.good, [0.0] * 5)
        for b, s, qty in found:
            buyer, seller = book.buys[b][1], book.sells[s][1]
            amount = self.price * qty // QUANTITY_SCALE
            row[0] += part(amount, buyer.freight) + part(amount, seller.freight)
            if buyer.kind == mk.HOUSEHOLD:
                home = self.homes.setdefault(island.id, [0, 0])
                paid = amount + part(amount, buyer.freight) + part(amount, buyer.tax)
                home[0] += paid if self.good in self.foods else 0
                home[1] += paid
            row[3] += amount
            capped = ((buyer.freight >= cap) + (seller.freight >= cap)) / 2
            row[4] += amount * capped
            if tons <= 0:
                continue
            origin, goal = self._where(island, seller), self._where(island, buyer)
            if not isinstance(origin, list) or goal is None:
                continue
            d = routes.to_homes(origin) if goal == "homes" else routes.reach(origin, goal)
            if d is None:
                continue
            load = qty * tons * d / fr.STEP
            row[1] += load
            row[2] += load * capped


def heavy_or_light(config: Any, defs: Any) -> dict[str, str]:
    """重さのある財 → 入で運賃の率が上がる財（heavy）か、下がる財（light）。初めの値段と賃金で、1 トンを 1 マス
    運ぶ運賃 ÷ 値段を、切の率（freight.per_step）と比べる。"""
    weight = config.get("freight.weight.load") * config.get("freight.labor_share")
    haul, prices = config.get("labor.initial_wage") / weight, initial_prices(defs, config, None)
    tons = {g: unit_tons(defs, g) for g in defs.goods}
    per_step = config.get("freight.per_step")
    return {g: "heavy" if tons[g] * haul > per_step * prices[g] else "light" for g in tons if tons[g] > 0 and prices.get(g)}


def hub_bands(island: Any, defs: Any, config: Any) -> dict[int, str]:
    """食べ物を作る施設 → 拠点からの道のりの分け。読むだけ（island.scratch に置いた物は元に戻す）。"""
    makers = [f for f in island.facilities if f.built and f.kind in MAKERS]
    if not makers:
        return {}
    kept = fr.WEIGHTS in island.scratch
    routes, hubs = fr.Routes(island, defs), fr.hubs(island, defs, config)
    if not kept:
        island.scratch.pop(fr.WEIGHTS, None)
    dist = routes.from_many(hubs) if hubs else None
    out = {}
    for f in makers:
        d = -1 if dist is None else dist[f.y * island.size + f.x]
        out[f.id] = "none" if d < 0 else next(name for top, name in BANDS if d < top * fr.STEP)
    return out


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    early, rest = take(rest, "--t0")
    t0 = T0 if early is None else int(early)
    if arm not in ("off", "on", "mid") or not name:
        raise SystemExit("--arm off|on|mid と --name が要る")
    loads = Loads()
    loads.install()
    unmet = Unmet()
    unmet.install()
    out: dict[str, Any] = {
        "arm": arm,
        "t0": t0,
        "args": rest,
        "turns": 0,
        "gap": {},  # "期間" → 運賃の割合と重さ × 道のりの割合の差の絶対値の和 の、島×ターンの和
        "gap_n": {},  # "期間" → 数えた島×ターン
        "share_paid": {},  # "期間|財" → 運賃の割合の、島×ターンの和
        "share_load": {},  # "期間|財" → 重さ × 道のりの割合の、島×ターンの和
        "load": {},  # "期間" → 重さ × 道のり
        "load_cap": {},  # "期間" → うち率の上限で止まった分
        "cap_islands": {},  # "期間" → 上限で止まった荷が重さ × 道のりの 1% 以上だった島×ターン
        "fee_gdp": {},  # "期間" → 運賃 ÷ GDP の、島×ターンの和（SAMPLE ターンごと）
        "carrier": {},  # "名前|grp|期間" → 運送業の数の、島×ターンの和（n・割り増し・足りた割合・赤字）
        "makers": {},  # "分け|n か gone|grp|期間" → 食べ物を作る施設×ターンと、なくなった数（拠点からの道のりで分ける）
        "home": {},  # "名前|grp|期間" → 家計の数の、島×ターンの和（食費の割合・食べられた割合・行列・強制貯蓄 ÷ GDP）
        "underfed": {},  # "grp|期間" → 食べられた割合 0.95 未満の島×ターン
        "real_output": {},
        "real_gdp_by": {},
        "log_kinds": {},
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "islands": {},  # 島 → 窓 → 数の和（off と mid だけ）
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    foods: list[str] = []
    weight_of: dict[str, str] = {}
    makers_at: dict[int, dict[int, str]] = {}  # 島 → 前のターンの、食べ物を作る施設と拠点からの道のりの分け
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        config, defs = game.config, game.defs
        weight = config.raw["freight"]["weight"]
        weight["enabled"] = arm == "on"
        loads.defs, loads.top = defs, to_basis(config.get("freight.max_rate"))
        foods.extend(g for g, d in defs.goods.items() if "food" in d)
        loads.foods.update(foods)
        weight_of.update(heavy_or_light(config, defs))
        run = game.engine.run_turn

        def run_turn(world):
            if arm == "mid" and world.turn == t0:
                weight["enabled"] = True
            loads.on = (world.turn + 1) % SAMPLE == 0
            loads.rows.clear()
            loads.homes.clear()
            unmet.side.clear()
            report = run(world)
            t = world.turn
            p, w = period(t, t0), window(t, t0)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                s = island.stats
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                cpi = float(s.get("cpi", 0) or 0)
                nominal = float(s.get("gdp", 0) or 0)
                real = nominal * 100.0 / cpi if cpi else 0.0
                fed = s.get("food.ratio")
                if fed is not None and fed < UNFED:
                    add(out["underfed"], key, 1)
                output = gate.real_output(s, prices0[i])
                add(out["real_output"], key, output)
                add(out["real_gdp_by"], key, real)
                starved = int(s.get("population.starved", 0) or 0)
                out["starved"] += starved
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                if cpi:
                    gdp += real
                    cpi_sum += cpi
                    n += 1
                people = sum(tile.population for tile in island.tiles)
                pop += people
                unmet.island(island, key, prices0[i], loads.foods, weight_of)
                books = {b.facility: b.items for b in island.books}
                carrier = next((f for f in island.facilities if f.kind == config.get("freight.facility")), None)
                fee = books.get(carrier.id, {}).get("sales", 0) if carrier is not None else 0
                if carrier is not None:
                    ratio, wanted = float(s.get("freight.surcharge", 1.0)), carrier.economy.get("wanted", 0)
                    for k, v in (
                        ("n", 1),
                        ("surcharged", int(ratio > 1)),
                        ("surcharge", ratio),
                        ("wanted_n", int(wanted > 0)),
                        ("staffed", min(1.0, carrier.workers / wanted) if wanted > 0 else 0.0),
                        ("loss", int(books.get(carrier.id, {}).get("profit", 0) < 0)),
                    ):
                        add(out["carrier"], f"{k}|{key}", v)
                bands, before = hub_bands(island, defs, config), makers_at.get(i, {})
                for band in bands.values():
                    add(out["makers"], f"{band}|n|{key}", 1)
                for fid, band in before.items():
                    if fid not in bands:
                        add(out["makers"], f"{band}|gone|{key}", 1)
                makers_at[i] = bands
                for k, v in (
                    ("n", 1),
                    ("fed", fed or 0.0),
                    ("queue", float(s.get("plan.queue", 0) or 0)),
                    ("forced", float(s.get("plan.forced_saving", 0) or 0) / nominal if nominal > 0 else 0.0),
                ):
                    add(out["home"], f"{k}|{key}", v)
                if loads.on and loads.homes.get(i, (0, 0))[1] > 0:
                    spent = loads.homes[i]
                    add(out["home"], f"food_share|{key}", spent[0] / spent[1])
                    add(out["home"], f"food_n|{key}", 1)
                if loads.on:
                    rows = loads.rows.get(i, {})
                    paid = sum(r[0] for r in rows.values())
                    load = sum(r[1] for r in rows.values())
                    if paid > 0 and load > 0:
                        add(out["gap_n"], p, 1)
                        gap = 0.0
                        for g, r in rows.items():
                            a, b = r[0] / paid, r[1] / load
                            gap += abs(a - b)
                            add(out["share_paid"], f"{p}|{g}", a)
                            add(out["share_load"], f"{p}|{g}", b)
                        add(out["gap"], p, gap)
                        capped = sum(r[2] for r in rows.values())
                        add(out["load"], p, load)
                        add(out["load_cap"], p, capped)
                        if capped >= 0.01 * load:
                            add(out["cap_islands"], p, 1)
                        add(out["fee_gdp"], p, fee / nominal if nominal > 0 else 0.0)
                if arm == "on" or w is None:
                    continue
                acc = out["islands"].setdefault(str(i), {}).setdefault(w, {})
                makers = [f for f in island.facilities if f.built and f.kind in MAKERS]
                profits = [books.get(f.id, {}).get("profit", 0) for f in makers]
                prices = island.economy.prices
                level = sum(prices[g] / prices0[i][g] for g in foods) / len(foods)
                for k, v in (
                    ("turns", 1),
                    ("fee", fee),
                    ("gdp", nominal),
                    ("real", real),
                    ("output", output),
                    ("cpi", cpi),
                    ("food_price", level),
                    ("grain_price", prices["grain"] / prices0[i]["grain"]),
                    ("fed", fed or 0),
                    ("underfed", int(fed is not None and fed < UNFED)),
                    ("starved", starved),
                    ("makers", len(makers)),
                    ("losers", sum(x < 0 for x in profits)),
                    ("maker_profit", sum(profits)),
                    ("maker_sales", sum(books.get(f.id, {}).get("sales", 0) for f in makers)),
                    ("surcharge", island.economy.freight.get("surcharge", BASIS) / BASIS),
                    ("drivers", carrier.workers if carrier is not None else 0),
                    ("people", people),
                ):
                    add(acc, k, v)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(unmet.out)
    with open(f"{name}.lf1.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.lf1.json"]
    print("simulate の戻り値", code, arm, "ターン", out["turns"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
