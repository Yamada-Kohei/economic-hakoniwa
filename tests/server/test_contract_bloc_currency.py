"""契約の通貨に貿易圏の決済通貨も選べるとき（FX-112。trade.contract_bloc_currency）の、画面・
JSON API・MCP・命令の注意・手引き。計算の側は tests/core/test_contract_bloc_currency.py、申し込みの
欄の動きは tests/js/contract-currency.test.mjs。"""

from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, override_settings

from server.accounts import keys
from server.game import get_game
from server.orders.models import Order
from server.turns.services import run_turn
from server.world import models as m
from tests.server.test_trade import _trading_world

pytestmark = pytest.mark.django_db

HINT = "相手の国と同じ貿易圏に入っていれば"
NOTE = "今の貿易圏の様子では選べない"


@pytest.fixture
def switch(monkeypatch):
    def set_to(value: bool) -> None:
        monkeypatch.setitem(get_game().config.raw["trade"], "contract_bloc_currency", value)

    return set_to


@pytest.fixture
def islands(client, world):
    """（自国, 圏「北の圏」の代表で決済通貨の国, 相手の国）。3 国とも同じ圏に入り、相手の国にも
    持ち主がいる（留守を預かる政府が返事をしない）。"""
    own, issuer, partner = _trading_world(client)
    partner.owner = get_user_model().objects.create_user("partner", password="a-long-pass-123")
    partner.save(update_fields=["owner"])
    _set_members(own, issuer, partner)
    return own, issuer, partner


def _set_members(*members: m.Island) -> None:
    w = m.World.objects.get()
    [bloc] = w.ext["trade"]["blocs"]
    bloc["members"] = sorted(i.id for i in members)
    w.save(update_fields=["ext"])


def _partners(client, island) -> dict[int, dict]:
    data = client.get(f"/api/islands/{island.id}/trade").json()
    return {p["id"]: p for p in data["partners"]}


def _contract(partner, currency) -> dict:
    payload = {"partner": partner.id, "side": "sell", "good": "coal", "quantity": 50}
    return payload | {"price": 20, "currency": currency.id, "turns": 12}


def _clause(seller, currency) -> dict:
    clause = {"type": "contract", "seller": seller.id, "good": "coal", "quantity": 50}
    return clause | {"price": 20, "currency": currency.id, "turns": 12}


def _notes(client, island, kind, payload) -> list[str]:
    """命令を確かめたときの注意のうち、契約の通貨の物。"""
    res = client.post(
        f"/api/islands/{island.id}/orders/check",
        {"kind": kind, "payload": payload},
        content_type="application/json",
    )
    assert res.status_code == 200 and res.json()["ok"] is True, res.json()
    return [n for n in res.json().get("notes", []) if NOTE in n]


def test_partners_list_the_currencies_that_can_be_chosen(client, islands, switch):
    own, issuer, partner = islands
    url = f"/api/islands/{own.id}/trade"
    switch(False)
    assert "contract_bloc_currency" not in client.get(url).json()
    for row in _partners(client, own).values():
        assert "currencies" not in row  # 切なら出さない
    switch(True)
    assert client.get(url).json()["contract_bloc_currency"] is True
    rows = _partners(client, own)
    expected = {
        "currency": issuer.id,
        "currency_name": issuer.names["currency"],
        "blocs": ["北の圏"],
    }
    [chosen] = rows[partner.id]["currencies"]
    assert expected.items() <= chosen.items()
    assert rows[issuer.id]["currencies"] == []  # 相手の国の通貨は、いつも選べるので出さない
    _set_members(own, issuer)
    assert _partners(client, own)[partner.id]["currencies"] == []


def test_the_ai_reads_the_same_currencies(client, islands, switch, settings):
    settings.HAKONIWA_AI_CALLS_PER_MINUTE = 10_000
    cache.clear()
    own, _, partner = islands
    switch(True)
    _, token = keys.issue(m.Island.objects.get(pk=own.pk).owner, "test")
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    message["params"] = {"name": "report", "arguments": {"page": "trade", "sections": ["partners"]}}
    ai = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    res = ai.post("/mcp", json.dumps(message), content_type="application/json").json()["result"]
    rows = {p["id"]: p for p in json.loads(res["content"][0]["text"])["partners"]}
    assert rows == _partners(client, own) and rows[partner.id]["currencies"]
    cache.clear()


def test_propose_and_accept_in_the_settlement_currency(client, islands, switch):
    """画面と同じ口から申し込み、相手が受けると、決済通貨の契約が効く。契約の表に通貨の名前が出る。"""
    own, issuer, partner = islands
    switch(True)
    body = {"kind": "propose_contract", "payload": _contract(partner, issuer), "confirm": True}
    url = f"/api/islands/{own.id}/orders/items"
    res = client.post(url, body, content_type="application/json")
    assert res.status_code == 200 and res.json()["warning"] == "", res.json()
    assert not [n for n in res.json()["notes"] if NOTE in n]
    run_turn(force=True)
    contract = m.World.objects.get().ext["trade"]["contracts"][-1]
    assert (contract["state"], contract["currency"]) == ("proposed", issuer.id)
    payload = {"contract": contract["id"]}
    Order.objects.create(island=partner, seq=1, kind="accept_contract", payload=payload)
    run_turn(force=True)
    data = client.get(f"/api/islands/{own.id}/trade").json()
    [row] = [c for c in data["contracts"] if c["id"] == contract["id"]]
    assert row["state"] == "active" and row["currency_name"] == issuer.names["currency"]


def test_orders_warn_about_a_currency_that_cannot_be_chosen(client, islands, switch):
    """申し込む命令と受ける命令（条約の契約の条項も）に、今の圏の様子では断られる通貨を知らせる。"""
    own, issuer, partner = islands
    w = m.World.objects.get()
    contract = {
        **w.ext["trade"]["contracts"][0],  # 圏の代表が自国に申し込んだ契約
        "id": 9,
        "seller": partner.id,
        "buyer": own.id,
        "proposer": partner.id,
        "currency": issuer.id,
    }
    w.ext["trade"]["contracts"].append(contract)
    w.save(update_fields=["ext"])
    treaty = {"partner": own.id, "clauses": [_clause(partner, issuer)]}
    switch(True)
    Order.objects.create(island=partner, seq=1, kind="propose_treaty", payload=treaty)
    run_turn(force=True)
    [proposed] = m.World.objects.get().ext["diplomacy"]["treaties"]
    orders = [
        ("propose_contract", _contract(partner, issuer)),
        ("accept_contract", {"contract": 9}),
        ("propose_treaty", {"partner": partner.id, "clauses": [_clause(own, issuer)]}),
        ("sign_treaty", {"treaty": proposed["id"]}),
    ]
    for kind, payload in orders:
        assert _notes(client, own, kind, payload) == [], kind
    _set_members(own, issuer)  # 相手の国が圏を抜けた
    for kind, payload in orders:
        [note] = _notes(client, own, kind, payload)
        assert issuer.names["currency"] in note, kind
    # 1 本の条約に契約の条項がいくつかあれば、選べない通貨を全部、重ねずに並べる
    fourth = m.Island.objects.create(
        world=w, name="四つ目の国", wx=9, wy=9, size=32, names={"currency": "ソル"}
    )
    clauses = [_clause(own, c) for c in (issuer, partner, fourth, issuer)]
    [note] = _notes(client, own, "propose_treaty", {"partner": partner.id, "clauses": clauses})
    assert f"（{issuer.names['currency']}・ソル）" in note
    # どちらかの国の通貨はいつも選べる。切なら、今までどおり何も言わない
    assert _notes(client, own, "propose_contract", _contract(partner, partner)) == []
    switch(False)
    for kind, payload in orders:
        assert _notes(client, own, kind, payload) == [], kind


def test_the_proposal_form_offers_the_currencies(client, islands, switch):
    own, issuer, partner = islands
    page = f"/islands/{own.id}/trade/"
    switch(False)
    html = client.get(page).content.decode()
    assert "data-currencies-of" not in html and HINT not in html
    switch(True)
    html = client.get(page).content.decode()
    assert html.count("data-currencies-of") == 1 and HINT in html
    assert 'data-lost="この国との契約では「{was}」を選べないので' in html
    assert 'data-lost-changed="この国との契約では「{was}」を選べないので' in html
    name = issuer.names["currency"]
    choices = html.split(f'<template data-currencies-of="{partner.id}">')[1].split("</template>")[0]
    assert f'<option value="{issuer.id}" data-bloc>{name}（北の圏の決済通貨）</option>' == choices
    with override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")]):
        html = client.get(page, HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert "(settlement currency of 北の圏)</option>" in html
    assert "you can also choose that bloc" in html


def test_the_help_and_the_treaty_form_follow_the_switch(client, islands, switch):
    own, _, _ = islands
    treaty_form, manual = f"/islands/{own.id}/diplomacy/", "/help/"
    texts = {
        manual: ("（どちらかの国の通貨か、両方の国が入っている", "契約の条項の通貨にも"),
        treaty_form: ("その通貨を発行した国の番号で選べます",),
    }
    for value in (False, True):
        switch(value)
        for url, found in texts.items():
            html = client.get(url).content.decode()
            assert [text in html for text in found] == [value] * len(found), url
    assert "通貨（どちらかの国の通貨）" not in client.get(manual).content.decode()
