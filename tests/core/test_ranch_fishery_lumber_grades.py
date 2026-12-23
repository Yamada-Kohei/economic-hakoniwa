"""牧場・漁港・林業場の段階（W-208。FM-86。切り替え firms.ranch_fishery_lumber_grades、既定は入）。

農場の段階（W-190。FM-50〜FM-52、tests/core/test_farm_grades.py）と同じ形で、facilities.yaml の
grades の requires_setting で読み込むときに入れる。切なら定義に入らず、入なら手作業の作り方の上に
段階の作り方が足される。機械の傷みと燃料のない分は手作業に戻る（FM-51）。標準の計画は段階ごとの
when（人手が足りないとき・食料が足りないとき）で上げる。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan, stock
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.loader import _Loader
from hakoniwa_core.economy import equipment
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.state import Facility, OrderState
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.turn import Engine

SWITCH = "ranch_fishery_lumber_grades"
KINDS = ("ranch", "fishing_port", "lumber_camp")


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["firms"][SWITCH] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def game():
    return _game(True)


@pytest.fixture
def world(game):
    world = generate_world(3, 3, game.config, game.defs)
    game.engine.run_turn(world)
    return world


def order(game, world, island, kind, payload):
    island.orders = [OrderState(id=1, seq=1, kind=kind, payload=payload)]
    game.engine.run_turn(world)
    return island.orders[0]


def _state(world, kind):
    for island in world.islands.values():
        for f in island.facilities:
            if f.kind == kind and f.built and f.owner == "state" and fac.on_map(f):
                return island, f
    raise AssertionError(f"国営の{kind}がない")


def _finish(game, world, island, target, turns=40):
    for _ in range(turns):
        if not any(fac.expansion_of(f) == target.id for f in island.facilities):
            return
        game.engine.run_turn(world)


def _set_grade(game, f, grade):
    """施設 f をその段階の新品の機械で動かす（段階 0 は手作業）。"""
    if grade:
        f.ext[fac.GRADE] = grade
    else:
        f.ext.pop(fac.GRADE, None)
    f.recipe = fac.regrade(game.defs, f.kind, f.recipe, grade)
    f.economy.pop(fac.MACHINES, None)


# --- 切り替えと定義 ---------------------------------------------------------------------------


def test_it_is_on_by_default():
    base = load_game()
    assert base.config.get(f"firms.{SWITCH}") is True
    assert base.config.get("firms.grade_checks") is True  # 採算の確かめ（FM-92）と一緒に入
    assert [len(fac.grade_steps(base.defs, kind)) for kind in KINDS] == [2, 1, 2]


def test_when_it_is_off_the_farm_keeps_its_grades():
    base = _game(False)
    for kind in KINDS:
        assert not fac.grade_steps(base.defs, kind)
        assert set(base.defs.facilities[kind]["recipes"]) == {"default"}
        assert "grades" not in base.defs.facilities[kind]
    steps = fac.grade_steps(base.defs, "farm")
    assert [(s["name"], s["when"]) for s in steps] == [
        ("mechanized", "scarce"),
        ("modern", "hungry"),
    ]


def test_a_gated_grade_drops_the_grades_above_it():
    """段階 n の作り方は段階 n-1 から作るので、切の段階より上は残さない。全部外れたら grades も
    ない。"""
    config = load_config(default_config_path())
    config.raw["firms"][SWITCH] = False
    loader = _Loader(config)
    gate = f"firms.{SWITCH}"
    tables = {
        "facilities": {
            "a": {"grades": [{"name": "one"}, {"name": "two", "requires_setting": gate}]},
            "b": {"grades": [{"name": "one", "requires_setting": gate}, {"name": "two"}]},
            "c": {"grades": [{"name": "one"}]},
        }
    }
    loader._drop_gated_grades(tables)
    facilities = tables["facilities"]
    assert facilities["a"]["grades"] == [{"name": "one"}]
    assert "grades" not in facilities["b"]
    assert facilities["c"]["grades"] == [{"name": "one"}]


def test_the_grades_follow_the_real_ratios(game):
    defs = game.defs
    prices = initial_prices(defs, game.config)

    def value(amounts):
        return sum(prices[g] * q for g, q in amounts.items())

    ranch = defs.facilities["ranch"]["recipes"]
    manual, mech, modern = ranch["default"], ranch["default_mechanized"], ranch["default_modern"]
    assert mech["labor"] == pytest.approx(0.4)
    assert mech["outputs"] == manual["outputs"]
    # 燃料は売上の約 3%（アメリカ中西部の豚の燃料・潤滑油・電気は 2020 年に売上の 3.4%）
    assert 0.02 < value({"fuel": mech["inputs"]["fuel"]}) / value(mech["outputs"]) < 0.05
    # 近代化は産出 1.5 倍で、肉 1 あたりの穀物が約 3 割減る（ブロイラー 3.0 → 1.95、肥育豚 −44%）
    assert modern["outputs"]["meat"] == pytest.approx(manual["outputs"]["meat"] * 1.5, abs=1)
    per_meat = modern["inputs"]["grain"] / modern["outputs"]["meat"]
    assert 0.65 < per_meat / (manual["inputs"]["grain"] / manual["outputs"]["meat"]) < 0.75

    port = defs.facilities["fishing_port"]["recipes"]
    boat = port["default_mechanized"]
    assert boat["labor"] == pytest.approx(0.4)
    assert boat["outputs"]["fish"] == pytest.approx(port["default"]["outputs"]["fish"] * 1.2)
    # 燃料代は水揚げの約 15%（EU の漁船は燃料の高かった 2022 年に 22%）
    assert 0.1 < value(boat["inputs"]) / value(boat["outputs"]) < 0.22
    assert len(fac.grade_steps(defs, "fishing_port")) == 1  # 魚の資源量がないので 1 段だけ

    camp = defs.facilities["lumber_camp"]["recipes"]
    saw, harvester = camp["default_mechanized"], camp["default_modern"]
    assert saw["outputs"] == harvester["outputs"] == camp["default"]["outputs"]  # 森の蓄積がない
    assert harvester["inputs"]["fuel"] == 2 * saw["inputs"]["fuel"]
    # 手作業から見て 1 人あたり約 8 倍（Södra: 1970 年代の 1 人 1 日約 10m³ → 機械 1 台 200〜300m³）
    assert 1 / harvester["labor"] == pytest.approx(8.3, abs=0.1)
    assert [s["when"] for s in fac.grade_steps(defs, "lumber_camp")] == ["scarce", "scarce"]
    assert [s["when"] for s in fac.grade_steps(defs, "ranch")] == ["scarce", "hungry"]
    for kind in KINDS:
        assert [r.get("grade", 0) for _, r in sorted(defs.facilities[kind]["recipes"].items())]


# --- 工事と機械（FM-50・FM-51 と同じ）---------------------------------------------------------


def test_build_on_a_state_lumber_camp_raises_its_grade(game, world, monkeypatch):
    island, camp = _state(world, "lumber_camp")
    defs = game.defs
    before = fac.workers_of(defs, camp)
    payload = {"facility": "lumber_camp", "x": camp.x, "y": camp.y}
    done = order(game, world, island, "build", payload)
    assert done.status == "done", done.reason
    site = next(f for f in island.facilities if fac.expansion_of(f) == camp.id)
    assert site.ext[fac.GRADE_TO] == 1
    assert fac.grade_of(camp) == 0 and camp.built  # 工事の間も手作業で動く
    _finish(game, world, island, camp)
    assert fac.grade_of(camp) == 1 and camp.recipe == "default_mechanized"
    assert fac.size_of(camp) == 1
    # 働き手は約 4 割（済んだ後に機械が少し傷んだ分だけ手作業に戻る）
    assert before * 0.4 - 1 <= fac.workers_of(defs, camp) < before * 0.45
    kit = equipment.kit_of(defs, camp)
    assert kit["machinery"] > 0 and kit["steel"] > 0
    assert any(e.kind == "grade_done" and e.args["facility"] == "lumber_camp" for e in island.log)
    # 近代化は機械化と同じ資材（機械・鋼鉄）を足す。工事で払った分は今の設備に足される（ネオンの
    # 見直し #9830。足さないと、残りが全部の 4 分の 1 と見えて、国が同じ物をもう一度買い直していた。
    # 買い直しで隠れないよう、ここからは直さない世界で見る）
    monkeypatch.setattr(equipment, "wants", lambda *a, **k: {})
    order(game, world, island, "build", payload)
    _finish(game, world, island, camp)
    assert fac.grade_of(camp) == 2 and camp.recipe == "default_modern"
    new = equipment.kit_of(defs, camp)
    assert new["machinery"] > kit["machinery"] and new["steel"] > kit["steel"]
    have = equipment.holdings(defs, camp)
    assert all(have[g] > new[g] * 0.95 for g in ("machinery", "steel"))
    assert fac.machine_ratio(camp) > fac.FULL * 0.95
    assert before * 0.12 - 1 <= fac.workers_of(defs, camp) < before * 0.17
    top = order(game, world, island, "build", payload)
    assert top.status == "failed" and top.reason.startswith("reason_grade_top")


def test_a_grade_adds_its_materials_to_the_worn_equipment(game, world):
    """段階の工事が済むと、足した資材の分だけ今の設備が増える。前の段階の傷みはそのまま残り、
    書いていない資材は新品とみる（holdings と同じ）。"""
    _, camp = _state(world, "lumber_camp")
    defs = game.defs
    _set_grade(game, camp, 1)
    had = dict(equipment.kit_of(defs, camp))
    camp.economy[equipment.EQUIPMENT] = {"wood": had["wood"], "machinery": had["machinery"] // 2}
    _set_grade(game, camp, 2)
    step = fac.grade_steps(defs, "lumber_camp")[1]["materials"]
    equipment.grow(defs, camp, had)
    have = camp.economy[equipment.EQUIPMENT]
    assert have["machinery"] == had["machinery"] // 2 + step["machinery"]
    assert have["steel"] == had["steel"] + step["steel"]
    assert have["wood"] == had["wood"]
    assert fac.machine_ratio(camp) == have["machinery"] * fac.FULL // (
        had["machinery"] + step["machinery"]
    )


def test_worn_boats_and_missing_fuel_bring_the_port_back_to_hand_work(game, world):
    """機械の傷んだ分と燃料のない分は手作業の作り方で動き、漁港は止まらない（FM-51 と同じ）。"""
    island, port = _state(world, "fishing_port")
    defs = game.defs
    _set_grade(game, port, 1)
    port.economy["target"] = fac.FULL
    stock.add(port.stock, fac.FUEL, 10**6, 0, defs.goods)
    fac.refresh_fuel(defs, port)
    full = fac.recipe_of(defs, port)
    assert full["inputs"][fac.FUEL] > 0 and full["labor"] == pytest.approx(0.4)
    port.economy[fac.MACHINES] = 500  # 船の半分が傷んだ
    half = fac.recipe_of(defs, port)
    assert half["labor"] == pytest.approx(0.7)
    assert half["outputs"]["fish"] == pytest.approx(26_400, abs=1)  # 24 と 28.8 の半々
    port.economy.pop(fac.MACHINES)
    port.stock.pop(fac.FUEL, None)
    fac.refresh_fuel(defs, port)
    assert port.economy[fac.FUEL_SHARE] == 0
    manual = fac.recipe_of(defs, port)
    assert fac.FUEL not in manual["inputs"]
    assert manual["outputs"] == defs.facilities["fishing_port"]["recipes"]["default"]["outputs"]
    assert fac.input_ratio(defs, port, game.config.get("power.good"))[0] == fac.FULL
    # 燃料を買う量は全部の機械の分のまま（買えれば機械に戻る）
    assert fac.recipe_of(defs, port, fuelled=False)["inputs"][fac.FUEL] == full["inputs"][fac.FUEL]


# --- 標準の計画（FM-52 と同じ合図。段階ごとの when）------------------------------------------


def _stock_up(game, island):
    """どの段階の資材も燃料も国の倉庫にある島にする。"""
    for kind in ("farm", *KINDS):
        for step in fac.grade_steps(game.defs, kind):
            for good, qty in step["materials"].items():
                stock.add(island.warehouse, good, qty, 0, game.defs.goods)
    stock.add(island.warehouse, fac.FUEL, 10**6, 0, game.defs.goods)


def _hands(island, short: bool):
    island.stats.update(labor=1000, unemployment=0.0 if short else 0.2)
    for f in island.facilities:  # 国の施設が雇いきれない人数
        if f.built:
            f.workers = 0


def test_autoplan_raises_the_lumber_harvester_when_hands_are_short(game, world, monkeypatch):
    island, camp = _state(world, "lumber_camp")
    _stock_up(game, island)
    for f in island.facilities:  # 農場と漁港はいちばん上の段階にして、林業場だけを見る
        if f.kind in ("farm", "fishing_port") and f.owner == "state":
            _set_grade(game, f, len(fac.grade_steps(game.defs, f.kind)))
    _set_grade(game, camp, 1)
    island.stats["food.ratio"] = 1.0
    _hands(island, short=False)
    assert autoplan._grade_order(island, game.defs, game.config) is None
    _hands(island, short=True)
    found = autoplan._grade_order(island, game.defs, game.config)
    assert found == ("build", {"facility": "lumber_camp", "x": camp.x, "y": camp.y})
    # 近代化は燃料を 2 倍使うので、燃料が作られず倉庫にもない島では上げない
    stock.take(island.warehouse, fac.FUEL, stock.total(island.warehouse, fac.FUEL))
    monkeypatch.setattr(autoplan, "_made", lambda *a: set())
    assert autoplan._grade_order(island, game.defs, game.config) is None


def test_autoplan_raises_the_ranch_to_modern_only_when_food_is_short(game, world, monkeypatch):
    island, camp = _state(world, "lumber_camp")
    _stock_up(game, island)
    for f in island.facilities:
        if f.kind in ("farm", "fishing_port", "lumber_camp") and f.owner == "state":
            _set_grade(game, f, len(fac.grade_steps(game.defs, f.kind)))
    spot = next(
        t
        for t in island.tiles
        if t.terrain == "plain" and island.facility_at(t.x, t.y) is None and not t.population
    )
    ranch = Facility(
        id=island.next_facility_id(),
        kind="ranch",
        x=spot.x,
        y=spot.y,
        owner="state",
        recipe="default",
        built=True,
    )
    island.facilities.append(ranch)
    _set_grade(game, ranch, 1)
    monkeypatch.setattr(autoplan, "_site_for", lambda *a, **k: None)  # 新しい農場の平地はない
    _hands(island, short=True)
    island.stats["food.ratio"] = 1.0  # 人手が足りなくても、近代化は食料が足りないときだけ
    assert autoplan._grade_order(island, game.defs, game.config) is None
    _hands(island, short=False)
    island.stats["food.ratio"] = 0.8
    found = autoplan._grade_order(island, game.defs, game.config)
    assert found == ("build", {"facility": "ranch", "x": ranch.x, "y": ranch.y})


# --- 民営（FM-52 と同じ採算）と統計 ------------------------------------------------------------


def test_private_port_mechanizes_only_when_wages_are_high(game):
    """賃金が高ければ、浮く賃金が燃料と船の傷みに見合って上げ、安ければ上げない（FM-52 と同じ
    採算）。"""
    from dataclasses import replace

    from hakoniwa_core.modules.firms import EntryExit, average_prices
    from tests.core.test_finance import context

    world = generate_world(3, 3, game.config, game.defs)
    for _ in range(40):
        game.engine.run_turn(world)
    island = world.islands[1]
    assert island.regime["economy"] == "market"
    found = next(f for f in island.facilities if f.kind == "fishing_port" and f.owner == "private")
    # 40 ターンのうちに自分で上げていることもあるので、手作業の写しで見る
    port = replace(
        found,
        recipe="default",
        ext={k: v for k, v in found.ext.items() if k not in (fac.GRADE, fac.GRADE_BUILD)},
        economy={k: v for k, v in found.economy.items() if k not in (fac.MACHINES, fac.FUEL_SHARE)},
    )
    ctx = context(game, world)
    prices = average_prices(island, game.config.get("firms.price_turns"))
    step = fac.grade_steps(game.defs, "fishing_port")[0]
    upper = fac.regrade(game.defs, "fishing_port", port.recipe, 1)
    assert upper == "default_mechanized"
    port.economy["wage"] = 1006
    dear = EntryExit()._grade_return(island, ctx, port, upper, step, prices, 0)[0]
    port.economy["wage"] = 100
    cheap = EntryExit()._grade_return(island, ctx, port, upper, step, prices, 0)[0]
    assert dear > EntryExit._threshold(island, ctx) > cheap


def test_grade_stats_are_kept_for_each_kind(game, world):
    island, camp = _state(world, "lumber_camp")
    _set_grade(game, camp, 2)
    game.engine.run_turn(world)
    stats = island.stats
    assert stats["lumber_camp.grade"] == pytest.approx(2.0)
    farms = [
        fac.grade_of(f) for f in island.facilities if f.kind == "farm" and f.built and fac.on_map(f)
    ]
    assert stats["farm.grade"] == pytest.approx(sum(farms) / len(farms))  # 農場だけの平均
    assert stats["fishing_port.grade"] == pytest.approx(0.0)
