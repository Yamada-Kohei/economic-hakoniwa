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
from server.web import api, display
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


def test_without_the_market_the_page_says_so_and_the_tab_is_hidden(
    client, world, settings, monkeypatch
):
    monkeypatch.setitem(get_game().config.get("stocks"), "enabled", False)  # 株式市場のない世界
    island = _market_island(client, world, turns=1)
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    assert data["enabled"] is False and "firms" not in data
    page = client.get(f"/islands/{island.id}/stocks/")
    assert page.status_code == 200
    assert "この世界には株式市場がありません" in page.content.decode()
    finance = client.get(f"/islands/{island.id}/finance/").content.decode()
    assert f"/islands/{island.id}/stocks/" not in finance
    # AI の道具の一覧にも並べない（呼べば「この世界にはない」と答える）
    (report,) = [t for t in _tools(island, settings) if t["name"] == "report"]
    assert "stocks" not in report["inputSchema"]["properties"]["page"]["enum"]
    assert "stocks:" not in report["description"] and "finance:" in report["description"]


def test_with_the_shipped_settings_the_page_the_api_and_the_tool_are_open(client, world, settings):
    """game.yaml の既定のまま（この試験は切り替えを上書きしない）で、画面・API・AI の道具が開く。"""
    assert get_game().config.get("stocks.enabled") is True
    island = _market_island(client, world, turns=1)
    data = client.get(f"/api/islands/{island.id}/stocks").json()
    assert data["enabled"] is True and "firms" in data
    page = client.get(f"/islands/{island.id}/stocks/")
    assert page.status_code == 200
    assert "この世界には株式市場がありません" not in page.content.decode()
    finance = client.get(f"/islands/{island.id}/finance/").content.decode()
    assert f"/islands/{island.id}/stocks/" in finance
    (report,) = [t for t in _tools(island, settings) if t["name"] == "report"]
    assert "stocks" in report["inputSchema"]["properties"]["page"]["enum"]
    assert "stocks:" in report["description"]


def test_the_owner_is_told_how_many_months_of_earnings_records_there_are(
    client, world, switched_on
):
    """利益の記録がそろうまで上場がない事を、持ち主にだけ言う（計画経済の島には言わない）。"""
    island = _market_island(client, world)
    owner = island.owner
    needed = get_game().config.get("stocks.listing_profit_turns")
    note = "そろうまで上場する企業はありません"
    api, page = f"/api/islands/{island.id}/stocks", f"/islands/{island.id}/stocks/"
    data = client.get(api).json()
    assert data["records"]["needed"] == needed and 0 < data["records"]["months"] < needed
    assert note in client.get(page).content.decode()
    # 他国の人には出さない（記録が足りない市場経済の島のまま確かめる）
    client.logout()
    _login(client, "someone-else")
    assert "records" not in client.get(api).json()
    assert note not in client.get(page).content.decode()
    # 計画経済の島には出さない（記録が足りないまま、持ち主で確かめる）
    client.force_login(owner)
    market = island.regime
    island.regime = {**market, "economy": "planned"}
    island.save(update_fields=["regime"])
    data = client.get(api).json()
    assert "records" not in data and data["candidates"] == 0
    assert note not in client.get(page).content.decode()
    # 市場経済に戻すと、また出る
    island.regime = market
    island.save(update_fields=["regime"])
    assert "records" in client.get(api).json()
    assert note in client.get(page).content.decode()
    # 記録がそろえば注意書きは出ない
    key = next(k for k, r in island.economy["firms"].items() if r[co.OWNER] == OWNER_PRIVATE)
    island.economy["firms"][key][core.EARNINGS] = [1] * needed
    island.save(update_fields=["economy"])
    assert client.get(api).json()["records"] == {"months": needed, "needed": needed}
    assert note not in client.get(page).content.decode()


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
    assert data["candidates"] >= 0
    # 他国の人にも上場企業の中身は同じ（公開の市場）。命令の様子と、まだ上場していない企業の数、
    # 取引所がまだ開かないわけ（国の中の事情）は出さない
    client.logout()
    _login(client, "someone-else")
    other = client.get(f"/api/islands/{island.id}/stocks").json()
    assert other["mine"] is False and "policy" not in other and "candidates" not in other
    assert other["exchange"] == {"exists": False, "open": False}
    assert other["firms"][0]["price"] == 1200
    page = client.get(f"/islands/{island.id}/stocks/").content.decode()
    assert "上場の条件を満たす企業は" not in page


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
    (report,) = [t for t in _tools(island, settings) if t["name"] == "report"]
    assert "stocks" in report["inputSchema"]["properties"]["page"]["enum"]
    assert "stocks:" in report["description"]


def _tools(island, settings) -> list[dict]:
    """AI の道具の一覧（tools/list）。"""
    settings.HAKONIWA_AI_CALLS_PER_MINUTE = 10_000
    cache.clear()
    _, token = keys.issue(island.owner, "tools")
    ai = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    res = ai.post("/mcp", json.dumps(message), content_type="application/json")
    cache.clear()
    return res.json()["result"]["tools"]


def test_a_mixed_economy_shows_the_permit_and_then_the_revoke(client, world, switched_on):
    """混合経済: 許す前は許す欄、許した後は取り消す欄。出せない命令はわけを出す。"""
    island = _own_island(client)
    island.regime = {**island.regime, "economy": "mixed"}
    island.save(update_fields=["regime"])
    run_turn(world.id)
    url = f"/api/islands/{island.id}/orders"
    policy = client.get(f"/api/islands/{island.id}/stocks").json()["policy"]
    assert policy["license"]["ok"] and not policy["revoke"]["ok"] and not policy["licensed"]
    assert client.get(url).json()["policy"]["exchange_license"] is False
    # 許していないのに取り消す命令は、下見で断る
    revoke = {"kind": "grant_exchange_license", "payload": {"revoke": True}}
    checked = client.post(f"{url}/check", revoke, content_type="application/json").json()
    assert checked["ok"] is False and "取り消す許可がありません" in checked["text"]
    body = {"orders": [{"kind": "grant_exchange_license", "payload": {}}]}
    assert client.put(url, body, content_type="application/json").status_code == 200
    run_turn(world.id)
    policy = client.get(f"/api/islands/{island.id}/stocks").json()["policy"]
    assert policy["licensed"] and policy["revoke"]["ok"] and not policy["license"]["ok"]
    assert client.get(url).json()["policy"]["exchange_license"] is True
    html = client.get(f"/islands/{island.id}/stocks/").content.decode()
    assert "民間の証券取引所を許しています" in html
    assert 'grant_exchange_license"' in html  # 取り消す欄が残る
    body = {"orders": [{"kind": "grant_exchange_license", "payload": {"revoke": True}}]}
    res = client.put(url, body, content_type="application/json")
    assert res.status_code == 200 and "取り消し" in res.json()["orders"][0]["text"]
    run_turn(world.id)
    policy = client.get(f"/api/islands/{island.id}/stocks").json()["policy"]
    assert not policy["licensed"] and policy["license"]["ok"]


def test_the_island_screen_lists_only_the_exchange_orders_that_fit_the_island(
    client, world, switched_on
):
    """島の画面の「金融の命令」に並べる取引所の欄（policy.exchange_forms）: 市場経済は「国営の
    取引所を開く」だけ（許可は要らない）、混合経済は両方、計画経済はどちらも出さない。取引所が
    建った島は開く欄を出さない（ネオンの読み合わせ #8632 の 8）。"""
    island = _market_island(client, world)
    url = f"/api/islands/{island.id}/orders"

    def forms() -> dict:
        return client.get(url).json()["policy"]["exchange_forms"]

    assert forms() == {"open": True, "license": False}
    for economy, want in (
        ("mixed", {"open": True, "license": True}),
        ("planned", {"open": False, "license": False}),
    ):
        island.regime = {**island.regime, "economy": economy}
        island.save(update_fields=["regime"])
        assert forms() == want, economy
    island.regime = {**island.regime, "economy": "mixed"}
    island.save(update_fields=["regime"])
    body = {"orders": [{"kind": "open_stock_exchange", "payload": {}}]}
    assert client.put(url, body, content_type="application/json").status_code == 200
    run_turn(world.id)
    assert island.facilities.filter(kind=get_game().config.get("stocks.facility")).exists()
    assert forms() == {"open": False, "license": False}


def test_no_exchange_order_is_listed_where_none_can_be_given(
    client, world, switched_on, monkeypatch
):
    """取引所の命令がどれも通らない島には、欄を 1 つも並べない: お金の経済が始まる前の島と、
    株式市場が切の世界（許した印が残っていても、取り消す欄を出さない。#8634 の 1）。"""
    nothing = {"open": False, "license": False}
    island = _own_island(client)
    island.regime = {**island.regime, "economy": "mixed"}
    island.save(update_fields=["regime"])
    run_turn(world.id)
    island.refresh_from_db()
    assert display.finance_policy_view(island)["exchange_forms"] == {"open": True, "license": True}
    started = island.economy  # お金の経済が始まる前の島（保存しない）
    island.economy = {k: v for k, v in started.items() if k != "started"}
    view = display.finance_policy_view(island)
    assert view["has_economy"] is False and view["exchange_forms"] == nothing
    island.economy = started
    url = f"/api/islands/{island.id}/orders"
    body = {"orders": [{"kind": "grant_exchange_license", "payload": {}}]}
    assert client.put(url, body, content_type="application/json").status_code == 200
    run_turn(world.id)
    island.refresh_from_db()
    view = display.finance_policy_view(island)
    assert view["exchange_license"] is True and view["exchange_forms"]["license"] is True
    monkeypatch.setitem(get_game().config.get("stocks"), "enabled", False)
    view = display.finance_policy_view(island)
    assert view["exchange_license"] is False and view["exchange_forms"] == nothing


def test_an_order_that_is_given_once_is_not_queued_twice(client, world, switched_on, monkeypatch):
    """1 度だけ出せばよい命令は、別の画面・API・AI の道具から重ねても列に 1 つ（受け付ける側の止め。
    ネオンの読み合わせ #8632 の 9）。許可と取り消しは別の命令。ほかの命令は同じ物を続けて足せる。"""
    island = _own_island(client)
    island.regime = {**island.regime, "economy": "mixed"}
    island.save(update_fields=["regime"])
    run_turn(world.id)
    url = f"/api/islands/{island.id}/orders"

    def add(kind: str, payload: dict | None = None):
        body = {"kind": kind, "payload": payload or {}}
        return client.post(f"{url}/items", body, content_type="application/json")

    assert add("open_stock_exchange").status_code == 200
    again = add("open_stock_exchange")
    assert again.status_code == 400 and "もう命令の列に入っています" in again.json()["error"]
    assert add("grant_exchange_license").status_code == 200
    assert add("grant_exchange_license", {"revoke": False}).status_code == 400
    assert add("grant_exchange_license", {"revoke": True}).status_code == 200  # 取り消しは別の命令
    assert add("grant_exchange_license", {"revoke": True}).status_code == 400
    kinds = [o["kind"] for o in client.get(url).json()["orders"]]
    assert kinds == ["open_stock_exchange", "grant_exchange_license", "grant_exchange_license"]
    # 列を丸ごと置き換える口でも、同じ向きの 2 つは並べない
    twice = {"orders": [{"kind": "open_stock_exchange", "payload": {}}] * 2}
    res = client.put(url, twice, content_type="application/json")
    assert res.status_code == 400 and res.json()["errors"][0]["index"] == 1
    assert len(client.get(url).json()["orders"]) == 3  # 列は前のまま
    # 形の誤った命令は、重ねではなく形の誤りで断る（文字の "false" は取り消しに数えない）。形の
    # 誤った物が前にあっても、後ろの正しい命令を重ね扱いにしない（ネオンの確かめ #8634 の 3）
    wrong = add("grant_exchange_license", {"revoke": "false"})
    assert wrong.status_code == 400 and "もう命令の列に入っています" not in wrong.json()["error"]
    mixed = [
        {"kind": "grant_exchange_license", "payload": {"revoke": "false"}},
        {"kind": "grant_exchange_license", "payload": {"revoke": True}},
    ]
    res = client.put(url, {"orders": mixed}, content_type="application/json")
    assert res.status_code == 400 and [e["index"] for e in res.json()["errors"]] == [0]
    # 2 つの画面や道具から同時に来て、先の確かめを 2 つとも通っても、島の命令の鎖を取った後の
    # 確かめで 1 つにする（#8634 の 2）。先の確かめだけを「列は空」と答えさせて確かめる
    real, calls = api._waits_already, []

    def first_look_misses(pending, once):
        calls.append(once)
        return False if len(calls) == 1 else real(pending, once)

    monkeypatch.setattr(api, "_waits_already", first_look_misses)
    late = add("open_stock_exchange")
    assert late.status_code == 400 and len(calls) == 2
    monkeypatch.setattr(api, "_waits_already", real)
    assert len(client.get(url).json()["orders"]) == 3
    # ほかの命令は、同じ物を続けて足せる
    rename = {"name": "あたらしい国"}
    assert add("rename_island", rename).status_code == 200
    assert add("rename_island", rename).status_code == 200


def test_the_state_exchange_opens_by_order(client, world, switched_on):
    island = _market_island(client, world)
    url = f"/api/islands/{island.id}/orders"
    # 市場経済の島に、要らない許可の命令を「いま出せない命令」と並べない
    before = client.get(f"/api/islands/{island.id}/stocks").json()["policy"]
    assert before["open"]["ok"] and not any("許可は要りません" in n for n in before["notes"])
    assert "許可は要りません" not in client.get(f"/islands/{island.id}/stocks/").content.decode()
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
    # 上場する企業がまだない国営の取引所: お金が出ていくのは賃金だけで、閉じない事を言う
    html = client.get(f"/islands/{island.id}/stocks/").content.decode()
    assert "国営の取引所は、収入がなくても閉じません" in html
    # 手数料の収入に合わせて少ない人数で動く取引所の説明は、銀行の文ではなく取引所の文
    run_turn(world.id)
    venue = island.facilities.get(kind=get_game().config.get("stocks.facility"))
    assert venue.status == "trading"
    assert display.message("status_trading") == "株の売り買いの手数料に合わせて操業"


def test_revoke_license_text_says_revoke():
    """許可の取り消しの命令の列の文は「名前: 取り消し」。英語では命令を消す Cancel ではなく Revoke
    （ChatGPT の画面の試しの気づき、ネオン #8652）。"""
    from django.utils import translation

    revoke = {"revoke": True}
    assert display.describe_order("grant_exchange_license", revoke).endswith(": 取り消し")
    assert not display.describe_order("grant_exchange_license", {}).endswith("取り消し")
    with translation.override("en"):
        assert display.describe_order("grant_exchange_license", revoke).endswith(": Revoke")
