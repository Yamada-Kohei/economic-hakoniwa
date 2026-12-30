"""証券取引所・上場・月 1 回の売り買いの土台（株式市場の段 1 の 1b。設計書 16 SM-04〜10・25。
economy/stocks.py と modules/stocks）。

切り替えが切なら何もしない。入なら、条件のそろった市場経済の島に民間の取引所が開き、条件を満たす
企業が要るときに上場し、月に 1 回の板寄せで株と代金と手数料が動く。
"""

from __future__ import annotations

import copy
import math

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    OWNERS,
    Payer,
    books,
    dismissal,
    facility_entity,
    funds,
    household,
    shares,
    stocks,
)
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy.households import living_keep, owners_spare
from hakoniwa_core.market import auction
from hakoniwa_core.modules.accounts import Accounts
from hakoniwa_core.modules.companies import FirmsFunds
from hakoniwa_core.modules.stocks import (
    SOURCES,
    Book,
    Plan,
    Quote,
    Stocks,
    clear_book,
    exchange_entry,
    make_plan,
    pick_listings,
)
from hakoniwa_core.state import OWNER_PRIVATE, ZONE_OFFICE
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.units import to_basis
from tests.core.test_balance_round7 import BASE_TURNS, market_island
from tests.core.test_balance_round7 import game as game  # noqa: F401
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_phase3_3 import run_checked

OWNERS_NAME = household(OWNERS)
GENERAL_NAME = household(GENERAL)
ENGINEERS_NAME = household(ENGINEERS)


@pytest.fixture(scope="module")
def base(game):  # noqa: F811
    """株式市場のまだない 6 島（切り替えを切にして BASE_TURNS ターン回した世界）。試験ごとに写す。
    株の試験は、取引所も上場企業もない所から始めて、1 つずつ組み立てて確かめる。"""
    settings = game.config.get("stocks")
    before = settings["enabled"]
    settings["enabled"] = False
    try:
        world = generate_world(1, 6, game.config, game.defs)
        run_checked(game, world, BASE_TURNS)
    finally:
        settings["enabled"] = before
    return world


@pytest.fixture(autouse=True)
def no_household_orders(monkeypatch):
    """この試験は取引所・上場・板寄せの土台だけを見るので、家計の層の注文（1c。
    tests/core/test_stocks_households.py）は外す。"""
    import hakoniwa_core.modules.stocks as module

    monkeypatch.setattr(module, "SOURCES", [])
    monkeypatch.setitem(globals(), "SOURCES", module.SOURCES)


@pytest.fixture
def switch(game, monkeypatch):  # noqa: F811
    """株式市場を入にし、試験の島で条件がそろうように大きさの線を下げる。上場を続ける料金は、
    お金の動きを 1 つずつ確かめる試験のじゃまにならないよう 0 にする（料金の試験だけが戻す）。"""

    def turn_on(**values) -> None:
        settings = game.config.get("stocks")
        monkeypatch.setitem(settings, "enabled", True)
        monkeypatch.setitem(settings, "listing_wage_years", 1)
        monkeypatch.setitem(settings, "annual_fee", 0)
        for key, value in values.items():
            monkeypatch.setitem(settings, key, value)

    return turn_on


def island_of(world, economy):
    for i in world.island_ids():
        island = world.islands[i]
        if island.has_economy and island.regime.get("economy") == economy:
            return island
    raise AssertionError(economy)


def ready_firms(game, island, turn, count=3):  # noqa: F811
    """純資産の大きい民営の企業 count 社に、黒字の利益の記録を付ける（上場の条件を満たす）。"""
    worths = co.net_worths(island)
    months = game.config.get("stocks.listing_profit_turns")
    found = []
    for number in sorted(worths, key=lambda n: (-worths[n], n)):
        rec = co.record(island, number)
        if not co.established(island, game.config, number, turn):
            continue
        if not any(f.built for f in co.members(island, number)) or worths[number] <= 0:
            continue
        rec[stocks.EARNINGS] = [max(1, worths[number] // 120)] * months
        found.append(number)
        if len(found) == count:
            break
    assert len(found) == count
    return found


def give(island, name, amount):
    """試験のために name の預金を amount にする（足す分は一般の層の預金から、減らす分は国庫へ）。"""
    have = ledger.money(island, name)
    if have < amount:
        assert name != GENERAL_NAME and ledger.money(island, GENERAL_NAME) >= amount - have
        ledger.pay(island, GENERAL_NAME, name, amount - have, "grant")
    elif have > amount:
        ledger.pay(island, name, ledger.GOV, have - amount, "subsidy")


def can_list(island, number):
    """企業 number に、上場の料金を払えるだけの預金を持たせる（払えない企業は上場しない）。"""
    firm = co.entity(number)
    give(island, firm, max(ledger.money(island, firm), 1_000_000))


def fund_owners(game, island, amount):  # noqa: F811
    """資本家階級が暮らしの分を残して amount を出せるようにする。"""
    payer = Payer(OWNERS_NAME)
    for _ in range(5):  # 暮らしの分は預金の額でも少し動くので、届くまで足す
        keep = living_keep(island, game.defs, game.config)
        short = amount + keep - funds.available(island, payer)
        if short <= 0:
            break
        give(island, OWNERS_NAME, ledger.money(island, OWNERS_NAME) + short)
    assert owners_spare(island, game.defs, game.config) >= amount


def opened(game, base, switch, **values):  # noqa: F811
    """取引所が開いて職員のいる市場経済の島（上場の条件を満たす企業が 3 社）。"""
    switch(**values)
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "stocks")
    firms = ready_firms(game, island, ctx.turn)
    fund_owners(game, island, 2 * stocks.exchange_capital(island, game.defs, game.config))
    venue = exchange_entry(island, ctx)
    assert venue is not None
    venue.workers = 4
    return world, island, ctx, firms, venue


# --- 切り替え ---------------------------------------------------------------------


def test_switched_off_the_stage_and_the_entry_do_nothing(game, base, monkeypatch):  # noqa: F811
    """切り替えが切の間は、取引所は開かず、段は島に何も書かない（SM-25）。"""
    monkeypatch.setitem(game.config.get("stocks"), "enabled", False)
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "stocks")
    ready_firms(game, island, ctx.turn)
    island.scratch.pop("market_clearing", None)  # 写しと等しく比べられない物（株と関わりがない）
    before = copy.deepcopy(island)
    assert exchange_entry(island, ctx) is None
    stage = Stocks()
    request = stage.collect(island, ctx)
    assert request is None
    assert stage.resolve({island.id: request}, ctx) == {}
    stage.apply(island, None, ctx)
    assert island == before


# --- 証券取引所 -------------------------------------------------------------------


def test_private_exchange_opens_when_enough_firms_could_list(game, base, switch):  # noqa: F811
    switch()
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "entry_exit")
    config, defs = game.config, game.defs
    assert stocks.entry_block(island, defs, config, ctx.turn) == "few_firms"
    ready_firms(game, island, ctx.turn, count=2)
    assert stocks.entry_block(island, defs, config, ctx.turn) == "few_firms"
    ready_firms(game, island, ctx.turn, count=3)
    give(island, OWNERS_NAME, 0)
    assert stocks.entry_block(island, defs, config, ctx.turn) == "owners_short"
    capital = stocks.exchange_capital(island, defs, config)
    fund_owners(game, island, capital)
    money = ledger.money(island, OWNERS_NAME)
    open_books(island)
    venue = exchange_entry(island, ctx)
    assert venue is not None and venue.built and venue.owner == OWNER_PRIVATE
    assert island.tile(venue.x, venue.y).zone == ZONE_OFFICE
    assert ledger.money(island, facility_entity(venue.id)) == capital
    assert ledger.money(island, OWNERS_NAME) == money - capital
    # 島に 1 つ
    assert stocks.entry_block(island, defs, config, ctx.turn) == "exists"
    assert exchange_entry(island, ctx) is None
    books_ok(game, island)
    # 職員がいる月だけ動く（SM-05）
    assert not stocks.exchange_open(island, defs, config, ctx.turn)
    venue.workers = 1
    assert stocks.exchange_open(island, defs, config, ctx.turn)
    venue.economy["closing"] = ctx.turn
    assert not stocks.exchange_open(island, defs, config, ctx.turn)


def test_no_exchange_in_a_planned_economy_and_license_in_a_mixed_one(game, base, switch):  # noqa: F811
    switch()
    world = copy.deepcopy(base)
    ctx = context(game, world, "entry_exit")
    planned = island_of(world, "planned")
    assert stocks.entry_block(planned, game.defs, game.config, ctx.turn) == "regime"
    assert exchange_entry(planned, ctx) is None
    mixed = island_of(world, "mixed")
    ready_firms(game, mixed, ctx.turn)
    fund_owners(game, mixed, stocks.exchange_capital(mixed, game.defs, game.config))
    assert stocks.entry_block(mixed, game.defs, game.config, ctx.turn) == "license"
    stocks.state_of(mixed)[stocks.LICENSE] = True
    assert exchange_entry(mixed, ctx) is not None
    assert stocks.LICENSE not in stocks.state_of(mixed)


def test_exchange_hires_by_its_fee_income_and_leaves_when_it_cannot_pay(game, base, switch):  # noqa: F811
    world, island, ctx, firms, venue = opened(game, base, switch)
    config, defs = game.config, game.defs
    full = fac.workers_of(defs, venue)
    # 手数料の収入がなければ下限の人数（少なくとも 1 人）、賃金を全部払える収入があれば定義の人数
    least = max(1, math.ceil(full * config.get("stocks.staff_floor")))
    assert 1 <= least < full // 2
    assert stocks.staff_wanted(island, config, defs, venue) == least
    wages = stocks.exchange_capital(island, defs, config) // config.get(
        "stocks.exchange_capital_turns"
    )
    stocks.record_fees(venue, wages * 2)
    assert stocks.staff_wanted(island, config, defs, venue) == full
    stocks.record_fees(venue, 0)
    assert stocks.staff_wanted(island, config, defs, venue) == full
    # 収入で賃金を払える人数は切り捨て（切り上げると、賃金が収入をわずかに超え続ける）
    venue.economy[stocks.FEES] = [wages // 2]
    assert stocks.staff_wanted(island, config, defs, venue) == full // 2
    venue.economy[stocks.FEES] = [wages // 2 - wages // full // 2]
    assert stocks.staff_wanted(island, config, defs, venue) == full // 2 - 1
    venue.economy[stocks.FEES] = [wages // full // 2]  # 1 人分に届かなくても下限の人数
    assert stocks.staff_wanted(island, config, defs, venue) == least
    # 手数料（この月の記録）で賃金を払えない月が続けば撤退
    limit = config.get("stocks.exchange_exit_turns")
    venue.economy[stocks.FEES] = [0]
    for month in range(limit):
        island.scratch.pop("flows", None)
        books.add(island, venue.id, books.WAGES, 1000)
        assert stocks.exit_signal(island, config, defs, venue, ctx.turn) is (month == limit - 1)
    venue.economy["loss_streak"] = 0
    stocks.record_fees(venue, 5000)
    assert stocks.exit_signal(island, config, defs, venue, ctx.turn) is False
    assert venue.economy["loss_streak"] == 0


def test_an_exchange_without_any_staff_does_not_stay_forever(game, base, switch):  # noqa: F811
    """職員が 1 人もいない取引所は、賃金が 0 でも「払えている」とは数えない: 1 人を雇うお金が
    なければすぐ撤退し、お金はあっても人のいない月が続けば撤退する（動かないまま残り続けない）。"""
    world, island, ctx, firms, venue = opened(game, base, switch)
    config, defs = game.config, game.defs
    name = facility_entity(venue.id)
    one = stocks.staff_cost(island, config, defs, venue)
    wage = venue.economy.get("wage") or stocks.wage_of(island, config)
    assert one > wage  # 雇うときは、技術者の賃金の高い分もならして取り置く
    venue.workers = 0
    venue.economy[stocks.FEES] = [0]
    island.scratch.pop("flows", None)
    # 一般の賃金は払えるが、1 人を雇う取り置きに届かない: 雇えないまま固まらずに撤退する
    give(island, name, one - 1)
    assert ledger.money(island, name) >= wage
    assert stocks.exit_signal(island, config, defs, venue, ctx.turn) is True
    # 雇うお金はあるのに人がいない月（人手不足）は、赤字の月と同じに数える
    venue.economy["loss_streak"] = 0
    give(island, name, one)
    limit = config.get("stocks.exchange_exit_turns")
    for month in range(limit):
        assert stocks.exit_signal(island, config, defs, venue, ctx.turn) is (month == limit - 1)
    # 災害などで止まっている月は数えない
    venue.economy["loss_streak"] = 0
    venue.ext["halted_until"] = ctx.turn
    assert stocks.exit_signal(island, config, defs, venue, ctx.turn) is False
    assert venue.economy["loss_streak"] == 0


def test_the_exchange_is_outside_the_dismissal_rules(game, base, switch):  # noqa: F811
    """取引所は手数料の収入に合わせて職員を増やし減らす（銀行と同じ）。解雇の決まりの割合の上限と
    手当にはかけない（かけると、売り買いの多い時期に増えた職員を減らせず、手当で撤退する）。"""
    world, island, ctx, firms, venue = opened(game, base, switch)
    assert not dismissal.covered(island, game.defs, game.config, venue, ctx.turn)
    factory = next(f for f in island.facilities if f.built and f.workers and f.kind == "steel_mill")
    assert dismissal.covered(island, game.defs, game.config, factory, ctx.turn)


def test_the_firm_that_owns_the_exchange_pays_itself_no_fee(game, base, switch):  # noqa: F811
    """取引所を持つ企業が自分の取引所に払う料金は取らない（企業の中でお金が回るだけ。手数料の収入の
    記録に入れると、職員の数と撤退の判定がありもしない収入で決まる）。"""
    world, island, ctx, firms, venue = opened(game, base, switch)
    config = game.config
    owner = firms[1]
    venue.economy[co.FIRM] = owner  # 取引所はこの企業の施設
    assert co.firm_of(venue) == owner
    give(island, co.entity(owner), 50_000)
    before = ledger.money(island, co.entity(owner))
    assert stocks.charge(island, config, venue, co.entity(owner), 1000) == 0
    assert ledger.money(island, co.entity(owner)) == before
    assert books.LATE not in venue.economy
    other = co.entity(firms[0])
    give(island, other, 50_000)
    assert stocks.charge(island, config, venue, other, 1000) == 1000


# --- 上場 -------------------------------------------------------------------------


def test_listing_needs_profit_size_and_track_record(game, base, switch):  # noqa: F811
    switch()
    world = copy.deepcopy(base)
    island = market_island(world)
    ctx = context(game, world, "stocks")
    config = game.config
    number = ready_firms(game, island, ctx.turn, count=1)[0]
    rec = co.record(island, number)
    worth = co.net_worths(island)[number]
    assert stocks.meets_listing(island, config, number, ctx.turn, worth)
    assert stocks.candidates(island, config, ctx.turn) == [number]
    # 赤字・記録が短い・小さい・できたばかり・もう上場している
    good = list(rec[stocks.EARNINGS])
    rec[stocks.EARNINGS] = [-x for x in good]
    assert not stocks.meets_listing(island, config, number, ctx.turn, worth)
    rec[stocks.EARNINGS] = good[:-1]
    assert not stocks.meets_listing(island, config, number, ctx.turn, worth)
    rec[stocks.EARNINGS] = good
    wage = stocks.wage_of(island, config)
    assert not stocks.meets_listing(island, config, number, ctx.turn, wage * 12 - 1)
    founded = rec[co.FOUNDED]
    rec[co.FOUNDED] = ctx.turn - 1
    assert not stocks.meets_listing(island, config, number, ctx.turn, worth)
    rec[co.FOUNDED] = founded
    # 1 株の純資産が小さすぎる（値段の刻みが粗すぎる株は上場させない）
    floor = shares.issued(rec) * config.get("stocks.listing_share_worth")
    assert floor > 0 and stocks.wage_of(island, config) * 12 <= floor - 1
    assert not stocks.meets_listing(island, config, number, ctx.turn, floor - 1)
    assert stocks.meets_listing(island, config, number, ctx.turn, floor)
    rec[shares.LISTED] = ctx.turn
    assert not stocks.meets_listing(island, config, number, ctx.turn, worth)


def test_fair_value_follows_profit_and_the_deposit_rate(game, base, switch):  # noqa: F811
    """値踏みは 1 株の年の利益 ÷（預金の金利 + 上乗せ）。金利が上がると下がり、赤字なら純資産の
    下限（SM-12）。"""
    switch()
    world = copy.deepcopy(base)
    island = market_island(world)
    config = game.config
    number = ready_firms(game, island, world.turn + 1, count=1)[0]
    rec = co.record(island, number)
    worth = co.net_worths(island)[number]
    count = shares.issued(rec)
    rate = stocks.deposit_rate(island)
    earned = stocks.annual_earnings(rec)
    assert earned == sum(rec[stocks.EARNINGS]) * 12 / len(rec[stocks.EARNINGS])
    floor = int(config.get("stocks.asset_floor") * worth / count)
    value = stocks.fair_value(island, config, number, 0.05, worth)
    assert value == max(1, int(max(earned / (rate + 0.05) / count, floor)))
    assert stocks.fair_value(island, config, number, 0.10, worth) <= value
    rec[stocks.EARNINGS] = [-1000] * 12
    assert stocks.fair_value(island, config, number, 0.05, worth) == max(1, floor)


def test_firms_list_when_they_need_money_or_owners_run_short(game, base, switch):  # noqa: F811
    world, island, ctx, firms, venue = opened(game, base, switch)
    # 資本家階級に余裕があり、お金が要る印もなければ、条件を満たしても上場しない（SM-06）
    assert pick_listings(island, ctx) == []
    # 上場の料金を払えない企業は上場しないので、払えるだけの預金を持たせて確かめ、元の額に戻す
    # （住宅の会社の預金は、建てる月や直す月に 0 になる）
    wants, held = co.entity(firms[2]), ledger.money(island, co.entity(firms[2]))
    give(island, wants, 1_000_000)
    co.record(island, firms[2])[stocks.WANTS] = ctx.turn
    assert pick_listings(island, ctx) == [firms[2]]
    give(island, wants, held)
    # 資本家階級の預金が暮らしの分を割ると、純資産の大きい企業から 1 か月に 1 社
    can_list(island, firms[0])
    give(island, OWNERS_NAME, 0)
    co.record(island, firms[2]).pop(stocks.WANTS)
    assert pick_listings(island, ctx) == [firms[0]]

    number = firms[0]
    rec = co.record(island, number)
    par = game.config.get("stocks.par")
    rec[shares.SHARES], rec[shares.ISSUED] = {OWNERS_NAME: 10, GENERAL_NAME: 30}, 40
    give(island, co.entity(number), max(ledger.money(island, co.entity(number)), 5_000_000))
    open_books(island)
    stage = Stocks()
    plan = stage.collect(island, ctx)
    book = plan.books[number]
    assert book.listing and book.times > 1 and book.reference <= par
    share = game.config.get("stocks.ipo_float")
    offered = {GENERAL_NAME: 0, OWNERS_NAME: 0}
    for q in book.sells:  # 基準の値段から下へ、段に分けて売り出す（基準の値段でぜんぶ）
        offered[q.holder] += q.quantity
        assert book.reference * (1 - game.config.get("stocks.ipo_discount")) < q.limit
        assert q.limit <= book.reference
    assert offered == {
        GENERAL_NAME: int(30 * book.times * share),
        OWNERS_NAME: int(10 * book.times * share),
    }
    assert max(q.limit for q in book.sells) == book.reference
    cash = ledger.money(island, facility_entity(venue.id))
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    # 上場した。買い手がいないので株は動かず、値段は基準のまま。株は等しく分けた
    assert rec[shares.LISTED] == ctx.turn and rec[stocks.PRICE] == book.reference
    assert shares.register(rec) == {OWNERS_NAME: 10 * book.times, GENERAL_NAME: 30 * book.times}
    fee = int(book.reference * shares.issued(rec) * game.config.get("stocks.listing_fee"))
    assert ledger.money(island, facility_entity(venue.id)) == cash + fee
    assert island.stats["stocks.listed"] == 1 and island.stats["stocks.fees"] == fee
    assert island.stats["stocks.market_cap"] == book.reference * shares.issued(rec)
    assert [e.kind for e in island.log if e.kind == "stock_listed"] == ["stock_listed"]
    assert shares.problems(island) == []
    books_ok(game, island)


# --- 月 1 回の売り買い ---------------------------------------------------------------


def listed_firm(game, base, switch, **values):  # noqa: F811
    """上場した企業が 1 社ある島。資本家階級が全部の株を持ち、値段は 1 株 1000。"""
    world, island, ctx, firms, venue = opened(game, base, switch, **values)
    number = firms[0]
    rec = co.record(island, number)
    rec[shares.LISTED] = ctx.turn - 1
    rec[stocks.PRICE] = 1000
    return world, island, ctx, number, venue


def run_month(island, ctx, number, buys, sells):
    """手で作った注文で、この月の板寄せと受け渡しをする。"""
    stage = Stocks()
    plan = stage.collect(island, ctx)
    plan.books[number].buys.extend(buys)
    plan.books[number].sells.extend(sells)
    result = stage.resolve({island.id: plan}, ctx)[island.id]
    stage.apply(island, result, ctx)
    return result[1][number]


def test_monthly_auction_moves_shares_cash_and_fees(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    config = game.config
    held = shares.held(rec, OWNERS_NAME)
    sell = min(held, 5000)
    owners, general = ledger.money(island, OWNERS_NAME), ledger.money(island, GENERAL_NAME)
    cash = ledger.money(island, facility_entity(venue.id))
    paid = shares.paid_in(island, number)[OWNERS_NAME]
    open_books(island)
    outcome = run_month(
        island,
        ctx,
        number,
        [Quote(GENERAL_NAME, sell // 2, 1100), Quote(GENERAL_NAME, sell, 900)],
        [Quote(OWNERS_NAME, sell, 1050)],
    )
    # 売りの指値 1050 以上の買いは 1100 の注文だけ。値段はだれかの付け値
    assert outcome.volume == sell // 2 and outcome.price in (1050, 1100)
    amount = outcome.volume * outcome.price
    fee = int(amount * config.get("stocks.fee"))
    assert shares.held(rec, GENERAL_NAME) == outcome.volume
    assert shares.held(rec, OWNERS_NAME) == held - outcome.volume
    assert ledger.money(island, GENERAL_NAME) == general - amount - fee
    assert ledger.money(island, OWNERS_NAME) == owners + amount - fee
    assert ledger.money(island, facility_entity(venue.id)) == cash + 2 * fee
    # 帳簿の出資の勘定も株数の割合で移る
    moved = paid * outcome.volume // held
    assert shares.paid_in(island, number) == {OWNERS_NAME: paid - moved, GENERAL_NAME: moved}
    assert rec[stocks.PRICE] == outcome.price
    stats = island.stats
    assert stats["stocks.volume"] == outcome.volume and stats["stocks.turnover"] == amount
    assert stats["stocks.fees"] == 2 * fee and venue.economy[stocks.FEES] == [2 * fee]
    # 手数料は取引所の売上と家計の消費に載る（GDP の生産の側と支出の側）
    assert books.facility_items(island)[venue.id][books.SALES] == 2 * fee
    assert venue.economy[books.LATE] == {books.SALES: 2 * fee}
    assert shares.problems(island) == []
    books_ok(game, island)


def test_price_stays_in_the_band_and_a_quote_becomes_the_next_reference(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    top = int(1000 * (1 + game.config.get("stocks.band")))
    # 値幅の上端より高い買いは上端までの買いとして並び、売りの付け値で約定する
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, 10, 5000)], [Quote(OWNERS_NAME, 10, 1150)]
    )
    assert outcome.volume == 10 and outcome.price == 1150
    # 売りの付け値が値幅の外なら約定せず、気配は値幅の上端で止まる
    rec[stocks.PRICE] = 1000
    held = dict(shares.register(rec))
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, 10, 5000)], [Quote(OWNERS_NAME, 10, 1500)]
    )
    assert outcome.volume == 0 and rec[stocks.PRICE] == top
    # かみ合わず、売りと買いの指値が前の月の値段をはさんでいれば、値段は動かない
    rec[stocks.PRICE] = 1000
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, 10, 900)], [Quote(OWNERS_NAME, 10, 1100)]
    )
    assert outcome.volume == 0 and outcome.price == 1000 and rec[stocks.PRICE] == 1000
    # 前の月の値段より高い買いの指値に売る人がいなければ、気配はその買いの指値（次の月の基準）
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, 10, 1040)], [Quote(OWNERS_NAME, 10, 1100)]
    )
    assert outcome.volume == 0 and rec[stocks.PRICE] == 1040
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 1060)], [])
    assert outcome.volume == 0 and rec[stocks.PRICE] == 1060
    # 前の月の値段より安い売りの指値に買う人がいなければ、気配はその売りの指値
    outcome = run_month(
        island, ctx, number, [Quote(GENERAL_NAME, 10, 900)], [Quote(OWNERS_NAME, 10, 1010)]
    )
    assert outcome.volume == 0 and rec[stocks.PRICE] == 1010
    assert shares.register(rec) == held
    # 指値のない売り（いくらでもよいから売りたい注文）だけでは値段は動かない
    outcome = run_month(island, ctx, number, [], [Quote(OWNERS_NAME, 10)])
    assert outcome.volume == 0 and rec[stocks.PRICE] == 1010
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 5)], [Quote(OWNERS_NAME, 10)])
    assert rec[stocks.PRICE] == 1010 and shares.register(rec) == held


def test_a_very_low_price_can_still_move_a_tick_each_way(game, base, switch):  # noqa: F811
    """値段が 1〜4 の株も、月に 1 刻みは上にも下にも動ける（整数の切り捨てで ±20% の値幅が 1 刻みに
    満たないと、下がるだけで上がれなくなる。SM-09）。値幅が 1 刻み以上ある株は今までどおり。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    narrow = to_basis(config.get("stocks.band"))
    assert [stocks.tick_width(p, narrow) for p in (5, 6, 1000)] == [narrow] * 3
    for price in (1, 2, 3, 4):
        low, high = auction.band(price, stocks.tick_width(price, narrow))
        assert high == price + 1 and low <= max(1, price - 1)
    stage = Stocks()
    rec[stocks.QUOTED] = ctx.turn - 1
    for price in (1, 2, 4):
        rec[stocks.PRICE] = price
        assert stage.collect(island, ctx).books[number].width == stocks.tick_width(price, narrow)
        outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 5000)], [])
        assert outcome.volume == 0 and rec[stocks.PRICE] == price + 1  # 買いの気配で 1 刻み上がる
        rec[stocks.QUOTED] = ctx.turn - 1


def test_a_price_that_missed_months_moves_in_a_wider_band(game, base, switch):  # noqa: F811
    """値段の付かない月をはさんだ銘柄（取引所が閉じていた・動かなかった）は、次に値段が付く月だけ、
    休んだ月の分だけ広い値幅（その間に利益や金利が変わっている。上限は上場の月の値幅。SM-09）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    config = game.config
    rec = co.record(island, number)
    narrow, wide = to_basis(config.get("stocks.band")), to_basis(config.get("stocks.ipo_band"))
    assert narrow * 2 < wide < narrow * 3
    stage = Stocks()
    # 値段の付いた月の記録がない企業（この欄ができる前からの上場企業）は今までどおり
    assert stocks.QUOTED not in rec
    assert stage.collect(island, ctx).books[number].width == narrow
    # 取引所が動いた月に、値段の付いた月を残す
    run_month(island, ctx, number, [], [])
    assert rec[stocks.QUOTED] == ctx.turn
    # 前の月に値段が付いていれば、いつもの値幅
    rec[stocks.QUOTED] = ctx.turn - 1
    assert stage.collect(island, ctx).books[number].width == narrow
    # 1 か月はさめば 2 か月分の値幅（開いていれば動けた幅を超えない）。気配はその上端まで動ける
    rec[stocks.QUOTED] = ctx.turn - 2
    assert stage.collect(island, ctx).books[number].width == narrow * 2
    rec[stocks.PRICE] = 1000
    outcome = run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 5000)], [])
    assert outcome.volume == 0
    assert rec[stocks.PRICE] == int(1000 * (1 + 2 * config.get("stocks.band")))
    # 長く閉じていた後は、上場の月の値幅まで
    for months in (3, 24):
        rec[stocks.QUOTED] = ctx.turn - months
        assert stage.collect(island, ctx).books[number].width == wide
    # 取引所が動かない月は、値段の付いた月を進めない
    rec[stocks.QUOTED] = ctx.turn - 1
    venue.workers = 0
    stage.apply(island, stage.resolve({island.id: stage.collect(island, ctx)}, ctx)[island.id], ctx)
    assert rec[stocks.QUOTED] == ctx.turn - 1
    # 上場をやめたら消す
    stocks.delist(rec)
    assert stocks.QUOTED not in rec


def test_a_buyer_never_pays_more_than_it_has(game, base, switch):  # noqa: F811
    """払えない約定は作らない（SM-10）。注文が手元を超えていたら、払える株数までに切る。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    give(island, GENERAL_NAME, 10_000)
    open_books(island)
    run_month(island, ctx, number, [Quote(GENERAL_NAME, 100, 1000)], [Quote(OWNERS_NAME, 100)])
    got = shares.held(rec, GENERAL_NAME)
    assert got == 9  # 9 株 × 1000 + 手数料 45
    assert ledger.money(island, GENERAL_NAME) == 10_000 - 9000 - 45
    assert shares.problems(island) == []
    books_ok(game, island)


def test_no_trading_while_the_exchange_is_not_working(game, base, switch):  # noqa: F811
    """取引所が動いていない月は、売り買いも上場もなく、値段は前の月のまま（SM-05）。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    give(island, OWNERS_NAME, 0)
    venue.workers = 0
    stage = Stocks()
    plan = stage.collect(island, ctx)
    assert plan == Plan(False)
    table = dict(shares.register(rec))
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert rec[stocks.PRICE] == 1000 and shares.register(rec) == table
    assert island.stats["stocks.open"] == 0 and island.stats["stocks.listed"] == 1
    assert len(stocks.listed(island)) == 1


def test_order_sources_add_to_the_books(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)

    def source(island, ctx, book_of):
        book_of[number].buys.append(Quote(GENERAL_NAME, 7, 1000))

    SOURCES.append(source)
    try:
        plan = make_plan(island, ctx)
    finally:
        SOURCES.remove(source)
    assert plan.books[number].buys == [Quote(GENERAL_NAME, 7, 1000)]
    assert clear_book(Book(number, 1000, 2000)).volume == 0


def test_listed_firms_leave_the_board_when_insolvent_or_without_facilities(  # noqa: F811
    game, base, switch, monkeypatch
):
    world, island, ctx, number, venue = listed_firm(game, base, switch, delist_turns=2)
    rec = co.record(island, number)
    table = dict(shares.register(rec))
    stage = Stocks()

    def month():
        plan = stage.collect(island, ctx)
        stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)

    real = co.net_worths
    monkeypatch.setattr(
        co, "net_worths", lambda isl, floor=True: {**real(isl), number: 0 if floor else -5}
    )
    month()
    assert shares.is_listed(rec) and rec[stocks.INSOLVENT] == 1
    month()
    assert not shares.is_listed(rec) and stocks.PRICE not in rec
    assert shares.register(rec) == table  # 株と株主は残る（SM-08）
    assert [e.args["reason"] for e in island.log if e.kind == "stock_delisted"] == [
        "delist_insolvent"
    ]
    # 建った施設がなくなった企業は、その月の売り買いの前に外す（板を作らず、買い手がいても動かない）
    monkeypatch.setattr(co, "net_worths", real)
    rec[shares.LISTED], rec[stocks.PRICE] = ctx.turn, 1000
    for f in co.members(island, number):
        f.built = False

    def buyer(island, ctx, book_of):
        if number in book_of:
            book_of[number].buys.append(Quote(GENERAL_NAME, 10, 1200))
            book_of[number].sells.append(Quote(OWNERS_NAME, 10, 900))

    SOURCES.append(buyer)
    try:
        general = ledger.money(island, GENERAL_NAME)
        assert number not in stage.collect(island, ctx).books
        month()
        assert not shares.is_listed(rec) and shares.register(rec) == table
        assert ledger.money(island, GENERAL_NAME) == general
        # 債務超過がこの月で決めた月数に届く企業も、売り買いの前に外す
        rec[shares.LISTED], rec[stocks.PRICE], rec[stocks.INSOLVENT] = ctx.turn, 1000, 1
        for f in co.members(island, number):
            f.built = True
        monkeypatch.setattr(
            co, "net_worths", lambda isl, floor=True: {**real(isl), number: 0 if floor else -5}
        )
        assert number not in stage.collect(island, ctx).books
        month()
        assert not shares.is_listed(rec) and ledger.money(island, GENERAL_NAME) == general
    finally:
        SOURCES.remove(buyer)


# --- 決算 -------------------------------------------------------------------------


def test_fees_reach_the_profit_of_the_next_month(game, base, switch):  # noqa: F811
    """段 stocks は決算の後なので、手数料の売上は次の月の決算で取引所の損益に入る。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    run_month(island, ctx, number, [Quote(GENERAL_NAME, 1000, 1000)], [Quote(OWNERS_NAME, 1000)])
    fee = venue.economy[books.LATE][books.SALES]
    assert fee == 2 * int(1000 * 1000 * game.config.get("stocks.fee"))
    island.scratch.clear()
    island.books.clear()
    Accounts().run_island(island, context(game, world, "accounts"))
    book = next(b for b in island.books if b.facility == venue.id)
    assert book.items[books.SALES] == fee
    assert books.LATE not in venue.economy


def test_a_fee_paid_by_a_firm_stays_with_that_firm(game, base, switch):  # noqa: F811
    """企業が払った手数料は、企業の記録にためて次の月の決算でその企業の施設の費用にする。払った月の
    後で施設が売りに出ても、ほかの企業には付かない。その月の帳簿（GDP）には、どちらの側にも載せない。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    give(island, co.entity(number), 500_000)
    open_books(island)
    flows = copy.deepcopy(books.facility_items(island))
    paid = stocks.charge(island, game.config, venue, co.entity(number), 20_000)
    assert paid == 20_000
    assert rec[books.LATE] == {books.PURCHASES: 20_000}
    assert venue.economy[books.LATE] == {books.SALES: 20_000}
    assert books.facility_items(island) == flows  # その月の帳簿には載せない
    books_ok(game, island)
    # 施設のない企業が払っても、帳簿の両側は合ったまま（どちらにも載らない）
    members = [f for f in co.members(island, number) if f.built]
    lead = min(members, key=lambda f: f.id)
    assert stocks.lead_facility(island, number) is lead
    # いちばん若い施設が閉鎖の途中なら、次の施設に付ける（売られてほかの企業の費用にならない）
    if len(members) > 1:
        lead.economy["closing"] = ctx.turn
        other = stocks.lead_facility(island, number)
        assert other is not None and other is not lead
        assert stocks.take_late(island) == {other.id: {books.PURCHASES: 20_000}}
    else:
        assert stocks.take_late(island) == {lead.id: {books.PURCHASES: 20_000}}
    assert books.LATE not in rec
    # 施設がなくなった企業の分は消える
    stocks.charge(island, game.config, venue, co.entity(number), 1_000)
    for f in co.members(island, number):
        f.built = False
    assert stocks.take_late(island) == {} and books.LATE not in rec


def test_the_firm_fee_enters_the_next_accounts(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    give(island, co.entity(number), 500_000)
    stocks.charge(island, game.config, venue, co.entity(number), 20_000)
    lead = stocks.lead_facility(island, number)
    island.scratch.clear()
    island.books.clear()
    plain = copy.deepcopy(island)
    del co.record(plain, number)[books.LATE]
    Accounts().run_island(island, context(game, world, "accounts"))
    Accounts().run_island(plain, context(game, world, "accounts"))
    with_fee = next(b for b in island.books if b.facility == lead.id).items
    without = next(b for b in plain.books if b.facility == lead.id).items
    assert with_fee.get(books.PURCHASES, 0) == without.get(books.PURCHASES, 0) + 20_000


def test_listed_firms_pay_the_exchange_every_month_to_stay_listed(game, base, switch):  # noqa: F811
    """上場企業は、上場を続ける料金（時価総額の年 stocks.annual_fee の 12 分の 1）を毎月、取引所に
    払う。売り買いのない月も取引所の収入になる（SM-04）。上場した月は払わない（上場の料金を払って
    いる）。取引所が動かない月も払わない。"""
    world, island, ctx, number, venue = listed_firm(game, base, switch, annual_fee=0.0012)
    config = game.config
    rec = co.record(island, number)
    firm, house = co.entity(number), facility_entity(venue.id)
    give(island, firm, 500_000)
    cap = stocks.market_cap(island, number)
    due = stocks.upkeep_fee(config, cap)
    assert due == cap * 12 // 10_000 // 12 and 0 < due < 500_000
    open_books(island)
    cash = ledger.money(island, house)
    run_month(island, ctx, number, [], [])
    assert ledger.money(island, firm) == 500_000 - due
    assert ledger.money(island, house) == cash + due
    assert island.stats["stocks.fees"] == due and venue.economy[stocks.FEES][-1] == due
    assert rec[books.LATE] == {books.PURCHASES: due}  # 企業の費用は次の月の決算へ
    assert venue.economy[books.LATE] == {books.SALES: due}
    books_ok(game, island)
    # 払えるだけ払う（預金のない企業からは取れない）
    give(island, firm, 0)
    run_month(island, ctx, number, [], [])
    assert ledger.money(island, firm) == 0 and island.stats["stocks.fees"] == 0
    # 上場した月は払わない
    give(island, firm, 500_000)
    rec[shares.LISTED] = ctx.turn
    run_month(island, ctx, number, [], [])
    assert ledger.money(island, firm) == 500_000
    # 取引所が動かない月（職員がいない）も払わない
    rec[shares.LISTED] = ctx.turn - 1
    venue.workers = 0
    stage = Stocks()
    stage.apply(island, stage.resolve({island.id: stage.collect(island, ctx)}, ctx)[island.id], ctx)
    assert ledger.money(island, firm) == 500_000 and island.stats["stocks.fees"] == 0


# --- 見直しで塞いだ穴（ネオン、掲示板 #8534） -----------------------------------------


def test_a_fill_that_cannot_settle_moves_nothing_and_leaves_the_price(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    table = dict(shares.register(rec))
    open_books(island)
    money = {h: ledger.money(island, h) for h in (OWNERS_NAME, GENERAL_NAME)}
    # 取引所で売り買いできない主体（担保で取った株を売る銀行は 1d）: 例外にせず、何も動かさない
    assert not stocks.can_trade(number, "bank:1") and not stocks.can_trade(
        number, co.entity(number)
    )
    assert stocks.can_trade(number, OWNERS_NAME) and stocks.can_trade(number, ledger.GOV)
    for buyer, seller in (("bank:1", OWNERS_NAME), (co.entity(number), OWNERS_NAME)):
        outcome = run_month(
            island, ctx, number, [Quote(buyer, 10, 1200)], [Quote(seller, 10, 1000)]
        )
        assert outcome.volume == 10
        assert shares.register(rec) == table and rec[stocks.PRICE] == 1000
        assert {h: ledger.money(island, h) for h in money} == money
    # お金のない買い手: 板寄せではかみ合うが受け渡せない。成り立たなかった値段を残さない
    give(island, ENGINEERS_NAME, 0)
    outcome = run_month(
        island, ctx, number, [Quote(ENGINEERS_NAME, 10, 1200)], [Quote(OWNERS_NAME, 10, 1100)]
    )
    assert outcome.volume == 10 and outcome.price != 1000
    assert shares.register(rec) == table and rec[stocks.PRICE] == 1000
    assert island.stats["stocks.volume"] == 0 and island.stats["stocks.fees"] == 0
    # かみ合わなかった月は気配が次の基準になる（SM-09）
    run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 900)], [Quote(OWNERS_NAME, 10, 1100)])
    assert rec[stocks.PRICE] == 1000 and island.stats["stocks.volume"] == 0
    run_month(island, ctx, number, [Quote(GENERAL_NAME, 10, 800)], [Quote(OWNERS_NAME, 10, 950)])
    assert rec[stocks.PRICE] == 950
    books_ok(game, island)


def test_a_buyer_can_spend_its_last_coin_when_the_fee_rounds_to_nothing(game, base, switch):  # noqa: F811
    world, island, ctx, number, venue = listed_firm(game, base, switch)
    rec = co.record(island, number)
    rec[stocks.PRICE] = 100
    give(island, ENGINEERS_NAME, 100)
    assert funds.available(island, Payer(ENGINEERS_NAME)) == 100
    # 代金 100 の手数料は切り捨てで 0。預金 100 でちょうど 1 株買える
    outcome = run_month(
        island, ctx, number, [Quote(ENGINEERS_NAME, 1, 100)], [Quote(OWNERS_NAME, 1, 100)]
    )
    assert outcome.volume == 1 and shares.held(rec, ENGINEERS_NAME) == 1
    assert ledger.money(island, ENGINEERS_NAME) == 0


def test_a_firm_that_cannot_pay_the_listing_fee_does_not_list(game, base, switch):  # noqa: F811
    world, island, ctx, firms, venue = opened(game, base, switch)
    give(island, OWNERS_NAME, 0)  # 資本家階級の預金が暮らしの分を割る → 上場のきっかけ
    first = pick_listings(island, ctx)
    assert len(first) == 1
    number = first[0]
    give(island, co.entity(number), 0)
    # 料金を払えない企業は飛ばし、次の企業が上場する
    second = pick_listings(island, ctx)
    assert second and second != first
    cash = ledger.money(island, facility_entity(venue.id))
    stage = Stocks()
    plan = stage.collect(island, ctx)
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert not shares.is_listed(co.record(island, number))
    listed = co.record(island, second[0])
    assert shares.is_listed(listed)
    fee = stocks.listing_fee(game.config, listed[stocks.PRICE] * shares.issued(listed))
    assert fee > 0 and ledger.money(island, facility_entity(venue.id)) == cash + fee


def test_this_months_profit_is_recorded_before_the_listing_review(game, base, switch):  # noqa: F811
    """連結の利益は企業の資金の段が記録する。同じ月の段 stocks の審査と初めの値段は、この月の利益
    まで見る（この月に大きな赤字を出した企業は上場しない）。"""
    world, island, ctx, firms, venue = opened(game, base, switch)
    number = firms[0]
    rec = co.record(island, number)
    months = game.config.get("stocks.listing_profit_turns")
    before = list(rec[stocks.EARNINGS])
    assert number in stocks.candidates(island, game.config, ctx.turn)
    rec["profit"], rec["tax"] = -sum(before) - 1_000, 0
    stocks.record_earnings(island, game.config)
    assert rec[stocks.EARNINGS][-1] == -sum(before) - 1_000
    assert len(rec[stocks.EARNINGS]) == max(12, months)
    assert number not in stocks.candidates(island, game.config, ctx.turn)
    # 段 stocks はもう利益の記録を足さない
    kept = list(rec[stocks.EARNINGS])
    stage = Stocks()
    plan = stage.collect(island, ctx)
    stage.apply(island, stage.resolve({island.id: plan}, ctx)[island.id], ctx)
    assert rec[stocks.EARNINGS] == kept
    # 企業の資金の段が、連結の利益を数えた後に記録する
    world2 = copy.deepcopy(base)
    island2 = market_island(world2)
    FirmsFunds().run_island(island2, context(game, world2, "firms_funds"))
    recorded = [r for r in island2.economy.firms.values() if stocks.EARNINGS in r]
    assert recorded and all(
        r[stocks.EARNINGS][-1] == r["profit"] - r.get("tax", 0) for r in recorded
    )
