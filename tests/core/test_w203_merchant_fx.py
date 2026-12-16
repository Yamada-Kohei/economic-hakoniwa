"""W-203（C13）海外の商人と為替レートの連動（foreign_merchant.fx_linked）の試験。

- 既定（切）では従来どおり小売りの物価指数 retail.cpi に従い、為替レートを無視し、trade 段でも
  為替補完・連鎖状態（merchant_fx_inverse / merchant_fx_index / merchant_fx_anchor_cpi /
  merchant_fx_prev）を書き込まない。
- 入では初めて為替が付いた月（旧セーブ途中 ON も含む）にその時点の物価水準（通常商人は retail.cpi、
  滞在中の食料商人は来訪時 cpi）を一度だけ引き継いで提示単価の段差をなくし、以後は自島 rates
  優先＋相手側逆数補完の相手・取得元（直接/逆数）とも共通するペアの変化率（幾何平均）で
  連鎖実効為替指数を更新して scale_price で一括丸めする。国内 CPI との二重連動を切る。
- 一度為替に接続した島は全ペア離脱中も国内 CPI へ戻さず直前指数を据え置き、一度も為替がない
  純粋孤立島だけ従来どおり国内 CPI（食料商人は来始め cpi）にフォールバックする。
"""

from __future__ import annotations

import copy
import json

import pytest

from hakoniwa_core import ledger, simulate, stock
from hakoniwa_core.economy import Payer, books, funds, retail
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


def _set_rate(
    island,
    other_id: int,
    rate: int,
    base: int | None = None,
    src: str = merchant.SRC_DIRECT,
) -> None:
    fxrates.rates(island)[str(other_id)] = rate
    if base is not None:
        st = island_state(island)
        st.setdefault(merchant.FX_INDEX, 1.0)
        st.setdefault(merchant.FX_ANCHOR_CPI, retail.cpi(island))
        st.setdefault(merchant.FX_PREV, {})[str(other_id)] = [base, src]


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
        assert merchant.FX_INDEX not in tr
        assert merchant.FX_ANCHOR_CPI not in tr
        assert merchant.FX_PREV not in tr


def test_on_fx_100_to_110_raises_local_price_and_keeps_foreign_payment_exact():
    """基準単価と数量を固定し 1 外貨=100→110 で自国通貨建て原価が +10% になり、
    為替で割り戻した外貨支払額・受取額が基準単価×数量に一致する（Codex #8869 ①・#8886）。"""
    game = _fx_game(enabled=True)
    config = game.config
    # 1 外貨=100→110 が切り捨て端数なしで +10% となる単価（1000）と scale_price 一括丸めを検証
    w_base = generate_world(1, 2, config, game.defs)
    isl_check = w_base.islands[1]
    _set_rate(isl_check, 2, 10000, base=10000)
    assert merchant.local_price(1000, 1.0, isl_check, config) == 1000
    _set_rate(isl_check, 2, 11000, base=10000)
    assert merchant.local_price(1000, 1.0, isl_check, config) == 1100

    # 実市場決済でも外貨支払額・受取額が基準単価×数量に一致し、円建てが為替に比例する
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
        buy_mult = config.get("foreign_merchant").get("buy_multiplier", 0)
        offers = {g: p for g, _, p in merchant.offers(island, game.defs, config, turn)}
        bids = {g: p for g, _, p in merchant.bids(island, game.defs, config, turn)}
        for g, p in offers.items():
            foreign_sell[g] = scale_price(base_p[g], mult)
            assert p == scale_price(base_p[g], mult * (rate / BASIS))
        for g, p in bids.items():
            foreign_buy[g] = scale_price(base_p[g], buy_mult)
            assert p == scale_price(base_p[g], buy_mult * (rate / BASIS))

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
    assert paid_by_rate[11000] == money_of(scale_price(base_p["coal"], mult * (11000 / BASIS)), qty)
    assert sold_by_rate[11000] == money_of(
        scale_price(base_p["coal"], buy_mult * (11000 / BASIS)), qty
    )
    assert abs(paid_by_rate[11000] - paid_by_rate[10000] * 110 // 100) <= 2 * (
        qty // QUANTITY_SCALE
    )
    assert abs(sold_by_rate[11000] - sold_by_rate[10000] * 110 // 100) <= 2 * (
        qty // QUANTITY_SCALE
    )
    # 10 単位数量を為替レートで割り戻した外貨額 = 基準単価 × 数量（丸め端数以内）
    expected_fx_paid = money_of(foreign_sell["coal"], qty)
    expected_fx_sold = money_of(foreign_buy["coal"], qty)
    unit_tol = 2 * (qty // QUANTITY_SCALE)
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
    island.economy.cpi_history = [100.0]
    island_state(island)["merchant_from"] = turn
    _set_rate(island, 2, 10000, base=10000)

    food_merchant.state_of(island).update(
        {
            "active": True,
            "since": turn,
            "cpi": 3.5,
            food_merchant.FX_ANCHOR_CPI: 3.5,
            "seen": {"unmet": 5 * QUANTITY_SCALE, "others_unsold": False, "sold": 0, "cpi": 3.5},
        }
    )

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
    fxrates.rates(member)[str(issuer.id)] = 10000
    fxrates.rates(direct_island)["99"] = 10000  # direct_island 側の対照ペア
    merchant.update_fx(world)
    assert fxrates.rates(issuer) == {}
    assert island_state(issuer)[merchant.FX_INVERSE] == {str(member.id): 10000}
    assert merchant.fx_rate(issuer) == 10000
    assert merchant.fx_rate(direct_island) == 10000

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

    # 直接レート（15000）が追加された切替ターンは取得元変更のため急落せず 20000 を維持し、
    # update_fx 後は直接レートが優先記録されて以後は直接レートの変動のみに追随する
    fxrates.rates(issuer)[str(member.id)] = 15000
    assert merchant.fx_rate(issuer) == 20000
    merchant.update_fx(world)
    assert island_state(issuer)[merchant.FX_PREV][str(member.id)] == [15000, merchant.SRC_DIRECT]
    fxrates.rates(member)[str(issuer.id)] = 2500  # 逆数側は変動しても直接優先で無視される
    fxrates.rates(issuer)[str(member.id)] = 16500  # 直接 +10%
    assert merchant.fx_rate(issuer) == 22000


def test_on_base_rate_normalization_for_non_unit_initial_rate():
    """初観測レートが 1.0（10000）でなくとも基準時点を 1.0 に正規化し、そこからの変動率で動く。"""
    game = load_game()
    world = generate_world(1, 2, game.config, game.defs)
    island = world.islands[1]
    other = world.islands[2]

    # 初観測レートが 20000（平均賃金比 2.0）で開始
    fxrates.rates(island)[str(other.id)] = 20000
    merchant.update_fx(world)
    assert island_state(island)[merchant.FX_INDEX] == pytest.approx(1.0)
    assert island_state(island)[merchant.FX_PREV] == {str(other.id): [20000, merchant.SRC_DIRECT]}
    assert merchant.fx_rate(island) == 10000  # 基準時点は 1.0 倍（10000）

    # 基準レートから +10% 通貨安（20000 → 22000）で指数も 11000（+10%）になる
    fxrates.rates(island)[str(other.id)] = 22000
    merchant.update_fx(world)
    assert island_state(island)[merchant.FX_INDEX] == pytest.approx(1.1)
    assert island_state(island)[merchant.FX_PREV] == {str(other.id): [22000, merchant.SRC_DIRECT]}
    assert merchant.fx_rate(island) == 11000


def test_on_multiple_rates_normalized_geometric_mean_and_order_independence():
    """複数通貨ペア時は変化率の幾何平均で連鎖し、登録順によらない。"""
    game = load_game()
    world = generate_world(1, 3, game.config, game.defs)
    isl = world.islands[1]

    # ペア2: 10000 → 10000（変化率 1.0）
    # ペア3: 20000 → 80000（変化率 4.0）
    # 幾何平均 = sqrt(1.0 * 4.0) = 2.0 → 20000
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


def test_on_pair_addition_does_not_jump_and_chains_from_common_pairs():
    """既存ペア 2.0 に新規ペア 1.0 を追加しても指数は下がらず、共通ペアの変化率で連鎖する。"""
    game = load_game()
    world = generate_world(1, 4, game.config, game.defs)
    isl = world.islands[1]

    # ペア2 が 1.0 → 2.0 に上昇（指数 20000）
    fxrates.rates(isl)["2"] = 10000
    merchant.update_fx(world)
    fxrates.rates(isl)["2"] = 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000

    # 新規ペア3（初観測 1.0）を追加しても既存ペアが不動なら 1.414 に落ちず 20000 を維持
    fxrates.rates(isl)["3"] = 10000
    assert merchant.fx_rate(isl) == 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000

    # ペア2 が +10%（20000→22000）動くと同時に新規ペア4（15000）が加わっても、共通ペア2・3 の
    # 変化率（sqrt(1.1 * 1.0)）だけ反映し新ペアの初観測水準に引っ張られない
    fxrates.rates(isl)["2"] = 22000
    fxrates.rates(isl)["4"] = 15000
    expected_with_3 = round(20000 * (1.1**0.5))
    assert merchant.fx_rate(isl) == expected_with_3
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == expected_with_3

    # 次ターンからは新規ペア4 の変動も幾何平均変化率に算入される
    fxrates.rates(isl)["3"] = 12100  # +21%
    fxrates.rates(isl)["4"] = 16500  # +10%
    # 共通3ペア変化率 = (1.0 * 1.21 * 1.1)**(1/3)
    merchant.update_fx(world)
    expected_next = round(20000 * (1.1**0.5) * ((1.21 * 1.1) ** (1 / 3)))
    assert merchant.fx_rate(isl) == expected_next


def test_on_pair_removal_and_rejoin_do_not_jump():
    """構成ペアの離脱と別レートでの復帰でも指数は不連続に跳ばない。"""
    game = load_game()
    world = generate_world(1, 3, game.config, game.defs)
    isl = world.islands[1]

    # ペア2・3 で開始し、ペア2 のみ 4 倍（幾何平均 = 2.0 → 20000）
    fxrates.rates(isl)["2"] = 10000
    fxrates.rates(isl)["3"] = 10000
    merchant.update_fx(world)
    fxrates.rates(isl)["2"] = 40000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000

    # ペア3 が離脱しても、残るペア2 が不動なら 40000 に跳ねず 20000 を維持
    fxrates.rates(isl).pop("3")
    assert merchant.fx_rate(isl) == 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000

    # 離脱中にペア2 が +10%（40000→44000）動けば指数は 22000
    fxrates.rates(isl)["2"] = 44000
    assert merchant.fx_rate(isl) == 22000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 22000

    # ペア3 が別の水準（15000）で復帰しても、ペア2 が不動なら 22000 を維持
    fxrates.rates(isl)["3"] = 15000
    assert merchant.fx_rate(isl) == 22000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 22000

    # 復帰後、ペア3 が +21%（15000→18150）動けば 22000 * sqrt(1.0 * 1.21) = 24200
    fxrates.rates(isl)["3"] = 18150
    assert merchant.fx_rate(isl) == 24200
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 24200


def test_on_all_pairs_removed_holds_index_and_rejoins_continuously():
    """一度接続した後の全ペア離脱中は国内 CPI へ戻さず指数と単価を据え置き、復帰時も連続再開。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 3, config, game.defs)
    isl = world.islands[1]
    turn = 10
    island_state(isl)["merchant_from"] = turn
    isl.economy.cpi_history = [100.0, 150.0]

    fxrates.rates(isl)["2"] = 10000
    merchant.update_fx(world)
    fxrates.rates(isl)["2"] = 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000
    offers_before = merchant.offers(isl, game.defs, config, turn)
    bids_before = merchant.bids(isl, game.defs, config, turn)

    # 全ペア離脱 → uses_fx=True のまま fx_rate=20000 を据え置き、CPI が動いても単価が変わらない
    fxrates.rates(isl).clear()
    merchant.update_fx(world)
    isl.economy.cpi_history = [100.0, 320.0]
    assert merchant.fx_rate(isl) == 20000
    assert merchant.uses_fx(isl, config) is True
    assert merchant.multiplier(isl, config, turn) == pytest.approx(
        config.get("foreign_merchant.multiplier") * 1.5 * 2.0
    )
    assert merchant.offers(isl, game.defs, config, turn) == offers_before
    assert merchant.bids(isl, game.defs, config, turn) == bids_before
    assert island_state(isl)[merchant.FX_PREV] == {}
    assert island_state(isl)[merchant.FX_INDEX] == pytest.approx(2.0)

    # 別ペア3 で再接続すると観測記録のみで直前指数 20000 を維持（ジャンプしない）
    fxrates.rates(isl)["3"] = 15000
    assert merchant.uses_fx(isl, config) is True
    assert merchant.fx_rate(isl) == 20000
    assert merchant.offers(isl, game.defs, config, turn) == offers_before
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 20000
    assert merchant.offers(isl, game.defs, config, turn) == offers_before

    # 再接続後の変動（+10%）で 22000 に連動
    fxrates.rates(isl)["3"] = 16500
    assert merchant.fx_rate(isl) == 22000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 22000


def test_on_inverse_pair_addition_removal_and_promotion_to_direct():
    """逆数補完のみの島でペア追加・離脱・直接レートへの昇格が起きても指数が跳ばない。"""
    game = load_game()
    world = generate_world(1, 3, game.config, game.defs)
    issuer = world.islands[1]
    member2 = world.islands[2]
    member3 = world.islands[3]

    # member2 との逆数補完のみで 10000 → 20000 へ推移
    fxrates.rates(member2)[str(issuer.id)] = 10000
    merchant.update_fx(world)
    fxrates.rates(member2)[str(issuer.id)] = 5000
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000

    # member3 が逆数補完に加わっても 20000 を維持
    fxrates.rates(member3)[str(issuer.id)] = 10000
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000

    # member2 が離脱しても 20000 を維持
    fxrates.rates(member2).pop(str(issuer.id))
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000

    # issuer 側に member3 への直接レートが追加された切替月は、取得元変更のため急落せず 20000 維持
    fxrates.rates(issuer)[str(member3.id)] = 10000
    assert merchant.fx_rate(issuer) == 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000

    # 翌ターンに直接レートが +10% 動けば 22000 に連動
    fxrates.rates(issuer)[str(member3.id)] = 11000
    assert merchant.fx_rate(issuer) == 22000


def test_on_first_connect_add_remove_all_rejoin_and_staying_food_merchant_have_no_price_jump():
    """CPI=2.0 の島で初接続・CPI変動・追加・全消失・復帰・滞在中食料商人の提示単価に段差なし。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 4, config, game.defs)
    isl = world.islands[1]
    turn = 20
    island_state(isl)["merchant_from"] = turn
    isl.economy.cpi_history = [100.0, 200.0]

    # 滞在中の食料商人（来訪時 CPI=1.37）を用意
    food_merchant.state_of(isl).update(
        {
            "active": True,
            "since": turn - 2,
            "cpi": 1.37,
            "seen": {"unmet": 5 * QUANTITY_SCALE, "others_unsold": False, "sold": 1, "cpi": 1.37},
        }
    )

    # 初接続前（純粋孤立状態）の実提示単価を記録
    offers_iso = merchant.offers(isl, game.defs, config, turn)
    bids_iso = merchant.bids(isl, game.defs, config, turn)
    mult_iso = merchant.multiplier(isl, config, turn)
    food_iso = food_merchant.offer(isl, game.defs, config, 0)
    assert offers_iso and bids_iso and food_iso is not None

    # 初めて為替が付いたターン（rates=["2": 18000] → update_fx）でも提示単価は 1 円も跳ばない
    fxrates.rates(isl)["2"] = 18000
    assert merchant.offers(isl, game.defs, config, turn) == offers_iso
    assert merchant.bids(isl, game.defs, config, turn) == bids_iso
    assert merchant.multiplier(isl, config, turn) == pytest.approx(mult_iso)
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    merchant.update_fx(world)
    assert island_state(isl)[merchant.FX_ANCHOR_CPI] == pytest.approx(2.0)
    assert food_merchant.state_of(isl)[food_merchant.FX_ANCHOR_CPI] == pytest.approx(1.37)
    assert food_merchant.state_of(isl)[food_merchant.FX_RATE] == BASIS
    assert merchant.offers(isl, game.defs, config, turn) == offers_iso
    assert merchant.bids(isl, game.defs, config, turn) == bids_iso
    assert merchant.multiplier(isl, config, turn) == pytest.approx(mult_iso)
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    # 以後、国内 CPI が 2.0 → 3.5 に動いても通常商人・滞在中食料商人とも単価不変
    isl.economy.cpi_history = [100.0, 350.0]
    assert merchant.offers(isl, game.defs, config, turn) == offers_iso
    assert merchant.bids(isl, game.defs, config, turn) == bids_iso
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    # ペア 3 追加（10000）でも全提示単価不変
    fxrates.rates(isl)["3"] = 10000
    merchant.update_fx(world)
    assert merchant.offers(isl, game.defs, config, turn) == offers_iso
    assert merchant.bids(isl, game.defs, config, turn) == bids_iso
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    # ペア 2 のみ +20%（18000→21600）→ 指数 = sqrt(1.2)
    fxrates.rates(isl)["2"] = 21600
    merchant.update_fx(world)
    fx_idx = round((1.2**0.5) * BASIS)
    assert merchant.fx_rate(isl) == fx_idx
    base_reg = initial_prices(game.defs, config, base_resources(isl))
    mult = config.get("foreign_merchant.multiplier")
    buy_mult = config.get("foreign_merchant.buy_multiplier")
    assert {g: p for g, _, p in merchant.offers(isl, game.defs, config, turn)} == {
        g: scale_price(base_reg[g], mult * 2.0 * (fx_idx / BASIS)) for g, _, _ in offers_iso
    }
    assert {g: p for g, _, p in merchant.bids(isl, game.defs, config, turn)} == {
        g: scale_price(base_reg[g], buy_mult * 2.0 * (fx_idx / BASIS)) for g, _, _ in bids_iso
    }
    grain = food_merchant.good_of(config)
    base_grain = initial_prices(game.defs, config, isl.resources)[grain]
    # 滞在中の食料商人は FX-73 に従い初接続時の指数（BASIS）と基準物価（1.37）で固定される
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    offers_pre_drop = merchant.offers(isl, game.defs, config, turn)
    bids_pre_drop = merchant.bids(isl, game.defs, config, turn)
    food_pre_drop = food_merchant.offer(isl, game.defs, config, 0)

    # 全ペア消失 + CPI を 5.0 へ変更しても提示単価が一切動かない（据え置き）
    fxrates.rates(isl).clear()
    merchant.update_fx(world)
    isl.economy.cpi_history = [100.0, 500.0]
    assert merchant.uses_fx(isl, config) is True
    assert merchant.offers(isl, game.defs, config, turn) == offers_pre_drop
    assert merchant.bids(isl, game.defs, config, turn) == bids_pre_drop
    assert food_merchant.offer(isl, game.defs, config, 0) == food_pre_drop

    # 別ペア 4（15000）で復帰したターンも据え置き、翌ターン +10%（16500）で通常商人は連動するが、
    # 滞在中の食料商人は引き続き来訪・初接続時の固定価格を維持する
    fxrates.rates(isl)["4"] = 15000
    assert merchant.offers(isl, game.defs, config, turn) == offers_pre_drop
    assert food_merchant.offer(isl, game.defs, config, 0) == food_pre_drop
    merchant.update_fx(world)
    assert merchant.offers(isl, game.defs, config, turn) == offers_pre_drop
    assert food_merchant.offer(isl, game.defs, config, 0) == food_pre_drop

    fxrates.rates(isl)["4"] = 16500
    merchant.update_fx(world)
    fx_idx2 = round((1.2**0.5) * 1.1 * BASIS)
    assert merchant.fx_rate(isl) == fx_idx2
    assert food_merchant.offer(isl, game.defs, config, 0) == food_iso

    # 滞在中食料商人が去ると fx_anchor_cpi・fx_rate が削除され、その後新規来訪した食料商人は
    # 通常商人と同じ merchant_fx_anchor_cpi（2.0）と来訪時指数（fx_idx2）で固定される
    food_merchant.remember(isl, 0, False, 0, 5.0, None, False)
    food_merchant.decide(isl, hungry=False, turn=turn + 1, enabled=True, fx_linked=True)
    assert food_merchant.FX_ANCHOR_CPI not in food_merchant.state_of(isl)
    assert food_merchant.FX_RATE not in food_merchant.state_of(isl)
    food_merchant.remember(isl, 5 * QUANTITY_SCALE, False, 0, 5.0, None, False)
    food_merchant.decide(isl, hungry=True, turn=turn + 2, enabled=True, fx_linked=True)
    assert food_merchant.state_of(isl)[food_merchant.FX_RATE] == fx_idx2
    _, _, food_new = food_merchant.offer(isl, game.defs, config, 0)
    assert food_new == scale_price(base_grain, mult * 2.0 * (fx_idx2 / BASIS))


def test_on_midgame_enable_preserves_exact_quotes_and_rounding_order():
    """旧セーブ途中 ON（rates あり・FX_INDEX 未記録）でも初ターン提示単価と丸め順が OFF と一致し、
    以後は為替のみに連続連動する（Codex #8885・#8886）。"""
    # scale_price 一括丸めの検証: 外貨単価を先に丸める 2 段階では 1 円ずれる例で直接検証
    game_on = _fx_game(enabled=True)
    game_off = _fx_game(enabled=False)
    world_r = generate_world(1, 2, game_on.config, game_on.defs)
    isl_r = world_r.islands[1]
    isl_r.economy.cpi_history = [100.0, 133.0]
    fxrates.rates(isl_r)["2"] = 15000
    # 101 * 1.5 * 1.33 = 201.495 -> 201（2段階だと floor(151*1.33)=200 で 1 ズレる）
    assert merchant.local_price(101, 1.5, isl_r, game_on.config) == merchant.local_price(
        101, 1.5, isl_r, game_off.config
    )
    assert merchant.local_price(101, 1.5, isl_r, game_on.config) == 201

    # 実際の島・滞在中食料商人で途中 ON 切り替え初ターンの全提示単価一致を検証
    world = generate_world(1, 2, game_on.config, game_on.defs)
    isl = world.islands[1]
    turn = 30
    island_state(isl)["merchant_from"] = turn
    isl.economy.cpi_history = [100.0, 200.0]
    fxrates.rates(isl)["2"] = 15000
    food_merchant.state_of(isl).update(
        {
            "active": True,
            "since": turn - 1,
            "cpi": 1.33,
            "seen": {"unmet": 5 * QUANTITY_SCALE, "others_unsold": False, "sold": 1, "cpi": 1.33},
        }
    )

    offers_off = merchant.offers(isl, game_off.defs, game_off.config, turn)
    bids_off = merchant.bids(isl, game_off.defs, game_off.config, turn)
    food_off = food_merchant.offer(isl, game_off.defs, game_off.config, 0)

    # FX_INDEX 未記録の初ターン（market 段）では OFF と 1 円も違わず完全一致
    assert merchant.fx_rate(isl) == BASIS
    assert merchant.offers(isl, game_on.defs, game_on.config, turn) == offers_off
    assert merchant.bids(isl, game_on.defs, game_on.config, turn) == bids_off
    assert food_merchant.offer(isl, game_on.defs, game_on.config, 0) == food_off

    # trade 段（update_fx）実行後も単価一致、その後 CPI を 4.0 へ動かしても不変
    merchant.update_fx(world)
    isl.economy.cpi_history = [100.0, 400.0]
    assert merchant.offers(isl, game_on.defs, game_on.config, turn) == offers_off
    assert merchant.bids(isl, game_on.defs, game_on.config, turn) == bids_off
    assert food_merchant.offer(isl, game_on.defs, game_on.config, 0) == food_off

    # 次ターンに 15000 → 16500（+10%）で通常商人は為替のみ +10% 連動するが、
    # 滞在中の食料商人は FX-73 に従い途中 ON 時点の固定価格（food_off）を維持し、
    # 去って来直したときに新指数 11000（と anchor 2.0）へ切り替わる
    fxrates.rates(isl)["2"] = 16500
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 11000
    base_reg = initial_prices(game_on.defs, game_on.config, base_resources(isl))
    mult = game_on.config.get("foreign_merchant.multiplier")
    assert {g: p for g, _, p in merchant.offers(isl, game_on.defs, game_on.config, turn)} == {
        g: scale_price(base_reg[g], mult * 2.0 * 1.1) for g, _, _ in offers_off
    }
    assert food_merchant.offer(isl, game_on.defs, game_on.config, 0) == food_off

    grain = food_merchant.good_of(game_on.config)
    base_grain = initial_prices(game_on.defs, game_on.config, isl.resources)[grain]
    food_merchant.remember(isl, 0, False, 0, 4.0, None, False)
    food_merchant.decide(isl, hungry=False, turn=turn + 1, enabled=True, fx_linked=True)
    food_merchant.remember(isl, 5 * QUANTITY_SCALE, False, 0, 4.0, None, False)
    food_merchant.decide(isl, hungry=True, turn=turn + 2, enabled=True, fx_linked=True)
    _, _, food_next = food_merchant.offer(isl, game_on.defs, game_on.config, 0)
    assert food_next == scale_price(base_grain, mult * 2.0 * 1.1)


def test_on_food_merchant_locks_fx_at_arrival_across_doubling_snapshot_and_rearrival():
    """FX-73（#8922・#8926・#8928）: 食料商人は来訪時の為替指数（例: 1.5）と anchor を固定し、
    滞在中に為替指数が 2 倍へ動いても保存・再開を挟んでも値段が変わらず、去って来直したら
    新しい指数で止め直す。既定切では固定キーを書かない。"""
    game = _fx_game(enabled=True)
    config = game.config
    game_off = _fx_game(enabled=False)
    world = generate_world(1, 2, config, game.defs)
    isl = world.islands[1]
    turn = 25
    island_state(isl)["merchant_from"] = turn
    isl.economy.cpi_history = [100.0, 200.0]

    # 為替初接続（CPI=2.0 で anchor=2.0）のあと、為替指数を 1.5（15000）へ動かす
    fxrates.rates(isl)["2"] = 10000
    merchant.update_fx(world)
    fxrates.rates(isl)["2"] = 15000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 15000
    assert merchant.anchor_cpi(isl) == pytest.approx(2.0)

    # 国内 CPI が 3.2 へ上がっている状態で食料商人が新規来訪
    isl.economy.cpi_history = [100.0, 320.0]
    food_merchant.remember(isl, 5 * QUANTITY_SCALE, False, 0, 3.2, None, False)
    assert food_merchant.decide(isl, hungry=True, turn=turn, enabled=True, fx_linked=True)

    st = food_merchant.state_of(isl)
    assert st[food_merchant.FX_ANCHOR_CPI] == pytest.approx(2.0)
    assert st[food_merchant.FX_RATE] == 15000

    grain = food_merchant.good_of(config)
    base_grain = initial_prices(game.defs, config, isl.resources)[grain]
    mult = config.get("foreign_merchant.multiplier")
    expected_arrival_price = scale_price(base_grain, mult * 2.0 * 1.5)
    offer_at_arrival = food_merchant.offer(isl, game.defs, config, 0)
    assert offer_at_arrival is not None
    assert offer_at_arrival[2] == expected_arrival_price

    # 滞在中に為替指数を 2 倍（1.5 → 3.0 = 30000）へ引き上げる
    fxrates.rates(isl)["2"] = 30000
    merchant.update_fx(world)
    assert merchant.fx_rate(isl) == 30000
    # 通常商人は 3.0 へ連動するが、滞在中の食料商人は来訪時 1.5 の値段から 1 円も変わらない
    base_reg = initial_prices(game.defs, config, base_resources(isl))
    reg_offers = dict((g, p) for g, _, p in merchant.offers(isl, game.defs, config, turn))
    assert reg_offers["coal"] == scale_price(base_reg["coal"], mult * 2.0 * 3.0)
    assert food_merchant.offer(isl, game.defs, config, 0) == offer_at_arrival

    # 保存・再開（snapshot_dict JSON 往復）を挟んでも、固定指数 15000 と来訪時指値が維持される
    payload = json.dumps(simulate.snapshot_dict(world), ensure_ascii=False)
    resumed_world, _ = simulate.world_from_snapshot_dict(json.loads(payload))
    resumed_isl = resumed_world.islands[1]
    assert merchant.fx_rate(resumed_isl) == 30000
    assert food_merchant.state_of(resumed_isl)[food_merchant.FX_RATE] == 15000
    assert food_merchant.state_of(resumed_isl)[food_merchant.FX_ANCHOR_CPI] == pytest.approx(2.0)
    assert food_merchant.offer(resumed_isl, game.defs, config, 0) == offer_at_arrival

    # 再開後の滞在継続ターン（前ターン売れた）でも来訪時の指値が続く
    food_merchant.remember(
        resumed_isl, 5 * QUANTITY_SCALE, False, 1 * QUANTITY_SCALE, 3.8, None, False
    )
    assert food_merchant.decide(
        resumed_isl, hungry=False, turn=turn + 1, enabled=True, fx_linked=True
    )
    offer_stay = food_merchant.offer(resumed_isl, game.defs, config, 0)
    assert offer_stay is not None
    assert offer_stay[2] == expected_arrival_price

    # 一度去ると固定キーが消え、次の来訪で新しい指数 3.0（30000）が固定されて値段が更新される
    food_merchant.remember(resumed_isl, 0, False, 0, 4.0, None, False)
    assert not food_merchant.decide(
        resumed_isl, hungry=False, turn=turn + 2, enabled=True, fx_linked=True
    )
    assert food_merchant.FX_RATE not in food_merchant.state_of(resumed_isl)
    assert food_merchant.FX_ANCHOR_CPI not in food_merchant.state_of(resumed_isl)

    food_merchant.remember(resumed_isl, 5 * QUANTITY_SCALE, False, 0, 4.0, None, False)
    assert food_merchant.decide(
        resumed_isl, hungry=True, turn=turn + 3, enabled=True, fx_linked=True
    )
    assert food_merchant.state_of(resumed_isl)[food_merchant.FX_RATE] == 30000
    assert food_merchant.state_of(resumed_isl)[food_merchant.FX_ANCHOR_CPI] == pytest.approx(2.0)
    offer_rearrival = food_merchant.offer(resumed_isl, game.defs, config, 0)
    assert offer_rearrival is not None
    expected_rearrival_price = scale_price(base_grain, mult * 2.0 * 3.0)
    assert offer_rearrival[2] == expected_rearrival_price
    assert expected_rearrival_price > expected_arrival_price

    # 既定切（fx_linked=False）での来訪・提示では固定キーを書き込まない
    world_off = generate_world(1, 2, game_off.config, game_off.defs)
    isl_off = world_off.islands[1]
    fxrates.rates(isl_off)["2"] = 15000
    food_merchant.remember(isl_off, 5 * QUANTITY_SCALE, False, 0, 1.8, None, False)
    assert food_merchant.decide(isl_off, hungry=True, turn=turn, enabled=True, fx_linked=False)
    assert food_merchant.offer(isl_off, game_off.defs, game_off.config, 0) is not None
    assert food_merchant.FX_RATE not in food_merchant.state_of(isl_off)
    assert food_merchant.FX_ANCHOR_CPI not in food_merchant.state_of(isl_off)


def test_on_source_switch_between_inverse_and_direct_does_not_jump():
    """逆数補完（20000）から直接レート（15000）へ切り替わっても 25% 急落せず、翌ターンから連鎖する
    （Codex #8885）。"""
    game = _fx_game(enabled=True)
    config = game.config
    world = generate_world(1, 3, config, game.defs)
    issuer = world.islands[1]
    member = world.islands[2]
    member3 = world.islands[3]
    turn = 10
    island_state(issuer)["merchant_from"] = turn
    issuer.economy.cpi_history = [100.0]

    # member の逆数補完のみで 10000 → 20000 へ上昇（指数 2.0）
    fxrates.rates(member)[str(issuer.id)] = 10000
    merchant.update_fx(world)
    fxrates.rates(member)[str(issuer.id)] = 5000  # 逆数 = 20000
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000
    offers_at_2 = merchant.offers(issuer, game.defs, config, turn)

    # 同じ相手 member に対して 25% 乖離した直接レート 15000 が追加されても、取得元切替（i -> d）
    # のため変化率対象から除外され、fx_rate=20000 と提示単価を維持する
    fxrates.rates(issuer)[str(member.id)] = 15000
    assert merchant.fx_rate(issuer) == 20000
    assert merchant.offers(issuer, game.defs, config, turn) == offers_at_2
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 20000
    assert merchant.offers(issuer, game.defs, config, turn) == offers_at_2
    assert island_state(issuer)[merchant.FX_PREV][str(member.id)] == [15000, merchant.SRC_DIRECT]

    # 翌ターンに直接レートが 15000 → 16500（+10%）に動けば 22000 に連鎖
    fxrates.rates(issuer)[str(member.id)] = 16500
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 22000

    # 直接レートが消えて逆数 25000 へ戻る逆方向切替（d -> i）でも跳ばず 22000 維持・翌T連鎖
    fxrates.rates(issuer).pop(str(member.id))
    fxrates.rates(member)[str(issuer.id)] = 4000  # 逆数 = 25000
    assert merchant.fx_rate(issuer) == 22000
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 22000
    assert island_state(issuer)[merchant.FX_PREV][str(member.id)] == [25000, merchant.SRC_INVERSE]

    # 別ペア member3 が併存する場合、取得元変更の member は除外して member3 の +10% のみ反映する
    fxrates.rates(issuer)[str(member3.id)] = 10000
    merchant.update_fx(world)
    fxrates.rates(issuer)[str(member3.id)] = 11000  # +10%
    fxrates.rates(issuer)[str(member.id)] = 18000  # 再び i -> d へ変更
    merchant.update_fx(world)
    assert merchant.fx_rate(issuer) == 24200  # 22000 * 1.1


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
