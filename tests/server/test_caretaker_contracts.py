"""留守を預かる政府の契約の返事（FX-100。2026-12-19、公開世界の掲示板 t/25 #149）の
サーバーの側: 持ち主のいない島の印（設定 HAKONIWA_CARETAKER_UNOWNED）、ターンの中の返事と
契約の印、休止を解いた国への知らせ（UI-66）、手引き。返事の決まりそのものは
tests/core/test_caretaker_contracts.py。"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.test import Client, override_settings

from hakoniwa_core.trade import caretaker
from server.accounts import keys
from server.game import get_game
from server.orders.models import Order
from server.turns.services import run_turn
from server.web import overview
from server.world import models as m
from server.world.admin import IslandAdmin
from server.world.repository import WorldRepository
from tests.server.test_ai_players import _keyed, _players, _set_turn
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db

MARK = "留守を預かる政府が返事をした"


def test_only_ownerless_islands_get_the_mark(world):
    users, islands = _players(world)
    gone, kept, _ = islands
    gone.owner = None
    gone.save(update_fields=["owner"])
    repository = WorldRepository(world)
    state = repository.load()
    assert state.islands[gone.id].ext.get(caretaker.UNATTENDED) is True
    assert caretaker.UNATTENDED not in state.islands[kept.id].ext
    # 書き戻しても、持ち主が戻れば次に読むときに外れる（印は読むたびに持ち主から付け直す）
    state.islands[gone.id].ext["roundtrip_marker"] = True
    repository.save(state)
    gone.refresh_from_db()
    assert gone.ext["roundtrip_marker"] is True
    gone.owner = users[0]
    gone.save(update_fields=["owner"])
    assert caretaker.UNATTENDED not in WorldRepository(world).load().islands[gone.id].ext


def test_the_one_player_setting_leaves_ownerless_islands_unmarked(world):
    """一人用（Steam 版）は持ち主のいない島を NPC ユーザーが動かすので、設定を切にして印を
    付けない。"""
    state = WorldRepository(world).load()
    assert all(i.ext.get(caretaker.UNATTENDED) for i in state.islands.values())  # 見本は持ち主なし
    with override_settings(HAKONIWA_CARETAKER_UNOWNED=False):
        state = WorldRepository(world).load()
    assert not any(caretaker.UNATTENDED in i.ext for i in state.islands.values())


def test_an_offer_to_an_ownerless_island_is_answered_in_the_same_turn(client, world):
    own = _own_island(client)
    other = m.Island.objects.exclude(pk=own.pk).order_by("id").first()
    run_turn(force=True)  # 移し替えの段が港・海運業・商社を置く
    payload = {
        "partner": other.id,
        "side": "sell",
        "good": "coal",
        "quantity": 1,
        "price": 1,
        "currency": other.id,  # 留守の政府は自国の通貨建ての契約だけを結ぶ
        "turns": 12,
    }
    Order.objects.create(island=own, seq=1, kind="propose_contract", payload=payload)
    run_turn(force=True)
    [row] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    assert row["state"] != "proposed"  # 申し込みが届いたターンのうちに答えた
    assert row["caretaker"] is True and row["proposed_by_me"] is True
    assert row["notes"][-1]["by"] == other.id and not row["notes"][-1]["mine"]
    assert row["notes"][-1]["text"].startswith("（留守を預かる政府）")
    assert MARK in client.get(f"/islands/{own.id}/trade/contracts/").content.decode()


def _contract(number, seller, buyer, start, caretaker_id):
    """留守を預かる政府が返事をした契約（start が 0 なら断った物）。"""
    return {
        "id": number,
        "seller": seller,
        "buyer": buyer,
        "proposer": seller,
        "good": "coal",
        "qty": 1_000,
        "price": 100,
        "currency": seller,
        "turns": 12,
        "indefinite": False,
        "state": "active" if start else "ended",
        "created": max(0, start - 2),
        "start": start,
        "end": start + 12 if start else 9,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": "market",
        "caretaker": caretaker_id,
    }


def test_resumed_island_is_told_about_contracts_concluded_while_away(world, monkeypatch):
    """休止の間に留守を預かる政府が受けた契約だけを、解いてからしばらく知らせる（UI-66）。"""
    (owner, _, _), (island, other, _) = _players(world)
    model_admin = IslandAdmin(m.Island, admin.site)
    monkeypatch.setattr(model_admin, "message_user", lambda *args, **kwargs: None)
    selected = m.Island.objects.filter(pk=island.pk)
    _set_turn(world, 8)
    model_admin.make_inactive(None, selected)
    _set_turn(world, 12)
    model_admin.make_active(None, selected)
    island.refresh_from_db()
    assert island.ext["inactive_from"] == 8 and island.ext["resumed_turn"] == 12
    rows = [
        _contract(1, other.id, island.id, 9, island.id),  # 休止の前のターン 8 に受けた
        _contract(2, other.id, island.id, 10, island.id),  # ターン 9 に受けた
        _contract(3, island.id, other.id, 13, island.id),  # 休止を解く前のターン 12 に受けた
        _contract(4, other.id, island.id, 14, island.id),  # 解いた後
        _contract(5, other.id, island.id, 0, island.id),  # 断った
        _contract(6, island.id, other.id, 11, other.id),  # 相手の国の留守の政府が受けた
    ]
    world.ext = {**world.ext, "trade": {**world.ext.get("trade", {}), "contracts": rows}}
    world.save(update_fields=["ext"])
    _, token = keys.issue(owner)
    ai = _keyed(token)
    notice = "休止の間に、契約を代わりに 2 件結んでいます（貿易の画面）"
    assert notice in ai.get(f"/api/islands/{island.id}/summary").json()["alerts"]
    assert notice not in Client().get(f"/api/islands/{island.id}/summary").json()["alerts"]
    browser = Client()
    browser.force_login(owner)
    home = browser.get(f"/islands/{island.id}/home/").content.decode()
    assert notice in home and f"/islands/{island.id}/trade/contracts/#contracts" in home
    trade = ai.get(f"/api/islands/{island.id}/trade").json()
    assert [r["caretaker"] for r in trade["contracts"]] == [True] * len(rows)
    # 貿易の画面の「いますべきこと」にも同じ行（ネオンの見直し #9502）
    [row] = [r for r in trade["todo"] if r["kind"] == "caretaker_contracts"]
    assert row["text"] == notice and row["url"].endswith("/trade/contracts/#contracts")
    _set_turn(world, 12 + overview.GUIDE_TURNS)
    assert notice not in ai.get(f"/api/islands/{island.id}/summary").json()["alerts"]
    assert not [
        r
        for r in ai.get(f"/api/islands/{island.id}/trade").json()["todo"]
        if r["kind"] == "caretaker_contracts"
    ]


def test_help_explains_the_caretaker_replies(client, world):
    html = client.get("/help/").content.decode()
    longest = get_game().config.get("trade.caretaker_max_turns")
    assert "休止中の国と持ち主のいない国への契約の申し込み" in html
    assert f"{longest} ターンより長い契約（売りは 12 ターンより長い契約）は受けません" in html
