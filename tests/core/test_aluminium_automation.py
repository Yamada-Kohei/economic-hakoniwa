"""造船所と自動車部品工場のアルミ版の自動化（MI-70。公開世界の掲示板 t/25 #154、切り替え
automation.aluminium_versions、既定は入。2026-12-21 に切から入にした）。

切のときは定義に入らない。入のときは、アルミ版（aluminium）と同じ投入と産出に、鋼鉄版の自動化
（automated）と同じ電子機器を足し、一般の労働者を同じ割合に減らした作り方 aluminium_automated が
入る。民営は作り方の見直しで選び、電子機器が切れるとアルミ版に戻る。
"""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.autoplan import _producers
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.defs.kinds import (
    AUTOMATED,
    AUTOMATES,
    ELECTRONICS,
    _check_facility,
    _normalize_facility,
    is_variant,
)
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.firms import ABROAD, EntryExit
from hakoniwa_core.modules.production import Production
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE
from hakoniwa_core.turn import Engine
from hakoniwa_core.turn.context import StageContext
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import add, home, make_island, with_economy
from tests.core.test_rules import game as base_game  # noqa: F401  （試験の部品を使い回す）

KINDS = ("shipyard", "auto_parts_plant")
NAME = "aluminium_automated"
PARTS_INPUTS = ("steel", "aluminium", "chemicals", "clothing", "machinery", "electronics")


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["automation"]["aluminium_versions"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def versions():
    return _game(True)


@pytest.fixture(scope="module")
def plain():
    """切にした定義（入にする前の定義）。"""
    return _game(False)


def test_it_is_on_by_default(base_game, plain):  # noqa: F811
    assert base_game.config.get("automation.aluminium_versions") is True
    for kind in KINDS:
        assert NAME in base_game.defs.facilities[kind]["recipes"]
        assert NAME not in plain.defs.facilities[kind]["recipes"]


def test_turning_it_on_adds_only_the_new_recipe(plain, versions):
    """入にしても、ほかの作り方（鋼鉄版の自動化も）と並びは切と同じ。足すのは 2 つの施設だけ。"""
    for kind, spec in versions.defs.facilities.items():
        off = plain.defs.facilities[kind]["recipes"]
        on = spec["recipes"]
        assert [n for n in on if n != NAME] == list(off), kind
        assert all(on[n] == off[n] for n in off), kind
        assert (NAME in on) == (kind in KINDS), kind


def test_the_recipe_is_the_aluminium_version_automated_like_the_steel_one(versions):
    """投入と産出はアルミ版。足す電子機器と一般の労働者の割合は鋼鉄版の自動化と同じ（自動化で減る
    のは溶接・組み立ての人手で、鋼鉄かアルミかによらない。アルミ版と鋼鉄版の人手も今は同じ）。"""
    defs = versions.defs
    for kind in KINDS:
        recipes = defs.facilities[kind]["recipes"]
        steel, alu, auto, both = (recipes[n] for n in ("default", "aluminium", AUTOMATED, NAME))
        extra = auto["inputs"][ELECTRONICS] - steel["inputs"].get(ELECTRONICS, 0)
        assert extra > 0
        assert both["inputs"] == {
            **alu["inputs"],
            ELECTRONICS: alu["inputs"].get(ELECTRONICS, 0) + extra,
        }
        assert both["outputs"] == alu["outputs"]
        assert both["labor"] == auto["labor"] < 1
        assert both[AUTOMATES] == "aluminium"
        assert auto[AUTOMATES] == "default"
        assert fac.workers_needed(defs, kind, NAME) == fac.workers_needed(defs, kind, AUTOMATED)
        assert is_variant(NAME, both)


def test_aluminium_and_automation_stay_separate_choices(versions):
    """始めの値段で、アルミ版にして減る原料の代金は、自動化してもしなくても同じ。アルミ版を選ぶか、
    自動化するかは今までと同じ決まりのまま、2 つを一緒に選べるようになるだけ。"""
    defs = versions.defs
    prices = initial_prices(defs, versions.config)

    def cost(kind: str, name: str) -> int:
        inputs = defs.facilities[kind]["recipes"][name]["inputs"]
        return sum(prices[g] * q for g, q in inputs.items())

    for kind in KINDS:
        saved_manual = cost(kind, "default") - cost(kind, "aluminium")
        saved_automated = cost(kind, AUTOMATED) - cost(kind, NAME)
        assert saved_manual == saved_automated, kind


def test_initial_prices_and_the_standard_plan_do_not_use_it(plain, versions, monkeypatch):
    """初めの値段は切と同じ。標準の計画は（島で作れても）この作り方を建てる候補にしない。"""
    assert initial_prices(versions.defs, versions.config) == initial_prices(
        plain.defs, plain.config
    )
    monkeypatch.setattr(autoplan, "_feasible", lambda *_args: True)  # どの作り方も作れる島と見る
    island = make_island(versions)
    for good, kind in (("transport_ship", "shipyard"), ("auto_parts", "auto_parts_plant")):
        candidates = set(_producers(versions.defs, versions.config, island, good))
        assert {(kind, "default"), (kind, "aluminium")} <= candidates
        assert (kind, NAME) not in candidates


def _stage_ctx(game: Game, turn: int) -> StageContext:
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=turn,
        seed=0,
        stage="test",
        before=None,
    )


def test_it_falls_back_to_the_aluminium_version_without_electronics(versions):
    """電子機器が手元にないまま grace_turns ターンたつと、自動化する前のアルミ版に戻る（鋼鉄版の
    default には戻らない）。電子機器があれば戻らない。"""
    island = make_island(versions)
    home(versions, island, 5, 6, 6000)
    with_economy(versions, island)
    yard = add(island, "shipyard", 9, 9, recipe="aluminium")
    grace = versions.config.get("automation.grace_turns")
    fac.switch_recipe(versions.defs, yard, NAME, 20)
    ctx = _stage_ctx(versions, 20)
    for ctx.turn in range(20, 20 + grace):
        Production._fall_back(island, yard, ctx)
        assert yard.recipe == NAME  # 替えてから grace ターンは戻らない
    ctx.turn = 20 + grace
    Production._fall_back(island, yard, ctx)
    assert yard.recipe == "aluminium"
    assert island.log[-1].kind == "recipe_fell_back"
    fac.switch_recipe(versions.defs, yard, NAME, 30)
    yard.stock = {ELECTRONICS: [[0, 10_000]]}
    ctx.turn = 60
    Production._fall_back(island, yard, ctx)
    assert yard.recipe == NAME


def _parts_island(game: Game, recipe: str):
    island = make_island(game)
    home(game, island, 9, 9, 4000)
    with_economy(game, island)
    plant = add(island, "auto_parts_plant", 6, 6, owner=OWNER_PRIVATE, recipe="aluminium")
    plant.accounting = ACCOUNTING_SELF
    if recipe != plant.recipe:
        fac.switch_recipe(game.defs, plant, recipe, -100)
    finance = island.economy.finance
    # 原料はどれも島で余るほど売りに出て（次の見直しまで続けて買える。MK-61）、部品には買い手がいる
    finance["supply"] = {g: [10**7] * 6 for g in PARTS_INPUTS}
    finance["demand"] = {**{g: [1000] * 6 for g in PARTS_INPUTS}, "auto_parts": [10**6] * 6}
    finance["sold"] = {g: [1000] * 6 for g in PARTS_INPUTS}
    finance[ABROAD] = {g: [0] * 6 for g in PARTS_INPUTS}
    return island, plant


def _review(game: Game, island, plant, monkeypatch, supplied=PARTS_INPUTS) -> str | None:
    monkeypatch.setattr(
        EntryExit,
        "_supplied",
        staticmethod(lambda *_: {*supplied, "electricity", "auto_parts"}),
    )
    turn = (-plant.id) % game.config.get("firms.recipe_turns")
    EntryExit()._review_recipes(island, _ctx_of(game, island, turn - 1))
    return plant.ext.get(fac.RECIPE_NEXT)


def test_a_private_parts_plant_automates_its_aluminium_version(versions, monkeypatch):
    """始めの値段・始めの賃金で、電子機器が手に入る島のアルミ版の部品工場は自動化する（今は
    自動化するとアルミ版をやめることになり、アルミ版の方が得なので自動化しなかった）。"""
    island, plant = _parts_island(versions, "aluminium")
    assert _review(versions, island, plant, monkeypatch) == NAME


def test_an_automated_steel_plant_takes_up_aluminium_too(versions, monkeypatch):
    """鋼鉄版で自動化している部品工場も、アルミが手に入ればアルミ版の自動化に替える（掲示板 #154
    の「人手不足の島ではアルミ版を選べない」）。"""
    island, plant = _parts_island(versions, AUTOMATED)
    assert _review(versions, island, plant, monkeypatch) == NAME


def test_without_electronics_on_the_island_it_stays_manual(versions, monkeypatch):
    island, plant = _parts_island(versions, "aluminium")
    without = tuple(g for g in PARTS_INPUTS if g != ELECTRONICS)
    assert _review(versions, island, plant, monkeypatch, supplied=without) is None


def _toy(recipes: dict, **extra) -> dict:
    raw = {
        "category": "industry",
        "terrain": ["plain"],
        "construction": {"turns": 1},
        "workers": 100,
        "automation": {"labor": 0.5, "electronics": 1},
        "recipes": recipes,
        **extra,
    }
    return _normalize_facility(raw)


def test_loading_reports_an_automates_without_a_plain_source(versions):
    """automates の元が無い・自動化の作り方・automation の無い施設は、読み込みの確かめで知らせる
    （KeyError で落ちない）。"""
    tables = versions.defs.tables
    plain = {"inputs": {"steel": 1}, "outputs": {"machinery": 1}}
    good = _toy({"default": plain, "x_automated": {AUTOMATES: "default"}})
    assert list(_check_facility("toy", good, tables)) == []
    assert good["recipes"]["x_automated"]["inputs"][ELECTRONICS] == 1000
    for entry in (
        _toy({"default": plain, "x_automated": {AUTOMATES: "nothing"}}),
        _toy({"default": plain, "x_automated": {AUTOMATES: AUTOMATED}}),
    ):
        problems = list(_check_facility("toy", entry, tables))
        assert [p[2] for p in problems] == [("recipes", "x_automated", AUTOMATES)]
    # automation の無い施設は、名前が automated の作り方でも知らせる（ネオンの見直し #9585 の 1。
    # automated は automation から作るので、automation のある施設では確かめない）
    for name in ("x_automated", AUTOMATED):
        bare = _normalize_facility(
            {
                "category": "industry",
                "terrain": ["plain"],
                "construction": {"turns": 1},
                "workers": 100,
                "recipes": {"default": plain, name: {AUTOMATES: "default"}},
            }
        )
        assert [p[2] for p in _check_facility("toy", bare, tables)] == [
            ("recipes", name, AUTOMATES)
        ], name
    built = _toy({"default": plain})
    assert built["recipes"][AUTOMATED][AUTOMATES] == "default"
    assert list(_check_facility("toy", built, tables)) == []


def test_the_schema_keeps_inputs_out_of_an_automates_recipe(versions):
    """automates の作り方に書けるのは requires_setting だけ（投入・産出・人手は元から作るので、
    書いても使われない）。"""
    import json

    schema = json.loads((versions.config.schemas_dir / "facilities.schema.json").read_text("utf-8"))
    validator = Draft202012Validator(schema)

    def facility(stub: dict) -> dict:
        return {
            "category": "industry",
            "terrain": ["plain"],
            "construction": {"turns": 1},
            "workers": 100,
            "automation": {"labor": 0.5, "electronics": 1},
            "recipes": {"aluminium": {"outputs": {"machinery": 1}}, NAME: stub},
        }

    assert validator.is_valid(facility({AUTOMATES: "aluminium", "requires_setting": "a.b"}))
    for extra in ({"inputs": {"steel": 1}}, {"outputs": {"steel": 1}}, {"labor": 0.5}):
        assert not validator.is_valid(facility({AUTOMATES: "aluminium", **extra})), extra
