"""2026-12-06 ChatGPT（Codex）の Steam 版の試し遊びで見つけた表示の誤り（/mnt/project-files/steam/
chatgpt-playtest-20261206.md の No.15・17・19・21・35）。本体の表示なのでブラウザ版にも効く。"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core import stops
from hakoniwa_core.state import Facility
from server.game import get_game
from server.web import chain, reports
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def test_town_number_points_to_the_tile_api(client, world):
    """No.15: 町（住まい）の番号で施設の API を読むと、ただの 404 ではなくマスの API を教える。"""
    island = _own_island(client)
    town = island.facilities.filter(kind=fac.housing_kind(get_game().config)).first()
    res = client.get(f"/api/islands/{island.id}/facilities/{town.number}")
    assert res.status_code == 404
    data = res.json()
    assert data["error"] == "town_has_no_facility_page"
    assert data["url"] == f"/api/islands/{island.id}/tiles/{town.x},{town.y}"
    assert client.get(f"/api/islands/{island.id}/facilities/99999").status_code == 404


def test_town_shop_is_logged_at_its_town():
    """No.17・19: 町の中の店は、ログでも負の座標でなく町のマスで知らせる。"""
    shop = Facility(id=7, kind="shop", x=-23, y=-23, owner="private")
    shop.ext[fac.SITE] = [4, 5]
    assert fac.where(shop) == {"facility": "shop", "x": 4, "y": 5}
    plain = Facility(id=8, kind="farm", x=2, y=3, owner="state")
    assert fac.where(plain) == {"facility": "farm", "x": 2, "y": 3}


def test_chain_counts_only_real_stops(client, world):
    """No.21: 産業の鎖の「止まり」は稼働 0 だけ。落として動いている施設は別に数える。"""
    island = _own_island(client)
    housing = fac.housing_kind(get_game().config)
    rows = island.facilities.filter(built=True).exclude(kind=housing).order_by("number")
    kinds = [r.kind for r in rows]
    kind = next(k for k in kinds if kinds.count(k) >= 2)
    farms = list(rows.filter(kind=kind)[:2])
    farms[0].operating_rate, farms[0].status = 0, stops.POWER
    farms[1].operating_rate, farms[1].status = 790, stops.POWER
    for row in farms:
        row.save()
    data = chain.chain_view(island, {}, "", mine=True)
    makers = [k for g in data["tiers"] for good in g["goods"] for k in good["makers"]]
    counted = next(k for k in makers if k["kind"] == kind)
    assert counted["stopped"] == 1 and counted["slowed"] == 1


def test_public_works_and_bilateral_contracts_have_their_own_names():
    """No.35: 国内の土木業者への代金を「二国間契約の代金」と書かない（仕訳の名を分けた）。"""
    from hakoniwa_core.modules.infrastructure import contracts

    assert contracts.WORKS_JOURNAL == "works_contract"
    assert reports.flow_name("out", "works_contract") == "公共事業の請負の代金"
    assert reports.flow_name("out", "contract") == "二国間契約の代金"
