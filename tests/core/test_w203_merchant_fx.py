"""W-203（C13）海外の商人と為替レートの連動（foreign_merchant.fx_linked）の試験。

- 既定（切）では従来どおり小売りの物価指数 retail.cpi に従い、為替レートを無視し、trade 段でも
  為替補完状態（merchant_fx_inverse / merchant_fx_base）を書き込まない。
- 入では外貨バスケット建て基準単価を、各通貨ペアの初観測レートで正規化した実効為替指数（直接
  rates 優先＋相手側逆数補完の幾何平均）で一度だけ自国通貨へ換算し、国内 CPI との二重連動を切る。
- 為替の組がない孤立島だけ従来どおり国内 CPI（食料商人は来始めの cpi）にフォールバックする。
"""

from __future__ import annotations

import copy

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import Payer, books, funds
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.game import load_game
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.market import MERCHANT, MERCHANT_GAP, Book, Market, Party
from hakoniwa_core.modules.trade import check
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    KEY,
    balance,
    food_merchant,
    island_state,
    merchant,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, scale_price
from tests.core.test_finance import context


def _fx_game(enabled: bool = True):
    g = load_game()
    g.config.raw.setdefault("foreign_merchant", {})["fx_linked"] = enabled
    return g


def _set_rate(island, other_id: int, rate: int, base: int | None = None) -> None:
    fxrates.rates(island)[str(other_id)] = rate
    if base is not None:
        island_state(island).setdefault(merchant.FX_BASE, {})[str(other_id)] = base


def _clear_merchant_market(
    game,
    world,
    island,
    good: str,
    side: str,
    qty: int,
) -> tuple[int, dict[str, int]]:
    """単一財の海外商人注文を相手注文 qty と板寄せ・精算し、(約定価格, 統計) を返す。"""
    ctx = context(game, world)
    books_by_good: dict[str, Book] = {}
    rates = {f.id: 0 for f in island.facilities}
    island.stats.clear()
    island.scratch.pop(balance.KEY, None)
    Market()._trade_orders(island, ctx, books_by_good, rates, 0)
    book = books_by_good[good]
    # 商人の相手以外の注文を外して制御した量 qty だけ約定させる
    if side == "import":
        book.buys = []
        book.sells = [(o, p) for o, p in book.sells if p.kind == MERCHANT]
        merchant_price = book.sells[0][0].limit or 1
        party = Party("household", "hh:general", Payer(ledger.CB))
        limit = max(merchant_price * 2, 10**6)
        party.reserved = money_of(limit, qty)
        funds.commit(island, party.payer, party.reserved)
        book.buys.append((Order(qty, limit), party))
        book.sells = [(Order(qty, book.sells[0][0].limit), book.sells[0][1])]
        ref = merchant_price
    else:
        stock.add(island.warehouse, good, qty, world.turn, game.defs.goods)
        book.sells = []
        book.buys = [(o, p) for o, p in book.buys if p.kind == MERCHANT]
        merchant_bid = book.buys[0][0].limit or 1
        party = Party("warehouse", ledger.GOV, Payer(ledger.GOV))
        book.sells.append((Order(qty, 1), party))
        book.buys = [(Order(qty, merchant_bid, book.buys[0][0].priority), book.buys[0][1])]
        ref = merchant_bid
    res = auction.clear([o for o, _ in book.buys], [o for o, _ in book.sells], ref, width=0)
    transport = Market._transport_entity(island, ctx)
    routes = freight_rates.Routes(island, ctx.defs)
    Market()._settle(island, ctx, good, book, res, transport, {}, routes)
    for payer_pool in [p for _, p in book.buys]:
        if payer_pool.reserved > 0:
            funds.release(island, payer_pool.payer, payer_pool.reserved)
    for _, p in book.sells:
        if p.kind == MERCHANT and p.reserved > 0:
            funds.release(island, MERCHANT_GAP, p.reserved)
    balance.write_stats(island)
    return res.price, dict(island.stats)


def test_off_keeps_cpi_pricing_and_ignores_fx():
    """既定（fx_linked=False）は為替を無視して retail.cpi に連動し、状態補完も書き込まない。"""
    game = load_game()
    config = game.config
    assert not merchant.fx_linked_on(config)

    world = generate_world(1, 2, config, game.defs)
    island = world.islands[1]
    turn = 10
    island_state(island)["merchant_from"] = turn
    island.economy.cpi_history = [100.0]

    off_100 = merchant.offers(island, game.defs, config, turn)
    bid_100 = merchant.bids(island, game.defs, config, turn)
    _set_rate(island, 2, 15000, base=10000)

    assert merchant.uses_fx(island, config) is False
    assert merchant.offers(island, game.defs, config, turn) == off_100
    assert merchant.bids(island, game.defs, config, turn) == bid_100

    # 物価を 2 倍にすれば従来どおり価格が追随する
    island.economy.cpi_history = [100.0, 200.0]
    off_200 = {g: p for g, _, p in merchant.offers(island, game.defs, config, turn)}
    for g, _, p in off_100:
        assert off_200[g] > p

    # 食料商人も OFF では為替を無視し来始め cpi を使う
    food_merchant.state_of(island)["active"] = True
    food_merchant.state_of(island)["cpi"] = 1.25
    food_merchant.state_of(island)["seen"] = {
        "unmet": 5 * QUANTITY_SCALE,
        "others_unsold": False,
        "sold": 0,
        "cpi": 1.25,
    }
    good = food_merchant.good_of(config)
    base_grain = initial_prices(game.defs, config, island.resources)[good]
    _, _, f_price = food_merchant.offer(island, game.defs, config, 0)
    assert f_price == scale_price(base_grain, config.get("foreign_merchant.multiplier") * 1.25)

    # OFF のまま trade 段を実行しても補完キーを書き込まない
    world2 = generate_world(2, 2, config, game.defs)
    for _ in range(3):
        game.engine.run_turn(world2)
    for isl in world2.islands.values():
        tr = isl.ext.get(KEY, {})
        assert merchant.FX_INVERSE not in tr
        assert merchant.FX_BASE not in tr


def test_on_fx_100_to_110_raises_local_price_and_keeps_foreign_payment_exact():
    """外貨単価と数量を固定し 1 外貨=100→110 で自国通貨建て原価が +10% になり、
    為替で割り戻した外貨支払額・受取額が外貨単価×数量に一致する（Codex #8869 ①）。"""
    game = _fx_game(enabled=True)
    config = game.config
    # 1 外貨=100→110 が切り捨て端数なしで +10% となる外貨単価（1000）を検証
    w_base = generate_world(1, 2, config, game.defs)
    isl_check = w_base.islands[1]
    _set_rate(isl_check, 2, 10000, base=10000)
    assert merchant.local_price(1000, 1.0, isl_check, config) == 1000
    _set_rate(isl_check, 2, 11000, base=10000)
    assert merchant.local_price(1000, 1.0, isl_check, config) == 1100

    # 実市場決済でも外貨支払額・受取額が外貨単価×数量に一致し、円建てが為替に比例する
    qty = 10 * QUANTITY_SCALE
    foreign_sell = {}
    foreign_buy = {}
    paid_by_rate = {}
    sold_by_rate = {}

    for rate in (10000, 11000):
        world = generate_world(1, 2, config, game.defs)
        world.turn = 9
        island = world.islands[1]
        turn = 10
        island.economy.started = 1
        island_state(island)["since"] = 1
        island_state(island)["merchant_from"] = turn
        island.economy.cpi_history = [100.0]
        _set_rate(island, 2, rate, base=10000)
        ledger.pay(island, ledger.CB, ledger.GOV, 10**12, "trade")

        base_p = initial_prices(game.defs, config, base_resources(island))
        mult = config.get("foreign_merchant.multiplier")
        buy_mult = config.get("foreign_merchant.buy_multiplier")
        offers = {g: p for g, _, p in merchant.offers(island, game.defs, config, turn)}
        bids = {g: p for g, _, p in merchant.bids(island, game.defs, config, turn)}
        for g, p in offers.items():
            fu = merchant.foreign_unit_price(base_p[g], mult)
            foreign_sell[g] = fu
            assert p == max(1, fu * rate // BASIS)
        for g, p in bids.items():
            fb = merchant.foreign_unit_price(base_p[g], buy_mult)
            foreign_buy[g] = fb
            assert p == max(1, fb * rate // BASIS)

        # 輸入側（merchant.offers）を 10 単位約定
        w_imp = copy.deepcopy(world)
        i_imp = w_imp.islands[1]
        _, st_imp = _clear_merchant_market(game, w_imp, i_imp, "coal", "import", qty)
        paid_by_rate[rate] = st_imp["trade.merchant"]
        assert st_imp["bop.liabilities.merchant"] == st_imp["trade.merchant"]
        assert st_imp["trade.merchant"] == money_of(offers["coal"], qty)

        # 輸出側（merchant.bids）を 10 単位約定
        w_exp = copy.deepcopy(world)
        i_exp = w_exp.islands[1]
        _, st_exp = _clear_merchant_market(game, w_exp, i_exp, "coal", "export", qty)
        sold_by_rate[rate] = st_exp["trade.merchant_sold"]
        assert st_exp["bop.assets.merchant"] == st_exp["trade.merchant_sold"]
        assert st_exp["trade.merchant_sold"] == money_of(bids["coal"], qty)

    # 100 → 110 で自国通貨建て約定額が +10%（1単位未満の切り捨て誤差を除き一致）し、外貨支払額が一致
    assert paid_by_rate[11000] == money_of(max(1, foreign_sell["coal"] * 11000 // BASIS), qty)
    assert sold_by_rate[11000] == money_of(max(1, foreign_buy["coal"] * 11000 // BASIS), qty)
    assert abs(paid_by_rate[11000] - paid_by_rate[10000] * 110 // 100) <= qty // QUANTITY_SCALE
    assert abs(sold_by_rate[11000] - sold_by_rate[10000] * 110 // 100) <= qty // QUANTITY_SCALE
    # 10 単位数量を為替レートで割り戻した外貨額 = 外貨単価 × 数量（単価切り捨て端数分以内）
    expected_fx_paid = money_of(foreign_sell["coal"], qty)
    expected_fx_sold = money_of(foreign_buy["coal"], qty)
    unit_tol = qty // QUANTITY_SCALE
    assert round(paid_by_rate[10000] * BASIS / 10000) == expected_fx_paid
    assert abs(paid_by_rate[11000] * BASIS / 11000 - expected_fx_paid) <= unit_tol
    assert round(sold_by_rate[10000] * BASIS / 10000) == expected_fx_sold
    assert abs(sold_by_rate[11000] * BASIS / 11000 - expected_fx_sold) <= unit_tol


def test_on_fixed_fx_with_rising_cpi_does_not_change_merchant_or_food_prices():
    """為替を固定して国内 CPI だけ動かしても商人と食料商人の価格は一切動かない（Codex #8869 ②）。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 2, config, game.defs)
    island = world.islands[1]
    turn = 10
    island_state(island)["merchant_from"] = turn
    _set_rate(island, 2, 10000, base=10000)

    food_merchant.state_of(island).update(
        {
            "active": True,
            "since": turn,
            "cpi": 3.5,
            "seen": {"unmet": 5 * QUANTITY_SCALE, "others_unsold": False, "sold": 0, "cpi": 3.5},
        }
    )

    island.economy.cpi_history = [100.0]
    mult_1 = merchant.multiplier(island, config, turn)
    offers_1 = merchant.offers(island, game.defs, config, turn)
    bids_1 = merchant.bids(island, game.defs, config, turn)
    food_1 = food_merchant.offer(island, game.defs, config, 0)

    # 国内 CPI を 2 倍・5 倍に動かしても旧 CPI 経路が残っていなければ不変
    for cpi in (200.0, 500.0):
        island.economy.cpi_history = [100.0, cpi]
        assert merchant.multiplier(island, config, turn) == mult_1
        assert merchant.offers(island, game.defs, config, turn) == offers_1
        assert merchant.bids(island, game.defs, config, turn) == bids_1
        assert food_merchant.offer(island, game.defs, config, 0) == food_1


def test_on_inverse_only_pair_matches_direct_rate_exactly():
    """逆向きレートしか取得できない決済通貨発行国でも、直接レートと同額になる（Codex #8874）。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 3, config, game.defs)
    issuer = world.islands[1]
    member = world.islands[2]
    direct_island = world.islands[3]
    turn = 10

    # 資源・物価を揃えて比較
    issuer.resources = ["coal"]
    direct_island.resources = ["coal"]
    for isl in (issuer, member, direct_island):
        island_state(isl)["merchant_from"] = turn
        isl.economy.cpi_history = [100.0]

    # 初期状態（10000）を trade 段の update_fx で記録
    _set_rate(member, issuer.id, 10000)
    _set_rate(direct_island, 99, 10000)  # direct_island 側の対照ペア
    # ※ 99 は存在しない ID なので direct_island の FX_BASE は明示設定で基準化
    island_state(direct_island)[merchant.FX_BASE] = {"99": 10000}
    merchant.update_fx(world)
    assert fxrates.rates(issuer) == {}
    assert island_state(issuer)[merchant.FX_INVERSE] == {str(member.id): 10000}
    assert merchant.fx_rate(issuer) == 10000

    # 相手島 member の板で issuer 通貨が半値（5000）→ issuer 側から見ると相手通貨は 2 倍（20000）
    fxrates.rates(member)[str(issuer.id)] = 5000
    merchant.update_fx(world)
    fxrates.rates(direct_island)["99"] = 20000

    assert merchant.fx_rate(issuer) == 20000 == merchant.fx_rate(direct_island)
    assert merchant.multiplier(issuer, config, turn) == merchant.multiplier(
        direct_island, config, turn
    )
    assert merchant.offers(issuer, game.defs, config, turn) == merchant.offers(
        direct_island, game.defs, config, turn
    )
    assert merchant.bids(issuer, game.defs, config, turn) == merchant.bids(
        direct_island, game.defs, config, turn
    )

    # 食料商人も同額
    for isl in (issuer, direct_island):
        food_merchant.state_of(isl).update(
            {
                "active": True,
                "since": turn,
                "cpi": 1.0,
                "seen": {
                    "unmet": 5 * QUANTITY_SCALE,
                    "others_unsold": False,
                    "sold": 0,
                    "cpi": 1.0,
                },
            }
        )
    assert food_merchant.offer(issuer, game.defs, config, 0) == food_merchant.offer(
        direct_island, game.defs, config, 0
    )

    # 自島に直接 rates がある場合は、逆数補完（20000）より直接レート（15000）が優先される
    fxrates.rates(issuer)[str(member.id)] = 15000
    assert merchant.fx_rate(issuer) == 15000


def test_on_base_rate_normalization_for_non_unit_initial_rate():
    """初観測レートが 1.0（10000）でなくとも基準時点を 1.0 に正規化し、そこからの変動率で動く。"""
    game = load_game()
    world = generate_world(1, 2, game.config, game.defs)
    island = world.islands[1]
    other = world.islands[2]

    # 初観測レートが 20000（平均賃金比 2.0）で開始
    fxrates.rates(island)[str(other.id)] = 20000
    merchant.update_fx(world)
    assert island_state(island)[merchant.FX_BASE] == {str(other.id): 20000}
    assert merchant.fx_rate(island) == 10000  # 基準時点は 1.0 倍（10000）

    # 基準レートから +10% 通貨安（20000 → 22000）で指数も 11000（+10%）になる
    fxrates.rates(island)[str(other.id)] = 22000
    merchant.update_fx(world)
    assert island_state(island)[merchant.FX_BASE] == {str(other.id): 20000}
    assert merchant.fx_rate(island) == 11000


def test_on_multiple_rates_normalized_geometric_mean_and_order_independence():
    """複数通貨ペア時は正規化価格指数の幾何平均になり、登録順によらない。"""
    game = load_game()
    world = generate_world(1, 3, game.config, game.defs)
    isl = world.islands[1]

    # ペア2: 基準 10000 → 10000（指数 10000）
    # ペア3: 基準 20000 → 80000（指数 40000）
    # 幾何平均 = sqrt(10000 * 40000) = 20000
    fxrates.rates(isl)["2"] = 10000
    fxrates.rates(isl)["3"] = 20000
    merchant.update_fx(world)
    fxrates.rates(isl)["3"] = 80000
    assert merchant.fx_rate(isl) == 20000

    # 逆順登録でも同値
    world2 = generate_world(1, 3, game.config, game.defs)
    isl2 = world2.islands[1]
    fxrates.rates(isl2)["3"] = 20000
    fxrates.rates(isl2)["2"] = 10000
    merchant.update_fx(world2)
    fxrates.rates(isl2)["3"] = 80000
    assert merchant.fx_rate(isl2) == 20000


def test_on_isolated_island_without_rates_falls_back_to_cpi():
    """為替の組が 0 本の孤立島では fx_linked=True でも従来どおり国内 CPI にフォールバックする。"""
    game_off = _fx_game(enabled=False)
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 1, config, game.defs)
    island = world.islands[1]
    turn = 10
    island_state(island)["merchant_from"] = turn
    island.economy.cpi_history = [100.0, 150.0]

    assert merchant.fx_rate(island) is None
    assert merchant.uses_fx(island, config) is False
    assert (
        merchant.multiplier(island, config, turn) == config.get("foreign_merchant.multiplier") * 1.5
    )
    assert merchant.offers(island, game.defs, config, turn) == merchant.offers(
        island, game.defs, game_off.config, turn
    )

    food_merchant.state_of(island).update(
        {
            "active": True,
            "since": turn,
            "cpi": 2.0,
            "seen": {"unmet": 5 * QUANTITY_SCALE, "others_unsold": False, "sold": 0, "cpi": 2.0},
        }
    )
    assert food_merchant.offer(island, game.defs, config, 0) == food_merchant.offer(
        island, game.defs, game_off.config, 0
    )


def test_on_planned_economy_price_gap_and_bop_stay_balanced():
    """計画経済島で通貨安により商人価格が上がっても、価格差補助・国際収支・帳簿が釣り合う。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 6, config, game.defs)
    world.turn = 9
    planned = next(i for i in world.islands.values() if i.regime["economy"] == "planned")
    other = next(i for i in world.islands.values() if i.id != planned.id)
    turn = 10
    planned.economy.started = 1
    island_state(planned)["since"] = 1
    island_state(planned)["merchant_from"] = turn
    planned.economy.cpi_history = [100.0]
    planning.state_of(planned)["prices"] = dict(planned.economy.prices)
    _set_rate(planned, other.id, 15000, base=10000)
    ledger.pay(planned, ledger.CB, ledger.GOV, 10**12, "trade")

    offers = {g: p for g, _, p in merchant.offers(planned, game.defs, config, turn)}
    fixed = planned.economy.prices["coal"]
    assert offers["coal"] > fixed

    qty = 5 * QUANTITY_SCALE
    _, st = _clear_merchant_market(game, world, planned, "coal", "import", qty)
    expected_total = money_of(offers["coal"], qty)
    expected_fixed = money_of(fixed, qty)
    assert st["trade.merchant"] == expected_total
    assert st["trade.merchant_gap"] == expected_total - expected_fixed
    assert st["bop.liabilities.merchant"] == expected_total
    assert st["bop.goods"] == -expected_total
    assert books.sector(planned, books.TRADE).get("imports", 0) == expected_fixed

    # 実エンジンで fx_linked=True の複数島世界を数ターン回しても貿易・帳簿・BOP の整合が崩れない
    game_on = _fx_game(enabled=True)
    world_run = generate_world(1, 4, game_on.config, game_on.defs)
    for _ in range(5):
        game_on.engine.run_turn(world_run)
        assert check(world_run) == []
        for isl in world_run.islands.values():
            if isl.has_economy and "bop.current" in isl.stats:
                assert isl.stats["bop.current"] == isl.stats["bop.financial"]
