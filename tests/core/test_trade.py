"""フェーズ3-1: 貿易と為替。

- 貿易の仕組みは移し替えの段で置かれ、標準の計画の圏に入った島の商社が売り買いし、荷が船で届く
- 為替のレートは1ターンに値幅（fx.band）より動かない。中央銀行の受け身の注文で、片側だけの注文でも
  両替ができる
- 島をまたぐお金（外貨の持ち高と非居住者の預金）と運ぶ途中の荷は、毎ターン合う（trade_check の段）
- 二国間契約と海外の商人
"""

from __future__ import annotations

import copy
from dataclasses import replace
from functools import partial

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.autoplan import plan_trade, plan_turn, queue_orders
from hakoniwa_core.economy import Payer, entity_of
from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import market
from hakoniwa_core.modules.trade import check, contract_view
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    blocs,
    contracts,
    currency_label,
    currency_labels,
    merchant,
    port_of,
    send_to_market,
    shipping_of,
    ships,
    staff,
    started,
    swap,
    to_market,
    traders,
    traders_of,
    world_state,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade.caretaker import UNATTENDED
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, to_basis

TURNS = 36


@pytest.fixture(scope="module")
def game():
    return load_game()


def run(game, world, turns, each_turn=None, extra=None):
    """標準の計画（島ごとの計画と貿易圏の計画）で turns ターン回す。extra の命令は、前のターンから
    残っている命令より先に実行する（行政力が足りずに次のターンに回らないように）。"""
    for _ in range(turns):
        for island in world.islands.values():
            first = extra(island) if extra is not None else []
            if first:
                queue_orders(island, first)
                start = min(o.seq for o in island.orders) - len(first)
                for i, order in enumerate(island.orders[-len(first) :]):
                    order.seq = start + i
            queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
        for island_id, orders in plan_trade(world, game.defs, game.config).items():
            queue_orders(world.islands[island_id], orders)
        game.engine.run_turn(world)
        if each_turn is not None:
            each_turn(world)


@pytest.fixture(scope="module")
def traded(game):
    """4島を TURNS ターン回した世界と、ターンごとのレートと海外の商人の売上の記録。"""
    world = generate_world(7, 4, game.config, game.defs)
    history: list[dict[int, dict[str, int]]] = []
    merchant_sales = []

    def keep(w):
        history.append({i: dict(fxrates.rates(w.islands[i])) for i in w.island_ids()})
        merchant_sales.append(sum(i.stats.get("trade.merchant", 0) for i in w.islands.values()))
        assert check(w) == []  # trade_check の段も毎ターン確かめている

    run(game, world, TURNS, keep)
    return world, history, merchant_sales


def test_trade_is_set_up_on_every_island(game, traded):
    world, _, _ = traded
    for island in world.islands.values():
        assert started(island)
        assert port_of(island, game.config) is not None
        shipping = shipping_of(island, game.config)
        assert shipping is not None and shipping.x < 0  # マスを持たない
        assert ships.fleet(shipping) >= game.config.get("trade.start_ships") * QUANTITY_SCALE // 2
        assert traders_of(island, game.config)


def test_blocs_form_and_goods_are_shipped(game, traded):
    world, _, _ = traded
    made = blocs.blocs(world)
    [bloc] = made  # 貿易の始まった島ぜんぶで1つ（北と南に分けると、売りと買いが別の圏に分かれた）
    assert sorted(bloc["members"]) == sorted(world.island_ids())
    assert bloc["currency"] in bloc["members"]
    assert bloc["volume"] or any(bloc["history"].values())
    cargo = world_state(world)["cargo"]
    assert sum(cargo["loaded"].values()) > 0
    assert sum(cargo["unloaded"].values()) > 0
    handled = [i.stats.get("port.handled", 0) for i in world.islands.values()]
    assert max(handled) > 0


def test_freight_rate_is_per_ton_and_cell(game, traded):
    """運賃は荷 1 トン × 区画 1 つあたり: （1 + 上乗せ）×（運航費 + 資本費 × min(1, 2u)）÷ 1 隻を
    全部使ったときに運ぶ量（FX-74）。船が余れば運航費まで下がり、半分より多く使えば船の傷みまで
    回収する全部の費用で止まる（足りないときの割増は付けない）。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    f = shipping_of(island, game.config)
    settings = game.config.get("trade")
    markup = 1 + settings["cost_markup"]
    full = settings["ship_capacity"] * settings["ship_speed"] / 2  # 1 隻 1 ターン（トン × 区画）
    run_cost = ships._ship_run_cost(island, game.config)
    wear = ships._ship_wear(island, game.config)
    rates = {}
    for use in (0, 0.5, 1, 2):
        for key in ("costs", "carried", "used", "capital_costs", "fleets"):
            f.economy.pop(key, None)
        carried = round(ships.fleet(f) * full * use)  # 1000 分の 1
        ships.close_turn(island, game.config, carried, 0)
        capital = f.economy["capital_costs"][-1] * QUANTITY_SCALE / ships.fleet(f)
        expected = (run_cost + capital * min(1, 2 * use)) / full * markup
        assert abs(f.economy["rate"] - expected) <= 1
        rates[use] = f.economy["rate"]
        assert abs(capital - wear) <= 1
    assert rates[0] < rates[0.5] == rates[1] == rates[2]
    # 半分より多く使えば全部の費用（運航費 + 傷み）
    assert abs(rates[1] - (run_cost + wear) / full * markup) <= 1


def test_scrapping_a_ship_keeps_the_rate_and_writes_off_its_capital(game, traded):
    """寿命で解体した船は、その割合だけ設備の額と償却済みの額から除き、運賃は解体の後も跳ねない
    （延べ隻数はその時の船団で数える。FX-74）。船がなくなっても 0 で割らない。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    f = shipping_of(island, game.config)
    for key in ("costs", "carried", "used", "capital_costs", "fleets"):
        f.economy.pop(key, None)
    life = game.config.get("trade.ship_life")
    turn = world.turn
    f.economy["fleet"] = [[turn - life, 1000], [turn, 1000]]  # 1 隻は寿命
    f.economy["capital"], f.economy["depreciated"] = 4000, 1000
    for _ in range(3):
        ships.close_turn(island, game.config, 0, 0)
    before = f.economy["rate"]
    assert ships.scrap(island, game.config, turn) == 1000
    assert (f.economy["capital"], f.economy["depreciated"]) == (2000, 500)
    ships.close_turn(island, game.config, 0, 0)
    assert abs(f.economy["rate"] - before) <= 1
    f.economy["fleet"] = []
    f.economy["fleets"] = [0]
    f.economy["capital_costs"] = [0]
    f.economy["carried"] = [0]
    ships.close_turn(island, game.config, 0, 0)
    assert f.economy["rate"] >= 1


def test_shipping_keeps_its_ship_shortages_apart(game, traded):
    """船が足りなかった記録（ships_short）は、市場の買えなかったわけ（economy["short"]）と別に持つ
    （海運業が輸送船や燃料を買えなかったターンに、市場の段が止まらない）。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    f = shipping_of(island, game.config)
    turns = game.config.get("trade.cost_turns")
    f.economy["ships_short"] = [1] * turns  # 輸送船を1隻買いに出る
    assert ships.ships_wanted(game.config, f, world.turn) > 0
    run(game, world, 1)
    f = shipping_of(island, game.config)
    assert isinstance(f.economy["ships_short"], list)
    assert len(f.economy["ships_short"]) <= turns


def test_fx_moves_at_most_the_band_each_turn(game, traded):
    _, history, _ = traded
    band = game.config.get("fx.band")
    moved = 0
    for before, after in zip(history, history[1:], strict=False):
        for island_id, rates in after.items():
            for key, rate in rates.items():
                old = before[island_id].get(key)
                if old is None:
                    continue
                assert abs(rate / old - 1) <= band + 1 / BASIS * 2, (island_id, key, old, rate)
                moved += rate != old
    assert moved > 0  # レートは動いている


def test_foreign_merchant_sells_at_the_start(traded):
    _, _, merchant_sales = traded
    assert sum(merchant_sales) > 0


# --- 為替の部品 ---------------------------------------------------------------------------


def test_one_sided_orders_move_by_the_unmatched_share():
    assert fxrates._step(10000, 10200, 100, 900) == 10020
    assert fxrates._step(10000, 9800, 300, 0) == 9800  # 厚みがなければ指値まで
    assert fxrates._step(10000, 10200, 0, 900) == 10000


def _pair(game, traded):
    """決済通貨を使っている島と、その通貨と、その島の商社の主体（写した世界で）。"""
    world = copy.deepcopy(traded[0])
    for bloc in blocs.blocs(world):
        for member in bloc["members"]:
            if member != bloc["currency"]:
                island = world.islands[member]
                trader = traders_of(island, game.config)[0]
                return world, island, bloc["currency"], entity_of(game.config, trader)
    raise AssertionError("決済通貨を使う島がない")


def _without_issuer(world, currency):
    """通貨を発行した島の中央銀行の受け身の注文を出さないようにする（島の中央銀行だけを確かめる）。"""
    world.islands[currency].economy.started = None


def test_central_bank_buys_when_there_are_only_sellers(game, traded):
    world, island, currency, seller = _pair(game, traded)
    _without_issuer(world, currency)
    # 商社に外貨を持たせる（発行した島の中央銀行が非居住者の預金を作る）
    fxmoney.transfer(world, currency, (currency, ledger.CB), (island.id, seller), 50_000, "trade")
    width = fxrates.band_width(game.config)
    before = fxrates.rate(island, currency)
    held = fxmoney.holding(island, seller, currency)
    cb_before = fxmoney.holding(island, ledger.CB, currency)
    money_before = ledger.money(island, seller)
    book = fxrates.Book(depth=1_000_000)
    fxrates.add_sell(book, seller, Payer(seller), 50_000, before, width)
    price, volume, _, _ = fxrates.clear(world, island, currency, book, width)
    assert volume > 0  # 買い手がいなくても、中央銀行が引き受ける
    assert fxmoney.holding(island, ledger.CB, currency) == cb_before + volume
    assert fxmoney.holding(island, seller, currency) == held - volume
    assert ledger.money(island, seller) == money_before + volume * price // BASIS
    low = before - before * width // BASIS
    assert low <= price < before  # 前のレートより安い側でだけ買う
    assert fxmoney.reconcile(world) == []


def test_rate_moves_toward_buyers_without_sellers(game, traded):
    world, island, currency, buyer = _pair(game, traded)
    _without_issuer(world, currency)
    fxmoney.holdings(island).get(ledger.CB, {}).pop(str(currency), None)  # 中央銀行は売る外貨がない
    ledger.pay(island, ledger.CB, buyer, 10**9, "trade")  # 払う自国通貨は足りている
    width = fxrates.band_width(game.config)
    before = fxrates.rate(island, currency)
    depth = 10_000
    book = fxrates.Book(depth=depth)
    fxrates.add_buy(island, book, buyer, Payer(buyer), depth, before, width)
    price, volume, _, supply = fxrates.clear(world, island, currency, book, width)
    high = before + before * width // BASIS
    assert volume == 0 and supply == 0
    # 相手のない量と市場の厚みが同じなので、値幅の上端までの半分だけ上がる
    assert price == before + (high - before) * depth // (depth + depth)


def test_central_bank_borrows_a_currency_nobody_on_the_island_holds(game, traded):
    """島の誰も持っていない通貨も、島の中央銀行が融通で借りて、前のレートより高い側で売る（3-3 の
    続き。前は発行した島の中央銀行が売り、受け取ったこの島の通貨をため込んでいた）。"""
    world, island, currency, buyer = _pair(game, traded)
    issuer = world.islands[currency]
    # 島の主体の持ち高を発行した島の中央銀行へ戻し、誰も持っていない形にする
    for entity in sorted(fxmoney.holdings(island)):
        have = fxmoney.holding(island, entity, currency)
        if have > 0:
            back = (currency, ledger.CB)
            fxmoney.transfer(world, currency, (island.id, entity), back, have, "trade")
    reserve = fxmoney.holding(issuer, ledger.CB, island.id)
    owed = swap.debt_in(island, currency)
    ledger.pay(island, ledger.CB, buyer, 10**9, "trade")
    width = fxrates.band_width(game.config)
    before = fxrates.rate(island, currency)
    book = fxrates.Book(
        depth=10_000,
        borrow_room=swap.available(world, game.config, island.id, currency),
        borrow=partial(swap.draw, world, game.config, island.id, currency),
    )
    fxrates.add_buy(island, book, buyer, Payer(buyer), 5_000, before, width)
    price, volume, _, _ = fxrates.clear(world, island, currency, book, width)
    assert volume > 0
    assert before < price <= before + before * width // BASIS  # 高い側でだけ売る
    assert fxmoney.holding(island, buyer, currency) == volume
    assert swap.debt_in(island, currency) == owed + volume  # 売った分を借りた
    assert fxmoney.holding(issuer, ledger.CB, island.id) == reserve  # 発行した国はため込まない
    fxrates.ensure(world, issuer, island.id)  # 同じ組のレートは1つ（使い始めるときも逆数）
    assert fxrates.rate(issuer, island.id) == fxrates.inverse(price)
    assert fxmoney.reconcile(world) == [] and swap.reconcile(world) == []


# --- 二国間契約 -----------------------------------------------------------------------------


def test_contract_delivers_goods_and_money(game, traded):
    """売り手が申し込み、買い手が受けると次のターンから履行される（代金は買い手の通貨。売り手の政府は
    受け取った外貨を為替の市場で売る）。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    good = "building_materials"
    # 国の工事も倉庫の資材を先に使う（使う量は世界の流れで変わり、回3 で 100 を超えた）ので、契約の
    # 12 に多めに足して入れておく
    stock.add(seller.warehouse, good, 200 * QUANTITY_SCALE, world.turn, game.defs.goods)
    price = buyer.economy.prices[good]
    proposal = {
        "partner": buyer.id,
        "side": "sell",
        "good": good,
        "quantity": 2,
        "price": price,
        "currency": buyer.id,
        "turns": 6,
    }

    def offer(island):
        return [("propose_contract", proposal)] if island is seller else []

    run(game, world, 1, extra=offer)
    (c,) = [c for c in contracts.of_island(world, seller.id) if c["proposer"] == seller.id]
    assert c["state"] == contracts.PROPOSED and c["currency"] == buyer.id
    assert any(e.kind == "contract_offer" for e in buyer.log)

    def accept(island):
        return [("accept_contract", {"contract": c["id"]})] if island is buyer else []

    run(game, world, 1, extra=accept)
    c = contracts.find(world, c["id"])
    assert c["state"] == contracts.ACTIVE
    sent = []
    run(game, world, 6, lambda w: sent.append(contracts.find(w, c["id"])["delivered"]))
    c = contracts.find(world, c["id"])
    assert c["state"] == contracts.ENDED
    assert c["delivered"] == 6 * 2 * QUANTITY_SCALE  # 物も船もお金も足りている
    assert abs(c["paid"] - c["delivered"] * price // QUANTITY_SCALE) <= 6
    shipped = [s for s in world_state(world)["shipments"] if s["kind"] == "contract"]
    assert sum(sum(q for _, q in s["batches"]) for s in shipped) <= c["delivered"]
    assert check(world) == []


def _blockade(game, world, blockader, target, ships=2):
    """blockader が target の戦争の相手になり、target の島の区画に封鎖の艦隊を置く。"""
    from hakoniwa_core.diplomacy import war
    from hakoniwa_core.military import army, forces

    war.declare(world, blockader.id, target.id, world.turn)
    spec = game.defs.army["corvette"]
    forces.state_of(blockader, game.config)["volunteers"] += spec["soldiers"] * ships
    fleet = army.new_unit(world, blockader.id, "corvette", target.wx, target.wy, ships=ships)
    fleet["status"] = army.READY
    fleet["soldiers"] = spec["soldiers"] * ships
    fleet["equipment"] = {g: q // QUANTITY_SCALE * ships for g, q in spec["equipment"].items()}
    fleet["duty"] = "blockade"


def test_a_blockade_stops_contract_and_aid_cargo_and_says_so(game, traded):
    """封鎖は契約の荷も物の援助の荷も止める（W-187）。止まったわけは船不足と分けて「封鎖」と出る。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    blockader = world.islands[3]
    good = "building_materials"
    stock.add(seller.warehouse, good, 300 * QUANTITY_SCALE, world.turn, game.defs.goods)
    payload = {
        "partner": buyer.id,
        "side": "sell",
        "good": good,
        "quantity": 2,
        "price": buyer.economy.prices[good],
        "turns": 8,
    }
    assert contracts.propose(world, seller, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, buyer, c, world.turn) is None
    contracts.aid(
        world, seller, {"partner": buyer.id, "good": good, "quantity": 2, "turns": 8}, world.turn
    )
    aid = contracts.contracts(world)[-1]
    assert aid["aid"]
    run(game, world, 2)
    assert c["delivered"] > 0 and aid["delivered"] > 0  # 封鎖の前は届く
    before = (c["delivered"], aid["delivered"])
    _blockade(game, world, blockader, buyer)
    run(game, world, 3)
    assert (c["delivered"], aid["delivered"]) == before
    for one in (c, aid):
        assert one["short"] > 0 and one["short_why"] == "blockade"
        view = contract_view(one, buyer.id, world.turn)
        assert view["short_why"] == "blockade"
    reasons = {e.args["reason"] for e in seller.log if e.kind == "contract_short"}
    assert reasons == {"contract_short_blockade"}
    text = format_log(
        game.defs, "contract_short", next(e for e in seller.log if e.kind == "contract_short").args
    )
    assert "封鎖" in text
    # 封鎖が解ければ、また届く
    army_units = world.ext["military"]["units"]
    army_units[:] = [u for u in army_units if u.get("duty") != "blockade"]
    run(game, world, 3)
    assert c["delivered"] > before[0]
    assert check(world) == []


def test_contract_in_a_currency_nobody_holds_is_paid_through_its_issuer(game, traded):
    """買い手の島で誰も持っていない通貨の契約も、政府が発行した島の中央銀行から買って払う（発行した島の
    中央銀行が買い手の通貨を受け取るか、買い手の島の中央銀行に融通で貸して、そこから買う。フェーズ3-3）。
    市場の厚みより多くは買えず足りないときは、お金ではなく外貨を買えなかったことを不足のわけに書く。"""
    world = copy.deepcopy(traded[0])
    # 買い手は自分の通貨の圏にだけ入っている島（ほかの通貨を誰も持っていない）
    buyer = next(
        world.islands[i] for i in world.island_ids() if blocs.currencies_of(world, i) == set()
    )
    seller = next(world.islands[i] for i in world.island_ids() if i != buyer.id)
    good = "building_materials"
    stock.add(seller.warehouse, good, 50 * QUANTITY_SCALE, world.turn, game.defs.goods)
    payload = {
        "partner": buyer.id,
        "side": "sell",
        "good": good,
        "quantity": 2,
        "price": seller.economy.prices[good],
        "turns": 3,
    }
    assert contracts.propose(world, seller, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, buyer, c, world.turn) is None
    lent_before = swap.lent(seller).get(str(seller.id), {}).get(str(buyer.id), 0)
    run(game, world, 2)
    assert c["delivered"] >= c["qty"]  # 止まらずに届く
    lent_after = swap.lent(seller).get(str(seller.id), {}).get(str(buyer.id), 0)
    # 発行した島の中央銀行の外貨準備か、買い手の島の中央銀行に貸した自国の通貨
    assert fxmoney.holding(seller, ledger.CB, buyer.id) > 0 or lent_after > lent_before
    for island in (seller, buyer):
        reasons = {e.args["reason"] for e in island.log if e.kind == "contract_short"}
        assert reasons <= {"contract_short_fx"}
    assert check(world) == []


def test_contract_cannot_be_accepted_by_the_proposer(game, traded):
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]
    payload = {
        "partner": b.id,
        "side": "buy",
        "good": "coal",
        "quantity": 1,
        "price": 10,
        "turns": 3,
    }
    assert contracts.propose(world, a, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert c["seller"] == b.id and c["buyer"] == a.id
    assert contracts.accept(world, a, c, world.turn) == "reason_contract_party"
    assert contracts.accept(world, b, c, world.turn) is None
    assert contracts.accept(world, b, c, world.turn) == "reason_contract_state"
    wait = game.config.get("trade.contract_cancel_turns")
    assert contracts.cancel(world, a, c, world.turn, wait) is None
    assert c["end"] == world.turn + 1 + wait


def _indefinite(world, a, b, good="coal"):
    payload = {
        "partner": b.id,
        "side": "buy",
        "good": good,
        "quantity": 1,
        "price": 10,
        "indefinite": True,
    }
    assert contracts.propose(world, a, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert c["indefinite"] and c["turns"] is None
    assert contracts.accept(world, b, c, world.turn) is None
    return c


def test_an_indefinite_contract_runs_until_a_cancel_order(game, traded):
    """無期限の契約（FX-68）は満期がなく、やめる命令から trade.contract_cancel_turns ターン後に
    終わる。終わりの決まっていない間の end は None（大きな数で代えない）。"""
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]
    c = _indefinite(world, a, b)
    start = world.turn + 1
    assert c["state"] == contracts.ACTIVE and c["start"] == start and c["end"] is None
    far = start + 10_000
    contracts.close(world, far)
    assert c["state"] == contracts.ACTIVE
    assert c in contracts.active(world, far)
    view = contract_view(c, a.id, far)
    assert view["active"] and view["indefinite"] and view["end"] is None
    wait = game.config.get("trade.contract_cancel_turns")
    assert contracts.cancel(world, b, c, far, wait) is None
    assert c["end"] == far + 1 + wait and c["cancelled_by"] == b.id
    contracts.close(world, far + wait)
    assert c["state"] == contracts.ENDED
    assert c not in contracts.active(world, far + wait + 1)


def test_an_indefinite_contract_ends_when_a_party_leaves_the_world(game, traded):
    """当事者の島が世界から消えたら、無期限の契約も終わる（記録はしばらく残る）。"""
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]
    c = _indefinite(world, a, b)
    del world.islands[b.id]
    contracts.close(world, world.turn + 1)
    assert c["state"] == contracts.ENDED and c["end"] == world.turn + 2
    assert any(e.kind == "contract_ended" for e in a.log)


def test_a_contract_order_takes_turns_or_indefinite_but_not_both(game, traded):
    from hakoniwa_core.orders import check_order

    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    base = {"partner": 2, "side": "buy", "good": "coal", "quantity": 1, "price": 10}

    def ok(payload):
        return check_order(game.defs, game.registry, island, "propose_contract", payload).ok

    assert ok({**base, "turns": 3})
    assert ok({**base, "indefinite": True})
    assert not ok(base)
    assert not ok({**base, "turns": 3, "indefinite": True})
    assert not ok({**base, "indefinite": False})


def test_buyer_switches_delivery_alone_and_in_transit_cargo_follows(game, traded):
    """受け取り方の切り替え（FX-69）: 買い手だけが承諾なしに替えられ、海の上の荷の行き先も
    書き換わる。売り手は替えられない。"""
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]  # a が買い手、b が売り手
    c = _indefinite(world, a, b)
    assert contracts.delivery_of(c) == contracts.MARKET
    sailing = {
        "id": 999,
        "kind": "contract",
        "ref": c["id"],
        "from": b.id,
        "to": a.id,
        "delivery": contracts.MARKET,
    }
    world_state(world)["shipments"].append(sailing)
    assert contracts.set_delivery(world, b, c, contracts.WAREHOUSE) == "reason_contract_delivery"
    assert contracts.set_delivery(world, a, c, contracts.WAREHOUSE) is None
    assert c["delivery"] == contracts.WAREHOUSE and sailing["delivery"] == contracts.WAREHOUSE
    assert any(e.kind == "contract_delivery_changed" for e in b.log)
    text = format_log(
        game.defs,
        "contract_delivery_changed",
        next(e for e in a.log if e.kind == "contract_delivery_changed").args,
    )
    assert "国の倉庫に置く" in text


def test_contract_change_applies_only_after_acceptance(game, traded):
    """条件の変更（FX-70）: 申し込みだけでは前の条件のまま。相手が受けると、受けたターンの
    履行の後に新しい条件になる（期間は次のターンから数え直す）。"""
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]
    c = _indefinite(world, a, b)
    turn = world.turn
    payload = {"quantity": 3, "price": 25, "turns": 5}
    assert contracts.propose_change(world, a, c, payload, turn) is None
    (ch,) = contracts.changes_of(world, c["id"])
    assert ch["qty"] == 3 * QUANTITY_SCALE and ch["price"] == 25 and ch["turns"] == 5
    contracts.close(world, turn)  # 受けていない申し込みは効かない
    assert c["qty"] == QUANTITY_SCALE and c["price"] == 10 and c["end"] is None
    assert contracts.accept_change(world, a, ch, turn) == "reason_contract_party"
    assert contracts.accept_change(world, b, ch, turn) is None
    assert c["qty"] == QUANTITY_SCALE  # 受けたターンの履行は前の条件のまま
    contracts.close(world, turn)
    assert c["qty"] == 3 * QUANTITY_SCALE and c["price"] == 25
    assert c["end"] == turn + 1 + 5 and not c["indefinite"]
    assert contracts.changes_of(world, c["id"]) == []
    assert any(e.kind == "contract_changed" for e in a.log)


def test_contract_change_expires_and_cancel_blocks_changes(game, traded):
    """受けられない申し込みは 12 ターンで消える。やめる命令を出した契約は変えられない。"""
    world = copy.deepcopy(traded[0])
    a, b = world.islands[1], world.islands[2]
    c = _indefinite(world, a, b)
    turn = world.turn
    assert contracts.propose_change(world, a, c, {"price": 1}, turn) is None
    contracts.close(world, turn + 12)
    assert contracts.changes_of(world, c["id"]) == []
    wait = game.config.get("trade.contract_cancel_turns")
    assert contracts.cancel(world, b, c, turn, wait) is None
    assert contracts.propose_change(world, a, c, {"price": 1}, turn) == "reason_contract_change"
    # 取り下げ（何も書かない申し込み）は、申し込んだ本人の分だけ消える
    c2 = _indefinite(world, a, b, good="steel")
    assert contracts.propose_change(world, a, c2, {"price": 1}, turn) is None
    assert contracts.propose_change(world, a, c2, {}, turn) is None
    assert contracts.changes_of(world, c2["id"]) == []


def test_answering_contracts_uses_no_admin_power(game):
    """相手の出した条件に答えるだけの命令（契約を受ける・条件の変更を受ける・断る・やめる・札を
    入れる）は行政力を使わず、条件を作る命令（申し込む・変更を申し込む・入札を出す）は 1（FX-99。
    2026-12-19、公開世界の掲示板 t/25 #137・#140、本人のカード「受ける側だけ 0」。断る・札は
    W-322）。"""
    cost = {kind: spec["admin_cost"] for kind, spec in game.defs.orders.items()}
    answers = ("accept_contract", "accept_contract_change", "cancel_contract", "bid_tender")
    assert all(cost[kind] == 0 for kind in answers)
    proposals = ("propose_contract", "propose_contract_change", "open_tender")
    assert all(cost[kind] == 1 for kind in proposals)


def test_contract_change_orders_run_through_the_trade_stage(game, traded):
    """命令 set_contract_delivery と propose/accept_contract_change が、貿易の段の申し送りで
    そのまま効く（命令・画面・MCP で同じ命令）。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    good = "building_materials"
    stock.add(seller.warehouse, good, 200 * QUANTITY_SCALE, world.turn, game.defs.goods)
    proposal = {
        "partner": buyer.id,
        "side": "sell",
        "good": good,
        "quantity": 2,
        "price": buyer.economy.prices[good],
        "turns": 12,
    }

    def offer(island):
        return [("propose_contract", proposal)] if island is seller else []

    run(game, world, 1, extra=offer)
    (c,) = contracts.of_island(world, seller.id)

    def accept(island):
        return [("accept_contract", {"contract": c["id"]})] if island is buyer else []

    run(game, world, 1, extra=accept)
    c = contracts.find(world, c["id"])
    assert c["state"] == contracts.ACTIVE and contracts.delivery_of(c) == contracts.MARKET

    def switch(island):
        if island is buyer:
            return [("set_contract_delivery", {"contract": c["id"], "delivery": "warehouse"})]
        return []

    run(game, world, 1, extra=switch)
    assert contracts.delivery_of(c) == contracts.WAREHOUSE  # 処分は単独で即時

    def propose(island):
        if island is buyer:
            return [("propose_contract_change", {"contract": c["id"], "quantity": 5})]
        return []

    run(game, world, 1, extra=propose)
    (ch,) = contracts.changes_of(world, c["id"])
    assert c["qty"] == 2 * QUANTITY_SCALE  # 量は相手の了承まで前のまま

    def accept_change(island):
        return [("accept_contract_change", {"change": ch["id"]})] if island is seller else []

    shipped = c["delivered"]
    run(game, world, 1, extra=accept_change)
    # 受けたターンの履行は前の条件（2 のまま届き）、ターンの終わりに新しい条件になる
    assert c["delivered"] - shipped == 2 * QUANTITY_SCALE
    assert c["qty"] == 5 * QUANTITY_SCALE
    shipped = c["delivered"]
    run(game, world, 1)
    assert c["delivered"] - shipped == 5 * QUANTITY_SCALE  # 次のターンから新しい量で届く
    assert check(world) == []


# --- 貿易圏 ---------------------------------------------------------------------------------


def test_closed_bloc_needs_approval_and_leaving_moves_the_currency(game, traded):
    world = copy.deepcopy(traded[0])
    world_state(world)["blocs"] = []
    a, b, c = (world.islands[i] for i in (1, 2, 3))
    blocs.create(world, a, "試験の圏", False, world.turn)
    (bloc,) = blocs.blocs(world)
    assert blocs.join(world, b, bloc) is None
    assert b.id in bloc["applicants"] and b.id not in bloc["members"]
    assert blocs.approve(world, bloc, c.id) == "reason_bloc_no_application"
    assert blocs.approve(world, bloc, b.id) is None
    assert bloc["members"] == [a.id, b.id]
    assert fxrates.has_rate(b, a.id)
    # 代表で決済通貨の島が抜けると、残った島が代表になり、その通貨に変わる
    bloc["prices"]["coal"] = 1000
    assert blocs.leave(a, bloc) is None
    blocs.settle_leaves(world)
    (bloc,) = blocs.blocs(world)
    assert bloc["members"] == [b.id] and bloc["rep"] == b.id and bloc["currency"] == b.id
    assert bloc["prices"]["coal"] == max(1, 1000 * fxrates.rate(b, a.id) // BASIS)


def test_take_over_needs_an_inactive_representative(game, traded, monkeypatch):
    # 持ち主のいない国の引き継ぎ（FX-13）の切り替えは切にして見る（既定が替わっても落ちないように）
    monkeypatch.setitem(game.config.raw["trade"], "bloc_take_over_unowned", False)
    world = copy.deepcopy(traded[0])
    world_state(world)["blocs"] = []
    a, b = world.islands[1], world.islands[2]
    blocs.create(world, a, "試験の圏", True, world.turn)
    (bloc,) = blocs.blocs(world)
    blocs.join(world, b, bloc)
    assert blocs.take_over(world, b, bloc, game.config) == "reason_bloc_rep_active"
    a.ext["inactive"] = True
    assert blocs.take_over(world, b, bloc, game.config) is None
    assert bloc["rep"] == b.id


def test_an_unowned_representative_can_be_taken_over_only_with_the_switch(
    game, traded, monkeypatch
):
    """持ち主のいない国（FX-100 の印 unattended）が代表の圏は、切り替え trade.bloc_take_over_unowned
    が入のときだけ引き継げる（FX-13。公開世界の掲示板 t/25 #161・#162）。切なら今までどおり。"""
    world = copy.deepcopy(traded[0])
    world_state(world)["blocs"] = []
    a, b, c = (world.islands[i] for i in (1, 2, 3))
    blocs.create(world, a, "試験の圏", True, world.turn)
    (bloc,) = blocs.blocs(world)
    for island in (b, c):
        assert blocs.join(world, island, bloc) is None
    a.ext[UNATTENDED] = True
    monkeypatch.setitem(game.config.raw["trade"], "bloc_take_over_unowned", False)
    assert blocs.take_over(world, b, bloc, game.config) == "reason_bloc_rep_active"
    assert bloc["rep"] == a.id
    monkeypatch.setitem(game.config.raw["trade"], "bloc_take_over_unowned", True)
    for island in (a, b, c):
        island.log.clear()
    assert blocs.take_over(world, b, bloc, game.config) is None
    assert bloc["rep"] == b.id
    assert [e.kind for e in b.log] == ["bloc_rep_received"]
    for island in (a, c):
        assert [e.kind for e in island.log] == ["bloc_rep_changed"]
    # 同じターンに後から出した国は、代表がもう遊んでいる国になったので断られる（島の番号の順）
    assert blocs.take_over(world, c, bloc, game.config) == "reason_bloc_rep_active_unowned"
    assert bloc["rep"] == b.id
    # 決済通貨は自動では替わらない（引き継いだ国が替える）
    assert bloc["currency"] == a.id
    # 加盟していない国は引き継げない
    d = world.islands[4]
    assert blocs.take_over(world, d, bloc, game.config) == "reason_bloc_not_member"


def test_taking_over_and_changing_the_currency_run_in_the_same_turn(game, traded, monkeypatch):
    """持ち主のいない国の代表を引き継ぐ命令の後に、決済通貨を替える命令を並べれば、行政力が足りれば
    同じターンに替わる（貿易の段で、申し送りを命令の順に決める。FX-13）。"""
    world = copy.deepcopy(traded[0])
    world_state(world)["blocs"] = []
    a, b = world.islands[1], world.islands[2]
    blocs.create(world, a, "試験の圏", True, world.turn)
    (bloc,) = blocs.blocs(world)
    assert blocs.join(world, b, bloc) is None
    a.ext[UNATTENDED] = True
    monkeypatch.setitem(game.config.raw["trade"], "bloc_take_over_unowned", True)
    monkeypatch.setitem(game.config.raw["orders"], "base_admin_power", 5)
    for island in world.islands.values():
        island.orders.clear()
    queue_orders(
        b,
        [
            ("take_over_bloc", {"bloc": bloc["id"]}),
            ("bloc_settings", {"bloc": bloc["id"], "currency": b.id}),
        ],
    )
    game.engine.run_turn(world)
    (bloc,) = blocs.blocs(world)
    assert bloc["rep"] == b.id and bloc["currency"] == b.id
    kinds = [e.kind for e in b.log]
    assert "bloc_rep_received" in kinds and "bloc_currency_changed" in kinds
    assert "trade_request_failed" not in kinds


def test_can_take_over_follows_the_marks_and_the_switch(game, monkeypatch):
    """画面とターンの中で同じ決まり（FX-13）: 休止中はいつでも、持ち主のいない国は切り替えが入の
    ときだけ。"""
    config = game.config
    monkeypatch.setitem(config.raw["trade"], "bloc_take_over_unowned", False)
    assert blocs.can_take_over(True, False, config) is True
    assert blocs.can_take_over(True, True, config) is True  # 休止中で持ち主もいない
    assert blocs.can_take_over(False, True, config) is False
    assert blocs.can_take_over(False, False, config) is False
    monkeypatch.setitem(config.raw["trade"], "bloc_take_over_unowned", True)
    assert blocs.can_take_over(False, True, config) is True
    assert blocs.can_take_over(True, True, config) is True
    assert blocs.can_take_over(False, False, config) is False


# --- 海外の商人 -----------------------------------------------------------------------------


def test_foreign_merchant_comes_for_a_limited_time(game, traded):
    island = copy.deepcopy(traded[0].islands[1])
    config = game.config
    since = 10
    island.ext["trade"]["merchant_from"] = since
    turns = config.get("foreign_merchant.turns")
    assert merchant.offers(island, game.defs, config, since)
    island.economy.cpi_history = [100.0]
    assert merchant.multiplier(island, config, since) == config.get("foreign_merchant.multiplier")
    assert merchant.offers(island, game.defs, config, since + turns) == []
    assert merchant.offers(island, game.defs, config, since - 1) == []


def test_foreign_merchant_tapers_to_zero_and_follows_island_prices(game, traded):
    """海外の商人は taper_from ターンまでは同じ量、その後は売る量と買う量を直線に減らし、来なく
    なるターンで 0 になる（2026-11-01 本人「0まで減らして去る」）。値段は島の物価に合わせて上がり、
    最後の値上げはない。"""
    island = copy.deepcopy(traded[0].islands[1])
    defs, config = game.defs, game.config
    since = 10
    island.ext["trade"]["merchant_from"] = since
    island.ext["trade"].pop(merchant.BLOCKADE, None)
    turns = config.get("foreign_merchant.turns")
    start = config.get("foreign_merchant.taper_from")
    island.economy.cpi_history = [100.0]

    def sold(turn):
        return {g: q for g, q, _ in merchant.offers(island, defs, config, turn)}

    full = sold(since)
    assert sold(since + start) == full
    assert merchant.taper(island, config, since + start) == 1.0
    middle = since + (start + turns) // 2
    assert merchant.taper(island, config, middle) == pytest.approx(0.5)
    good = next(iter(full))
    assert sold(middle)[good] == pytest.approx(full[good] / 2, rel=0.01)
    assert {g: q for g, q, _ in merchant.bids(island, defs, config, middle)}[good] == pytest.approx(
        full[good] / 2, rel=0.01
    )
    assert merchant.taper(island, config, since + turns - 1) > 0
    assert sold(since + turns) == {}

    def price():
        return {g: p for g, _, p in merchant.offers(island, defs, config, since)}[good]

    before = price()
    island.economy.cpi_history = [100.0, 200.0]  # 島の物価が倍になる
    assert price() == pytest.approx(2 * before, rel=0.01)


# --- 試し遊び（ターン150）の直し -----------------------------------------------------------


def test_trade_facilities_hiring_for_their_cargo_are_not_short_of_workers(game, traded):
    """港と商社は扱う量に合わせて少なく雇うので、雇いたい人数がそろっていれば「労働者不足」ではなく
    「扱う荷に合わせて操業」と出す。

    港はその月に扱った量を、雇った後（貿易の段）に足すので、雇ったときに見た前の月までの量で
    比べる（値幅をなくした後の流れで、最後の月に荷が増えて1人足りなく見えた）。"""
    for island in traded[0].islands.values():
        port = port_of(island, game.config)
        assert port is not None
        for f in [port, *traders_of(island, game.config)]:
            seen = f
            if f is port:
                handled = f.economy["handled"][:-1]
                if len(handled) + 1 >= game.config.get("trade.cost_turns"):
                    # 残す月の数がいっぱいなら、雇ったときに見ていた一番古い月はもう消えているので、
                    # その月を 0 にして比べる（雇いたい人数の下限。貿易の直しで荷が増え続け、消えた
                    # 月を数えないと1人多く見えた）
                    handled = [0, *handled]
                seen = replace(f, economy={**f.economy, "handled": handled})
            else:  # 商社も同じ: 雇ったときに見た前の月までの量で比べる
                state = traders.state_of(f)
                if len(state["volume"]) >= game.config.get("trade.entry_turns"):
                    # 残す月の数がいっぱいなら、雇ったときに見ていた一番古い月はもう消えているので、
                    # 雇いたい人数は比べ直せない（操業の知らせだけ見る。W-186 回4 で量が変わり、
                    # 消えた月の量で雇いたい人数が変わる島が出た）。賃金が払えずに減らした
                    # （wages）のは人手の足りなさではないのでよい。島に失業者がいなくて本当に
                    # 雇いたい人数に届かなかった（雇えた人が雇いたい人数より少ない）ときの「労働者
                    # 不足」も正しい知らせ（解雇の決まりで工場が人を抱えると、島の働き手が減る）
                    if f.status == "workers":
                        assert f.workers < f.economy["wanted"]
                    else:
                        assert f.status in ("", "cargo", "wages")
                    continue
                seen = replace(
                    f, economy={**f.economy, "trade": {**state, "volume": state["volume"][:-1]}}
                )
            # 雇うときに雇いたい人数に届かなかった（島の通勤圏に失業者がいなかった）ときの「労働者
            # 不足」は正しい知らせ（解雇の決まりで工場が人を抱えると、島の働き手が減る。輸入の荷の
            # 持つ量 FX-66 で港の荷が増え、港でも起きる）
            if f.status == "workers":
                assert f.workers < f.economy["wanted"]
                continue
            assert f.workers >= staff.wanted(game.config, game.defs, seen)
            assert f.status in ("", "cargo")
    assert format_log(game.defs, "status_cargo", {}) == "扱う荷に合わせて操業"


def test_new_port_and_trading_company_start_rather_than_restart(game):
    """建国で置いた港と商社が初めて動いたときは「稼働を開始しました」（前は「再開しました」）。"""
    world = generate_world(7, 4, game.config, game.defs)
    first: dict[tuple[int, str], str] = {}

    def keep(w):
        for island in w.islands.values():
            for e in island.log:
                if e.kind in ("facility_started", "facility_restarted"):
                    first.setdefault((island.id, e.args["facility"]), e.kind)

    run(game, world, 3, keep)
    for island in world.islands.values():
        for f in (port_of(island, game.config), traders_of(island, game.config)[0]):
            assert first.get((island.id, f.kind)) == "facility_started"


def test_off_map_facility_logs_say_on_the_island(game, traded):
    shipping = shipping_of(traded[0].islands[1], game.config)
    args = {"facility": shipping.kind, "x": shipping.x, "y": shipping.y}
    text = format_log(game.defs, "state_facility_losses", args)
    assert text.startswith("島の国営の") and "(-" not in text
    on_map = format_log(game.defs, "state_facility_losses", {**args, "x": 3, "y": 4})
    assert on_map.startswith("(3, 4) の")


def test_currencies_with_the_same_name_carry_the_country():
    names = {1: ("共和国", "クレジット"), 2: ("連合", "クレジット"), 3: ("公国", "ドル")}
    labels = currency_labels(names)
    assert labels == {1: "共和国のクレジット", 2: "連合のクレジット", 3: "ドル"}


def test_bloc_changes_are_told_to_every_member(game, traded):
    world = copy.deepcopy(traded[0])
    world_state(world)["blocs"] = []
    a, b, c = (world.islands[i] for i in (1, 2, 3))
    blocs.create(world, a, "試験の圏", True, world.turn)
    (bloc,) = blocs.blocs(world)
    for island in (b, c):
        assert blocs.join(world, island, bloc) is None
    for island in (a, b, c):
        island.log.clear()
    assert blocs.settings(world, bloc, False, b.id) is None
    assert blocs.transfer(world, bloc, c.id) is None
    for island in (a, b, c):
        kinds = [e.kind for e in island.log]
        assert "bloc_currency_changed" in kinds and "bloc_closed" in kinds
        assert ("bloc_rep_received" if island is c else "bloc_rep_changed") in kinds
    (log,) = [e for e in a.log if e.kind == "bloc_currency_changed"]
    assert log.args["currency"] == currency_label(world, b.id)


def _sold_by_government(island, good):
    """このターンに国の倉庫が島の市場で売った量。"""
    return sum(t.quantity for t in island.trades if t.good == good and t.seller == ledger.GOV)


def _context(game, world):
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=world.turn + 1,
        seed=world.seed,
        stage="market",
        before=None,
    )


def test_goods_nobody_buys_fall_toward_the_export_price(game, traded, monkeypatch):
    """島に買い手がなく売りだけの財は、圏で輸出が引き合う値段（売りの指値以上）まで値幅ずつ下がる。
    輸出が引き合わないときは、前のとおり動かない。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    good, price, ask = "coal", 10_000, 7_000
    width = to_basis(game.config.get("market.band"))
    seller = market.Party(market.STORE, ledger.GOV, Payer(ledger.GOV))

    def record(export_limit):
        island.economy.prices[good] = price
        island.scratch.pop("wanted", None)
        book = market.Book(sells=[(Order(1000, ask), seller)])
        result = auction.clear([], [o for o, _ in book.sells], price, width)
        found = traders.Prospect(good, export_bloc=1, export_currency=1, export_limit=export_limit)
        monkeypatch.setattr(traders, "prospects", lambda *args: {good: found})
        market.Market._record(island, _context(game, world), {good: book}, {good: result}, {})
        return island.economy.prices[good]

    assert record(8_000) == auction.band(price, width)[0]
    assert record(6_000) == price  # 売りの指値より安くしか輸出できない
    assert record(12_000) == price  # 今の値段のままで輸出が引き合う


def test_perishables_arriving_in_the_warehouse_go_to_the_market(game, traded):
    """国の倉庫に船で届いた腐る物は、売り切れるまで毎ターン島の市場に売りに出す。前からある倉庫の
    在庫には手を付けない。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[2]
    good = "food"
    stock.add(island.warehouse, good, 3 * QUANTITY_SCALE, world.turn, game.defs.goods)  # 備蓄
    stock.add(island.warehouse, good, 2 * QUANTITY_SCALE, world.turn, game.defs.goods)
    send_to_market(island, good, 2 * QUANTITY_SCALE)
    sold = []
    run(game, world, 3, lambda w: sold.append(_sold_by_government(w.islands[2], good)))
    assert 0 < sum(sold) <= 2 * QUANTITY_SCALE
    assert to_market(island).get(good, 0) == 2 * QUANTITY_SCALE - sum(sold)
    assert stock.total(island.warehouse, good) >= 3 * QUANTITY_SCALE  # 備蓄は売らない


def test_food_bought_by_contract_reaches_the_market(game, traded):
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    good = "food"
    stock.add(seller.warehouse, good, 20 * QUANTITY_SCALE, world.turn, game.defs.goods)
    payload = {
        "partner": buyer.id,
        "side": "sell",
        "good": good,
        "quantity": 1,
        "price": buyer.economy.prices[good],
        "currency": buyer.id,
        "turns": 3,
    }
    assert contracts.propose(world, seller, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, buyer, c, world.turn) is None
    sold, told = [], []

    def keep(w):
        sold.append(_sold_by_government(w.islands[2], good))
        told.extend(e for e in w.islands[2].log if e.kind == "cargo_to_market")

    run(game, world, 8, keep)
    assert c["delivered"] == 3 * QUANTITY_SCALE
    assert told and told[0].args["good"] == good
    assert sum(sold) > 0  # 国の倉庫から島の市場に出て、住民が買った


def test_bloc_buyer_in_the_settlement_currency_pays_only_what_it_has(game, traded, monkeypatch):
    """決済通貨の島の商社は運賃と使用料も同じお金から払う。注文の見込みより払えるお金が少なくても、
    払える分だけ約定し、ターンは止まらない（前は資金不足の例外でターンが止まることがあった）。"""
    from hakoniwa_core.modules import trade as trade_stage

    world = copy.deepcopy(traded[0])
    original = trade_stage._Round._import_order
    inflated = []

    def import_order(self, island, f, entity, item, good, bloc, left, money_left):
        order = original(self, island, f, entity, item, good, bloc, left, money_left)
        if order is None or island.id != bloc["currency"]:
            return order
        inflated.append(good)
        return Order(order.quantity * 50, order.limit)  # 払えるお金を超える注文

    monkeypatch.setattr(trade_stage._Round, "_import_order", import_order)
    run(game, world, 6)
    assert inflated
    assert check(world) == []


# --- W-140: 建国の瞬間に置く・商社が戻る道 ----------------------------------------------------


def _market_island(game, seed=7):
    from hakoniwa_core.state.generate import generate_world

    world = generate_world(seed, 1, game.config, game.defs)
    island = world.islands[1]
    assert island.regime["economy"] == "market"
    return world, island


def test_open_for_business_places_port_and_trader_at_founding(game):
    """プレイヤーの建国は、次の更新を待たずに港・海運業・商社を置く。更新の段は重ねて置かない。"""
    from hakoniwa_core.founding import open_for_business

    world, island = _market_island(game)
    assert not started(island) and port_of(island, game.config) is None
    open_for_business(island, game.defs, game.config, world.turn)
    assert started(island)
    assert port_of(island, game.config) is not None
    assert shipping_of(island, game.config) is not None
    assert len(traders_of(island, game.config)) == 1
    before = sorted((f.kind, f.x, f.y) for f in island.facilities)
    game.engine.run_turn(world)
    after = sorted((f.kind, f.x, f.y) for f in island.facilities)
    assert [f for f in after if f[0] in ("port", "trading")] == [
        f for f in before if f[0] in ("port", "trading")
    ]


def test_refound_moves_the_turns_of_the_trade_setup(game):
    import random

    from hakoniwa_core.founding import found_island, open_for_business, refound
    from hakoniwa_core.state.generate import random_plan
    from hakoniwa_core.state.serialize import island_to_dict

    land = {(x, y) for x in range(8, 24) for y in range(8, 24)}
    plan = random_plan(random.Random(5), "T", game.config, game.defs, land, {"economy": "market"})
    early = found_island(game.defs, game.config, plan, 1, 0, 0, turn=3)
    open_for_business(early, game.defs, game.config, 3)
    late = found_island(game.defs, game.config, plan, 1, 0, 0, turn=9)
    open_for_business(late, game.defs, game.config, 9)
    assert island_to_dict(late) != island_to_dict(early)
    refound(late, 3, game.defs)
    assert island_to_dict(late) == island_to_dict(early)


def _foreclose_all_traders(island, config, turn):
    for f in traders_of(island, config):
        f.economy["foreclosed"] = {"since": turn}


def test_a_foreclosed_trader_does_not_keep_the_island_without_a_trader(game):
    """倒産して差し押さえ中の商社が残っていても、entry_turns ターンたつと民間が新しい商社を開く。"""
    from hakoniwa_core.trade import setup

    world, island = _market_island(game)
    game.engine.run_turn(world)
    assert traders_of(island, game.config)
    old = traders_of(island, game.config)[0]
    _foreclose_all_traders(island, game.config, world.turn)
    assert traders_of(island, game.config) == []
    wait = game.config.get("trade.entry_turns")
    first = world.turn + 1  # 動いている商社がいないと気づいたターンから数える
    for turn in range(first, first + wait):
        assert setup.entry(island, game.defs, game.config, False, turn) is None
    opened = setup.entry(island, game.defs, game.config, False, first + wait)
    assert opened is not None and opened is not old
    assert traders_of(island, game.config) == [opened]


def test_the_state_opens_a_trading_company_when_private_owners_cannot(game, monkeypatch):
    """民間に開業の資金がないまま、さらに entry_turns ターンたつと、国が国営の商社を開く。"""
    from hakoniwa_core.trade import setup

    world, island = _market_island(game)
    game.engine.run_turn(world)
    _foreclose_all_traders(island, game.config, world.turn)
    monkeypatch.setattr(setup, "owners_can_fund", lambda island, defs, config: False)
    wait = game.config.get("trade.entry_turns")
    first = world.turn + 1
    for turn in range(first, first + 2 * wait):
        assert setup.entry(island, game.defs, game.config, False, turn) is None
    opened = setup.entry(island, game.defs, game.config, False, first + 2 * wait)
    assert opened is not None and opened.owner == "state"
    assert any(e.kind == "trader_opened_state" for e in island.log)


def _busy_trader(game, monkeypatch):
    """扱える重さいっぱいの商社が 1 社あり、資産を持つ層が出資でき、空いたオフィス街のない島。"""
    from hakoniwa_core.trade import setup, traders

    world, island = _market_island(game)
    game.engine.run_turn(world)
    (f,) = traders_of(island, game.config)
    full = traders.capacity(game.config, f)
    traders.state_of(f)["volume"] = [full] * game.config.get("trade.entry_turns")
    monkeypatch.setattr(setup, "owners_can_fund", lambda island, defs, config: True)
    taken = island.facilities_by_tile()
    for tile in island.tiles:  # 建国のオフィス街の空き（銀行の分）をなくす
        if tile.zone == "office" and (tile.x, tile.y) not in taken:
            tile.zone = "no_development"
    return world, island, f


def test_a_second_trader_opens_on_open_land_without_a_free_office(game, monkeypatch):
    """手いっぱいの島では、空いたオフィス街がなければ、首都の近くの空いた平地をオフィス街にして
    2 社目の民営の商社が開く（trade.entry_open_land。台帳 W-368）。切なら開かない。"""
    from hakoniwa_core.trade import setup

    world, island, first = _busy_trader(game, monkeypatch)
    turn = world.turn + 1
    monkeypatch.setitem(game.config.raw["trade"], "entry_open_land", False)
    assert setup.entry(island, game.defs, game.config, False, turn) is None
    monkeypatch.setitem(game.config.raw["trade"], "entry_open_land", True)
    free = {
        (t.x, t.y)
        for t in island.tiles
        if t.zone == "" and t.terrain == "plain" and (t.x, t.y) not in island.facilities_by_tile()
    }
    assert setup.entry(island, game.defs, game.config, True, turn) is None  # 計画経済では開かない
    opened = setup.entry(island, game.defs, game.config, False, turn)
    assert opened is not None and opened.owner == "private"
    assert (opened.x, opened.y) in free
    assert island.tile(opened.x, opened.y).zone == "office"
    assert traders_of(island, game.config) == [first, opened]
    assert any(e.kind == "trader_opened" for e in island.log)


def test_a_second_trader_takes_a_free_office_first(game, monkeypatch):
    """空いたオフィス街があれば、切り替えによらずそこに開く。"""
    from hakoniwa_core.trade import setup

    world, island, _ = _busy_trader(game, monkeypatch)
    monkeypatch.setitem(game.config.raw["trade"], "entry_open_land", True)
    taken = island.facilities_by_tile()
    far = max(
        (
            t
            for t in island.tiles
            if t.terrain == "plain" and not t.zone and (t.x, t.y) not in taken
        ),
        key=lambda t: (abs(t.x - island.capital[0]) + abs(t.y - island.capital[1]), t.x, t.y),
    )
    far.zone = "office"
    opened = setup.entry(island, game.defs, game.config, False, world.turn + 1)
    assert opened is not None and (opened.x, opened.y) == (far.x, far.y)


def test_a_second_trader_waits_until_the_first_is_busy(game, monkeypatch):
    """手いっぱいでなく、取り逃した儲けの合図もなければ、空いた平地があっても開かない。"""
    from hakoniwa_core.trade import setup, traders

    world, island, first = _busy_trader(game, monkeypatch)
    monkeypatch.setitem(game.config.raw["trade"], "entry_open_land", True)
    threshold = game.config.get("trade.entry_threshold")
    traders.state_of(first)["volume"] = [
        int(traders.capacity(game.config, first) * threshold)
    ] * game.config.get("trade.entry_turns")
    traders.state_of(first).pop("missed", None)
    assert setup.entry(island, game.defs, game.config, False, world.turn + 1) is None


# --- 商社の採算（W-157） -----------------------------------------------------------------


def test_a_trader_without_cargo_keeps_only_a_caretaker_and_grows_with_its_cargo(game):
    """荷がない商社（圏に入れない島など）は 1 人だけ置き、扱う荷が増えれば直近の量に合わせて増やす。
    前は荷が 0 でも定義の人数の 1 割（5 人）を雇い続け、収入がないまま賃金だけ出ていた。"""
    world, island = _market_island(game)
    game.engine.run_turn(world)
    f = traders_of(island, game.config)[0]
    full = game.defs.facilities[f.kind]["workers"]
    capacity = game.config.get("trade.trader_capacity") * QUANTITY_SCALE
    assert game.config.get("trade.staff_floor") < 0.1
    traders.state_of(f)["volume"] = []
    assert traders.workers_wanted(game.config, game.defs, f) == 1
    traders.state_of(f)["volume"] = [0] * 12
    assert traders.workers_wanted(game.config, game.defs, f) == 1
    traders.state_of(f)["volume"] = [capacity // 10] * 12
    assert traders.workers_wanted(game.config, game.defs, f) == round(full * 0.1)
    traders.state_of(f)["volume"] = [capacity] * 12
    assert traders.workers_wanted(game.config, game.defs, f) == full
    traders.state_of(f)["volume"] = [capacity * 3] * 12  # 扱える重さを超えても定義の人数まで
    assert traders.workers_wanted(game.config, game.defs, f) == full


def test_an_island_outside_every_bloc_pays_its_trader_one_wage(game):
    """貿易圏に入っていない島の商社は、取引量 0 のまま、賃金は 1 人分だけ。"""
    world = generate_world(7, 2, game.config, game.defs)
    for _ in range(20):
        for island in world.islands.values():
            queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
        game.engine.run_turn(world)  # 貿易圏の計画は出さない
    for island in world.islands.values():
        f = traders_of(island, game.config)[0]
        assert not traders.views(island)
        assert f.workers == 1
        # 賃金はそのターンの払った後に動くことがあるので、1 人分の賃金と 1% の内で合えばよい
        assert -f.economy["ebitda"][-1] == pytest.approx(f.economy["wage"] * f.workers, rel=0.01)
        assert sum(traders.state_of(f)["volume"]) == 0


# --- 止まった商社（W-159） -------------------------------------------------------------


def test_a_halted_trader_places_no_orders_and_keeps_its_targets(game, traded):
    """暴動・災害・占領で止まっている商社は、島の市場にも圏にも注文を出さず、狙う量も見直さない
    （W-159。前は止まっている間も取引していた）。止まりが解ければまた注文する。"""
    import copy

    from hakoniwa_core.trade import traders as trade_traders

    world = copy.deepcopy(traded[0])
    turn = world.turn + 1
    island, f = next(
        (i, t)
        for i in world.islands.values()
        for t in traders_of(i, game.config)
        if any(o.facility is t for o in trade_traders.home_orders(i, game.defs, game.config, turn))
    )
    f.ext["halted_until"] = turn
    assert f not in traders_of(island, game.config, turn)
    assert f in traders_of(island, game.config)  # 荷の持ち主としては残る
    orders = trade_traders.home_orders(island, game.defs, game.config, turn)
    assert not any(o.facility is f for o in orders)
    before = copy.deepcopy(trade_traders.goods_of(f))
    trade_traders.update_targets(island, game.defs, game.config, {}, {}, turn)
    assert {g: (i["x"], i["m"]) for g, i in trade_traders.goods_of(f).items()} == {
        g: (i["x"], i["m"]) for g, i in before.items()
    }
    # 止まりが解けた次のターンは、また注文する
    after = trade_traders.home_orders(island, game.defs, game.config, turn + 1)
    assert any(o.facility is f for o in after)
