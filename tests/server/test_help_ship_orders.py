"""手引きの「造船所への前注文」の節（設計書 9 の FX-60・FX-117）。

造船所が頼まれた値段で採算を見る決まりと、造れる見込みのある造船所にだけ頼む決まりは、切り替え
trade.order_price が入の世界だけに出す。
"""

from __future__ import annotations

import pytest
from django.test.utils import override_settings

from server.game import get_game

pytestmark = pytest.mark.django_db

QUOTE = "造船所の見積もり（造る費用に 10% を足した額）の高いほうです"
KEEPS_BUILDING = "頼まれた値段で採算が合えば作り続けます"
KEEPS_RECIPE = "民営の造船所は、注文の船を作り終えるまで作り方を替えません"
NOT_ASKED = "期日に届けられずに注文を取り消した造船所には、その月から 12 ターンの間は頼みません"
SWITCHED = (QUOTE, KEEPS_BUILDING, KEEPS_RECIPE, NOT_ASKED)


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setitem(get_game().config.get("trade.order_price"), "enabled", True)


@pytest.fixture
def switched_off(monkeypatch):
    monkeypatch.setitem(get_game().config.get("trade.order_price"), "enabled", False)


def test_the_ordered_price_is_not_mentioned_when_switched_off(client, world, switched_off):
    page = client.get("/help/").content.decode()
    assert "造船所は注文の船を市場に出さずに取り置き、先に作ります。" in page
    assert not any(text in page for text in SWITCHED)


def test_the_ordered_price_is_explained_when_switched_on(client, world, switched_on):
    page = client.get("/help/").content.decode()
    assert all(text in page for text in SWITCHED)


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_ordered_price_is_translated(client, world, switched_on):
    page = client.get("/help/", HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert "the shipyard's quote (the building cost plus 10%)" in page
    assert "it keeps building as long as the ordered price covers its costs" in page
    assert "does not switch to another production method until it has finished" in page
    assert "the shipping industry does not order from it for 12 turns, counting from" in page
