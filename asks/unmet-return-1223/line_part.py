"""台帳 W-369（MK-58、market.clearance_line_rises。売れ残りの値引きの線を、売れ行きが戻った分だけ上げる）の測りの
台本。game.yaml の 1 つの値を切り替える（off = 切、on = 入）。simulate を --gate --out つきで回し、毎ターン数える
（読むだけで、計算は変えない）。

- 線に使う物: 値引き（持ち越せる期間のない物の 2 回目の板寄せ）で変動費より安く売った損（変動費 − 手取り）× 量の
  合計、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数、施設の倒産と撤退の数。崩れの数は simulate の
  出力。数え方は fx105-reexport-unsold2-1221 の台本と同じ（損と、倒産・撤退の数を足した）。
- books: "体制|50 ターンの区切り" → [値引きの売りを出した施設×財×ターン, うち今の売れ行きから数えた線の内にあった数,
  2 回目に売れた数（施設×財×ターン）, うち手取りが変動費より安かった数, 損の合計, うち今の売れ行きなら線の内の分の損,
  2 回目の売上（手取り）]。入では「線の内」はいつも 0 のはず（作りの確かめ）
- goods: 財 → 同じ並び
- spells: "体制" → {続いたターン数の区切り: 数}。値引きの売りを続けて出したターン数（終わった物と、最後のターンに
  まだ続いている物）
- ends: "体制|区切り|施設の種類" → [倒産, 撤退]
- 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614、ネオンの返事 #9623）: 下の Unmet。数え方は
  部品 unmet_reference.py と同じ

    python w369_line.py --arm off|on --scenario plan --seed 1 --turns 500 --name w369-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.units import BASIS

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


# --- MK-58 の数え ------------------------------------------------------------------------------

SWITCH = "clearance_line_rises"
BLOCK = 50
SPELLS = (3, 6, 12, 24, 50, 100)  # 続いたターン数の区切り（この数以上）


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def regime_of(island: Any) -> str:
    economy = island.regime.get("economy")
    return economy if economy in ("market", "mixed", "planned") else "other"


class Sales:
    """値引きの売り（持ち越せる期間のない物）を、施設と財ごとに数える。"""

    def __init__(self, out: dict[str, Any]) -> None:
        self.out = out
        self.island: Any = None
        self.turn = 0
        # (島, 施設, 財) → (変動費, 運賃の割合, 今の売れ行きなら線の内か)。毎ターン空にする
        self.offers: dict[tuple[int, int, str], tuple[int, int, bool]] = {}
        self.runs: dict[tuple[int, int, str], int] = {}  # 続けて出したターン数

    def install(self) -> None:
        market = market_mod.Market
        orders, sale, outlet = market._facility_orders, market_mod.clearance_sale, market._outlet

        def facility_orders(this, island, *args, **kwargs):
            self.island = island
            return orders(this, island, *args, **kwargs)

        def clearance_sale(ctx, f, good, held, floor, low, freight, eligible):
            found = sale(ctx, f, good, held, floor, low, freight, eligible)
            if found is not None and ctx.defs.goods[good].get("shelf_life") is None:
                normal = round(f.economy["expected"][good] * market_mod.inventory_turns(ctx, good))
                inside = held <= round(normal * ctx.config.get("market.clearance_ratio"))
                self.offers[self.island.id, f.id, good] = (floor, freight, inside)
            return found

        def second(this, island, ctx, good, book, first, shop, late, *args, **kwargs):
            result = outlet(this, island, ctx, good, book, first, shop, late, *args, **kwargs)
            sold = island.stats.get(f"clearance.sold.{good}")
            if sold:
                price = island.stats[f"clearance.paid.{good}"] / sold
                for k in late:
                    f = book.sells[k][1].facility
                    if f is not None and result.sold[k] > 0:
                        self.note(island, f, good, price, result.sold[k] / 1000)
            return result

        market._facility_orders = facility_orders
        market_mod.clearance_sale = clearance_sale
        market._outlet = second

    def rows(self, island: Any, good: str) -> list[list]:
        block = (self.turn - 1) // BLOCK * BLOCK + 1
        key = f"{regime_of(island)}|{block}"
        return [
            self.out["books"].setdefault(key, [0] * 7),
            self.out["goods"].setdefault(good, [0] * 7),
        ]

    def note(self, island: Any, f: Any, good: str, price: float, qty: float) -> None:
        offer = self.offers.get((island.id, f.id, good))
        if offer is None:  # 見切り売り（持ち越せる期間のある物）
            return
        floor, freight, inside = offer
        net = price * (BASIS - freight) / BASIS
        loss = max(0.0, floor - net) * qty
        for row in self.rows(island, good):
            row[2] += 1
            row[3] += loss > 0
            row[4] += loss
            row[5] += loss if inside else 0
            row[6] += net * qty

    def new_turn(self, turn: int) -> None:
        self.turn = turn
        self.offers.clear()

    def close_turn(self, islands: dict[int, Any]) -> None:
        for key, (_, _, inside) in self.offers.items():
            for row in self.rows(islands[key[0]], key[2]):
                row[0] += 1
                row[1] += inside
            self.runs[key] = self.runs.get(key, 0) + 1
        for key in [k for k in self.runs if k not in self.offers]:
            self.end(islands.get(key[0]), self.runs.pop(key))

    def end(self, island: Any, turns: int) -> None:
        spells = self.out["spells"].setdefault("none" if island is None else regime_of(island), {})
        for least in SPELLS:
            if turns >= least:
                _add(spells, str(least), 1)


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ("off", "on") or not name:
        raise SystemExit("--name と --arm off|on が要る")
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "books": {},
        "goods": {},
        "spells": {},
        "ends": {},
        "series": {},  # 50 ターンごとの、実質 GDP の合計の平均・人口・物価指数の平均
    }
    gdp_history: list[float] = []
    ref = Unmet(market_mod)
    ref.install()
    sales = Sales(out)
    sales.install()
    prices0: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        settings = game.config.raw["market"]
        if settings.get(SWITCH) is not False:
            raise SystemExit(f"土台が違う: market.{SWITCH} = {settings.get(SWITCH)!r}")
        settings[SWITCH] = arm == "on"
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            ref.new_turn()
            sales.new_turn(world.turn + 1)
            report = run(world)
            sales.turn = world.turn
            out["turns"] += 1
            block = (world.turn - 1) // BLOCK * BLOCK + 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                regime = regime_of(island)
                grp = "planned" if regime == "planned" else "other"
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                ref.island(island, f"{grp}|{period(world.turn)}", prices0[island.id], food_goods)
                for entry in island.log:
                    if entry.kind in ("facility_bankrupt", "facility_closed"):
                        kind = (entry.args or {}).get("facility", "?")
                        row = out["ends"].setdefault(f"{regime}|{block}|{kind}", [0, 0])
                        row[entry.kind == "facility_closed"] += 1
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            sales.close_turn(world.islands)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            if world.turn % BLOCK == 0:
                out["series"][str(world.turn)] = [out["real_gdp"], int(pop), out["cpi_mean"]]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for turns in sales.runs.values():
        sales.end(None, turns)
    out.update(ref.out)
    with open(f"{name}.line.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    total = [sum(row[k] for row in out["books"].values()) for k in range(7)]
    print("simulate の戻り値", code, "値引き", json.dumps(total))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.line.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
