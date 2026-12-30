"""手引き「詳しい仕組み」の、製油所の作り方の行。切り替えが入の世界だけに出す。"""

from __future__ import annotations

import pytest

from server.web import views
from tests.core.test_petrochemical_automation import _game

pytestmark = pytest.mark.django_db

CHEMICAL = "化学品寄りに精製"
AUTOMATED = "電子機器で自動化して化学品寄りに精製"


def _help(client, monkeypatch, **switches) -> str:
    game = _game(**switches)
    monkeypatch.setattr(views, "get_game", lambda: game)
    return client.get("/help/").content.decode()


def test_the_automated_chemical_version_is_explained_only_when_it_exists(client, monkeypatch):
    """化学品寄りの自動化（MI-71）の行と作り方の名前は、入の世界だけに出る。"""
    off = _help(client, monkeypatch, on=False)
    assert f"作り方「{CHEMICAL}」もあります" in off
    assert AUTOMATED not in off
    on = _help(client, monkeypatch, on=True)
    assert f"電子機器で自動化できます（「{AUTOMATED}」）" in on


def test_neither_line_shows_without_the_chemical_version(client, monkeypatch):
    html = _help(client, monkeypatch, on=True, cracking=False)
    assert CHEMICAL not in html
