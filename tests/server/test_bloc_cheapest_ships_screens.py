"""圏の市場の荷のために借りる船の順（設計書 19 の SH-27。trade.bloc_cheapest_ships）を、手引き・
船と港の画面・JSON API・MCP にそろえて出す。切の世界では、どこも今までと同じ。"""

from __future__ import annotations

import pytest
from django.test import Client

from server.game import get_game
from server.web import mcp
from tests.server.test_contract_carriage_screens import _started, both_languages  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("on", [False, True])
def test_every_entrance_says_which_ships_are_borrowed_first(
    client,
    world,
    monkeypatch,
    both_languages,  # noqa: F811
    on,
):
    monkeypatch.setitem(get_game().config.raw["trade"], "bloc_cheapest_ships", on)
    own, *_ = _started(client)
    fleet = f"/islands/{own.id}/trade/fleet/"
    for path, text, english in (
        (
            "/help/",
            "圏の市場の荷のために借りる船は、運賃の安い国の船から順に使います。",
            "Ships borrowed for bloc market cargo are used in order",
        ),
        (
            fleet,
            "船を借りる国は、運賃の安い国の船から順に使い、外国の船より高い船は使いません。",
            "Countries that borrow ships use them in order",
        ),
    ):
        assert (text in client.get(path).content.decode()) is on, path
        reader = Client(HTTP_ACCEPT_LANGUAGE="en")
        reader.force_login(own.owner)
        assert (english in reader.get(path).content.decode()) is on, path
    assert ("bloc_cheapest_ships" in client.get(f"/api/islands/{own.id}/trade").json()) is on
    specs = {t["name"]: t["description"] for t in mcp._tool_specs()}
    assert ("圏の市場の荷のために借りる船は、運賃の安い国の船から使い" in specs["report"]) is on


def test_nothing_is_said_when_contract_cargo_keeps_the_old_rules(client, world, monkeypatch):
    """契約の荷の船（SH-01）が切なら、計算も前の順のままなので、どこにも書かない。"""
    trade = get_game().config.raw["trade"]
    monkeypatch.setitem(trade, "bloc_cheapest_ships", True)
    monkeypatch.setitem(trade["contract_carriage"], "enabled", False)
    own, *_ = _started(client)
    assert "運賃の安い国の船から順に" not in client.get("/help/").content.decode()
    assert "bloc_cheapest_ships" not in client.get(f"/api/islands/{own.id}/trade").json()
    specs = {t["name"]: t["description"] for t in mcp._tool_specs()}
    assert "圏の市場の荷のために借りる船" not in specs["report"]
