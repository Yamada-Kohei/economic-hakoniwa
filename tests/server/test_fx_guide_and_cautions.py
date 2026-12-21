"""為替のタブの頭の融通の残りと介入の欄の目安（UI-80）、為替の手引き（W-252。UI-91）、軽く動かすと
戻らない命令の注意（W-255。UI-92）。"""

from __future__ import annotations

import pytest

from server.game import get_game
from server.web import display
from server.world import models as m
from tests.server.test_trade import _trading_world

pytestmark = pytest.mark.django_db


def test_fx_api_has_market_amounts_and_swap_room(client, world):
    own, second, _ = _trading_world(client)
    # 板寄せの後に、中央銀行の注文を除いた売りと買いの量が統計に残る（0 は書かず、記録したターン
    # には fx.book が 1）
    names = set(own.stats.values_list("name", flat=True))
    assert "fx.book" in names

    data = client.get(f"/api/islands/{own.id}/fx").json()
    [rate] = data["rates"]
    assert rate["offered"] is not None and rate["wanted"] is not None
    swaps = data["swaps"]
    assert {"limit", "lent_total", "borrowed_change", "lent_change"} <= set(swaps)
    assert (swaps["limit"] is None) == (swaps["room"] is None)
    if swaps["room"] is not None:  # 限度額は借りを引く前の枠そのもの（掲示板 t/25 #157）
        assert swaps["room"] == max(0, swaps["limit"] - swaps["borrowed"])
    assert swaps["borrowed_change"] is not None  # 前のターンの記録がある
    [currency] = data["policy"]["currencies"]
    assert currency["id"] == second.id
    assert currency["offered"] == rate["offered"] and currency["wanted"] == rate["wanted"]
    if swaps["room"] is not None:
        expected = swaps["room"] * 10000 // round(rate["rate"] * 10000)
        assert abs(currency["swap_room"] - expected) <= 1

    client.logout()
    data = client.get(f"/api/islands/{own.id}/fx").json()
    assert "offered" in data["rates"][0] and "swaps" not in data


def test_fx_page_shows_swap_room_and_checks_empty_markets(client, world):
    own, second, _ = _trading_world(client)
    html = client.get(f"/islands/{own.id}/fx/").content.decode()
    assert 'id="swap-room"' in html and "借りられる限度額" in html
    assert html.index('id="swap-room"') < html.index('id="rates"')  # タブの頭
    assert "data-market-check" in html and f'value="{second.id}" data-offered=' in html
    assert "前のターンに売りに出ていた量" in html
    assert display.ORDER_CAUTIONS["set_fx_intervention"] in html
    assert 'href="/help/fx/"' in html
    # 金融のページからも融通の残りへ
    html = client.get(f"/islands/{own.id}/finance/").content.decode()
    assert f'href="/islands/{own.id}/fx/#swap-room"' in html
    client.logout()
    html = client.get(f"/islands/{own.id}/fx/").content.decode()
    assert 'id="swap-room"' not in html


def test_swap_limit_stays_the_quota_when_borrowing_is_over_it(client, world, monkeypatch):
    """掲示板 t/25 #157: 借りが枠を超えた国（自国の通貨が安くなって借りの値打ちが膨らんだ、GDP が
    減った）でも、借りられる限度額は年の GDP × fx.swap_quota で、借りと同じ額に出さない（まだ借り
    られる額は 0）。借りの再編（FX-92）で枠を絞っている年は、絞った額と割合を出す。"""
    own, second, _ = _trading_world(client)
    c = second.id  # 圏の決済通貨（圏を作った国の通貨）
    own.economy = {**own.economy, "gdp_history": [1_000_000] * 12}  # 年の GDP 1,200 万
    trade = own.ext.setdefault("trade", {})
    trade["swap_owed"] = {str(c): {str(c): 50_000_000}}  # 枠（120 万）をはるかに超える借り
    trade.pop("swap_relief_left", None)
    own.save(update_fields=["economy", "ext"])

    swaps = client.get(f"/api/islands/{own.id}/fx").json()["swaps"]
    assert swaps["limit"] == 1_200_000 and swaps["quota"] == pytest.approx(10)
    assert swaps["borrowed"] > swaps["limit"] and swaps["room"] == 0
    html = client.get(f"/islands/{own.id}/fx/").content.decode()
    head = html[html.index('id="swap-room"') : html.index('id="rates"')]
    assert "1,200,000</span>" in head and "年の GDP の 10%" in head
    assert "限度額を上回っています" in head  # 上回るわけの注記（ネオンの見直し #9497）

    # 借りの再編を受けて枠を絞っている年（既定の guard_share は 1 なので、試験では 4 分の 1 に
    # する。割合の端数 2.5% を丸めずに出す）。借りを枠の内側に戻し、計算の中身の残り（quota_room）
    # が画面の限度額と同じ枠を使うことも確かめる
    trade["swap_relief_left"] = 2
    trade["swap_owed"] = {str(c): {str(c): 100_000}}
    own.save(update_fields=["ext"])
    monkeypatch.setitem(get_game().config.raw["fx"]["swap_relief"], "guard_share", 0.25)
    swaps = client.get(f"/api/islands/{own.id}/fx").json()["swaps"]
    assert swaps["limit"] == 300_000 and swaps["quota"] == pytest.approx(2.5)
    assert 0 < swaps["room"] == swaps["limit"] - swaps["borrowed"]
    html = client.get(f"/islands/{own.id}/fx/").content.decode()
    head = html[html.index('id="swap-room"') : html.index('id="rates"')]
    assert "300,000</span>" in head and "年の GDP の 2.5%" in head
    assert "限度額を上回っています" not in head


def test_fx_guide_page_points_at_the_new_parts(client, world):
    """為替の手引き（/help/fx/。中身は tests/server/test_help_fx.py）が、為替の画面の頭の融通の残り
    と介入の欄の売り買いの量を指す。為替の画面の「この画面の手引き」もこのページ。"""
    html = client.get("/help/fx/").content.decode()
    assert "中央銀行どうしの融通の残り" in html and "前のターンに売りに出ていた量" in html
    island = m.Island.objects.order_by("id").first()
    assert 'href="/help/fx/"' in client.get(f"/islands/{island.id}/fx/").content.decode()


def test_careful_orders_in_order_defs_and_guide(client, world):
    # 手引きの「軽く動かさないほうがいい数値」は入門にあり、詳しい仕組みの目次からも開ける
    assert 'id="careful"' in client.get("/help/start/").content.decode()
    assert 'href="/help/start/#careful"' in client.get("/help/").content.decode()
    defs = client.get("/api/defs").json()["orders"]
    assert defs["set_labor_policy"]["caution"] == display.ORDER_CAUTIONS["set_labor_policy"]
    assert "caution" not in defs["build"]
    order_defs = client.get("/api/defs/orders").json()["orders"]
    assert "一度上がると下がらない" in order_defs["set_labor_policy"]["caution"]
