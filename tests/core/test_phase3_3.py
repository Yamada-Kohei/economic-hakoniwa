"""フェーズ3-3「経験・集積・産業政策と国際金融」: 経験と集積と称号、関税・輸出補助・輸入の割り当て・
禁輸・圏の決まり、援助、為替の介入と固定相場、国際収支、資本取引と外国の国債。

ターンを回す試験では、記録の段が毎ターン帳簿を確かめ、trade_check の段が島をまたぐお金（外貨と外国の
国債）と運ぶ途中の荷を確かめる（合わなければその場で止まる）。ここではさらに、毎ターン経常収支と
金融収支が等しいことと、非居住者の預金の増減が国際収支の記録と合うことを見る（run_checked）。
"""

from __future__ import annotations

import copy
import json

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import Payer, books, debt, experience, export_plan
from hakoniwa_core.gate import Recorder
from hakoniwa_core.log import format_log
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules import experience as rankings
from hakoniwa_core.modules.bonds import Bonds
from hakoniwa_core.modules.trade import check
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state import Facility, OrderState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import WorldState
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.trade import (
    abroad,
    balance,
    blocs,
    contracts,
    is_port,
    policy,
    swap,
    traders,
    world_state,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, to_basis
from tests.core.test_finance import books_ok, context, open_books
from tests.core.test_trade import run

BASE_TURNS = 40


@pytest.fixture(scope="module")
def game():
    from hakoniwa_core.game import load_game

    return load_game()


@pytest.fixture(scope="module")
def base(game):
    """標準の計画で BASE_TURNS ターン回した6島（市場・混合・計画経済が2つずつ）。試験ごとに写す。"""
    world = generate_world(1, 6, game.config, game.defs)
    run_checked(game, world, BASE_TURNS)
    return world


def run_checked(game, world, turns, each_turn=None, extra=None):
    """標準の計画で回し、毎ターン国際収支の釣り合いと島をまたぐお金の突き合わせを確かめる
    （each_turn はそのあとに世界を渡して呼ぶ）。"""
    before = {i: _nonresident(world.islands[i]) for i in world.island_ids()}

    def each(w):
        for i in w.island_ids():
            island = w.islands[i]
            s = island.stats
            if "bop.current" in s:
                assert s["bop.current"] == s["bop.financial"], (w.turn, i)
                assert _nonresident(island) - before[i] == s["bop.liabilities.deposits"], (
                    w.turn,
                    i,
                )
            before[i] = _nonresident(island)
        assert check(w) == []
        if each_turn is not None:
            each_turn(w)

    run(game, world, turns, each, extra)


def _nonresident(island):
    return ledger.aggregates(island.accounts)["nonresident"]


def _pair(world):
    """為替のレートのある (島, 相手の通貨の島) の組（番号の小さい順の最初）。"""
    for i in world.island_ids():
        for key in sorted(fxrates.rates(world.islands[i]), key=int):
            if int(key) != i:
                return world.islands[i], world.islands[int(key)]
    raise AssertionError("為替の組がない")


def _give_fx(world, holder, entity, currency, amount):
    """試験のため、発行した島の中央銀行から holder の entity に外貨 currency を渡す。"""
    value = fxrates.to_own(holder, currency, amount)
    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (holder.id, entity), amount, "fx_exchange", value
    )


# --- 経験・集積・称号 -------------------------------------------------------------------


def test_experience_grows_with_output_and_raises_productivity(game, base):
    settings = game.config.get("experience")
    grown = [
        (i, industry, amount)
        for i in base.island_ids()
        for industry, (amount, _) in experience.table(base.islands[i]).items()
    ]
    assert grown, "どの島にも経験がない"
    island_id, industry, amount = max(grown, key=lambda r: r[2])
    island = base.islands[island_id]
    value = experience.factor(island, game.config, industry)
    assert 1 < value <= max(settings["cap"], settings["assembly_cap"])
    assert island.stats[f"experience.{industry}"] == amount / experience.FULL


def test_experience_factor_follows_the_formula_and_its_caps(game):
    settings = game.config.get("experience")
    island = generate_world(2, 1, game.config, game.defs).islands[1]
    base_turns = settings["base_turns"]
    experience.table(island)["steel"] = [base_turns * experience.FULL, 0]  # log2(2) = 1
    assert experience.factor(island, game.config, "steel") == pytest.approx(1 + settings["slope"])
    experience.table(island)["steel"] = [10**12, 0]
    experience.table(island)["automobile"] = [10**12, 0]
    assert experience.factor(island, game.config, "steel") == settings["cap"]
    assert experience.factor(island, game.config, "automobile") == settings["assembly_cap"]
    assert experience.factor(island, game.config, None) == 1.0


def test_an_industry_left_idle_for_a_year_fades(game):
    settings = game.config.get("experience")
    island = generate_world(2, 1, game.config, game.defs).islands[1]
    island.ext[experience.KEY] = {}  # 建国の昔からの産業の経験は除く
    busy = settings["base_turns"] * experience.FULL
    experience.table(island)["steel"] = [100 * busy, busy]  # その年も動かした
    experience.table(island)["textile"] = [100 * busy, 0]  # その年は動かさなかった
    faded = experience.close_year(island, game.config)
    assert faded == ["textile"]
    assert experience.total(island, "steel") == 100 * busy
    assert experience.total(island, "textile") == int(100 * busy * (1 - settings["decay"]))
    assert experience.table(island)["steel"][1] == 0  # その年の量は 0 に戻る


def test_cluster_counts_same_industry_factories_nearby(game):
    defs, config = game.defs, game.config
    settings = config.get("experience")
    island = generate_world(2, 1, defs=defs, config=config).islands[1]
    island.facilities = []
    recipe = defs.facilities["steel_mill"]["recipes"]
    recipe = next(iter(recipe.values()))
    assert experience.cluster_factor(island, defs, config, recipe, 5, 5) == 1.0
    island.facilities = [
        Facility(id=1, kind="steel_mill", x=6, y=6, built=True),
        Facility(id=2, kind="steel_mill", x=5, y=5 + settings["cluster_radius"], built=True),
        Facility(id=3, kind="steel_mill", x=5, y=5 + settings["cluster_radius"] + 1, built=True),
        Facility(id=4, kind="steel_mill", x=7, y=7, built=False),  # 工事中は数えない
        Facility(id=5, kind="textile_mill", x=4, y=4, built=True),  # ほかの産業
        Facility(id=6, kind="farm", x=4, y=5, built=True),
    ]
    found = experience.neighbors(island, defs, config, "steel", 5, 5)
    assert found == 2
    value = experience.cluster_factor(island, defs, config, recipe, 5, 5)
    assert value == pytest.approx(1 + settings["cluster_step"] * 2)
    farm = next(iter(defs.facilities["farm"]["recipes"].values()))
    assert experience.cluster_factor(island, defs, config, farm, 4, 4) == 1.0  # 農場には効かない


def test_titles_go_to_the_leader_and_the_loser_is_told(game, base):
    world = copy.deepcopy(base)
    ctx = context(game, world)
    a, b = world.islands[1], world.islands[2]
    experience.table(a)["shipbuilding"] = [10**9, 0]
    experience.table(b).pop("shipbuilding", None)
    rankings.update(world, ctx)
    assert world.ext[experience.RANKINGS]["titles"]["shipbuilding"] == 1
    assert "shipbuilding" in experience.titles_of(world, 1)
    assert any(e.kind == "title_gained" for e in a.log)
    a.log.clear()
    experience.table(b)["shipbuilding"] = [2 * 10**9, 0]
    rankings.update(world, ctx)
    assert world.ext[experience.RANKINGS]["titles"]["shipbuilding"] == 2
    lost = next(e for e in a.log if e.kind == "title_lost")
    assert lost.args["country"] == b.name
    # 称号の名前（史実のあだ名）は、表示のときに画面の側が title として足す（display.title_name）
    text = format_log(game.defs, lost.kind, {**lost.args, "title": "海の馬車屋"})
    assert b.name in text and "海の馬車屋" in text and "{" not in text
    assert b.stats["experience_rank.shipbuilding"] == 1.0
    assert a.stats["experience_rank.shipbuilding"] == 2.0


def test_gate_flags_titles_held_by_one_island(game, base):
    recorder = Recorder(base, game.defs, game.config)
    world = copy.deepcopy(base)
    world.ext[experience.RANKINGS]["titles"] = {name: 1 for name in game.defs.industries()}
    recorder.record(world)
    assert any("称号" in line for line in recorder.failures(start=0))
    world.ext[experience.RANKINGS]["titles"] = {
        name: 1 + n % 6 for n, name in enumerate(sorted(game.defs.industries()))
    }
    recorder.record(world)
    assert not any("称号" in line for line in recorder.failures(start=0))


# --- 産業政策 -------------------------------------------------------------------------


def _all_goods(game):
    return [g for g, spec in game.defs.goods.items() if "freight_weight" in spec]


def test_tariffs_are_paid_on_bloc_imports_and_lower_the_bids(game, base):
    world = copy.deepcopy(base)
    rate = to_basis(0.2)
    for island in world.islands.values():
        island.policy.tariffs = dict.fromkeys(_all_goods(game), rate)
    totals = dict.fromkeys(world.island_ids(), 0)

    def keep(w):
        for i in w.island_ids():
            totals[i] += w.islands[i].stats.get("trade.tariffs", 0)

    run_checked(game, world, 8, keep)
    assert sum(totals.values()) > 0
    # 商社の見込みの輸入の指値は、関税の分だけ下がる（計画経済の国営の商社は、関税によらず圏の
    # 値幅の上端で輸入するので除く）
    market = [i for i in totals if not traders.is_planned(world.islands[i])]
    island = world.islands[max(market, key=totals.get)]
    plain = copy.deepcopy(island)
    plain.policy.tariffs = {}
    taxed = traders.prospects(island, game.defs, game.config)
    free = traders.prospects(plain, game.defs, game.config)
    compared = [
        good
        for good, p in free.items()
        if p.import_limit > 0 and good in taxed and taxed[good].import_bloc is not None
    ]
    assert compared
    for good in compared:
        assert taxed[good].import_limit < free[good].import_limit, good


def test_bloc_without_tariffs_exempts_its_market(game, base):
    world = copy.deepcopy(base)
    for island in world.islands.values():
        island.policy.tariffs = dict.fromkeys(_all_goods(game), to_basis(0.3))
    for bloc in blocs.blocs(world):
        blocs.set_no_tariff(world, bloc, True)
    member = world.islands[blocs.blocs(world)[0]["members"][0]]
    assert any(e.kind == "bloc_no_tariff" for e in member.log)
    total = []
    run(
        game,
        world,
        8,
        lambda w: total.append(sum(i.stats.get("trade.tariffs", 0) for i in w.islands.values())),
    )
    assert sum(total) == 0


def test_export_subsidies_are_paid_from_the_subsidy_budget(game, base):
    world = copy.deepcopy(base)
    for island in world.islands.values():
        island.policy.export_subsidies = dict.fromkeys(_all_goods(game), 5)
        island.policy.budget["subsidies"] = 10**9
    paid = []
    run_checked(game, world, 6)
    run(
        game,
        world,
        4,
        lambda w: paid.append(
            sum(i.stats.get("trade.export_subsidies", 0) for i in w.islands.values())
        ),
    )
    assert sum(paid) > 0


def test_export_subsidies_cut_by_the_monthly_cap_are_counted(game, base):
    """補助金の予算の 1 ターンの上限で払えなかった輸出補助は、ほかの補助金と同じ払えなかった額
    subsidy.unpaid と、上限で止まった額 subsidy.capped にも数える（UI-115。国庫が足りなかったのと
    画面で分けるため。輸出補助だけの trade.subsidy_unpaid は前のまま）。"""
    world = copy.deepcopy(base)
    for island in world.islands.values():
        island.policy.export_subsidies = dict.fromkeys(_all_goods(game), 5)
        island.policy.budget["subsidies"] = 12  # 1 ターンの上限 1
    unpaid, exports, capped = [], [], []

    def each(w):
        stats = [i.stats for i in w.islands.values()]
        unpaid.append(sum(s.get("subsidy.unpaid", 0) for s in stats))
        exports.append(sum(s.get("trade.subsidy_unpaid", 0) for s in stats))
        capped.append(sum(s.get("subsidy.capped", 0) for s in stats))

    run(game, world, 4, each)
    assert sum(exports) > 0
    assert all(u >= e for u, e in zip(unpaid, exports, strict=True))
    assert capped == unpaid


def test_import_quota_stops_bloc_imports_of_the_good(game, base):
    world = copy.deepcopy(base)
    importer = None
    for island in world.islands.values():
        for f in traders.traders_of(island, game.config):
            for item in traders.goods_of(f).values():
                if item.get("dir") == traders.IMPORT and item.get("m", 0) > 0:
                    importer = island
    assert importer is not None, "輸入する島がない"
    importer.policy.import_quotas = {g: 0 for g in _all_goods(game)}
    start = world.turn
    run_checked(game, world, 4)
    shipped = [
        s
        for s in world_state(world)["shipments"]
        if s["to"] == importer.id and s["kind"] == "bloc" and s["loaded"] > start
    ]
    assert shipped == []
    whys = {
        item.get("why")
        for f in traders.traders_of(importer, game.config)
        for item in traders.goods_of(f).values()
    }
    assert "quota" in whys


def _exporter(game, world, held=False):
    """狙う量の一番大きい輸出をしている島と財と狙う量（なければ None）。held なら、輸出の荷が手元に
    ある商社の財だけから選ぶ。"""
    best = None
    for island in world.islands.values():
        for f in traders.traders_of(island, game.config):
            for good, item in traders.goods_of(f).items():
                x = item.get("x", 0)
                if held and stock.total(f.stock, good) <= 0:
                    continue
                if item.get("dir") == traders.EXPORT and x > 0 and (best is None or x > best[2]):
                    best = (island.id, good, x)
    return best


def _export_cargo(game, island, good):
    return sum(
        stock.total(f.stock, good)
        for f in traders.traders_of(island, game.config)
        if traders.goods_of(f).get(good, {}).get("dir") == traders.EXPORT
    )


def test_export_cap_limits_bloc_sales_and_export_buying(game, base):
    """W-348（FS-31）: 輸出の上限は、圏の市場で売って積んだ量・手元の輸出の荷・狙う量をどれも
    島全体で上限までにする。"""
    world = copy.deepcopy(base)
    found = _exporter(game, world)
    assert found is not None, "輸出する島がない"
    island_id, good, target = found
    cap = max(1, target // 4)
    world.islands[island_id].policy.export_caps = {good: cap}
    sent, held = [], [_export_cargo(game, world.islands[island_id], good)]

    def each(w):
        sent.append(
            sum(
                q
                for s in world_state(w)["shipments"]
                if s["from"] == island_id
                and s["kind"] == "bloc"
                and s["good"] == good
                and s["loaded"] == w.turn
                for _, q in s["batches"]
            )
        )
        held.append(_export_cargo(game, w.islands[island_id], good))

    run_checked(game, world, 6, each)
    assert max(sent) <= cap
    # 圏で売る前に持っていた荷（残った荷とそのターンに売った荷）は、上限か、前からの荷まで。
    # 上限を超えて買い足すことはない
    assert all(
        now + sold <= max(cap, before)
        for before, now, sold in zip(held, held[1:], sent, strict=False)
    )
    for f in traders.traders_of(world.islands[island_id], game.config):
        assert traders.goods_of(f).get(good, {}).get("x", 0) <= cap


def test_small_positive_export_cap_is_not_split_down_to_zero(game, base):
    """W-348: 輸出の上限を輸出する商社の数で分けた分が 1 に届かなくても、正の上限なら狙う量の天井を
    0 に切り捨てない（上限 1 を 2 社で分けて 0 にすると、0 を置いたのと同じく輸出が止まる。島全体の
    買う量は島の市場の段で上限までにする。ネオンの見直し #9575 の補足）。"""
    world = copy.deepcopy(base)
    found = _exporter(game, world)
    assert found is not None, "輸出する島がない"
    island_id, good, _ = found
    island = world.islands[island_id]
    first = next(
        f
        for f in traders.traders_of(island, game.config)
        if traders.goods_of(f).get(good, {}).get("dir") == traders.EXPORT
    )
    second = copy.deepcopy(first)
    second.id = island.next_facility_id()
    island.facilities.append(second)
    island.policy.export_caps = {good: 1}
    traders.update_targets(island, game.defs, game.config, {}, {}, world.turn)
    xs = [traders.goods_of(f).get(good, {}).get("x", 0) for f in (first, second)]
    assert max(xs) == 1


def test_zero_export_cap_stops_exports_and_brings_the_cargo_home(game, base):
    """W-348: 上限 0 の財は輸出の見込みを立てず（輸出の荷を買わない）、手元の輸出の荷は島の市場に
    戻して売る。輸入の向きは変えない。"""
    world = copy.deepcopy(base)
    found = _exporter(game, world, held=True)
    assert found is not None, "輸出の荷を持つ商社がない"
    island_id, good, _ = found
    island = world.islands[island_id]
    island.policy.export_caps = {good: 0}
    prospect = traders.prospects(island, game.defs, game.config).get(good)
    assert prospect is None or (prospect.export_bloc is None and not prospect.resale)
    placed = traders.home_orders(island, game.defs, game.config, world.turn + 1)
    orders = [o for o in placed if o.good == good]
    assert all(o.side == "sell" for o in orders)  # 輸出に向けて買わない
    for f in traders.traders_of(island, game.config):  # 手元の輸出の荷は島の市場に戻して売る
        item = traders.goods_of(f).get(good, {})
        if item.get("dir") == traders.EXPORT and stock.total(f.stock, good) > 0:
            assert any(o.facility is f and o.side == "sell" for o in orders)
            # 荷の仕入れ値を安くして、ほかの売り手より先に売れるようにする（売りが余っている財では、
            # 仕入れ値が島の値段より高い荷は何ターンも売れないことがある）
            item["held"][1] //= 2
    sent, held = [], [_export_cargo(game, island, good)]

    def each(w):
        sent.extend(
            s
            for s in world_state(w)["shipments"]
            if s["from"] == island_id
            and s["kind"] == "bloc"
            and s["good"] == good
            and s["loaded"] == w.turn
        )
        held.append(_export_cargo(game, w.islands[island_id], good))

    run_checked(game, world, 4, each)
    assert sent == []
    # 戻した荷は売れて減り、増えない
    assert held[0] > held[-1] and held == sorted(held, reverse=True), held


def test_embargo_stops_trade_between_the_two_countries(game, base):
    world = copy.deepcopy(base)
    a = world.islands[1]
    others = [i for i in world.island_ids() if i != 1]
    a.policy.embargoes = {str(i): [] for i in others}
    assert policy.blocked(world, 1, others[0], "coal")
    assert policy.blocked(world, others[0], 1, "coal")  # 相手の国からも止まる
    start = world.turn
    run_checked(game, world, 6)
    moved = [
        s
        for s in world_state(world)["shipments"]
        if s["loaded"] > start and 1 in (s["from"], s["to"]) and s["kind"] == "bloc"
    ]
    assert moved == []


def test_island_embargoed_by_everyone_keeps_running(game, base):
    """設計書の揺さぶりの試験: 全部の国から禁輸された島は、海外の商人と島の中だけで回り続ける。"""
    world = copy.deepcopy(base)
    target = 3
    for i in world.island_ids():
        if i != target:
            world.islands[i].policy.embargoes = {str(target): []}
    gdp = []
    run_checked(game, world, 24, lambda w: gdp.append(w.islands[target].stats.get("gdp", 0)))
    assert min(gdp) > 0
    assert world.islands[target].stats.get("population", 0) > 0


def test_fixed_bloc_price_clears_at_the_price(game, base):
    world = copy.deepcopy(base)
    bloc = blocs.blocs(world)[0]
    good, price = max(bloc["prices"].items(), key=lambda kv: kv[1])
    blocs.set_fixed(world, bloc, good, price)
    rep = world.islands[bloc["rep"]]
    assert any(e.kind == "bloc_price_fixed" for e in rep.log)
    run_checked(game, world, 3)
    bloc = next(b for b in blocs.blocs(world) if b["id"] == bloc["id"])
    assert bloc["prices"][good] == price
    blocs.set_fixed(world, bloc, good, 0)
    assert "fixed" not in bloc


def test_policy_orders_check_and_log(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    defs = game.defs
    ctx = context(game, world)
    with pytest.raises(OrderFailed):
        policy.check_tariff(island, {"good": "electricity", "rate": 10}, defs)
    policy.set_tariff(island, {"good": "coal", "rate": 12.5}, ctx)
    assert island.policy.tariffs["coal"] == to_basis(0.125)
    policy.set_tariff(island, {"good": "coal", "rate": 0}, ctx)
    assert "coal" not in island.policy.tariffs
    policy.set_import_quota(island, {"good": "coal", "quantity": 2.5}, ctx)
    assert island.policy.import_quotas["coal"] == 2500
    policy.set_import_quota(island, {"good": "coal"}, ctx)
    assert "coal" not in island.policy.import_quotas
    policy.set_export_cap(island, {"good": "coal", "quantity": 1.5}, ctx)  # 輸出の上限（W-348）
    assert island.policy.export_caps["coal"] == 1500
    policy.set_export_cap(island, {"good": "coal", "quantity": 0}, ctx)
    assert island.policy.export_caps["coal"] == 0 and policy.export_banned(island, "coal")
    policy.set_export_cap(island, {"good": "coal"}, ctx)
    assert "coal" not in island.policy.export_caps
    with pytest.raises(OrderFailed) as refused:  # 軍事品は商社が扱わない（MI-17）
        policy.check_export_cap(island, {"good": "weapons", "quantity": 1}, defs)
    assert refused.value.reason == "reason_arms_not_traded"
    policy.set_embargo(island, {"partner": 2, "good": "coal"}, ctx)
    policy.set_embargo(island, {"partner": 2, "good": "steel"}, ctx)
    assert island.policy.embargoes == {"2": ["coal", "steel"]}
    policy.set_embargo(island, {"partner": 2, "good": "coal", "lift": True}, ctx)
    assert island.policy.embargoes == {"2": ["steel"]}
    policy.set_embargo(island, {"partner": 2}, ctx)
    assert island.policy.embargoes == {"2": []}
    with pytest.raises(OrderFailed):
        policy.check_embargo(island, {"partner": 1}, defs)
    policy.write_notes(world, island)
    kinds = [e.kind for e in island.log]
    assert {"tariff_set", "tariff_removed", "import_quota_set", "import_quota_removed"} <= set(
        kinds
    )
    assert {"export_cap_set", "export_cap_zero", "export_cap_removed"} <= set(kinds)
    assert "embargo_set_good" in kinds and "embargo_lifted_good" in kinds and "embargo_set" in kinds
    for e in island.log:
        if e.kind.startswith("title_"):
            continue  # 称号の名前 {title} は、表示のときにサーバーが足す（messages.yaml の注）
        text = format_log(defs, e.kind, e.args)
        assert "{" not in text, (e.kind, text)
    assert world.islands[2].name in format_log(defs, "embargo_set", island.log[-1].args)
    # 禁輸された側の国にも知らせる（相手は禁輸した国の名前）
    told = [e for e in world.islands[2].log if e.kind.startswith("embargo")]
    assert [e.kind for e in told] == [
        "embargoed_good",
        "embargoed_good",
        "embargo_lifted_by_good",
        "embargoed",
    ]
    text = format_log(defs, told[-1].kind, told[-1].args)
    assert island.name in text and "{" not in text


# --- 援助 ---------------------------------------------------------------------------


def test_money_aid_is_a_transfer_in_both_balances(game, base):
    world = copy.deepcopy(base)
    donor, partner = _pair(world)
    amount = 5000
    donor.orders = [
        OrderState(id=1, seq=1, kind="send_aid", payload={"partner": partner.id, "amount": amount})
    ]
    game.engine.run_turn(world)
    assert donor.stats["aid.sent"] == amount
    assert donor.stats["bop.transfers"] == -amount
    assert partner.stats["bop.transfers"] == partner.stats["aid.received"] > 0
    assert any(e.kind == "aid_sent" for e in donor.log)
    assert any(e.kind == "aid_received" for e in partner.log)
    assert donor.stats["bop.current"] == donor.stats["bop.financial"]
    assert check(world) == []


def test_goods_aid_ships_goods_for_free(game, base):
    world = copy.deepcopy(base)
    donor, partner = _pair(world)
    good = "coal"
    stock.add(donor.warehouse, good, 50 * QUANTITY_SCALE, world.turn, game.defs.goods)
    contracts.aid(
        world, donor, {"partner": partner.id, "good": good, "quantity": 5, "turns": 3}, world.turn
    )
    c = contracts.contracts(world)[-1]
    assert c["aid"] and c["price"] == 0 and c["state"] == contracts.ACTIVE
    assert any(e.kind == "aid_goods_received" for e in partner.log)
    received = []
    run_checked(
        game,
        world,
        4,
        lambda w: received.append(w.islands[partner.id].stats.get("bop.transfers", 0)),
    )
    c = next(x for x in contracts.contracts(world) if x["id"] == c["id"])
    assert c["delivered"] > 0
    assert sum(received) > 0  # 届いた物は、受け取った国の経常収支の移転に入る


def test_aid_to_an_embargoed_country_is_refused(game, base):
    world = copy.deepcopy(base)
    donor, partner = _pair(world)
    partner.policy.embargoes = {str(donor.id): []}
    donor.orders = [
        OrderState(id=1, seq=1, kind="send_aid", payload={"partner": partner.id, "amount": 1000})
    ]
    game.engine.run_turn(world)
    failed = [e for e in donor.log if e.kind == "trade_request_failed"]
    assert failed and failed[0].args["reason"] == "reason_embargo"


# --- 為替の介入と固定相場 -----------------------------------------------------------------


def test_intervention_buys_foreign_currency_with_new_money(game, base):
    """介入の買いは、島の売り手（ここでは外貨を受け取った政府）から買う。買った外貨は、中央銀行どうしの
    融通で借りている分の利子と返済にも回るので、中央銀行の持ち高ではなく、介入で買った量と政府が売った
    量で確かめる。"""
    world = copy.deepcopy(base)
    island, other = _pair(world)
    amount = 20_000
    island.policy.fx_intervention = {str(other.id): amount}
    _give_fx(world, island, ledger.GOV, other.id, amount)
    before = fxmoney.holding(island, ledger.GOV, other.id)
    run_checked(game, world, 1)
    assert fxmoney.holding(island, ledger.GOV, other.id) < before
    assert island.stats.get(f"fx.intervened.{other.id}", 0) > 0
    assert any(e.kind == "fx_intervention" for e in island.journal)


def test_independent_central_bank_stops_steering_the_rate(game, base):
    world = copy.deepcopy(base)
    island, other = _pair(world)
    island.policy.fx_intervention = {str(other.id): 1000}
    island.policy.fx_peg = {}
    with pytest.raises(OrderFailed):
        policy.check_fx_peg(_independent(island), {"currency": other.id, "rate": 1.0}, game.defs)
    from hakoniwa_core.modules.central_bank import set_independence

    set_independence(island, {"independent": True}, context(game, world))
    assert island.policy.fx_intervention == {}
    assert any(e.kind == "cb_independent_fx" for e in island.log)


def _independent(island):
    copy_ = copy.deepcopy(island)
    copy_.policy.cb_independent = True
    return copy_


def test_peg_holds_the_rate_near_the_peg(game, base):
    world = copy.deepcopy(base)
    island, other = _pair(world)
    _give_fx(world, island, ledger.CB, other.id, 10**8)  # 守るのに十分な外貨準備
    peg = fxrates.rate(island, other.id)
    island.policy.fx_peg = {str(other.id): peg}
    band = fxrates.peg_band(game.config)
    rates = []
    run_checked(
        game, world, 6, lambda w: rates.append(fxrates.rate(w.islands[island.id], other.id))
    )
    assert island.policy.fx_peg == {str(other.id): peg}
    for r in rates:
        assert abs(r - peg) <= peg * band // BASIS + 1


def test_peg_breaks_when_reserves_run_out(game, base):
    """設計書の揺さぶりの試験: 外貨準備の少ない国の固定相場は、準備が尽きたターンに外れる。"""
    world = copy.deepcopy(base)
    # 前の月に外貨を買いに来た人がいない世界もある（輸入を手持ちで払えた月。世界の道筋次第）ので、
    # 買い手のいる月まで回す
    for _ in range(12):
        if _busiest(world) is not None:
            break
        run_checked(game, world, 1)
    island, other, volume = _busiest(world)
    have = fxmoney.holding(island, ledger.CB, other.id)
    _take_fx(world, island, ledger.CB, other.id, have - volume // 50)  # 準備を少しだけ残す
    # 商社などの手持ちの外貨も取り上げる（手持ちで輸入を払えると、外貨を買う人が来ず準備が減らない）
    for entity in fxmoney.entities_holding(island, other.id):
        if entity != ledger.CB:
            _take_fx(world, island, entity, other.id, fxmoney.holding(island, entity, other.id))
    island.policy.fx_peg = {str(other.id): fxrates.rate(island, other.id) * 95 // 100}
    broken = []
    run_checked(
        game,
        world,
        6,
        lambda w: broken.extend(e for e in w.islands[island.id].log if e.kind == "fx_peg_broken"),
    )
    assert broken and island.policy.fx_peg == {}
    assert fxmoney.holding(island, ledger.CB, other.id) >= 0


def test_peg_far_from_the_rate_moves_it_by_the_band(game, base):
    """決めたレートが値幅の外なら、寄せる向きの注文だけを出し、レートは値幅ずつ寄っていく（買いと
    売りを値幅の同じ端に出して、自分どうしで当たっていた不具合の確かめ）。"""
    world = copy.deepcopy(base)
    island, other = _pair(world)
    _give_fx(world, island, ledger.CB, other.id, 10**9)  # 市場の厚みよりずっと多く
    start = fxrates.rate(island, other.id)
    island.policy.fx_peg = {str(other.id): start // 2}
    rates = []
    run_checked(
        game, world, 3, lambda w: rates.append(fxrates.rate(w.islands[island.id], other.id))
    )
    assert island.policy.fx_peg  # 準備は十分にある
    width = to_basis(game.config.get("fx.band"))
    # 毎ターンほぼ値幅だけ下がる。片側だけの注文では、相手のない量 ÷（相手のない量 + 市場の厚み）の
    # 割合だけ動く（fx._step）ので、準備が厚みよりずっと多くても、値幅の端にわずかに届かないことが
    # ある（自分どうしで当たる不具合では、レートがほとんど動かなかった）
    for before, after in zip([start, *rates], rates, strict=False):
        low = before * (BASIS - width) // BASIS
        assert after <= low + (before - low) // 100 + 1


def _passive(game, island, other, depth, reference, width):
    """受け身の注文だけの板を作り、(島の中央銀行の買い, 島の中央銀行の売り) の量を返す。上限は貿易の
    段と同じく abroad.reserve_room で。"""
    room = abroad.reserve_room(island, game.config)
    book = fxrates.Book(
        depth=depth,
        reserve_room=None if room is None else fxrates.to_foreign(island, other.id, room),
    )
    fxrates.dealer_orders(island, other.id, book, reference, width)
    assert all(who == ledger.CB for _, who, _ in book.buys + book.sells)  # 発行した国は出さない
    return (
        sum(o.quantity for o, who, _ in book.buys if who == ledger.CB),
        sum(o.quantity for o, who, _ in book.sells if who == ledger.CB),
    )


def test_passive_orders_stop_at_the_reserve_cap(game, base):
    """受け身の買いで中央銀行が持つ外国の資産は、借りている額を引いた正味で年の GDP の
    fx.reserve_share まで。上限に届くと買わない（関門で、外貨準備が年の GDP の何倍にも増え続けた
    直し）。売りは出す。GDP の記録がなければ上限なし。"""
    world = copy.deepcopy(base)
    island = next(  # 融通で借りていない島（借りていれば、その分まで買える）
        world.islands[i]
        for i in world.island_ids()
        if not swap.owed(world.islands[i]) and len(fxrates.rates(world.islands[i])) > 0
    )
    other = world.islands[int(min(fxrates.rates(island), key=int))]
    reference = fxrates.rate(island, other.id)
    width = to_basis(game.config.get("fx.band"))
    depth = 10_000
    _give_fx(world, island, ledger.CB, other.id, depth)
    share = to_basis(game.config.get("fx.reserve_share"))
    island.economy.gdp_history = [10**12] * 12  # 上限まで遠い
    cap = 10**12 * 12 * share // BASIS
    have = abroad.foreign_assets(island, ledger.CB) - swap.debt_value(island)
    assert abroad.reserve_room(island, game.config) == cap - have
    assert _passive(game, island, other, depth, reference, width)[0] == depth
    island.economy.gdp_history = [1] * 12  # 上限を超えている
    assert abroad.reserve_room(island, game.config) == 0
    cb_buy, cb_sell = _passive(game, island, other, depth, reference, width)
    assert cb_buy == 0 and cb_sell > 0
    island.economy.gdp_history = []  # 建国の最初のターン
    assert abroad.reserve_room(island, game.config) is None
    assert _passive(game, island, other, depth, reference, width)[0] == depth


def test_gate_flags_foreign_assets_that_keep_growing(game, base):
    recorder = Recorder(base, game.defs, game.config)
    world = copy.deepcopy(base)
    recorder.record(world)
    rec = next(iter(recorder.islands.values()))
    rec.reserves = [0.1] * 150
    assert not any("外国の資産" in line for line in recorder.failures(start=0))
    rec.reserves = [0.1] * 30 + [0.1 + 0.01 * t for t in range(120)]  # 120 ターンで 1.19 増える
    assert any("増え続けている" in line for line in recorder.failures(start=0))
    rec.reserves = [2.5] * 150
    assert any("まで増えた" in line for line in recorder.failures(start=0))


# --- 中央銀行どうしの融通（3-3 の続き） ----------------------------------------------------


def _bloc_trio(world):
    """決済通貨のある圏の (発行した島, 借り手, 貸し手)。

    借り手と貸し手は、発行した島でない加盟国。
    """
    for b in blocs.blocs(world):
        members = [i for i in sorted(b["members"]) if i != b["currency"]]
        if len(members) >= 2:
            return (world.islands[b["currency"]], *(world.islands[i] for i in members[:2]))
    raise AssertionError("加盟国が2つ以上の圏がない")


def _clean_swaps(world, *islands):
    """試験のため、島の融通の貸し借りと国際収支の流れを消す（貸し借りの相手の側の記録も）。土台の
    世界で前に免除した利子と、減らした預かりの請求の累計も消す。"""
    for island in islands:
        for total in (swap.WAIVED, swap.CLAIMS_CUT):
            swap.island_state(island).pop(total, None)
        for key, row in list(swap.owed(island).items()):
            for lender in list(row):
                swap._book(world, int(lender), island.id, int(key), -row[lender])
        for key, row in list(swap.lent(island).items()):
            for borrower in list(row):
                swap._book(world, island.id, int(borrower), int(key), -row[borrower])
        island.scratch.pop(balance.KEY, None)


def test_central_bank_borrows_from_a_bloc_surplus_before_the_issuer(game, base):
    """融通は、同じ圏で決済通貨が余っている加盟国の中央銀行から先に借り、足りない分を発行した国の
    中央銀行から借りる。貸し借りは両方の国の国際収支の金融収支に入り、釣り合う。"""
    world = copy.deepcopy(base)
    issuer, borrower, lender = _bloc_trio(world)
    c = issuer.id
    _clean_swaps(world, issuer, borrower, lender)
    # 計画経済の島が貿易の段の終わりに中央銀行に預けた外貨（FX-83）は、次の為替の段の後に戻る
    # 分なので、先に戻して手元の余りだけを見る
    for island in world.islands.values():
        export_plan.withdraw_deposits(world, island)
    borrower.economy.gdp_history = [10**12] * 12  # 上限まで遠い
    keep = fxrates.turnover(lender, c) * game.config.get("fx.swap_keep_turns")
    have = fxmoney.holding(lender, ledger.CB, c)
    _give_fx(world, lender, ledger.CB, c, keep - have + 30_000)  # 余りは 30,000
    lender.scratch.pop(balance.KEY, None)
    spares = dict(swap.lenders(world, game.config, borrower.id, c))
    assert spares[lender.id] == 30_000
    spare = sum(spares.values())  # ほかの加盟国にも余りがあれば、その分も
    want = spare + 20_000
    before = fxmoney.holding(borrower, ledger.CB, c)
    got = swap.draw(world, game.config, borrower.id, c, want)
    assert got == want
    pool = sum(v for k, v in swap.owed(borrower)[str(c)].items() if int(k) != c)
    assert pool == spare  # 加盟国の余りを先に（ほかの加盟国にも余りがあれば比例して）
    assert swap.owed(borrower)[str(c)][str(c)] == 20_000  # 残りは発行した国から
    assert swap.lent(lender)[str(c)][str(borrower.id)] <= 30_000
    assert swap.issued(issuer) == 20_000
    assert fxmoney.holding(borrower, ledger.CB, c) == before + want
    assert swap.reconcile(world) == [] and check(world) == []
    for island in (borrower, lender):
        current, financial = balance.totals(island.scratch[balance.KEY])
        assert current == 0 and financial == 0
    assert borrower.scratch[balance.KEY]["liabilities.swaps"] > 0
    assert lender.scratch[balance.KEY]["assets.swaps"] > 0
    # 借りている国は、同じ通貨を貸さない（借り手から借りる国があっても、借り手は貸し手にならない）
    _give_fx(world, borrower, ledger.CB, c, 10**9)
    assert borrower.id not in dict(swap.lenders(world, game.config, lender.id, c))


def test_swap_borrowing_stops_at_the_quota(game, base):
    """借りられるのは年の GDP の fx.swap_quota まで。

    使い切ると、受け身の売りは持っている分だけになる。
    """
    world = copy.deepcopy(base)
    issuer, borrower, third = _bloc_trio(world)
    c = issuer.id
    _clean_swaps(world, borrower)
    borrower.economy.gdp_history = [10**12] * 12
    assert swap.available(world, game.config, borrower.id, c) > 0
    borrower.economy.gdp_history = [0] * 11 + [1]  # 上限は 0
    assert swap.available(world, game.config, borrower.id, c) == 0
    assert swap.draw(world, game.config, borrower.id, c, 10_000) == 0
    borrower.economy.gdp_history = [10**12] * 12
    room = swap.issuer_room(world, issuer, game.config)
    # 発行した国は上限まで作って、ほかの加盟国に貸した（残りは 0）。借り手自身に貸すと、作れる額の
    # 大きさ（圏の GDP で決まる）しだいで借り手の上限まで食い、上限の確かめと混ざる
    swap._book(world, c, third.id, c, room)
    assert swap.issuer_room(world, issuer, game.config) == 0
    assert swap.available(world, game.config, borrower.id, c) == sum(
        spare for _, spare in swap.lenders(world, game.config, borrower.id, c)
    )


def test_fx_lending_limits_are_shared_between_borrowers(game, monkeypatch):
    """加盟国の余りを使い切ってから発行枠を使い、貸した外貨と発行枠は次の借り手と重複しない。"""
    world = generate_world(1, 6, game.config, game.defs)
    lender_ids = (1, 2, 3)
    first, second, currency = 4, 5, 6
    issuer = world.islands[currency]
    monkeypatch.setitem(game.config.get("fx"), "swap_issuer_share", 0.0002)
    blocs.create(world, issuer, "試験の圏", True, 0)
    (bloc,) = blocs.blocs(world)
    for island in world.islands.values():
        island.economy.gdp_history = [100]
        if island.id != currency:
            assert blocs.join(world, island, bloc) is None
    for i in lender_ids:
        _give_fx(world, world.islands[i], ledger.CB, currency, 1)
    limits = swap.LendingLimits(world, game.config)
    assert swap.issuer_room(world, issuer, game.config) == 1

    assert swap.draw(world, game.config, first, currency, 2, limits=limits) == 2
    assert swap.issued(issuer) == 0  # 各島の取り分を切り捨てても、余りから 2 を貸せる。
    for i in lender_ids:  # 板寄せを始めた後に外貨が増えても、最初の余りの残りは 1。
        _give_fx(world, world.islands[i], ledger.CB, currency, 1)
    assert swap.draw(world, game.config, second, currency, 3, limits=limits) == 2
    assert swap.issued(issuer) == 1
    assert swap.available(world, game.config, first, currency, limits=limits) == 0
    assert check(world) == []


def test_swap_interest_is_paid_and_the_issuer_is_repaid_first(game, base):
    """利子は発行した国の政策金利 + fx.swap_spread で毎ターン払い（払えない分は借りた額に足す）、
    手元に置く分より多く持ったら、発行した国から先に返す。"""
    world = copy.deepcopy(base)
    issuer, borrower, lender = _bloc_trio(world)
    c = issuer.id
    _clean_swaps(world, issuer, borrower, lender)
    swap._book(world, c, borrower.id, c, 100_000)
    swap._book(world, lender.id, borrower.id, c, 50_000)
    rate = swap.rate(world, game.config, c)
    assert rate == issuer.policy.policy_rate + to_basis(game.config.get("fx.swap_spread"))
    # 持っている決済通貨がない: 利子は借りた額に足す
    _take_fx(world, borrower, ledger.CB, c, fxmoney.holding(borrower, ledger.CB, c))
    swap.service(world, game.config)
    assert swap.owed(borrower)[str(c)][str(c)] == 100_000 + ledger.interest(100_000, rate)
    assert swap.lent(lender)[str(c)][str(borrower.id)] == 50_000 + ledger.interest(50_000, rate)
    assert borrower.scratch[balance.KEY]["income"] < 0
    # 多く持つと、発行した国から先に返す
    owed_issuer = swap.owed(borrower)[str(c)][str(c)]
    keep = fxrates.turnover(borrower, c)
    _give_fx(world, borrower, ledger.CB, c, keep + owed_issuer + 10_000)
    lender_before = fxmoney.holding(lender, ledger.CB, c)
    swap.service(world, game.config)
    assert str(c) not in swap.owed(borrower).get(str(c), {})  # 発行した国の分は返し終えた
    assert swap.issued(issuer) == 0
    assert fxmoney.holding(lender, ledger.CB, c) > lender_before  # 加盟国にも利子と返済
    assert swap.reconcile(world) == [] and check(world) == []


def test_island_order_does_not_change_swap_service(game, monkeypatch):
    """利子と元本は支払いの初めの手持ちから払い、受け取った分はこの処理が終わってから使える。"""
    world = generate_world(1, 3, game.config, game.defs)
    c, amount = 3, 120_000
    world.islands[c].policy.policy_rate = 600
    due = ledger.interest(amount, swap.rate(world, game.config, c))
    for i in (1, 2):
        fxrates.rates(world.islands[i])[str(c)] = BASIS
    # 島 2 が発行国から借りる前に島 1 へ貸していた。今、島 1 には返す分があり、島 2 にはない。
    swap._book(world, 2, 1, c, amount)
    swap._book(world, c, 2, c, amount)
    _give_fx(world, world.islands[1], ledger.CB, c, amount + due)
    assert fxmoney.holding(world.islands[2], ledger.CB, c) == 0

    forward, backward = copy.deepcopy(world), copy.deepcopy(world)
    swap.service(forward, game.config)
    with monkeypatch.context() as patch:
        patch.setattr(WorldState, "island_ids", lambda w: sorted(w.islands, reverse=True))
        swap.service(backward, game.config)

    def result(serviced):
        island = serviced.islands[2]
        return swap.debt_in(island, c), fxmoney.holding(island, ledger.CB, c)

    assert result(forward) == result(backward) == (amount + due, amount + due)
    assert forward == backward
    for serviced in (forward, backward):
        assert swap.debt_in(serviced.islands[1], c) == 0
        assert check(serviced) == []


def test_issuer_central_bank_no_longer_hoards_member_currencies(game, base):
    """決済通貨を発行した国の中央銀行は、加盟国の通貨をため込まない（受け身の売りは借り手の中央銀行
    が出し、発行した国は貸すだけ）。発行した国が新しく作って貸す額は上限の中。"""
    world = copy.deepcopy(base)
    run_checked(game, world, 12)
    for b in blocs.blocs(world):
        issuer = world.islands[b["currency"]]
        held = sum(fxmoney.holding(issuer, ledger.CB, m) for m in b["members"] if m != issuer.id)
        assert held == 0
        gdp = swap.users_gdp(world, issuer.id)  # その通貨を決済通貨にする加盟国の GDP（FX-81）
        share = to_basis(game.config.get("fx.swap_issuer_share"))
        assert swap.issued(issuer) <= gdp * share // BASIS + gdp // 100  # 利子を足した分の余裕
        assert issuer.stats["fx.swap.lent"] >= swap.issued(issuer)


# --- 発行した国が作って貸す上限（FX-81） -------------------------------------------------


def _users(world, gdp=1_000_000):
    """試験のため、決済通貨のある圏の加盟国の年の GDP を 12 × gdp × (島の番号 + 1) にそろえ、
    加盟国の決済通貨のレートを 1 対 1 にし、発行した国の貸しを消す。(発行した島, 圏) を返す。"""
    issuer, _, _ = _bloc_trio(world)
    c = issuer.id
    bloc = next(b for b in blocs.blocs(world) if b["currency"] == c)
    for island in world.islands.values():
        island.economy.gdp_history = [gdp * (island.id + 1)] * 12
        if island.id != c:
            fxrates.rates(island)[str(c)] = BASIS
    _clean_swaps(world, *world.islands.values())
    return issuer, bloc


def _annual(island):
    return debt.annual_gdp(island.economy)


def test_issuer_room_counts_the_gdp_of_the_currency_users(game, base):
    """(a) 発行した国が作って貸せる上限は、その通貨を決済通貨にする圏の加盟国（発行した国を含む）の
    年の GDP の合計 × fx.swap_issuer_share。発行した国 1 島の GDP より大きい。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    share = to_basis(game.config.get("fx.swap_issuer_share"))
    members = set(bloc["members"]) | {issuer.id}
    assert len(members) >= 3
    total = sum(_annual(world.islands[i]) for i in members)
    assert swap.users_gdp(world, issuer.id) == total
    assert swap.issuer_room(world, issuer, game.config) == total * share // BASIS
    assert swap.issuer_room(world, issuer, game.config) > _annual(issuer) * share // BASIS
    # 画面にも同じ残りが出る
    assert swap.view(world, issuer, game.config)["issuer_room"] == total * share // BASIS


def test_issuer_room_counts_a_member_of_two_blocs_once(game, base):
    """(d) 2 つの圏が同じ通貨を決済通貨にしていても、両方に入っている国は 1 度だけ数える。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    before = swap.users_gdp(world, issuer.id)
    second = copy.deepcopy(bloc)
    second["id"] = max(b["id"] for b in blocs.blocs(world)) + 1
    second["members"] = [m for m in bloc["members"] if m != issuer.id][:2]
    blocs.blocs(world).append(second)
    assert swap.users_gdp(world, issuer.id) == before


def test_issuer_room_drops_a_member_that_left(game, base):
    """(c) 圏を抜けた島は合計に入らない。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    before = swap.users_gdp(world, issuer.id)
    gone = world.islands[max(m for m in bloc["members"] if m != issuer.id)]
    others = [b for b in blocs.blocs(world) if b["currency"] == issuer.id and b is not bloc]
    assert all(gone.id not in b["members"] for b in others)
    assert blocs.leave(gone, bloc) is None
    blocs.settle_leaves(world)
    assert swap.users_gdp(world, issuer.id) == before - _annual(gone)


def test_issuer_room_skips_members_without_a_rate(game, base):
    """(e) 加盟国の GDP は、その島の今の決済通貨のレートで発行した国の通貨に直して足し、レートのない
    島（まだその通貨を取引していない加盟国）は数えない。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    c = issuer.id
    before = swap.users_gdp(world, c)
    cheap, unrated = [world.islands[m] for m in sorted(bloc["members"]) if m != c][:2]
    fxrates.rates(cheap)[str(c)] = 2 * BASIS  # 決済通貨 1 が自国通貨 2: GDP は半分の値
    del fxrates.rates(unrated)[str(c)]
    assert not fxrates.has_rate(unrated, c)
    expected = before - _annual(cheap) + _annual(cheap) // 2 - _annual(unrated)
    assert swap.users_gdp(world, c) == expected


def test_borrower_quota_still_binds_before_the_wider_issuer_room(game, base):
    """(b) 借り手の枠（自国の年の GDP の fx.swap_quota）は今のまま先に効く。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    c = issuer.id
    borrower = world.islands[min(m for m in bloc["members"] if m != c)]
    quota = to_basis(game.config.get("fx.swap_quota"))
    limit = fxrates.to_foreign(borrower, c, _annual(borrower) * quota // BASIS)
    assert swap.issuer_room(world, issuer, game.config) > limit  # 発行した国の上限は広い
    got = swap.draw(world, game.config, borrower.id, c, limit * 10)
    assert got <= limit + 1
    assert swap.quota_room(borrower, game.config) <= fxrates.to_own(borrower, c, 1)
    assert swap.available(world, game.config, borrower.id, c) <= 1
    assert swap.reconcile(world) == []


def test_issuer_room_counts_what_is_still_owed(game, base):
    """上限は作って貸した額の未返済の残りで数え、返せば戻る。"""
    world = copy.deepcopy(base)
    issuer, bloc = _users(world)
    c = issuer.id
    borrower = world.islands[min(m for m in bloc["members"] if m != c)]
    full = swap.issuer_room(world, issuer, game.config)
    swap._book(world, c, borrower.id, c, 40_000)
    assert swap.issuer_room(world, issuer, game.config) == full - 40_000
    swap._pay_back(world, borrower, c, c, 0)  # 0 は記録を変えない
    _give_fx(world, borrower, ledger.CB, c, 40_000)
    swap._pay_back(world, borrower, c, c, 40_000)
    assert swap.issued(issuer) == 0
    assert swap.issuer_room(world, issuer, game.config) == full
    assert swap.reconcile(world) == []


# --- 払えない利子を借りに足すのは枠の残りまで（FX-82） ---------------------------------------


def _issuer_loan(world, game, gdp):
    """試験のため、借り手の年の GDP を 12 × gdp にし、決済通貨の持ちを 0 にして、発行した国だけから
    借りている形にする（それまでに免除した利子の記録も消す）。(発行した島, 借り手, 通貨, 利率) を
    返す。"""
    issuer, borrower, _ = _bloc_trio(world)
    c = issuer.id
    _clean_swaps(world, *world.islands.values())
    for island in world.islands.values():
        swap.waived(island).clear()
    borrower.economy.gdp_history = [gdp] * 12
    _take_fx(world, borrower, ledger.CB, c, fxmoney.holding(borrower, ledger.CB, c))
    return issuer, borrower, c, swap.rate(world, game.config, c)


def test_unpaid_interest_is_added_only_up_to_the_quota(game, base):
    """払えない利子は、借り手の枠の残り（同じ時点の決済通貨の値）までだけ借りに足し、残りは免除して
    貸し手の島に借り手ごとに記録する。免除した分は所得収支に入れない（国際収支は釣り合ったまま）。"""
    world = copy.deepcopy(base)
    issuer, borrower, c, rate = _issuer_loan(world, game, 10**9)
    full = fxrates.to_foreign(borrower, c, swap.quota_room(borrower, game.config))
    loan = full - ledger.interest(full, rate) // 2
    swap._book(world, c, borrower.id, c, loan)
    room = fxrates.to_foreign(borrower, c, swap.quota_room(borrower, game.config))
    due = ledger.interest(loan, rate)
    assert 0 < room < due
    swap.service(world, game.config)
    assert swap.owed(borrower)[str(c)][str(c)] == loan + room
    assert swap.waived(issuer)[str(c)][str(borrower.id)] == due - room
    assert swap.waived_value(issuer) == due - room  # 発行国は自国の通貨で貸した
    assert borrower.scratch[balance.KEY]["income"] == -balance.value_of(world, borrower, c, room)
    assert swap.reconcile(world) == [] and check(world) == []


def test_unpaid_interest_is_waived_when_the_borrower_is_over_the_quota(game, base):
    """借りが枠を超えている（GDP が縮んだ・通貨が安くなった）借り手は、払えない利子を借りに
    足さない。"""
    world = copy.deepcopy(base)
    issuer, borrower, c, rate = _issuer_loan(world, game, 1)  # 枠はほぼ 0
    swap._book(world, c, borrower.id, c, 100_000)
    assert swap.quota_room(borrower, game.config) == 0
    for _ in range(3):
        swap.service(world, game.config)
    assert swap.owed(borrower)[str(c)][str(c)] == 100_000  # 積もらない
    assert swap.waived(issuer)[str(c)][str(borrower.id)] == 3 * ledger.interest(100_000, rate)
    assert swap.reconcile(world) == [] and check(world) == []


def test_interest_and_principal_are_still_paid_over_the_quota(game, base):
    """枠を超えていても、手元の決済通貨で払える利子は払い、余りで元本を返す（外貨が入れば
    借りは減る）。"""
    world = copy.deepcopy(base)
    issuer, borrower, c, rate = _issuer_loan(world, game, 1)
    swap._book(world, c, borrower.id, c, 100_000)
    due = ledger.interest(100_000, rate)
    keep = fxrates.turnover(borrower, c)
    _give_fx(world, borrower, ledger.CB, c, keep + due + 30_000)
    swap.service(world, game.config)
    assert swap.owed(borrower)[str(c)][str(c)] == 70_000  # 利子を払い、30,000 を返した
    assert not swap.waived(issuer)
    assert swap.reconcile(world) == [] and check(world) == []


def test_world_check_finds_swap_mismatch(game, base):
    world = copy.deepcopy(base)
    issuer, borrower, _ = _bloc_trio(world)
    swap.owed(borrower).setdefault(str(issuer.id), {})[str(issuer.id)] = 123
    swap.lent(issuer).pop(str(issuer.id), None)
    assert any("合いません" in p for p in swap.reconcile(world))


def _busiest(world):
    """前のターンに外貨を買いに来た量（中央銀行を除く）の一番多かった (島, 相手の通貨の島, 売買量)。
    買い手がどこにもいなければ None。
    固定相場の準備が減るのは買い手がいるときだけなので、売買量でなく買いの量で選ぶ（売買量で選ぶと、
    輸出の手取りを売るだけで買い手のいない組に当たることがあった）。"""
    found = [
        (
            island.stats.get(f"fx.wanted.{key}", 0),
            island.stats.get(f"fx.volume.{key}", 0),
            i,
            int(key),
        )
        for i, island in world.islands.items()
        for key in fxrates.rates(island)
        if int(key) != i
    ]
    wanted, volume, i, other = max(found)
    if wanted <= 0 or volume <= 0:
        return None
    return world.islands[i], world.islands[other], volume


def _take_fx(world, holder, entity, currency, amount):
    """試験のため、holder の entity の外貨 currency を、発行した島の中央銀行に戻す。"""
    if amount <= 0:
        return
    value = fxrates.to_own(holder, currency, amount)
    fxmoney.transfer(
        world, currency, (holder.id, entity), (currency, ledger.CB), amount, "fx_exchange", value
    )


# --- 外国の国債 -----------------------------------------------------------------------


def _bonds_stage(world, bids):
    stage = Bonds()
    stage.world = world
    stage.bids = {bid.name: bid for bid in bids}
    return stage


def test_central_bank_buys_foreign_bonds_at_auction_and_is_repaid(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    before = fxmoney.holding(holder, ledger.CB, issuer.id)
    _give_fx(world, holder, ledger.CB, issuer.id, 50_000)
    open_books(issuer)
    bid = abroad.Bid(holder.id, ledger.CB, budget=50_000, target=50_000)
    stage = _bonds_stage(world, [bid])
    ctx = context(game, world)
    sold = stage.issue(issuer, ctx, 200_000, "bond_1y", "bonds_issued")
    bought = bid.done
    assert sold > 0 and bought > 0 and bid.budget == 50_000 - bought
    assert abroad.held(holder, ledger.CB, issuer.id)[0] == bought
    assert fxmoney.holding(holder, ledger.CB, issuer.id) == before + 50_000 - bought
    assert abroad.reconcile(world) == [] and check(world) == []
    books_ok(game, issuer)
    assert holder.scratch[balance.KEY]["assets.bonds"] > 0
    assert issuer.scratch[balance.KEY]["liabilities.bonds"] == bought
    assert any(e.kind == "bonds_bought_abroad" for e in issuer.log)
    # 満期（この銘柄だけ）: 利子と額面が外貨の持ち高に戻り、所得収支に入る
    bond = issuer.bonds[-1]
    issuer.bonds = [bond]
    ctx.turn = bond.maturity
    open_books(issuer)
    for island in (holder, issuer):  # 前のターンの国際収支（融通の利子など）を外す
        island.scratch.pop(balance.KEY, None)
    stage._pay(issuer, ctx, stage_payer())
    assert abroad.held(holder, ledger.CB, issuer.id)[0] == 0
    assert fxmoney.holding(holder, ledger.CB, issuer.id) > before + 50_000
    assert holder.scratch[balance.KEY]["income"] > 0
    assert issuer.scratch[balance.KEY]["income"] < 0
    assert abroad.reconcile(world) == [] and check(world) == []
    books_ok(game, issuer)


def stage_payer():
    from hakoniwa_core.economy import BONDS, Payer

    return Payer(ledger.GOV, BONDS)


def test_default_cuts_foreign_holders_too(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    bank = ledger.bank_entity(holder.economy.banks[0])
    _give_fx(world, holder, bank, issuer.id, 40_000)
    bid = abroad.Bid(holder.id, bank, budget=40_000, premium=0)
    stage = _bonds_stage(world, [bid])
    ctx = context(game, world)
    stage.issue(issuer, ctx, 10**9, "bond_1y", "bonds_issued")
    face = abroad.held(holder, bank, issuer.id)[0]
    assert face > 0
    stage._default(issuer, ctx, list(issuer.bonds), "bond_default_ordered")
    haircut = game.config.get("bonds.haircut")
    assert abroad.held(holder, bank, issuer.id)[0] == face - int(face * haircut)
    loss = books.facility_items(holder)[banks_number(bank)][books.FX_REALIZED]
    assert loss < 0
    assert abroad.reconcile(world) == [] and check(world) == []


def banks_number(bank):
    return int(bank.split(":")[1])


def test_foreign_holders_trade_in_the_secondary_market(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    _give_fx(world, holder, ledger.GOV, issuer.id, 30_000)
    stage = _bonds_stage(world, [abroad.Bid(holder.id, ledger.GOV, budget=30_000, target=30_000)])
    ctx = context(game, world)
    stage.issue(issuer, ctx, 10**9, "bond_1y", "bonds_issued")
    face = abroad.held(holder, ledger.GOV, issuer.id)[0]
    assert face > 0
    # 売る: 国内の銀行が買い手（中央銀行の買いの政策で必ず買い手がいるようにする）
    issuer.policy.cb_independent = False
    issuer.policy.cb_bond_trade = 10**9
    seller = abroad.Bid(holder.id, ledger.GOV, sell=face, target=face)
    stage.bids = {seller.name: seller}
    open_books(issuer)
    stage._secondary(issuer, ctx)
    assert seller.done > 0
    assert abroad.held(holder, ledger.GOV, issuer.id)[0] == face - seller.done
    assert abroad.reconcile(world) == [] and check(world) == []
    books_ok(game, issuer)


def test_capital_controls_decide_who_may_buy(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    defs = game.defs
    bank = ledger.bank_entity(0)
    holder.policy.capital_controls = policy.FREE
    issuer.policy.capital_controls = policy.FREE
    assert abroad.may_buy(world, defs, holder, bank, issuer)
    issuer.policy.capital_controls = policy.OFFICIAL
    assert not abroad.may_buy(world, defs, holder, bank, issuer)
    assert abroad.may_buy(world, defs, holder, ledger.CB, issuer)
    holder.policy.capital_controls = policy.CLOSED
    assert not abroad.may_buy(world, defs, holder, ledger.CB, issuer)
    with pytest.raises(OrderFailed) as e:
        policy.check_foreign_bonds(
            holder, {"issuer": issuer.id, "holder": "cb", "amount": 100}, defs
        )
    assert e.value.reason == "reason_capital_closed"
    policy.check_foreign_bonds(holder, {"issuer": issuer.id, "holder": "cb", "amount": -100}, defs)
    holder.policy.capital_controls = ""
    regime = holder.regime["economy"]
    assert policy.capital_controls(holder, defs) == defs.regimes[regime]["capital_controls"]


def test_banks_plan_foreign_currency_only_when_it_pays_and_capital_is_free(game, base, monkeypatch):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    # 銀行の資本と準備の余りは世界の道筋で変わる（足りないと外貨を持たない）。ここでは引き合うかと
    # 資本の出入りの決まりだけを見るので、資本と余りは足りていることにする
    from hakoniwa_core.economy import banks as bank_book

    monkeypatch.setattr(bank_book, "capital_ratio", lambda *a, **k: 1.0)
    monkeypatch.setattr(bank_book, "excess_reserves", lambda *a, **k: 10**12)
    holder.policy.capital_controls = policy.FREE
    issuer.policy.capital_controls = policy.FREE
    # 相手の通貨の値下がりの率を引いても引き合うだけ上乗せする（値下がりの率は世界の流れで変わる）
    falling = max(0, to_basis(abroad.depreciation(holder, issuer.id)))
    issuer.economy.finance["yields"] = [y + 500 + falling for y in issuer.economy.finance["yields"]]
    holder.economy.finance["yields"] = list(holder.economy.finance["yields"])
    assert abroad.bank_pick(world, game.defs, game.config, holder, world.turn) == issuer.id
    needs = abroad.bank_needs(world, game.defs, game.config, holder, world.turn)
    assert needs and all(issuer.id in v and v[issuer.id] > 0 for v in needs.values())
    holder.policy.capital_controls = policy.OFFICIAL
    assert abroad.bank_needs(world, game.defs, game.config, holder, world.turn) == {}
    holder.policy.capital_controls = policy.FREE
    issuer.economy.finance["yields"] = list(holder.economy.finance["yields"])
    assert abroad.bank_pick(world, game.defs, game.config, holder, world.turn) is None


def test_central_bank_order_buys_foreign_bonds_over_turns(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    # 中央銀行の外貨は、貿易の段で商社の輸入の支払いにも売られる（国債の段より前）。その分を
    # 売っても残る額を渡す（建国から 40 ターンの世界の輸入の多さで、200,000 では尽きることがある）
    _give_fx(world, holder, ledger.CB, issuer.id, 2_000_000)
    holder.policy.foreign_bonds = {"cb": {str(issuer.id): 20_000}}
    bought = []
    run_checked(
        game,
        world,
        12,
        lambda w: bought.extend(
            e.args["amount"] for e in holder.log if e.kind.startswith("foreign_bonds_bought")
        ),
    )
    # 売りに出た額面が決めた額に届かないターンは foreign_bonds_bought_short と出る（どちらも
    # 買っている）
    assert bought and sum(bought) > 0
    stats = holder.stats
    assert stats["foreign_bonds.cb"] > 0
    assert stats["fx.reserves"] >= stats["foreign_bonds.cb"]


def test_world_check_finds_foreign_bond_mismatch(game, base):
    world = copy.deepcopy(base)
    holder, issuer = _pair(world)
    abroad._add(holder, ledger.GOV, issuer.id, 10, 10)
    problems = abroad.reconcile(world)
    assert problems and "合いません" in problems[0]


def test_island_order_does_not_change_the_bond_stage(game, base, monkeypatch):
    """国債の段（世界の段）は、島を逆の順に処理しても同じ結果になる（外国の持ち手の注文を段の初めに
    決め、ある島の処理がほかの島の処理の読む値を変えないため）。貿易の段は島の番号の順に決めるので、
    ここでは国債の段の中だけ順番を逆にする。"""

    def scenario(world):
        holder, issuer = _pair(world)
        # 融通で借りている分は先に返すので、その分も渡す
        _give_fx(world, holder, ledger.CB, issuer.id, 100_000 + swap.debt_in(holder, issuer.id))
        holder.policy.foreign_bonds = {"cb": {str(issuer.id): 10_000}}
        _give_fx(world, issuer, ledger.GOV, holder.id, 100_000)
        issuer.policy.foreign_bonds = {"gov": {str(holder.id): 10_000}}
        for island in world.islands.values():
            island.policy.capital_controls = policy.FREE
        return world

    forward = scenario(copy.deepcopy(base))
    holder = _pair(forward)[0].id
    bought = []
    run(
        game,
        forward,
        8,
        lambda w: bought.append(w.islands[holder].stats.get("foreign_bonds.cb", 0)),
    )
    assert max(bought) > 0
    original = Bonds.resolve

    def backward_resolve(self, requests, ctx):
        with monkeypatch.context() as patch:
            patch.setattr(WorldState, "island_ids", lambda w: sorted(w.islands, reverse=True))
            return original(self, requests, ctx)

    monkeypatch.setattr(Bonds, "resolve", backward_resolve)
    backward = scenario(copy.deepcopy(base))
    run(game, backward, 8)
    assert world_digest(forward) == world_digest(backward)


# --- 保存と国際収支 ---------------------------------------------------------------------


def test_new_policy_fields_survive_saving_and_old_saves_load(game, base):
    world = copy.deepcopy(base)
    island = world.islands[1]
    island.policy.tariffs = {"coal": 100}
    island.policy.embargoes = {"2": ["coal"]}
    island.policy.capital_controls = "closed"
    island.policy.foreign_bonds = {"cb": {"2": 5}}
    data = json.loads(json.dumps(world_to_dict(world), ensure_ascii=False))
    loaded = world_from_dict(data)
    assert loaded.islands[1].policy == island.policy
    for key in ("tariffs", "embargoes", "capital_controls", "foreign_bonds", "fx_peg"):
        data["islands"][0]["policy"].pop(key)
    old = world_from_dict(data)
    assert old.islands[1].policy.tariffs == {} and old.islands[1].policy.capital_controls == ""


def test_balance_of_payments_items_add_up(game, base):
    island = base.islands[1]
    s = island.stats
    current = sum(s[f"bop.{k}"] for k in balance.CURRENT_ITEMS)
    assets = sum(s[f"bop.{k}"] for k in balance.ASSET_ITEMS)
    liabilities = sum(s[f"bop.{k}"] for k in balance.LIABILITY_ITEMS)
    assert current == s["bop.current"]
    assert assets - liabilities == s["bop.financial"] == current


def test_shipment_arriving_after_the_port_is_lost_is_unloaded(game, base):
    """港をなくした島に荷が届いても落ちない（戦争で港を失った後など）。"""
    world = copy.deepcopy(base)
    run_checked(game, world, 6)
    transit = [s for s in world_state(world)["shipments"] if s["arrive"] > world.turn]
    assert transit, "運んでいる荷がない"
    island = world.islands[transit[0]["to"]]
    island.facilities = [f for f in island.facilities if not is_port(game.config, f)]
    run_checked(game, world, max(s["arrive"] for s in transit) - world.turn + 1)


def _relief_world(world, game, monkeypatch):
    """FX-92 の試験の形: 借り手は発行した国から 30,000、ほかの加盟国から 10,000（決済通貨）借りて
    いて、前の年の区切りで基準日の借りを残した。その後の 1 年の輸出の稼ぎは毎ターン、決済通貨で
    1,000 に当たる額。"""
    monkeypatch.setitem(game.config.raw["fx"]["swap_relief"], "enabled", True)
    issuer, borrower, other = _bloc_trio(world)
    c = issuer.id
    _clean_swaps(world, *world.islands.values())
    for island in world.islands.values():  # 土台の世界で前に帳消しがあったときの累計（両側）
        for total in (swap.RELIEVED_LENT, swap.RELIEVED_OWED):
            swap.island_state(island).pop(total, None)
    swap._book(world, c, borrower.id, c, 30_000)
    swap._book(world, other.id, borrower.id, c, 10_000)
    swap.island_state(borrower).pop(swap.EARNED, None)
    world.turn = 12 * 29
    swap.relieve(world, game.config)  # 前の年の区切り: 稼ぎの記録がないので基準日を残すだけ
    assert swap.debt_in(borrower, c) == 40_000
    swap.island_state(borrower)[swap.EARNED] = [fxrates.to_own(borrower, c, 1_000)] * 12
    world.turn = 12 * 30
    return issuer, borrower, other, c


def _near(a, b, slack=40):  # 稼ぎを自国通貨に直す丸めの分
    return abs(a - b) <= slack


def test_debt_over_the_line_is_relieved_once_a_year_in_proportion(game, base, monkeypatch):
    """FX-92: 1 年に 1 度、基準日の借りが、その後 1 年の輸出の稼ぎの 1.5 倍を超えた分を、貸し手
    ごとの貸しの割合で帳消しにする。区切りでないターンは何もしない。"""
    world = copy.deepcopy(base)
    issuer, borrower, other, c = _relief_world(world, game, monkeypatch)
    room = swap.quota_room(borrower, game.config)
    world.turn += 1
    swap.relieve(world, game.config)
    assert swap.debt_in(borrower, c) == 40_000  # 区切りでない
    world.turn -= 1
    swap.relieve(world, game.config)
    assert _near(swap.debt_in(borrower, c), 18_000)  # 1.5 × 12,000
    rows = swap.owed(borrower)[str(c)]
    assert _near(rows[str(c)], 13_500) and _near(rows[str(other.id)], 4_500)
    assert _near(swap.island_state(issuer)[swap.RELIEVED_LENT][str(c)][str(borrower.id)], 16_500)
    assert _near(swap.island_state(other)[swap.RELIEVED_LENT][str(c)][str(borrower.id)], 5_500)
    assert swap.island_state(borrower)[swap.RELIEF_LEFT] == 3
    assert swap.RELIEF_LAPSED not in swap.island_state(borrower)
    # 借りが減った分の枠が空く（既定は枠を絞らない。guard_share 0.5 なら枠そのものが半分）
    full = room + fxrates.to_own(borrower, c, 40_000)
    left = fxrates.to_own(borrower, c, swap.debt_in(borrower, c))
    assert _near(swap.quota_room(borrower, game.config), max(0, full - left))
    monkeypatch.setitem(game.config.raw["fx"]["swap_relief"], "guard_share", 0.5)
    assert _near(swap.quota_room(borrower, game.config), max(0, full // 2 - left))
    # 新しい基準日は帳消しの後の借り
    assert swap.island_state(borrower)[swap.RELIEF_BASE]["owed"][str(c)] == rows
    assert swap.reconcile(world) == [] and check(world) == []


def test_relief_waits_out_the_guard_years(game, base, monkeypatch):
    """帳消しを受けた国は 3 年のあいだ次の帳消しを受けない（借りが線を超えたままでも）。"""
    world = copy.deepcopy(base)
    _, borrower, other, c = _relief_world(world, game, monkeypatch)
    swap.relieve(world, game.config)
    after = swap.debt_in(borrower, c)
    for year in (1, 2):
        swap._book(world, other.id, borrower.id, c, 20_000)
        world.turn += 12
        swap.relieve(world, game.config)
        assert swap.debt_in(borrower, c) == after + 20_000 * year
        assert swap.island_state(borrower)[swap.RELIEF_LEFT] == 3 - year
    world.turn += 12
    swap.relieve(world, game.config)
    assert swap.debt_in(borrower, c) < after + 40_000
    assert swap.island_state(borrower)[swap.RELIEF_LEFT] == 3


def test_relief_ignores_borrowing_and_repaying_after_the_base_date(game, base, monkeypatch):
    """帳消しの額は基準日の借りで決まる。基準日の後に借り増しても増えず、返しても減らない（返した後の
    借りと手元の外貨の差は、返さなかったときと同じになる）。"""
    world = copy.deepcopy(base)
    issuer, borrower, other, c = _relief_world(world, game, monkeypatch)
    swap._book(world, other.id, borrower.id, c, 5_000)  # 区切りの前の借り増し
    swap._book(world, c, borrower.id, c, -2_000)  # 区切りの前の返済
    swap.relieve(world, game.config)
    rows = swap.owed(borrower)[str(c)]
    assert _near(rows[str(c)], 30_000 - 2_000 - 16_500)
    assert _near(rows[str(other.id)], 10_000 + 5_000 - 5_500)
    assert swap.reconcile(world) == []


def test_relief_that_was_already_repaid_lapses(game, base, monkeypatch):
    """基準日の後に、帳消しの分より多く返していた貸し手の分は、今の借りまで消し、残りは消せなかった
    額として残す。"""
    world = copy.deepcopy(base)
    issuer, borrower, other, c = _relief_world(world, game, monkeypatch)
    swap._book(world, c, borrower.id, c, -25_000)
    swap.relieve(world, game.config)
    rows = swap.owed(borrower)[str(c)]
    assert str(c) not in rows  # 発行した国の分は 5,000 だけ消して返し終えた
    assert _near(swap.island_state(borrower)[swap.RELIEF_LAPSED][str(c)][str(c)], 11_500)
    assert _near(rows[str(other.id)], 4_500)


def test_relief_leaves_a_lender_left_out_of_trade_alone(game, base, monkeypatch):
    """計算し直しで貿易から外した国（GT-54）が貸した分は、この年は消さない。返し終えていて消せなかった
    額（RELIEF_LAPSED）にも数えず、ほかの貸し手の分は、いつもと同じだけ消す。"""
    world = copy.deepcopy(base)
    issuer, borrower, other, c = _relief_world(world, game, monkeypatch)
    usual = copy.deepcopy(world)
    swap.relieve(usual, game.config)
    swap.relieve(world, game.config, {other.id})
    rows = swap.owed(borrower)[str(c)]
    assert rows == {
        str(c): swap.owed(usual.islands[borrower.id])[str(c)][str(c)],
        str(other.id): 10_000,
    }
    assert swap.RELIEVED_LENT not in swap.island_state(other)
    assert swap.RELIEF_LAPSED not in swap.island_state(borrower)
    assert swap.reconcile(world) == [] and check(world) == []


def test_relief_writes_down_the_state_traders_deposit_claims_in_proportion(game, base, monkeypatch):
    """貸し手が計画経済で、国営の商社が外貨を中央銀行に預けていた（FX-83）なら、帳消しで中央銀行が
    失った分のうち預かりが占める割合（帳消しの前の、その通貨の持ち高と貸しの合計に対する割合）
    だけ、商社の請求も減らす。主体ごとの請求の割合で分ける。"""
    world = copy.deepcopy(base)
    _, borrower, other, c = _relief_world(world, game, monkeypatch)
    claims = {"a": {str(c): 6_000}, "b": {str(c): 2_000}}
    export_plan.state_of(other)[export_plan.DEPOSIT] = copy.deepcopy(claims)
    assets = fxmoney.holding(other, ledger.CB, c) + 10_000
    swap.relieve(world, game.config)
    cut = swap.island_state(other)[swap.RELIEVED_LENT][str(c)][str(borrower.id)]
    lost = cut * min(8_000, assets) // assets
    assert lost > 0
    left = export_plan.state_of(other)[export_plan.DEPOSIT]
    assert left["a"][str(c)] + left["b"][str(c)] == 8_000 - lost
    assert abs(left["a"][str(c)] - (6_000 - lost * 3 // 4)) <= 1
    assert swap.island_state(other)[swap.CLAIMS_CUT][str(c)] == lost
    assert swap.reconcile(world) == [] and check(world) == []


def test_writing_down_deposit_claims_splits_and_clears_them(base):
    """請求の減らし: 預かりが資産の全部なら損の分だけ、半分なら損の半分だけ減らし、請求より多くは
    減らさない。0 になった主体と請求の記録は消す。"""
    world = copy.deepcopy(base)
    one = world.islands[world.island_ids()[0]]
    export_plan.state_of(one)[export_plan.DEPOSIT] = {"a": {"7": 300}, "b": {"7": 100, "8": 50}}
    assert export_plan.write_down_deposits(one, 7, 200, 800) == 100  # 預かり 400 ÷ 資産 800
    rows = export_plan.state_of(one)[export_plan.DEPOSIT]
    assert rows == {"a": {"7": 225}, "b": {"7": 75, "8": 50}}
    assert export_plan.write_down_deposits(one, 7, 1_000, 300) == 300  # 預かりが資産の全部
    assert export_plan.state_of(one)[export_plan.DEPOSIT] == {"b": {"8": 50}}
    assert export_plan.write_down_deposits(one, 8, 50, 50) == 50
    assert export_plan.DEPOSIT not in export_plan.state_of(one)
    assert export_plan.write_down_deposits(one, 8, 50, 50) == 0


def test_relief_needs_a_base_date_a_full_year_of_earnings_and_the_switch(game, base, monkeypatch):
    """基準日の記録と 1 年分の稼ぎの記録がそろわない借り手と、切り替えが切のときは帳消しにしない。
    切でも基準日は毎年残す。"""
    world = copy.deepcopy(base)
    _, borrower, _, c = _relief_world(world, game, monkeypatch)
    state = swap.island_state(borrower)
    state[swap.EARNED] = state[swap.EARNED][:11]
    swap.relieve(world, game.config)
    assert swap.debt_in(borrower, c) == 40_000
    state[swap.EARNED] = [fxrates.to_own(borrower, c, 1_000)] * 12
    state.pop(swap.RELIEF_BASE)
    monkeypatch.setitem(game.config.raw["fx"]["swap_relief"], "enabled", False)
    swap.relieve(world, game.config)
    assert swap.debt_in(borrower, c) == 40_000
    assert state[swap.RELIEF_BASE]["owed"][str(c)][str(c)] == 30_000
    monkeypatch.setitem(game.config.raw["fx"]["swap_relief"], "enabled", True)
    world.turn += 1
    swap.relieve(world, game.config)
    assert swap.debt_in(borrower, c) == 40_000  # 区切りでない


def test_export_earnings_are_kept_for_a_year(game, base):
    """貿易の段の終わりに、輸出の稼ぎ（自国通貨、すべての圏への輸出の合計）を直近 1 年分残す（切り
    替えが切でも）。"""
    world = copy.deepcopy(base)
    _, borrower, _ = _bloc_trio(world)
    swap.island_state(borrower).pop(swap.EARNED, None)
    for n in range(14):
        swap.keep_earned(borrower, 10_000 + n)
    rows = swap.island_state(borrower)[swap.EARNED]
    assert len(rows) == 12 and rows[-1] == 10_013


def test_dealer_sells_up_to_private_demand_when_switched_on(game, base):
    """FX-93: 民間の買いが市場の厚みを超えたら、中央銀行は超えた分も、持っている外貨と融通で借り
    られる分まで、いちばん近い段で売る。切なら厚みの分だけ。"""
    world = copy.deepcopy(base)
    island = next(
        world.islands[i] for i in world.island_ids() if len(fxrates.rates(world.islands[i])) > 0
    )
    other = int(min(fxrates.rates(island), key=int))
    reference, width = 10_000, 200
    have = fxmoney.holding(island, ledger.CB, other)

    def sold(meets, borrow_room):
        book = fxrates.Book(depth=1_000, borrow_room=borrow_room, meets_demand=meets)
        book.buys.append((Order(5_000, reference + 100), "fac:1", Payer("fac:1")))
        fxrates.dealer_orders(island, other, book, reference, width)
        sells = [o for o, who, _ in book.sells if who == ledger.CB]
        return sum(o.quantity for o in sells), min((o.limit for o in sells), default=None)

    assert sold(False, 10_000)[0] == min(1_000, have + 10_000)
    total, nearest = sold(True, 10_000)
    assert total == min(5_000, have + 10_000) and nearest == reference + width // fxrates.TIERS
    assert sold(True, 0)[0] == min(5_000, have)  # 持っている外貨と借りられる分まで


def test_bloc_price_with_no_seller_does_not_climb_when_switched_on():
    """FX-94: 圏の市場で売りが 1 つもなく買いだけの財は、切なら指値の方へ値幅の上端まで上がる。
    trade.bloc_no_seller_hold なら上げず、加盟国の値段の平均へ値幅の分まで寄せる（誰も売らない
    輸送船の値段が毎ターン値幅の上端まで上がり、兆の桁になった直し）。"""
    from types import SimpleNamespace

    from hakoniwa_core.modules.trade import bloc_price

    reference, width = 1_000_000, to_basis(0.10)
    low, high = reference * (BASIS - width) // BASIS, reference * (BASIS + width) // BASIS
    only_buyers = SimpleNamespace(demand=5, supply=0, low=low, high=high, price=reference)
    buys = [Order(5, high * 2)]
    assert bloc_price(only_buyers, buys, [], reference, None, lambda: 10_000, False) == high
    assert bloc_price(only_buyers, buys, [], reference, None, lambda: 10_000, True) == low
    assert bloc_price(only_buyers, buys, [], reference, None, lambda: reference, True) == reference
    nobody = SimpleNamespace(demand=0, supply=0, low=low, high=high, price=reference)
    assert bloc_price(nobody, [], [], reference, None, lambda: 10_000, False) == low
    assert bloc_price(only_buyers, buys, [], reference, 777, lambda: 1, True) == 777
