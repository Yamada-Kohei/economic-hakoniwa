"""契約の荷の船（SH-01〜SH-08・SH-24・SH-25。trade.contract_carriage、設計書 19 の段 1）と、造船所の直し（FX-117。
trade.order_price、台帳 W-389）の測り。

標準の世界には二国間契約がほとんどないので、どの腕にも同じ決まりで契約を足して回す。輸送船の値段の上げ止め
FX-110 と荷の数え方 FX-106 は、回す土台で既定が入なので、どの腕でも入。腕:

- now: 今のまま（契約の荷の船も、造船所の直し FX-117 も切）
- yard: 造船所の直し（trade.order_price）だけ入
- on: 造船所の直しと、契約の荷の船を、建国から入
- late: 造船所の直しは建国から入。契約の荷の船は 150 ターン目まで切、次のターンから入（公開世界のように、動いている
  世界の途中で入にする形）
- jit: now のまま、trade.cost_markup だけを 0.1 → 0.101 にして揺らす（何も直していないのに出る差の大きさを見る）
- sell: on と同じで、契約の 3 つに 1 つを売り手が運ぶ形にする（記録だけ）
- zero: now と同じ（契約を足さない世界で、差分を当てない土台と指紋を比べる分の名前）
- main: 設定に触らない（差分を当てない土台で回す分）

足す契約（--contracts no なら足さない）: 60 ターン目の終わりから、島の 3 分の 1（2 島から）を買い手に選び、買い手
ごとに 4 島（足りなければある分）を売り手にする。だれとだれが結ぶかは、場面と種だけで決める（距離の分かれ方は、
公開世界の契約 43 組に合わせる）ので、どの腕も同じ。品と量と値段は 12 ターンごとに、直近 12 ターンの輸入と輸出から
同じ決まりで決め直す。量は、買い手の輸入の 5〜97%（公開世界の 10 島の割合を割り当てる。真ん中の値は 58%）に
LOAD を掛けた分にする。LOAD は、切の腕だけの回し sh1-load-1223（20 本）から、回す前に書いた決まりどおりに選んだ:
公開世界の T309〜T332 は契約の荷が船の 27% を休まず使うので、同じころ（T301〜360）に、plan と open の平均が 27% に
なる値にする。

量には、港の力の上の限りもある（PORT）。島の港が 1 ターンに積み下ろしできる重さの 75% から、契約のほかの荷（圏の荷
など。直近 12 ターンの平均）を引いた残りまでしか、その島の契約（買いと売りの合計）を結ばない。公開世界の一番混んだ
港は 74%（T309〜T332）。この限りがないと、2 回目の下見（sh1-pilot2-1222）の plan で、港の力より多い契約を結ぶ島が
でき、着いた荷が沖で待ち続けて、切でも入でも、その島の輸出まで止まった。公開世界にない形なので、どの腕でも足さない。

前の 2 回（sh1-carriage-1223・sh2-carriage-1227）と、足す契約の決まりは同じ。足した記録:

- 毎ターンの数: SH-24 で数えた契約・国・隻数、数えた国が頼んだ船、SH-25 で用意した分から買った燃料、船の注文の出来事
- stuck: 船を頼めない国の、足りない荷（ターン・手配する国・頼めないわけ・数えた先の国か、ないわけ・契約の数・隻数）
- states: 船が足りないか注文のある国の、6 ターンごとの船・注文・造船所
- fuel: 安い燃料の売れ残りがあるのに燃料切れの船がある国の、海運業の手元・賃金・返す額・用意した分
- events: 船の注文・取り消し・引き渡し・船団に入った船・寿命で解いた船
- yards: 注文のある造船所と、注文がなくなってから 24 ターンまでの造船所の、ターンごとの記録（yard_rows の説明）
- avoided: 造船所はあるのにどこにも頼めず、市場で船を買う形に戻った国の、ターンごとの記録 [ターン, 国, 造船所ごとの
  わけ, 頼みたかった船, 船団, 出ている船]（ネオンの見直し #10051 の勧め）

simulate を --gate --out つきで回し、毎ターンの数と上の記録を <名前>.sh2.json に書く。

    python carriage_probe.py --arm on --scenario plan --seed 1 --turns 500 --name sh4-on-plan-s1
"""

from __future__ import annotations

import json
import math
import os
import random
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, ledger, simulate, stock
from hakoniwa_core.economy import (
    banks,
    books,
    equipment,
    facility_entity,
    funds,
    is_seized,
    is_self_supporting,
    is_stopped,
    payer_of,
)
from hakoniwa_core.economy import start as start_up
from hakoniwa_core.economy.freight import on as freight_on
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.market import auction
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.modules.banking import Banking
from hakoniwa_core.modules.market import Market
from hakoniwa_core.trade import (
    cells,
    contracts,
    shipping_of,
    ships,
    started,
    traders,
    unit_weight,
    weight,
    world_state,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.units import QUANTITY_SCALE, part, to_basis

ARMS = ("now", "yard", "on", "late", "jit", "sell", "zero", "main")
FIXED = ("yard", "on", "late", "sell")  # 造船所の直し（FX-117）が入の腕
FIRST = 60  # 契約を足し始めるターン（このターンの終わり）
EVERY = 12  # 品と量と値段を決め直す間隔
SWITCH = 150  # late を入にする前の最後のターン
PARTNERS = 4  # 買い手 1 島の契約の相手の数（公開世界の平均 4.3）
GOODS = 2  # 相手 1 島の契約の数
# 公開世界（T309〜T332）の、契約の輸入の内訳を取った買い手 10 島の「契約の輸入 ÷ 全部の輸入」と、契約の相手 43 組
# の区画の数
SHARES = (0.05, 0.27, 0.34, 0.57, 0.57, 0.59, 0.62, 0.83, 0.92, 0.97)
SPANS = (1, *[2] * 4, *[3] * 8, *[4] * 4, *[5] * 7, *[6] * 6, *[7] * 6, *[8] * 4, 9, 11, 11)
LOAD = 0.75  # 契約の量に掛ける数（上の文。公開世界の、船に対する契約の荷の重さに合わせる）
BUYERS = 3  # 島の何分の 1 を買い手にするか
PORT = 0.75  # 島の港の力のうち、契約とほかの荷を合わせて使ってよい割合（公開世界の一番混んだ港が 74%）
DIGEST_EVERY = 20
STATES_EVERY = 6  # states を書く間隔
YARD_AFTER = 24  # 注文がなくなった造船所を、続けて記録するターン数
CALL_TURNS = 12  # 数えた国が頼んだ船と見るのは、最後に数えてからこのターン数まで（船の足りない記録の長さと同じ）
EVENTS = {  # 島の知らせ → 出来事の名前
    "ship_order_placed": "placed",  # 前注文
    "ship_order_cancelled": "late",  # 期日に届かない取り消し
    "ship_order_defaulted": "unpaid",  # 払えない取り消し（買い手の倒産も）
    "ship_order_delivered": "delivered",  # 引き渡し
    "ships_commissioned": "joined",  # 船団に入った（引き渡しと、市場で買った船）
    "ships_scrapped": "scrapped",  # 寿命
}


def value_of(argv: list[str], flag: str, default: str) -> str:
    return argv[argv.index(flag) + 1] if flag in argv else default


class Deals:
    """足す契約。だれとだれが結ぶかは、場面と種と島の場所だけで決める。"""

    def __init__(self, scenario: str, seed: int, sell_third: bool, load: float, buyers: int) -> None:
        self.rng = random.Random(f"sh1-{scenario}-{seed}")
        self.load, self.buyers = load, buyers
        self.sell_third = sell_third
        self.pairs: list[tuple[int, list[int], float]] = []  # (買い手, 売り手, 契約の輸入の割合)
        self.live: dict[tuple[int, int, str], dict] = {}  # (買い手, 売り手, 財) → 契約
        self.sums: dict[tuple[int, int, str], dict[str, float]] = {}  # 同じ鍵 → この EVERY ターンの合計
        self.seen: dict[int, dict[str, dict[str, list[float]]]] = {}  # 島 → 輸入・輸出 → 財 → 直近の量
        self.docked: dict[int, list[float]] = {}  # 島 → 港で積み下ろしした重さ（トン）の直近
        self.moved: dict[int, list[float]] = {}  # 島 → そのうち契約の分（積んだ重さ。買いも売りも）
        self.made = 0

    def choose(self, world) -> None:
        """買い手と売り手の組を決める（1 度だけ）。"""
        ids = [i for i in world.island_ids() if world.islands[i].has_economy]
        buyers = self.rng.sample(ids, max(2, math.ceil(len(ids) / self.buyers)))
        shares = list(SHARES)
        self.rng.shuffle(shares)
        for n, b in enumerate(buyers):
            left = [i for i in ids if i != b]
            sellers = []
            for _ in range(min(PARTNERS, len(left))):
                aim = self.rng.choice(SPANS)
                near = min(left, key=lambda i: (abs(cells(world.islands[b], world.islands[i]) - aim), i))
                left.remove(near)
                sellers.append(near)
            self.pairs.append((b, sellers, shares[n % len(shares)]))

    def look(self, world) -> None:
        """島ごとの輸入と輸出の量を、直近 EVERY ターン分だけ覚える。"""
        for i, island in world.islands.items():
            rows = self.seen.setdefault(i, {"import": {}, "export": {}, "production": {}})
            prices = island.economy.prices if island.has_economy else {}
            for kind, table in rows.items():
                now = {}
                for key, v in island.stats.items():
                    head, _, good = key.partition(".")
                    if head == kind and good in prices and v:
                        now[good] = float(v) if kind == "production" else v / max(1, prices[good])
                for good in set(table) | set(now):
                    table[good] = [*table.get(good, []), now.get(good, 0.0)][-EVERY:]

    def dock(self, used: dict[int, float], moved: dict[int, float]) -> None:
        """島ごとの、港で積み下ろしした重さと、契約で運んだ重さ（トン）を覚える。"""
        for table, now in ((self.docked, used), (self.moved, moved)):
            for i in set(table) | set(now):
                table[i] = [*table.get(i, []), now.get(i, 0.0)][-EVERY:]

    def _port_left(self, island, config) -> float:
        """契約に使ってよい港の力（トン／ターン）: 港の力 × PORT − 契約のほかの荷。"""
        used, moved = (sum(t.get(island.id, [])) / EVERY for t in (self.docked, self.moved))
        return PORT * ships.island_capacity(island, config) - max(0.0, used - moved)

    def _mean(self, island: int, kind: str) -> dict[str, float]:
        return {g: sum(v) / EVERY for g, v in self.seen.get(island, {}).get(kind, {}).items() if any(v)}

    def renew(self, world, defs, config, weights) -> None:
        """品・量・値段を決め直す。同じ組で同じ品なら同じ契約を続け（量と値段だけ変える）、そうでなければ前の契約を
        終わらせて新しく結ぶ。"""
        turn = world.turn
        keep: dict[tuple[int, int, str], dict] = {}
        port = {i: self._port_left(island, config) for i, island in world.islands.items() if started(island)}
        for b, sellers, share in self.pairs:
            buyer = world.islands[b]
            sellers = [s for s in sellers if started(world.islands[s])]
            if not sellers or not started(buyer):  # 貿易を始めていない国（港も海運業もない）とは結ばない
                continue
            wants = {g: q for g, q in self._mean(b, "import").items() if unit_weight(defs, g) > 0 and g in weights}
            # 決まった値段で見た、契約で買う額
            goal = self.load * share * sum(q * weights[g] for g, q in wants.items())
            slots = [(s, k) for k in range(GOODS) for s in sellers]
            for n, (s, _) in enumerate(slots):
                seller = world.islands[s]
                sells, makes = self._mean(s, "export"), self._mean(s, "production")
                part = goal / (len(slots) - n)
                best = None
                for g, q in wants.items():
                    if (b, s, g) in keep or g not in seller.economy.prices:
                        continue
                    old = self.live.get((b, s, g))
                    # 売り手が出せる量: 直近の輸出（今の契約の分も入っている）か、作っている量の 2 割の多いほう
                    can = max(sells.get(g, 0.0), 0.2 * makes.get(g, 0.0))
                    tons = weight(defs, g, 1000 * QUANTITY_SCALE) / 1000 / QUANTITY_SCALE  # 1 単位の重さ（トン）
                    room = max(0.0, min(port[b], port[s])) / tons
                    qty = min(q, can, part / weights[g], room)
                    worth = qty * weights[g] * (1.2 if old is not None else 1.0)  # 続ける契約を少し優先する
                    if qty * QUANTITY_SCALE >= 1 and (best is None or (worth, g) > best[0]):
                        best = ((worth, g), g, qty)
                if best is None:
                    continue
                _, g, qty = best
                wants[g] -= qty
                goal -= qty * weights[g]
                load = weight(defs, g, round(qty * QUANTITY_SCALE)) / QUANTITY_SCALE
                port[b], port[s] = port[b] - load, port[s] - load
                keep[(b, s, g)] = self._sign(world, config, buyer, seller, g, round(qty * QUANTITY_SCALE), turn)
        for key, c in self.live.items():
            if key not in keep:
                c["state"], c["end"] = contracts.ENDED, turn
        self.live = keep

    def _sign(self, world, config, buyer, seller, good: str, qty: int, turn: int) -> dict:
        c = self.live.get((buyer.id, seller.id, good))
        if c is None:
            self.made += 1
            currency = (seller if self.made % 2 else buyer).id
            c = {
                "id": trade_mod.next_id(world_state(world), "contract"),
                "seller": seller.id,
                "buyer": buyer.id,
                "proposer": seller.id,
                "good": good,
                "currency": currency,
                "turns": None,
                "indefinite": True,
                "state": contracts.ACTIVE,
                "created": turn,
                "start": turn + 1,
                "end": None,
                "delivered": 0,
                "paid": 0,
                "short": 0,
                "delivery": contracts.MARKET,
            }
            if self.sell_third and self.made % 3 == 0:
                c["carriage"] = contracts.BY_SELLER
            contracts.contracts(world).append(c)
            for island in (buyer, seller):
                if island.id != currency:
                    fxrates.ensure(world, island, currency)
        price = max(1, seller.economy.prices[good])  # 売り手の島の今の値段
        if c["currency"] != seller.id:
            price = max(1, fxrates.to_foreign(seller, c["currency"], price))
        c["qty"], c["price"] = max(1, qty), price
        return c


def yard_rows(world, defs, config, rows: list, last: dict) -> None:
    """注文のある造船所の、このターンの記録。1 行は [ターン, 島, 造船所, 持ち主, 動いた割合（1000 分の 1）, 止まったわけ,
    人, 要る人, 目標, 賃金, 島の平均賃金, 設備の具合, 島の船の値段, 海運業の払う上限, 造る費用, 手元のお金,
    原料ごとの [手元, 1 ターンに要る量, 島の値段, 市場の買いたい量, 約定, 売り],
    注文ごとの [量, 作れた量, 頼んだターン, 期日, 払われた額, 値段], [差し押さえ, 閉鎖の途中, 止めた]]。"""
    good, power = config.get("trade.ship_good"), config.get("power.good")
    for island in world.islands.values():
        if not island.has_economy:
            continue
        yards = [f for f in island.facilities if ship_orders.builds_ships(defs, config, f)]
        for f in yards:
            if ship_orders.orders_of(f):
                last[island.id, f.id] = world.turn
        yards = [f for f in yards if world.turn - last.get((island.id, f.id), -(10**9)) <= YARD_AFTER]
        if not yards:
            continue
        records, prices = {m.good: m for m in island.markets}, island.economy.prices
        top = ships.most_to_pay(island, defs, config)
        for f in yards:
            e, needs = f.economy, {}
            for g, qty in fac.recipe_of(defs, f)["inputs"].items():
                m = records.get(g)
                sold = [m.demand, m.volume, m.supply] if m is not None and g != power else [0, 0, 0]
                needs[g] = [stock.total(f.stock, g), qty, prices.get(g, 0), *sold]
            rows.append([
                world.turn, island.id, f.id, f.owner, f.operating_rate, f.status, f.workers, e.get("wanted", 0), e.get("target"),
                e.get("wage", 0), island.economy.average_wage, round(equipment.condition(f), 3), prices.get(good, 0), top or 0,
                ship_orders._cost(island, defs, config, f, world.turn), funds.available(island, payer_of(defs, config, f)), needs,
                [[o["qty"], o["built"], o["placed"], o["due"], o["paid"], o["price"]] for o in ship_orders.orders_of(f)],
                [is_seized(f), "closing" in e, is_stopped(f)],
            ])


def main(argv: list[str]) -> int:
    arm = value_of(argv, "--arm", "")
    name = value_of(argv, "--name", "")
    add = value_of(argv, "--contracts", "yes") == "yes"
    first = int(value_of(argv, "--first", str(FIRST)))  # 手元の短い試しのときだけ変える
    switch = int(value_of(argv, "--switch", str(SWITCH)))
    start_ships = value_of(argv, "--start-ships", "")
    load = float(value_of(argv, "--contract-load", str(LOAD)))  # 契約の量を合わせる回しのときだけ変える（buyers も）
    buyers = int(value_of(argv, "--buyers", str(BUYERS)))
    states = value_of(argv, "--states", "yes") == "yes"  # no は、記録が計算を変えない確かめのときだけ
    if arm not in ARMS or not name:
        print("arm は", "・".join(ARMS), file=sys.stderr)
        return 1
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a in ("--arm", "--name", "--contracts", "--first", "--switch", "--start-ships", "--contract-load", "--buyers", "--states"):
            skip = True
        else:
            rest.append(a)
    scenario, seed = value_of(argv, "--scenario", "none"), int(value_of(argv, "--seed", "1"))
    out: dict = {
        "arm": arm, "scenario": scenario, "seed": seed, "contracts": add, "first": first, "switch": switch,
        "load": load, "buyers": buyers,
        "pairs": [], "rows": [], "digests": {}, "deals": [], "stuck": [], "states": [], "fuel": [], "events": [], "yards": [], "avoided": [],
    }
    deals = Deals(scenario, seed, arm == "sell", load, buyers)
    now: dict = {}  # このターンの数
    seen_yards: dict[tuple[int, int], int] = {}  # (島, 造船所) → 最後に注文のあったターン
    called: dict[int, int] = {}  # 島 → 足りない船を最後に数えられたターン（SH-24）
    calls: dict[tuple, list[float]] = {}  # このターンの (手配する国, 船を頼めないわけ, 数えた先か、ないわけ) → [契約, 隻]
    start_prices: dict[int, dict[str, int]] = {}
    weights: dict[str, float] = {}

    def count(key: str, value: float) -> None:
        now[key] = now.get(key, 0.0) + value

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        config, defs = game.config, game.defs
        settings = config.raw["trade"]
        # 土台では、上げ止めと荷の数え方が既定で入
        assert settings["foreign_carrier"]["caps_ship_price"] is True, "上げ止めが切の土台"
        assert settings["cargo_at_cost"] == {"gdp": True, "profit": True}, "荷の数え方が切の土台"
        assert config.raw["freight"]["weight"]["enabled"] is True, "重さの運賃が切の土台"
        assert config.raw["recycling"]["enabled"] is True, "鉄くずが切の土台"
        if arm != "main":
            assert settings["contract_carriage"]["enabled"] is False, "契約の荷の船が入の版"
            assert settings["order_price"] == {"enabled": False, "markup": 0.1}, "造船所の直しが入の版"
            settings["contract_carriage"]["enabled"] = arm in ("on", "sell")
            settings["order_price"]["enabled"] = arm in FIXED
        if start_ships:  # 手元の短い試しのときだけ
            settings["start_ships"] = float(start_ships)
        if arm == "jit":
            settings["cost_markup"] *= 1.01
        capacity = config.get("trade.ship_capacity") * QUANTITY_SCALE
        rnd = trade_mod._Round
        rounds: list = []  # このターンの貿易の段
        begin = rnd.__init__

        def keep_round(self, *args, **kwargs):
            begin(self, *args, **kwargs)
            rounds[:] = [self]

        rnd.__init__ = keep_round

        def cpi_of(island) -> float:
            return float(island.stats.get("cpi", 0) or 0) or 100.0

        # 運賃の払い（外国の船と借りた船）: 払うはずだった額と、払えなかった額（どちらも ÷ 物価）
        def wrap_pay(inner, who):
            def pay(self, payer, *args, **kwargs):
                before = self.islands[payer.id].unpaid
                value = inner(self, payer, *args, **kwargs)
                short = (self.islands[payer.id].unpaid - before) * 100 / cpi_of(payer)
                route = kwargs.get("route")
                if route is None:  # 位置で渡される経路（books の印）
                    route = next((a for a in args if a in (books.ROUTE_CONTRACT, books.ROUTE_BLOC)), "")
                key = "contract" if route == books.ROUTE_CONTRACT else "bloc"
                count(f"{key}_{who}_paid", value * 100 / cpi_of(payer))
                count(f"{key}_unpaid", short)
                return value

            return pay

        rnd._pay_foreign = wrap_pay(rnd._pay_foreign, "foreign")
        rnd._pay_carrier = wrap_pay(rnd._pay_carrier, "lent")
        own_pay = rnd._pay_freight

        def pay_own(self, island, payer, amount, f, *args, **kwargs):
            before = self.islands[island.id].unpaid
            value = own_pay(self, island, payer, amount, f, *args, **kwargs)
            if f is None:  # 政府が払う運賃（契約の荷）
                count("contract_own_paid", value * 100 / cpi_of(island))
                count("contract_own_unpaid", (self.islands[island.id].unpaid - before) * 100 / cpi_of(island))
            return value

        rnd._pay_freight = pay_own

        # 商社の輸入: 流そうとした分・圏の市場に出せた分・外貨で止まった分（決まった値段）
        import_order = rnd._import_order

        def counted_order(self, island, f, entity, item, good, bloc, left, money_left):
            want = traders.import_want(config, item, traders.is_planned(island))
            order = import_order(self, island, f, entity, item, good, bloc, left, money_left)
            terms, _ = self._import_terms(island, good, bloc)
            flow = min(want, item.get("m", 0))
            if terms is not None and flow > 0:
                got = min(order.quantity if order is not None else 0, flow)
                z = weights.get(good, 0) / QUANTITY_SCALE
                count("flow", z * flow)
                if item.get("why") == trade_mod.WHY_MONEY:
                    count("flow_money", z * (flow - got))
            return order

        rnd._import_order = counted_order

        # 船の燃料: 外国の船より安く走れる燃料が売れ残っているのに、燃料が足りずに出られない船
        after = Market._fuel_reserves_after_clearing

        def fuel_left(self, island, ctx, books_by_good, results, rates, official, persons):
            after(self, island, ctx, books_by_good, results, rates, official, persons)
            f = shipping_of(island, config)
            if f is None or not f.built:
                return
            free = ships.free(config, f)
            stuck = max(0, free - ships.fuel_room(config, f, 2)) / capacity  # 往復 2 ターン（一番近い航海）
            count("free", free / capacity)
            count("stuck", stuck)
            if stuck <= 0 or arm == "main":
                return
            rate = island.scratch["freight_household"]
            # 運賃の率の表は、読むだけでも、まだない財の行が増える（economy/freight.py の on）。表は状態に残る
            # （economy.freight の household_goods）ので、記録のために増えた行は元に戻す
            table = getattr(rate, "goods", None)
            kept = None if table is None else dict(table)
            try:
                cheap_left(self, island, ctx, books_by_good, results, official, persons, f, stuck, rate)
            finally:
                if kept is not None:
                    table.clear()
                    table.update(kept)

        def cheap_left(self, island, ctx, books_by_good, results, official, persons, f, stuck, rate):
            width = to_basis(config.get("market.band"))
            most = ships.most_for_fuel(island, defs, config)  # 外国の船と同じ費用になる燃料の代金（1 隻 1 ターン）
            cheapest = None  # 売れ残りのうち、1 隻 1 ターンの代金が一番安い物
            for good, per_ship in config.get("trade.ship_fuel").items():
                book, result = books_by_good.get(good), results.get(good)
                if per_ship <= 0 or book is None:
                    continue
                (floor, top), _ = self._limits(island, ctx, good, book, official, persons)
                low, _ = auction.band(island.economy.prices.get(good, 1), width)
                for i, (order, _) in enumerate(book.sells):
                    if order.quantity <= (result.sold[i] if result is not None else 0):
                        continue
                    ask = max(floor, low if order.limit is None else order.limit)
                    cost = per_ship * (ask + part(ask, freight_on(rate, good)))
                    if ask <= top and cost <= most and (cheapest is None or cost < cheapest):
                        cheapest = cost
            if cheapest is None:
                return
            count("stuck_cheap", stuck)
            if states and stuck >= 0.5:  # お金で買えなかったのかを見る（どれも島の通貨。買い足しの後）
                payer = payer_of(defs, config, f)
                out["fuel"].append([
                    ctx.turn, island.id, f.id, is_seized(f), round(ships.fleet(f) / QUANTITY_SCALE, 2), round(stuck, 2),
                    funds.available(island, payer), f.economy.get("wanted", 0) * f.economy.get("wage", 0),
                    banks.debt_service(island, payer.entity, ctx.turn),
                    start_up.fuel_to_buy(island, defs, config, f) if carrying() else 0, round(cheapest), round(most),
                ])

        Market._fuel_reserves_after_clearing = fuel_left

        def carrying() -> bool:
            return arm != "main" and bool(settings["contract_carriage"]["enabled"])

        # 入の腕だけ: 燃料の代金として用意した分から、返済の分を残さずに買った燃料（SH-25）
        if arm != "main":
            late_fuel = Market._ship_fuel_after_clearing

            def counted_fuel(self, island, ctx, books_by_good, results, official, persons):
                f = shipping_of(island, config)
                before = None
                if f is not None and f.built and is_self_supporting(f) and ships.fuel_short(config, f) > 0:
                    payer = payer_of(defs, config, f)
                    have = funds.available(island, payer)
                    spare = have - f.economy.get("wanted", 0) * f.economy.get("wage", 0)
                    spare -= banks.debt_service(island, payer.entity, ctx.turn)
                    before = (payer, have, max(0, spare), ships.fuel_short(config, f))
                late_fuel(self, island, ctx, books_by_good, results, official, persons)
                if before is None:
                    return
                payer, have, spare, short = before
                spent = have - funds.available(island, payer)
                count("late_fuel", max(0.0, short - ships.fuel_short(config, f)))  # 買い足した燃料（隻 × ターン）
                if spent > spare:  # 前の決まり（返済の分を残す）では買えなかった
                    count("sh25_islands", 1)
                    count("sh25_fuel", (short - ships.fuel_short(config, f)) * (spent - spare) / spent)

            Market._ship_fuel_after_clearing = counted_fuel

        # 入の腕だけ: 船を待つ荷の取り分けと、自分の船がほかの国の空いた船より高くついた荷、船を頼めない国（SH-24）
        if arm not in ("main",):
            from hakoniwa_core.modules.trade.carriage import ContractCarriage

            reserve, complete = ContractCarriage._reserve, ContractCarriage._complete

            def counted_reserve(self, job, qty, money):
                count("reserved", weight(defs, job.c["good"], qty) / QUANTITY_SCALE if qty > 0 else 0)
                return reserve(self, job, qty, money)

            def counted_complete(self, job, *args):
                if job.own > 0:
                    r = self.round
                    load = weight(defs, job.c["good"], job.own)
                    span = trade_mod.route_cells(job.buyer, job.seller)
                    others = [s for s in self._hired(job, job.own) if s.carrier is not trade_mod.FOREIGN]
                    own = r._freight(job.arranger, job.buyer, job.seller, load)
                    if job.arranger.id != job.c["currency"]:
                        own = fxrates.to_foreign(job.arranger, job.c["currency"], own)
                    count("own_seen", load * span / QUANTITY_SCALE)
                    if others and own > others[0].freight(job.own):
                        count("own_dearer", load * span / QUANTITY_SCALE)
                before = sum(q for _, q, _ in job.loads)
                complete(self, job, *args)
                count("after_bloc", weight(defs, job.c["good"], sum(q for _, q, _ in job.loads) - before) / QUANTITY_SCALE)

            ContractCarriage._reserve, ContractCarriage._complete = counted_reserve, counted_complete
            proxy = ContractCarriage._proxy

            def why_stuck(island) -> str:
                """手配する国が船を頼めないわけ（cannot_order と同じ順）。"""
                f = shipping_of(island, config)
                if f is None:
                    return "none"
                if not f.built:
                    return "building"
                if is_stopped(f):
                    return "stopped"
                return "failed" if ship_orders.FAILED in f.economy else "no_order"

            def nobody(self, job, need) -> str:
                """数える先の国がないわけ: 船を貸す国がない・貸す国に船を頼める国がない・頼める国の船は空いて
                いる・運賃が外国の船より高い。空いている国のうち、船の 95% 以上が出ているのに 1/100 隻を超える
                空きで外れた国がある分は、別にも数える（ネオンの見直し #9959）。"""
                lenders = self._lenders(job.seller, job.buyer, job.arranger, job.c["good"])
                able = [self.round._shipping(o) for o in lenders if self._can_add(o)]
                if not lenders or not able:
                    why = "no_yard" if lenders else "no_lender"
                else:
                    why = "idle" if all(ships.idle(config, f) for f in able) else "dear"
                    if any(ships.idle(config, f) and ships.busy(f) >= 0.95 * ships.capacity(config, f) for f in able):
                        count("nobody_almost_full", need)
                count(f"nobody_{why}", need)
                return why

            def counted_proxy(self, job, missing):
                found = proxy(self, job, missing)
                r = self.round
                span = trade_mod.route_cells(job.buyer, job.seller)
                need = weight(defs, job.c["good"], missing) * 2 * span // config.get("trade.ship_speed") / capacity
                why, to = why_stuck(job.arranger), found.id if found is not None else nobody(self, job, need)
                count("call_contracts", 1)
                count(f"call_{why}", need)
                count("call_found" if found is not None else "call_nobody", need)
                if found is not None:
                    called[found.id] = r.turn
                row = calls.setdefault((job.arranger.id, why, to), [0, 0.0])
                row[0], row[1] = row[0] + 1, row[1] + need
                return found

            ContractCarriage._proxy = counted_proxy

            # 造船所はあるのにどこにも頼めず、市場で船を買う形に戻った月（FX-117 の③と、FX-110 の上限。ネオンの見直し
            # #10051）。わけは造船所ごと: late = 期日に届けられなかったばかり、input = 1 隻を造る原料の当てがない（一番足
            # りない原料の名前・手元の量・全力で造る間に買える量・要る量）、cost = 造る費用が海運業の払う上限より高い
            place = ship_orders.place

            def why_avoided(island, yard) -> list:
                if not ship_orders.priced(config) or ship_orders._can_build(island, defs, config, yard):
                    return ["cost"]
                if ship_orders.LATE in yard.economy:
                    return ["late"]
                left = QUANTITY_SCALE - ship_orders._free(config, yard)
                made = max(1, ship_orders._out(defs, config, yard))
                offered, turns = island.economy.finance.get("supply") or {}, -(-left // made)
                rows = [
                    [good, stock.total(yard.stock, good), turns * (offered.get(good) or [0])[-1], -(-qty * left // made)]
                    for good, qty in fac.recipe_of(defs, yard)["inputs"].items() if good != config.get("power.good")
                ]
                return ["input", *min(rows, key=lambda r: (r[1] + r[2]) / max(1, r[3]))]

            def counted_place(island, _defs, _config, f, turn):
                got = place(island, _defs, _config, f, turn)
                open_ = ship_orders.yards(island, defs, config) if states and got < 0 else []
                if open_:
                    out["avoided"].append([
                        turn, island.id, [why_avoided(island, y) for y in open_],
                        round(ship_orders.order_wanted(island, config, f, turn) / QUANTITY_SCALE, 2),
                        round(ships.fleet(f) / QUANTITY_SCALE, 2), round(ships.busy(f) / capacity, 2),
                    ])
                return got

            ship_orders.place = counted_place

        # 海運業への出資（÷ 物価）: 全部と、船を頼んでいない海運業への分（SH-08 では燃料の代金）
        inject = Banking._inject

        def counted_inject(island, f, payer, amount, *args, **kwargs):
            held = ledger.money(island, facility_entity(f.id))
            value = inject(island, f, payer, amount, *args, **kwargs)
            if f is not None and f.kind == config.get("trade.shipping_facility"):
                got = (ledger.money(island, facility_entity(f.id)) - held) * 100 / cpi_of(island)
                count("inject", got)
                if not (f.economy.get("ships_wanted", 0) or f.economy.get("ship_order_due", 0)):
                    count("inject_no_order", got)
            return value

        Banking._inject = staticmethod(counted_inject)
        run = game.engine.run_turn

        def keep_states(world) -> None:
            """船が足りないか、注文があるか、数えられたか、船が出払っている国の、船と注文と造船所。"""
            t = world.turn
            for island in world.islands.values():
                if not started(island):
                    continue
                f = shipping_of(island, config)
                if f is None:
                    continue
                e = f.economy
                orders = [
                    [y.id, *(round(o[k] / QUANTITY_SCALE, 2) for k in ("qty", "built")), round(o["paid"] / max(1, o["price"] * o["qty"] / QUANTITY_SCALE), 2), o["placed"], o["due"]]
                    for y in island.facilities for o in ship_orders.orders_of(y) if o["buyer"] == f.id
                ]
                short = e.get("ships_short", [])
                fleet, busy = ships.fleet(f) / QUANTITY_SCALE, ships.busy(f) / capacity
                failed = e.get("ship_order_failed", 0)
                if not (orders or failed or sum(short) or t - called.get(island.id, -CALL_TURNS - 1) <= CALL_TURNS):
                    continue
                open_ = ship_orders.yards(island, defs, config)
                out["states"].append([
                    t, island.id, f.id, f.owner, bool(f.built), is_seized(f), is_stopped(f), round(fleet, 2), round(busy, 2),
                    sum(short), len(short), round(sum(e.get(ship_orders.SHORT_LOAD, [])) / max(1, len(short)) / capacity, 2),
                    failed, called.get(island.id, 0),
                    [[y.id, y.operating_rate] for y in open_],
                    len(ship_orders.takers(island, defs, config, t)[0]) if arm != "main" else None,
                    funds.available(island, payer_of(defs, config, f)), ships.ship_value(island, defs, config), orders,
                ])

        def finish_row(world, before: dict[int, int]) -> None:
            t = world.turn
            waiting: dict[int, float] = {}  # 島 → 着いたのに沖で待つ荷（トン）
            for s in world_state(world).get("shipments", []):
                buyer, seller = world.islands.get(s["to"]), world.islands.get(s["from"])
                if s["arrive"] <= t and buyer is not None:
                    waiting[s["to"]] = waiting.get(s["to"], 0.0) + s["load"] / QUANTITY_SCALE
                    kind = "contract" if s["kind"] == "contract" else "bloc"
                    count(f"wait_{kind}", s["load"] / QUANTITY_SCALE)
                    carrier = world.islands.get(s.get("carrier", s["to"]))
                    f = shipping_of(carrier, config) if carrier is not None and not s.get("foreign") else None
                    if s["ship"] and f is not None:  # 沖で待つ荷がふさいでいる船（隻）
                        held = f.economy.get("busy", {}).get(str(s["id"]), 0) / capacity
                        count("wait_ships_own" if carrier.id == s.get("arranger", s["to"]) else "wait_ships_lent", held)
                if s["loaded"] != t or not s["ship"] or buyer is None or seller is None:
                    continue
                contract = s["kind"] == "contract"
                carrier = s.get("carrier", s["to"])
                own = carrier == s.get("arranger", s["to"])
                how = "foreign" if s.get("foreign") else "own" if own else "lent"
                moved = s["load"] / QUANTITY_SCALE * trade_mod.route_cells(buyer, seller)
                count(f"{'contract' if contract else 'bloc'}_{how}", moved)
            used = {i: here.port_used / QUANTITY_SCALE for r in rounds for i, here in r.islands.items()}
            moved: dict[int, float] = {}
            for i, island in world.islands.items():
                power = ships.island_capacity(island, config) if started(island) else 0
                if power > 0:
                    count("ports", 1)
                    count("port_full", used.get(i, 0.0) > 0.95 * power)
                    count("port_jam", waiting.get(i, 0.0) > power)
            if add:
                for (b, s, g), c in deals.live.items():
                    if not contracts.running(c, t):
                        continue
                    got = c["delivered"] - before.get(c["id"], 0)
                    seen = deals.sums.setdefault((b, s, g), {"n": 0, "want": 0, "got": 0})
                    seen["n"], seen["want"], seen["got"] = seen["n"] + 1, seen["want"] + c["qty"], seen["got"] + got
                    if c["short"] > 0:  # 届かなかったわけ（足りない分 ÷ 約束）
                        why = c.get("short_why") or "?"
                        seen[why] = seen.get(why, 0) + min(1.0, c["short"] / c["qty"])
                    count("deals", 1)
                    count("filled", min(1.0, got / c["qty"]))
                    count("want", weight(defs, g, c["qty"]) / QUANTITY_SCALE)
                    count("got", weight(defs, g, got) / QUANTITY_SCALE)
                    count("buyer_contracts", got / QUANTITY_SCALE * weights.get(g, 0))
                    for i in (b, s):
                        moved[i] = moved.get(i, 0.0) + weight(defs, g, got) / QUANTITY_SCALE
                    if c["short"] > 0:
                        why = c.get("short_why") or "?"
                        count(f"why_{why}", weight(defs, g, c["short"]) / QUANTITY_SCALE)
                        count(f"whyn_{why}", min(1.0, c["short"] / c["qty"]))
                for b, _, _ in deals.pairs:  # 契約の買い手の輸入の全部（決まった値段。契約の分も入っている）
                    buyer = world.islands[b]
                    for key, v in buyer.stats.items():
                        head, _, good = key.partition(".")
                        if head == "import" and good in weights and v and good in buyer.economy.prices:
                            count("buyer_imports", v / max(1, buyer.economy.prices[good]) * weights[good])
            deals.dock(used, moved)
            for island in world.islands.values():
                for entry in island.log:
                    kind = EVENTS.get(entry.kind)
                    if kind is None:
                        continue
                    qty = float(entry.args.get("count", 0))
                    count(f"ev_{kind}", qty)
                    by_call = kind == "placed" and t - called.get(island.id, -CALL_TURNS - 1) <= CALL_TURNS
                    if by_call:
                        count("call_orders", qty)
                    out["events"].append([t, island.id, kind, round(qty, 3), *([entry.args.get("turns"), by_call] if kind == "placed" else [])])
            count("call_islands", sum(1 for at in called.values() if at == t))
            out["stuck"] += [[t, *key, n, round(need, 3)] for key, (n, need) in calls.items()]
            calls.clear()
            if states and t % STATES_EVERY == 0:
                keep_states(world)
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                prices = start_prices.setdefault(island.id, initial_prices(defs, config, base_resources(island)))
                cpi = float(s.get("cpi", 0) or 0)
                count("islands", 1)
                count("output", gate.real_output(s, prices))
                count("population", sum(tile.population for tile in island.tiles))
                if cpi:
                    count("cpi", cpi)
                    count("cpi_n", 1)
                    count("gdp", float(s.get("gdp", 0) or 0) * 100 / cpi)
                    count("foreign_freight", float(s.get("trade.foreign_freight", 0) or 0) * 100 / cpi)
                    count("charter_paid", float(s.get("trade.charter_paid", 0) or 0) * 100 / cpi)
                    count("imports", float(s.get("trade.imports", 0) or 0) * 100 / cpi)
                    count("treasury", float(s.get("treasury", 0) or 0) * 100 / cpi)
                income = float(s.get("trade.charter_income", 0) or 0)
                if income:
                    count("lending_islands", 1)
                count("sunk", float(s.get("trade.ships_sunk", 0) or 0))
                if not started(island):
                    continue
                f = shipping_of(island, config)
                if f is None:
                    count("no_shipping", 1)
                    continue
                count("fleet", ships.fleet(f) / QUANTITY_SCALE)
                count("busy", ships.busy(f) / capacity)
                count("short_flag", bool((f.economy.get("ships_short") or [0])[-1]))
                count("wanted", f.economy.get("ships_wanted", 0) > 0)
                # 船が足りない時に、頼めているのか・頼めないのかを見る（隻）: 造船所に頼んで届いていない船、
                # このターンに載せられなかった荷に要った船、足りないのに頼めていない船、注文を受ける造船所のある島
                count("ordered", ship_orders.on_order(island, f) / QUANTITY_SCALE)
                count("short_ships", (f.economy.get(ship_orders.SHORT_LOAD) or [0])[-1] / capacity)
                count("not_ordered", ship_orders.order_wanted(island, config, f, t) / QUANTITY_SCALE)
                count("yard_islands", bool(ship_orders.yards(island, defs, config)))

        def run_turn(world):
            if not weights:  # 決まった値段: 最初のターンの前の、島々の財の値段の平均（どの腕も同じ）
                sums: dict[str, list[int]] = {}
                for island in world.islands.values():
                    if island.has_economy:
                        for good, price in island.economy.prices.items():
                            if price > 0:
                                sums.setdefault(good, []).append(price)
                weights.update({g: sum(v) / len(v) for g, v in sums.items()})
            if add and world.turn >= first and (world.turn - first) % EVERY == 0:
                out["deals"] += [  # 契約ごとの合計（あとでわけを見るため）
                    [world.turn, *key, {k: round(v, 2) for k, v in row.items()}] for key, row in deals.sums.items()
                ]
                deals.sums = {}
                if not deals.pairs:
                    deals.choose(world)
                    out["pairs"] = [
                        [b, share, [[s, trade_mod.route_cells(world.islands[b], world.islands[s])] for s in sellers]]
                        for b, sellers, share in deals.pairs
                    ]
                deals.renew(world, defs, config, weights)
            if arm == "late" and world.turn == switch:
                settings["contract_carriage"]["enabled"] = True
            before = {c["id"]: c["delivered"] for c in deals.live.values()}
            now.clear()
            report = run(world)
            finish_row(world, before)
            if states:
                yard_rows(world, defs, config, out["yards"], seen_yards)
            count("t", world.turn)
            count("seconds", report.total_seconds)
            out["rows"].append({k: round(v, 3) for k, v in now.items()})
            deals.look(world)
            if world.turn % DIGEST_EVERY == 0:
                out["digests"][str(world.turn)] = simulate.world_digest(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["deals"] += [["end", *key, {k: round(v, 2) for k, v in row.items()}] for key, row in deals.sums.items()]
    with open(f"{name}.sh2.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, "結んだ契約", deals.made)
    # 受付は 0 以外を落ちとみて出力を取らないので、出力がそろっていれば 0 で終わる
    return 0 if all(os.path.exists(x) for x in (f"{name}.json", f"{name}.sh2.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
