"""通るが思った通りに動かない命令への注意（server/web/order_notes.py。AI 接続の試し 12-06）。"""

from __future__ import annotations

import pytest

from server.game import get_game
from server.web import display
from server.world import models as m
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def _check(client, island, kind, payload):
    res = client.post(
        f"/api/islands/{island.id}/orders/check",
        {"kind": kind, "payload": payload},
        content_type="application/json",
    )
    assert res.status_code == 200
    return res.json()


def _no_port(island):
    island.facilities.filter(kind=get_game().config.get("trade.port_facility")).delete()


def test_buy_contract_without_port_gets_a_note(client, world):
    """港も船もない島の買い契約: 通るが「港がないので届かない」を添える（並べる時の警告にも）。"""
    island = _own_island(client)
    _no_port(island)
    partner = m.Island.objects.exclude(pk=island.pk).order_by("id").first()
    payload = {"partner": partner.id, "side": "buy", "good": "steel", "quantity": 1}
    payload |= {"price": 100, "turns": 6}
    data = _check(client, island, "propose_contract", payload)
    assert data["ok"] is True
    assert any("港がない" in n for n in data["notes"])
    res = client.put(
        f"/api/islands/{island.id}/orders",
        {"orders": [{"kind": "propose_contract", "payload": payload}]},
        content_type="application/json",
    )
    assert res.status_code == 200
    data = res.json()
    assert any("港がない" in n["text"] for n in data["notes"])
    assert not data["warnings"]  # 通る命令なので「実行できない」には入れない
    res = client.post(
        f"/api/islands/{island.id}/orders/items",
        {"kind": "propose_contract", "payload": payload},
        content_type="application/json",
    )
    assert res.status_code == 200
    assert res.json()["warning"] == ""
    assert any("港がない" in n for n in res.json()["notes"])
    tender = {"good": "steel", "quantity": 1, "turns": 6, "cap": 100, "deadline": 2}
    assert any("港がない" in n for n in _check(client, island, "open_tender", tender)["notes"])


def test_partner_without_port_gets_a_note(client, world):
    island = _own_island(client)
    partner = m.Island.objects.exclude(pk=island.pk).order_by("id").first()
    _no_port(partner)
    payload = {"partner": partner.id, "side": "buy", "good": "steel", "quantity": 1}
    payload |= {"price": 100, "turns": 6}
    notes = _check(client, island, "propose_contract", payload).get("notes", [])
    assert any(partner.name in n and "港がない" in n for n in notes)


def test_standing_grain_buy_warns_about_the_reserve(client, world):
    """穀物の決まった買いは、備蓄の入れ替え・放出の売りの月に「反対の注文」で休むことを先に言う。"""
    island = _own_island(client)
    grain = get_game().config.get("food_reserve.good")
    payload = {"good": grain, "kind": "buy", "quantity": 1, "limit": 100}
    data = _check(client, island, "set_warehouse_standing", payload)
    assert data["ok"] is True
    assert any("反対の売り" in n and "reserve" in n for n in data["notes"])
    coal = _check(client, island, "set_warehouse_standing", {**payload, "good": "coal"})
    assert not coal.get("notes")


def test_paused_standing_shows_why(client, world):
    island = _own_island(client)
    island.economy.setdefault("ext", {})["warehouse_standing"] = {
        "grain": {
            "kind": "buy",
            "quantity": 1000,
            "limit": 100,
            "release": 0,
            "expires": None,
            "last": {
                "turn": 1,
                "offered": 0,
                "filled": 0,
                "spent": 0,
                "reason": None,
                "paused": "opposite",
            },
        }
    }
    island.save(update_fields=["economy"])
    last = display.warehouse_standing(island)["grain"]["last"]
    assert last["paused"] == "opposite" and "反対向き" in last["paused_name"]


def test_lighter_island_gets_a_lighter_note(client, world, monkeypatch):
    """はしけ（trade.lighter）が入なら、港のない島には「届かない」ではなく、はしけの重さと運賃を
    添える。"""
    config = get_game().config
    monkeypatch.setitem(config.raw["trade"]["lighter"], "enabled", True)
    island = _own_island(client)
    _no_port(island)
    partner = m.Island.objects.exclude(pk=island.pk).order_by("id").first()
    payload = {"partner": partner.id, "side": "buy", "good": "steel", "quantity": 1}
    payload |= {"price": 100, "turns": 6}
    notes = _check(client, island, "propose_contract", payload).get("notes", [])
    assert any("はしけ" in n for n in notes)
    assert not any("届きません" in n and "港がない" in n for n in notes)


def test_bank_bond_ban_gets_a_note_while_capital_is_not_free(client, world):
    """市中銀行の国債の買い止め（FX-120）: 資本取引が自由でない国の市中銀行は、外国の国債をもともと
    買わないので、「自由にした後で効く」と添える。やめる命令には添えない。"""
    island = _own_island(client)
    other = m.Island.objects.exclude(pk=island.pk).order_by("id").first()

    def notes(mode, **extra):
        policy = {**island.policy, "capital_controls": mode, "bank_bond_bans": []}
        if extra:
            policy["bank_bond_bans"] = [other.id]
        m.Island.objects.filter(pk=island.pk).update(policy=policy)
        data = _check(client, island, "set_bank_bond_ban", {"issuer": other.id, **extra})
        assert data["ok"] is True, data
        return data.get("notes", [])

    assert any("「自由」にした後で効きます" in n for n in notes("official"))
    assert not any("「自由」" in n for n in notes("free"))
    assert not any("「自由」" in n for n in notes("official", lift=True))
