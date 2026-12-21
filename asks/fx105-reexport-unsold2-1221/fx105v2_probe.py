"""台帳 C4 の FX-105（trade.reexport_unsold_imports。島に買い手のいない輸入の荷を全部輸出し直す）の測り直し
（ネオンの見直し #9659 で直した版。前の台本 fx105_probe.py に、圏の値段の底と #9659 の件の数えを足した物）。
game.yaml の 1 つの値を切り替える（切 = 前のまま、入 = 入）。simulate を --gate --out つきで回し、毎ターン数える
（読むだけで、計算は変えない）:

- 線に使う物: 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数
  （島の平均）。数え方は w238-keep-food3-1221 の台本と同じ。崩れの数と値段の外れ（関門の行）は simulate の出力。
- 参考（財ごと）:
  - converted: FX-105 が手元の荷を全部輸出し直す荷にした回（商社 × 財の、島に買い手のいない売れ残りごとに 1 回。
    圏で売れずに島へ戻されて同じターンに替え直した分は数えない）と、そのときの量（converted_qty）
  - locked: 商社が輸入の向きの荷を手元に持ち、島の市場に買いたい量が無く、島の売り手（施設と国の倉庫。
    traders.home_supply の量）が売りに出していた（商社 × 財 × ターン）。向きの鍵で島の余りを輸出に買えない形
  - locked_re: locked のうち、手元の荷に輸出し直す荷（REEXPORT。FX-64 か FX-105）があった分（圏で売っている間も
    向きは輸入のままなので、島の余りを輸出に買えない）。locked − locked_re がまだ輸出し直していない分
  - idle: 同じく買いたい量が無いが、島の売り手も売りに出していなかった（商社 × 財 × ターン。FX-105 は替えない）
  - written_off: 商社が廃棄した荷の量（trade.dispose_write_off。ログ trader_written_off の amount の和）
  - starved: 飢えで亡くなった人
  - far_re: 輸出し直す荷（REEXPORT。FX-64 か FX-105）があり、輸出し直す圏が島の入っていない圏だった（商社 × 財
    × ターン。#9659 の 1-1。直した FX-105 は選ばないので、残るのは FX-64 の側の別の件の分）
  - converted_not_bm: converted のうち、輸出し直す圏が荷を買う圏（bm）でなかった回（2 つ以上の圏に入った島で
    輸出の見込みの圏を先に選んだ回か、bm が圏の外の圏だった回。#9659 の 2-1）
  - transit_gap: FX-105 で替えた荷を前のターンに持っていた商社 × 財が、このターンに手元が 0 で、運ぶ途中の荷が
    あった回（#9659 の 2-2。着いた荷はまた 3 ターン島の市場に出してから輸出し直す）
- 圏の値段の底（bloc_floor。#9659 の 4 の 2 つ目）: 圏 × 財ごとに、初めて値段が付いたターンの値段に対する一番低い
  値段の比と、そのターン、そのターンの加盟国の数、0.2 倍を割っていたターン数。値段は圏の値段の記録
  （blocs の prices。決済通貨）
- 参考の欄「買いたい量のうち買えなかった割合」（崩れの数え方の会議 #9482 の結論 #9614、ネオンの返事 #9623）:
  下の Unmet。数え方は部品 unmet_reference.py（sha256 0d2d2e04…）と同じで、中身をそのまま写した。

    python fx105v2_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fx105v2-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate, stock
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.trade import blocs as tblocs
from hakoniwa_core.trade import traders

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

        def by_group(config, orders, filled):
            res = original(config, orders, filled)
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


# --- FX-105 の数え ---------------------------------------------------------------------------

def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


LOW = 0.2  # 圏の値段の底: 初めの値段のこの倍を割ったターンを数える


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "converted": {},  # 財 → FX-105 が全部を輸出し直す荷にした回
        "converted_qty": {},  # 財 → そのときの手元の荷の量（数の単位）
        "locked": {},  # 財 → 向きの鍵で島の余りを輸出に買えない（商社 × 財 × ターン）
        "locked_re": {},  # 財 → locked のうち、輸出し直す荷（REEXPORT）があった分
        "idle": {},  # 財 → 買い手も島の売り手もいない輸入の荷（商社 × 財 × ターン）
        "written_off": {},  # 財 → 商社が廃棄した荷の量
        "far_re": {},  # 財 → 輸出し直す圏が島の入っていない圏だった（商社 × 財 × ターン）
        "converted_not_bm": {},  # 財 → converted のうち輸出し直す圏が bm でなかった回
        "transit_gap": {},  # 財 → 替えた荷を売り切ったターンに運ぶ途中の荷があった回
        # "圏|財" → [初めの値段, 一番低い比, そのターン, そのターンの加盟国の数, 0.2 倍を割ったターン数]
        "bloc_floor": {},
    }
    gdp_history: list[float] = []
    marked: set[tuple[int, int, str]] = set()  # FX-105 で替えた荷を持つ（島, 商社, 財）
    ref = Unmet(market_mod)
    ref.install()
    prices0: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"]["reexport_unsold_imports"] = on
        defs, config = game.defs, game.config
        clearance = config.get("trade.clearance_turns")
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            ref.new_turn()
            report = run(world)
            out["turns"] += 1
            p = period(world.turn)
            gdp = pop = cpi_sum = 0.0
            n = 0
            now: set[tuple[int, int, str]] = set()
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                ref.island(island, f"{grp}|{p}", prices0[island.id], food_goods)
                records = {r.good: r for r in island.markets}
                members = traders.views(island)  # 島の入っている圏（読むだけ）
                for f in island.facilities:
                    tr = (f.economy or {}).get("trade")
                    if not isinstance(tr, dict):
                        continue
                    for good, item in (tr.get("goods") or {}).items():
                        if not isinstance(item, dict):
                            continue
                        re_bloc = item.get(traders.REEXPORT_BLOC)
                        if (
                            item.get(traders.REEXPORT, 0) > 0
                            and re_bloc is not None
                            and str(re_bloc) not in members
                        ):
                            _add(out["far_re"], good, 1)
                        if item.get("dir") != traders.IMPORT:
                            continue
                        held = stock.total(f.stock, good)
                        key = (island.id, f.id, good)
                        if held <= 0:
                            if key in marked and item.get("transit", 0) > 0:
                                _add(out["transit_gap"], good, 1)
                            continue
                        if item.get(traders.NO_BUYERS, 0) >= clearance and item.get(traders.REEXPORT, 0) > 0:
                            now.add(key)
                            if key not in marked:
                                _add(out["converted"], good, 1)
                                _add(out["converted_qty"], good, held)
                                if re_bloc != item.get("bm"):
                                    _add(out["converted_not_bm"], good, 1)
                        rec = records.get(good)
                        if rec is not None and rec.demand > 0:
                            continue
                        if traders.home_supply(island, rec)[0] > 0:
                            _add(out["locked"], good, 1)
                            if item.get(traders.REEXPORT, 0) > 0:
                                _add(out["locked_re"], good, 1)
                        else:
                            _add(out["idle"], good, 1)
                for entry in island.log:
                    if entry.kind == "trader_written_off":
                        _add(out["written_off"], entry.args.get("good"), entry.args.get("amount", 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            for b in tblocs.blocs(world):  # 圏の値段の底（読むだけ）
                for good, price in (b.get("prices") or {}).items():
                    if not price or price <= 0:
                        continue
                    row = out["bloc_floor"].setdefault(f"{b['id']}|{good}", [price, 1.0, world.turn, 0, 0])
                    ratio = price / row[0]
                    if ratio < row[1]:
                        row[1], row[2], row[3] = ratio, world.turn, len(b.get("members") or ())
                    if ratio < LOW:
                        row[4] += 1
            marked.clear()
            marked.update(now)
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
    with open(f"{name}.fx.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("converted", "locked", "far_re")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fx.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
