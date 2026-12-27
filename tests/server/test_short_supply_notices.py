"""品不足の知らせの数え方（UI-133・W-424）: 売りが残っているのに指値が届かず買えなかっただけの財を、
「足りない」と知らせない。どの画面も手引きの「品不足」（records.shortfall）と同じ数え方。"""

from __future__ import annotations

import pytest

from hakoniwa_core.modules.records import is_short, shortfall
from hakoniwa_core.units import to_basis
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import chain, display, overview, reports, todo
from tests.server.test_phase1 import _own_island
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

TURN = 4


def _record(island, good, demand, supply, volume, unmet):
    return MarketRecord.objects.create(
        island=island,
        turn=TURN,
        good=good,
        price=100,
        demand=demand,
        supply=supply,
        volume=volume,
        unmet=unmet,
    )


@pytest.fixture()
def island(client, world):
    island = _own_island(client)
    _stats(island, TURN, {"gdp": 1.0})
    MarketRecord.objects.filter(island=island).delete()
    # 公開の世界の島 2 の魚（ターン 362）の形: 売りの 4 分の 1 が残り、買えなかったのは市場より安い
    # 指値の注文だけ
    _record(island, "fish", 14_118_600, 17_213_000, 12_857_000, 1_261_600)
    _record(island, "wood", 10_000_000, 4_000_000, 3_000_000, 7_000_000)  # 足りず、少し残った
    _record(island, "steel", 10_000_000, 9_500_000, 9_500_000, 500_000)  # わずかな不足（5%）
    return island


def test_goods_left_on_sale_are_not_reported_as_short(client, island):
    rows = {r["good"]: r for r in reports.market_table(island, {}, "", True)}
    fish, wood, steel = rows["fish"], rows["wood"], rows["steel"]
    # 買えなかった量はそのまま見せ、そのうち売りが足りなかった分を分けて出す
    assert fish["unmet"] > 0 and fish["lacking"] == 0 and fish["short"] is False
    assert wood["lacking"] == display.amount(6_000_000, "wood") < wood["unmet"]
    assert wood["short"] is True
    assert steel["lacking"] == steel["unmet"] > 0 and steel["short"] is False
    # 注意・次にすること・今月すべきこと: 品不足の木材だけ
    alerts, _, listed = overview.home_lists(island, True)
    [line] = [a for a in alerts if a.startswith("品不足の財")]
    assert line == f"品不足の財: {wood['name']}"
    [good_row] = [r for r in listed if r["kind"] == "unmet_good"]
    assert good_row["good"] == "wood" and "買いたかった量の 40% でした" in good_row["text"]
    assert not [r for r in listed if fish["name"] in r["text"] or steel["name"] in r["text"]]
    # 市場の API の打てる手（Steam 版の不足の案内も読む）
    got = {r["good"]: r for r in client.get(f"/api/islands/{island.id}/market").json()["rows"]}
    assert [g for g, r in got.items() if "advice" in r] == ["wood"]
    # 国の要約（画面・API・MCP）にも同じ値
    goods = {g["good"]: g for g in client.get(f"/api/islands/{island.id}/summary").json()["goods"]}
    for good, row in rows.items():
        assert (goods[good]["lacking"], goods[good]["short"]) == (row["lacking"], row["short"])


def test_pages_mark_only_the_goods_in_short_supply(client, island):
    rows = {r["good"]: r for r in reports.market_table(island, {}, "", True)}
    page = client.get(f"/islands/{island.id}/market/").content.decode()
    shown = {g: display.quantity_text(r["unmet"]) for g, r in rows.items()}
    assert f'<td class="num warning-cell">{shown["wood"]}</td>' in page
    assert f'<td class="num">{shown["fish"]}</td>' in page
    fish = client.get(f"/islands/{island.id}/market/fish/").content.decode()
    assert f"<dd>{shown['fish']}（うち、売りに出た量が足りなかった分 0）</dd>" in fish
    wood = client.get(f"/islands/{island.id}/market/wood/").content.decode()
    lacking = display.quantity_text(rows["wood"]["lacking"])
    text = f"{shown['wood']}（うち、売りに出た量が足りなかった分 {lacking}）"
    assert f'<dd class="warning">{text}</dd>' in wood
    for good, row in rows.items():
        latest = client.get(f"/api/islands/{island.id}/market/{good}").json()["latest"]
        assert latest["short"] is row["short"]
        assert latest["lacking"] == pytest.approx(row["lacking"], abs=0.001)


def test_every_screen_counts_a_shortage_like_the_turn_log(island):
    """市場の一覧・産業の鎖が、ターンログの知らせ（records の is_short）と同じ見分け方。"""
    share = to_basis(get_game().config.get("records.shortage.share"))
    table = {r["good"]: r for r in reports.market_table(island, {}, "", True)}
    view = chain.chain_view(island, {}, "", True)
    cells = {g["good"]: g for t in view["tiers"] for g in t["goods"]}
    for record in MarketRecord.objects.filter(island=island):
        expected = is_short(record, share)
        assert table[record.good]["short"] is expected
        assert cells[record.good]["short"] is expected
        assert display.lacking(record) == shortfall(record) <= display.unmet(record)


def test_no_row_is_left_when_nothing_is_in_short_supply(client, island):
    """品不足の財がなければ、買えなかった量が残っていても、知らせも打てる手の行も出さない。見せる量で
    0.1 単位に届かない不足（100 分の 4 台の機械など）も同じ。"""
    MarketRecord.objects.filter(island=island, good="wood").delete()
    _record(island, "machinery", 1, 0, 0, 1)
    [machinery] = [
        r for r in reports.market_table(island, {}, "", True) if r["good"] == "machinery"
    ]
    assert machinery["short"] is True and machinery["demand"] == machinery["lacking"] == 0
    alerts, steps, listed = overview.home_lists(island, True)
    assert not [a for a in alerts if a.startswith("品不足の財")]
    assert not {"unmet", "unmet_good"} & {r["kind"] for r in listed}
    assert "unmet" not in {s["key"] for s in steps}
    assert todo._unmet_goods(island, reports.market_table(island, {}, "", True)) == []
    rows = client.get(f"/api/islands/{island.id}/market").json()["rows"]
    assert not [r["good"] for r in rows if "advice" in r]
    assert "warning-cell" not in client.get(f"/islands/{island.id}/market/").content.decode()


def test_no_colour_when_the_lacking_part_rounds_to_nothing(client, island):
    """買えなかった量は 0.1 単位で見せるが、売りが足りなかった分は 0 と見せる品目（買いたい量 0.4・
    売り 0.36・売れた量 0.3）。注意に出さないのと同じに、色も付けない（ネオンの見直し #10090）。"""
    MarketRecord.objects.filter(island=island, good="wood").delete()
    _record(island, "auto_parts", 400, 360, 300, 100)
    rows = {r["good"]: r for r in reports.market_table(island, {}, "", True)}
    parts = rows["auto_parts"]
    assert parts["short"] is True and parts["lacking"] == 0 < parts["unmet"]
    page = client.get(f"/islands/{island.id}/market/").content.decode()
    assert "warning-cell" not in page
    good = client.get(f"/islands/{island.id}/market/auto_parts/").content.decode()
    assert f"<dd>{display.quantity_text(parts['unmet'])}（うち、" in good
    assert not [a for a in overview.home_lists(island, True)[0] if a.startswith("品不足の財")]
