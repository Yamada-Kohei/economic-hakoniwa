"""市場の記録の、買い手と売り手の別ごとの量（W-72・W-258）。記録だけで計算には使わない。"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer, books, household, stocks
from hakoniwa_core.economy.retail import good_of as retail_good
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.market import (
    BUYER_GROUPS,
    GROUP_CONTRACT,
    GROUP_HOUSEHOLD,
    GROUP_MERCHANT,
    GROUP_STATE,
    GROUP_WAREHOUSE,
    HOUSEHOLD,
    HOUSEHOLD_ORDERS,
    HOUSEHOLDS_HOUSING,
    HOUSEHOLDS_POWER,
    HOUSEHOLDS_RESERVED,
    HOUSEHOLDS_SPENT,
    STORE,
    UNPLACED,
    WANTED,
    Book,
    Market,
    Party,
    _by_group,
    _leave_out,
    _with_left_out,
)
from hakoniwa_core.npc import power
from hakoniwa_core.state.model import IslandState
from hakoniwa_core.trade import traders
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_finance import run
from tests.core.test_finance import warmed as warmed  # noqa: F401


def test_groups_add_up_to_the_market_record(game, warmed):
    """別ごとの約定した量の合計は売買の量に、売りの注文の量の合計は売りたかった量に合う。家計と
    施設の買いはそれぞれの別に入る。"""
    world = copy.deepcopy(warmed)
    run(game, world, 1)
    seen, groups = 0, set()
    for island in world.islands.values():
        for r in island.markets:
            if not r.buyers and not r.sellers:
                continue
            seen += 1
            assert set(r.buyers) | set(r.sellers) <= set(BUYER_GROUPS)
            assert sum(b[1] for b in r.buyers.values()) == r.volume, r.good
            assert sum(s for _, s in r.sellers.values()) == r.volume, r.good
            assert sum(o for o, _ in r.sellers.values()) == r.supply, r.good
            # 買い手は [注文した量, 約定した量, 品物が足りずに買えなかった量, 注文に出さなかった量]
            # （W-346・W-374）
            assert all(len(b) == 4 for b in r.buyers.values()), r.good
            assert all(b[3] >= 0 for b in r.buyers.values()), r.good
            assert all(0 <= b[1] <= b[0] for b in r.buyers.values()), r.good
            assert all(0 <= b[2] <= b[0] - b[1] for b in r.buyers.values()), r.good
            groups |= set(r.buyers)
    assert seen > 0 and {GROUP_HOUSEHOLD, GROUP_STATE} <= groups


def test_amounts_not_ordered_join_the_breakdown(game, warmed):
    """W-374: 売りが足りずに注文に出さなかった量も、買い手の別に残る（誰も売っていない財も）。別
    ごとの「買えなかった量＋注文に出さなかった量」の合計は、記録の買えなかった量に合う。合計の
    ほうが多くなるのは、記録が数えない買い（国の倉庫の備蓄の買い足し・発電所の燃料の備え・指値が
    市場の値段に届かなかった海外の商人）がある財だけ。"""
    world = copy.deepcopy(warmed)
    fuels = set(power.fuels(game.defs, game.config))
    matched = unsold = 0
    for _ in range(3):
        run(game, world, 1)
        for island in world.islands.values():
            for r in island.markets:
                if not r.buyers:
                    continue
                missing = sum(b[0] - b[1] + b[3] for b in r.buyers.values())
                unmet = r.unmet if r.unmet is not None else r.demand - r.volume
                apart = {GROUP_MERCHANT, GROUP_WAREHOUSE} & set(r.buyers) or r.good in fuels
                assert missing == unmet or (apart and missing > unmet), (world.turn, r.good)
                if any(b[3] for b in r.buyers.values()):
                    matched += 1
                    unsold += r.supply == 0
    assert matched > 0 and unsold > 0


def test_left_out_amounts_are_kept_by_group():
    """W-374: 注文に出さなかった量は、合計（計算が読む）と買い手の別（記録だけ）の両方に足す。注文が
    1つもなかった別も、市場の記録の買い手の別に出す。"""
    island = IslandState(1, "試し", 0, 0, 0, [])
    _leave_out(island, WANTED, "tools", 30, GROUP_STATE)
    _leave_out(island, WANTED, "tools", 20, GROUP_STATE)
    _leave_out(island, UNPLACED, "tools", 5, GROUP_HOUSEHOLD)
    _leave_out(island, UNPLACED, "grain", 0, GROUP_HOUSEHOLD)
    assert island.scratch[WANTED] == {"tools": 50}
    assert island.scratch[UNPLACED] == {"tools": 5, "grain": 0}
    groups = {GROUP_HOUSEHOLD: [100, 40, 60]}
    assert _with_left_out(island, "tools", groups, WANTED, UNPLACED) == {
        GROUP_HOUSEHOLD: [100, 40, 60, 5],
        GROUP_STATE: [0, 0, 0, 50],
    }
    assert _with_left_out(island, "tools", {}, WANTED) == {GROUP_STATE: [0, 0, 0, 50]}
    assert _with_left_out(island, "grain", {}, WANTED, UNPLACED) == {}


def _household(layer: str = "general") -> Party:
    return Party(HOUSEHOLD, household(layer), Payer(household(layer)), layer=layer)


def test_unfilled_buys_split_into_short_of_goods_and_limit_too_low():
    """W-346: 買えなかった量を、指値が市場の値段に届いていたのに物が足りなかった量（3つ目）と、
    指値が届かなかった量（残り）に分ける。"""
    buys = [(Order(100, 110), _household()), (Order(100, 90), _household())]
    sells = [Order(50, 100)]
    result = auction.clear([o for o, _ in buys], sells, 100)
    assert result.price == 110 and result.bought == [50, 0]
    # 110 の指値の家計は 50 が物の足りない分、90 の指値の家計の 100 は指値が届かなかった分
    assert _by_group(None, buys, result.bought, result) == {GROUP_HOUSEHOLD: [200, 50, 50]}
    # 渡さなければ前の形（[注文した量, 約定した量]）
    assert _by_group(None, buys, result.bought) == {GROUP_HOUSEHOLD: [200, 50]}


def test_no_sellers_means_short_and_no_match_means_limit_too_low():
    """W-346: 売りが1つもなければ買えなかった量は全部「品物が足りなかった」、売りがあって1つも
    約定しなければ全部「指値が届かなかった」（気配の値段とは比べない）。"""
    buys = [(Order(100, 110), _household())]
    none = auction.clear([o for o, _ in buys], [], 100)
    assert _by_group(None, buys, none.bought, none) == {GROUP_HOUSEHOLD: [100, 0, 100]}
    apart = auction.clear([o for o, _ in buys], [Order(50, 111)], 101)
    assert apart.volume == 0 and apart.supply == 50
    assert _by_group(None, buys, apart.bought, apart) == {GROUP_HOUSEHOLD: [100, 0, 0]}


def test_contract_buys_are_their_own_group():
    """W-346: 輸出の二国間契約で売る分を政府が買う注文は、ほかの国の倉庫の買いと分ける。"""
    contract = Party(STORE, ledger.GOV, Payer(ledger.GOV, traders.CONTRACT_SUPPLY))
    store = Party(STORE, ledger.GOV, Payer(ledger.GOV))
    buys = [(Order(10, 100), contract), (Order(20, 100), store)]
    result = auction.clear([o for o, _ in buys], [Order(30, 90)], 100)
    groups = _by_group(None, buys, result.bought, result)
    assert groups == {GROUP_CONTRACT: [10, 10, 0], GROUP_WAREHOUSE: [20, 20, 0]}


def test_trade_by_good_adds_up_to_the_trade_totals(game, warmed):
    """品目ごとの輸出と輸入の額（export.<財>・import.<財>。W-72）の合計は、輸出と輸入の額
    （trade.exports・trade.imports）に合う。"""
    world = copy.deepcopy(warmed)
    run(game, world, 2)
    traded = 0
    for island in world.islands.values():
        stats = island.stats
        for side in ("export", "import"):
            parts = sum(v for k, v in stats.items() if k.startswith(f"{side}."))
            assert parts == stats.get(f"trade.{side}s", 0), (island.id, side)
            traded += parts
    assert traded > 0


def test_household_spending_adds_up_to_the_household_accounts(game, warmed, monkeypatch):
    """W-346（家計の画面）: 財ごとに家計が暮らしの買い物に払った額（代金・運賃・消費税、直売・
    屋台の小売りも）と、電気と住宅の資材に払った額の合計は、家計の勘定（品物・運賃・税・住まいの
    資材・電気）に合う（家計の品物に入る株の売買の手数料は、別に数えて足す）。
    払った額は、直売・屋台の分のある小売りのほかは、注文に取り置いた額を超えない。"""
    fees: dict[int, int] = {}  # 島 → このターンに家計が取引所へ払った手数料
    charge = stocks.charge

    def counted(island, config, venue, payer, amount):
        paid = charge(island, config, venue, payer, amount)
        if payer.startswith(household("")):
            fees[island.id] = fees.get(island.id, 0) + paid
        return paid

    monkeypatch.setattr(stocks, "charge", counted)
    world = copy.deepcopy(warmed)
    run(game, world, 1)
    retail = retail_good(game.config)
    checked = housing = 0
    for island in world.islands.values():
        flows = books.sector(island, books.HOUSEHOLDS)
        if not island.has_economy or not flows:
            continue
        stats = island.stats
        spent = {
            k.removeprefix(HOUSEHOLDS_SPENT): v
            for k, v in stats.items()
            if k.startswith(HOUSEHOLDS_SPENT)
        }
        items = ("goods", "freight", "tax", "housing", "electricity")
        paid_all = sum(spent.values()) + stats.get(HOUSEHOLDS_POWER, 0)
        paid_all += stats.get(HOUSEHOLDS_HOUSING, 0) + fees.get(island.id, 0)
        assert paid_all == sum(flows.get(k, 0) for k in items), island.id
        for good, paid in spent.items():
            if good != retail:
                assert paid <= stats.get(HOUSEHOLDS_RESERVED + good, 0), (island.id, good)
        checked += 1
        housing += stats.get(HOUSEHOLDS_HOUSING, 0)
    assert checked > 0
    assert housing > 0  # 住宅の資材の買いも数えている


def test_household_reserve_of_a_pool_is_counted_once_even_if_its_head_is_cut(game, warmed):
    """ネオンの見直し #9571 の 2: 取り置きを分け合う段（Party.pool）の頭の注文の量が、1 つずつ数える
    財の切り捨てで 0 になっても、ほかの段の注文が残れば、頭の取り置きを 1 回だけ数える（指値の範囲は
    残った段から）。"""
    island = next(iter(copy.deepcopy(warmed).islands.values()))
    island.scratch.pop(HOUSEHOLD_ORDERS, None)
    head = _household()
    head.reserved = 5000
    second, third = _household(), _household()
    second.pool = third.pool = head
    book = Book(buys=[(Order(0, 120), head), (Order(10, 100), second), (Order(10, 80), third)])
    Market._note_household_orders(island, "coal", book)
    assert island.scratch[HOUSEHOLD_ORDERS]["coal"] == [5000, 80, 100]
