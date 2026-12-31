"""電線がつながらずに動けない施設へ届く送電線を、維持の工事の初めに引く（IN-47。台帳 W-357。切り替え
infrastructure.connect_first、既定は切）。

国の施設の送電線は、並んだ順に、維持の後に残った公共事業費で工事する。施設を建ててから線を並べると、
線は前に並んだ道路の後になり、49 島の世界では、国営の食品工場 6 軒が 21〜68 か月動けなかった。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, stock
from hakoniwa_core.modules import infrastructure as public_works
from hakoniwa_core.modules.infrastructure import Item, Works
from hakoniwa_core.modules.production import unplugged_users, waiting_lines
from hakoniwa_core.turn.context import StageContext
from tests.core.test_rules import add, home, make_island, run, with_economy
from tests.core.test_rules import game as game  # noqa: F401  （試験の部品を使い回す）

PLANT = "thermal_power_plant"
FACTORY = "food_factory"
LINE = [(7, 5), (8, 5), (9, 5)]  # 発電所 (6, 5) と工場 (10, 5) の間
AWAY = (3, 12)  # どの施設にも届かない線
ROADS = [["road", 12, y] for y in (9, 10, 11)]


def _ctx(game, stage: str = "employment") -> StageContext:
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=2,
        seed=0,
        stage=stage,
        before=None,
    )


def _island(game, built: bool = True):
    """首都 (5, 5) の隣に発電所、線 3 マス先に食品工場。列には道路、離れた線、工場への線の順。"""
    island = make_island(game)
    home(game, island, 5, 5, 8000)
    add(island, PLANT, 6, 5)
    add(island, FACTORY, 10, 5, built=built)
    with_economy(game, island)
    infra.queue(island).extend([*ROADS, ["power", *AWAY], *(["power", x, y] for x, y in LINE)])
    return island


def _items(game, island) -> list[Item]:
    """このターンの公共事業の仕事を、進める順に（維持が先、新しい工事が後）。"""
    works = Works(island, _ctx(game))
    return works.upkeep() + works.build()


def _order(game, island, on: bool, monkeypatch) -> list[tuple[str, int, int]]:
    """雇用の段の初めの後の、並んだ工事を進める順。列（画面に出す順）と同じ事も確かめる。"""
    monkeypatch.setitem(game.config.raw["infrastructure"], "connect_first", on)
    public_works.connect_first(island, _ctx(game))
    queue = [tuple(e) for e in infra.queue(island)]
    order = [(i.kind, i.x, i.y) for i in _items(game, island) if (i.kind, i.x, i.y) in queue]
    assert order == queue
    return order


def _told(island) -> list[dict]:
    return [e.args for e in island.log if e.kind == "public_works_connect"]


def _waiting(game, island) -> set[tuple[int, int]]:
    queued = {(x, y) for kind, x, y in infra.queue(island) if kind == "power"}
    return waiting_lines(island, game.defs, game.config, queued)


def test_the_switch_is_off_by_default(game):
    assert game.config.get("infrastructure.connect_first") is False


@pytest.mark.parametrize("built", [True, False])
def test_lines_that_connect_an_idle_factory_go_first(game, monkeypatch, built):
    """入なら、建った工場にも工事中の工場にも、届く線を先に進める。ほかの順は並んだまま。"""
    island = _island(game, built)
    roads, lines = [tuple(r) for r in ROADS], [("power", *p) for p in LINE]
    away = ("power", *AWAY)
    assert _order(game, island, False, monkeypatch) == [*roads, away, *lines]
    assert _order(game, island, True, monkeypatch) == [*lines, *roads, away]


def test_the_move_is_told_once(game, monkeypatch):
    """順を替えたターンにだけ記録で知らせる。先頭にある間は、列にも記録にも触らない。"""
    island = _island(game)
    _order(game, island, False, monkeypatch)
    assert _told(island) == []
    _order(game, island, True, monkeypatch)
    assert _told(island) == [{"infra": "power", "count": len(LINE)}]
    before = [list(e) for e in infra.queue(island)]
    _order(game, island, True, monkeypatch)
    assert infra.queue(island) == before
    assert len(_told(island)) == 1


def test_a_worn_line_queued_again_goes_back_to_the_head(game, monkeypatch):
    """一度引いて傷んだ線（維持の目標はもう 100%）が道路の後に並び直した時も、列の先頭へ戻す。"""
    island = _island(game)
    for x, y in LINE:
        infra.set_level(island.tile(x, y), "power", infra.FULL)
    infra.set_level(island.tile(8, 5), "power", 100)  # 電気を通せる整備度より下
    infra.queue(island)[:] = [*ROADS, ["power", 8, 5]]
    roads = [tuple(r) for r in ROADS]
    assert _order(game, island, True, monkeypatch) == [("power", 8, 5), *roads]
    assert _told(island) == [{"infra": "power", "count": 1}]
    _order(game, island, True, monkeypatch)
    assert len(_told(island)) == 1


def test_the_employment_stage_moves_the_lines(game, monkeypatch):
    monkeypatch.setitem(game.config.raw["infrastructure"], "connect_first", True)
    island = _island(game)
    run(game, island, ["employment"])
    assert [tuple(e) for e in infra.queue(island)][: len(LINE)] == [("power", *p) for p in LINE]


def test_the_lines_come_before_the_upkeep(game, monkeypatch):
    """公共事業費が維持で尽きる島でも引かれるように、傷んだ道路を直すより先に、維持の仕事で引く。"""
    monkeypatch.setitem(game.config.raw["infrastructure"], "connect_first", True)
    island = _island(game)
    infra.set_level(island.tile(6, 5), "road", 500, 600)
    public_works.connect_first(island, _ctx(game))
    items = Works(island, _ctx(game)).upkeep()
    assert [(i.kind, i.x, i.y) for i in items[: len(LINE)]] == [("power", *p) for p in LINE]
    assert ("road", 6, 5) in [(i.kind, i.x, i.y) for i in items[len(LINE) :]]
    assert not [i for i in Works(island, _ctx(game)).build() if (i.x, i.y) in LINE]


def test_a_line_that_cannot_reach_a_plant_stays_in_place(game):
    """並んだ工事を全部しても発電所に届かないなら、先にしても動けないので動かさない。"""
    island = _island(game)
    infra.queue(island).remove(["power", 8, 5])
    assert _waiting(game, island) == set()


def test_the_wait_ends_when_the_factory_is_connected(game):
    """できた線の分は減り、つながった工場の線は先に進めない（残りは並んだ順に戻る）。"""
    island = _island(game)
    infra.set_level(island.tile(7, 5), "power", infra.FULL)
    infra.queue(island).remove(["power", 7, 5])
    assert _waiting(game, island) == {(8, 5), (9, 5)}
    for x, y in ((8, 5), (9, 5)):
        infra.set_level(island.tile(x, y), "power", infra.FULL)
    assert unplugged_users(island, game.defs, "electricity") == set()
    assert _waiting(game, island) == set()


def test_a_plant_cut_off_from_the_capital_waits_too(game):
    """発電所は、首都の送電網へ届く線を待つ（首都から離れた発電所は町に電気を送れない）。"""
    island = make_island(game)
    home(game, island, 5, 5, 8000)
    add(island, PLANT, 8, 5)
    with_economy(game, island)
    infra.queue(island).extend([*ROADS, ["power", 6, 5], ["power", 7, 5]])
    assert _waiting(game, island) == {(6, 5), (7, 5)}


def test_a_shop_in_a_town_waits_too(game):
    """マスを持たない町の中の店は、町のマスの送電網で見る（unplugged_users と同じ）。"""
    island = make_island(game)
    home(game, island, 5, 5, 8000)
    home(game, island, 10, 5, 2000)
    add(island, PLANT, 6, 5)
    with_economy(game, island)
    infra.queue(island).extend([*ROADS, *(["power", x, y] for x, y in LINE)])
    assert _waiting(game, island) == set()  # 電力を使う施設がまだない
    shops = [add(island, "shop", -1, -1, ext={fac.SITE: [10, 5]}) for _ in range(2)]
    assert unplugged_users(island, game.defs, "electricity") == {s.id for s in shops}
    assert _waiting(game, island) == set(LINE)


@pytest.mark.parametrize("on", [False, True])
def test_scarce_hands_connect_the_factory_first(game, monkeypatch, on):
    """線 3 マス分の人手しかないターン: 切なら前に並んだ道路へ回り、入なら工場がつながる。"""
    monkeypatch.setitem(game.config.raw["infrastructure"], "connect_first", on)
    island = _island(game)
    public_works.connect_first(island, _ctx(game))
    infra_items = _items(game, island)
    items = [i for i in infra_items if (i.x, i.y) in LINE or [i.kind, i.x, i.y] in ROADS]
    lines = [i for i in items if (i.x, i.y) in LINE]
    for good in ("wood", "steel", "building_materials"):
        stock.add(public_works.works_stock(island), good, 10**7, 0, game.defs.goods)
    hands = sum(-(-i.labor // 1000) for i in lines)
    island.scratch[public_works.WORKS] = {"items": items, "hired": hands}
    public_works.progress(island, _ctx(game, "construction"))
    done = {(i.x, i.y) for i in lines if infra.level(island.tile(i.x, i.y), "power") == infra.FULL}
    assert done == (set(LINE) if on else set())
    assert (unplugged_users(island, game.defs, "electricity") == set()) is on
