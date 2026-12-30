"""圏の値段の平均を、買い手のいた加盟国だけで出す（trade.bloc_average_buyers、FX-101。W-349）。

公開世界の掲示板 t/25 #80（倭国さん）: 売り買いのない国の電子機器の初値が、為替で決済通貨に直されて
圏の値段の平均に混じり、商社がその値段だけを見て買い手のいない圏へ輸出し、売れずに倉庫に残った。
入なら、平均はこのターンの島の市場に商社のほかの買い手のいた加盟国だけで出し、どの加盟国にもその買い手
がなく、圏の市場にも買いの注文がない財には圏の値段をつけない（前の値段も消す）。
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from hakoniwa_core import autoplan, stock
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.market import (
    GROUP_HOUSEHOLD,
    GROUP_MERCHANT,
    GROUP_PRIVATE,
    GROUP_STATE,
    GROUP_TRADER,
)
from hakoniwa_core.modules.trade import (
    MARKET_WHY,
    WHY_BUYERS,
    WHY_MONEY,
    check,
    market_buyers,
    market_leftovers,
)
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_TRADE, MarketRecord
from hakoniwa_core.trade import blocs, tradable_goods, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS
from tests.core.test_trade import _context, run
from tests.core.test_trade import traded as traded  # noqa: F401

SWITCH = "bloc_average_buyers"


@pytest.fixture(scope="module")
def game():
    """切り替えを切にした設定で世界を回す（買い手のいない財にも圏の値段がついた世界から始めて、入にした
    ときの違いを見る。2026-12-22 から既定は入）。"""
    game = load_game()
    game.config.raw["trade"][SWITCH] = False
    return game


@pytest.fixture
def switched(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], SWITCH, True)


def _bloc(world):
    found = blocs.blocs(world)
    assert found, "試験の世界に貿易圏がない"
    return found[0]


def _in_bloc_currency(world, bloc, member, good):
    island = world.islands[member]
    rate = fxrates.rate(island, bloc["currency"])
    return island.economy.prices[good] * BASIS // max(1, rate)


def _nobody_wants(world, bloc):
    """値段のある財のうち、どの加盟国にも商社のほかの買い手がなく、圏の買いもなかった財。"""
    users = set()
    for m in bloc["members"]:
        users |= market_buyers(world.islands[m])
    return [
        g
        for g in bloc["prices"]
        if g not in users and not bloc["demand"].get(g) and not blocs.fixed_price(bloc, g)
    ]


def test_switch_is_on_by_default():
    assert load_game().config.get(f"trade.{SWITCH}") is True


def test_market_buyers_counts_orders_and_waiting_buyers_but_not_traders_alone():
    island = SimpleNamespace(
        markets=[
            # 家計の買い（約定はない）
            MarketRecord("food", 100, 0, 5_000, 0, PRICE_TRADE, {GROUP_HOUSEHOLD: [5_000, 0]}),
            # 商社の輸出の仕入れだけ
            MarketRecord(
                "coal", 100, 3_000, 3_000, 9_000, PRICE_TRADE, {GROUP_TRADER: [3_000, 3_000]}
            ),
            # 商社と工場の両方
            MarketRecord(
                "steel",
                100,
                4_000,
                6_000,
                4_000,
                PRICE_TRADE,
                {GROUP_TRADER: [2_000, 2_000], GROUP_PRIVATE: [4_000, 2_000]},
            ),
            # 売りに出ていなくて注文しなかった量（持ち越しの記録。注文の別はない）
            MarketRecord("clothing", 100, 0, 1_200, 0, PRICE_CARRY),
            # 売りだけ
            MarketRecord("stone", 100, 0, 0, 7_000, PRICE_TRADE),
        ]
    )
    assert market_buyers(island) == {"food", "steel", "clothing"}


def test_home_average_counts_only_the_given_members(game, traded):
    world = copy.deepcopy(traded[0])
    bloc = _bloc(world)
    members = bloc["members"]
    assert len(members) >= 2
    good = "electronics"
    values = {m: _in_bloc_currency(world, bloc, m, good) for m in members}
    assert blocs.home_average(world, bloc, good) == sum(values.values()) // len(values)
    assert blocs.home_average(world, bloc, good, None) == blocs.home_average(world, bloc, good)
    first, second = members[0], members[1]
    assert blocs.home_average(world, bloc, good, [first]) == values[first]
    assert (
        blocs.home_average(world, bloc, good, [first, second])
        == (values[first] + values[second]) // 2
    )
    assert blocs.home_average(world, bloc, good, []) is None
    # 圏の値段があればそれが基準。なければ渡した加盟国の平均
    bloc["prices"][good] = 777
    assert blocs.reference(world, bloc, good, []) == 777
    del bloc["prices"][good]
    assert blocs.reference(world, bloc, good, [second]) == values[second]
    assert blocs.reference(world, bloc, good, []) is None


def test_forget_price_drops_the_price_and_the_last_record_but_keeps_history():
    bloc = {
        "prices": {"electronics": 1_000, "coal": 50},
        "history": {"electronics": [900, 1_000]},
        "volume": {"electronics": 3},
        "demand": {"electronics": 4},
        "supply": {"electronics": 5, "coal": 1},
    }
    blocs.forget_price(bloc, "electronics")
    assert bloc["prices"] == {"coal": 50}
    assert bloc["history"] == {"electronics": [900, 1_000]}
    assert "electronics" not in bloc["volume"]
    assert "electronics" not in bloc["demand"]
    assert bloc["supply"] == {"coal": 1}


def test_switched_off_the_bloc_keeps_prices_for_goods_nobody_wants(game, traded):
    """切（今まで）: 買い手のいない財にも、加盟国の値段の平均から圏の値段がつき続ける。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 1)
    assert check(world) == []
    assert _nobody_wants(world, _bloc(world)), "買い手のいない財がなく、入の試験が効いていない"


def test_switched_on_the_bloc_prices_only_goods_someone_wants(game, traded, switched):
    world = copy.deepcopy(traded[0])
    before = set(_bloc(world)["prices"])
    for _ in range(3):
        run(game, world, 1)
        assert check(world) == []
        bloc = _bloc(world)
        assert _nobody_wants(world, bloc) == []
    assert set(bloc["prices"]) < before  # 誰も欲しがらない財の値段は消えた


def test_switched_on_the_average_leaves_out_members_without_buyers(game, traded, switched):
    """買いも売りもない財の圏の値段は、商社のほかの買い手のいた加盟国の値段の平均へ寄せる（初値の国
    と、商社の輸出の仕入れだけの国を入れない）。"""
    world = copy.deepcopy(traded[0])
    checked = 0
    # そういう財があるかは世界の様子しだいなので、見つかるまで何ターンか回す
    for _ in range(12):
        run(game, world, 1)
        bloc = _bloc(world)
        for good, price in bloc["prices"].items():
            if (
                bloc["demand"].get(good)
                or bloc["supply"].get(good)
                or blocs.fixed_price(bloc, good)
            ):
                continue
            bidders = [m for m in bloc["members"] if good in market_buyers(world.islands[m])]
            if not bidders or len(bidders) == len(bloc["members"]):
                continue
            target = blocs.home_average(world, bloc, good, bidders)
            everyone = blocs.home_average(world, bloc, good)
            before = bloc["history"][good][-2]
            if target == everyone or before == target:
                continue
            # 値幅の中で、買い手のいた加盟国の平均の側へ動いた
            assert abs(price - target) < abs(before - target) or price == target
            checked += 1
        if checked:
            break
    assert checked, "買い手のいない加盟国のある、売り買いのない財がこの世界になかった"


def test_switched_on_unsold_exports_of_a_good_without_a_price_say_no_buyers(game, traded, switched):
    """値段を消したターンも、売りに出して売れなかった輸出の荷のわけは「圏の買いが足りない」
    （WHY_BUYERS。貿易の画面。前は板寄せの前に消したわけが書かれず空になった。2026-12-20 のネオンの
    見直し #9512）。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 1)
    bloc = _bloc(world)
    gone = sorted(g for g in bloc.get("history", {}) if g not in bloc["prices"])
    assert gone, "値段の消えた財がない"
    cargo = []
    for m in bloc["members"]:
        island = world.islands[m]
        if traders.is_planned(island):
            continue
        for f in traders_of(island, game.config):
            for good in gone:
                item = traders.entry(f, good)
                if stock.total(f.stock, good) > 0 or item.get("transit", 0) > 0:
                    continue
                item.update({"dir": traders.EXPORT, "bx": bloc["id"], "x": 0, "age": 0})
                item["held"] = [1_000, 1_000]
                stock.put_batches(f.stock, good, [[world.turn, 1_000]])
                cargo.append((f, good))
            break
    assert cargo
    run(game, world, 1)
    assert check(world) == []
    bloc = _bloc(world)
    checked = [
        (f, good) for f, good in cargo if good not in bloc["prices"] and stock.total(f.stock, good)
    ]
    assert checked, "値段の消えた財を売りに出した商社がない"
    for f, good in checked:
        item = traders.goods_of(f)[good]
        assert item[MARKET_WHY] == WHY_BUYERS
        assert item["why"] == WHY_BUYERS


def test_switched_on_a_member_buying_only_for_traders_is_left_out(game, traded, switched):
    """案 B（ネオンの見直し #9512・#9581）: 加盟国 A に商社のほかの買い手があり、加盟国 B
    には商社の輸出の仕入れだけがある財は、平均に A だけを入れる。買いも売りもない財の圏の
    値段は、B の値段を入れずに A の値段の水準へ寄る（案 C に戻ると B も入る）。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 1)
    bloc = _bloc(world)
    first, second = bloc["members"][:2]
    good = "electronics"
    for m in bloc["members"]:
        island = world.islands[m]
        island.markets = [r for r in island.markets if r.good != good]
    world.islands[first].markets.append(
        MarketRecord(good, 100, 1_000, 1_000, 1_000, PRICE_TRADE, {GROUP_PRIVATE: [1_000, 1_000]})
    )
    world.islands[second].markets.append(
        MarketRecord(good, 100, 2_000, 2_000, 5_000, PRICE_TRADE, {GROUP_TRADER: [2_000, 2_000]})
    )
    # B の値段は A の 4 倍ほどにしておく（平均に入れば分かる）
    a_value = _in_bloc_currency(world, bloc, first, good)
    b_island = world.islands[second]
    rate = fxrates.rate(b_island, bloc["currency"])
    b_island.economy.prices[good] = 4 * a_value * rate // BASIS + 1
    assert _in_bloc_currency(world, bloc, second, good) > 2 * a_value

    round_ = trade_stage._Round(world, _context(game, world))
    assert round_._bidders(bloc, good) == [first]
    assert round_._wanted(bloc, good)
    bloc["prices"].pop(good, None)
    assert blocs.reference(world, bloc, good, round_._bidders(bloc, good)) == a_value
    assert blocs.home_average(world, bloc, good, [first, second]) != a_value
    quiet = SimpleNamespace(demand=0, supply=0, low=1, high=10**15, price=0)
    price = trade_stage.bloc_price(
        quiet,
        [],
        [],
        a_value,
        None,
        lambda: blocs.home_average(world, bloc, good, round_._bidders(bloc, good)),
        False,
    )
    assert price == a_value


def test_switched_on_reexport_keeps_the_import_reason_when_the_price_goes(game, traded, switched):
    """値段がある状態から消えるターンに、輸入の荷を輸出し直す売り（FX-64）が売れなかったときは、圏の
    市場のわけ（MARKET_WHY）だけを「圏の買いが足りない」にし、輸入の側で先に書いたわけ（why）は
    上書きしない（ネオンの見直し #9581 の 2 番）。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 1)
    bloc = _bloc(world)
    gone = sorted(g for g in bloc.get("history", {}) if g not in bloc["prices"])
    assert gone, "値段の消えた財がない"
    cargo = []
    for m in bloc["members"]:
        island = world.islands[m]
        if traders.is_planned(island):
            continue
        for f in traders_of(island, game.config):
            for good in gone:
                item = traders.entry(f, good)
                if stock.total(f.stock, good) > 0 or item.get("transit", 0) > 0:
                    continue
                item.pop("bm", None)  # 輸入の注文（_import_order）は出さない
                item.update({"dir": traders.IMPORT, "age": 0, "why": WHY_MONEY})
                item[traders.REEXPORT] = 1_000
                item[traders.REEXPORT_BLOC] = bloc["id"]
                item[traders.REEXPORT_AGE] = 0
                item["held"] = [1_000, 1_000]
                stock.put_batches(f.stock, good, [[world.turn, 1_000]])
                cargo.append((f, good))
            break
    assert cargo
    for good in {g for _, g in cargo}:  # 前の値段を戻し、このターンに消えるようにする
        bloc["prices"][good] = bloc["history"][good][-1]
    run(game, world, 1)
    assert check(world) == []
    bloc = _bloc(world)
    checked = [
        (f, good) for f, good in cargo if good not in bloc["prices"] and stock.total(f.stock, good)
    ]
    assert checked, "値段の消えた財を輸出し直した商社がない"
    for f, good in checked:
        item = traders.goods_of(f)[good]
        assert item[MARKET_WHY] == WHY_BUYERS
        assert item["why"] == WHY_MONEY


@pytest.fixture
def sees_spare(game, monkeypatch, switched):
    monkeypatch.setitem(game.config.raw["trade"], "plan_sees_spare", True)


def test_market_leftovers_leave_out_the_goods_from_outside():
    """商社の荷と海外の商人の荷は数えず、島の売り手の売れ残りだけを数える。"""

    def record(good, sellers):
        return MarketRecord(good, 100, 0, 0, 0, PRICE_TRADE, {}, sellers)

    island = SimpleNamespace(
        markets=[
            record("crude_oil", {GROUP_PRIVATE: [9_000, 2_000]}),
            record("coal", {GROUP_PRIVATE: [5_000, 5_000]}),  # 売り切れ
            record("bauxite", {GROUP_TRADER: [4_000, 0]}),  # 商社の荷だけ
            record("fuel", {GROUP_MERCHANT: [6_000, 100]}),  # 海外の商人の荷だけ
            record("steel", {GROUP_TRADER: [4_000, 0], GROUP_STATE: [10, 9]}),
            MarketRecord("clothing", 100, 0, 1_200, 0, PRICE_CARRY),
        ]
    )
    assert market_leftovers(island) == {"crude_oil", "steel"}


def _spare_of(game, world, island_id):
    """ほかの加盟国に余っていて、圏の値段のない貿易のできる財（圏ごとの様子に書かれているはずの物）。"""
    out = {}
    for bloc in blocs.member_of(world, island_id):
        goods = set()
        for m in bloc["members"]:
            if m != island_id:
                goods |= market_leftovers(world.islands[m])
        out[str(bloc["id"])] = goods.intersection(tradable_goods(game.defs)) - set(bloc["prices"])
    return out


def _leave_over(world, bloc, member, good="crude_oil"):
    """圏に値段も売りの記録もない財を 1 つ作り、加盟国 member の市場にだけ余らせる。"""
    for m in bloc["members"]:
        island = world.islands[m]
        island.markets = [r for r in island.markets if r.good != good]
    world.islands[member].markets.append(
        MarketRecord(good, 100, 0, 0, 5_000, PRICE_TRADE, {}, {GROUP_PRIVATE: [5_000, 0]})
    )
    for field in ("prices", "supply", "volume", "demand"):
        bloc[field].pop(good, None)
    return good


def test_the_plan_counts_goods_left_over_in_other_members(game, traded, sees_spare):
    """FX-114（W-363）: 圏に買い手がいなくて値段のない財も、ほかの加盟国の島に余っていれば、標準の
    計画は貿易で手に入る物と見る（切なら、使う工場の見込みが立たず、買い手がいつまでも現れない）。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 2)
    assert check(world) == []
    for i, island in world.islands.items():
        if not island.has_economy:
            continue
        expected = _spare_of(game, world, i)
        views = traders.views(island)
        assert {k: set(v.get("spare", ())) for k, v in views.items()} == expected
        goods = set().union(*expected.values()) if expected else set()
        assert goods <= autoplan._traded(island, game.config)
    # 圏の値段も売りの記録もない財を、ほかの加盟国に余らせる（育った世界の余りがどれも圏の売りの
    # 記録にもあると、手に入る物に入るわけを見分けられない）
    bloc = _bloc(world)
    first, second = bloc["members"][:2]
    good = _leave_over(world, bloc, second)
    island = world.islands[first]
    view = trade_stage._Round(world, _context(game, world))._view(bloc, first, SimpleNamespace())
    traders.views(island)[str(bloc["id"])] = view
    for company in traders_of(island, game.config):
        traders.goods_of(company).pop(good, None)
    assert good in view["spare"] and good not in view.get("supply", ())
    assert good in autoplan._traded(island, game.config)
    view.pop("spare")
    assert good not in autoplan._traded(island, game.config)


def test_switched_off_the_view_has_no_spare_goods(game, traded, switched, monkeypatch):
    monkeypatch.setitem(game.config.raw["trade"], "plan_sees_spare", False)
    world = copy.deepcopy(traded[0])
    run(game, world, 2)
    for island in world.islands.values():
        if island.has_economy:
            assert all("spare" not in v for v in traders.views(island).values())


def test_goods_of_an_embargoed_member_are_not_spare(game, traded, sees_spare):
    """禁輸で取引できない国にだけ余っている財と、その国が輸出を止めている財は、手に入る物に数えない。"""
    world = copy.deepcopy(traded[0])
    run(game, world, 1)
    bloc = _bloc(world)
    first, second = bloc["members"][:2]
    good = _leave_over(world, bloc, second)
    assert good in trade_stage._Round(world, _context(game, world))._spare(bloc, first)
    assert good not in trade_stage._Round(world, _context(game, world))._spare(bloc, second)
    world.islands[first].policy.embargoes = {str(second): [good]}
    assert good not in trade_stage._Round(world, _context(game, world))._spare(bloc, first)
    world.islands[first].policy.embargoes = {}
    world.islands[second].policy.export_caps[good] = 0
    assert good not in trade_stage._Round(world, _context(game, world))._spare(bloc, first)


def test_the_view_of_a_far_bloc_has_no_spare_goods(game, traded, sees_spare, monkeypatch):
    """圏の外から買う道（FX-89）の様子には、余っている財を書かない（標準の計画は入っている圏だけを
    見るので、使われない記録が世界に残る）。"""
    world = copy.deepcopy(traded[0])
    bloc = _bloc(world)
    first, outsider = bloc["members"][:2]
    round_ = trade_stage._Round(world, _context(game, world))
    monkeypatch.setattr(round_, "_spare", lambda *_: ["crude_oil"])
    here = SimpleNamespace()
    assert round_._view(bloc, first, here)["spare"] == ["crude_oil"]
    bloc["members"] = [m for m in bloc["members"] if m != outsider]
    assert "spare" not in round_._view(bloc, outsider, here)
