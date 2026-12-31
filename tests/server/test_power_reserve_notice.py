"""発電所の燃料を国の倉庫の備蓄だけで賄っている国への、停電の前の注意（UI-139、台帳 W-484）。

備蓄の放出（MK-39）が続く間は市場に品不足が出ないので、発電所の燃料が細った時の知らせ（UI-87）も
商社の輸入も始まらない。備蓄が尽きた後に、電気がいっぺんに止まる。
"""

from __future__ import annotations

import pytest
from django.utils.translation import override

from hakoniwa_core.trade import KEY, contracts, traders
from server.accounts import keys
from server.economy.models import MarketRecord
from server.web import power_why
from server.world import models as m
from tests.server.test_home_todo import _mcp, _summary
from tests.server.test_power_why import (  # noqa: F401
    TURN,
    X,
    _bloc,
    _market,
    _plant,
    _town,
    _trader,
    _warehouse,
    land,
)

pytestmark = pytest.mark.django_db

USE = 50_000  # 倉庫から 1 か月に売れる石炭（1000 分の 1 単位）
CAUSE = "発電所の石炭は、国の倉庫の備蓄を取り崩して足りています。"
JOIN = (
    "どの貿易圏にも入っていないので、市場では輸入できません。貿易圏に入るか、"
    "「二国間契約の申し込み」で石炭を輸入します。"
)


def _sales(island, **sold) -> None:
    """前のターンに島の市場で売れた石炭（売り手の別 → 量）。"""
    _market(island, "coal", sum(sold.values()), sum(sold.values()))
    records = MarketRecord.objects.filter(island=island, turn=TURN, good="coal")
    records.update(sellers={group: [qty, qty] for group, qty in sold.items()})


def _supplied(island, qty, **fields) -> None:
    """石炭が毎月 qty 届く、結んである契約。"""
    row = {"id": 1, "buyer": island.id, "seller": 0, "good": "coal", "qty": qty}
    row |= {"state": contracts.ACTIVE, "start": 3, "end": None, **fields}
    ext = island.world.ext
    island.world.ext = {**ext, KEY: {**ext[KEY], "contracts": [row]}}
    island.world.save(update_fields=["ext"])


@pytest.fixture
def drawing(land):  # noqa: F811
    """発電所の石炭を国の倉庫の放出だけで賄い、倉庫に 6 か月分ある、貿易圏の外の国。"""
    _plant(land, X, 10, 1, 1)
    _town(land, X + 1, 10, 1)
    _sales(land, warehouse=USE)
    _warehouse(land, "coal", 6 * USE)
    _bloc(land, member=False)
    return land


def test_told_how_many_months_the_reserve_will_last(drawing):
    alert = power_why.reserve(drawing, {})
    assert alert.text == f"{CAUSE}備蓄はあと約 6 か月分です。{JOIN}"
    assert (alert.url, alert.link) == (
        f"/islands/{drawing.id}/trade/blocs/#other-blocs",
        "貿易圏のタブへ",
    )
    _warehouse(drawing, "coal", USE // 2)
    assert power_why.reserve(drawing, {}).text == f"{CAUSE}備蓄はあと 1 か月分もありません。{JOIN}"
    # 1 年分あるうちは出さない
    _warehouse(drawing, "coal", 12 * USE - 1)
    assert "あと約 11 か月分です" in power_why.reserve(drawing, {}).text
    _warehouse(drawing, "coal", 12 * USE)
    assert power_why.reserve(drawing, {}) is None


def test_quiet_while_the_fuel_comes_from_somewhere_else(drawing):
    """燃料の半分がほかの売り手か契約の荷で来ていれば、備蓄の取り崩しは支えでない。"""
    _sales(drawing, warehouse=USE, private=USE)
    assert power_why.reserve(drawing, {}) is None
    _sales(drawing, warehouse=USE, private=USE // 2)
    assert "あと約 6 か月分です" in power_why.reserve(drawing, {}).text
    _sales(drawing, warehouse=USE)
    for qty in (USE, USE // 2):  # 倉庫から売れた分の全部か半分が、毎月届く
        _supplied(drawing, qty)
        assert power_why.reserve(drawing, {}) is None, qty
    _supplied(drawing, USE, short=USE // 2 + 1)  # 結んだ量の半分も届いていない
    assert "あと約 11 か月分です" in power_why.reserve(drawing, {}).text
    for fields in ({"state": contracts.ENDED}, {"end": TURN + 1}, {"good": "grain"}, {"buyer": 0}):
        _supplied(drawing, USE, **fields)
        assert "あと約 6 か月分です" in power_why.reserve(drawing, {}).text, fields


def test_state_plants_take_their_coal_straight_from_the_warehouse(drawing):
    """国営の発電所は、国の倉庫の石炭を市場を通さずに使う（市場の記録には出ない）。"""
    MarketRecord.objects.filter(island=drawing).delete()
    assert power_why.reserve(drawing, {}) is None
    used = {"warehouse.to_state.coal": USE / 1000}
    assert "あと約 6 か月分です" in power_why.reserve(drawing, used).text
    # 倉庫が市場で買い戻していれば、減るのは差の分だけ
    _sales(drawing, private=USE)
    records = MarketRecord.objects.filter(island=drawing, good="coal")
    records.update(buyers={"warehouse": [USE, USE, 0, 0]})
    assert power_why.reserve(drawing, used) is None
    records.update(volume=USE // 10, buyers={"warehouse": [USE // 10, USE // 10, 0, 0]})
    assert "あと約 6 か月分です" in power_why.reserve(drawing, used).text


def test_quiet_without_a_plant_that_burns_it(drawing, monkeypatch):
    drawing.facilities.filter(kind="thermal_power_plant").update(built=False)
    assert power_why.reserve(drawing, {}) is None
    # 売り手の別を残す前の記録と、倉庫が売っていない月は、島を読まずに終わる
    monkeypatch.setattr(power_why, "load_island", None)  # 呼べば落ちる
    for sellers in ({}, {"private": [USE, USE]}):
        MarketRecord.objects.filter(island=drawing).update(sellers=sellers)
        assert power_why.reserve(drawing, {}) is None


def test_members_of_a_bloc_are_told_why_nothing_is_imported(drawing):
    _bloc(drawing, member=True)
    alert = power_why.reserve(drawing, {})
    assert alert.text.endswith("「二国間契約の申し込み」で石炭を輸入できます。")
    assert alert.url.endswith("/trade/contracts/#contracts")
    _trader(drawing, -51, "coal", dir=traders.IMPORT, m=1_000_000, why="money")
    alert = power_why.reserve(drawing, {})
    assert "石炭の輸入が足りません（払う決済通貨が足りない" in alert.text
    assert alert.url.endswith("/trade/")


def test_shown_on_every_screen_to_the_owner_only(client, drawing):
    alert = power_why.reserve(drawing, {})
    _, token = keys.issue(drawing.owner)
    data = _summary(token, drawing)
    assert alert.text in data["alerts"]
    [row] = [r for r in data["todo"] if r["text"] == alert.text]
    assert (row["kind"], row["url"], row["link_text"]) == ("fuel", alert.url, alert.link)
    assert _mcp(token, drawing)["alerts"] == data["alerts"]
    client.force_login(drawing.owner)
    assert alert.text in client.get(f"/islands/{drawing.id}/home/").content.decode()
    other = m.Island.objects.exclude(pk=drawing.pk).order_by("id").first()
    _, token = keys.issue(other.owner)
    assert not [x for x in _summary(token, drawing)["alerts"] if "備蓄" in x]


def test_the_notice_is_translated(drawing):
    for member in (False, True):
        _bloc(drawing, member=member)
        for left in (6 * USE, USE // 2):
            _warehouse(drawing, "coal", left)
            with override("en"):
                alert = power_why.reserve(drawing, {})
            assert (alert.text + alert.link).isascii(), alert.text
