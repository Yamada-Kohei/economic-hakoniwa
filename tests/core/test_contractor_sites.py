"""施設の工事も土木業者に頼む（W-284。設計書 08 の IN-39〜IN-42、切り替え contractor.sites）を、
小さな手作りの島で確かめる。"""

from __future__ import annotations

import pytest

from hakoniwa_core import ledger
from hakoniwa_core.economy import CONSTRUCTION, Payer, books, facility_entity, funds
from hakoniwa_core.modules.infrastructure import contracts, machines
from hakoniwa_core.state import ACCOUNTING_TREASURY, OWNER_PRIVATE
from tests.core.test_contractors import market_island, private_contractor
from tests.core.test_rules import add, run
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

STAGES = ["employment", "construction", "payroll", "infrastructure"]
WOOD = 5_000  # 農場の工事の資材（木材 5）


@pytest.fixture
def sites_on(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["contractor"], "sites", True)


def farm_site(island, x: int = 6, y: int = 6, private: bool = False):
    """資材のそろった農場の工事（人手 200 人・2 ターン）。"""
    kw = {"owner": OWNER_PRIVATE} if private else {}
    f = add(island, "farm", x, y, built=False, stock={"wood": WOOD}, **kw)
    if private:
        f.ext["private_entry"] = True
    return f


def test_switch_is_on_by_default(game):
    # 測り w284-sites-1203 に合格して既定を入にした（2026-12-03）
    assert game.config.get("contractor.sites") is True


def test_switched_off_the_site_hires_its_own_workers(game, monkeypatch):
    # 切り替えが切なら今までどおり: 業者は施設の工事を受けず、工事は自分で雇う
    monkeypatch.setitem(game.config.raw["contractor"], "sites", False)
    island = market_island(game)
    f = private_contractor(game, island)
    site = farm_site(island)
    run(game, island, STAGES)
    assert f.economy.get(contracts.SITE_ORDERS, 0) == 0
    assert site.workers == 200
    assert "works.contracted_sites" not in island.stats


def test_contractor_builds_a_state_site_and_is_paid_from_public_works(game, sites_on):
    # IN-39・IN-41: 国の工事の人手はまず業者に頼み、届けた分を公共事業費から出来高で払い、
    # 払った代金は工事の設備の額になる
    island = market_island(game)
    f = private_contractor(game, island)
    site = farm_site(island)
    used = funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0)
    run(game, island, STAGES)
    done = f.economy[contracts.DELIVERED]
    assert done > 0
    assert island.stats["works.contracted_sites"] == round(done / 1000, 3)
    # 業者が受け持った分だけ、工事が直に雇う人は減る（全力 150 人 → 直営 50 人）
    assert site.workers == 200 - done // 1000
    assert site.progress > 0
    paid = books.facility_items(island)[f.id][books.SALES]
    assert paid > 0
    assert books.sector(island, books.CONSTRUCTION)["contracted"] == paid
    # 設備の額は、業者への代金と直に雇った作業員の賃金
    assert site.economy["capital"] == paid + site.workers * site.economy["wage"]
    assert funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0) - used >= paid


def test_site_moves_as_fast_with_the_contractor_as_with_its_own_workers(game, sites_on):
    # IN-42: 工事の段は、直に雇った人と業者が届けた量を合わせて進める
    island = market_island(game)
    private_contractor(game, island)
    site = farm_site(island)
    run(game, island, STAGES)
    assert site.progress == 1000  # 2 ターンの工事の 1 ターン分（全部の人手がそろった）


def test_private_site_pays_the_contractor_from_its_own_deposit(game, sites_on):
    # IN-41: 民営の工事は工事の預金から払い、公共事業費は使わない
    island = market_island(game)
    f = private_contractor(game, island)
    site = farm_site(island, private=True)
    entity = facility_entity(site.id)
    ledger.pay(island, ledger.GOV, entity, 10**6, "capital_injection")
    before = ledger.money(island, entity)
    used = funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0)
    run(game, island, STAGES)
    paid = books.facility_items(island)[f.id][books.SALES]
    assert paid > 0
    wages = site.workers * site.economy["wage"]
    assert ledger.money(island, entity) == before - paid - wages
    assert funds.fiscal_state(island)["used"].get(CONSTRUCTION, 0) == used


def test_treasury_contractor_takes_only_the_states_sites(game, sites_on):
    # IN-40: 国庫直轄の業者（国の作業班）は民間の工事を受けない
    island = market_island(game)
    crew = add(island, "contractor", 8, 8, accounting=ACCOUNTING_TREASURY)
    state_site = farm_site(island, 6, 6)
    private_site = farm_site(island, 7, 6, private=True)
    contracts.place(
        island,
        game.defs,
        game.config,
        1,
        [0, 0],
        [(state_site, 50_000), (private_site, 50_000)],
    )
    rows = island.scratch[contracts.CONTRACTS]["site_orders"][crew.id]
    assert rows == {state_site.id: 50_000}


def test_treasury_contractor_adds_its_cost_to_the_state_sites_capital(game, sites_on):
    # IN-41: 国庫直轄の業者の分はお金を動かさず、届けた量 × 変動費を設備の額に足す
    island = market_island(game)
    crew = add(island, "contractor", 8, 8, accounting=ACCOUNTING_TREASURY)
    site = farm_site(island)
    run(game, island, STAGES)
    done = contracts.site_delivered(island, site.id)
    assert done > 0
    assert books.facility_items(island).get(crew.id, {}).get(books.SALES, 0) == 0
    cost = contracts.floor(game.config, crew) * done // 1000
    assert site.economy["capital"] == cost + site.workers * site.economy["wage"]


def test_upkeep_goes_before_sites_and_sites_before_new_works(game, sites_on):
    # IN-40: 維持 → 施設の工事 → 新しいインフラの工事の順に業者の手を割り当てる
    island = market_island(game)
    f = private_contractor(game, island)
    site = farm_site(island)
    full = contracts.full(game.defs, game.config, f)  # 150 人分
    contracts.place(island, game.defs, game.config, 1, [100_000, 100_000], [(site, 100_000)])
    state = island.scratch[contracts.CONTRACTS]
    assert state["orders"][f.id] == [100_000, 0]
    assert state["site_orders"][f.id] == {site.id: full - 100_000}


def test_site_hires_directly_what_the_contractor_cannot_deliver(game, sites_on):
    # IN-41: 業者が通勤圏で人を集められずに届けられない分は、工事が直に雇う
    island = market_island(game)
    far = private_contractor(game, island, 13, 13)  # 住む人が通勤圏の外
    site = farm_site(island)
    run(game, island, STAGES)
    assert far.workers == 0
    assert contracts.site_delivered(island, site.id) == 0
    assert site.workers == 200
    assert site.progress == 1000
    # 頼んだのに届かなかった代金は払わない（取り置きは戻る）
    assert books.facility_items(island).get(far.id, {}).get(books.SALES, 0) == 0
    assert funds.available(island, Payer(ledger.GOV, CONSTRUCTION)) >= 0


def test_contractor_is_paid_for_the_turn_the_site_is_finished(game, sites_on):
    # IN-41: 工事が済んで建ち上がるターンの出来高も払う（建て終わった後の賃金の段まで待つと払えず、
    # 業者が赤字で消えていた。測り w284-sites-1202）
    island = market_island(game)
    f = private_contractor(game, island)
    site = farm_site(island)
    site.progress = 1000  # 2 ターンの工事の残り 1 ターン
    run(game, island, STAGES)
    assert site.built
    paid = books.facility_items(island)[f.id][books.SALES]
    assert paid > 0
    assert site.economy["capital"] >= paid


def test_expansion_finished_this_turn_pays_and_moves_the_cost_to_the_facility(game, sites_on):
    # 建て増しの工事は済むと元の施設に移って消える。その前に出来高を払い、設備の額に入れる
    island = market_island(game)
    f = private_contractor(game, island)
    farm = add(island, "farm", 6, 6)
    before = farm.economy.get("capital", 0)
    site = add(island, "farm", -1, -1, built=False, stock={"wood": WOOD})
    site.ext.update({"site": [6, 6], "expands": farm.id})
    site.progress = 1000
    run(game, island, STAGES)
    assert island.facility(site.id) is None
    paid = books.facility_items(island)[f.id][books.SALES]
    assert paid > 0
    assert farm.economy["capital"] - before >= paid


def test_peak_staff_above_the_steady_orders_is_fixed_term(game, sites_on):
    # IN-43: ふだん続く仕事（直近 6 ターンの一番少ない注文）を超える山の分は有期（下請け）に数え、
    # 工事が済めば解雇の決まりの割合と手当なしで減らせる
    from hakoniwa_core.economy import dismissal

    island = market_island(game)
    f = private_contractor(game, island)
    for crew in (100, 400, 400, 400, 400, 400):
        machines.remember(game.config, f, crew)
    contracts.flex_peak(game.config, f, 400)
    assert dismissal.fixed_term(f) == 300  # 400 人のうち、続く 100 人を超える分
    contracts.flex_peak(game.config, f, 400)
    assert dismissal.fixed_term(f) == 300  # 2 度数えない


def test_new_contractor_keeps_the_usual_fixed_term_rule(game, sites_on):
    from hakoniwa_core.economy import dismissal

    island = market_island(game)
    f = private_contractor(game, island)
    contracts.flex_peak(game.config, f, 400)  # 記録がたまるまでは今の決まり
    assert dismissal.fixed_term(f) == 0


def test_site_works_left_unfilled_do_not_bring_new_contractors(game, sites_on):
    # IN-42: 施設の工事の埋まらなかった分は参入の見込みに入れない（人を雇えない島に業者が入っては
    # 閉じた。測り w284-sites-1202）
    island = market_island(game)
    private_contractor(game, island, 13, 13)  # 住む人が通勤圏の外で、人を集められない
    site = farm_site(island, 12, 12)  # 工事の通勤圏にも人がいない
    run(game, island, STAGES)
    assert site.workers == 0 and contracts.site_delivered(island, site.id) == 0
    assert island.economy.infra[contracts.UNFILLED][-1] == 0
