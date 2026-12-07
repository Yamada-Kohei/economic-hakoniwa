"""輸入に頼る原料を多めに持つ（W-331。切り替え market.import_input_stock、既定は切）。

島が輸入している原料は、原料の在庫の目安を turns ターン分にし、目安との差を adjust の割合で埋める。
"""

from __future__ import annotations

from types import SimpleNamespace

from hakoniwa_core.modules.market import Market
from tests.core.test_finance import game as game  # noqa: F401  （試験の部品を使い回す）
from tests.core.test_rules import add, home, make_island, with_economy


def _mill(game):  # noqa: F811
    island = make_island(game)
    home(game, island, 5, 6, 6000)
    with_economy(game, island)
    f = add(island, "steel_mill", 8, 8)
    ctx = SimpleNamespace(defs=game.defs, config=game.config, turn=20)
    return f, ctx, game.config.get("power.good")


def test_it_is_off_by_default_and_changes_nothing(game):  # noqa: F811
    assert game.config.get("market.import_input_stock") == {
        "enabled": False,
        "turns": 4,
        "adjust": 0.5,
    }
    f, ctx, power = _mill(game)
    plain = dict(Market._input_needs(ctx, f, power))
    assert dict(Market._input_needs(ctx, f, power, imported=frozenset({"coal"}))) == plain


def test_imported_inputs_are_held_for_more_turns(game, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["market"]["import_input_stock"], "enabled", True)
    f, ctx, power = _mill(game)
    plain = dict(Market._input_needs(ctx, f, power))
    more = dict(Market._input_needs(ctx, f, power, imported=frozenset({"coal"})))
    settings = game.config.get("market")
    assert more["coal"] > plain["coal"]
    assert more["iron_ore"] == plain["iron_ore"]  # 輸入していない原料は今までどおり
    # 手元が 0 のとき: 使う分 u ＋ 目安（u × ターン数）× 埋める割合
    turns, adjust = settings["inventory_turns"], settings["inventory_adjust"]
    u = round(plain["coal"] / (1 + turns * adjust))
    assert abs(more["coal"] - (u + u * 4 * 0.5)) <= 2
