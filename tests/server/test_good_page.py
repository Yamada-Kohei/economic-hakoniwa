"""品目のページ（UI-72・UI-73・W-247・W-263）: 1 品目に 1 ページ、上に見る所・下に打てる手の箱。"""

from __future__ import annotations

import pytest

from server.orders.models import Order
from tests.server.test_phase1 import _login, _own_island
from tests.server.test_reports import _market

pytestmark = pytest.mark.django_db


def test_every_good_has_a_page_and_unknown_goods_are_404(client, world):
    island = _own_island(client)
    _market(island)
    page = client.get(f"/islands/{island.id}/market/food/")
    assert page.status_code == 200
    html = page.content.decode()
    assert 'id="good-now"' in html and 'id="market-detail"' in html
    assert f'data-url="/api/islands/{island.id}/market/food"' in html
    # 記録の無い品目もページを持ち、無い欄は出さない
    empty = client.get(f"/islands/{island.id}/market/uranium_ore/").content.decode()
    assert "市場の記録・生産・在庫がありません" in empty
    assert client.get(f"/islands/{island.id}/market/no_such_good/").status_code == 404


def test_the_action_box_shows_orders_for_this_good_only(client, world):
    island = _own_island(client)
    _market(island)
    for seq, good in enumerate(("food", "grain")):
        Order.objects.create(
            island=island,
            seq=seq,
            kind="warehouse_trade",
            payload={"good": good, "side": "buy", "quantity": 1000, "price": 100},
        )
    Order.objects.create(
        island=island,
        seq=5,
        kind="warehouse_trade",
        payload={"good": "food", "side": "sell", "quantity": 1000, "price": 100},
        status="failed",
        executed_turn=3,
        reason="reason_unknown_order",
    )
    page = client.get(f"/islands/{island.id}/market/food/")
    orders = page.context["item"]["orders"]
    assert len(orders["pending"]) == 1 and "食品" in orders["pending"][0]
    assert [o["status"] for o in orders["recent"]] == ["failed"]
    assert orders["recent_turn"] == 3
    html = page.content.decode()
    assert 'class="panel action-box" id="actions"' in html
    assert "前のターンの結果" in html


def test_others_see_the_page_without_the_action_box_or_trades(client, world):
    island = _own_island(client)
    _market(island)
    _login(client, "other")
    page = client.get(f"/islands/{island.id}/market/food/")
    assert page.status_code == 200
    html = page.content.decode()
    assert 'id="actions"' not in html and 'data-slot="trades"' not in html
    assert "orders" not in page.context["item"]


def test_the_market_list_links_each_good_and_lists_unsettled_prices_apart(client, world):
    """W-263: 値段の種類（気配・持ち越し・未観測）は表の中から外し、表の下の別の欄に出す。"""
    island = _own_island(client)
    _market(island)
    page = client.get(f"/islands/{island.id}/market/")
    html = page.content.decode()
    assert f'href="/islands/{island.id}/market/food/"' in html
    assert 'id="market-detail"' not in html  # 推移は品目のページへ
    kinds = {r["good"]: r["price_kind"] for r in page.context["rows"]}
    table, below = html.split('id="unsettled"')
    listed = {g for g in kinds if f'<li data-good="{g}">' in below}
    assert listed == {g for g, k in kinds.items() if k != "trade"}
    assert "最後の約定" not in table


def test_links_from_chain_plan_and_trade_go_to_the_good_page(client, world):
    island = _own_island(client)
    _market(island)
    chain = client.get(f"/islands/{island.id}/chain/").content.decode()
    assert f'/islands/{island.id}/market/food/"' in chain
    assert "?good=" not in chain


def test_buyer_and_seller_groups_show_who_could_not_buy(client, world):
    """市場の記録の買い手と売り手の別（W-72・W-258）を、品目のページの持ち主の欄と市場の API に
    出す。買えなかった量は注文した量から買えた量を引いた分。ほかの国には出さない。"""
    from server.economy.models import MarketRecord

    island = _own_island(client)
    _market(island)
    MarketRecord.objects.filter(island=island, turn=4).update(
        buyers={"household": [2000, 1500], "state": [1000, 500]},
        sellers={"private": [2000, 2000]},
    )
    data = client.get(f"/api/islands/{island.id}/market/food").json()
    rows = {r["group"]: r for r in data["groups"]}
    assert [r["group"] for r in data["groups"]] == ["state", "private", "household"]
    assert rows["state"]["name"] == "国営の施設"
    assert rows["state"]["unfilled"] == rows["state"]["buy"] - rows["state"]["bought"] > 0
    assert rows["private"]["sell"] == rows["private"]["sold"] > 0
    assert rows["private"]["buy"] == 0
    html = client.get(f"/islands/{island.id}/market/food/").content.decode()
    assert 'data-slot="groups"' in html
    _login(client, "other")
    assert "groups" not in client.get(f"/api/islands/{island.id}/market/food").json()
    html = client.get(f"/islands/{island.id}/market/food/").content.decode()
    assert 'data-slot="groups"' not in html


def test_unmet_amount_is_not_shrunk_by_reserve_buys(client, world):
    """W-365: 国の倉庫の備蓄と発電所の燃料の備えの買いは、買いたかった量に入らず売買の量に入るので、
    「買えなかった量」は記録の量で出す（引き算では備えの買えた分だけ小さく出る）。量を残す前の記録は
    今までどおり引き算で出す。"""
    from server.economy.models import MarketRecord
    from server.web import display, reports

    island = _own_island(client)
    _market(island)

    def shown():
        [row] = [r for r in reports.market_table(island, {}, "") if r["good"] == "food"]
        return row["unmet"]

    row = MarketRecord.objects.filter(island=island, turn=4)
    row.update(demand=3000, volume=2000, unmet=None)
    before = shown()
    row.update(unmet=2500)  # 備えの買いが 1500 約定し、ほかの買い手は 500 しか買えなかった
    assert shown() == before * 2.5
    page = client.get(f"/islands/{island.id}/market/").content.decode()
    assert f'warning-cell">{display.quantity_text(shown())}<' in page
    latest = client.get(f"/api/islands/{island.id}/market/food").json()["latest"]
    assert latest["unmet"] == pytest.approx(shown(), abs=0.001)  # 品目の API にも同じ量を出す
    row.update(demand=3000, volume=4000)  # 備えの買いが多くても 0 にならない
    assert shown() == before * 2.5


def test_groups_split_what_could_not_be_bought_and_show_contract_buys(client, world):
    """W-346: 買えなかった量を「品物が足りなかった量」short と「指値が届かなかった量」below に
    分け（分けを残す前の記録は None）、輸出の契約の分の政府の買いを別の行にする。市場の前に契約の
    分として作り手から国の倉庫へ移した量も持ち主に出す。"""
    from server.economy.models import MarketRecord
    from tests.server.test_reports import _stats

    island = _own_island(client)
    _market(island)
    MarketRecord.objects.filter(island=island, turn=4).update(
        buyers={"household": [2000, 1500, 200], "contract": [1000, 400, 600], "state": [800, 0]},
        sellers={"private": [2000, 1900]},
    )
    _stats(island, 4, {"trade.contract_reserved.food": 3.0})
    data = client.get(f"/api/islands/{island.id}/market/food").json()
    rows = {r["group"]: r for r in data["groups"]}
    assert rows["household"]["unfilled"] == rows["household"]["short"] + rows["household"]["below"]
    assert rows["household"]["short"] < rows["household"]["below"]
    assert rows["contract"]["name"] == "国の倉庫（輸出の契約の分）"
    assert rows["contract"]["short"] == rows["contract"]["unfilled"] > 0
    assert rows["contract"]["below"] == 0
    assert rows["state"]["short"] is None and rows["state"]["below"] is None  # 前の形の記録
    assert data["contract_reserved"] > 0
    _login(client, "other")
    assert "contract_reserved" not in client.get(f"/api/islands/{island.id}/market/food").json()


def test_groups_show_what_was_not_ordered_and_add_up_to_the_unmet_amount(client, world):
    """W-374: 売りが足りずに注文に出さなかった量も、買い手の別に出す（誰も売っていない財も）。別
    ごとの合計と一覧の「買えなかった量」のつながりを groups_total に出し、合わないときは、一覧が
    数えない買いの分を apart に出す。残す前の記録は None。"""
    from server.economy.models import MarketRecord

    island = _own_island(client)
    _market(island)
    url = f"/api/islands/{island.id}/market/food"
    record = MarketRecord.objects.filter(island=island, turn=4)

    def shown(**fields):
        record.update(**fields)
        data = client.get(url).json()
        return {r["group"]: r for r in data["groups"]}, data["groups_total"], data["latest"]

    # 誰も売っていない: 注文は 1 つも無く、家計と国営の施設の買いたかった量だけがある
    buyers = {"household": [0, 0, 0, 3000], "state": [0, 0, 0, 1000]}
    rows, total, latest = shown(
        buyers=buyers, sellers={}, supply=0, volume=0, demand=4000, unmet=None
    )
    assert rows["household"]["buy"] == 0
    assert rows["household"]["unordered"] == 3 * rows["state"]["unordered"] > 0
    assert total["missing"] == total["unordered"] == total["unmet"] == latest["unmet"] > 0
    assert total["unfilled"] == total["apart"] == 0
    # 売りはあるが足りない: 買えなかった量と注文に出さなかった量を合わせて一覧の量になる
    buyers = {"household": [2000, 1500, 500, 3000]}
    rows, total, latest = shown(buyers=buyers, supply=1500, volume=1500, demand=5000, unmet=3500)
    assert rows["household"]["unfilled"] + rows["household"]["unordered"] == total["missing"]
    assert total["missing"] == total["unmet"] == latest["unmet"] and total["apart"] == 0
    # 一覧が数えない買い（国の倉庫の備蓄の買い足し）の買えなかった分は、差として出す
    buyers = {"household": [2000, 1500, 500, 3000], "warehouse": [800, 300, 500, 0]}
    rows, total, latest = shown(buyers=buyers)
    assert total["apart"] == rows["warehouse"]["unfilled"] > 0
    assert total["missing"] == pytest.approx(total["unmet"] + total["apart"])
    # 残す前の記録
    rows, total, _ = shown(buyers={"household": [2000, 1500, 500]})
    assert rows["household"]["unordered"] is None and total is None
    _login(client, "other")
    assert "groups_total" not in client.get(url).json()


def test_contract_reserve_of_a_turn_without_its_market_shows_in_the_market_now(client, world):
    """ネオンの見直し #9571 の 1: 作り手の余りが全部輸出の契約の分に回って、統計の最後のターンに
    その財の市場の記録が無いとき、品目のページの「今の市場」には市場の一覧と同じ統計の最後のターンの
    契約の分を出す。買い手と売り手の別の下の契約の分（API の contract_reserved）は、その表と同じ
    この財の最後の市場の記録のターンの分（ここではターン 4 で、契約の分は無い）。"""
    from tests.server.test_reports import _stats

    island = _own_island(client)
    _market(island)  # 食品の市場の記録はターン 3・4
    _stats(island, 5, {"gdp": 1.0, "trade.contract_reserved.food": 3000.0})
    page = client.get(f"/islands/{island.id}/market/food/")
    assert page.context["item"]["row"]["contract"] > 0
    now = page.content.decode().split('id="good-now"')[1].split("</section>")[0]
    assert "輸出の契約へ（市場の前）" in now
    data = client.get(f"/api/islands/{island.id}/market/food").json()
    assert data["latest"]["turn"] == 4
    assert data["contract_reserved"] == 0
    _login(client, "other")
    html = client.get(f"/islands/{island.id}/market/food/").content.decode()
    assert "輸出の契約へ（市場の前）" not in html
