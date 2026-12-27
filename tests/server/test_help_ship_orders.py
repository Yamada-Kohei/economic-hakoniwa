"""手引きの「造船所への前注文」の節（設計書 9 の FX-60・FX-117）。

造船所が頼まれた値段で採算を見る決まりは、切り替え trade.order_price が入の世界だけに出す。
"""

from __future__ import annotations

import pytest
from django.test.utils import override_settings

from server.game import get_game

pytestmark = pytest.mark.django_db

QUOTE = "造船所の見積もり（造る費用に 10% を足した額）の高いほうです"
KEEPS_BUILDING = "頼まれた値段で採算が合えば作り続けます"


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setitem(get_game().config.get("trade.order_price"), "enabled", True)


def test_the_ordered_price_is_not_mentioned_when_switched_off(client, world):
    page = client.get("/help/").content.decode()
    assert "造船所は注文の船を市場に出さずに取り置き、先に作ります。" in page
    assert QUOTE not in page and KEEPS_BUILDING not in page


def test_the_ordered_price_is_explained_when_switched_on(client, world, switched_on):
    page = client.get("/help/").content.decode()
    assert QUOTE in page and KEEPS_BUILDING in page


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_ordered_price_is_translated(client, world, switched_on):
    page = client.get("/help/", HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert "the shipyard's quote (the building cost plus 10%)" in page
    assert "it keeps building as long as the ordered price covers its costs" in page
