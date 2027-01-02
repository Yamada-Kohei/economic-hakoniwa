"""工場の原料の、在庫の目安との差を 1 ターンに埋める割合（MK-73、W-479。market.input_adjust）。

製品の作る量と商社の輸入の荷を埋める割合（market.inventory_adjust）とは分けて持つ。目安の量
（market.inventory_turns ターン分）は変えない。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import stock
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.modules.market import Market
from hakoniwa_core.trade import traders
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401


def _works(game, kind="building_materials_plant", recipe="wood"):  # noqa: F811
    """操業目標 40% で動く工場と、市場の段の見る物。"""
    island = make_island(game)
    f = add(island, kind, 6, 6, **({"recipe": recipe} if recipe else {}))
    with_economy(game, island)
    f.status = "target"
    f.economy.update(target=400, wanted=400)
    f.workers = 400
    return island, f, SimpleNamespace(defs=game.defs, config=game.config, turn=1)


def _needs(ctx, f):
    return dict(Market._input_needs(ctx, f, "electricity"))


def test_materials_are_filled_faster_than_products(game):  # noqa: F811
    """既定では、足りない分を 1 ターンに、原料は半分、製品は 4 分の 1 埋める。割合の無い古い設定
    では、製品と同じ割合を使う。"""
    settings = game.config.get("market")
    assert (settings["input_adjust"], settings["inventory_adjust"]) == (0.5, 0.25)
    _, f, ctx = _works(game)
    use = 12_000 * 400 // 1000
    assert _needs(ctx, f) == {"wood": use + use * 2 // 2}
    old = {k: v for k, v in settings.items() if k != "input_adjust"}
    ctx.config = SimpleNamespace(get=lambda key: old if key == "market" else game.config.get(key))
    assert _needs(ctx, f) == {"wood": use + use * 2 // 4}


@pytest.mark.parametrize(("share", "months"), [(0.25, 1.5), (0.5, 2.0), (1.0, 3.0)])
def test_what_a_steady_factory_ends_up_holding(game, monkeypatch, share, months):  # noqa: F811
    """同じ量を作り続ける工場の手元は、買った後で「使う量の何か月分」に落ち着くか。

    毎ターン使う分だけ減り、目安（使う分を除いて 2 ターン分）との差の一部しか埋めないので、目安の
    手前で止まる。0.25 では 1.5 か月分、0.5 では 2 か月分、一度に全部埋めると 3 か月分。"""
    monkeypatch.setitem(game.config.get("market"), "input_adjust", share)
    _, f, ctx = _works(game)
    use = 12_000 * 400 // 1000
    held = 0
    for _ in range(20):
        f.stock.clear()
        if held:
            stock.add(f.stock, "wood", held, 0, game.defs.goods)
        after = held + _needs(ctx, f).get("wood", 0)  # 注文は全部買えたとする
        assert use <= after <= use * 3
        held = after - use  # 次のターンの生産で使う
    assert abs(after - use * months) <= 2


def test_only_the_materials_of_factories_use_it(game, monkeypatch):  # noqa: F811
    """製品の作る量（操業目標）・商社の輸入の荷・学校の教材・発電所の燃料は変わらない。"""
    item = {"m": 1000, "hold": 5000, "held": [1000, 0]}

    def look():
        island, f, ctx = _works(game)
        _, school, _ = _works(game, "school", None)
        _, power, _ = _works(game, "thermal_power_plant", None)
        stock.add(f.stock, "building_materials", 3000, 0, game.defs.goods)
        return (
            market_mod.operating_target(island, f, ctx),
            traders.import_want(game.config, item),
            _needs(ctx, school),
            _needs(ctx, power),
        ), _needs(ctx, f)

    monkeypatch.setitem(game.config.get("market"), "input_adjust", 0.25)
    same, plain = look()
    assert all(same[2:])  # 学校も発電所も、買う物がある
    monkeypatch.setitem(game.config.get("market"), "input_adjust", 0.5)
    after, more = look()
    assert after == same
    assert more["wood"] > plain["wood"]
    # 上の操業目標と商社の荷は、製品の割合（inventory_adjust）なら動く所で見ている
    monkeypatch.setitem(game.config.get("market"), "inventory_adjust", 0.5)
    moved, again = look()
    assert moved[0] != same[0] and moved[1] != same[1]
    assert (moved[2:], again) == (same[2:], more)
    # 次のターンの分の見込み（LB-45）には、目安との差を足さない
    _, f, ctx = _works(game)
    assert Market._input_needs(ctx, f, "electricity", stockpile=False) == [("wood", 4800)]


def test_imported_materials_keep_their_own_share(game, monkeypatch):  # noqa: F811
    """輸入の原料を多めに持つ決まり（MK-49）が入の間は、輸入している原料だけ、その割合のまま。"""
    monkeypatch.setitem(game.config.raw["market"]["import_input_stock"], "enabled", True)
    _, f, ctx = _works(game, "steel_mill", None)

    def needs():
        return dict(Market._input_needs(ctx, f, "electricity", imported=frozenset({"coal"})))

    monkeypatch.setitem(game.config.get("market"), "input_adjust", 0.25)
    before = needs()
    monkeypatch.setitem(game.config.get("market"), "input_adjust", 0.5)
    after = needs()
    assert after["coal"] == before["coal"] > 0
    assert after["iron_ore"] > before["iron_ore"]
