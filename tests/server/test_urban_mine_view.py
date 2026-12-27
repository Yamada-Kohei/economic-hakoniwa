"""都市鉱山の数を施設の画面と建設の確かめに出す（設計書 11 の UI-122、server/web/urban_mine.py）。

計画経済の島には民営の回収業者も電炉も建たないので、国が建てる前に、島で集まるくずの見込みで何か所分
あるかを見られるようにする。数は回収業者の計算（hakoniwa_core/economy/recycling.py）と同じ物。
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import translation

from server.game import get_game
from server.web import display, urban_mine
from server.world import models as m
from server.world.repository import load_island
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db

LEFT, FLOW = 40_000, 4_000  # たまった量と、1 ターンに捨てた量（1000 分の 1。1 は 25 トン）


@pytest.fixture
def island(client, world) -> m.Island:
    """くずがたまった島（鉄くず 1,000 トン、直近 12 ターンに毎ターン 100 トン捨てた）。"""
    island = _own_island(client)
    economy = island.economy
    economy["ext"] |= {
        "urban_mine": {"iron_scrap": LEFT},
        "urban_mine_flow": {"iron_scrap": [FLOW] * 12},
    }
    island.save()
    return island


def _turn_into(island: m.Island, kind: str, recipe: str = "default") -> m.Facility:
    """動いている農場 1 つを、施設 kind に替える。"""
    f = island.facilities.filter(built=True, kind="farm", x__gte=0).order_by("number").first()
    f.kind, f.recipe = kind, recipe
    f.save()
    return f


def _notes(island: m.Island, kind: str, recipe: str = "default") -> list[str]:
    return urban_mine.build_notes(load_island(island), kind, recipe)


def test_building_a_yard_shows_how_much_scrap_will_come(island):
    (note,) = _notes(island, "scrap_yard")
    # 続けて集められるのは 100 トンの約 9 割（reach ÷（reach ＋ 1 ターンに失われる割合））
    assert "今たまっている鉄くずは 1,000.0 トンで、続けて集められるのは" in note
    assert "1 ターンにおよそ 90.0 トンの見込みです（直近 12 ターンに捨てた物から）" in note
    assert "回収業者の全力は今 0.0 トンで、これを建てると 6.2 トンになります。" in note
    # 銅くずは捨てていないので、見込みより多くなる
    note, over = _notes(island, "scrap_yard", "copper")
    assert "今たまっている銅くずは 0.0 トンで" in note
    assert "今たまっているくずを集め終わると動けなくなります" in over


def test_building_a_furnace_warns_when_the_yards_cannot_feed_it(island):
    note, more = _notes(island, "electric_furnace")
    assert "全力で 1 ターンに鉄くずを 27.5 トン使います" in note
    assert "この島で集まる見込みは 0.0 トンで、今ある施設の分が 0.0 トンです" in note
    assert more == "回収業者を増やせば、鉄くずは続けて 1 ターンに 90.0 トンまで集まる見込みです。"
    yard = _turn_into(island, "scrap_yard")
    yard.ext = (yard.ext or {}) | {"size": 5}
    yard.save()
    assert _notes(island, "electric_furnace") == []  # 規模 5 の回収業者が集めるので足りる


def test_other_facilities_and_worlds_without_recycling_have_no_notes(island, monkeypatch):
    assert _notes(island, "steel_mill") == _notes(island, "copper_smelter") == []
    monkeypatch.setitem(get_game().config.get("recycling"), "enabled", False)
    assert _notes(island, "scrap_yard") == _notes(island, "electric_furnace") == []


def test_the_order_check_carries_the_notes(client, island):
    url = f"/api/islands/{island.id}/orders/check"
    for tile in island.tiles.order_by("x", "y"):
        payload = {"facility": "scrap_yard", "recipe": "default", "x": tile.x, "y": tile.y}
        body = {"kind": "build", "payload": payload}
        data = client.post(url, body, content_type="application/json").json()
        if data["ok"]:
            break
    assert data["ok"]
    assert any("今たまっている鉄くず" in n for n in data["notes"])


def test_the_order_check_of_an_expansion_looks_at_the_recipe_in_use(client, island):
    """建て増しの確かめ（作り方を送らない）は、建っている施設の作り方で見る。default の無い建材工場
    でも落ちない。"""
    f = _turn_into(island, "scrap_yard")
    f.owner = "state"  # 民営の施設は国の命令で建て増せない

    def notes(kind: str, recipe: str) -> list[str]:
        f.kind, f.recipe = kind, recipe
        f.save()
        body = {"kind": "build", "payload": {"facility": kind, "x": f.x, "y": f.y}}
        url = f"/api/islands/{island.id}/orders/check"
        data = client.post(url, body, content_type="application/json").json()
        assert data["ok"], data
        return [n for n in data["notes"] if "くず" in n]

    assert notes("building_materials_plant", "stone") == []
    assert any("今たまっている銅くず" in n for n in notes("scrap_yard", "copper"))
    assert any("銅くずを" in n and "使います" in n for n in notes("copper_smelter", "scrap"))


def test_the_yard_page_shows_the_mine_to_its_owner_only(client, island):
    yard = _turn_into(island, "scrap_yard")
    page = f"/islands/{island.id}/facilities/{yard.number}/"
    api = f"/api/islands/{island.id}/facilities/{yard.number}"
    html = client.get(page).content.decode()
    assert "都市鉱山の鉄くず" in html
    assert "1,000.0 トン（1 ターンに島全体で 150.0 トンまで集められます）" in html
    assert "1 ターンに 90.0 トン（島の回収業者の全力は" in html
    (row,) = client.get(api).json()["facility"]["urban_mine"]
    assert (row["left"], row["reach"], row["steady"]) == (1000.0, 150.0, 90.0)
    stranger = Client()
    stranger.force_login(User.objects.create_user("someone", password="a-long-pass-123"))
    assert "都市鉱山の鉄くず" not in stranger.get(page).content.decode()
    assert "urban_mine" not in stranger.get(api).json()["facility"]


def test_the_texts_are_translated(island):
    yard = _turn_into(island, "scrap_yard")
    with translation.override("en"):
        texts = _notes(island, "scrap_yard", "copper") + _notes(island, "electric_furnace")
        info = display.facility_info(yard, display.island_for_naming(island), mine=True)
        texts += [part for row in info["urban_mine"][0]["rows"] for part in row.values()]
    assert len(texts) == 8
    for text in texts:
        assert not any("぀" <= c <= "ヿ" or "一" <= c <= "鿿" for c in text), text
