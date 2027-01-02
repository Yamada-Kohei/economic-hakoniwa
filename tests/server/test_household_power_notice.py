"""家計が電気料金を払えないときの知らせ（UI-89）: 発電が売れ残っているのに家計が払えないときは
「電力が足りていません」でなく「家計が電気料金を払えない」と打てる手を出す。発電を使い切った分だけ
「電力が足りていません」。島の画面・国の要約（JSON・MCP）で同じ中身。

前は LAN の世界 8003 の島3 で、発電が余り燃料も何百か月分あるのに「発電所の燃料と、送電線で
つながっている範囲を確かめます」と出ていた（2026-11-12）。"""

from __future__ import annotations

import json

import pytest

from server.accounts import keys
from server.game import get_game
from server.web import overview
from tests.server.test_ai_players import _keyed, _players, _set_turn, _tool
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

# 島3 に似た値: 発電の 6 割が売れ残り、家計は要る電気の 56% を払えない
UNPAID = {
    "power.capacity": 1000.0,
    "power.used": 400.0,
    "power.demand": 1000.0,
    "power.shortage": 0.6,
    "power.short_supply": 0.0,
    "power.household_unaffordable": 0.56,
    "power.household.general": 0.44,
    "power.household.jobless": 0.2,
    "power.household.owners": 1.0,
}


def test_unpaid_bills_are_told_apart_from_a_power_shortage():
    texts = [a.text for a in overview.power_alerts(UNPAID)]
    assert len(texts) == 1 and "電力が足りていません" not in texts[0]
    assert texts[0].startswith("家計が電気料金を払えず、要る電気の 56.0% を使えていません")
    assert "発電は 60.0% 売れ残っています" in texts[0]
    assert "一番使えていないのは失業者で、届いたのは要る量の 20.0%" in texts[0]
    assert "公共料金の上限" in texts[0]
    planned = overview.power_alerts(UNPAID, planned=True)[0].text
    assert "電気の公定価格を下げる" in planned and "公共料金の上限" not in planned
    # 発電が足りない分は電力不足（power.shortage ではなく power.short_supply で）
    short = [a.text for a in overview.power_alerts({**UNPAID, "power.short_supply": 0.25})]
    assert short[0] == "電力が足りていません（不足率 25.0%）" and len(short) == 2
    # 知らせの線より小さい払えなさは出さない
    assert overview.power_alerts({**UNPAID, "power.household_unaffordable": 0.01}) == []


def test_screens_show_only_the_power_that_generation_could_not_supply(client, world):
    """国勢・経済の画面の上の値とグラフ・主な変化の「電力の不足率」は、発電が足りずに届かなかった割合。
    控えた分と払えない分も入る power.shortage は、名前を分けて統計を選ぶ欄にだけ出す。"""
    (alice, _, _), (a, _, _) = _players(world)
    a.stats.all().delete()
    _stats(a, 1, {**UNPAID, "power.shortage": 0.1})
    _stats(a, 2, UNPAID)
    _set_turn(world, 2)
    data = client.get(f"/api/islands/{a.id}/economy/overview").json()
    for part in (data["tiles"], data["summary"]):
        assert part["stats"]["power.short_supply"] == 0
        assert part["labels"]["power.short_supply"] == "電力の不足率"
        assert "power.shortage" not in part["stats"]
    charts = [c["names"] for c in data["charts"] if any(n.startswith("power.") for n in c["names"])]
    assert charts == [["power.short_supply", "power.household_unaffordable"]]
    choices = {c["name"]: c["label"] for c in data["choices"]}
    assert "使わなかった割合" in choices["power.shortage"]
    # 控えた分だけが 10% から 60% に増えても、主な変化には出さない。本当の不足が増えたら出す
    _, token = keys.issue(alice)
    ai = _keyed(token)
    assert ai.get(f"/api/islands/{a.id}/summary").json()["notable_changes"] == []
    _stats(a, 3, {**UNPAID, "power.short_supply": 0.25})
    _set_turn(world, 3)
    rows = ai.get(f"/api/islands/{a.id}/summary").json()["notable_changes"]
    assert [(r["label"], r["before"], r["now"]) for r in rows] == [("電力の不足率", "0%", "25%")]


def test_turns_before_the_statistic_fall_back_to_the_old_rate(client, world):
    """power.short_supply を残していない前の版で進んだターンは、そのころの不足率を出す。"""
    _, (a, _, _) = _players(world)
    a.stats.all().delete()
    _stats(a, 1, {"power.shortage": 0.3})
    _set_turn(world, 1)
    data = client.get(f"/api/islands/{a.id}/economy/overview").json()
    assert data["tiles"]["stats"]["power.short_supply"] == 0.3
    alerts = client.get(f"/api/islands/{a.id}/summary").json()["alerts"]
    assert "電力が足りていません（不足率 30.0%）" in alerts


def test_summary_page_and_mcp_show_the_same_power_notice(client, world):
    (alice, _, _), (a, _, _) = _players(world)
    a.stats.all().delete()
    _stats(a, 1, UNPAID)
    _set_turn(world, 1)
    _, token = keys.issue(alice)
    data = _keyed(token).get(f"/api/islands/{a.id}/summary").json()
    told = [x for x in data["alerts"] if x.startswith("家計が電気料金を払えず")]
    assert len(told) == 1
    assert not any(x.startswith("電力が足りていません") for x in data["alerts"])
    steps = [s for s in data["next_steps"] if s["key"].startswith("power")]
    assert [s["key"] for s in steps] == ["power_bill"]
    assert steps[0]["url"].endswith("/fiscal/")
    text, error = _tool(_keyed(token), "summary")
    assert not error and told[0] in json.loads(text)["alerts"]
    client.force_login(alice)
    page = client.get(f"/islands/{a.id}/home/").content.decode()
    # 今月すべきことでは、同じ種類の「次にすること」の行が注意に代わる（todo.rows）
    assert steps[0]["text"] in page
    assert [r["kind"] for r in data["todo"] if r["kind"].startswith("power")] == ["power_bill"]


@pytest.mark.parametrize(
    ("economy", "page", "forms"),
    [
        ("market", "fiscal", ("set_taxes", "set_labor_policy")),
        ("planned", "plan", ('data-order="set_official_price"',)),
    ],
)
def test_the_notice_opens_the_page_where_its_orders_are_given(client, world, economy, page, forms):
    """行き先は、書いてある手の命令を出せる画面。命令のページには、命令を足す欄が無い（UI-74）。"""
    (alice, _, _), (a, _, _) = _players(world)
    a.regime = {**a.regime, "economy": economy}
    a.save(update_fields=["regime"])
    a.stats.all().delete()
    _stats(a, 1, UNPAID)
    _set_turn(world, 1)
    _, steps, rows = overview.home_lists(a, True)
    [step] = [s for s in steps if s["key"] == "power_bill"]
    [row] = [r for r in rows if r["kind"] == "power_bill"]
    assert step["url"] == row["url"] == f"/islands/{a.id}/{page}/"
    assert step["link_text"] == row["link_text"] != ""
    client.force_login(alice)
    shown = client.get(step["url"]).content.decode()
    assert all(form in shown for form in forms)
    queue = client.get(f"/islands/{a.id}/orders/").content.decode()
    assert not any(form in queue for form in forms)


def test_help_says_homes_use_less_power_when_the_price_rises(client, world, monkeypatch):
    """手引き「電力」の、電気料金が上がると家庭は使う電気を減らす事と、電気代に使える必需品の予算の割合
    （LB-47）は、入の世界だけ出す（既定は切。切は使う額の 3 割まで）。"""
    less, before = (
        "電気料金が上がると、家庭は使う電気を減らします",
        "電気代に使うのは、使う額の3割までです",
    )
    part = "家庭が電気代に使うのは、必需品（食べ物・電気・衣料）の予算の 15% まで"
    page = client.get("/help/").content.decode()
    assert before in page and less not in page and part not in page
    monkeypatch.setitem(get_game().config.raw["power"], "household_curve", True)
    page = client.get("/help/").content.decode()
    assert less in page and part in page and before not in page
