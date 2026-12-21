"""手引きの「鉄くずと都市鉱山」の節（設計書 5 の FM-88）。

切り替え recycling.enabled が入の世界だけ節を出す（2026-12-21 に既定を入にした）。
"""

from __future__ import annotations

import pytest
from django.test.utils import override_settings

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
    assert f"全力の {config.get('recycling.entry_share') * 100:g}% より多く" in page
    assert f"直近 {config.get('recycling.flow_turns')} ターン" in page


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_section_is_translated(client, world, switched_on):
    """英語の手引きでも節の文が訳で出る（日本語のまま残らない）。"""
    config = get_game().config
    page = client.get("/help/", HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert '<html lang="en">' in page
    assert "Scrap Metal and the Urban Mine" in page
    assert f"up to {config.get('recycling.reach') * 100:g}% of the urban mine" in page
    assert "都市鉱山" not in page
