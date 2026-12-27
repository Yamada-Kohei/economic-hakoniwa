"""足りない財ごとの打てる手（shortage_advice。NEC の 3 年の試し、2026-12-06）。

足りない物を何でも「建てる」と言わない: 島で作れない財は輸入、作り方を替えれば作れる国営の施設が
あれば生産方式の変更、店が出す財は商業地、それ以外だけ建てる（値段が費用に届くかを見てから）。
「今月すべきこと」の品不足・止まった施設・失業の行に、打てる手が付くことも確かめる。
"""

from __future__ import annotations

import pytest
from django.test import Client

from hakoniwa_core.nature import CLIMATE
from server.game import get_game
from server.web import display, overview, shortage_advice, todo
from server.world import models as m
from tests.server.test_ai_players import _players, _set_turn
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db


def _island(world, climate: str) -> m.Island:
    _, (island, _, _) = _players(world)
    island.ext = {**(island.ext or {}), CLIMATE: climate}
    island.save(update_fields=["ext"])
    return island


def _farm(island: m.Island) -> m.Facility:
    farm = island.facilities.filter(kind="farm").order_by("number").first()
    farm.built = True
    farm.owner = "state"
    farm.recipe = "default"
    farm.save()
    return farm


def _advice(island: m.Island, good: str) -> dict:
    return shortage_advice.advice(display.island_for_naming(island), good)


def test_goods_the_climate_cannot_grow_are_imported(world):
    island = _island(world, "temperate")
    _farm(island)
    got = _advice(island, "luxury_crop")
    assert got["kind"] == "import"
    assert "輸入" in got["text"]


def test_a_state_farm_can_switch_to_the_missing_crop(world):
    island = _island(world, "tropical")
    farm = _farm(island)
    got = _advice(island, "luxury_crop")
    assert got["kind"] == "switch"
    assert "生産方式の変更" in got["text"] and f"（{farm.x},{farm.y}）" in got["text"]
    # 今の作り方で作っている財に、同じ財の別の作り方への替えは勧めない
    assert _advice(island, "grain")["kind"] != "switch"


def test_shop_goods_point_to_the_commercial_zone_and_the_rest_to_prices(world):
    island = _island(world, "temperate")
    assert _advice(island, "retail")["kind"] == "commerce"
    got = _advice(island, "clothing")
    assert got["kind"] == "build"
    assert "費用" in got["text"]


def test_todo_rows_carry_the_next_step(world):
    island = _island(world, "temperate")
    _set_turn(world, overview.GUIDE_TURNS + 5)
    turn = world.turn
    farm = _farm(island)
    farm.status = "workers"
    farm.operating_rate = 0
    farm.save()
    least = get_game().config.get("records.shortage")["turns"]
    economy = island.economy or {}
    shortage = {"luxury_crop": least}
    island.economy = {**economy, "ext": {**economy.get("ext", {}), "shortage": shortage}}
    island.save(update_fields=["economy"])
    _stats(island, turn - 2, {"unemployment": 0.04, "subsistence": 90_000})
    _stats(island, turn - 1, {"unemployment": 0.06, "subsistence": 88_500})
    _, _, rows = overview.home_lists(island, True)
    texts = {r["kind"]: r["text"] for r in rows}
    assert "輸入" in texts["shortage"]
    assert "移民の受け入れ" in texts["stopped"]  # 人手が足りない施設の手（STATUS_HINTS）
    assert "1,500 人が職を探しています" in texts["unemployment"]
    assert todo.RANK["shortage"] < todo.RANK["unemployment"]


def test_first_year_unmet_step_groups_goods_by_their_next_step(world):
    island = _island(world, "temperate")
    _set_turn(world, (island.ext or {}).get("founded_turn", 0) + shortage_advice.SETTLE_TURNS)
    goods = [
        {"good": "luxury_crop", "name": "嗜好品"},
        {"good": "clothing", "name": "衣料"},
        {"good": "automobile", "name": "自動車"},
    ]
    text = overview._unmet_text(island, goods)
    assert "嗜好品は、この島の気候" in text
    assert "衣料・自動車は、品目のページで" in text
    assert "作る施設を建てるか、" not in text  # もとの「何でも建てる」の文は出さない


def test_market_api_gives_the_owner_the_next_step_for_unmet_goods(world, monkeypatch):
    island = _island(world, "temperate")
    rows = [
        {"good": "luxury_crop", "name": "嗜好品", "unmet": 120, "lacking": 90, "short": True},
        {"good": "grain", "name": "穀物", "unmet": 0, "lacking": 0, "short": False},
        # 売りが残っていて、指値が届かずに買えなかっただけの財には、手を添えない（UI-133）
        {"good": "fish", "name": "魚", "unmet": 1261.6, "lacking": 0, "short": False},
    ]
    monkeypatch.setattr("server.web.reports.market_table", lambda *a, **k: [dict(r) for r in rows])
    owner = Client()
    owner.force_login(island.owner)
    got = {r["good"]: r for r in owner.get(f"/api/islands/{island.id}/market").json()["rows"]}
    assert got["luxury_crop"]["advice"]["kind"] == "import"
    assert "advice" not in got["grain"] and "advice" not in got["fish"]
    other = {r["good"]: r for r in Client().get(f"/api/islands/{island.id}/market").json()["rows"]}
    assert "advice" not in other["luxury_crop"]


def test_a_state_factory_short_of_an_input_is_told_it_can_switch_recipe(world):
    island = _island(world, "temperate")
    row = island.facilities.filter(kind="farm").order_by("number").first()
    row.kind = "food_factory"  # 平地の農場のマスを食品工場にする
    row.built = True
    row.owner = "state"
    row.recipe = "fish"
    row.status = "input:fish"
    row.operating_rate = 0
    row.save()
    state = display.island_for_naming(island)
    f = next(x for x in state.facilities if x.id == row.number)
    hint = display.recipe_hint(state, f)
    assert "生産方式の変更" in hint and "魚" in hint
    row.status = "workers"
    row.save()
    state = display.island_for_naming(island)
    f = next(x for x in state.facilities if x.id == row.number)
    assert display.recipe_hint(state, f) == ""


def test_unmet_good_rows_do_not_tell_to_build_what_the_climate_cannot_grow(world):
    island = _island(world, "temperate")
    goods = [
        {"good": "luxury_crop", "name": "嗜好品", "demand": 100.0, "lacking": 60.0, "short": True}
    ]
    [row] = todo._unmet_goods(island, goods)
    assert "輸入" in row["text"] and "建てます" not in row["text"]
    assert row["makers"] == [] and "/trade/" in row["url"]
