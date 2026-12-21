"""補助金の予算の注意（UI-115。server/web/subsidy_budget.py。W-342、公開世界の掲示板
t/24 #23〜#25・まとめ t/36 の Q.2050）。

補助金の年の予算が 0 か足りず、出している補助が払われないことを、持ち主にホームの「注意」と
「今月すべきこと」・財政の画面・補助を出す命令の注意で知らせることを確かめる。
"""

from __future__ import annotations

import pytest
from django.urls import reverse

from server.game import get_game
from server.web import overview, reports, subsidy_budget
from server.world import models as m
from tests.server.test_phase1 import _login, _own_island
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

PRODUCTION = {"kind": "production", "good": "consumer_goods", "rate": 1000}


def _give(island: m.Island, budget: int, exports: dict[str, int] | None = None) -> None:
    """生産補助を 1 件（と輸出補助）出し、補助金の年の予算を budget にする。"""
    policy = island.policy or {}
    turn = island.world.turn
    island.policy = {
        **policy,
        "subsidies": [{**PRODUCTION, "until": turn + 6}],
        "export_subsidies": exports or {},
        "budget": {**(policy.get("budget") or {}), "subsidies": budget},
    }
    island.save(update_fields=["policy"])


def _check(client, island, kind, payload) -> list[str]:
    res = client.post(
        f"/api/islands/{island.id}/orders/check",
        {"kind": kind, "payload": payload},
        content_type="application/json",
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True  # 断らない（注意だけ）
    return data.get("notes", [])


def test_home_tells_the_owner_that_subsidies_without_budget_are_not_paid(client, world):
    """予算 0 で補助を出していれば、持ち主の「注意」と「今月すべきこと」に出し、
    財政の画面へつなぐ。"""
    island = _own_island(client)
    _give(island, 0, {"steel": 5})
    alerts, _, rows = overview.home_lists(island, True)
    (text,) = [a for a in alerts if "補助金の年の予算が 0" in a]
    assert "生産補助 1 件" in text and "輸出補助 1 品目" in text
    (row,) = [r for r in rows if r["kind"] == subsidy_budget.KIND]
    assert row["text"] == text
    assert row["url"] == reverse("island_fiscal", args=[island.id])
    # 国の要約（MCP・Steam 版の今月すべきこと）にも同じ行
    todo = client.get(f"/api/islands/{island.id}/summary").json()["todo"]
    assert [r["text"] for r in todo if r["kind"] == subsidy_budget.KIND] == [text]
    # ほかの人には出さない
    others, _, _ = overview.home_lists(island, False)
    assert not [a for a in others if "補助金" in a]


def test_no_notice_when_the_budget_pays_or_nothing_is_given(client, world):
    island = _own_island(client)
    _give(island, 120_000)
    assert subsidy_budget.warning(island, {}) is None  # 予算があり、払えなかった分もない
    island.policy = {**island.policy, "subsidies": [], "budget": {"subsidies": 0}}
    island.save(update_fields=["policy"])
    assert subsidy_budget.warning(island, {"subsidy.unpaid": 50}) is None  # 補助を出していない
    # 期限の過ぎた補助は数えない
    ended = {**PRODUCTION, "until": island.world.turn}
    island.policy = {**island.policy, "subsidies": [ended]}
    island.save(update_fields=["policy"])
    assert subsidy_budget.live(island.policy, island.world.turn) == {}


def test_unpaid_subsidies_say_whether_the_cap_or_the_treasury_ran_out(client, world):
    """予算があっても払えなかった補助があれば、1 ターンの上限を使い切ったのか国庫が足りなかった
    のかを、払うはずだった額と払えなかった額と一緒に出す。上限で止まったかは、払うときに数えた
    subsidy.capped で見る（使った額は比例で減らした端数で上限に届かないことがある）。額は
    subsidy.wanted と subsidy.unpaid だけ（独立採算の商社への輸出補助も入っているので、輸出補助
    だけの trade.* を足さない。ネオンの見直し #9519）。"""
    island = _own_island(client)
    _give(island, 120_000, {"steel": 5})  # 1 ターンの上限 10,000
    turn = island.world.turn
    _stats(
        island,
        turn,
        {
            "subsidy.wanted": 30_000,
            "subsidy.unpaid": 20_000,
            "trade.export_subsidies": 5_000,
            "trade.subsidy_unpaid": 3_000,
            "subsidy.capped": 20_000,
            "spent.subsidies": 9_997,
        },
    )
    alerts, _, _ = overview.home_lists(island, True)
    (text,) = [a for a in alerts if "補助" in a]
    assert "上限" in text and "使い切り" in text
    assert "30,000" in text and "20,000" in text
    m.StatRecord.objects.filter(island=island, name="subsidy.capped").delete()
    m.StatRecord.objects.filter(island=island, name="spent.subsidies").update(value=4_000)
    alerts, _, _ = overview.home_lists(island, True)
    (text,) = [a for a in alerts if "補助" in a]
    assert "国庫が足りず" in text and "20,000" in text


def test_giving_a_subsidy_without_budget_gets_a_note(client, world):
    """補助を出す命令は、予算が 0 で同じ列に予算の命令もなければ注意を添える（断らない）。"""
    island = _own_island(client)
    subsidy = {"kind": "production", "good": "consumer_goods", "rate": 10, "turns": 12}
    notes = _check(client, island, "set_subsidy", subsidy)
    assert any("補助金の年の予算が 0" in n for n in notes)
    export = {"good": "steel", "amount": 5}
    notes = _check(client, island, "set_export_subsidy", export)
    assert any("補助金の年の予算が 0" in n for n in notes)
    # やめる命令には出さない
    assert not _check(client, island, "set_export_subsidy", {"good": "steel", "amount": 0})
    # 列に補助金の予算を決める命令があれば出さない（1 件ずつ足す道）
    res = client.post(
        f"/api/islands/{island.id}/orders/items",
        {"kind": "set_budget", "payload": {"subsidies": 120_000}},
        content_type="application/json",
    )
    assert res.status_code == 200
    assert not [n for n in _check(client, island, "set_subsidy", subsidy) if "予算が 0" in n]


def test_the_whole_queue_counts_a_budget_order_sent_with_the_subsidy(client, world):
    """列を丸ごと置き換える送りは、送った列の予算の命令を見る（MCP の set_orders も同じ道）。"""
    island = _own_island(client)
    subsidy = {"kind": "production", "good": "consumer_goods", "rate": 10, "turns": 12}
    url = f"/api/islands/{island.id}/orders"
    alone = [{"kind": "set_subsidy", "payload": subsidy}]
    res = client.put(url, {"orders": alone}, content_type="application/json")
    assert res.status_code == 200
    assert any("補助金の年の予算が 0" in n["text"] for n in res.json()["notes"])
    both = alone + [{"kind": "set_budget", "payload": {"subsidies": 120_000}}]
    res = client.put(url, {"orders": both}, content_type="application/json")
    assert res.status_code == 200
    assert not [n for n in res.json()["notes"] if "予算が 0" in n["text"]]


def test_zeroing_the_budget_while_subsidies_run_gets_a_note(client, world):
    island = _own_island(client)
    _give(island, 120_000)
    notes = _check(client, island, "set_budget", {"subsidies": 0})
    assert any("払われなくなります" in n and "生産補助 1 件" in n for n in notes)
    assert not _check(client, island, "set_budget", {"subsidies": 240_000})


def test_fiscal_page_shows_the_notice_to_the_owner_only(client, world):
    island = _own_island(client)
    _give(island, 0)
    data = client.get(f"/api/islands/{island.id}/fiscal").json()["fiscal"]
    assert "補助金の年の予算が 0" in data["subsidy_warning"]
    assert data["subsidies_live"] == "生産補助 1 件"
    page = client.get(reverse("island_fiscal", args=[island.id])).content.decode()
    assert 'id="subsidy-warning"' in page
    _login(client, "someone")
    data = client.get(f"/api/islands/{island.id}/fiscal").json()["fiscal"]
    assert "subsidy_warning" not in data


def test_the_new_statistics_have_names():
    label, unit = reports.stat_label("subsidy.unpaid")
    assert "払えなかった" in str(label) and str(unit) == "money"
    label, unit = reports.stat_label("subsidy.wanted")
    assert "払うはずだった" in str(label) and str(unit) == "money"
    label, unit = reports.stat_label("subsidy.capped")
    assert "上限" in str(label) and str(unit) == "money"


def _trader_rows(island: m.Island):
    return island.facilities.filter(kind=get_game().config.get("trade.trader_facility"))


def test_exports_of_treasury_traders_are_left_out_of_the_notice(client, world):
    """国庫直轄の商社（計画経済で命令から建てた商社や、計画経済へ移るときに国有にした商社）しかない
    島の輸出補助は、補助金の予算を使わず帳簿にだけ残るので、予算 0 の注意・財政の画面・命令の注意に
    数えない（ネオンの見直し #9519）。"""
    island = _own_island(client)
    assert _trader_rows(island).filter(built=True).exists()
    _trader_rows(island).update(owner="state", accounting="treasury")
    _give(island, 0, {"steel": 5})
    text = subsidy_budget.warning(island, {})
    assert "生産補助 1 件" in text and "輸出補助" not in text
    island.policy = {**island.policy, "subsidies": []}
    island.save(update_fields=["policy"])
    assert subsidy_budget.warning(island, {}) is None
    data = client.get(f"/api/islands/{island.id}/fiscal").json()["fiscal"]
    assert data["subsidy_warning"] == "" and data["subsidies_live"] == ""
    assert not _check(client, island, "set_export_subsidy", {"good": "steel", "amount": 5})
    assert not _check(client, island, "set_budget", {"subsidies": 0})
    # 独立採算の商社が 1 つでもあれば、輸出補助も補助金の予算から払う
    _trader_rows(island).update(accounting="self_supporting")
    assert "輸出補助 1 品目" in subsidy_budget.warning(island, {})


def test_without_a_trader_the_regime_decides(client, world):
    """商社がまだない島は、これから建てる国営の商社の会計の既定（経済体制）で見る。"""
    island = _own_island(client)
    _trader_rows(island).update(built=False)
    _give(island, 0, {"steel": 5})
    island.policy = {**island.policy, "subsidies": []}
    island.save(update_fields=["policy"])
    assert island.regime["economy"] == "market"  # 国営も独立採算
    assert "輸出補助 1 品目" in subsidy_budget.warning(island, {})
    island.regime = {**island.regime, "economy": "planned"}  # 国営は国庫直轄
    island.save(update_fields=["regime"])
    assert subsidy_budget.warning(island, {}) is None


def _second_trader(island: m.Island, accounting: str) -> m.Facility:
    """建った商社をもう 1 つ（今の商社の行を写して、空いたマスに）置く。"""
    row = _trader_rows(island).filter(built=True).order_by("number").first()
    used = set(island.facilities.values_list("x", "y"))
    row.pk = None
    row.number = max(island.facilities.values_list("number", flat=True)) + 1
    row.x, row.y = next((x, y) for x in range(64) for y in range(64) if (x, y) not in used)
    row.owner, row.accounting = "state", accounting
    row.save()
    return row


def test_one_self_supporting_trader_among_treasury_traders_counts_the_exports(client, world):
    """国庫直轄の商社と独立採算の商社が 1 つずつある島は、独立採算の商社への輸出補助を補助金の予算
    から払うので、輸出補助も数える（ネオンの見直し #9636 の試験の抜け 1）。"""
    island = _own_island(client)
    _trader_rows(island).update(owner="state", accounting="treasury")
    _give(island, 0, {"steel": 5})
    assert "輸出補助" not in subsidy_budget.warning(island, {})
    _second_trader(island, "self_supporting")
    assert _trader_rows(island).filter(built=True, accounting="treasury").exists()
    assert "輸出補助 1 品目" in subsidy_budget.warning(island, {})
    notes = _check(client, island, "set_export_subsidy", {"good": "steel", "amount": 5})
    assert any("補助金の年の予算が 0" in n for n in notes)


def test_a_stopped_self_supporting_trader_does_not_count(client, world):
    """閉鎖の途中の商社と、差し押さえて管財人が動かしていない商社は輸出しないので、動いている商社
    だけで見る（貿易の段の traders_of と同じ。ネオンの見直し #9636）。建った商社がどれも止まって
    いれば、動き出したときに払う相手として建った商社で見る。"""
    island = _own_island(client)
    _trader_rows(island).update(owner="state", accounting="treasury")
    _give(island, 0, {"steel": 5})
    second = _second_trader(island, "self_supporting")
    second.economy = {**second.economy, "closing": island.world.turn}
    second.save(update_fields=["economy"])
    assert "輸出補助" not in subsidy_budget.warning(island, {})
    second.economy = {"foreclosed": {"run": False}}
    second.save(update_fields=["economy"])
    assert "輸出補助" not in subsidy_budget.warning(island, {})
    second.economy = {"foreclosed": {"run": True}}  # 管財人が動かしている商社は輸出する
    second.save(update_fields=["economy"])
    assert "輸出補助 1 品目" in subsidy_budget.warning(island, {})
    second.economy = {"foreclosed": {"run": False}}
    second.save(update_fields=["economy"])
    _trader_rows(island).exclude(pk=second.pk).update(economy={"closing": island.world.turn})
    assert "輸出補助 1 品目" in subsidy_budget.warning(island, {})
    # どれも止まっていても、経済体制の既定（市場経済は独立採算）でなく建った商社の会計で見る
    _trader_rows(island).update(accounting="treasury")
    assert island.regime["economy"] == "market"
    assert "輸出補助" not in subsidy_budget.warning(island, {})


def test_treasury_traders_export_orders_get_no_unpaid_note(client, world):
    """国庫直轄の商社しかない島は、予算があってほかの補助が直近のターンに払えなかったときも、輸出
    補助の命令には「払われませんでした」の注意を添えない（ネオンの見直し #9636 の試験の抜け 2）。"""
    island = _own_island(client)
    _trader_rows(island).update(owner="state", accounting="treasury")
    _give(island, 120_000, {"steel": 5})
    _stats(island, island.world.turn, {"subsidy.wanted": 30_000, "subsidy.unpaid": 20_000})
    subsidy = {"kind": "production", "good": "consumer_goods", "rate": 10, "turns": 12}
    assert any("払われませんでした" in n for n in _check(client, island, "set_subsidy", subsidy))
    assert not _check(client, island, "set_export_subsidy", {"good": "steel", "amount": 5})
