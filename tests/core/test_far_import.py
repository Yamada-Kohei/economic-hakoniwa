"""圏の外から買う道（W-324。切り替え trade.far_import、既定は切）。

島の入っている貿易圏のどこにも前のターンに売りがなかった財だけ、入っていない圏の市場でも商社が
買える。圏内の関税をなくす決まりは加盟国だけで、圏の外の荷には島の関税がかかる。輸出と輸出し直しは
入っている圏だけ。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core.autoplan import plan_turn, queue_orders
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import check
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.trade import blocs, island_state, traders, traders_of, world_state
from hakoniwa_core.trade import money as fxmoney
from tests.core.test_trade import _context, game, traded  # noqa: F401

TURNS = 8
FAR_ID = 99


def _split(world):
    """1 つの圏を、島 1・2 の圏と、残りの島の圏（番号 FAR_ID）に分ける。"""
    [bloc] = blocs.blocs(world)
    north = [m for m in bloc["members"] if m in (1, 2)]
    south = [m for m in bloc["members"] if m not in (1, 2)]
    bloc["members"] = north
    bloc["currency"] = bloc["currency"] if bloc["currency"] in north else north[0]
    bloc["rep"] = bloc["rep"] if bloc["rep"] in north else north[0]
    other = copy.deepcopy(bloc)
    other.update(id=FAR_ID, name="south", members=south, currency=south[0], rep=south[0])
    blocs.blocs(world).append(other)


def _far_shipments(world):
    """このターンに積んだ圏の荷のうち、買い手がその圏に入っていない荷。"""
    out = []
    for s in world_state(world)["shipments"]:
        if s.get("kind") != "bloc" or s.get("loaded") != world.turn:
            continue
        bloc = blocs.find(world, s["ref"])
        if bloc is not None and s["to"] not in bloc["members"]:
            out.append(s)
    return out


def _run(game, world, turns, far, each=None):  # noqa: F811
    before = game.config.raw["trade"].get("far_import")
    game.config.raw["trade"]["far_import"] = far
    try:
        for _ in range(turns):
            for island in world.islands.values():
                queue_orders(island, plan_turn(island, game.defs, game.config, world.turn + 1))
            game.engine.run_turn(world)
            if each is not None:
                each(world)
    finally:
        game.config.raw["trade"]["far_import"] = before


@pytest.fixture(scope="module")
def split_runs(game, traded):  # noqa: F811
    """圏を 2 つに分けた世界を、切と入で TURNS ターン回した結果（世界, 圏の外の荷の数）。"""
    out = {}
    for far in (False, True):
        world = copy.deepcopy(traded[0])
        _split(world)
        count = []

        def each(w, count=count):
            assert check(w) == []
            assert fxmoney.reconcile(w) == []
            for i in w.islands.values():
                assert i.stats["bop.current"] == i.stats["bop.financial"]
            count.append(len(_far_shipments(w)))

        _run(game, world, TURNS, far, each)
        out[far] = (world, sum(count))
    return out


def test_default_is_off(game):  # noqa: F811
    assert game.config.get("trade.far_import") is False


def test_off_keeps_trade_inside_the_blocs(split_runs):
    world, shipped = split_runs[False]
    assert shipped == 0
    assert all(not traders.far_views(i) for i in world.islands.values())


def test_goods_missing_in_the_bloc_come_from_outside_and_the_books_agree(split_runs):
    """入にすると、圏の中に売りのない財が圏の外から届く（毎ターン、島をまたぐお金と荷の突き合わせ、
    国際収支は合う）。"""
    _, shipped = split_runs[True]
    assert shipped > 0


def test_far_views_list_only_goods_with_no_seller_at_home(split_runs):
    world, _ = split_runs[True]
    seen = 0
    for island in world.islands.values():
        home = {
            g
            for b in blocs.member_of(world, island.id)
            if len(b["members"]) >= 2
            for g, q in b.get("supply", {}).items()
            if q > 0
        }
        for key, view in traders.far_views(island).items():
            bloc = blocs.find(world, int(key))
            assert island.id not in bloc["members"]
            assert view["supply"]
            assert not set(view["supply"]) & home
            assert set(view["prices"]) <= set(view["supply"])
            assert view["no_tariff"] is False
            seen += 1
    assert seen > 0


def _far_good(world):
    """圏の外の様子のある島と、その圏と、圏の外で売りのある財。"""
    for island in world.islands.values():
        for key, view in sorted(traders.far_views(island).items()):
            return island, blocs.find(world, int(key)), view["supply"][0]
    raise AssertionError("圏の外の様子がない")


def test_outside_goods_pay_the_tariff_even_if_the_far_bloc_has_none(game, split_runs):  # noqa: F811
    """圏の外の荷には、遠い圏が圏内の関税をなくしていても島の関税がかかる（見込みと荷下ろし）。
    加盟国の荷にはかからない。"""
    world = copy.deepcopy(split_runs[True][0])
    island, bloc, good = _far_good(world)
    bloc["no_tariff"] = True
    member = world.islands[bloc["members"][0]]
    r = trade_stage._Round(world, _context(game, world))
    game.config.raw["trade"]["far_import"] = True
    try:
        free, _ = r._import_terms(island, good, bloc)
        island.policy.tariffs[good] = 2000  # 2 割
        taxed, _ = r._import_terms(island, good, bloc)
    finally:
        game.config.raw["trade"]["far_import"] = False
    assert free is not None and taxed is not None
    assert taxed.cost > free.cost
    f = traders_of(island, game.config)[0]
    s = {"good": good, "kind": "bloc", "price": 1000, "ref": bloc["id"], "currency": island.id}
    assert r._tariff(island, s, f, 1000) > 0
    member.policy.tariffs[good] = 2000
    fm = traders_of(member, game.config)[0]
    assert r._tariff(member, {**s, "currency": member.id}, fm, 1000) == 0


def test_a_seller_at_home_wins_over_the_outside(game, split_runs):  # noqa: F811
    """入っている圏に売りがあれば、圏の外は候補にしない（輸入は今までどおり圏の中から）。"""
    world = copy.deepcopy(split_runs[True][0])
    island, bloc, good = _far_good(world)
    game.config.raw["trade"]["far_import"] = True
    try:
        p = traders.prospects(island, game.defs, game.config, only=good)[good]
        assert p.import_bloc == bloc["id"]
        assert bloc["id"] not in p.resale  # 圏の外へは輸出し直さない
        home = next(iter(traders.views(island).values()))
        home.setdefault("prices", {})[good] = bloc["prices"][good]
        home["supply"] = sorted({*home.get("supply", []), good})
        p = traders.prospects(island, game.defs, game.config, only=good)[good]
    finally:
        game.config.raw["trade"]["far_import"] = False
    assert p.import_bloc != bloc["id"]


def test_switching_off_clears_the_outside_views(game, split_runs):  # noqa: F811
    world = copy.deepcopy(split_runs[True][0])
    assert any(traders.far_views(i) for i in world.islands.values())
    _run(game, world, 1, False)
    assert all(traders.FAR not in island_state(i) for i in world.islands.values())


def test_outside_freight_uses_the_distance_to_the_far_bloc(split_runs):
    """圏の外の様子の距離（運賃の見込み）は、遠い圏の加盟国までの近い方の半分の平均。"""
    world, _ = split_runs[True]
    island, bloc, _ = _far_good(world)
    view = traders.far_views(island)[str(bloc["id"])]
    expected = blocs.view_of(world, bloc, island.id)["cells"]
    assert view["cells"] == expected


def test_outside_goods_carry_the_tariff_and_the_distance_freight(game, split_runs):  # noqa: F811
    """圏の外の荷には関税がかかり、遠い分の運賃が乗る（割増の倍率は置かない）。

    関税を上げると原価が上がり（運賃は変わらない）、圏までの距離（様子の cells）を
    伸ばすと運賃と原価が上がる。"""
    world = copy.deepcopy(split_runs[True][0])
    island, bloc, good = _far_good(world)
    r = trade_stage._Round(world, _context(game, world))
    game.config.raw["trade"]["far_import"] = True
    try:
        island.policy.tariffs[good] = 0
        base, _ = r._import_terms(island, good, bloc)
        assert base is not None and base.freight_unit > 0
        island.policy.tariffs[good] = 2000  # 2 割
        taxed, _ = r._import_terms(island, good, bloc)
        assert taxed is not None
        assert taxed.cost > base.cost
        assert taxed.freight_unit == base.freight_unit
        island.policy.tariffs[good] = 0
        view = traders.far_views(island)[str(bloc["id"])]
        view["cells"] = view.get("cells", 1) * 2
        farther, _ = r._import_terms(island, good, bloc)
        assert farther is not None
        assert farther.freight_unit > base.freight_unit
        assert farther.cost > base.cost
    finally:
        game.config.raw["trade"]["far_import"] = False


def test_switch_on_without_far_candidates_matches_off(game, traded):  # noqa: F811
    """圏が 1 つだけの世界では圏の外の候補がないので、入にしても世界の指紋は切と同じ。"""
    digests = {}
    for far in (False, True):
        world = copy.deepcopy(traded[0])
        _run(game, world, 4, far)
        digests[far] = world_digest(world)
    assert digests[True] == digests[False]


def _warmed_split(game, traded, turns=4):  # noqa: F811
    """圏を 2 つに分け、入で turns ターン回して圏の外の狙いが立った世界。"""
    world = copy.deepcopy(traded[0])
    _split(world)
    _run(game, world, turns, True)
    return world


def test_no_foreign_money_no_far_import(game, traded):  # noqa: F811
    """圏の外の決済通貨（外貨）を持たなければ、圏の外の買い注文は出ない。"""
    world = _warmed_split(game, traded, turns=TURNS)
    game.config.raw["trade"]["far_import"] = True
    try:
        r = trade_stage._Round(world, _context(game, world))
        found = None
        for island in world.islands.values():
            for f in traders_of(island, game.config):
                entity = trade_stage.entity_of(game.config, f)
                left = traders.capacity(game.config, f)
                for good, item in traders.goods_of(f).items():
                    if (
                        item.get("dir") != traders.IMPORT
                        or item.get("bm") is None
                        or not traders.is_far(island, item["bm"])
                    ):
                        continue
                    bloc = blocs.find(world, item["bm"])
                    order = r._import_order(island, f, entity, item, good, bloc, left, {})
                    if order is not None:
                        found = (island, f, entity, item, good, bloc, left)
                        break
                if found is not None:
                    break
            if found is not None:
                break
        assert found is not None  # 外貨があれば圏の外の買い注文が出る
        island, f, entity, item, good, bloc, left = found
        fxmoney.holdings(island).get(entity, {}).pop(str(bloc["currency"]), None)
        assert r._import_order(island, f, entity, item, good, bloc, left, {}) is None
    finally:
        game.config.raw["trade"]["far_import"] = False


def test_embargo_stops_far_imports(game, traded):  # noqa: F811
    """入っていない圏の加盟国を禁輸すれば、圏の外からは買えない。"""
    base = _warmed_split(game, traded)
    control = copy.deepcopy(base)
    blocked = copy.deepcopy(base)
    for isl in blocked.islands.values():
        for b in blocs.blocs(blocked):
            if isl.id not in b["members"]:
                for m in b["members"]:
                    isl.policy.embargoes[str(m)] = []
    counts = {}
    for name, w in (("control", control), ("blocked", blocked)):
        _run(game, w, 1, True)
        counts[name] = len(_far_shipments(w))
    assert counts["control"] > 0
    assert counts["blocked"] == 0
