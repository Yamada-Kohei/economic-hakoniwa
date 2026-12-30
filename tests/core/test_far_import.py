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
def split_runs(game, trade_start):  # noqa: F811
    """圏を 2 つに分けた世界を、切と入で TURNS ターン回した結果（世界, 圏の外の荷の数）。"""
    out = {}
    for far in (False, True):
        world = copy.deepcopy(trade_start[0])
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


def test_default_is_on(game):  # noqa: F811
    assert game.config.get("trade.far_import") is True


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


def _in_a_turn(game, world, look, what):  # noqa: F811
    """look が見つける所まで、圏の外から買える世界を 1 ターンずつ進める。商社が圏の外から買わない月
    （狙いが 0 の月）もあるので、決まったターンの様子には頼らない。"""
    for _ in range(TURNS):
        got = look(copy.deepcopy(world))
        if got is not None:
            return got
        _run(game, world, 1, True)
    raise AssertionError(what)


def test_no_foreign_money_no_far_import(game, traded):  # noqa: F811
    """圏の外の決済通貨（外貨）を持たなければ、圏の外の買い注文は出ない。"""

    def ordering(world):
        r = trade_stage._Round(world, _context(game, world))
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
                        return r, island, f, entity, item, good, bloc, left
        return None

    game.config.raw["trade"]["far_import"] = True
    try:
        warmed = _warmed_split(game, traded)
        # 外貨があれば圏の外の買い注文が出る
        found = _in_a_turn(game, warmed, ordering, "圏の外の買い注文がない")
        r, island, f, entity, item, good, bloc, left = found
        fxmoney.holdings(island).get(entity, {}).pop(str(bloc["currency"]), None)
        assert r._import_order(island, f, entity, item, good, bloc, left, {}) is None
    finally:
        game.config.raw["trade"]["far_import"] = False


def test_embargo_stops_far_imports(game, traded):  # noqa: F811
    """入っていない圏の加盟国を禁輸すれば、圏の外からは買えない。荷を積まないターンもあるので、
    数ターンの間に積んだ荷を数える。"""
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
        shipped = []
        _run(game, w, 4, True, lambda w, to=shipped: to.append(len(_far_shipments(w))))
        counts[name] = sum(shipped)
    assert counts["control"] > 0
    assert counts["blocked"] == 0


# --- 圏の外の島は、その圏で買うだけで売らない（W-388） -----------------------------------------


@pytest.fixture
def outside(game, split_runs, monkeypatch):  # noqa: F811
    """圏の外から買っている市場経済の島の商社（世界, 島, 商社, 財, 荷の記録, 買っている圏）。"""
    monkeypatch.setitem(game.config.raw["trade"], "far_import", True)

    def buying(world):
        for island in world.islands.values():
            for f in traders_of(island, game.config, world.turn):
                for good, item in sorted(traders.goods_of(f).items()):
                    if (
                        not traders.is_planned(island)
                        and item.get("dir") == traders.IMPORT
                        and item["m"]
                        and traders.is_far(island, item.get("bm"))
                    ):
                        return world, island, f, good, item, blocs.find(world, item["bm"])
        return None

    grown = copy.deepcopy(split_runs[True][0])
    return _in_a_turn(game, grown, buying, "圏の外から買う商社がない")


def test_unsold_outside_cargo_is_reexported_to_a_member_bloc(game, outside):  # noqa: F811
    """圏の外から買った荷が、持ちすぎの値下げの止まりの値でも売れないとき（FX-64）、輸出し直すのは
    入っている圏（輸出の見込みの圏）。入っている圏に売り先がなければ、島で売り続ける。"""
    _, island, f, good, item, _ = outside
    [home] = map(int, traders.views(island))
    stuck = 2 * game.config.get("trade.clearance_turns")
    state = {"turns": stuck, "line": 1_000, "start": 900, "steps": 30, "stuck": stuck}

    def stick(bx):
        item.update({"bx": bx, traders.OUTLET: dict(state)})
        sales = (5_000, 0, 4_000, 0)
        traders.record_home_sales(island, game.defs, game.config, f, good, sales)
        return item.get(traders.REEXPORT), item.get(traders.REEXPORT_BLOC)

    assert stick(None) == (None, None)
    assert traders.OUTLET in item
    assert stick(home) == (4_000, home)


def test_outside_buyers_never_sell_in_that_bloc(game, outside):  # noqa: F811
    """圏の外から買う島は、その圏の板寄せに買いだけを出す。売る圏・輸出し直す圏の欄にその圏が残って
    いても（抜けたときに止まっていた商社など）、売りは出さない。加盟国の同じ形の荷は売りに出る。"""
    world, island, f, _, _, bloc = outside
    member = next(
        i
        for m in bloc["members"]
        if traders_of(i := world.islands[m], game.config, world.turn) and not traders.is_planned(i)
    )
    r = trade_stage._Round(world, _context(game, world))
    goods = sorted(set(bloc["prices"]))[:2]
    for i, g in ((island, f), (member, traders_of(member, game.config, world.turn)[0])):
        traders.goods_of(g).clear()
        for good, fields in zip(
            goods,
            (
                {"dir": traders.EXPORT, "bx": bloc["id"]},
                {
                    "dir": traders.IMPORT,
                    traders.REEXPORT: 1_000,
                    traders.REEXPORT_BLOC: bloc["id"],
                },
            ),
            strict=True,
        ):
            traders.stock.add(g.stock, good, 1_000, world.turn, game.defs.goods)
            traders.entry(g, good).update(held=[1_000, 1_000], **fields)
        r.islands[i.id].port_used = 0
    sellers = [
        ask.island
        for good in goods
        for ask in r._bloc_orders(bloc, [*bloc["members"], island.id], good, {}, {})[3]
    ]
    assert sellers.count(member.id) == 2
    assert island.id not in sellers


def test_joining_the_bloc_it_buys_from_orders_once(game, outside, monkeypatch):  # noqa: F811
    """圏の外から買っていた圏に入ったターンも、商社は注文を 1 回だけ出す（加盟国と、圏の外から買う
    島の両方には数えない）。"""
    world, island, _, _, _, bloc = outside
    blocs.admit(world, bloc, island)
    seen = []
    orders = trade_stage._Round._bloc_orders

    def spy(self, b, members, *args):
        if b["id"] == bloc["id"]:
            seen.append(members.count(island.id))
        return orders(self, b, members, *args)

    monkeypatch.setattr(trade_stage._Round, "_bloc_orders", spy)
    _run(game, world, 1, True)
    assert set(seen) == {1}


@pytest.mark.parametrize("fresh", [True, False])
def test_a_seller_under_embargo_does_not_hide_the_outside(game, outside, monkeypatch, fresh):  # noqa: F811
    """入っている圏に売りがあっても、どの加盟国とも禁輸で買えなければ、売りがないのと同じに圏の外を
    探す（圏の外の様子を書く所と、商社の見込みの両方。FX-107 が切なら今までどおり探さない）。"""
    monkeypatch.setitem(game.config.raw["trade"], "fresh_bloc_choice", fresh)
    world, island, _, good, _, bloc = outside
    [key] = traders.views(island)
    home = blocs.find(world, int(key))
    home["prices"][good] = bloc["prices"][good]
    home.setdefault("supply", {})[good] = 5_000
    r = trade_stage._Round(world, _context(game, world))

    def chosen():
        here = trade_stage._IslandTurn()
        island_state(island)["blocs"] = {key: r._view(home, island.id, here)}
        r._far_views(island, here)
        p = traders.prospects(island, game.defs, game.config, only=good)[good]
        return good in traders.far_views(island).get(str(bloc["id"]), {}).get("supply", ()), (
            p.import_bloc
        )

    assert chosen() == (False, home["id"])  # 買える売りがあれば、圏の外は見ない
    for m in home["members"]:
        if m != island.id:
            island.policy.embargoes[str(m)] = [good]
    assert chosen() == ((True, bloc["id"]) if fresh else (False, home["id"]))
