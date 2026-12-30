"""FM-85「小さく建てる」（W-288。切り替え firms.small_entry、2026-12-22 から既定で入）: 島に
作る所のない物を、島の買いたい量・足りない量に合う大きさの工場で建て、売り逃した分だけ全力の
1 つ分まで大きくする。"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import GENERAL, OWNERS, equipment, household
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import firms
from hakoniwa_core.modules.construction import Construction, _merge_expansion
from hakoniwa_core.modules.firms import (
    GROUP_FOR,
    EntryExit,
    group_inner,
    group_size,
    maker_part,
    rank_entries,
    small_allowed,
    small_growth,
    small_part,
    small_unit,
)
from hakoniwa_core.state import OWNER_PRIVATE, Facility
from tests.core.test_balance_round7 import base as base
from tests.core.test_balance_round7 import game as game
from tests.core.test_balance_round7 import market_island
from tests.core.test_finance import context

MILL = "textile_mill"


@pytest.fixture
def sample(game, base):
    world = copy.deepcopy(base)
    return market_island(world), context(game, world)


def mill_recipe(game):
    return game.defs.facilities[MILL]["recipes"]["default"]


def small_mill(part, built=True, fid=900):
    f = Facility(id=fid, kind=MILL, x=2, y=2, owner=OWNER_PRIVATE, built=built)
    f.ext[fac.PART] = part
    return f


def test_switch_is_on_by_default_and_the_unit_is_an_eighth(game):
    assert game.config.get("firms.small_entry")["enabled"] is True
    assert small_unit(game.config) == 125


def test_full_facilities_scale_as_before(game):
    """PART のない施設は、前と同じ規模倍の計算のまま。"""
    f = Facility(id=1, kind=MILL, x=0, y=0)
    f.ext[fac.SIZE] = 3
    assert fac.part_of(f) == fac.FULL
    assert fac.units(f) == 3
    assert fac.scaled(f, 7) == 21
    assert fac.scaled(f, 1.5) == pytest.approx(4.5)
    assert fac.by_part(7, fac.FULL) == 7
    defs = game.defs
    assert fac.construction_labor(defs, f) == defs.facilities[MILL]["construction"]["labor"] * 3
    assert equipment.kit_of(defs, f) == {
        g: q * 3 for g, q in defs.facilities[MILL]["construction"]["materials"].items()
    }


def test_small_facility_scales_to_its_share(game):
    """小さく建てた施設は、作り方・人数・工事の人手・資材・設備がその大きさの分。原料は切り上げ、
    産出は切り捨て（小さくしても、ただで物が増えない）。"""
    defs = game.defs
    f = small_mill(125)
    assert fac.units(f) == pytest.approx(0.125)
    assert fac.scaled(f, 100) == 13  # 人数・人手は切り上げ
    assert fac.scaled(f, 2.0) == pytest.approx(0.25)
    recipe = mill_recipe(game)
    small = fac.recipe_of(defs, f)
    for g, q in recipe["inputs"].items():
        assert small["inputs"][g] == -(-q * 125 // fac.FULL)
    for g, q in recipe["outputs"].items():
        assert small["outputs"][g] == q * 125 // fac.FULL
    assert fac.parted(recipe, 125) is fac.parted(recipe, 125)  # 作り直さない
    assert fac.workers_of(defs, f) == -(-fac.workers_needed(defs, MILL) * 125 // fac.FULL)
    labor = defs.facilities[MILL]["construction"]["labor"]
    assert fac.construction_labor(defs, f) == -(-labor * 125 // fac.FULL)
    materials = defs.facilities[MILL]["construction"]["materials"]
    assert fac.materials_of(defs, f) == {g: round(q * 0.125) for g, q in materials.items()}
    assert equipment.kit_of(defs, f) == {g: round(q * 0.125) for g, q in materials.items()}


def test_small_site_is_built_in_the_full_time_with_its_small_crew(game, sample):
    """小さな工事は、その大きさの人手（と資材）で全力の工事と同じ速さで進む（人手を 1/8 にして、
    進みを全力の人手で割ると 8 倍遅くなり、お金が尽きて工事をやめていた。試しで見つけた）。"""
    island, ctx = sample
    defs = game.defs
    site = small_mill(125, built=False, fid=island.next_facility_id())
    site.workers = fac.construction_labor(defs, site)
    site.stock = {g: [[ctx.turn, q]] for g, q in fac.step_materials(defs, site).items() if q > 0}
    island.facilities = [site]
    Construction().run_island(island, ctx)
    assert site.progress == fac.FULL
    assert not site.built


def test_small_part_sizes_to_island_demand(game):
    defs = game.defs
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    demand = {"clothing": [q // 5] * turns}  # 全力の 2 割
    assert small_part(defs, MILL, recipe, {}, demand, {}, 125) == 250
    # 足りない量のほうが大きければ、そちらで
    shortages = {"clothing": [q * 2 // 5] * turns}
    assert small_part(defs, MILL, recipe, shortages, demand, {}, 125) == 500
    # 島に作る所がある・合図がない・全力の 1 つ分に届くなら、小さく建てない
    assert small_part(defs, MILL, recipe, {}, demand, {"clothing": 1}, 125) is None
    assert small_part(defs, MILL, recipe, {}, {}, {}, 125) is None
    assert small_part(defs, MILL, recipe, {}, {"clothing": [q] * turns}, {}, 125) is None
    # 町の中の店と、島に建てられる数の決まった施設（鉱山）は小さく建てない
    shop = defs.facilities["shop"]["recipes"]["default"]
    assert small_part(defs, "shop", shop, {}, {"retail": [1] * turns}, {}, 125) is None
    mine = defs.facilities["mine"]["recipes"]["coal"]
    assert small_part(defs, "mine", mine, {}, {"coal": [1] * turns}, {}, 125) is None


def test_small_fill_catches_what_the_full_signal_misses(game):
    """全力の 1 つ分の半分に届かない品切れは全力の工場の合図にならない（W-288 の衣料 0 の島）。
    小さく建てる大きさの作り方で見れば、売れる見込みの割合がつく。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    turns = config.get("firms.price_turns")
    settings = config.get("firms")
    shortages = {"clothing": [q // 5] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert full == 0
    small = EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1)
    fill, portion = small
    assert portion == 250
    assert fill == pytest.approx((q // 5) / (q * 250 // fac.FULL))
    # 全力の工場が半分以上売れるなら、全力のまま（小さな工場で全力の参入を置き換えない）
    shortages = {"clothing": [q * 3 // 4] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert full == pytest.approx(0.75)
    assert small_part(game.defs, MILL, recipe, shortages, {}, {}, 125) == 750
    assert EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1) == (
        full,
        fac.FULL,
    )
    shortages = {"clothing": [q] * turns}
    full = EntryExit._fill(recipe, shortages, {}, {}, {}, 1, settings)
    assert EntryExit._small_fill(defs, config, MILL, recipe, full, shortages, {}, {}, {}, 1) == (
        full,
        fac.FULL,
    )


def test_small_entry_is_kept_where_it_sells_under_half(game):
    """小さく建てても半分売れない大きさ（売れる見込みの割合が firms.entry_gap に届かない）でも、
    小さく建てる（W-288 の 4 版の初めの形はそこでやめたが、3 版の 90 ターンの記録で、90 ターンの内に
    閉じる割合は半分売れる見込みの工場と同じ 3 割ほどだった。やめると、衣料の無い島で値段が上がって
    買いたい量が減ったとたんに参入が止まり、衣料の値段が上がり続けた。12-20 の試し）。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    small_q = fac.parted(recipe, 125)["outputs"]["clothing"]
    turns = config.get("firms.price_turns")
    settings = config.get("firms")
    prices = {"clothing": 10**9}
    demand = {"clothing": [q // 40] * turns}  # 島の買いたい量は最小の大きさの 2 割
    full = EntryExit._fill(recipe, {}, demand, {}, prices, 1, settings)
    fill, portion = EntryExit._small_fill(
        defs, config, MILL, recipe, full, {}, demand, {}, prices, 1
    )
    assert portion == 125
    assert fill == pytest.approx((q // 40) / small_q)
    assert full < fill < settings["entry_gap"]


def test_small_entry_on_goods_on_sale_is_sized_to_what_is_short(game):
    """島の市場で直近 firms.price_turns ターンに売りに出ていた品（海外の商人の輸入なども）は、
    足りない量（買いたい量 − 売りに出た量）だけで見る（W-288 の 5 版）。大きさは足りない量に合わせ、
    売れる見込みは品切れの合図だけで出す（値段の合図は輸入を引かない買いたい量で見るので使わない）。
    輸入で足りている品には小さく建てず（3 版の 90 ターンの記録で、輸入の出回る機械の工場の
    3 分の 1・建材の工場の 7 割が倒れた）、輸入の少ない品には足りない分の大きさで建てる（4 版は
    輸入が少しでもあれば止め、衣料の線に届かなかった）。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    q = recipe["outputs"]["clothing"]
    small_q = fac.parted(recipe, 250)["outputs"]["clothing"]
    turns = config.get("firms.price_turns")
    settings = config.get("firms")
    prices = {"clothing": 10**9}
    demand = {"clothing": [q // 5] * turns}  # 島の買いたい量は全力の 2 割
    short = {"clothing": [q * 3 // 20] * turns}  # 輸入が 4 分の 1 を売る: 足りないのは全力の 15%
    covered = {"clothing": [q // 25] * turns}  # 輸入が 8 割を売る: 足りないのは全力の 4%
    full = EntryExit._fill(recipe, short, demand, {}, prices, 1, settings)
    assert full == pytest.approx(0.2)  # 値段の合図（買いたい量 ÷ 全力）。品切れの合図は届かない
    args = (defs, config, MILL, recipe, full)
    # 売りに出ていなければ、買いたい量に合う大きさ（全力の 2 割 → 250）で値段の合図も見る（3 版）
    assert EntryExit._small_fill(*args, short, demand, {}, prices, 1) == (
        pytest.approx((q // 5) / small_q),
        250,
    )
    # 売りに出ていれば、足りない量に合う大きさ（全力の 15% → 250）で、品切れの合図だけ
    fill, portion = EntryExit._small_fill(*args, short, demand, {}, prices, 1, {"clothing"})
    assert portion == 250
    assert fill == pytest.approx((q * 3 // 20) / small_q)
    # 輸入で 8 割足りていれば、足りない量（全力の 4%）は最小の大きさ（125）の産出の半分に届かず全力
    on_sale = {"clothing"}
    assert EntryExit._small_fill(*args, covered, demand, {}, prices, 1, on_sale) == (full, fac.FULL)
    # 産出物でない品の売りは見ない
    assert EntryExit._small_fill(*args, short, demand, {}, prices, 1, {"grain"})[1] == 250


def test_small_entry_on_sale_where_one_month_without_imports_crosses_a_step(game):
    """コデックスの見直し（#9616）の 2 例。全力の産出を 1,000 と見て、毎月の買いたい量 200
    （値段の合図あり）、島に作る所なし、輸入が売りに出ている品。足りない量が 120 の 6 か月なら、
    大きさは 125、品切れの敷居 62.5 を 6 か月とも越えて 0.96。輸入 80 が 1 か月だけ途切れて
    足りない量が 200 になると、平均 133.3 が刻みをまたいで大きさが 250 になり、敷居が 125 に
    上がって越えるのが 1 か月だけになる。小さな大きさの合図が消え、全力の工場の値段の合図
    （0.2）に戻る（逆転。5 版の境目）。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    per = recipe["outputs"]["clothing"] // 1000  # 全力の産出の 1000 分の 1
    settings = config.get("firms")
    prices = {"clothing": 10**9}
    demand = {"clothing": [200 * per] * 6}
    args = (defs, config, MILL, recipe)
    steady = {"clothing": [120 * per] * 6}
    full = EntryExit._fill(recipe, steady, demand, {}, prices, 1, settings)
    assert full == pytest.approx(0.2)
    assert EntryExit._small_fill(*args, full, steady, demand, {}, prices, 1, {"clothing"}) == (
        pytest.approx(0.96),
        125,
    )
    lapse = {"clothing": [120 * per] * 5 + [200 * per]}
    full = EntryExit._fill(recipe, lapse, demand, {}, prices, 1, settings)
    assert full == pytest.approx(0.2)
    assert EntryExit._small_fill(*args, full, lapse, demand, {}, prices, 1, {"clothing"}) == (
        full,
        fac.FULL,
    )


def test_small_entry_in_the_six_months_after_merchants_leave(game):
    """海外の商人が毎月 80 を売っていた品（全力の産出を 1,000 と見て、買いたい量 200、足りない
    量 120）から商人が去った後の 6 か月（コデックスの見直し #9616）。去った月から足りない量は
    200。1・2 か月目は平均が刻みをまたいで大きさが 250 になり、品切れの合図に要る 3 か月が
    そろわないので、全力の工場の値段の合図（0.2）に戻る（逆転）。3 か月目からは 250 の大きさで
    品切れの合図が出る。6 か月目には直近 firms.price_turns ターンの売りがみな 0 になり、売りに
    出ていない品として買いたい量でも見る。"""
    defs, config = game.defs, game.config
    recipe = mill_recipe(game)
    per = recipe["outputs"]["clothing"] // 1000
    turns = config.get("firms.price_turns")
    assert turns == 6
    settings = config.get("firms")
    prices = {"clothing": 10**9}
    demand = {"clothing": [200 * per] * turns}
    got = []
    for gone in range(turns + 1):  # 商人が去ってからの月数
        shortages = {"clothing": [120 * per] * (turns - gone) + [200 * per] * gone}
        supply = {"clothing": [80 * per] * (turns - gone) + [0] * gone}
        on_sale = {g for g, h in supply.items() if any(h)}  # _try_enter・entry_price と同じ
        full = EntryExit._fill(recipe, shortages, demand, {}, prices, 1, settings)
        assert full == pytest.approx(0.2)
        fill, portion = EntryExit._small_fill(
            defs, config, MILL, recipe, full, shortages, demand, {}, prices, 1, on_sale
        )
        got.append((round(fill, 4), portion))
    assert got == [
        (0.96, 125),  # 商人が売っている間
        (0.2, fac.FULL),  # 1 か月目: 平均 133.3 → 250、敷居 125 を越えるのは 1 か月
        (0.2, fac.FULL),  # 2 か月目: 平均 146.7 → 250、2 か月
        (0.64, 250),  # 3 か月目: 平均 160 → 250、3 か月で合図
        (0.6933, 250),
        (0.7467, 250),
        (0.8, 250),  # 6 か月目: 売りがみな 0。買いたい量 200 → 250、値段の合図も 0.8
    ]


def entry_setup(monkeypatch, game, sample):
    """衣料を作る所も売る者もなく、全力の 2 割の衣料が足りない市場経済の島。資金・場所の審査は
    通す。小さく建てる切り替えは切から始める。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", False)
    island, ctx = sample
    island.facilities = [f for f in island.facilities if f.kind != MILL]
    q = mill_recipe(game)["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    island.economy.finance["shortages"] = {"clothing": [q // 5] * turns}
    island.economy.finance["demand"] = {"clothing": [q // 5] * turns}
    island.economy.finance.setdefault("supply", {})["clothing"] = [0] * turns
    monkeypatch.setattr(firms, "average_prices", lambda *a: {})
    monkeypatch.setattr(EntryExit, "_threshold", lambda *a: 0)
    monkeypatch.setattr(EntryExit, "_site", lambda *a: ((3, 3), 0))
    # 場所は、もう送電網につながっているとみる（引き込みの線 FM-84 は _line を使う試験で見る）
    monkeypatch.setattr(firms, "grid_hookup", lambda *a: None)
    monkeypatch.setattr(EntryExit, "_supplied", lambda *a: set(game.defs.goods))
    monkeypatch.setattr(EntryExit, "_inputs_capped", lambda *a: None)
    monkeypatch.setitem(ctx.formulas, "entry_return", lambda *a: 10 if a[2] == MILL else 0)
    built = []

    def build(self, island, ctx, kind, recipe, pos, *args, **kwargs):
        f = Facility(id=island.next_facility_id(), kind=kind, recipe=recipe, x=-30, y=-30)
        island.facilities.append(f)
        built.append((kind, kwargs.get("portion", fac.FULL)))
        return None

    monkeypatch.setattr(EntryExit, "_build", build)
    return island, ctx, built


def test_entry_builds_a_small_mill_only_when_switched_on(monkeypatch, game, sample):
    island, ctx, built = entry_setup(monkeypatch, game, sample)
    assert not EntryExit()._try_enter(island, ctx, [])
    assert built == []
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    assert EntryExit()._try_enter(island, ctx, [])
    assert [b for b in built if b[0] == MILL] == [(MILL, 250)]


def test_small_entry_does_not_wait_for_the_room_of_a_closed_maker(monkeypatch, game, sample):
    """今ある施設の使い残しの力を見る参入（FM-91）も入のとき: 閉じた工場の使い残しが記録に残って
    いても、今、島に作る所がなければ小さく建てる。全力の工場の見込みは使い残しの分だけ下がる。"""
    island, ctx, built = entry_setup(monkeypatch, game, sample)
    q = mill_recipe(game)["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    island.economy.finance[firms.SPARE] = {"clothing": [{"": q}] * turns}
    monkeypatch.setitem(game.config.raw["firms"], "entry_spare", True)
    assert not EntryExit()._try_enter(island, ctx, [])
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    assert EntryExit()._try_enter(island, ctx, [])
    assert [b for b in built if b[0] == MILL] == [(MILL, 250)]
    # 全力の半分を超えて足りない島: 記録がなければ全力で建ち、使い残しの記録があれば小さく建つ
    for record, size in (({}, fac.FULL), ({"clothing": [{"": q}] * turns}, 750)):
        island.facilities = [f for f in island.facilities if f.kind != MILL]
        island.economy.finance["shortages"] = {"clothing": [q * 3 // 4] * turns}
        island.economy.finance[firms.SPARE] = record
        built.clear()
        assert EntryExit()._try_enter(island, ctx, [])
        assert [b for b in built if b[0] == MILL] == [(MILL, size)]


def test_entry_price_is_solved_at_the_small_size(monkeypatch, game, sample):
    """参入が見合う値段（entry_price）も、参入（_try_enter）と同じく小さく建てる大きさ（と売れる
    見込みの割合）で解く。衣料を島で売る者がいても、足りない量が小さな大きさの産出の半分以上なら
    小さな大きさで、輸入で足りていれば切と同じ全力の値段（5 版）。見込みは衣料の値段に比例（10 億で
    10）、全力の売れる見込みの割合 0.2、小さく（250）0.8、要る利益率 1。"""
    island, ctx, _ = entry_setup(monkeypatch, game, sample)
    monkeypatch.setattr(firms, "average_prices", lambda *a: {"clothing": 10**9})
    monkeypatch.setitem(
        ctx.formulas,
        "entry_return",
        lambda *a: a[4]["clothing"] / 10**8 if (a[2], a[3]) == (MILL, "default") else 0.0,
    )
    monkeypatch.setattr(EntryExit, "_threshold", lambda *a: 1)
    switch = game.config.raw["firms"]["small_entry"]
    assert firms.entry_price(island, ctx, "clothing") == pytest.approx(5 * 10**8)  # 切: 全力
    monkeypatch.setitem(switch, "enabled", True)
    assert firms.entry_price(island, ctx, "clothing") == pytest.approx(1.25 * 10**8)
    island.economy.finance["supply"]["clothing"][-1] = 1  # 輸入が少し売りに出た
    assert firms.entry_price(island, ctx, "clothing") == pytest.approx(1.25 * 10**8)
    q = mill_recipe(game)["outputs"]["clothing"]
    turns = game.config.get("firms.price_turns")
    island.economy.finance["shortages"] = {"clothing": [q // 25] * turns}  # 輸入が 8 割を売る
    assert firms.entry_price(island, ctx, "clothing") == pytest.approx(5 * 10**8)


def _line(monkeypatch, line_cost):
    """衣料の工場の場所は、いつも引き込みの送電線（FM-84）が要るとみる（線の費用 line_cost）。"""
    hookup = {"tiles": [[4, 3]], "materials": {"wood": 3000}, "labor": 120}
    monkeypatch.setattr(
        firms, "grid_hookup", lambda island, ctx, kind, *a: dict(hookup) if kind == MILL else None
    )
    monkeypatch.setattr(firms, "hookup_cost", lambda *a: line_cost)
    return hookup


def test_small_entry_pays_the_whole_hookup_line(monkeypatch, game, sample):
    """引き込みの送電線（FM-84）と合わせると、小さく建てる工場も線は全部の長さ: 建設費に線の費用を
    大きさで割らずに足し、場所の見込みの利益率はそれを全力の 1 つ分に直した額で見る。工事にも
    線をそのまま渡す。"""
    island, ctx, _ = entry_setup(monkeypatch, game, sample)
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    seen, calls = [], []

    def entry_return(*a):
        if a[2] != MILL:
            return 0
        if len(a) == 8:  # 場所で見る見込み（下見と本決め。建設費は全力の 1 つ分に直した額）
            seen.append(a[6])
        return 10

    def build(self, island, ctx, kind, recipe, pos, capital, *args, **kwargs):
        f = Facility(id=island.next_facility_id(), kind=kind, recipe=recipe, x=-30, y=-30)
        island.facilities.append(f)
        calls.append((kind, capital, kwargs.get("portion"), kwargs.get("hookup")))
        return None

    monkeypatch.setitem(ctx.formulas, "entry_return", entry_return)
    monkeypatch.setattr(EntryExit, "_build", build)
    before = {f.id for f in island.facilities}
    assert EntryExit()._try_enter(island, ctx, [])
    ((kind, plain, portion, hookup),) = calls
    assert (kind, portion, hookup) == (MILL, 250, None)
    assert seen and seen == [pytest.approx(plain * fac.FULL / 250)] * len(seen)
    island.facilities = [f for f in island.facilities if f.id in before]
    calls.clear()
    seen.clear()
    line = _line(monkeypatch, 1_000_000)
    assert EntryExit()._try_enter(island, ctx, [])
    ((kind, capital, portion, hookup),) = calls
    assert (kind, portion, hookup) == (MILL, 250, line)
    assert capital == plain + 1_000_000  # 線は大きさで割らない
    assert seen and seen == [pytest.approx((plain + 1_000_000) * fac.FULL / 250)] * len(seen)


def test_entry_price_counts_the_line_at_the_full_unit(monkeypatch, game, sample):
    """参入が見合う値段（entry_price）は全力の 1 つ分に直した建設費で解くので、小さく建てる
    大きさ（250）では線の費用を × 1000 / 250 にして足す（_try_enter と同じ見方）。全力なら
    そのまま。"""
    island, ctx, _ = entry_setup(monkeypatch, game, sample)
    monkeypatch.setattr(firms, "average_prices", lambda *a: {"clothing": 10**9})
    seen = []

    def entry_return(*a):
        if (a[2], a[3]) != (MILL, "default"):
            return 0.0
        seen.append(a[6])
        return a[4]["clothing"] / 10**8

    monkeypatch.setitem(ctx.formulas, "entry_return", entry_return)
    monkeypatch.setattr(EntryExit, "_threshold", lambda *a: 1)
    switch = game.config.raw["firms"]["small_entry"]
    for on, factor in ((False, 1), (True, 4)):
        monkeypatch.setitem(switch, "enabled", on)
        with monkeypatch.context() as m:
            m.setattr(firms, "grid_hookup", lambda *a: None)
            seen.clear()
            assert firms.entry_price(island, ctx, "clothing") is not None
            plain = set(seen)
        _line(monkeypatch, 1_000_000)
        seen.clear()
        assert firms.entry_price(island, ctx, "clothing") is not None
        assert len(plain) == 1 and set(seen) == {plain.pop() + factor * 1_000_000}


def test_small_build_carries_the_whole_hookup_line(game, sample):
    """小さく建てる工場（FM-85）の工事も、引き込みの送電線（FM-84）の資材と人手は全部の長さ:
    施設の資材と人手だけがその大きさの分で、線の分は割らずに足す。"""
    island, ctx = sample
    defs = game.defs
    prices = initial_prices(defs, game.config)
    hookup = {"tiles": [[4, 3], [5, 3]], "materials": {"wood": 2000, "steel": 1000}, "labor": 100}
    owners, general = household(OWNERS), household(GENERAL)
    ledger.pay(island, general, owners, ledger.money(island, general) // 2, "layer_transfer")
    pos = next(
        (t.x, t.y)
        for t in sorted(island.tiles, key=lambda t: (t.y, t.x))
        if fac.is_land(defs, t.terrain) and island.facility_at(t.x, t.y) is None
    )
    before = {f.id for f in island.facilities}
    capital = 10**6
    failure = EntryExit()._build(
        island,
        ctx,
        MILL,
        "default",
        pos,
        capital,
        prices,
        0,
        earnings=capital,
        portion=500,
        hookup=hookup,
    )
    assert failure is None, failure
    f = next(f for f in island.facilities if f.id not in before)
    assert f.ext[fac.PART] == 500
    turns = -(-fac.total_progress(defs, f) // fac.FULL)
    assert f.ext[fac.HOOKUP]["labor"] == -(-100 // turns)
    assert f.ext[fac.HOOKUP]["materials"] == hookup["materials"]
    plain = copy.deepcopy(f)
    del plain.ext[fac.HOOKUP]
    with_line, without = fac.materials_of(defs, f), fac.materials_of(defs, plain)
    for good in set(with_line) | set(without):
        assert with_line.get(good, 0) - without.get(good, 0) == hookup["materials"].get(good, 0)
    with_line, without = (fac.construction_labor(defs, x) for x in (f, plain))
    assert with_line - without == -(-100 // turns)


def test_group_makers_are_sized_to_the_small_user(game, sample):
    """小さく建てる使う工場の原料の工場（FM-72 の組）は、使う量に合う大きさ。1 つ分に届けば全力。"""
    island, ctx = sample
    defs = game.defs
    assert maker_part(defs, "auto_parts_plant", 0.5, 250, 125) == 125
    assert maker_part(defs, "auto_parts_plant", 3.0, 500, 125) == fac.FULL
    assert maker_part(defs, "mine", 0.1, 250, 125) == fac.FULL  # 小さく建てられない
    auto = defs.facilities["automobile_plant"]["recipes"]["default"]
    mrecipe = defs.facilities["auto_parts_plant"]["recipes"]["default"]
    makers = {"auto_parts": ("auto_parts_plant", "default")}
    prices = firms.average_prices(island, game.config.get("firms.price_turns"))
    need = group_size(defs, auto, "auto_parts", mrecipe)
    _, full, _ = group_inner(island, ctx, "automobile_plant", "default", makers, prices)
    one = full / -(-need // 1)  # 原料の工場 1 つの建設費
    _, small, _ = group_inner(island, ctx, "automobile_plant", "default", makers, prices, 250)
    mpart = maker_part(defs, "auto_parts_plant", need, 250, 125)
    pieces = 1 if mpart < fac.FULL else -(-need * 250 // fac.FULL)
    assert small == pytest.approx(one * pieces * mpart / 250)


def test_group_score_goes_only_to_the_maker_built_at_its_size():
    """組（FM-72）の見込みは、その組で見た大きさで建てる原料の工場の候補にだけ付く（W-288 の Codex
    の見直し ①）。同じ原料の工場を、小さく建てる使う工場の組 A（原料の工場は 125）と全力の組 B
    （1000）が使うとき、A の見込みが 1000 の候補にも付くと、並べたとき建設費の大きい 1000 の候補が
    残り、125 で見た組の採算と融資の審査で全力の工場を建てた。"""
    maker = ("auto_parts_plant", "default")
    group_a = (0.20, "automobile_plant", "default", {"auto_parts": maker}, 0.5, 250)
    group_b = (0.12, "machinery_plant", "default", {"auto_parts": maker}, 0.6, fac.FULL)
    groups = {(*maker, 125): group_a, (*maker, fac.FULL): group_b}
    small = (0.05, *maker, 100, 0.4, 0, 0, 125)  # 単体の見込みはどちらも 0.10 未満
    full = (0.08, *maker, 800, 0.3, 0, 0, fac.FULL)
    ranked = rank_entries([full, small], groups)
    assert ranked == [(0.20, *maker, 100, 0.5, 0, 0, 125)]
    assert groups[(maker[0], maker[1], ranked[0][7])] is group_a
    # 単体の見込みのほうが高い候補は、その見込みと売れる見込みの割合のまま
    alone = (0.15, *maker, 800, 0.3, 0, 0, fac.FULL)
    assert rank_entries([alone], groups) == [alone]
    # 組のない大きさの候補には付かない
    other = (0.05, *maker, 400, 0.4, 0, 0, 500)
    assert rank_entries([other], groups) == [other]


PARTS, AUTO = "auto_parts_plant", "automobile_plant"


def basis_setup(monkeypatch, game, sample, maker_return):
    """自動車部品を作る所がなく、自動車が足りない市場経済の島（試験のため、手に入る財・売れる見込みの
    割合・見込み・場所を差し替える）。Codex の見直し #9432 の例: 小さく建てる自動車工場（125、売れる
    見込みの割合 0.6）の部品は全力の部品工場の 0.5 つ分で、部品工場は 125。部品工場の単体の売れる
    見込みの割合は 0.6 × 0.5 = 0.3。組の見込みは 0.20（組の点 0.20 × 0.6 = 0.12）、要る利益率は
    0.10。部品工場の単体の見込みは maker_return。"""
    island, ctx = sample
    island.facilities = [f for f in island.facilities if f.kind not in (AUTO, PARTS)]
    every = set(game.defs.goods) - {"auto_parts", "automobile"}
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda _i, _c: set(every)))
    monkeypatch.setattr(EntryExit, "_pipeline", staticmethod(lambda _i, _c: set()))
    monkeypatch.setattr(EntryExit, "_coming", staticmethod(lambda _i, _c: set()))
    monkeypatch.setattr(
        EntryExit, "_makers", staticmethod(lambda *a: {"auto_parts": (PARTS, "default")})
    )

    def fill(recipe, *a):
        return 0.6 if "automobile" in recipe["outputs"] else 0.0

    def small(defs, config, kind, recipe, full, *a):
        return (full, 125) if kind == AUTO else (full, fac.FULL)

    monkeypatch.setattr(EntryExit, "_fill", staticmethod(fill))
    monkeypatch.setattr(EntryExit, "_small_fill", staticmethod(small))
    monkeypatch.setattr(EntryExit, "_threshold", staticmethod(lambda _i, _c: 0.10))
    monkeypatch.setattr(EntryExit, "_site", lambda *a: ((3, 3), 0))
    # 場所は、もう送電網につながっているとみる（引き込みの線 FM-84 はほかの試験で見る）
    monkeypatch.setattr(firms, "grid_hookup", lambda *a: None)
    monkeypatch.setattr(firms, "needs_site_work", lambda *a: False)
    monkeypatch.setattr(firms, "group_size", lambda *a: 0.5)
    monkeypatch.setattr(firms, "group_return", lambda *a, **k: 0.20)
    monkeypatch.setitem(
        ctx.formulas, "entry_return", lambda *a: maker_return if a[2] == PARTS else 0.0
    )
    earnings = []

    def group_earnings(*a):
        earnings.append(a[2])
        return 4321

    monkeypatch.setattr(firms, "group_earnings", group_earnings)
    built = []

    def build(self, island, ctx, kind, recipe, pos, *args, **kwargs):
        f = Facility(id=island.next_facility_id(), kind=kind, recipe=recipe, x=-30, y=-30)
        island.facilities.append(f)
        built.append((kind, kwargs.get("portion"), kwargs.get("earnings")))
        return None

    monkeypatch.setattr(EntryExit, "_build", build)
    return island, ctx, built, earnings


def test_maker_better_on_its_own_is_built_on_its_own(monkeypatch, game, sample):
    """入のとき、組のある原料の工場は、場所で単体と組の採算をそれぞれの売れる見込みの割合で出し、
    良いほうを採って、組の稼ぎの見込み（group_earnings）と組の印（GROUP_FOR）もその根拠で決める
    （W-288 の Codex の見直し #9432 の ①）。前は、単体の点 0.50 × 0.3 = 0.15 が組の点 0.12 より
    高い候補を、場所の審査で組の見込みと単体の売れる見込みの割合（0.20 × 0.3 = 0.06）で見て
    断っていた。単体で建て、組の印は付けない。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.50)
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, False), blocks
    assert built == [(PARTS, 125, None)]
    assert earnings == []
    assert GROUP_FOR not in island.facilities[-1].ext


def test_maker_better_in_its_group_is_built_for_the_group(monkeypatch, game, sample):
    """組の点（0.20 × 0.6 = 0.12）のほうが単体（0.30 × 0.3 = 0.09）より高い候補は、組の見込みで
    場所を見て、組の稼ぎの見込みで融資を審査し、組の印を付ける。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.30)
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, False), blocks
    assert built == [(PARTS, 125, 4321)]
    assert earnings == [AUTO]
    assert island.facilities[-1].ext[GROUP_FOR]["kind"] == AUTO


@pytest.mark.parametrize(("at_site", "share"), [(False, 0.3), (True, 0.6)])
def test_maker_ranked_on_its_own_but_losing_at_its_site_is_built_for_the_group(
    monkeypatch, game, sample, at_site, share
):
    """並べたときは単体の見込み（島の普通の運賃で 0.50）が高くても、選んだ場所で単体が赤字（-1.0）
    なら、場所で組の採算（0.20 × 0.6 = 0.12）を採って組で建てる（並べたときの根拠のまま運ぶと、
    組なら合う原料の工場を断る。12 島 90 ターンの短い回しで全力の綿の農場が 11 回）。下見も場所で
    見る（firms.entry_at_site、FM-93）なら、並べる時から組で並ぶ。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"], "entry_at_site", at_site)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.50)
    monkeypatch.setitem(
        ctx.formulas,
        "entry_return",
        lambda *a: (0.50 if len(a) == 7 else -1.0) if a[2] == PARTS else 0.0,
    )
    ranked = ranked_shares(monkeypatch)
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, False), blocks
    assert ranked == [share]
    assert built == [(PARTS, 125, 4321)]
    assert earnings == [AUTO]
    assert island.facilities[-1].ext[GROUP_FOR]["kind"] == AUTO


def ranked_shares(monkeypatch):
    """参入の候補を並べるたびに、部品工場の売れる見込みの割合（単体 0.3、組 0.6）を足す表。"""
    shares = []
    original = firms.rank_entries

    def rank(candidates, found):
        out = original(candidates, found)
        shares.extend(c[4] for c in out if c[1] == PARTS)
        return out

    monkeypatch.setattr(firms, "rank_entries", rank)
    return shares


@pytest.mark.parametrize(("at_site", "share"), [(False, 0.6), (True, 0.3)])
def test_maker_ranked_by_its_group_but_better_alone_at_its_site_is_built_alone(
    monkeypatch, game, sample, at_site, share
):
    """並べたときは組の点（0.20 × 0.6 = 0.12）が単体（0.30 × 0.3 = 0.09）より高くて組の見込みで
    順位が上がった候補でも、選んだ場所で単体の点（0.50 × 0.3 = 0.15）が組より高ければ、単体で
    建て、組の稼ぎの見込みも組の印も使わない（Codex の 3 回目の見直し #9454 の足してほしい試験の
    1）。下見も場所で見る（firms.entry_at_site、FM-93）なら、並べる時から単体で並ぶ。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"], "entry_at_site", at_site)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.30)
    monkeypatch.setitem(
        ctx.formulas,
        "entry_return",
        lambda *a: (0.30 if len(a) == 7 else 0.50) if a[2] == PARTS else 0.0,
    )
    ranked = ranked_shares(monkeypatch)
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, False), blocks
    assert ranked == [share]  # 下見が場所を見なければ、組の見込みで並んでいた
    assert built == [(PARTS, 125, None)]
    assert earnings == []
    assert GROUP_FOR not in island.facilities[-1].ext


@pytest.mark.parametrize(("at_site", "share"), [(False, 0.6), (True, 0.3)])
def test_maker_tied_at_its_site_is_built_alone(monkeypatch, game, sample, at_site, share):
    """場所で単体の点と組の点が同じ（単体 0.50 × 0.3 = 組 0.25 × 0.6 = 0.15）なら単体で建てる（組の
    使う工場が建つかに頼らない形を先に採る。Codex の 3 回目の見直し #9454 の足してほしい試験の 2）。
    下見が場所を見なければ、並べたときは単体 0.30 × 0.3 = 0.09 で、組の見込みで並んでいた。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", True)
    monkeypatch.setitem(game.config.raw["firms"], "entry_at_site", at_site)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.30)
    monkeypatch.setattr(firms, "group_return", lambda *a, **k: 0.25)
    monkeypatch.setitem(
        ctx.formulas,
        "entry_return",
        lambda *a: (0.30 if len(a) == 7 else 0.50) if a[2] == PARTS else 0.0,
    )
    assert 0.50 * 0.3 == 0.25 * 0.6  # 浮動小数点でも同じ点
    ranked = ranked_shares(monkeypatch)
    blocks = []
    assert EntryExit()._try_enter(island, ctx, blocks, False), blocks
    assert ranked == [share]
    assert built == [(PARTS, 125, None)]
    assert earnings == []
    assert GROUP_FOR not in island.facilities[-1].ext


def test_switched_off_group_makers_keep_the_fm72_site_check(monkeypatch, game, sample):
    """切のときは main の FM-72 のまま: 組のある原料の工場は、並べた根拠によらず組の見込みで場所を
    見る（Codex の見直し #9432「切のときの FM-72 は従来どおりで構いません」）。全力の自動車工場の
    部品工場の単体の点 0.50 × 0.3 = 0.15 は組の点 0.12 より高いが、場所の審査は 0.20 × 0.3。"""
    monkeypatch.setitem(game.config.raw["firms"]["small_entry"], "enabled", False)
    island, ctx, built, earnings = basis_setup(monkeypatch, game, sample, 0.50)
    blocks = []
    assert not EntryExit()._try_enter(island, ctx, blocks, False)
    assert built == []
    assert [b[2] for b in blocks if b[1] == PARTS] == ["unprofitable_site"]


def test_small_wages_pay_the_people_hired(game):
    """小さく建てた施設の賃金の人数は、雇う人数（全体と技術者をそれぞれ切り上げ、一般はその差。
    workers_of − engineers_of）と同じ（W-288 の Codex の見直し ②。一般 90 人・技術者 10 人の
    8 分の 1 は 13 人で、職種ごとに切り上げて足すと 14 人分払った）。"""
    defs, config = game.defs, game.config
    kinds = [
        k
        for k in sorted(defs.facilities)
        if small_allowed(defs, k) and fac.engineers_needed(defs, k) > 0
    ]
    assert kinds
    for kind in kinds:
        rname = sorted(defs.facilities[kind]["recipes"])[0]
        for part in range(125, fac.FULL, 125):
            f = Facility(id=1, kind=kind, x=0, y=0, recipe=rname, built=True)
            f.ext[fac.PART] = part
            f.economy["engineer_wage"] = 3
            crew = fac.engineers_of(defs, f)
            paid = fac.labor_cost(defs, config, kind, 1, f)
            assert paid == fac.workers_of(defs, f) - crew + 3 * crew, (kind, part)


def test_small_growth_pays_and_adds_the_difference_of_new_kits(game):
    """小さく建てた施設の建て増しは、工事の資材も、済んだとき設備に足す量も「建て増した後と前の
    新品の設備の差」（W-288 の Codex の見直し ③。工事ごとに丸めると、払った資材の合計と新品の
    設備が丸めの分だけ食い違った）。新品のまま建て増せば、設備はその大きさの新品と同じ。"""
    defs = game.defs
    kinds = [
        k
        for k in sorted(defs.facilities)
        if small_allowed(defs, k) and any(q > 0 for q in equipment.kit(defs, k).values())
    ]
    assert kinds

    def facility(kind, part, built=True):
        rname = sorted(defs.facilities[kind]["recipes"])[0]
        f = Facility(id=1, kind=kind, x=0, y=0, recipe=rname, built=built)
        if part != fac.FULL:
            f.ext[fac.PART] = part
        return f

    for kind in kinds:
        goods = equipment.kit(defs, kind)
        for before in range(125, fac.FULL, 125):
            for grown in range(125, fac.FULL - before + 1, 125):
                first = facility(kind, before, built=False)
                site = facility(kind, grown, built=False)
                site.ext[fac.PART_FROM] = before
                paid = dict(fac.materials_of(defs, first))
                for g, q in fac.materials_of(defs, site).items():
                    paid[g] = paid.get(g, 0) + q
                new = equipment.kit_of(defs, facility(kind, before + grown))
                assert {g: paid.get(g, 0) for g in goods} == dict(new), (kind, before, grown)
                target = facility(kind, before)
                had = dict(equipment.kit_of(defs, target))
                target.economy[equipment.EQUIPMENT] = dict(had)
                target.ext.pop(fac.PART)
                if before + grown != fac.FULL:
                    target.ext[fac.PART] = before + grown
                equipment.grow(defs, target, had)
                assert target.economy[equipment.EQUIPMENT] == dict(new), (kind, before, grown)


def test_growth_site_of_a_small_facility_keeps_the_size_it_grows_from(game, sample):
    """小さく建てた施設を建て増す民営の工事（_build）は、建て増す前の大きさ（PART_FROM）を持ち、
    資材は建て増した後と前の新品の設備の差（W-288 の Codex の見直し ③）。"""
    island, ctx = sample
    defs, config = game.defs, game.config
    # 出資できる持ち主のいる、小さく建てられる民営の施設を小さく建てた施設にする（この試験が見るのは
    # 工事の大きさと資材）
    mine = [
        f
        for f in island.facilities
        if f.owner == OWNER_PRIVATE
        and f.built
        and fac.on_map(f)
        and fac.size_of(f) == 1
        and small_allowed(defs, f.kind)
        and any(q > 0 for q in equipment.kit(defs, f.kind).values())
    ]
    target = max(mine, key=lambda f: (ledger.money(island, firms.owner_entity(f)), -f.id))
    target.ext[fac.PART] = 250
    prices = initial_prices(defs, config)
    wage = island.economy.average_wage
    capital = round(firms.construction_cost(defs, target.kind, prices, wage) * 125 / fac.FULL)
    before = {f.id for f in island.facilities}
    failure = EntryExit()._build(
        island,
        ctx,
        target.kind,
        target.recipe,
        (target.x, target.y),
        capital,
        prices,
        0,
        earnings=capital,
        portion=125,
    )
    assert failure is None, failure
    site = next(f for f in island.facilities if f.id not in before)
    assert site.ext[fac.EXPANDS] == target.id
    assert (site.ext[fac.PART], site.ext[fac.PART_FROM]) == (125, 250)
    kit = equipment.kit(defs, target.kind)
    after = fac.part_amounts(kit, 375)
    had = fac.part_amounts(kit, 250)
    assert fac.materials_of(defs, site) == {g: after[g] - had[g] for g in kit}


def test_small_growth_follows_missed_sales():
    """売り逃した量（その施設の全力に対する 1000 分の 1）を全力の 1 つ分に直し、刻みに切り上げた
    大きさだけ建て増す（全力の 1 つ分まで）。"""
    assert small_growth(small_mill(250), [800, 800], 125) == (250, pytest.approx(0.8))
    assert small_growth(small_mill(875), [1000] * 3, 125) == (125, pytest.approx(1.0))
    assert small_growth(small_mill(500), [100] * 3, 125) == (125, pytest.approx(0.4))


def merge(island, ctx, before, grown):
    target = small_mill(before, fid=island.next_facility_id())
    target.economy["target"] = 800
    island.facilities = [target]
    site = Facility(
        id=island.next_facility_id(), kind=MILL, x=-2, y=-2, owner=OWNER_PRIVATE, built=False
    )
    site.ext[fac.EXPANDS] = target.id
    site.ext[fac.SITE] = [2, 2]
    site.ext[fac.PART] = grown
    island.facilities.append(site)
    island.log.clear()
    _merge_expansion(island, site, ctx)
    assert island.facilities == [target]
    return target


def test_growth_site_left_alone_becomes_a_facility_of_its_own_size(game, sample):
    """建て増す元の施設が工事の間に消えたら、建て増しの工事はその大きさの新しい施設になる（part_from
    を外す）。設備はその大きさの新品（kit_of）で、払った資材（後と前の新品の差）との違いは丸めの分
    だけ: 資材ごとに 1000 分の 1 が 1 つまで（W-288 の Codex の見直し #9432 の ③ の例外。倍 1 の定義
    で 952 通りのうち 21 通り、百貨店の鋼と森の伐採の機械。倍 20 では 0）。"""
    island, ctx = sample
    defs = game.defs
    site = Facility(
        id=island.next_facility_id(), kind=MILL, x=-2, y=-2, owner=OWNER_PRIVATE, built=False
    )
    site.ext[fac.EXPANDS] = 10**6  # もうない施設
    site.ext[fac.SITE] = [2, 2]
    site.ext[fac.PART] = 250
    site.ext[fac.PART_FROM] = 375
    paid = dict(fac.materials_of(defs, site))
    island.facilities = [site]
    _merge_expansion(island, site, ctx)
    assert island.facilities == [site] and site.built and (site.x, site.y) == (2, 2)
    assert fac.PART_FROM not in site.ext and site.ext[fac.PART] == 250
    assert equipment.holdings(defs, site) == dict(equipment.kit_of(defs, site)) == paid
    worst = 0
    for kind in sorted(defs.facilities):
        if not small_allowed(defs, kind):
            continue
        for before in range(125, fac.FULL, 125):
            for grown in range(125, fac.FULL - before + 1, 125):
                f = Facility(
                    id=1, kind=kind, x=0, y=0, recipe=sorted(defs.facilities[kind]["recipes"])[0]
                )
                f.ext[fac.PART] = grown
                f.ext[fac.PART_FROM] = before
                spent = fac.materials_of(defs, f)
                f.ext.pop(fac.PART_FROM)
                for good, q in equipment.kit_of(defs, f).items():
                    worst = max(worst, abs(spent.get(good, 0) - q))
    assert worst <= 1


def test_growth_site_adds_its_share_and_becomes_full_at_one_unit(game, sample):
    island, ctx = sample
    target = merge(island, ctx, 250, 125)
    assert target.ext[fac.PART] == 375 and fac.SIZE not in target.ext
    assert target.economy["target"] == 800 * 250 // 375  # 作る量を一度に跳ねさせない
    grown = [e for e in island.log if e.kind == "facility_grown"]
    assert [e.args["share"] for e in grown] == [37.5]  # 画面（UI-125）と同じ数
    target = merge(island, ctx, 875, 125)
    assert fac.PART not in target.ext and fac.size_of(target) == 1
    assert [e.args["share"] for e in island.log if e.kind == "facility_grown"] == [100]


def test_small_facility_is_not_expanded_by_orders(game, sample):
    """小さく建てた施設は、命令の建て増し（全力の 1 つ分ずつ）をしない。売れ行きで大きくなる。"""
    island, _ = sample
    f = small_mill(500)
    assert fac.expansion_problem(game.defs, island, f) == (
        "reason_small_expand",
        {"facility": MILL},
    )
