"""手引きの「鉄くずと都市鉱山」の節（設計書 5 の FM-88）。

切り替え recycling.enabled が入の世界だけ節を出す（2026-12-21 に既定を入にした）。
"""

from __future__ import annotations

import pytest
from django.test.utils import override_settings

from hakoniwa_core.facilities import charge_of
from hakoniwa_core.units import from_milli
from server.game import get_game

pytestmark = pytest.mark.django_db


@pytest.fixture
def switched_on(monkeypatch):
    """鉄くずと都市鉱山のある世界にする（切り替え recycling.enabled を入に）。"""
    monkeypatch.setitem(get_game().config.get("recycling"), "enabled", True)


@pytest.fixture
def switched_off(monkeypatch):
    """鉄くずと都市鉱山のない世界にする（既定を入にする前に切で作った世界）。"""
    monkeypatch.setitem(get_game().config.get("recycling"), "enabled", False)


def test_the_section_is_shown_by_default(client, world):
    """既定（入）の世界では節を出す。"""
    assert get_game().config.get("recycling.enabled") is True
    assert 'id="recycling"' in client.get("/help/").content.decode()


def test_the_section_is_not_shown_when_switched_off(client, world, switched_off):
    """切の世界には回収業者も電炉も建たないので、節を出さない。"""
    page = client.get("/help/").content.decode()
    assert 'id="recycling"' not in page
    assert "都市鉱山" not in page


def test_the_section_reads_the_numbers_from_the_settings(client, world, switched_on):
    """入の世界では節を出し、集められる割合・失われる割合・参入の割合・見込みのターン数を設定から出す。"""
    config = get_game().config
    page = client.get("/help/").content.decode()
    assert 'id="recycling"' in page and "鉄くずと都市鉱山" in page
    assert f"都市鉱山の {config.get('recycling.reach') * 100:g}% まで" in page
    assert f"年 {config.get('recycling.loss') * 100:g}% ずつ" in page
    assert "今の業者が全力で集めても余るときだけ" in page
    assert f"全力の {config.get('recycling.entry_share') * 100:g}% より多く" in page
    assert f"直近 {config.get('recycling.flow_turns')} ターン" in page
    share = from_milli(charge_of(get_game().defs, "steel_mill")["share"])
    assert f"作る鋼鉄の {share * 100:g}% までを鉄くずから作ります" in page


def test_the_facility_table_writes_the_amounts_of_the_recipes(client, world, switched_on):
    """施設の表の量は、作り方に書いてあるとおり（回収業者の石油燃料 0.05 トンが、倍の 0.1 トンに
    見えない。ネオンの見回り #9957）。"""
    page = client.get("/help/").content.decode()
    assert "電力 0.25 MWh・石油燃料 0.05 トン → 鉄くず 6.25 トン" in page
    assert "鉄鉱石 250 トン" in page and "250.0 トン" not in page


def test_the_copper_guide_names_the_scrap_route(client, world):
    """「銅の作り方」には、銅くずから精錬する道も書く。"""
    page = client.get("/help/").content.decode()
    assert "銅くずから作る道もあります" in page.split("銅の作り方")[1].split("</dd>")[0]


def test_the_copper_guide_is_silent_when_switched_off(client, world, switched_off):
    assert "銅くずから作る道" not in client.get("/help/").content.decode()


def test_the_mill_line_goes_away_with_its_switch(client, world, monkeypatch):
    """製鉄所が鉄くずを混ぜる切り替え（recycling.mill_charge）が切の世界では、製鉄所の行だけ出さない。"""
    monkeypatch.setattr("server.web.views.fac.charge_of", lambda defs, kind: None)
    page = client.get("/help/").content.decode()
    assert 'id="recycling"' in page
    assert "製鉄所も、鉄くずのほうが安くつくときは" not in page


def test_the_definitions_tell_what_a_mill_can_mix(client, world):
    """定義の API（AI の道具も読む）と手引きの財の図に、製鉄所が混ぜられる鉄くずと割合を出す。"""
    from server.web import chain_map
    from server.web.api import _facility_def

    spec = get_game().defs.facilities
    charge = _facility_def("steel_mill", spec["steel_mill"])["charge"]
    assert charge["good"] == "iron_scrap" and 0 < charge["share"] < 1
    assert charge["replaces"] == ["iron_ore", "coal"]
    assert "charge" not in _facility_def("electric_furnace", spec["electric_furnace"])
    cards = {f["id"]: f for f in chain_map.chain_data()["facs"]}
    assert cards["steel_mill"]["mix"] == ["iron_scrap", charge["share"]]
    assert cards["electric_furnace"]["mix"] is None


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_section_is_translated(client, world, switched_on):
    """英語の手引きでも節の文が訳で出る（日本語のまま残らない）。"""
    config = get_game().config
    page = client.get("/help/", HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert '<html lang="en">' in page
    assert "Scrap Metal and the Urban Mine" in page
    assert f"up to {config.get('recycling.reach') * 100:g}% of the urban mine" in page
    assert "都市鉱山" not in page
