"""試し遊び1回目（5 か国、ターン 1〜50）の報告のうち、貿易の直し: 国の契約の外貨は中央銀行の外貨から
先に払う（2026-10-20 の決定「国の契約だけ」）、海外の商人から買った額と輸入の数え方、海外の商人の
売れ残りを商社が輸出しようとしていたこと。"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger, stock
from hakoniwa_core.log import format_log
from hakoniwa_core.modules.trade import check
from hakoniwa_core.state import ACCOUNTING_TREASURY, MarketRecord
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import contracts, swap, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE, money_of
from tests.core.test_rules import make_island
from tests.core.test_trade import game as game  # noqa: F401
from tests.core.test_trade import run as run_world
from tests.core.test_trade import traded as traded  # noqa: F401

# --- 国の契約の外貨は、中央銀行の外貨から先に払う ------------------------------------------


def _give_reserve(world, holder, currency, amount):
    """試験のため、発行した島の中央銀行から holder の中央銀行に外貨 currency を渡す。"""
    value = fxrates.to_own(holder, currency, amount)
    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (holder.id, ledger.CB), amount, "fx_exchange", value
    )


def _contract(world, buyer, seller, good, quantity, price, turns):
    """buyer が seller の通貨で買い、seller が受けた契約（次のターンから効く）。"""
    payload = {
        "partner": seller.id,
        "side": "buy",
        "good": good,
        "quantity": quantity,
        "price": price,
        "currency": seller.id,
        "turns": turns,
        "delivery": "warehouse",
    }
    assert contracts.propose(world, buyer, payload, world.turn) is None
    c = contracts.contracts(world)[-1]
    assert contracts.accept(world, seller, c, world.turn) is None
    return c


def test_contract_is_paid_from_the_central_bank_reserves_first(game, traded):
    """外貨建ての契約の払いは、中央銀行が持っているその通貨を今のレートで先に政府へ回す。介入で外貨
    を買っている国は中央銀行の受け身の売りが出ないので、前は為替の市場で外貨を買えず、外貨準備が
    あるのに契約が毎ターン届かなかった（試し遊び1回目）。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    good, turns = "steel", 4
    price = seller.economy.prices[good]
    qty = 20
    due = money_of(price, qty * QUANTITY_SCALE)
    stock.add(
        seller.warehouse, good, (qty * turns + 5) * QUANTITY_SCALE, world.turn, game.defs.goods
    )
    ledger.pay(buyer, ledger.CB, ledger.GOV, 10**12, "trade")  # 国庫の自国通貨は足りている
    _give_reserve(world, buyer, seller.id, due * (turns + 2))
    buyer.policy.fx_intervention = {str(seller.id): 1000}  # 介入している（受け身の注文は出ない）
    had = fxmoney.holding(buyer, ledger.GOV, seller.id)
    c = _contract(world, buyer, seller, good, qty, price, turns)
    dealt = []
    run_world(
        game, world, turns, lambda w: dealt.append(w.islands[2].stats[f"fx.dealt.{seller.id}"])
    )
    assert c["delivered"] == c["qty"] * turns and c["short"] == 0
    assert "fx" not in c
    # 中央銀行が政府へ回した外貨は、中央銀行の受け身の売りとして数える（受け身の買いはない）
    assert all(d <= 0 for d in dealt)
    assert -sum(dealt) >= due * turns - had
    assert check(world) == []


def test_contract_short_of_foreign_currency_tells_where_it_came_from(game, traded, monkeypatch):
    """中央銀行の外貨と為替の市場で足りないときは、政府の手持ち・中央銀行から・為替の市場で用意できた
    額と足りない額を、ログと契約の記録（fx）に残す。わけの文は為替介入に触れる。"""
    world = copy.deepcopy(traded[0])
    seller, buyer = world.islands[1], world.islands[2]
    good = "steel"
    stock.add(seller.warehouse, good, 5 * QUANTITY_SCALE, world.turn, game.defs.goods)
    ledger.pay(buyer, ledger.CB, ledger.GOV, 10**12, "trade")
    _give_reserve(world, buyer, seller.id, 50_000)
    buyer.policy.fx_intervention = {str(seller.id): 1000}
    # 為替の市場に売り手がいるようにする: 島の銀行が当てのない外貨を持つ（世界の道筋によっては、
    # このターンに外貨を売る主体がいない。11-30 の W-291・W-296 の後に市場で買えた分が 0 になった）
    bank = ledger.bank_entity(buyer.economy.banks[0])
    spare = fxrates.depth(buyer, seller.id, game.config)
    value = fxrates.to_own(buyer, seller.id, spare)
    fxmoney.transfer(
        world, seller.id, (seller.id, ledger.CB), (buyer.id, bank), spare, "fx_exchange", value
    )
    had = fxmoney.holding(buyer, ledger.GOV, seller.id)
    reserve = fxmoney.holding(buyer, ledger.CB, seller.id)
    # 1単位の値段を、中央銀行の外貨と為替の市場の厚みを大きく超える額にする
    depth = fxrates.depth(buyer, seller.id, game.config)
    price = had + reserve + 20 * depth
    c = _contract(world, buyer, seller, good, 1, price, 2)
    # 為替の後に、ほかの島へ融通した外貨の利子と返済を受け取ることがある（中央銀行の外貨の持ち高に
    # 入る。融通の利払いと返済 swap.service の中で受け取った分を数える）
    returned = []
    transfer = fxmoney.transfer
    service = swap.service
    servicing = []

    def counted(world, currency, source, target, amount, kind, *args, **kwargs):
        if servicing and (currency, target) == (seller.id, (buyer.id, ledger.CB)):
            returned.append(amount)
        return transfer(world, currency, source, target, amount, kind, *args, **kwargs)

    def serviced(*args, **kwargs):
        servicing.append(True)
        try:
            return service(*args, **kwargs)
        finally:
            servicing.pop()

    monkeypatch.setattr(fxmoney, "transfer", counted)
    monkeypatch.setattr(swap, "service", serviced)
    run_world(game, world, 1)
    fx = c["fx"]
    assert fx["turn"] == world.turn and fx["need"] == price
    assert fx["had"] == had and fx["reserve"] == reserve
    assert fx["short"] > 0
    assert fx["need"] == fx["had"] + fx["reserve"] + fx["market"] + fx["short"]
    assert c["short"] > 0 and c["delivered"] == c["qty"] - c["short"]  # 用意できた外貨の分は届く
    [entry] = [e for e in buyer.log if e.kind == "contract_short"]
    assert entry.args["reason"] == "contract_short_fx_bought"
    text = format_log(game.defs, entry.kind, entry.args)
    assert f"中央銀行の外貨から {reserve:,}" in text and f"{fx['short']:,} 足りません" in text
    assert "為替介入" in text
    # 中央銀行の外貨は使い切った（受け身の売りとして数える）
    assert fxmoney.holding(buyer, ledger.CB, seller.id) <= fx["market"] + sum(returned)
    assert buyer.stats[f"fx.dealt.{seller.id}"] <= -reserve
    assert check(world) == []


def test_contract_short_fx_advice_is_omitted_when_nothing_was_bought(game):
    """市場で買えた量が 0（売り手がいない）ときは、為替介入を勧める一文を出さない（Q.1010）。

    介入は市場の売りを中央銀行が買う仕組みなので、売り手がいなければ介入でも買えない。
    買えた量が 0 より大きいときは今までどおり助言の文にする。
    """
    world = generate_world(7, 2, game.config, game.defs)
    seller, buyer = world.islands[1], world.islands[2]
    c = {
        "id": 1,
        "seller": seller.id,
        "buyer": buyer.id,
        "good": "steel",
        "qty": 1000,
        "price": 500,
        "currency": seller.id,
    }
    base = {"need": 1000, "had": 100, "reserve": 200, "short": 700}
    none_bought = contracts.short_args(world, c, 500, "fx", {**base, "market": 0})
    assert none_bought["reason"] == "contract_short_fx_bought_no_market"
    text = format_log(game.defs, "contract_short", none_bought)
    assert "為替介入" not in text and "足りません" in text
    some_bought = contracts.short_args(world, c, 500, "fx", {**base, "market": 300})
    assert some_bought["reason"] == "contract_short_fx_bought"
    assert "為替介入" in format_log(game.defs, "contract_short", some_bought)


# --- 海外の商人から買った額と輸入 -----------------------------------------------------------


def test_planned_merchant_purchases_count_the_gap_outside_imports(game, traded):
    """公定価格のある島が海外の商人から買うと、島の買い手は公定価格で払い、商人の値段との差は政府が
    払う。輸入（GDP）は島の買い手が払った額で数え、海外の商人から買った額と国際収支は差も含める
    （試し遊び1回目で、海外の商人から買った額が、それを含むはずの輸入より大きく見えた。画面の名前と
    説明で分ける）。"""
    world = copy.deepcopy(traded[0])
    planned = next(i for i in world.islands.values() if traders.is_planned(i))
    gaps = []

    def keep(w):
        s = w.islands[planned.id].stats
        paid = sum(t.amount for t in w.islands[planned.id].trades if t.seller == "merchant")
        gap = s.get("trade.merchant_gap", 0)
        assert s["trade.merchant"] == paid + gap
        assert s["trade.imports"] >= paid
        gaps.append(gap)

    run_world(game, world, 3, keep)
    assert any(gaps)


# --- 海外の商人の売れ残りを輸出しない --------------------------------------------------------


def test_home_supply_leaves_out_merchant_and_trader_sells(game):
    """島の売り手の売り（輸出の向きと狙う量に使う）は、市場の売りから海外の商人と商社の売りを除いた
    量で、売れ残りも島の売り手の分だけ。"""
    island = make_island(game)
    record = MarketRecord(good="steel", price=100, volume=1000, demand=1000, supply=5000)
    assert traders.home_supply(island, record) == (5000, 4000)
    island.scratch[traders.FOREIGN_SUPPLY] = {"steel": [3000, 500]}
    # 島の売り手: 2000 を売りに出し、500 が売れて 1500 が売れ残った
    assert traders.home_supply(island, record) == (2000, 1500)
    island.scratch[traders.FOREIGN_SUPPLY] = {"steel": [5000, 1000]}
    assert traders.home_supply(island, record) == (0, 0)
    assert traders.home_supply(island, None) == (0, 0)


def test_traders_do_not_export_what_only_the_merchant_sells(game, traded):
    """島で作っておらず国の倉庫にもない物を、海外の商人が売れ残しても、商社は輸出の向きにしない。
    計画経済の島の商社が、油井も製油所もないのに原油と燃料を海外の商人の上限ほど輸出しようとして
    いた（試し遊び1回目）。"""
    world = traded[0]
    merchant_only = {}
    for island in world.islands.values():
        foreign = island.scratch[traders.FOREIGN_SUPPLY]
        records = {r.good: r for r in island.markets}
        merchant_only[island.id] = {
            good
            for good, (offered, sold) in foreign.items()
            if good in records and records[good].supply == offered and sold < offered
        }
        for f in traders_of(island, game.config):
            for good in merchant_only[island.id]:
                item = traders.goods_of(f).get(good, {})
                assert not (item.get("dir") == traders.EXPORT and item.get("x")), (island.id, good)
    planned = next(i for i in world.islands.values() if traders.is_planned(i))
    # 場面の確かめ: 計画経済の島に、海外の商人だけが売る物がある（油井がないので原油や燃料・鉄鉱石
    # など。どの財になるかは回し方で変わる。国の住宅が国の倉庫の資材を先に使う PO-70 を入にした版の
    # CI（postgres）では原油が入らず、燃料・鉄鉱石・嗜好品・機械・鋼鉄だった）
    assert merchant_only[planned.id] & {"crude_oil", "fuel", "iron_ore", "steel", "machinery"}


# --- 計画経済の国営の商社の価格差は国庫が埋める（価格の決まり方の直し 2026-11-01） ---------------


def test_planned_state_trader_gets_the_price_gap_from_the_treasury(game, traded):
    """計画経済の島の国営の商社が、輸入した物を仕入れ値より安く（公定価格で）売ると、差を政府が
    貿易の項目から補給金として払う。仕入れ値で売れたときは払わない（前は差を運転資金で借り続け、
    銀行が中央銀行から借り続けた）。"""
    from types import SimpleNamespace

    from hakoniwa_core.economy import books, facility_entity, funds
    from hakoniwa_core.modules.market import MERCHANT_GAP, Market
    from hakoniwa_core.state import TradeRecord

    world = copy.deepcopy(traded[0])
    island = next(i for i in world.islands.values() if traders.is_planned(i))
    ctx = SimpleNamespace(config=game.config)
    f = next(t for t in traders_of(island, game.config) if t.owner != "private")
    entity = facility_entity(f.id)
    gap = 1000
    assert funds.available(island, MERCHANT_GAP) >= gap

    def sell(cost, amount):
        traders.entry(f, "rice")["held"] = [QUANTITY_SCALE, cost]
        island.trades = [TradeRecord("rice", "hh:general", entity, QUANTITY_SCALE, amount)]
        island.stats.pop("trade.price_gap_subsidies", None)
        before = books.facility_items(island).get(f.id, {}).get(books.SUBSIDY, 0)
        Market._trade_settled(island, ctx, {})
        after = books.facility_items(island).get(f.id, {}).get(books.SUBSIDY, 0)
        return island.stats.get("trade.price_gap_subsidies", 0), after - before

    assert sell(5000 + gap, 5000) == (gap, gap)
    assert sell(5000, 5000) == (0, 0)
    # 国庫直轄の商社の損は国庫の中のことなので払わない（前は、売上は国庫に入るのに補給金だけを施設の
    # 名前の口座に払い、使う人のいないお金がたまった。W-411）
    f.accounting = ACCOUNTING_TREASURY
    before = ledger.money(island, entity)
    assert sell(5000 + gap, 5000) == (0, 0) and ledger.money(island, entity) == before
