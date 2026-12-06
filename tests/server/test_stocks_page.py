"""株式市場の画面・JSON API・MCP の道具と、取引所の命令（設計書 16 SM-04・23・24）。"""

from __future__ import annotations

import json

import pytest
from django.core.cache import cache
from django.test import Client

from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import shares
from hakoniwa_core.economy import stocks as core
from hakoniwa_core.state import OWNER_PRIVATE
from server.accounts import keys
from server.game import get_game
from server.turns.services import run_turn
from server.world import models as m
from tests.server.test_phase1 import _login, _own_island

pytestmark = pytest.mark.django_db


@pytest.fixture
def switched_on(monkeypatch):
    """株式市場のある世界にする（切り替え stocks.enabled を入に）。"""
    monkeypatch.setitem(get_game().config.get("stocks"), "enabled", True)


def _market_island(client, world, turns: int = 2) -> m.Island:
    """市場経済の自分の島を turns ターン回す（企業ができる）。"""
    island = _own_island(client)
    island.regime = {**island.regime, "economy": "market"}
    island.save(update_fields=["regime"])
    for _ in range(turns):
        run_turn(world.id)
    island.refresh_from_db()
    return island


def _list_firm(island: m.Island, price: int = 1200) -> int:
    """民営の企業を 1 社、上場した形にする（値段と月々の値段、利益の記録、この月の売り買い）。"""
    firms = island.economy["firms"]
    key = next(
        k
        for k, rec in sorted(firms.items(), key=lambda kv: int(kv[0]))
        if rec[co.OWNER] == OWNER_PRIVATE and rec.get(shares.SHARES)
    )
    rec = firms[key]
    issued = rec[shares.ISSUED]
    rec.update(
        {
            shares.LISTED: island.world.turn,
            core.PRICE: price,
            core.CHART: [1000, price],
            core.PRICES: [1000, price],
            core.VOLUME: 50,
            core.EARNINGS: [issued * 10] * 12,
            "dividend": issued * 2,
        }
    )
    island.save(update_fields=["economy"])
    turn = island.world.turn
    values = {
        "stocks.open": 1,
        "stocks.index": 1200.0,
        "stocks.listed": 1,
        "stocks.market_cap": price * issued,
        "stocks.turnover": 50 * price,
        "stocks.volume": 50,
        "stocks.held.owners": price * issued,
    }
    m.StatRecord.objects.filter(island=island, turn=turn, name__in=values).delete()
    m.StatRecord.objects.bulk_create(
        [m.StatRecord(island=island, turn=turn, name=n, value=v) for n, v in values.items()]
    )
    return int(key)


def test_without_the_market_the_page_says_so_and_the_tab_is_hidden(client, world):
    island = _market_island(client, world, turns=1)
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    assert data["enabled"] is False and "firms" not in data
    page = client.get(f"/islands/{island.id}/stocks/")
    assert page.status_code == 200
    assert "この世界には株式市場がありません" in page.content.decode()
    finance = client.get(f"/islands/{island.id}/finance/").content.decode()
    assert f"/islands/{island.id}/stocks/" not in finance


def test_the_api_shows_the_exchange_the_index_and_the_firms(client, world, switched_on):
    island = _market_island(client, world)
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    assert data["enabled"] is True and data["mine"] is True
    assert data["exchange"]["exists"] is False and data["exchange"]["block_text"]
    assert data["firms"] == [] and data["policy"]["open"]["ok"] is True
    # 市場経済では、民間の取引所に許可は要らない
    assert data["policy"]["license"]["ok"] is False and data["policy"]["license"]["reason"]
    number = _list_firm(island)
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    (row,) = data["firms"]
    issued = row["issued"]
    assert row["firm"] == number and row["price"] == 1200 and row["change"] == 20.0
    assert row["market_cap"] == 1200 * issued == data["market_cap"]
    assert row["per"] == 10.0 and row["dividend_yield"] == 2.0
    assert row["volume"] == 50 and row["turnover"] == 60_000 and row["chart"] == [1000, 1200]
    assert row["holders"][0]["key"] == "owners" and row["holders"][0]["share"] == 100.0
    assert data["index"] == 1200.0 and data["stats"]["stocks.listed"] == 1
    assert data["labels"]["stocks.index"] == "株価指数"
    assert [h["key"] for h in data["holders"]] == ["owners"]
    # 他国の人にも同じ中身（公開の市場）。命令の様子だけ出さない
    client.logout()
    _login(client, "someone-else")
    other = client.get(f"/api/islands/{island.id}/stocks").json()
    assert other["mine"] is False and "policy" not in other
    assert other["firms"][0]["price"] == 1200


def test_the_page_and_the_ai_tool_show_the_same_market(client, world, switched_on, settings):
    island = _market_island(client, world)
    _list_firm(island)
    html = client.get(f"/islands/{island.id}/stocks/").content.decode()
    assert "株価指数" in html and "1,200" in html and "国営の証券取引所を開く" in html
    assert 'data-forms="open_stock_exchange' in html
    finance = client.get(f"/islands/{island.id}/finance/").content.decode()
    assert f"/islands/{island.id}/stocks/" in finance  # 入口「経済」のタブに出る
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "report", "arguments": {"island": island.id, "page": "stocks"}},
    }
    settings.HAKONIWA_AI_CALLS_PER_MINUTE = 10_000
    cache.clear()
    _, token = keys.issue(island.owner, "test")
    ai = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    res = ai.post("/mcp", json.dumps(message), content_type="application/json")
    cache.clear()
    answer = json.loads(res.json()["result"]["content"][0]["text"])
    assert answer["firms"][0]["price"] == 1200 and answer["index"] == 1200.0


def test_the_state_exchange_opens_by_order(client, world, switched_on):
    island = _market_island(client, world)
    url = f"/api/islands/{island.id}/orders"
    body = {"orders": [{"kind": "open_stock_exchange", "payload": {}}]}
    res = client.put(url, body, content_type="application/json")
    assert res.status_code == 200, res.content
    assert "国営の証券取引所を開く" in res.json()["orders"][0]["text"]
    run_turn(world.id)
    island.refresh_from_db()
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    assert data["exchange"]["exists"] is True and data["exchange"]["owner"] == "state"
    assert data["policy"]["open"]["ok"] is False
    assert island.facilities.filter(kind=get_game().config.get("stocks.facility")).count() == 1
