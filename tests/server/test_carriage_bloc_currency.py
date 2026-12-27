"""契約の申し込みの欄の、運賃まで入れた値段の目安（SH-09）を、貿易圏の決済通貨（FX-112）でも出す。"""

from __future__ import annotations

import json

import pytest

from hakoniwa_core.trade import fx as fxrates
from server.game import get_game
from server.world import models as m
from server.world.repository import WorldRepository
from tests.server.test_contract_bloc_currency import _partners, islands, switch  # noqa: F401

pytestmark = pytest.mark.django_db


def test_the_form_has_the_rate_of_the_settlement_currency(client, islands, switch, monkeypatch):  # noqa: F811
    """欄の JS は、自国の通貨の運賃をこのレートで割って、決済通貨の額にする。"""
    switch(True)
    carriage = get_game().config.raw["trade"]["contract_carriage"]
    monkeypatch.setitem(carriage, "enabled", True)
    own, issuer, partner = islands
    repo = WorldRepository(m.World.objects.get())
    state = repo.load()
    fxrates.rates(state.islands[own.id])[str(issuer.id)] = 40_000  # 決済通貨の 1 は、自国の通貨の 4
    repo.save(state)
    [row] = _partners(client, own)[partner.id]["currencies"]
    assert (row["currency"], row["rate"]) == (issuer.id, 4)
    html = client.get(f"/islands/{own.id}/trade/").content.decode()
    start = html.index('<script id="contract-freight" type="application/json">')
    form = json.loads(html[html.index(">", start) + 1 : html.index("</script>", start)])
    partners = form["partners"]
    symbol = partners[str(issuer.id)]["currency"]
    shown = {str(issuer.id): {"currency": symbol, "rate": 4}}
    assert partners[str(partner.id)]["currencies"] == shown
    assert partners[str(issuer.id)]["currencies"] == {}  # 相手の国の通貨は、もう別に選べる
