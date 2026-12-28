"""水力発電所の水の見せ方（UI-127。FM-87 の季節の流れとダムの湖）。

水力発電所の出力は、季節の水で稼働率とは別に下がる。前は地図のマスの欄にしか水のことが出ず、施設の
ページ・施設の一覧・電力が足りない知らせでは、出力が落ちたわけが分からなかった（公開世界の島 2 の
T353。受け口 W-404）。マスの欄・施設のページ・一覧・知らせ・JSON・MCP で同じ数と文を使う。
"""

from __future__ import annotations

import json

import pytest

from hakoniwa_core import nature
from server.accounts import keys
from server.game import get_game
from server.web import hydro, overview
from server.world import models as m
from server.world.repository import facility_from_row
from tests.server.test_ai_players import _keyed, _players, _set_turn, _tool
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

TURN = 29  # 3 年目の 5 月


@pytest.fixture
def dam(world):
    """山に囲まれた水力発電所を建てて動かした島（熱帯の乾季の終わり。湖はほとんど空）。"""
    _players(world)
    _set_turn(world, TURN)
    island = m.Island.objects.order_by("id").first()
    game = get_game()
    size = 5
    m.Tile.objects.filter(island=island, x__range=(10, 9 + size), y__range=(10, 9 + size)).update(
        terrain="mountain"
    )
    m.Facility.objects.filter(
        island=island, x__range=(10, 9 + size), y__range=(10, 9 + size)
    ).delete()
    island.ext = {**island.ext, nature.CLIMATE: "tropical", nature.RAIN: {"factor": 1000}}
    island.save()
    m.Facility.objects.create(
        island=island,
        number=999,
        kind="hydro_power_plant",
        recipe="default",
        x=12,
        y=12,
        built=True,
        operating_rate=880,
        workers=30,
        owner="state",
        ext={nature.FLOW: {"release": 400, "avail": 500}, nature.LAKE: 100},
    )
    assert game.config.get("climate.seasonal_flow") is True
    return island


def _facility(client, island) -> dict:
    return client.get(f"/api/islands/{island.id}/facilities/999").json()


def test_page_list_and_panel_show_the_same_water(client, dam):
    client.force_login(dam.owner)
    tile = client.get(f"/api/islands/{dam.id}/tiles/12,12").json()["facility_water"]
    assert tile["percent"] == 40 and tile["lake"] == 0.1 and tile["storage"] == 2
    assert tile["site"] > tile["percent"]
    texts = {r["label"]: r["text"] for r in tile["rows"]}
    assert texts["今月の水の量（全力に対して）"].startswith("40%。稼働率とは別に、出力に掛かります")
    assert texts["ダムの湖の水"] == "全力の水の 0.1 か月分（ためられるのは 2 か月分）"
    # この先 1 年でいちばん水の少ない月（まだ乾季が続く 6 月か、次の年の乾季の終わり）
    low = tile["low"]
    assert TURN < low["turn"] <= TURN + 12
    assert (
        f"（ターン {low['turn']}）で、全力の {low['percent']}% の見込み" in texts["この先 1 年の水"]
    )
    page = _facility(client, dam)
    assert page["facility"]["water"] == tile
    rows = [(r["label"], r["text"]) for r in page["rows"]]
    at = rows.index(("稼働率", "88%"))
    assert rows[at + 1 : at + 4] == [(r["label"], r["text"]) for r in tile["rows"]]
    html = client.get(f"/islands/{dam.id}/facilities/999/").content.decode()
    assert all(f"<td>{text}</td>" in html for text in texts.values())
    # 一覧は稼働率の下に、マスを読まずに分かる今月の水だけ
    listed = client.get(f"/islands/{dam.id}/facilities/").content.decode()
    assert "88%<br><small>今月の水 40%</small>" in listed
    [row] = [
        r
        for r in client.get(f"/api/islands/{dam.id}/facilities").json()["table"]["rows"]
        if r["number"] == 999
    ]
    assert row["water"] == {"percent": 40, "lake": 0.1, "storage": 2, "text": "今月の水 40%"}


def test_other_facilities_and_plants_without_a_month_have_no_water(client, dam):
    client.force_login(dam.owner)
    farm = dam.facilities.filter(kind="farm", x__gte=0).first()
    assert hydro.plant(dam, farm) is None and hydro.month(facility_from_row(farm)) is None
    assert (
        "water"
        not in client.get(f"/api/islands/{dam.id}/facilities/{farm.number}").json()["facility"]
    )
    # 建てたばかりでまだ動く月が来ていない発電所は、一覧に今月の水を出さない
    m.Facility.objects.filter(number=999).update(ext={})
    plant = facility_from_row(dam.facilities.get(number=999))
    assert hydro.month(plant) is None and hydro.shortage_note(dam) == ""
    # 工事の途中は、マスの欄にも水を出さない（施設のページ・画面と同じ）
    url = f"/api/islands/{dam.id}/tiles/12,12"
    assert "facility_water" in client.get(url).json()
    m.Facility.objects.filter(number=999).update(built=False)
    assert "facility_water" not in client.get(url).json()


def test_the_rain_note_goes_once_next_year_is_known(world, dam):
    """先の 1 年の雨は、12 月のターンが終わるとみな決まっている。ほかの月は、年明けの後を平年並みと
    みるので、そう書く（ネオンの見直し #9969）。"""
    for turn, noted in ((TURN, True), (36, False)):
        _set_turn(world, turn)
        island = m.Island.objects.get(pk=dam.pk)
        rows = hydro.plant(island, island.facilities.get(number=999))["rows"]
        text = {r["label"]: r["text"] for r in rows}["この先 1 年の水"]
        assert text.endswith("（年が明けた後の雨は平年並みとみた計算）") is noted, text


def test_power_shortage_tells_when_the_rivers_are_low(client, dam, monkeypatch):
    stats = {"power.short_supply": 0.078, "power.demand": 1000.0}
    [alert] = overview.power_alerts(stats, island=dam)
    note = hydro.shortage_note(dam)
    assert note.startswith("水力発電所の水が少なく、出せる量は平年の平均の ")
    assert alert.text == f"電力が足りていません（不足率 7.8%）。{note}"
    # 水が平年の平均どおりなら書かない（電力が足りないわけは、ほかにある）
    row = dam.facilities.get(number=999)
    m.Facility.objects.filter(pk=row.pk).update(
        ext={nature.FLOW: {"release": 1000, "avail": 2500}, nature.LAKE: 1500}
    )
    [alert] = overview.power_alerts(stats, island=dam)
    assert alert.text == "電力が足りていません（不足率 7.8%）"
    # 電力が足りていれば、水が少なくても何も出さない
    assert overview.power_alerts({"power.short_supply": 0.0}, island=dam) == []
    # 平年の水が 0 の場所でも、割り算で落ちない
    m.Facility.objects.filter(pk=row.pk).update(ext={nature.FLOW: {"release": 0, "avail": 0}})
    monkeypatch.setattr(nature, "water_outlook", lambda *a, **k: 0.0)
    assert hydro.shortage_note(dam) == ""


def test_the_ai_reads_the_same_water(dam):
    _stats(dam, TURN, {"power.short_supply": 0.078, "gdp": 1.0})
    _, token = keys.issue(dam.owner)
    ai = _keyed(token)
    text, error = _tool(ai, "tile", x=12, y=12)
    assert not error and json.loads(text)["facility_water"]["percent"] == 40
    text, error = _tool(ai, "report", page="facilities")
    assert not error and "今月の水 40%" in text
    text, error = _tool(ai, "summary")
    assert not error and "水力発電所の水が少なく" in text
