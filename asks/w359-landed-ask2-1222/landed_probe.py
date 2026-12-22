"""w359-landed-ask2-1222: 契約で届いた傷みやすい食料の値段を、欲しい量と売りの量で決める直し MK-56
`market.landed_ask_by_demand`（W-359、既定は切）の切と入を、契約を足した同じ場面で比べる。

土台は、台帳の直しの切り替え 15 個（LEDGER。switches-on3b-1222 で入にするかを測っている物）を入にした main。
どちらの腕も同じ土台で、違うのは MK-56 だけ。

ふつうの世界では契約で届く魚や肉がほとんど無いので、どちらの腕も T0（60）ターンの終わりに、市場経済と混合
経済の島のうち EVERY（3）つに 1 つの島（番号の順）で
- 動いている漁港と牧場を、ふつうの撤退と同じ手順（firms.remove_facility）で閉じる（建て直しは止めない）
- 魚と肉を、一番近い契約相手の島から毎ターン買う無期限の契約を結ぶ（1 ターンの量は T0 に買い手の島で欲しがら
  れていた量の LEVELS 倍を島ごとに順に割り当て、値段は T0 の買い手の島の値段のまま。買い手の通貨で払う）
売り手の倉庫には、船に積む時に契約の量だけ荷を足す（足りずに止まった契約を減らし、量をそろえるため）。
T0 までは 2 つの腕の世界は同じ。

- 腕: --arm off（切。今までどおり値段を問わずに売る）・on（入）・plain（切で、数えのための計算もしない。off が
  本当の切と同じ世界かを確かめるだけに使う）。--ledger off なら 15 個も切（手元の試しだけで使う）
- 数える物: 船で届いた食料が売りに出た島×財×ターンごとに、欲しい量 W・今の値段以下の売りの量 S（どちらの腕も
  MK-56 の式）と値段の動き、指値が何で止まったか。契約の荷の、売りに出した量・売れた量・国の倉庫で傷んで捨てた量。
  契約ごとの値段・売上・支払い。買い手の島の漁港と牧場・約定量・物価・食べられた割合など。参考の欄「買いたい量の
  うち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）

    python landed_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name w359b-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import gate, ledger, simulate, stock
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import firms
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import contracts, distance, lighters, port_of
from hakoniwa_core.units import QUANTITY_SCALE

SWITCH = ("market", "landed_ask_by_demand")
# 土台で入にする切り替え（switches3_probe.py の SWITCHES と同じ 15 個と値）
LEDGER = (
    ("firms.receiver_awaits_cargo", True),
    ("trade.bloc_average_buyers", True),
    ("trade.order_funding", True),
    ("loans.pledge_keep_food", True),
    ("household.food_within_budget", True),
    ("power.owners_keep_food", True),
    ("firms.small_entry.enabled", True),
    ("household.food_share_pass", True),
    ("firms.closing_repay.enabled", True),
    ("firms.grid_hookup", True),
    ("founding.carried_inputs.chemicals", 30),
    ("housing.eviction.enabled", True),
    ("trade.reexport_unsold_imports", True),
    ("market.food_unmet_signal", True),
    ("firms.entry_spare", True),
)
T0 = 60  # このターンの終わりに契約を結ぶ
EVERY = 3  # 市場経済と混合経済の島の、いくつに 1 つを買い手にするか
LEVELS = (0.025, 0.125, 0.5, 1.2)  # 契約の 1 ターンの量 ÷ T0 に欲しがられていた量
GOODS = {"fish": "fishing_port", "meat": "ranch"}
FLOOR = 10_000  # 欲しがられていた量の下限（1000 分の 1 単位。0 に近い島でも契約を結ぶ）
SHORT, GLUT = 1.1, 0.9  # W ÷ S がこれ以上なら足りない、これ以下なら余る
HIGH = 5.0  # 値段が T0 のこの倍数以上なら「高い」と数える（参考）
ECONOMIES = ("market", "mixed")
THIN = 10  # 小さい出力に残す時系列の間隔（ターン）


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無いか、型が違うか、初めから同じ値なら止める。"""
    *keys, last = path.split(".")
    for k in keys:
        raw = raw[k]
    old = raw[last]
    if type(old) is not type(value) or old == value:
        raise SystemExit(f"{path}: {old!r} を {value!r} に替えられない")
    raw[last] = value


def period(t: int) -> str:
    return "t1_60" if t <= T0 else "t61_120" if t <= 120 else "t121_300" if t <= 300 else "t301_end"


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


# --- 場面 ---------------------------------------------------------------------------------------


class Scene:
    """契約を足した場面と、船で届いた食料の数え。"""

    def __init__(self, arm: str) -> None:
        self.arm = arm
        self.contracts: list[dict[str, Any]] = []  # 足した契約（買い手・売り手・財・段・量・値段・番号）
        self.ids: set[int] = set()
        self.buyers: dict[int, dict[str, dict]] = {}  # 買い手の島 → 財 → 契約の記録
        self.close: set[int] = set()  # 漁港と牧場を閉じる島（T0 の次のターンに 1 度）
        # (島, 財) → (W, S, 前の値段, 指値が何で止まったか, 安い注文が入っていたか, 届いた分の売り)
        self.seen: dict[tuple[int, str], tuple] = {}
        self.closed = 0

    # --- 計算への差し込み ---------------------------------------------------------------

    def install(self) -> None:
        scene = self
        asks, ask = mk.Market._landed_asks, mk.landed_ask
        last: dict[str, tuple] = {}

        def landed_ask(bids, sells, held_back, reference, low, update):
            wanted = sum(qty for limit, qty in bids if limit >= reference) + held_back
            on_sale = sum(qty for limit, qty in sells if limit <= reference)
            top = {}

            def raised(*amounts):
                top["v"] = update(*amounts)
                return top["v"]

            chosen = ask(bids, sells, held_back, reference, low, raised)
            how = "-"  # 余るターン
            if "v" in top:
                tags = {limit - 1 for limit, _ in sells}
                how = "free" if chosen == top["v"] else "tag" if chosen in tags else "buyer"
            last["v"] = (wanted, on_sale, reference, how, cheap(bids, on_sale, reference, low))
            return chosen

        def cheap(bids, on_sale, reference, low):
            """売りの量の内に、今の値段に届かない注文があったか（足りないターンでは値段を下げるのに使わない。
            ネオンの見直し #9735 の ②）。"""
            left = on_sale - sum(qty for limit, qty in bids if limit >= reference)
            return left > 0 and any(low <= limit < reference for limit, _ in bids)

        def landed_asks(island, ctx, good, book, low, high):
            last.pop("v", None)
            landed = sum(book.sells[k][0].quantity for k in mk.landed_sells(book))
            out = asks(island, ctx, good, book, low, high)
            if "v" in last:
                scene.seen[(island.id, good)] = (*last["v"], landed)
            # 切の腕は数えるだけで、値段を問わずに売る。入の腕も T0 までは切と同じ世界にする
            return out if scene.arm == "on" and ctx.turn > T0 else {}

        if self.arm != "plain":
            mk.landed_ask = landed_ask
            mk.Market._landed_asks = staticmethod(landed_asks)

        fulfil = trade_stage._Round._fulfil

        def fulfil_with_cargo(round_, c, seller, buyer):
            if c["id"] not in scene.ids:
                return fulfil(round_, c, seller, buyer)
            good = c["good"]
            own = seller.warehouse.pop(good, None)  # 売り手の倉庫の物は使わず、契約の量だけ荷を置く
            stock.add(seller.warehouse, good, c["qty"], round_.turn, round_.defs.goods)
            try:
                return fulfil(round_, c, seller, buyer)
            finally:
                seller.warehouse.pop(good, None)
                if own is not None:
                    seller.warehouse[good] = own

        trade_stage._Round._fulfil = fulfil_with_cargo

        run_island = firms.EntryExit.run_island

        def entry_exit(stage, island, ctx):
            if island.id in scene.close:
                scene.close.discard(island.id)
                kinds = set(GOODS.values())
                for f in [f for f in island.facilities if f.built and f.kind in kinds]:
                    firms.remove_facility(island, ctx, f)
                    scene.closed += 1
            return run_island(stage, island, ctx)

        firms.EntryExit.run_island = entry_exit

        spoil = mk.Market._spoil

        def spoil_seen(island, ctx):
            rows = scene.buyers.get(island.id, {})
            before = {good: stock.total(island.warehouse, good) for good in rows}
            spoil(island, ctx)
            for good, qty in before.items():
                lost = qty - stock.total(island.warehouse, good)
                if lost > 0:
                    rows[good]["by"].setdefault(period(ctx.turn), [0, 0.0, 0.0, 0.0, 0, 0, 0])[5] += lost

        mk.Market._spoil = staticmethod(spoil_seen)

    # --- 契約 ---------------------------------------------------------------------------

    def sign(self, world: Any, config: Any) -> None:
        islands = [i for i in sorted(world.islands.values(), key=lambda i: i.id) if i.has_economy]
        docks = [i for i in islands if port_of(i, config) is not None or lighters(i, config)]
        able = [i for i in docks if i.regime.get("economy") in ECONOMIES]
        buyers = able[::EVERY]
        taken = {i.id for i in buyers}
        for k, buyer in enumerate(buyers):
            free = [i for i in docks if i.id not in taken] or [
                i for i in docks if i.id not in {b.id for b in buyers}
            ]
            if not free:
                continue
            seller = min(free, key=lambda i: (distance(buyer, i), i.id))
            taken.add(seller.id)  # 売り手はなるべく 1 国に 1 つの相手
            self.close.add(buyer.id)
            self.buyers[buyer.id] = {}
            for n, good in enumerate(GOODS):
                level = LEVELS[(k + 2 * n) % len(LEVELS)]
                record = next((m for m in buyer.markets if m.good == good), None)
                wanted = max(FLOOR, record.demand if record is not None else 0)
                qty = max(1, int(wanted * level))
                payload = {
                    "partner": seller.id,
                    "side": "buy",
                    "good": good,
                    "quantity": qty / QUANTITY_SCALE,
                    "price": buyer.economy.prices[good],
                    "currency": buyer.id,
                    "indefinite": True,
                    "delivery": contracts.MARKET,
                }
                why = contracts.propose(world, buyer, payload, world.turn)
                c = contracts.contracts(world)[-1]
                why = why or contracts.accept(world, seller, c, world.turn)
                if why is not None:
                    raise RuntimeError(f"契約を結べない: {why}")
                row = {
                    "id": c["id"],
                    "buyer": buyer.id,
                    "seller": seller.id,
                    "good": good,
                    "level": level,
                    "wanted": wanted,
                    "qty": c["qty"],
                    "price": c["price"],
                    "revenue": 0,
                    "sold": 0,
                    # 期間 → [ターン, 値段 ÷ 契約の値段 の和, 同じ最大, 物価指数の和, 売れた量, 傷んで捨てた
                    # 量, 売上]
                    "by": {},
                    # ターンごとの [ターン, 値段, 欲しい量, 売りの量, 届いた分の売り, 約定量, 島の産出,
                    # 建った漁港か牧場の数, 食べられた割合]
                    "series": [],
                }
                self.contracts.append(row)
                self.buyers[buyer.id][good] = row
                self.ids.add(c["id"])


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    ledger_on, rest = take(rest, "--ledger")
    if arm not in ("off", "on", "plain") or not name or ledger_on not in (None, "off"):
        raise SystemExit("--arm off|on|plain と --name が要る（--ledger は off だけ）")
    scene = Scene(arm)
    scene.install()
    unmet = Unmet()
    unmet.install()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "ledger": [] if ledger_on == "off" else [list(x) for x in LEDGER],  # 土台で入にした物
        "turns": 0,
        "landed": {},  # "ours|other|good|段|期間|short・glut・even|main・minor" → 届いた食料が売りに出た島×財×ターン
        "fell5": {},  # 同じうち値段が 5% 以上下がった物
        "fell1": {},
        "rose1": {},
        # "ours|other|free・tag・buyer|main・minor" → 足りないターンの指値が何で止まったか（free = 足りない割合だけ
        # 上がった、tag = ほかの売り手の値札の手前、buyer = 買い手の指値）
        "guard": {},
        "cheap": {},  # "ours|other|main・minor" → 足りないターンのうち、今の値段に届かない注文が売りの量の内にあった物
        "cargo": {},  # "good|段|期間|short・glut・even" → 足した契約の荷の、売りに出した量 ÷ T0 に欲しがられていた量
        "cargo_sold": {},  # 同じ荷の、売れた量 ÷ T0 に欲しがられていた量
        "cargo_stuck": {},  # 同じ荷の、半分も売れなかった島×ターン
        "buyer_turns": {},  # "期間" → 買い手の島×ターン
        "buyer_fac": {},  # "kind|期間" → 買い手の島の建った漁港・牧場の施設×ターン
        "buyer_rate": {},  # 同じ施設の稼働率（1000 分の 1）の和
        "buyer_made": {},  # "good|期間" → 買い手の島の産出
        "buyer_volume": {},  # "good|期間" → 買い手の島の市場の約定量
        "buyer_price": {},  # "good|期間" → 買い手の島の値段 ÷ T0 の値段 の和
        "buyer_high": {},  # "good|期間" → 買い手の島の値段が T0 の HIGH 倍以上だったターン
        "buyer_peak": {},  # "good|期間" → 買い手の島の値段 ÷ T0 の値段 の最大（集計も最大を取る）
        "buyer_underfed": {},  # "期間" → 買い手の島の、食べられた割合 0.95 未満のターン
        "buyer_fed": {},  # "期間" → 買い手の島の、食べられた割合の和
        "buyer_gdp": {},  # "期間" → 買い手の島の実質 GDP の和
        "buyer_output": {},  # "期間" → 買い手の島の実質の産出の和
        "buyer_cpi": {},  # "期間" → 買い手の島の物価指数の和
        "rest_turns": {},  # "期間" → 買い手でない市場経済・混合経済の島×ターン
        "rest_cpi": {},  # "期間" → その島の物価指数の和
        "underfed": {},  # "grp|期間" → 食べられた割合 0.95 未満の島×ターン
        "real_output": {},
        "real_gdp_by": {},
        "log_kinds": {},
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    foods: set[str] = set()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        config, defs = game.config, game.defs
        if SWITCH[1] not in config.raw[SWITCH[0]]:
            raise KeyError(".".join(SWITCH))
        for key, value in out["ledger"]:
            set_switch(config.raw, key, value)
        # 切の腕も W を同じ式で数えるために入にし、決めた指値は使わない（install の landed_asks）
        config.raw[SWITCH[0]][SWITCH[1]] = arm != "plain"
        foods.update(g for g, d in defs.goods.items() if "food" in d)
        run = game.engine.run_turn

        def run_turn(world):
            if world.turn == T0 and not scene.contracts:
                scene.sign(world, config)
            scene.seen.clear()
            unmet.side.clear()
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            for (iid, good), (wanted, on_sale, before, held, low_bids, landed) in scene.seen.items():
                if t <= T0:
                    continue
                island = world.islands[iid]
                record = next(m for m in island.markets if m.good == good)
                row = scene.buyers.get(iid, {}).get(good)
                ratio = wanted / on_sale if on_sale else 99.0
                kind = "short" if ratio >= SHORT else "glut" if ratio <= GLUT else "even"
                # 届いた分が売りの半分に届かないターンは分ける（商社が安い指値で売る輸入の荷などが値段を決める）
                share = "main" if landed * 2 >= on_sale else "minor"
                who = f"ours|{good}|{row['level']}" if row else f"other|{good}|-"
                if held != "-":
                    side = "ours" if row else "other"
                    add(out["guard"], f"{side}|{held}|{share}", 1)
                    if low_bids:
                        add(out["cheap"], f"{side}|{share}", 1)
                if row:
                    sold = sum(
                        x.quantity for x in island.trades if x.good == good and x.seller == ledger.GOV
                    )
                    key = f"{good}|{row['level']}|{p}|{kind}"
                    add(out["cargo"], key, landed / row["wanted"])
                    add(out["cargo_sold"], key, sold / row["wanted"])
                    if sold * 2 < landed:
                        add(out["cargo_stuck"], key, 1)
                key = f"{who}|{p}|{kind}|{share}"
                add(out["landed"], key, 1)
                move = record.price / before - 1 if before else 0.0
                if move <= -0.05:
                    add(out["fell5"], key, 1)
                if move <= -0.01:
                    add(out["fell1"], key, 1)
                if move >= 0.01:
                    add(out["rose1"], key, 1)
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
                real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                add(out["real_output"], key, gate.real_output(s, prices0[i]))
                add(out["real_gdp_by"], key, real)
                out["starved"] += int(s.get("population.starved", 0) or 0)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                if cpi:
                    gdp += real
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                unmet.island(island, key, prices0[i], foods)
                rows = scene.buyers.get(i)
                if not rows:
                    if grp == "other":
                        add(out["rest_turns"], p, 1)
                        add(out["rest_cpi"], p, cpi)
                    continue
                add(out["buyer_turns"], p, 1)
                add(out["buyer_gdp"], p, real)
                add(out["buyer_output"], p, gate.real_output(s, prices0[i]))
                add(out["buyer_cpi"], p, cpi)
                add(out["buyer_fed"], p, ratio or 0)
                if ratio is not None and ratio < 0.95:
                    add(out["buyer_underfed"], p, 1)
                for good, row in rows.items():
                    kind = GOODS[good]
                    rates = [f.operating_rate for f in island.facilities if f.built and f.kind == kind]
                    here = len(rates)
                    add(out["buyer_fac"], f"{kind}|{p}", here)
                    add(out["buyer_rate"], f"{kind}|{p}", sum(rates))
                    made = s.get(f"production.{good}", 0) or 0
                    add(out["buyer_made"], f"{good}|{p}", made)
                    price = island.economy.prices[good]
                    level = price / row["price"]
                    key = f"{good}|{p}"
                    add(out["buyer_price"], key, level)
                    out["buyer_peak"][key] = max(level, out["buyer_peak"].get(key, 0.0))
                    if level >= HIGH:
                        add(out["buyer_high"], key, 1)
                    trades = [x for x in island.trades if x.good == good and x.seller == ledger.GOV]
                    sold, revenue = sum(x.quantity for x in trades), sum(x.amount for x in trades)
                    row["sold"] += sold
                    row["revenue"] += revenue
                    by = row["by"].setdefault(p, [0, 0.0, 0.0, 0.0, 0, 0, 0])
                    by[0] += 1
                    by[1] += level
                    by[2] = max(by[2], level)
                    by[3] += cpi
                    by[4] += sold
                    by[6] += revenue
                    w, on_sale, *_, landed = scene.seen.get((i, good), (0, 0, 0))
                    volume = next((m.volume for m in island.markets if m.good == good), 0)
                    add(out["buyer_volume"], key, volume)
                    fed = s.get("food.ratio", 0)
                    row["series"].append([t, price, w, on_sale, landed, volume, made, here, fed])
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            for row in scene.contracts:
                c = contracts.find(world, row["id"])
                if c is not None:
                    row["delivered"], row["paid"] = c["delivered"], c["paid"]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["closed"] = scene.closed
    out.update(unmet.out)
    with open(f"{name}.series.json", "w", encoding="utf-8") as fh:
        json.dump(scene.contracts, fh, ensure_ascii=False)
    out["contracts"] = [
        {**row, "series": [x for x in row["series"] if x[0] % THIN == 0]} for row in scene.contracts
    ]
    with open(f"{name}.w359.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w359.json"]
    print("simulate の戻り値", code, arm, "契約", len(scene.contracts), "閉じた施設", scene.closed)
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
