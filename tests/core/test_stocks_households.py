"""家計の層の株の売り買い（株式市場の段 1 の 1c。設計書 16 SM-11〜14・19）。

株に回せるお金・値踏みと段の注文・暮らしのための売り・層を移る人の持ち株・財産と消費を、小さな島で
1 つずつ確かめる。
"""

from __future__ import annotations

from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    JOBLESS,
    OWNERS,
    Payer,
    funds,
    household,
    households,
    shares,
    stocks,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.market import auction
from hakoniwa_core.modules.stocks import (
    Book,
    Settled,
    Stocks,
    _turnover,
    household_orders,
    make_plan,
)
from hakoniwa_core.units import to_basis
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_finance import books_ok, open_books
from tests.core.test_stocks_market import (  # noqa: F401
    GENERAL_NAME,
    OWNERS_NAME,
    base,
    give,
    listed_firm,
    switch,
)

ENGINEERS_NAME = household(ENGINEERS)
JOBLESS_NAME = household(JOBLESS)


def market(game, base, switch, **values):  # noqa: F811
    """上場した企業が 1 社ある島（値段は 1 株 1000）。試験の島では、一般の層にも余裕が出るように
    手元に残す分を 1 か月にし、値踏みが利益だけで決まるように純資産の下限を外す。"""
    values = {"buffer_turns": 1, "asset_floor": 0.0, **values}
    return listed_firm(game, base, switch, **values)


def spend(island, config, layer):
    return households.consumption(island, layer, config, inflation(island.economy))


def set_spare(game, island, layer, amount):  # noqa: F811
    """層の預金を、手元に残す分の上に amount だけ余る額にする（amount が負なら、次の月の支出の
    見込みに足りなくする）。一般の層は減らすだけ（足す元がこの層なので）。"""
    name = household(layer)
    for _ in range(8):  # 使う額の式は預金でも動くので、届くまで寄せる
        plan = stocks.spending_plan(island, game.defs, game.config, layer)
        months = 1 if layer == OWNERS or amount < 0 else game.config.get("stocks.buffer_turns")
        want = max(0, plan * months + amount)
        reserved = ledger.money(island, name) - funds.available(island, Payer(name))
        assert layer != GENERAL or ledger.money(island, name) >= want + reserved
        give(island, name, want + reserved)
    return funds.available(island, Payer(name))


def hand_over(island, number):
    """資本家階級の持ち株の半分を一般の層へ移す（移した株数を返す）。"""
    count = shares.held(co.record(island, number), OWNERS_NAME) // 2
    assert count > 10
    shares.transfer(island, number, OWNERS_NAME, GENERAL_NAME, count, "equity_transfer")
    return count


def one_book(island, number, width=2000):
    rec = co.record(island, number)
    return {number: Book(number, rec[stocks.PRICE], width)}


def quotes(book, holder, side):
    return sorted((q.limit, q.quantity) for q in getattr(book, side) if q.holder == holder)


# --- 株に回せるお金と値踏み（SM-11・12） ---------------------------------------------


def test_investable_money_is_what_is_left_after_the_buffer(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config, defs = game.config, game.defs
    months = config.get("stocks.buffer_turns")
    assert months > 1
    set_spare(game, island, ENGINEERS, 5_000_000)
    plan = spend(island, config, ENGINEERS)
    have = funds.available(island, Payer(ENGINEERS_NAME))
    assert stocks.investable(island, defs, config, ENGINEERS) == have - plan * months > 0
    # 手元に残す分に届かない層は買わない
    give(island, ENGINEERS_NAME, plan * months // 2)
    assert stocks.investable(island, defs, config, ENGINEERS) == 0
    # 資本家階級は暮らしの分（FM-58）を残す
    set_spare(game, island, OWNERS, 3_000_000)
    keep = households.living_keep(island, defs, config)
    spare = funds.available(island, Payer(OWNERS_NAME)) - keep
    assert stocks.investable(island, defs, config, OWNERS) == spare > 0
    # 失業の層は、預金があっても買わない
    island.economy.households[JOBLESS]["persons"] = 100
    give(island, JOBLESS_NAME, 1_000_000)
    assert stocks.investable(island, defs, config, JOBLESS) == 0


def test_layers_value_a_share_by_their_own_premium(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = market(game, base, switch)
    config = game.config
    worth = co.net_worths(island)[number]
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [
        worth // 60
    ] * 12  # 純資産の 2 割の年の利益（利益で値踏みが決まる大きさ）
    values = {
        layer: stocks.fair_value(island, config, number, stocks.premium_of(config, layer), worth)
        for layer in (OWNERS, ENGINEERS, GENERAL, JOBLESS)
    }
    # 上乗せの小さい層ほど高く値踏みする。設定のない失業の層はいちばん大きい上乗せ
    assert values[OWNERS] > values[ENGINEERS] > values[GENERAL] == values[JOBLESS] > 0


def test_step_orders_buy_more_as_the_price_falls_and_never_exceed_the_budget():
    prices = stocks.price_steps(1000, 800, 1200, 4)
    # 基準の値段の上下に 4 つずつ。端は必ず入り、基準の値段の近くほど細かい
    assert prices == [800, 888, 950, 988, 1000, 1012, 1050, 1112, 1200]
    assert stocks.price_steps(5, 5, 5, 8) == [5]
    assert stocks.cheapness(600, 1000, 0.6) == 1.0 and stocks.cheapness(1000, 1000, 0.6) == 0.0
    assert 0.49 < stocks.cheapness(800, 1000, 0.6) < 0.51
    orders = stocks.buy_steps(1_000_000, 1100, 0, prices, 0.6)
    assert orders and all(limit < 1100 for limit, _ in orders)
    assert [limit for limit, _ in orders] == sorted((limit for limit, _ in orders), reverse=True)
    for price in prices:  # どの値段で決まっても、約定の代金は回したお金の中
        filled = sum(count for limit, count in orders if limit >= price)
        assert filled * price <= 1_000_000
    low, high = (sum(c for limit, c in orders if limit >= p) for p in (800, 1050))
    assert low > high > 0
    # 持ちたい量は、持ち株の額も入れて数える（SM-13）: 950 で買えた後は、回せるお金が代金の分だけ
    # 減って持ち株が増えているので、950 より上では買い足さず、下がれば買い足す
    held = sum(count for limit, count in orders if limit >= 950)
    again = stocks.buy_steps(1_000_000 - held * 950, 1100, held, prices, 0.6)
    assert again and all(limit < 950 for limit, _ in again)
    # お金が増えなくても、持ち株が持ちたい量より少なければ買い足す。払うのは回せるお金まで
    more = stocks.buy_steps(100_000, 1100, held, prices, 0.6)
    for price in prices:
        assert sum(count for limit, count in more if limit >= price) * price <= 100_000
    # 持ち株の額が大きく、回せるお金が小さい層は、よほど安くならないと買い足さない
    assert stocks.buy_steps(1_000, 1100, 10_000, prices, 0.6) == []
    # 値踏みより高い値段には注文を出さない
    assert stocks.buy_steps(1_000_000, 700, 0, prices, 0.6) == []


def test_step_orders_sell_only_above_the_own_value():
    prices = stocks.price_steps(1000, 800, 1200, 4)
    assert stocks.keep_share(1000, 1000, 0.6) == 1.0 and stocks.keep_share(1700, 1000, 0.6) == 0.0
    # 値踏みが値幅の上なら売らない。値幅の中なら、値踏みより高い値段でだけ、上がるほど多く売る
    assert stocks.sell_steps(1300, 1000, prices, 0.6) == []
    orders = stocks.sell_steps(900, 1000, prices, 0.6)
    assert orders and all(limit > 900 for limit, _ in orders)
    assert sum(count for _, count in orders) <= 1000
    at_1000, at_1200 = (sum(c for limit, c in orders if limit <= p) for p in (1000, 1200))
    assert 0 < at_1000 < at_1200
    # 値踏みが値幅のずっと下なら、下端で全部手放す
    assert stocks.sell_steps(400, 1000, prices, 0.6) == [(800, 1000)]


# --- 板に並ぶ注文（SM-13・14） -------------------------------------------------------


def test_households_bid_with_spare_money_and_split_it_by_cheapness(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = market(game, base, switch)
    config = game.config
    worth = co.net_worths(island)[number]
    rec = co.record(island, number)
    # 1 株の値踏みが 1 株 1000 の値段より高くなるように利益を付ける（割安）
    rec[stocks.EARNINGS] = [shares.issued(rec) * 20] * 12
    set_spare(game, island, GENERAL, 4_000_000)
    money = stocks.investable(island, game.defs, config, GENERAL)
    books = one_book(island, number)
    household_orders(island, ctx, books)
    bids = quotes(books[number], GENERAL_NAME, "buys")
    value = stocks.fair_value(island, config, number, stocks.premium_of(config, GENERAL), worth)
    assert value > 1000 and bids
    low, high = auction.band(1000, 2000)
    assert all(low <= limit <= high and limit < value for limit, _ in bids)
    # 1 銘柄に回すのは回せるお金の stocks.weight_cap まで（手数料の分も中に入る）
    cap = config.get("stocks.weight_cap")
    fee = config.get("stocks.fee")
    for price in stocks.price_steps(1000, low, high, config.get("stocks.order_steps")):
        filled = sum(count for limit, count in bids if limit >= price)
        assert filled * price * (1 + fee) <= money * cap + 1
    # 資本家階級は株を持っているが、値踏みより安い所では売らない（値段 1000 は割安）
    assert quotes(books[number], OWNERS_NAME, "sells") == []
    # 手元に残す分しかない層は注文を出さない
    set_spare(game, island, GENERAL, 0)
    assert stocks.investable(island, game.defs, config, GENERAL) == 0
    books = one_book(island, number)
    household_orders(island, ctx, books)
    assert quotes(books[number], GENERAL_NAME, "buys") == []


def test_a_holder_both_offers_above_and_bids_below_its_own_value(game, base, switch):  # noqa: F811
    """株を持つ層は、同じ板に、自分の値踏みより高い段の売りと、安い段の買いの両方を出す（買いの
    指値は段の売りの指値より必ず安いので、段の売りと買いが自分どうしで約定することはない。層の中の
    入れ替わりの売りは別。SM-36）。"""
    world, island, ctx, number, venue = market(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    part = hand_over(island, number)
    # 持ち株は少しだけにする（持ちたい額より少ないので、安い段では買い足す）
    shares.transfer(island, number, GENERAL_NAME, OWNERS_NAME, part - 10, "equity_transfer")
    rate = stocks.deposit_rate(island) + stocks.premium_of(config, GENERAL)
    rec[stocks.EARNINGS] = [int(1000 * shares.issued(rec) * rate / 12)] * 12  # 値踏みは 1000 ほど
    set_spare(game, island, GENERAL, 4_000_000)
    books = one_book(island, number)
    household_orders(island, ctx, books)
    bids = quotes(books[number], GENERAL_NAME, "buys")
    offers = quotes(books[number], GENERAL_NAME, "sells")
    assert bids and offers
    assert max(limit for limit, _ in bids) < min(limit for limit, _ in offers)


def test_two_listed_firms_get_money_by_how_cheap_they_are(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = market(game, base, switch, weight_cap=1.0)
    config = game.config
    other = next(
        n
        for n in sorted(co.net_worths(island))
        if n != number and co.record(island, n).get(stocks.EARNINGS)
    )
    for n, per_share in ((number, 20), (other, 40)):
        rec = co.record(island, n)
        rec[shares.LISTED] = ctx.turn - 1
        rec[stocks.PRICE] = 1000
        rec[stocks.EARNINGS] = [shares.issued(rec) * per_share] * 12
    # どちらの銘柄も、発行した株の数で買いが止まらない額（株の数は、試しの世界の動きで変わる）
    fewest = min(shares.issued(co.record(island, n)) for n in (number, other))
    set_spare(game, island, GENERAL, 1000 * fewest)
    books = {n: Book(n, 1000, 2000) for n in (number, other)}
    household_orders(island, ctx, books)
    steps = stocks.price_steps(1000, *auction.band(1000, 2000), config.get("stocks.order_steps"))
    spent = {}
    for n in books:  # どの値段で決まっても払う代金の、いちばん大きい額
        bids = quotes(books[n], GENERAL_NAME, "buys")
        spent[n] = max(p * sum(count for limit, count in bids if limit >= p) for p in steps)
    # 利益が倍の（割安な）銘柄に多く回す。合わせても回せるお金の中
    assert spent[other] > spent[number] > 0
    money = stocks.investable(island, game.defs, config, GENERAL)
    assert spent[other] + spent[number] <= money


def test_a_layer_short_of_cash_sells_down_to_the_bottom_of_the_band(game, base, switch):  # noqa: F811
    # ほかの企業がこの月に上場しないようにする（資本家階級の余裕を 0 にするので）
    world, island, ctx, number, venue = market(game, base, switch, listings_per_turn=0)
    config = game.config
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [
        shares.issued(rec) * 20
    ] * 12  # 値踏みは値段より高い（ふだんは、層の中の入れ替わりのほかは売らない。SM-36）
    part = hand_over(island, number)
    set_spare(game, island, GENERAL, 10_000)
    books = one_book(island, number)
    household_orders(island, ctx, books)
    leaving = part * to_basis(config.get("stocks.turnover")) // 10_000
    assert quotes(books[number], GENERAL_NAME, "sells") == [(1000, leaving)]
    # 次の月の支出の見込みに 300,000 足りない: 下端の値段で数えて足りる株数だけ、下端まで受ける売り
    set_spare(game, island, GENERAL, -300_000)
    need = stocks.shortfall(island, game.defs, config, GENERAL)
    assert need > 0
    books = one_book(island, number)
    household_orders(island, ctx, books)
    low, _ = auction.band(1000, 2000)
    sells = quotes(books[number], GENERAL_NAME, "sells")
    count = min(part, -(-need // low))
    assert sells == [(None, count)]  # 指値なし（下端まで受ける）
    assert quotes(books[number], GENERAL_NAME, "buys") == []
    # 買い手の余裕が小さければ値段は下がり、売れた分だけ代金が預金に入る
    set_spare(game, island, ENGINEERS, 200_000)
    set_spare(game, island, OWNERS, 0)
    before = ledger.money(island, GENERAL_NAME)
    open_books(island)
    stage = Stocks()
    plan = make_plan(island, ctx)
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    sold = island.stats["stocks.volume"]
    assert rec[stocks.PRICE] < 1000 and 0 < sold < count
    assert shares.held(rec, ENGINEERS_NAME) == sold
    assert shares.held(rec, GENERAL_NAME) < part
    assert ledger.money(island, GENERAL_NAME) > before
    assert shares.problems(island) == []
    books_ok(game, island)


def test_layers_trade_with_each_other_through_the_auction(game, base, switch):  # noqa: F811
    """上乗せの小さい資本家階級は高く値踏みするので、一般の層が自分の値踏みより高い値段で手放す株を
    買う。代金・株・手数料が動き、帳簿が合う。"""
    world, island, ctx, number, venue = market(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    worth = co.net_worths(island)[number]
    part = hand_over(island, number)
    # 一般の層の値踏みが値段 1000 より少し下、資本家階級の値踏みが上になる利益を探す
    issued = shares.issued(rec)
    rate = stocks.deposit_rate(island)
    mid = (config.get("stocks.premium")["owners"] + config.get("stocks.premium")["general"]) / 2
    rec[stocks.EARNINGS] = [int(1000 * issued * (rate + mid) / 12)] * 12
    low_value = stocks.fair_value(island, config, number, stocks.premium_of(config, GENERAL), worth)
    high_value = stocks.fair_value(island, config, number, stocks.premium_of(config, OWNERS), worth)
    assert low_value < 1000 < high_value
    set_spare(game, island, OWNERS, 20_000_000)
    set_spare(game, island, GENERAL, 0)
    set_spare(game, island, ENGINEERS, 0)
    owners, general = ledger.money(island, OWNERS_NAME), ledger.money(island, GENERAL_NAME)
    had = shares.held(rec, OWNERS_NAME)
    open_books(island)
    stage = Stocks()
    plan = make_plan(island, ctx)
    assert quotes(plan.books[number], GENERAL_NAME, "sells")
    assert quotes(plan.books[number], OWNERS_NAME, "buys")
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    volume, price = island.stats["stocks.volume"], rec[stocks.PRICE]
    assert volume > 0 and low_value < price < high_value
    assert shares.held(rec, OWNERS_NAME) == had + volume
    assert shares.held(rec, GENERAL_NAME) == part - volume
    fee = island.stats["stocks.fees"] // 2  # 買い手と売り手が同じ額を払う
    assert 0 < fee <= int(volume * price * config.get("stocks.fee"))
    assert ledger.money(island, OWNERS_NAME) == owners - volume * price - fee
    assert ledger.money(island, GENERAL_NAME) == general + volume * price - fee
    assert shares.problems(island) == []
    books_ok(game, island)


def test_listing_month_the_float_is_sold_to_other_layers(game, base, switch):  # noqa: F811
    """上場の月: 今の株主（資本家階級）は売り出すだけで買わず、余裕のある層が段の注文で買う。"""
    world, island, ctx, number, venue = market(game, base, switch)
    config = game.config
    co.record(island, number).pop(shares.LISTED)  # 売り買いは上場する 1 社だけにする
    give(island, OWNERS_NAME, 0)  # 暮らしの分を割る → 上場する（SM-06）
    set_spare(game, island, GENERAL, 10_000_000)
    set_spare(game, island, ENGINEERS, 0)
    general = ledger.money(island, GENERAL_NAME)
    open_books(island)
    stage = Stocks()
    plan = make_plan(island, ctx)
    (target,) = [n for n, b in plan.books.items() if b.listing]
    book = plan.books[target]
    assert quotes(book, OWNERS_NAME, "sells") and quotes(book, OWNERS_NAME, "buys") == []
    assert quotes(book, GENERAL_NAME, "buys")
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    rec = co.record(island, target)
    low, high = auction.band(book.reference, to_basis(config.get("stocks.ipo_band")))
    assert shares.is_listed(rec) and low <= rec[stocks.PRICE] <= high
    bought = shares.held(rec, GENERAL_NAME)
    assert bought > 0 and island.stats["stocks.volume"] == bought
    assert ledger.money(island, GENERAL_NAME) < general
    assert ledger.money(island, OWNERS_NAME) > 0
    assert shares.problems(island) == []
    books_ok(game, island)


# --- 層を移る人の持ち株（SM-14） -----------------------------------------------------


def test_people_who_change_layers_take_their_listed_shares(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    part = hand_over(island, number)
    other = next(n for n in sorted(co.net_worths(island)) if n != number)
    unlisted = dict(shares.register(co.record(island, other)))
    layers = island.economy.households
    persons = layers[GENERAL]["persons"]
    moved = persons // 3
    open_books(island)
    # 一般の層の 3 分の 1 が仕事を失う: 上場株も 1 人あたりの数で失業の層へ
    households.set_jobless(island, layers[JOBLESS]["persons"] + moved)
    took = part * moved // persons
    assert shares.held(rec, JOBLESS_NAME) == took > 0
    assert shares.held(rec, GENERAL_NAME) == part - took
    # 非上場の株は移らない
    assert shares.register(co.record(island, other)) == unlisted
    # 仕事を見つけて全員が戻ると、株も戻る
    households.set_jobless(island, 0)
    assert shares.held(rec, JOBLESS_NAME) == 0 and shares.held(rec, GENERAL_NAME) == part
    assert shares.problems(island) == []
    books_ok(game, island)


# --- 財産と消費（SM-19） -------------------------------------------------------------


def test_listed_shares_count_in_spending_at_the_market_price(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    rate = config.get("household.c2_equity")
    assert 0 < rate < config.get("household.c2")
    before = spend(island, config, GENERAL)
    part = hand_over(island, number)
    assert stocks.listed_value(island, GENERAL_NAME) == part * 1000
    # 使う額は合計を丸めるので、丸めの端で 1 ずれることがある（同じ組の最後の比べと同じ）
    assert abs(spend(island, config, GENERAL) - (before + rate * part * 1000)) <= 1
    # 値段が上がれば使う額も増える（預金より小さい割合で）
    rec[stocks.PRICE] = 1500
    assert abs(spend(island, config, GENERAL) - (before + rate * part * 1500)) <= 1
    # 資本家階級の上場株は、純資産でなく時価で数える
    held = shares.held(rec, OWNERS_NAME)
    market, book = households.listed_equity(island, config, OWNERS)
    assert market == held * 1500
    assert book == co.net_worths(island)[number] * held // shares.issued(rec)
    listed = spend(island, config, OWNERS)
    del rec[shares.LISTED]
    unlisted = spend(island, config, OWNERS)
    c2 = households.wealth_propensity(config, OWNERS)
    assert abs(listed - (unlisted + rate * market - c2 * book)) <= 1


def test_debt_never_makes_the_wealth_term_negative(game, base, switch, monkeypatch):  # noqa: F811
    """株を担保にした借入で財産が減っている資本家階級: 借入は先にほかの財産から引き、残りを上場株
    から引く。財産から使う分は負にならず、財産が 0 なら上場株からも使わない。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rate = config.get("household.c2_equity")
    market, book = households.listed_equity(island, config, OWNERS)
    assert market > 0 and book > 0
    deposits = ledger.money(island, OWNERS_NAME)
    island.scratch[households.SHARES_WORTH] = -deposits  # 借入が株の値打ちと預金を打ち消す
    assert households.wealth(island, config, OWNERS) == 0
    nothing = spend(island, config, OWNERS)  # 所得から使う分だけ
    # 財産が上場株の純資産の半分だけ残る: 上場株の時価の半分を c2_equity で使う
    island.scratch[households.SHARES_WORTH] = book // 2 - deposits
    assert households.wealth(island, config, OWNERS) == book // 2
    half = spend(island, config, OWNERS)
    assert abs(half - (nothing + rate * market * (book // 2) / book)) <= 1
    assert half >= nothing
    # 債務超過の上場企業の純資産は 0 と数える（負の純資産で使う額が増えない）
    monkeypatch.setattr(co, "net_worths", lambda island, floor=True: {number: -10_000})
    assert households.listed_equity(island, config, OWNERS) == (market, 0)


def test_a_layer_that_holds_every_share_places_no_bid(game, base, switch):  # noqa: F811
    """出ている株より多くは買えない。全部の株を持つ層は買いを出さない（売る人のいない買いの指値で
    気配が上がらない）。"""
    prices = stocks.price_steps(1000, 800, 1200, 4)
    assert stocks.buy_steps(1_000_000, 1100, 100, prices, 0.6, limit=100) == []
    orders = stocks.buy_steps(1_000_000, 1100, 90, prices, 0.6, limit=100)
    assert orders and sum(count for _, count in orders) == 10
    world, island, ctx, number, venue = market(game, base, switch)
    rec = co.record(island, number)
    rec[stocks.EARNINGS] = [shares.issued(rec) * 20] * 12  # 値踏みは値段より高い
    assert shares.held(rec, OWNERS_NAME) == shares.issued(rec)
    set_spare(game, island, OWNERS, 50_000_000)
    set_spare(game, island, GENERAL, 0)
    set_spare(game, island, ENGINEERS, 0)
    stage = Stocks()
    plan = make_plan(island, ctx)
    assert quotes(plan.books[number], OWNERS_NAME, "buys") == []
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert rec[stocks.PRICE] == 1000 and island.stats["stocks.volume"] == 0


def test_pledged_shares_stay_when_people_leave(game, base, switch, monkeypatch):  # noqa: F811
    """株を担保に借りている資本家階級を出る人は、上場株を持って出ない（担保だけが出て借入が残らない
    ように）。借入がなければ 1 人あたりの数で持って出る。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    layers = island.economy.households
    held = shares.held(rec, OWNERS_NAME)
    persons = layers[OWNERS]["persons"]
    moved = persons // 4
    assert moved > 0

    def leave():
        layers[OWNERS]["persons"] -= moved
        layers[GENERAL]["persons"] += moved
        households.move_people(island, {OWNERS: -moved})

    monkeypatch.setattr(households, "pledged", lambda island, layer: 1000)
    leave()
    assert shares.held(rec, OWNERS_NAME) == held and shares.held(rec, GENERAL_NAME) == 0
    monkeypatch.setattr(households, "pledged", lambda island, layer: 0)
    before = layers[OWNERS]["persons"] + 0
    leave()
    took = held * moved // before
    assert shares.held(rec, GENERAL_NAME) == took > 0
    assert shares.held(rec, OWNERS_NAME) == held - took
    assert shares.problems(island) == []


# --- 層の中の入れ替わり（SM-36） -----------------------------------------------------


def turnover_market(game, base, switch, value=1100):  # noqa: F811
    """一般の層が株の半分を持ち、値踏みが value ほどになる利益の企業（値段は 1000）。"""
    world, island, ctx, number, venue = market(game, base, switch, listings_per_turn=0)
    rec = co.record(island, number)
    count = hand_over(island, number)
    rate = stocks.deposit_rate(island) + stocks.premium_of(game.config, GENERAL)
    rec[stocks.EARNINGS] = [int(value * shares.issued(rec) * rate / 12)] * 12
    return island, ctx, number, rec, count


def general_value(island, config, number):
    worth = co.net_worths(island)[number]
    return stocks.fair_value(island, config, number, stocks.premium_of(config, GENERAL), worth)


def run_month(island, ctx):
    open_books(island)
    stage = Stocks()
    plan = make_plan(island, ctx)
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    return plan


def test_people_inside_a_layer_trade_with_each_other_every_month(game, base, switch):  # noqa: F811
    """働いている層の持ち株の stocks.turnover は、層の中の人が自分の都合で手放し、同じ層のほかの人が
    買う。株の数も層の預金も変わらず、買い手と売り手の手数料だけが取引所に入る。値段は下がらない。"""
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    config = game.config
    leaving = count * to_basis(config.get("stocks.turnover")) // 10_000
    assert leaving > 0
    set_spare(game, island, GENERAL, 4_000_000)
    set_spare(game, island, OWNERS, 0)
    set_spare(game, island, ENGINEERS, 0)
    assert general_value(island, config, number) > 1000
    books = one_book(island, number)
    household_orders(island, ctx, books)
    # 入れ替わりの売りは 1 つ。指値は前の月の値段（自分の値踏みのほうが高いので、値段より安くは
    # 売らない）。値踏みより高い段の売りは別にある
    low = [q for q in books[number].sells if q.limit is not None and q.limit <= 1000]
    assert [(q.holder, q.quantity, q.limit) for q in low] == [(GENERAL_NAME, leaving, 1000)]
    # 資本家階級（創業者の持ち分）と失業の層は入れ替わりを出さない
    assert set(books[number].turnover) == {GENERAL_NAME}
    money, had = ledger.money(island, GENERAL_NAME), shares.held(rec, GENERAL_NAME)
    run_month(island, ctx)
    volume, price = island.stats["stocks.volume"], rec[stocks.PRICE]
    assert volume == leaving == rec[stocks.VOLUME] and price >= 1000
    assert island.stats["stocks.turnover"] == volume * price
    assert shares.held(rec, GENERAL_NAME) == had
    fees = island.stats["stocks.fees"]
    assert fees == 2 * stocks.trade_fee(config, volume * price) > 0
    assert ledger.money(island, GENERAL_NAME) == money - fees
    assert shares.problems(island) == []
    books_ok(game, island)


def test_turnover_never_pushes_the_price_down(game, base, switch):  # noqa: F811
    """株へ回せるお金がどの層にもない月も、手放す人の株は同じ層の人がその月の値段で引き受ける
    （手放した人の代金は同じ層に残る）。板に買いがないので値段は前の月のまま。ほかの層に買い手が
    いれば板で先にその層へ売れ、残りを同じ層が引き受ける。どちらの月も値段は下がらない。"""
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    config = game.config
    rate = to_basis(config.get("stocks.turnover"))
    set_spare(game, island, GENERAL, 0)
    set_spare(game, island, OWNERS, 0)
    set_spare(game, island, ENGINEERS, 0)
    money = ledger.money(island, GENERAL_NAME)
    plan = run_month(island, ctx)
    assert not plan.books[number].buys
    assert island.stats["stocks.volume"] == count * rate // 10_000 and rec[stocks.PRICE] == 1000
    assert shares.held(rec, GENERAL_NAME) == count
    assert ledger.money(island, GENERAL_NAME) == money - island.stats["stocks.fees"]
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    set_spare(game, island, GENERAL, 0)
    set_spare(game, island, OWNERS, 0)
    set_spare(game, island, ENGINEERS, 20_000)
    plan = run_month(island, ctx)
    moved = shares.held(rec, ENGINEERS_NAME)
    leaving = count * rate // 10_000
    assert 0 < moved <= leaving and rec[stocks.PRICE] >= 1000
    assert island.stats["stocks.volume"] == leaving  # 板で売れた分と、層の中で引き受けた残り
    assert shares.held(rec, GENERAL_NAME) == count - moved
    assert shares.problems(island) == []
    books_ok(game, island)


def test_turnover_above_the_own_value_is_offered_at_the_value(game, base, switch):  # noqa: F811
    """値段が層の値踏みより高い銘柄は、値踏みまで下げて板に出す（気配は値踏みまで下がる）。同じ層の
    人は値踏みより高い値段では引き受けないので、値段が値踏みより高いままの月は売り買いにならない。"""
    island, ctx, number, rec, count = turnover_market(game, base, switch, value=900)
    config = game.config
    value = general_value(island, config, number)
    assert 800 < value < 1000
    for layer in (GENERAL, OWNERS, ENGINEERS):
        set_spare(game, island, layer, 0)
    books = one_book(island, number)
    household_orders(island, ctx, books)
    leaving = count * to_basis(config.get("stocks.turnover")) // 10_000
    assert (value, leaving) in quotes(books[number], GENERAL_NAME, "sells")
    run_month(island, ctx)
    # 買い手がいないので気配が値踏みまで下がり、その値段で同じ層の人が引き受ける
    assert rec[stocks.PRICE] == value and island.stats["stocks.volume"] == leaving
    # 値踏みが値幅の下端より安い: 値段は下端までしか下がらず、まだ値踏みより高いので引き受けない
    island, ctx, number, rec, count = turnover_market(game, base, switch, value=600)
    for layer in (GENERAL, OWNERS, ENGINEERS):
        set_spare(game, island, layer, 0)
    run_month(island, ctx)
    low = auction.band(1000, to_basis(config.get("stocks.band")))[0]
    assert rec[stocks.PRICE] == low > general_value(island, config, number)
    assert island.stats["stocks.volume"] == 0 and island.stats["stocks.fees"] == 0


def test_turnover_stays_off_the_book_when_new_shares_are_sold(game, base, switch):  # noqa: F811
    """公募の月と、資本家階級が出資のお金を作るために株を売る月（SM-15・16）は、入れ替わりの売りを
    板に並べない（同じ買い手を先に取らない）。その月の分は同じ層の中で引き受ける。暮らしのための
    売りを出す月は、入れ替わりそのものがない。"""
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    config = game.config
    leaving = count * to_basis(config.get("stocks.turnover")) // 10_000
    value = general_value(island, config, number)
    set_spare(game, island, GENERAL, 4_000_000)
    books = one_book(island, number)
    books[number].offering = 100
    household_orders(island, ctx, books)
    assert books[number].turnover == {GENERAL_NAME: (leaving, value, False)}
    assert all(limit > value for limit, _ in quotes(books[number], GENERAL_NAME, "sells"))
    island.economy.finance[stocks.RAISE] = {"amount": 50_000, "turn": ctx.turn - 1}
    books = one_book(island, number)
    household_orders(island, ctx, books)
    assert books[number].turnover == {GENERAL_NAME: (leaving, value, False)}
    assert all(limit > value for limit, _ in quotes(books[number], GENERAL_NAME, "sells"))
    # ほかの層が買わない月: 値段は値踏みより上がらず、手放す分はみな同じ層が引き受ける
    set_spare(game, island, ENGINEERS, 0)
    set_spare(game, island, OWNERS, 0)
    run_month(island, ctx)
    assert rec[stocks.VOLUME] == leaving and rec[stocks.PRICE] >= 1000
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    set_spare(game, island, GENERAL, -300_000)
    books = one_book(island, number)
    household_orders(island, ctx, books)
    sells = [q for q in books[number].sells if q.holder == GENERAL_NAME]
    assert sells[0].limit is None and books[number].turnover == {}


def test_the_layer_takes_over_only_what_the_book_did_not_sell(game, base, switch):  # noqa: F811
    """同じ層の引き受けは、手放す株のうち板で売れなかった分だけ（同じ層の買いとかみ合った分と、
    ほかの持ち手へ売れた分を引く）。板の買いは層の純増分だけで、手放された株を買い直す分は入れない
    （ほかの売り手の株を買ったうえに引き受けもして、持ちたい株数を超えることがない）。"""
    island, ctx, number, rec, count = turnover_market(game, base, switch)
    config = game.config
    venue = stocks.exchange(island, config)
    set_spare(game, island, GENERAL, 4_000_000)
    value = general_value(island, config, number)
    book = Book(number, 1000, 2000, turnover={GENERAL_NAME: (40, value, True)})

    def taken(**flows):
        return _turnover(island, ctx, venue, number, book, Settled(**flows))[0]

    assert taken() == 40  # 板で何も動かなかった: 全部を同じ層が引き受ける
    assert taken(sold={GENERAL_NAME: 15}) == 25  # ほかの層へ 15 売れた
    assert taken(inner={GENERAL_NAME: 15}) == 25  # 同じ層の買い（純増分）と 15 かみ合った
    assert taken(sold={GENERAL_NAME: 30}, inner={GENERAL_NAME: 10}) == 0
    # 板の買い: 持ちたい株数がちょうど今の持ち株の層は、手放す人がいても買いを出さない
    prices = stocks.price_steps(1000, 800, 1200, 4)
    held = 10_000
    budget = 34_000_000  # 値段 1000 で持ちたい株数がちょうど 10,000（割安の度合い 100 ÷ 440）
    orders = stocks.buy_steps(budget, 1100, held, prices, 0.6)
    assert all(limit < 1000 for limit, _ in orders)
    # 値踏みより高い値段の銘柄で板に出さない月（公募など）: 値踏みより高い段の売りは、持ち株の
    # 全部から数える（手放す分を抜かない）
    island, ctx, number, rec, count = turnover_market(game, base, switch, value=900)
    leaving = count * to_basis(config.get("stocks.turnover")) // 10_000

    def step_sells(offering):
        books = one_book(island, number)
        books[number].offering = offering
        household_orders(island, ctx, books)
        value = general_value(island, config, number)
        steps = [q for q in books[number].sells if q.holder == GENERAL_NAME and q.limit > value]
        return sum(q.quantity for q in steps), books[number].turnover[GENERAL_NAME]

    on_book, noted = step_sells(0)
    off_book, kept = step_sells(100)
    assert noted[2] and not kept[2] and noted[0] == kept[0] == leaving
    assert stocks.sell_steps(900, count, [1000, 1200], 0.6)  # この値段の段で売りが出る形
    assert off_book > on_book > 0
