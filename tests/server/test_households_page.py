"""家計のページ（W-346・UI-120）: 家計の使う額の予定と使った額、品目ごとの取り置いた額・使った額・
預金に戻した額・指値の範囲・買えなかったわけ。中身は持ち主だけ。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy import retail
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import display, reports
from tests.server.test_phase1 import _login, _own_island
from tests.server.test_reports import _market, _stats

pytestmark = pytest.mark.django_db


def _households(island, planned: int = 1000) -> str:
    """ターン 4 の家計の記録: 食品に 600 取り置いて 450 使い（指値 90〜120）、小売りは直売・屋台の
    分で取り置きより多く払った。小売りの品目の名前を返す。"""
    shop = retail.good_of(get_game().config)
    _market(island)
    MarketRecord.objects.filter(island=island, turn=4, good="food").update(
        buyers={"household": [2000, 1500, 200], "state": [500, 500, 0]}
    )
    _stats(
        island,
        4,
        {
            "households.planned": planned,
            "households.budget": 700,
            "households.power": 100,
            "households.housing": 50,
            "households.reserved.food": 600,
            "households.spent.food": 450,
            "households.limit_low.food": 90,
            "households.limit_high.food": 120,
            f"households.reserved.{shop}": 80,
            f"households.spent.{shop}": 120,
        },
    )
    return shop


def test_the_owner_sees_planned_spent_and_why_goods_could_not_be_bought(client, world):
    island = _own_island(client)
    shop = _households(island)
    page = client.get(f"/islands/{island.id}/households/")
    assert page.status_code == 200
    view = page.context["households"]
    summary = {r["label"]: r["text"] for r in view["summary"]}
    currency = page.context["currency"]
    money = lambda amount: display.money_text(amount, currency)  # noqa: E731
    assert summary["使う額の予定"] == money(1000)
    assert summary["電気に払った額"] == money(100)
    assert summary["小売りの代金に払った額"] == money(120)
    assert summary["品物とサービスの予算"] == money(700)
    assert summary["品物とサービスの注文に取り置いた額"] == money(600)  # 小売りは入れない
    assert summary["品物とサービスに使った額"] == money(450)
    assert summary["使わずに預金に戻した額"] == money(150)
    # 1000 − 電気 100 − 小売り 120 − 品物とサービス 450
    assert summary["予定より使わずに預金に残した額"] == money(330)
    assert summary["住宅の資材に払った額（予定の外）"] == money(50)
    rows = {r["good"]: r for r in view["rows"]}
    food = rows["food"]
    amounts = (food["reserved"], food["spent"], food["returned"])
    assert amounts == (money(600), money(450), money(150))
    low, high = display.price_text("food", 90, currency), display.price_text("food", 120, currency)
    assert food["limits"] == f"{low}〜{high}"
    assert food["price"] == display.price_text("food", 110, currency)
    # 家計の行だけ（国営の施設の買いは入れない）。買えなかった 500 を 200 と 300 に分ける
    assert food["ordered"] == display.amount(2000, "food")
    assert food["bought"] == display.amount(1500, "food")
    assert food["short"] == display.amount(200, "food")
    assert food["below"] == display.amount(300, "food")
    # 小売りは店で買えなかった分を直売・屋台で買うので、預金に戻した額を出さない
    assert rows[shop]["retail"] and rows[shop]["returned"] is None
    assert rows[shop]["ordered"] is None  # 市場の記録のない品目の量の欄は空
    html = page.content.decode()
    assert "品目ごとの買い物" in html
    # 小売りの行の「預金に戻した額」は - で、表の下の注にわけを書く（ネオンの見直し #9571 の 4）
    retail_row = html.split(f'/market/{shop}/"')[1].split("</tr>")[0]
    assert '<td class="num">-</td>' in retail_row
    assert "小売りの「預金に戻した額」は出しません" in html
    assert f'href="/islands/{island.id}/market/food/"' in html
    # API も同じ中身
    data = client.get(f"/api/islands/{island.id}/households").json()
    assert data["stats_turn"] == 4
    assert {r["good"] for r in data["rows"]} == {"food", shop}


def test_goods_nobody_sells_show_what_the_household_wanted(client, world):
    """W-374: 誰も売っていない品目は、家計が注文を出さないので取り置きも支払いも無い。買いたかった量
    （注文に出さなかった量）だけの行を出す。売りが足りずに出さなかった分も同じ欄に出す。"""
    island = _own_island(client)
    _households(island)
    MarketRecord.objects.filter(island=island, turn=4, good="food").update(
        buyers={"household": [2000, 1500, 200, 700], "state": [500, 500, 0, 0]}
    )
    for good, buyers in (
        ("clothing", {"household": [0, 0, 0, 900]}),
        ("steel", {"state": [0, 0, 0, 400]}),  # 家計の買いではない
    ):
        MarketRecord.objects.create(
            island=island,
            turn=4,
            good=good,
            price=50,
            volume=0,
            demand=900,
            supply=0,
            buyers=buyers,
        )
    page = client.get(f"/islands/{island.id}/households/")
    rows = {r["good"]: r for r in page.context["households"]["rows"]}
    assert rows["food"]["unordered"] == display.amount(700, "food")
    clothing = rows["clothing"]
    assert clothing["unordered"] == display.amount(900, "clothing")
    assert clothing["ordered"] == clothing["bought"] == 0 and clothing["limits"] == ""
    assert "steel" not in rows
    row = (
        page.content.decode().split(f'/islands/{island.id}/market/clothing/"')[1].split("</tr>")[0]
    )
    assert f">{display.quantity_text(clothing['unordered'])}<" in row


def test_spending_beyond_the_plan_is_shown_as_drawn_from_savings(client, world):
    island = _own_island(client)
    _households(island, planned=500)
    page = client.get(f"/islands/{island.id}/households/")
    summary = {r["label"]: r["text"] for r in page.context["households"]["summary"]}
    # 500 − 100 − 120 − 450 = −170（飢えて預金を崩したときなど）
    assert summary["予定を超えて使った額（預金から）"] == display.money_text(
        170, page.context["currency"]
    )


def test_only_the_owner_sees_the_household_page(client, world):
    island = _own_island(client)
    _households(island)
    economy = client.get(f"/islands/{island.id}/economy/").content.decode()
    assert f'href="/islands/{island.id}/households/"' in economy  # 経済の入口のタブ
    _login(client, "other")
    page = client.get(f"/islands/{island.id}/households/")
    assert page.status_code == 200
    assert "households" not in page.context
    assert "家計の買い物の中身は、島の持ち主だけが見られます。" in page.content.decode()
    assert client.get(f"/api/islands/{island.id}/households").status_code == 403
    economy = client.get(f"/islands/{island.id}/economy/").content.decode()
    assert f'href="/islands/{island.id}/households/"' not in economy
    # 統計の系列も持ち主だけ（家計の支え合いは今までどおり誰にでも）
    for name in (
        "households.planned",
        "households.budget",
        "households.power",
        "households.housing",
        "households.reserved.food",
        "households.spent.food",
        "households.limit_low.food",
        "households.limit_high.food",
    ):
        assert reports.visible(name, mine=True) and not reports.visible(name, mine=False), name
    assert reports.visible("households.support", mine=False)


def test_household_statistics_have_names_but_limits_stay_internal(world):
    for name in ("households.planned", "households.budget", "households.power"):
        assert reports.stat_label(name)[1] == "money"
    label, unit = reports.stat_label("households.spent.food")
    assert label.startswith("家計が使った額・") and unit == "money"
    # 指値は 1 単位あたりの値段で、統計の表の書き方（見せる単位に直さない）に合わないので名前を
    # 付けず、統計を選ぶ欄に出さない
    assert reports.stat_label("households.limit_low.food")[0] == "households.limit_low.food"


def test_turns_before_the_records_say_there_is_nothing_yet(client, world):
    island = _own_island(client)
    _market(island)
    page = client.get(f"/islands/{island.id}/households/")
    assert page.context["households"] == {"summary": [], "rows": []}
    assert "家計の記録はまだありません。" in page.content.decode()


def test_old_buyer_records_and_single_limits_read_safely(client, world):
    """ネオンの見直し #9573 の 2: 買い手の記録が分けを残す前の 2 要素のターン（[注文, 約定]）は、
    「品物が足りなかった」「指値が届かなかった」を None（画面は -）で読む。指値の上限と下限が同じ
    品目は 1 つの値段で、買えなかった分の無い品目（指値の記録が無い）は空で出す。"""
    island = _own_island(client)
    _households(island)
    MarketRecord.objects.filter(island=island, turn=4, good="food").update(
        buyers={"household": [2000, 1500], "state": [500, 500, 0]}
    )
    MarketRecord.objects.create(
        island=island,
        turn=4,
        good="grain",
        price=50,
        volume=1000,
        demand=1000,
        supply=1200,
        buyers={"household": [1000, 1000, 0]},
    )
    _stats(
        island,
        4,
        {
            "households.reserved.grain": 300,
            "households.spent.grain": 250,
            "households.limit_low.clothing": 70,
            "households.limit_high.clothing": 70,
            "households.reserved.clothing": 140,
            "households.spent.clothing": 0,
        },
    )
    page = client.get(f"/islands/{island.id}/households/")
    rows = {r["good"]: r for r in page.context["households"]["rows"]}
    food = rows["food"]
    assert food["ordered"] == display.amount(2000, "food")
    assert food["bought"] == display.amount(1500, "food")
    assert food["short"] is None and food["below"] is None and food["unordered"] is None
    currency = page.context["currency"]
    assert rows["clothing"]["limits"] == display.price_text("clothing", 70, currency)
    assert rows["grain"]["limits"] == ""
    assert rows["grain"]["short"] == display.amount(0, "grain")
    html = page.content.decode()
    food_row = html.split(f'/islands/{island.id}/market/food/"')[1].split("</tr>")[0]
    # 品物が足りなかった・指値が届かなかった・注文に出さなかった量
    assert food_row.count('<td class="num">-</td>') == 3
    data = client.get(f"/api/islands/{island.id}/households").json()
    api = {r["good"]: r for r in data["rows"]}
    assert api["food"]["short"] is None and api["food"]["below"] is None
    assert api["clothing"]["limits"] == rows["clothing"]["limits"]
