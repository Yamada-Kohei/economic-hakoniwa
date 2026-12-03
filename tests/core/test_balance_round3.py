"""バランス調整 回3: 食料の危機と崩れる速さ（飢えの蓄え・飢えた家計の買い上がり・賃金の遅配・倒産と
撤退の後の分け方）。"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    Payer,
    arrears,
    banks,
    facility_entity,
    household,
    receivership,
)
from hakoniwa_core.modules import failures
from hakoniwa_core.modules.firms import remove_facility
from hakoniwa_core.modules.market import (
    FoodMenu,
    gross_cost,
    hungry_ceiling,
    hungry_food_orders,
)
from hakoniwa_core.modules.population import (
    HUNGER,
    Population,
    hunger_deaths,
    hunger_step,
    subsistence_persons,
)
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.units import QUANTITY_SCALE, part
from tests.core.test_finance import context, island_of
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import warmed as warmed  # noqa: F401


def _private(island, workers=True, profitable=False):
    """動いている民営の施設（差し押さえ中・閉鎖の途中でなく、まだ未払いのないもの）。profitable なら
    黒字のものだけ（赤字や売れ残りの施設は、未払いとは別に人を減らすため）。"""
    return next(
        f
        for f in sorted(island.facilities, key=lambda f: f.id)
        if f.owner == OWNER_PRIVATE
        and f.built
        and (f.workers > 0 or not workers)
        and not arrears.total(island, facility_entity(f.id))
        and "foreclosed" not in f.economy
        and "closing" not in f.economy
        and f.kind not in ("bank", "services")  # 商業・サービス業は倒産しない（回4）
        and (
            not profitable
            or (f.economy.get("loss_streak", 0) == 0 and f.economy.get("ebitda", [0])[-1] > 0)
        )
    )


def _stock_inputs(game, world, island, f, months=4):
    """施設に months ターン分の原料（電力を除く）を持たせる。お金をなくした施設が原料を買えずに
    止まって人を減らすと、賃金の遅配の形が見えないため（W-186 回4 で、黒字の施設に選ばれた消費財
    工場が、商人の買いで値段の上がった木材を買えずに止まった）。"""
    power = game.config.get("power.good")
    for good, qty in fac.recipe_of(game.defs, f)["inputs"].items():
        if good != power:
            stock.add(f.stock, good, qty * months, world.turn, game.defs.goods)


# --- 飢えの蓄え -------------------------------------------------------------------------


def test_hunger_stock_builds_up_slowly_and_recovers(game):
    """半分しか食べられない月が続くと、飢えの蓄えは (d − tolerance) ÷ recovery に近づく。
    食べられれば戻る。"""
    settings = game.config.get("population.hunger")
    s = 0.0
    months = []
    for _ in range(36):
        s = hunger_step(s, 0.5, settings)
        months.append(s)
    limit = (0.5 - settings["tolerance"]) / settings["recovery"]
    assert months[-1] == pytest.approx(limit, rel=0.01)
    for _ in range(24):
        s = hunger_step(s, 0.0, settings)
    assert s == 0
    # 少しの不足（1割まで）は体が耐える
    assert hunger_step(0.0, settings["tolerance"], settings) == 0


def _starve(game, food, months):
    """食べられる割合 food の月が months 続いたときの、月ごとに亡くなる割合と、亡くなった人の
    割合。"""
    settings = game.config.get("population.hunger")
    ctx = SimpleNamespace(config=game.config)
    stock = endured = 0.0
    alive = 1.0
    rates = []
    for _ in range(months):
        stock = hunger_step(stock, 1 - food, settings)
        rate = hunger_deaths(stock, endured, ctx)
        endured = max(endured, stock)
        alive *= 1 - rate
        rates.append(rate)
    return rates, 1 - alive


def test_hunger_deaths_spread_over_months_weakest_first(game):
    """体の余力は人によって違うので、何も食べられなくても1か月で全員は亡くならず、弱った人から何か月
    かに分かれて亡くなる。半分食べられる半年ではほとんど亡くならない（オランダの飢餓の冬）。"""
    ctx = SimpleNamespace(config=game.config)
    rates, dead = _starve(game, 0.0, 4)
    assert rates[0] == 0  # 1か月では亡くならない（いちばん弱い人の余力 reserve_min）
    assert max(rates) < 0.8
    assert 0.5 < dead < 0.95  # 何も食べられなければ4か月で半分を超える
    rates, dead = _starve(game, 0.3, 6)
    assert 0.02 < rates[3] < 0.1  # 必要の3割（レニングラードの最悪の冬）の4か月目
    _, dead = _starve(game, 0.5, 6)
    assert dead < 0.01
    # 耐えた蓄えのままなら、新しく亡くなる人はいない（弱った人はもう亡くなっている）
    assert hunger_deaths(2.5, 2.5, ctx) == 0
    assert hunger_deaths(2.5, 0.0, ctx) > hunger_deaths(2.5, 2.0, ctx) > 0


def test_subsistence_farmers_do_not_starve_when_the_market_has_no_food(game, warmed):
    """村で自給の農業をしている人は、一般の層でも、市場の食料が足りないことでは飢えない。亡くなるのは
    市場で食料を買って食べている人から。"""
    world = copy.deepcopy(warmed)
    island = max(
        world.islands.values(),
        key=lambda i: sum(subsistence_persons(game.defs, i, t) for t in i.tiles if t.population),
    )
    own = sum(subsistence_persons(game.defs, island, t) for t in island.tiles if t.population)
    assert own > 0
    general = island.economy.households[GENERAL]
    general[HUNGER] = 3.5  # 何も食べられない月が何か月も続いた
    island.scratch["household_goods"] = {}  # このターンも市場で何も買えなかった
    persons = general["persons"]
    Population().run_island(island, context(game, world, "population"))
    starved = island.stats["layer.general.starved"]
    assert 0 < starved <= (persons - own) * 1.01  # マスに割り振るときの端数の分だけずれる


# --- 飢えた家計の買い上がり ------------------------------------------------------------------


def _menu():
    return FoodMenu(
        values={"grain": 1.0},
        nutritions={"grain": QUANTITY_SCALE},
        qualities={"grain": 0.0},
        unit={"grain": 100},
        limits={"grain": 100},
        rate=0,
        tax=0,
        elasticity=0.5,
    )


def _spent_at(orders, prices, menu):
    """財ごとに1つの値段 prices[g] で約定したとき（指値がその値段以上の段が約定）に払う額の合計。"""
    return sum(
        gross_cost(prices[g], q, menu.rate, menu.tax[g])
        for g, q, limit in orders
        if limit >= prices[g]
    )


def test_hungry_households_that_can_pay_bid_the_band_top_for_all_they_need(game):
    """飢えた家計は、食費の限りで要る量の全部を今の値段の値幅の上端で買えるなら、全部の段を上端で
    出す（W-285。前は「飢える前の値段」を基準にし、長い飢饉ではそれが今の値段よりずっと低く、お金の
    ある層まで要る量の半分しか買えなかった）。基準は今の上端なので、値段が上がれば指値も上がる。"""
    steps = game.config.get("household.hungry")["steps"]
    menu = _menu()
    need = 100 * QUANTITY_SCALE
    orders = hungry_food_orders(need, {"grain": need}, {"grain": need}, menu, 10**12, steps)
    assert [limit for _, _, limit in orders] == [100] * len(steps)
    assert sum(q for _, q, _ in orders) == need
    menu.limits["grain"] = 300
    raised = hungry_food_orders(need, {"grain": need}, {"grain": need}, menu, 10**12, steps)
    assert [limit for _, _, limit in raised] == [300] * len(steps)


def test_hungry_bids_drop_to_what_the_food_budget_can_pay(game):
    """食費の限りが上端で要る量を買う額に足りない家計は、要る量の全部を注文するが、段 j の指値を
    「上端 × 食費の限り ÷ (F_j × 上端で全部を買う額)」まで下げる（値段が上がるほど買える量が減り、
    お金の少ない層から締め出される）。どの1つの値段で約定しても払う額は食費の限りを超えず、取り置き
    （curve_cost）も超えない。"""
    from hakoniwa_core.modules.market import _hungry_cost

    steps = game.config.get("household.hungry")["steps"]
    menu = _menu()
    need = 100 * QUANTITY_SCALE
    budget = 5_000  # 上端（100）で要る量を買う額 10,000 の半分
    orders = hungry_food_orders(need, {"grain": need}, {"grain": need}, menu, budget, steps)
    limits = [limit for _, _, limit in orders]
    assert limits == sorted(limits, reverse=True) and limits[0] == 100  # 半分までは上端で払える
    assert limits[-1] == 50  # 全部なら半分の値段まで
    assert sum(q for _, q, _ in orders) == need
    for price in range(1, 101):
        assert _spent_at(orders, {"grain": price}, menu) <= budget
    assert 0 < _hungry_cost(orders, menu) <= budget
    assert hungry_food_orders(need, {}, {}, menu, 0, steps) == []


def test_hungry_households_short_of_money_spend_it_all_at_the_band(game):
    """今の値幅の上端でも要る量を買えない飢えた家計は、上端で約定したとき食費の限りいっぱいまで
    買える（W-280 の穴。食費の限り ÷ 上端で全部を買う額 の所に段を足す）。前は食費の限りが 6%
    足りないだけで要る量の 17% しか注文せず、食費の 8 割近くを残したまま飢えた。食費の限りが
    増えるほど、上端で買える量は減らない（崖がない）。"""
    steps = game.config.get("household.hungry")["steps"]
    menu = _menu()
    need = 100 * QUANTITY_SCALE
    whole = gross_cost(100, need, menu.rate, menu.tax["grain"])  # 値幅の上端で全部買う額

    def at_top(budget):
        orders = hungry_food_orders(need, {"grain": need}, {"grain": need}, menu, budget, steps)
        got = sum(q for _, q, limit in orders if limit >= 100)
        return got, _spent_at(orders, {"grain": 100}, menu), sum(q for _, q, _ in orders)

    # 6% 足りない: 上端で要る量の 9 割以上を買い、食費をほぼ使い切る。注文は要る量の全部
    got, spent, ordered = at_top(whole * 94 // 100)
    assert got >= need * 0.93 and ordered == need
    assert whole * 0.93 <= spent <= whole * 94 // 100
    # 半分しかなければ、上端で半分
    got, _, _ = at_top(whole // 2)
    assert need * 0.49 <= got <= need * 0.5
    budgets = [whole * k // 100 for k in (10, 30, 50, 80, 94, 99, 100, 101, 110, 150, 300, 2000)]
    tops = [at_top(b)[0] for b in budgets]
    assert tops == sorted(tops) and tops[-1] == need


def test_hungry_households_spend_the_budget_below_the_band_top_with_reach_ratios(game):
    """W-282: 上端で全部は買えない飢えた家計は、上端より安く約定すると、段の切れ目の間でお金が
    残った（上端の 9 割で約定すると食費の 1 割を残して飢えた）。reach_ratios を入れると、上端の
    その倍の値段で食費いっぱいになる所にも段を置くので、今の値段のあたりで約定しても食費をほぼ
    使い切る。どの値段でも食費の限りを超えない。"""
    steps = game.config.get("household.hungry")["steps"]
    ratios = tuple(game.config.get("household.hungry")["reach_ratios"])
    assert ratios == (0.95, 0.9, 0.85)  # 既定は入
    menu = _menu()
    need = 100 * QUANTITY_SCALE
    whole = gross_cost(100, need, menu.rate, menu.tax["grain"])
    budget = whole * 60 // 100
    shares = {"grain": need}
    off = hungry_food_orders(need, shares, shares, menu, budget, steps)
    on = hungry_food_orders(need, shares, shares, menu, budget, steps, ratios)
    at = {"grain": 90}
    assert _spent_at(off, at, menu) < budget * 0.92
    assert _spent_at(on, at, menu) >= budget * 0.97
    for price in range(1, 101):
        assert _spent_at(on, {"grain": price}, menu) <= budget
    assert sum(q for _, q, _ in on) == need


def test_hungry_ceiling_is_the_tag_where_the_asks_cover_what_the_hungry_buy():
    """飢えた家計の指値の上限は、売りを安い順に並べて飢えた家計の買う量に届く所の値札と、値幅の
    上端の高いほう（W-285）。量の少ない極端な値札が1つあるだけでは上がらない。"""
    top = 110
    # 島の売りで足りる: 上端のまま（高い値札が少しあっても上がらない）
    assert hungry_ceiling(top, [(100, 5000), (900, 10)], 4000) == (top, 100)
    # 島の売りが足りず、海外の商人（150）の分まで要る: 商人の値札まで
    assert hungry_ceiling(top, [(100, 1000), (150, 5000), (900, 10)], 4000) == (150, 150)
    # 全部の売りでも届かない: 一番高い値札まで
    assert hungry_ceiling(top, [(100, 1000), (150, 500)], 4000) == (150, 150)
    # 飢えた家計がいない・売りがない: 上端
    assert hungry_ceiling(top, [(150, 5000)], 0) == (top, None)
    assert hungry_ceiling(top, [], 4000) == (top, None)


def test_hungry_bids_over_several_foods_stay_within_the_budget_at_any_prices(game):
    """献立が複数の財でも、財ごとにどの値段で約定しても（財をまたいで違う値段でも）払う額の合計は
    食費の限りを超えない（W-285 の予算の守り）。"""
    from hakoniwa_core.modules.market import _hungry_cost

    steps = game.config.get("household.hungry")["steps"]
    menu = FoodMenu(
        values={"grain": 1.0, "fish": 1.5},
        nutritions={"grain": QUANTITY_SCALE, "fish": QUANTITY_SCALE},
        qualities={"grain": 0.0, "fish": 0.0},
        unit={"grain": 100, "fish": 150},
        limits={"grain": 100, "fish": 150},
        rate=40,
        tax=500,
        elasticity=0.5,
    )
    need = 100 * QUANTITY_SCALE
    half = need // 2
    shares = {"grain": half, "fish": half}
    for budget in (2_000, 6_000, 9_000, 10**9):
        orders = hungry_food_orders(need, shares, shares, menu, budget, steps)
        assert _hungry_cost(orders, menu) <= budget
        grain = sorted({lim for g, _, lim in orders if g == "grain"} | {1})
        fish = sorted({lim for g, _, lim in orders if g == "fish"} | {1})
        for p in grain:
            for q in fish:
                assert _spent_at(orders, {"grain": p, "fish": q}, menu) <= budget


# --- 賃金の遅配 ---------------------------------------------------------------------------


def test_unpaid_wages_stay_owed_and_are_paid_first_when_money_comes(game, warmed):
    """お金のない施設の働き手はすぐには辞めず、払われなかった賃金は未払い（施設の負債）として残る。
    お金が入ると、新しく雇う前に未払いを先に払う。

    売れ残りで操業を絞っている施設は、未払いとは別に人を減らすので、黒字の施設で見る（値幅を
    なくした後の世界の流れでは、最初の民営の施設が穀物の売れ残った農場になり、操業目標で人を
    減らした）。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = _private(island, profitable=True)
    entity = facility_entity(f.id)
    staff = f.workers
    owners = household(OWNERS)
    _stock_inputs(game, world, island, f)
    ledger.pay(island, entity, owners, ledger.money(island, entity), "equity_return")
    game.engine.run_turn(world)
    owed = arrears.total(island, entity)
    assert owed > 0
    assert f.economy["arrears_months"] == 1
    assert island.stats["arrears.workers"] > 0
    assert f.workers >= staff // 2  # 1か月目はほとんど辞めない
    held = arrears.owed(island, entity)
    # 未払いは働いた人の家計が持つ。そのターンに職を失った人は自分の分を持って失業者の層へ移る
    # （W-294。請求は人について回る）ので、失業者の層も持ち手になる（本人 OK 2026-11-19）
    # 層を移った人（資本家の層へ上がった人も）も自分の分を持ったまま移るので、持ち手は家計の層
    assert held and all(h.startswith("hh:") for h in held)
    # お金が入れば先に払う
    ledger.pay(island, owners, entity, 10 * owed, "capital_injection")
    before = ledger.money(island, household(GENERAL))
    from hakoniwa_core.modules.employment import settle_arrears

    settle_arrears(island)
    assert arrears.total(island, entity) == 0
    assert ledger.money(island, household(GENERAL)) > before


def test_workers_quit_little_by_little_while_wages_go_unpaid(game, warmed):
    """未払いが続く月数に応じて、少しずつ辞める（labor.arrears_quit × 月数）。

    赤字が続く施設は赤字のために人を減らす（未払いとは別の仕組み）ので、黒字の施設で見る。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = next(
        f
        for f in sorted(island.facilities, key=lambda f: f.id)
        if f.owner == OWNER_PRIVATE
        and f.built
        and f.workers >= 20  # 少しずつ辞めるのが見える人数（世界の歩みで小さな施設もある）
        and "foreclosed" not in f.economy
        and f.economy.get("loss_streak", 0) == 0
        and f.economy.get("ebitda", [0])[-1] > 0
    )
    entity = facility_entity(f.id)
    staff = []
    _stock_inputs(game, world, island, f, months=6)
    for _ in range(4):
        ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "equity_return")
        for loan in banks.loans_by_borrower(island, entity):  # 新しく借りられないようにする
            loan.arrears = 0
        game.engine.run_turn(world)
        if "foreclosed" in f.economy or f not in island.facilities:
            break
        staff.append(f.workers)
    assert len(staff) >= 2
    assert staff == sorted(staff, reverse=True)
    assert staff[-1] > 0


# --- 倒産と撤退の後の分け方 ---------------------------------------------------------------------


def test_foreclosure_money_goes_to_wages_then_taxes_then_lenders_by_share(game, warmed):
    """差し押さえた施設のお金は、未払い賃金 → 未払いの税 → 貸し手（貸した額の割合）の順に分け、
    余れば元の持ち主に返す。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "mixed")
    first, second = banks.active_banks(island)[:2]
    f = _private(island)
    entity = facility_entity(f.id)
    owners = household(OWNERS)
    general = household(GENERAL)
    ledger.pay(island, entity, owners, ledger.money(island, entity), "equity_return")
    seized = {
        "bank": first,
        "owner": owners,
        "claims": {
            arrears.WAGES: {general: 100_000},
            arrears.TAXES: 50_000,
            arrears.LOANS: {first: 300_000, second: 100_000},
        },
    }
    ledger.pay(island, owners, entity, 350_000, "capital_injection")
    money = {name: ledger.money(island, name) for name in (general, ledger.GOV, owners)}
    failures.distribute(island, entity, 350_000, seized, "foreclosure_sale")
    got = {name: ledger.money(island, name) - v for name, v in money.items()}
    tax = part(100_000, island.policy.income_tax)
    assert got[general] == 100_000 - tax
    assert got[ledger.GOV] == 50_000 + tax
    assert got[owners] == 0
    assert ledger.money(island, entity) == 0  # 残りの 200,000 は貸し手へ（3 対 1）
    claims = seized["claims"]
    assert claims[arrears.WAGES] == {} and claims[arrears.TAXES] == 0
    assert claims[arrears.LOANS] == {first: 150_000, second: 50_000}
    # 売れた代金の残りで貸し手に返しきり、余りは元の持ち主へ
    ledger.pay(island, owners, entity, 300_000, "capital_injection")
    before = ledger.money(island, owners)
    failures.distribute(island, entity, 300_000, seized, "foreclosure_sale")
    assert claims[arrears.LOANS] == {}
    assert ledger.money(island, owners) - before == 100_000


def test_bankruptcy_pays_unpaid_wages_before_the_lenders(game, warmed):
    """倒産した施設の預金は、先に未払い賃金に払う。払いきれなかった請求は差し押さえの記録に残る。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = next(
        f
        for f in sorted(island.facilities, key=lambda f: f.id)
        if f.owner == OWNER_PRIVATE
        and f.built
        and banks.loans_by_borrower(island, facility_entity(f.id))
        and not arrears.total(island, facility_entity(f.id))
        and "foreclosed" not in f.economy
    )
    entity = facility_entity(f.id)
    general = household(GENERAL)
    ledger.pay(island, household(OWNERS), entity, 100_000, "capital_injection")
    money = ledger.money(island, entity)
    arrears.add_wages(island, entity, general, money + 5_000)
    before = ledger.money(island, general)
    debt = banks.debt_of(island, entity)
    failures.bankrupt(island, context(game, world, "failures"), f)
    # 手元に残るのは、管財人として動かすために差し押さえた銀行が貸した運転資金だけ（BK-50）
    assert ledger.money(island, entity) == receivership.owed(island, f)
    assert ledger.money(island, general) > before  # 預金はまず働き手へ
    seized = f.economy["foreclosed"]
    claims = seized["claims"]
    assert claims[arrears.WAGES][general] == 5_000
    assert sum(claims[arrears.LOANS].values()) == debt  # 貸し手には何も残らなかった
    assert arrears.total(island, entity) == 0  # 帳簿の未払いは記録に移した


def test_leftover_stock_is_bought_by_the_state_at_market_price(game, warmed):
    """撤退した施設の残りの在庫は、国が市場の値段で引き取る（ただで国の倉庫に移さない）。代金は
    未払い賃金から順に分け、余りは持ち主に返る。"""
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = _private(island)
    good = "grain"
    f.stock = {good: [[world.turn, 50 * QUANTITY_SCALE]]}
    value = arrears.stock_value(f.stock, island.economy.prices)
    assert value > 0
    held = stock.totals(island.warehouse).get(good, 0)
    ctx = context(game, world, "entry_exit")
    start = len(island.journal)
    remove_facility(island, ctx, f)
    # 国が代金を払った（払われた賃金の税が国庫に戻ることがあるので、代金の記帳で見る）
    paid = sum(
        e.amount
        for e in island.journal[start:]
        if e.kind == "sale" and e.credit == ledger.TREASURY_ACCOUNT
    )
    assert paid >= value - 1
    assert stock.totals(island.warehouse).get(good, 0) >= held + 50 * QUANTITY_SCALE
    assert f not in island.facilities


def test_unpaid_wages_lower_the_value_of_a_facility(game, warmed):
    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    f = _private(island)
    entity = facility_entity(f.id)
    value = banks.net_assets(island, f, entity)
    arrears.add_wages(island, entity, household(GENERAL), 1_000)
    arrears.add_tax(island, entity, 500)
    assert banks.net_assets(island, f, entity) == max(0, value - 1_500)
    assert arrears.total(island, entity, arrears.TAX_ARREARS) == 500
    payer = Payer(entity)
    ledger.pay(island, household(OWNERS), entity, 10_000, "capital_injection")
    assert arrears.settle(island, payer) == 1_500
    assert arrears.total(island, entity) == 0


# --- 畑の作付け ---------------------------------------------------------------------------


def test_farm_moves_its_fields_to_a_new_crop_little_by_little(game):
    """作物を替えた農場の穀物は一度に消えず、1ターンに畑の 1/育つ期間 ずつ減る。蒔いた綿は育つ
    期間のあいだ何も出さず、みな綿になったら元の1つの作り方に戻る（Codex E17）。"""
    from hakoniwa_core import facilities as fac
    from tests.core.test_rules import add, make_island

    defs = game.defs
    island = make_island(game)
    farm = add(island, "farm", 8, 8)
    fac.switch_recipe(defs, farm, "cotton", 1)
    grain_full = defs.facilities["farm"]["recipes"]["default"]["outputs"]["grain"]
    cotton_full = defs.facilities["farm"]["recipes"]["cotton"]["outputs"]["cotton"]
    grow = fac.grow_turns(defs, "farm", "cotton")
    grain, cotton = [], []
    for turn in range(1, 20):
        fac.step_fields(defs, farm, turn)
        outputs = fac.recipe_of(defs, farm)["outputs"]
        grain.append(outputs.get("grain", 0))
        cotton.append(outputs.get("cotton", 0))
    assert grain[0] == grain_full * 4 // 5  # 穀物は5か月で育つので、1か月に 1/5 ずつ蒔き直す
    assert grain == sorted(grain, reverse=True) and grain[4] == 0
    assert cotton[:grow] == [0] * grow  # 綿は6か月たつまで何も出さない
    assert cotton[grow] > 0 and cotton[-1] == cotton_full
    assert fac.FIELDS not in farm.economy and farm.ext[fac.CROP_READY] <= 19
    assert fac.recipe_of(defs, farm) is defs.facilities["farm"]["recipes"]["cotton"]
    # 肥料の有無だけの替え方はすぐ
    fac.switch_recipe(defs, farm, "cotton_fertilized", 20)
    assert fac.FIELDS not in farm.economy and farm.recipe == "cotton_fertilized"


def test_market_sells_old_crops_of_a_resown_farm_but_not_the_traders_cargo(game, warmed):
    """畑をみな蒔き直している途中の農場（作り方の産出も投入もない）は、前の作物の在庫を売りに出す。
    作り方を持たない商社の輸出と輸入の荷は、市場の段が施設の在庫として売りに出さない（商社が自分で
    売り買いする。売りに出すと、輸出のために買った荷を毎ターン値幅の下端で売り戻してしまう）。"""
    from hakoniwa_core import facilities as fac
    from hakoniwa_core.modules.market import Market
    from hakoniwa_core.trade import traders_of

    world = copy.deepcopy(warmed)
    island = island_of(world, "market")
    defs = game.defs
    trader = traders_of(island, game.config)[0]
    stock.add(trader.stock, "clothing", 5 * QUANTITY_SCALE, world.turn, defs.goods)
    farm = next(f for f in island.facilities if f.kind == "farm" and f.built and fac.on_map(f))
    farm.recipe = "cotton"
    farm.economy[fac.FIELDS] = {"default": 0}
    farm.economy[fac.SOWN] = [["cotton", 1000, world.turn + 6]]
    assert not fac.recipe_of(defs, farm)["outputs"] and not fac.recipe_of(defs, farm)["inputs"]
    stock.add(farm.stock, "grain", 5 * QUANTITY_SCALE, world.turn, defs.goods)
    books = {}
    Market()._facility_orders(island, context(game, world), books, {})
    sellers = {
        (good, party.facility.id)
        for good, book in books.items()
        for _, party in book.sells
        if party.facility is not None
    }
    assert ("grain", farm.id) in sellers
    assert not any(fid == trader.id for _, fid in sellers)
