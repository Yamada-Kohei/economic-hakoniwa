"""燃料と肥料に払える値段を、燃料と肥料が足りているとみた作り方で見る切り替え
（market.supplied_input_limit、FM-82）の切／入の測りの 2 回目（fm82-farm-fuel2-1219）。

1 回目（fm82-farm-fuel-1219）との違い:
- 燃料の約定の値段: 島の市場で燃料が約定した島×ターンだけを、約定した量で重みを付けて数える
  （1 回目の「島の平均」は、燃料の売り買いが 1 つもない島の気配まで混ぜていた）。島ごとの値も残す。
- --treasury-mkt: 市場経済・混合経済の島の国営の農場を、毎ターンの初めに国庫直轄にする
  （命令 set_accounting と同じく預金を国庫に戻して出資を消す）。1 回目は国庫直轄の農場が計画経済の
  島にしかなく、市場の島での買い上がりを試せなかった。
- 国庫直轄の農場は、計画経済の島（treasury）と市場・混合経済の島（treasury_mkt）に分けて数える。

切 = 今の作り方で見る（燃料を全部切らして手作業に戻った畑は、燃料に払える値段が 0）、
入 = 燃料と肥料が足りているとみた作り方で見る。台本が game.yaml の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 機械化した農場（燃料の要る段階）の農場×ターンと、燃料を全部切らした（手元の割合 0）・一部切らした
  農場×ターン、手元の割合の合計（独立採算と国庫直轄に分けて）
- 肥料ありの作り方の農場の農場×ターンと、肥料を全部切らした・一部切らした農場×ターン（同）
- 農場の燃料・肥料の買い注文の数・量・買えた量・払った額、指値と今の値段の合計、市場・混合経済の島の
  国庫直轄の、ふだんの指値（今の値段と運賃）より高い指値の数（買い上がりと、売りの板に合わせた上げ）
- 燃料（fuel）と肥料（chemicals）の値段の島の平均（毎ターン。最後の 50 ターンの平均と最後のターン。
  1 回目の線の物差し。参考に残す）
- 燃料の約定: 最後の 50 ターンの、燃料が約定した島×ターンの 値段×量 と量の合計（全部の島と、市場・
  混合経済の島だけ）、島ごとの値、約定がないのに気配が前のターンより上がった島×ターンの数
- 食べ物の足りない島×ターン（統計 food.ratio が 1 未満）
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）

    python farm_fuel_probe.py --arm off|on [--treasury-mkt] --scenario plan --seed 1 --turns 500 \
        --name ff2-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import is_self_supporting
from hakoniwa_core.economy.prices import SUPPLIED_LIMIT
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules.construction import close_accounts
from hakoniwa_core.state.model import ACCOUNTING_TREASURY, OWNER_STATE
from hakoniwa_core.units import part

GOODS = (fac.FUEL, fac.FERTILIZER)
SIDES = ("self", "treasury", "treasury_mkt")
MARKET_REGIMES = ("market", "mixed")
LAST = 50  # 値段と実質 GDP を見る最後のターン数


def _market_island(island) -> bool:
    return island.regime.get("economy", "") in MARKET_REGIMES


def _side(f, island) -> str:
    if is_self_supporting(f):
        return "self"
    return "treasury_mkt" if _market_island(island) else "treasury"


def _sides(value=0):
    return {s: value for s in SIDES}


def _order_row():
    return {
        "orders": 0,
        "ordered": 0.0,
        "bought": 0.0,
        "paid": 0.0,
        "limit_sum": 0.0,
        "price_sum": 0.0,
        "stepped": 0,
    }


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    treasury_mkt = "--treasury-mkt" in argv
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        if a == "--treasury-mkt":
            continue
        rest.append(a)
    out = {
        "arm": arm,
        "args": rest,
        "treasury_mkt": treasury_mkt,
        "switched": 0,  # 国庫直轄に替えた農場の数（--treasury-mkt のときだけ）
        "turns": 0,
        "mech_turns": _sides(),
        "fuel_out_turns": _sides(),
        "fuel_short_turns": _sides(),
        "fuel_share_sum": _sides(0.0),
        "fert_turns": _sides(),
        "fert_out_turns": _sides(),
        "fert_short_turns": _sides(),
        "orders": {g: {s: _order_row() for s in SIDES} for g in GOODS},
        "fuel_price": 0.0,
        "fuel_price_last": 0.0,
        "fert_price": 0.0,
        "fert_price_last": 0.0,
        "food_short": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        # 燃料の約定（最後の LAST ターン）: 約定した島×ターンの 値段×量 の合計と量の合計
        # （量は計算の 1 単位）、約定した島×ターンの数、島ごとの [値段×量, 量]。
        # 市場・混合経済の島だけの合計も
        "fuel_traded": {"pv": 0.0, "v": 0.0, "island_turns": 0},
        "fuel_traded_mkt": {"pv": 0.0, "v": 0.0, "island_turns": 0},
        "fuel_traded_by_island": {},
        # 燃料の約定がないのに気配が前のターンより上がった島×ターン
        # （最後の LAST ターン。W-330 の形）
        "fuel_quote_rise_no_trade": 0,
    }
    gdp_history: list[float] = []
    fuel_history: list[float] = []
    fert_history: list[float] = []
    # ターンごとの燃料の約定: [{島: (値段, 量, 前の値段, 市場・混合か)}]
    traded_history: list[dict[int, tuple[float, float, float, bool]]] = []
    current: dict[int, tuple[float, float, float, bool]] = {}
    original_record = mk.Market._record

    def record(island, ctx, books_by_good, results, bought):
        prices = island.economy.prices  # 値段を更新する前（指値を決めたときの今の値段）
        fuel_result = results.get(fac.FUEL)
        if fuel_result is not None:
            current[island.id] = (
                float(fuel_result.price),
                fuel_result.volume / 1000,
                float(prices.get(fac.FUEL, 0)),
                _market_island(island),
            )
        for good in GOODS:
            book = books_by_good.get(good)
            result = results.get(good)
            if book is None or result is None:
                continue
            for k, (order, party) in enumerate(book.buys):
                f = party.facility
                if party.kind != mk.FACILITY or f is None or f.kind != "farm":
                    continue
                if party.fuel_reserve or party.stockpile:
                    continue
                side = _side(f, island)
                got = result.bought[k] if k < len(result.bought) else 0
                row = out["orders"][good][side]
                row["orders"] += 1
                row["ordered"] += order.quantity / 1000
                row["bought"] += got / 1000
                row["paid"] += got * result.price / 1000
                price = prices.get(good, 0)
                if order.limit is not None and price > 0:
                    row["limit_sum"] += order.limit
                    row["price_sum"] += price
                    # ふだんの指値（今の値段と運賃）より高い指値: 市場・混合経済の島の国庫直轄だけ
                    # 数える（計画経済の島の燃料は公定価格の買い方で、いつも値幅増しで出す。
                    # 1 回目はこれも数えたので、国庫直轄の注文がみな数に入った）。売りの板の値段に
                    # 合わせて上げた分（market.state_bid_match）も入る
                    if side == "treasury_mkt" and order.limit > price + part(price, party.freight):
                        row["stepped"] += 1
        return original_record(island, ctx, books_by_good, results, bought)

    mk.Market._record = staticmethod(record)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["market"][SUPPLIED_LIMIT] = arm == "on"
        defs = game.defs
        run = game.engine.run_turn

        def to_treasury(world) -> None:
            """市場経済・混合経済の島の、建った国営の農場を国庫直轄にする（命令 set_accounting
            と同じく、預金を国庫に戻して出資を消す）。毎ターンの初めに見るので、後から建った
            農場も替わる。"""
            for island in world.islands.values():
                if not island.has_economy or not _market_island(island):
                    continue
                for f in island.facilities:
                    if (
                        f.kind == "farm"
                        and f.built
                        and f.owner == OWNER_STATE
                        and f.accounting != ACCOUNTING_TREASURY
                    ):
                        close_accounts(island, f)
                        f.accounting = ACCOUNTING_TREASURY
                        out["switched"] += 1

        def tally_traded() -> None:
            """最後の LAST ターンの燃料の約定を数え直す（島の市場で約定した島×ターンだけ）。"""
            for key in ("fuel_traded", "fuel_traded_mkt"):
                out[key] = {"pv": 0.0, "v": 0.0, "island_turns": 0}
            by_island: dict[str, list[float]] = {}
            rise = 0
            for turn in traded_history[-LAST:]:
                for island_id, (price, volume, before, market_island) in turn.items():
                    if volume > 0:
                        keys = ["fuel_traded"] + (["fuel_traded_mkt"] if market_island else [])
                        for key in keys:
                            out[key]["pv"] += price * volume
                            out[key]["v"] += volume
                            out[key]["island_turns"] += 1
                        row = by_island.setdefault(str(island_id), [0.0, 0.0])
                        row[0] += price * volume
                        row[1] += volume
                    elif before > 0 and price > before:
                        rise += 1
            out["fuel_traded_by_island"] = by_island
            out["fuel_quote_rise_no_trade"] = rise

        def run_turn(world):
            if treasury_mkt:
                to_treasury(world)
            current.clear()
            report = run(world)
            traded_history.append(dict(current))
            tally_traded()
            out["turns"] += 1
            gdp = pop = cpi_sum = fuel_sum = fert_sum = 0.0
            n = n_fuel = n_fert = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                for f in island.facilities:
                    if f.kind != "farm" or not f.built:
                        continue
                    inputs = fac.recipe_of(defs, f, fuelled=False)["inputs"]
                    side = _side(f, island)
                    if fac.GRADE in f.ext and inputs.get(fac.FUEL, 0) > 0:
                        share = f.economy.get(fac.FUEL_SHARE, fac.FULL)
                        out["mech_turns"][side] += 1
                        out["fuel_share_sum"][side] += share / fac.FULL
                        if share <= 0:
                            out["fuel_out_turns"][side] += 1
                        if share < fac.FULL:
                            out["fuel_short_turns"][side] += 1
                    if inputs.get(fac.FERTILIZER, 0) > 0:
                        share = f.economy.get(fac.FERTILIZER_SHARE, fac.FULL)
                        out["fert_turns"][side] += 1
                        if share <= 0:
                            out["fert_out_turns"][side] += 1
                        if share < fac.FULL:
                            out["fert_short_turns"][side] += 1
                prices = island.economy.prices
                if prices.get(fac.FUEL, 0) > 0:
                    fuel_sum += prices[fac.FUEL]
                    n_fuel += 1
                if prices.get(fac.FERTILIZER, 0) > 0:
                    fert_sum += prices[fac.FERTILIZER]
                    n_fert += 1
                if float(s.get("food.ratio", 1.0) or 0) < 1.0:
                    out["food_short"] += 1
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            gdp_history.append(gdp)
            fuel_history.append(fuel_sum / n_fuel if n_fuel else 0.0)
            fert_history.append(fert_sum / n_fert if n_fert else 0.0)
            out["real_gdp"] = sum(gdp_history[-LAST:]) / len(gdp_history[-LAST:])
            out["fuel_price"] = sum(fuel_history[-LAST:]) / len(fuel_history[-LAST:])
            out["fuel_price_last"] = fuel_history[-1]
            out["fert_price"] = sum(fert_history[-LAST:]) / len(fert_history[-LAST:])
            out["fert_price_last"] = fert_history[-1]
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.farm.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, json.dumps(out, ensure_ascii=False)[:2000])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.farm.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
