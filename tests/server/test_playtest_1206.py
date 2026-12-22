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


# --- 2 回目（ChatGPT が画面をマウスで操作。steam/chatgpt-playtest2-gui-20261206.md）


def test_crop_change_says_when_the_new_crop_comes():
    """No.5: 畑の作物を替える欄に、蒔いてから取れるまでのターン数と、少しずつ蒔き直すことを書く。
    「次のターンに替わり稼働率が半分」だけでは、初めの収穫が 1 年以上先と分からなかった。"""
    from server.web import facility_page

    defs = get_game().defs
    kind, now, other = next(
        (k, a, b)
        for k, d in defs.facilities.items()
        for a in d["recipes"]
        for b in d["recipes"]
        if fac.grow_turns(defs, k, a) > 0
        and fac.grow_turns(defs, k, b) > 0
        and fac.crop_of(defs, k, a) != fac.crop_of(defs, k, b)
    )
    info = {"recipe_choices": [{"recipe": other, "name": "x", "inputs": [], "outputs": []}]}
    form = facility_page._recipe_form(info, kind, now)
    turns = fac.grow_turns(defs, kind, other)
    assert form["choices"][0]["label"].endswith(f"蒔いてから {turns} ターンで初めて取れる")
    assert "一度には替えず" in form["hint"] and "蒔き直します" in form["hint"]
    assert f"約 {fac.grow_turns(defs, kind, now)} ターン" in form["hint"]
    # 畑でない施設は今までどおり
    plain = facility_page._recipe_form({"recipe_choices": []}, "school", "basic")
    assert "稼働率が半分" in plain["hint"]


def test_policy_says_whether_mobilization_is_possible(client, world):
    """No.6: 労働の動員は全体主義だけ。押す前に分かるよう、政策に出せるかを載せる。"""
    from server.web import display

    island = _own_island(client)
    island.regime = {**(island.regime or {}), "politics": "democracy"}
    assert display.policy_view(island)["can_mobilize"] is False
    island.regime = {**island.regime, "politics": "totalitarian"}
    assert display.policy_view(island)["can_mobilize"] is True


def test_build_check_warns_when_public_works_budget_is_short(client, world):
    """No.9: 国の工事は公共事業費の月割りで払う。足りない見込みなら建てる確かめで知らせる。"""
    from server.web import budget_guide
    from server.world.repository import load_island

    island = _own_island(client)
    url = f"/api/islands/{island.id}/orders/check"
    free = island.tiles.filter(terrain="plain", population=0).exclude(
        x__in=[f.x for f in island.facilities.all()]
    )
    tile = min(free, key=lambda t: abs(t.x - island.capital_x) + abs(t.y - island.capital_y))
    body = {"kind": "build", "payload": {"facility": "farm", "x": tile.x, "y": tile.y}}
    _, new = budget_guide.works_month(load_island(island), "farm")
    assert new > 0
    island.policy = {**(island.policy or {}), "budget": {"construction": 0}}
    island.save()
    data = client.post(url, body, content_type="application/json").json()
    short = [n for n in data["notes"] if "公共事業費" in n]
    assert load_island(island).has_economy and short, data["notes"]
    island.policy = {**island.policy, "budget": {"construction": 10**15}}
    island.save()
    data = client.post(url, body, content_type="application/json").json()
    assert not [n for n in data["notes"] if "公共事業費" in n]


def test_plan_table_shows_the_goal_it_measured(client, world):
    """No.11: 達成率の横に出す目標は、達成率を測った目標（今月）。来月の目標は別の列に。前は来月の
    目標の横に今月の達成率が出て、目標 3,711・実績 3,720 で 106% と食い違って見えた。"""
    from server.turns.services import run_turn
    from tests.server.test_phase3_4 import _own

    island = _own(client, "planned")
    run_turn(force=True)  # 目標を立てた次のターンに達成率が出る
    data = client.get(f"/api/islands/{island.id}/plan").json()
    rows = [r for r in data["rows"] if r["achieved"] is not None and r["goal"] and r["made"]]
    assert rows
    for r in rows:
        # 目標と作った量は小数第1位に丸めて出すので、その丸めの幅だけ許す（目標が 20 トンほどで
        # 達成率が 800% を超える財では、丸めだけで 2 ポイントほどずれる）
        low = (r["made"] - 0.05) / (r["goal"] + 0.05) * 100
        high = (r["made"] + 0.05) / (r["goal"] - 0.05) * 100
        assert low - 0.6 <= r["achieved"] <= high + 0.6, r
        assert "next_goal" in r
    html = client.get(f"/islands/{island.id}/plan/").content.decode()
    assert "次のターンの目標" in html


def test_trade_line_explains_the_merchant_gap():
    """No.10: 計画経済で商人に払った額が輸入より大きいのは、公定価格との差を政府が払った分。"""
    from server.web import overview

    stats = {
        "trade.exports": 0.0,
        "trade.imports": 15_183_035.0,
        "trade.merchant": 21_013_931.0,
        "trade.merchant_gap": 5_830_896.0,
    }
    brief = overview.trade_brief(stats, "Ng")
    assert "公定価格との差を政府が払った" in brief["text"] and "5,830,896" in brief["text"]
    del stats["trade.merchant_gap"]
    assert "公定価格" not in overview.trade_brief(stats, "Ng")["text"]
