"""契約の荷の船（SH-01〜SH-08、trade.contract_carriage、設計書 19 の段 1）の測り。

標準の世界には二国間契約がほとんどないので、どの腕にも同じ決まりで契約を足して回す。輸送船の値段の上げ止め
FX-110 と荷の数え方 FX-106 は、回す土台で既定が入なので、どの腕でも入。腕:

- off: 切
- on: 建国から入
- late: 150 ターン目まで切、次のターンから入（公開世界のように、動いている世界の途中で入にする形）
- jit: 切のまま、trade.cost_markup だけを 0.1 → 0.101 にして揺らす（何も直していないのに出る差の大きさを見る）
- sell: on と同じで、契約の 3 つに 1 つを売り手が運ぶ形にする（記録だけ）
- zero: off と同じ（契約を足さない世界で、差分を当てない土台と指紋を比べる分の名前）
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

simulate を --gate --out つきで回し、毎ターンの数を <名前>.sh1.json に書く。

    python carriage_probe.py --arm on --scenario plan --seed 1 --turns 500 --name sh1-on-plan-s1
"""

from __future__ import annotations

import inspect
import json
import math
import os
import random
import sys

from hakoniwa_core import gate, ledger, simulate
from hakoniwa_core.economy import books, facility_entity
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
from hakoniwa_core.units import QUANTITY_SCALE, to_basis

ARMS = ("off", "on", "late", "jit", "sell", "zero", "main")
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


def main(argv: list[str]) -> int:
    arm = value_of(argv, "--arm", "")
    name = value_of(argv, "--name", "")
    add = value_of(argv, "--contracts", "yes") == "yes"
    first = int(value_of(argv, "--first", str(FIRST)))  # 手元の短い試しのときだけ変える
    switch = int(value_of(argv, "--switch", str(SWITCH)))
    start_ships = value_of(argv, "--start-ships", "")
    load = float(value_of(argv, "--contract-load", str(LOAD)))  # 契約の量を合わせる回しのときだけ変える（buyers も）
    buyers = int(value_of(argv, "--buyers", str(BUYERS)))
    if arm not in ARMS or not name:
        print("arm は", "・".join(ARMS), file=sys.stderr)
        return 1
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a in ("--arm", "--name", "--contracts", "--first", "--switch", "--start-ships", "--contract-load", "--buyers"):
            skip = True
        else:
            rest.append(a)
    scenario, seed = value_of(argv, "--scenario", "none"), int(value_of(argv, "--seed", "1"))
    out: dict = {
        "arm": arm, "scenario": scenario, "seed": seed, "contracts": add, "first": first, "switch": switch,
        "load": load, "buyers": buyers,
        "pairs": [], "rows": [], "digests": {}, "deals": [],
    }
    deals = Deals(scenario, seed, arm == "sell", load, buyers)
    now: dict = {}  # このターンの数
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
        if arm != "main":
            settings["contract_carriage"]["enabled"] = arm in ("on", "sell")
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

        def full_rate(island) -> int:
            if len(inspect.signature(ships.full_rate).parameters) == 2:  # 直す前の main（FX-110 が入る前）
                return ships.full_rate(island, config)
            return ships.full_rate(island, defs, config)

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
            if stuck <= 0:
                return
            rate = island.scratch["freight_household"]
            width = to_basis(config.get("market.band"))
            foreign = config.get("trade.foreign_carrier")
            most = full_rate(island) * ships._full_use(config) * (
                foreign.get("rate") if foreign.get("enabled") else 1
            ) - config.get("trade.ship_crew") * (island.economy.average_wage or config.get("labor.initial_wage"))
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
                    if ask <= top and per_ship * ask * (1 + rate / 10000) <= most:
                        count("stuck_cheap", stuck)
                        return

        Market._fuel_reserves_after_clearing = fuel_left

        # 入の腕だけ: 船を待つ荷の取り分けと、自分の船がほかの国の空いた船より高くついた荷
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
    with open(f"{name}.sh1.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, "結んだ契約", deals.made)
    # 受付は 0 以外を落ちとみて出力を取らないので、出力がそろっていれば 0 で終わる
    return 0 if all(os.path.exists(x) for x in (f"{name}.json", f"{name}.sh1.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
