"""土木業者（W-270）: 公共事業の工事と維持を請け負う業者への注文・単価・代金・参入を、
小さな手作りの島で
確かめる（設計書 08 の IN-29〜IN-37）。"""

from __future__ import annotations

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger, stock
from hakoniwa_core.economy import CONSTRUCTION, books, facility_entity, funds, household
from hakoniwa_core.modules.infrastructure import contracts, machines
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY, OWNER_PRIVATE
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_recession_round1 import context
from tests.core.test_rules import add, home, make_island, run, with_economy, without_roads
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

ROAD = "road"
WORKS = ["employment", "construction", "payroll", "market", "infrastructure"]
MARKET = {"politics": "democracy", "head_of_state": "republic", "economy": "market"}


def market_island(game, population: int = 6000):
    island = make_island(game)
    island.regime = dict(MARKET)
    home(game, island, 5, 6, population)
    with_economy(game, island)
    without_roads(island)
    return island


def private_contractor(game, island, x: int = 8, y: int = 8, cash: int = 0):
    f = add(island, "contractor", x, y, owner=OWNER_PRIVATE, accounting=ACCOUNTING_SELF)
    if cash:
        ledger.pay(island, ledger.GOV, facility_entity(f.id), cash, "capital_injection")
    return f


def queue_road(game, island, tiles=((3, 3),)):
    infra.enqueue(island, ROAD, list(tiles))
    stock.add(island.warehouse, "building_materials", 20_000, 0, game.defs.goods)


def test_contractor_builds_the_queued_road_and_is_paid_for_what_it_delivered(game):
    # IN-29・IN-31・IN-32・IN-36: 人手はまず業者に請け負わせ、届けた分の代金を公共事業費から払う
    island = market_island(game)
    f = private_contractor(game, island)
    queue_road(game, island)
    run(game, island, WORKS)  # 1ターン目は、国の倉庫から工事の資材が移るだけ
    before = ledger.money(island, facility_entity(f.id))
    run(game, island, WORKS)
    assert infra.level(island.tile(3, 3), ROAD) > 0
    assert island.stats["works.contracted"] > 0
    assert island.stats["works.direct"] == 0  # 業者が全部届けたので直営は雇わない
    assert f.workers > 0
    done = f.economy[contracts.DELIVERED]
    # 代金は届けた量 × 単価（単価は代金を払った後の市場の段で見直すので、予定価格までの間）で、
    # 売上と工事の部門の請負に同じ額（GDP の生産の側と支出の側がそろう）
    paid = books.facility_items(island)[f.id][books.SALES]
    top = contracts.ceiling(island, game.config)
    assert done * contracts.floor(game.config, f) // 1000 <= paid <= done * top // 1000
    assert books.sector(island, books.CONSTRUCTION)["contracted"] == paid
    # 業者は代金を受け取り、賃金を払った
    wages = books.facility_items(island)[f.id][books.WAGES]
    assert ledger.money(island, facility_entity(f.id)) == before + paid - wages


def test_contractor_without_cash_hires_on_the_order_money(game):
    # 運転資金のない独立採算の業者も、取り置かれた注文の代金を払える賃金に数えて雇う（IN-32）
    island = market_island(game)
    f = private_contractor(game, island)
    assert ledger.money(island, facility_entity(f.id)) == 0
    queue_road(game, island)
    run(game, island, WORKS, turns=2)
    assert f.workers > 0 and island.stats["works.contracted"] > 0
    assert ledger.money(island, facility_entity(f.id)) >= 0
    assert not f.economy.get("unpaid")


def test_contractor_wage_does_not_fall_below_the_island_average(game):
    # IN-30: 業者の賃金は島の平均賃金（公共工事の労務単価）より下げない
    island = market_island(game)
    f = private_contractor(game, island)
    average = island.economy.average_wage
    f.economy["wage"] = average // 2
    f.economy["wanted"] = f.workers  # 人手は足りている（足りなさでは上がらない）
    update = game.engine.formulas["wage_update"]
    assert update(island, f, context(game, 2)) == average
    assert contracts.floor(game.config, f) <= contracts.ceiling(island, game.config)
    # 国庫直轄の業者も同じ
    state = add(island, "contractor", 9, 9, accounting=ACCOUNTING_TREASURY)
    state.economy["wage"] = average // 2
    state.economy["wanted"] = state.workers
    assert update(island, state, context(game, 2)) == average


def test_order_goes_to_the_cheapest_contractor_and_skips_one_above_the_ceiling(game):
    # IN-31・IN-33: 単価の安い業者から注文し、予定価格を超える業者には注文しない
    island = market_island(game)
    cheap = private_contractor(game, island, 8, 8)
    dear = private_contractor(game, island, 10, 10)
    queue_road(game, island)
    run(game, island, WORKS)
    top = contracts.ceiling(island, game.config)
    cheap.economy[contracts.PRICE] = contracts.floor(game.config, cheap)
    dear.economy[contracts.PRICE] = top + 1
    contracts.place(island, game.defs, game.config, 1, [5000, 7000])
    state = island.scratch[contracts.CONTRACTS]
    assert dear.id not in state["orders"]
    assert state["orders"][cheap.id] == [5000, 7000]


def test_capacity_counts_the_staff_and_who_it_could_hire_last_turn(game):
    island = market_island(game)
    f = private_contractor(game, island)
    full = contracts.full(game.defs, game.config, f)
    assert contracts.capacity(game.defs, game.config, f) == full  # 見込みのない初めのターンは全力
    f.workers, f.economy[contracts.REACH] = 10, 5
    assert contracts.capacity(game.defs, game.config, f) == 15 * contracts.per_worker(game.config)
    f.economy[contracts.REACH] = 10**9
    assert contracts.capacity(game.defs, game.config, f) == full


def test_order_is_cut_to_what_the_public_works_budget_can_hold(game):
    # IN-31: 取り置けない分は注文せず、業者の雇いたい人数もそこまで
    island = market_island(game)
    f = private_contractor(game, island)
    queue_road(game, island)
    run(game, island, WORKS)
    contracts.place(island, game.defs, game.config, 1, [0, 40_000])
    price = contracts.price_of(island, game.config, f)
    room = funds.available(island, contracts.PAYER)
    # 公共事業費が 10 単位分しか使えないようにする
    funds.commit(island, contracts.PAYER, max(0, room - price * 10))
    got = contracts.reserve(island, game.config, False, 40_000)
    assert got == 10_000
    assert contracts.wanted(island, game.config, f) == -(
        -10_000 // contracts.per_worker(game.config)
    )


def test_treasury_contractor_is_paid_from_public_works_without_a_contract_price(game):
    # IN-35: 国庫直轄の業者は代金のやり取りをせず、賃金を公共事業費から直に払う
    island = market_island(game)
    f = add(island, "contractor", 8, 8, accounting=ACCOUNTING_TREASURY)
    queue_road(game, island)
    run(game, island, WORKS, turns=2)
    assert f.workers > 0 and island.stats["works.contracted"] > 0
    items = books.facility_items(island).get(f.id, {})
    assert items.get(books.SALES, 0) == 0
    assert books.sector(island, books.CONSTRUCTION)["wages"] >= f.workers * f.economy["wage"]
    assert funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0) > 0


def test_price_rises_when_asked_beyond_full_and_falls_when_idle(game):
    # IN-33: 頼まれた量が全力を超えれば上げ、手が空けば下げる。下限は変動費、上限は予定価格
    island = market_island(game)
    f = private_contractor(game, island)
    full = contracts.full(game.defs, game.config, f)
    low, top = contracts.floor(game.config, f), contracts.ceiling(island, game.config)
    start = (low + top) // 2
    f.economy[contracts.PRICE] = start
    island.scratch[contracts.CONTRACTS] = {"asked": {f.id: full * 2}}
    contracts.review_prices(island, game.defs, game.config)
    assert start < f.economy[contracts.PRICE] <= top
    island.scratch[contracts.CONTRACTS] = {"asked": {f.id: 0}}
    for _ in range(30):
        contracts.review_prices(island, game.defs, game.config)
    assert f.economy[contracts.PRICE] == low


def test_prepare_places_one_contractor_near_the_capital_once(game):
    island = market_island(game)
    contracts.prepare(island, game.defs, game.config)
    placed = contracts.contractors(island, game.config)
    assert len(placed) == 1 and placed[0].built
    assert [e.kind for e in island.log if e.kind == "contractor_placed"] == ["contractor_placed"]
    contracts.prepare(island, game.defs, game.config)
    assert len(contracts.contractors(island, game.config)) == 1


def test_private_contractor_enters_after_unfilled_works(game):
    # IN-35: 直近の埋まらなかった工事が新しい業者の全力の決めた割合を超えて続けば、民間が参入する
    island = market_island(game)
    turns = game.config.get("contractor.entry_turns")
    probe = add(island, "contractor", 8, 8)
    whole = contracts.full(game.defs, game.config, probe)
    island.facilities.remove(probe)
    island.economy.infra[contracts.UNFILLED] = [whole] * (turns - 1)
    assert contracts.entry(island, game.defs, game.config, False) is None  # まだ足りない
    island.economy.infra[contracts.UNFILLED] = [whole] * turns
    owners = household("owners")
    ledger.pay(
        island, ledger.GOV, owners, contracts.capital(game.defs, game.config, island), "grant"
    )
    f = contracts.entry(island, game.defs, game.config, False)
    assert f is not None and f.owner == OWNER_PRIVATE and f.built
    assert ledger.money(island, facility_entity(f.id)) > 0
    assert contracts.entry(island, game.defs, game.config, False) is None  # 動き出すのを待つ
    assert contracts.entry(island, game.defs, game.config, True) is None  # 計画経済は開かない
    # 今の業者がまだ人を増やせる大きさなら、埋まらないのは人手のため。新しい業者は開かない
    f.ext.pop("contract_new")
    island.economy.infra[contracts.UNFILLED] = [whole] * turns
    f.workers = 1
    assert contracts.entry(island, game.defs, game.config, False) is None
    f.workers = fac.workers_of(game.defs, f)
    assert contracts.entry(island, game.defs, game.config, False) is not None


def test_contractor_exits_after_losses_or_idleness(game):
    island = market_island(game)
    f = private_contractor(game, island)
    turns = game.config.get("firms.exit_idle_turns")
    f.workers = 0
    signals = [contracts.exit_signal(island, game.config, f) for _ in range(turns)]
    assert signals[-1] and not any(signals[:-1])


def test_planned_contractor_hires_at_the_priority_of_its_orders(game):
    # IN-37: 計画経済の島の業者は、受けた注文の工事の優先度の位置で雇う（命令で変えた順も効く）
    from types import SimpleNamespace

    from hakoniwa_core.modules import infrastructure as works
    from hakoniwa_core.modules.employment import Employment

    island = market_island(game)
    f = add(island, "contractor", 8, 8)
    ctx = SimpleNamespace(config=game.config, defs=game.defs)
    works.works_state(island)[works.UPKEEP_PRIORITY] = 9
    works.works_state(island)[works.BUILD_PRIORITY] = 2
    f.economy[contracts.ORDERS] = [1000, 0]
    assert Employment._priority(island, ctx, f) == 9
    f.economy[contracts.ORDERS] = [0, 1000]
    assert Employment._priority(island, ctx, f) == 2
    f.economy[contracts.ORDERS] = [1000, 1000]
    assert Employment._priority(island, ctx, f) == 9


def test_contractor_buys_machines_when_they_cost_less_than_workers(game):
    # IN-34: 重機 1 台を使う費用が替える作業員の賃金より安いときだけ、要る人数の半分まで買う
    island = market_island(game)
    config = game.config
    f = private_contractor(game, island)
    f.economy["wage"] = 2000
    island.economy.prices["machinery"] = 2_000_000
    island.economy.prices["fuel"] = 200_000
    assert machines.pays(island, config, 2000)
    remember(config, f, [400] * 6)
    # 欲しいのは 400 人 × 半分 ÷ 40 人 = 5 台、その 1 割
    assert machines.orders(island, config, f) == {"machinery": 500}
    island.economy.prices["machinery"] = 20_000_000  # 高ければ人を雇う
    assert not machines.pays(island, config, 2000)
    assert "machinery" not in machines.orders(island, config, f)


def remember(config, f, crews):
    for crew in crews:
        machines.remember(config, f, crew)


def test_new_contractor_waits_for_six_turns_of_orders_and_sizes_by_the_lowest(game):
    # C1: 欲しい台数は直近 contractor.entry_turns ターンで一番少ない注文で決める（ふだん続く仕事は
    # 重機、波の分は人）。できたばかりの業者は記録がたまるまで買わない
    island = market_island(game)
    config = game.config
    f = private_contractor(game, island)
    f.economy["wage"] = 2000
    island.economy.prices["machinery"] = 2_000_000
    island.economy.prices["fuel"] = 200_000
    remember(config, f, [3000, 1739, 3000, 2994, 3000])
    assert "machinery" not in machines.orders(island, config, f)
    remember(config, f, [3000])
    # 一番少ない 1739 人 × 半分 ÷ 40 人 = 21.7375 台、その 1 割
    assert machines.orders(island, config, f) == {"machinery": 2174}
    # 記録は entry_turns ターン分だけ残す（古い 3000 が落ちても 1739 が残る）
    assert len(f.economy[machines.HISTORY]) == config.get("contractor.entry_turns")


def test_finish_hiring_records_the_orders_for_the_machine_history(game):
    island = market_island(game)
    f = private_contractor(game, island)
    queue_road(game, island)
    run(game, island, WORKS, turns=2)  # 1 ターン目は資材が移るだけで、注文は 0
    each = contracts.per_worker(game.config)
    history = f.economy[machines.HISTORY]
    assert history[0] == 0
    assert history[-1] == -(-sum(f.economy[contracts.ORDERS]) // each) > 0


def _machine_room(game, island, f, qty=10 * QUANTITY_SCALE, turn=1):
    """重機 qty を買おうとしたときに買える量（市場の段の _equipment_room）。燃料の残し方は
    test_machine_budget_keeps_fuel_only_beyond_the_stock で見るので、ここでは燃料を 0 円にする。"""
    from hakoniwa_core.economy import payer_of
    from hakoniwa_core.modules.market import Market

    island.economy.prices["fuel"] = 0

    payer = payer_of(game.defs, game.config, f)
    plan = {"machinery": (qty, island.economy.prices["machinery"])}
    turns = game.config.get("contractor.capital_turns")
    from hakoniwa_core.economy.start import next_payments

    wages = next_payments(island, game.defs, game.config, f)
    fuel = machines.fuel_cash(island, game.config, f, machines.owned(f) + qty, turns)
    room = Market._equipment_room(
        island, context(game, turn), f, payer, plan, "machinery", 0, turns, wages, fuel
    )
    return room.get("machinery", (0, 0))[0]


def test_contractor_buys_machines_only_with_three_turns_of_payments_left(game):
    # C1: 買った後も手元に contractor.capital_turns ターン分の賃金・燃料・返済が残る分だけ買う。
    # 公開世界の倭国の業者（T105: 3000 人、賃金 1454、手元 433 万）は、手元が 1 ターン分の賃金しか
    # なく、前の決まりでは毎ターン重機を買って 2 ターンで手元が尽き、返済が遅れて倒れた
    island = market_island(game)
    config = game.config
    f = private_contractor(game, island, cash=4_334_630)
    f.workers = 3000
    f.economy["wage"] = 1454
    island.economy.prices["machinery"] = 4_000_000
    assert _machine_room(game, island, f) == 0
    # 3 ターン分の賃金（3000 × 1454 × 3）と 2 台分の代金を超えて持てば、その分だけ買う
    wages = 3000 * 1454 * config.get("contractor.capital_turns")
    ledger.pay(
        island,
        ledger.GOV,
        facility_entity(f.id),
        wages - 4_334_630 + 8_000_000,
        "capital_injection",
    )
    assert _machine_room(game, island, f) == 2 * QUANTITY_SCALE
    # 取り置いた分（賃金の取り置きなど）は使えるお金に数えない
    funds.commit(island, funds.Payer(facility_entity(f.id)), 4_000_000)
    assert _machine_room(game, island, f) == QUANTITY_SCALE


def test_machine_budget_keeps_the_loan_payments_due(game):
    # C1: このターンに返す借りの利子と元金（運転資金の分割の返済も）も 3 ターン分残す
    from hakoniwa_core.economy import banks

    island = market_island(game)
    config = game.config
    f = private_contractor(game, island)
    f.workers = 100
    f.economy["wage"] = 1000
    turns = config.get("contractor.capital_turns")
    island.economy.prices["machinery"] = 1_000_000
    entity = facility_entity(f.id)
    bank = banks.bank_list(island)[0]
    banks.lend(island, bank, entity, 600_000, banks.WORKING, 6, 1, 0)
    due = banks.payments_due(island, entity, 2)
    assert due >= 100_000  # 6 ターンで返す運転資金の 1 回分
    have = funds.available(island, funds.Payer(entity))
    ledger.pay(
        island, ledger.GOV, entity, turns * (100_000 + due) + 1_000_000 - have, "capital_injection"
    )
    assert _machine_room(game, island, f, turn=2) == QUANTITY_SCALE


def test_company_funds_buy_machines_without_touching_the_sibling_facilitys_cash(game):
    # C1: 民営の企業の業者は、足りない分を企業の預金から回して買う（設備の直しと同じ）。同じ企業の
    # ほかの施設の手元には手を付けない
    from hakoniwa_core.economy import companies as co

    island = market_island(game)
    f = private_contractor(game, island)
    sibling = private_contractor(game, island, x=9, y=9, cash=5_000_000)
    number = co.new_firm(island, OWNER_PRIVATE, 1)
    par = game.config.get("stocks.par")
    co.join(island, f, number, par)
    co.join(island, sibling, number, par)
    f.workers = 100
    f.economy["wage"] = 1000
    island.economy.prices["machinery"] = 1_000_000
    turns = game.config.get("contractor.capital_turns")
    ledger.pay(
        island, ledger.GOV, co.entity(number), turns * 100_000 + 1_500_000, "capital_injection"
    )
    assert _machine_room(game, island, f) == 1_500
    assert ledger.money(island, facility_entity(sibling.id)) == 5_000_000
    # 回すのは買う代金だけ。残す 3 ターン分は企業に置いたまま（銀行の段でほかの施設が使える）
    assert ledger.money(island, facility_entity(f.id)) == 1_500_000
    assert ledger.money(island, co.entity(number)) == turns * 100_000
    # 企業と合わせても 3 ターン分に届かなければ、企業のお金は動かさない
    ledger.pay(island, facility_entity(f.id), co.entity(number), 1_500_000, "firm_sweep")
    ledger.pay(island, co.entity(number), ledger.GOV, 1_500_000 + 1, "tax_corporate")
    assert _machine_room(game, island, f) == 0
    assert ledger.money(island, co.entity(number)) == turns * 100_000 - 1


def test_treasury_contractor_buys_machines_from_public_works_as_before(game):
    # 国庫直轄の業者は公共事業費から直に払い、倒れないので、お金の残し方は掛けない
    # （記録の決まりは同じ）
    island = market_island(game)
    f = add(island, "contractor", 8, 8, accounting=ACCOUNTING_TREASURY)
    island.economy.prices["machinery"] = 1_000_000
    assert _machine_room(game, island, f) == 10 * QUANTITY_SCALE


def test_machines_replace_workers_only_while_they_have_fuel(game):
    island = market_island(game)
    config = game.config
    f = private_contractor(game, island)
    f.economy["wage"] = 2000
    stock.add(f.stock, "machinery", 2 * QUANTITY_SCALE, 0, game.defs.goods)
    before = contracts.full(game.defs, config, f)
    assert machines.commission(island, config, f) == 2 * QUANTITY_SCALE
    # 全力に重機の分（2 台 × 40 人）を足す
    assert contracts.full(game.defs, config, f) == before + 80 * contracts.per_worker(config)
    assert machines.drive(island, config, f, 200) == 0  # 燃料がなければ動かない
    stock.add(f.stock, "fuel", 10, 0, game.defs.goods)  # 1 台分の燃料
    assert machines.drive(island, config, f, 200) == 40
    assert stock.total(f.stock, "fuel") == 0
    stock.add(f.stock, "fuel", 1000, 0, game.defs.goods)
    assert machines.drive(island, config, f, 100) == 50  # 要る人数の半分まで（1.25 台）
    assert machines.replaced(f) == 50
    # 単価の下限は、重機の変動費と賃金を届けた人数で平均する（賃金だけより安い）
    f.workers = 60
    assert contracts.floor(config, f) < 2000 * 1000 // contracts.per_worker(config)


def test_machines_deliver_works_with_the_staff(game):
    island = market_island(game)
    f = private_contractor(game, island)
    queue_road(game, island)
    run(game, island, WORKS)
    stock.add(f.stock, "machinery", QUANTITY_SCALE, 0, game.defs.goods)
    stock.add(f.stock, "fuel", 1000, 0, game.defs.goods)
    run(game, island, WORKS)
    assert machines.owned(f) > 0
    assert f.economy.get(machines.WORKING, 0) > 0
    done = f.economy[contracts.DELIVERED]
    assert done == min(
        sum(f.economy[contracts.ORDERS]),
        (f.workers + machines.replaced(f)) * contracts.per_worker(game.config),
    )
    assert island.stats["contractor.machines"] > 0


def test_new_contractor_does_not_spend_its_working_capital_on_machines(game):
    # C1 の再現: 公開世界の 5 社（T105 に置かれた業者。例: 倭国の業者は 3000 人・賃金 1454・手元
    # 433 万・運転資金の返済 4.8 万）は、売りに出ていた機械を手元を見ずに毎ターン買い、2〜3 ターンで
    # 手元が 0 になって運転資金の返済が遅れ、倒れた。手元が支払いの数ターン分に届かない業者は、
    # 機械が売りに出ていても買わず、その月の返済も遅れない（前の決まりでは、この島でも倭国の T105 の
    # 在庫と同じ 3.75 台の機械を 1 ターン目に買った）
    from hakoniwa_core.economy import banks

    island = market_island(game)
    config = game.config
    f = private_contractor(game, island, cash=4_334_630)
    f.workers = 3000
    f.economy["wage"] = 1454
    f.economy[contracts.ORDERS] = [3_000_000, 0]
    remember(config, f, [3000] * 6)  # 注文の記録もそろっている
    entity = facility_entity(f.id)
    banks.lend(island, banks.bank_list(island)[0], entity, 288_333, banks.WORKING, 6, 0, 0)
    plant = add(island, "machinery_plant", 10, 10)
    stock.add(plant.stock, "machinery", 50 * QUANTITY_SCALE, 0, game.defs.goods)
    island.economy.prices["machinery"] = 400_000  # 人を雇うより安い
    assert machines.pays(island, config, 1454)
    run(game, island, ["market", "banking"])
    assert machines.owned(f) + stock.total(f.stock, "machinery") == 0
    assert all(x.arrears == 0 for x in banks.loans_by_borrower(island, entity))
    assert ledger.money(island, entity) > 0


def test_machine_budget_keeps_fuel_only_beyond_the_stock(game):
    # C1: 燃料は、買った後の台数を 3 ターン動かす分のうち、手元の燃料で足りない分だけお金で残す
    island = market_island(game)
    config = game.config
    f = private_contractor(game, island)
    island.economy.prices["fuel"] = 200_000
    turns = config.get("contractor.capital_turns")
    # 10 台 × 1 ターン 0.01 × 3 ターン = 0.3 単位 × 20 万 = 6 万
    assert machines.fuel_cash(island, config, f, 10 * QUANTITY_SCALE, turns) == 60_000
    stock.add(f.stock, "fuel", 200, 0, game.defs.goods)  # 0.2 単位はもう持っている
    assert machines.fuel_cash(island, config, f, 10 * QUANTITY_SCALE, turns) == 20_000
    stock.add(f.stock, "fuel", 500, 0, game.defs.goods)
    assert machines.fuel_cash(island, config, f, 10 * QUANTITY_SCALE, turns) == 0
