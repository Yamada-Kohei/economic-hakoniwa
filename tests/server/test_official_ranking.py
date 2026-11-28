"""公式順位（C-2。会議 #1260・#6860・#6870・#6878）の画面側の確かめ。

保存した係数表で順位が決まること、比べる通貨を替えても順位が変わらないこと（丸めると
同額になる国同士でも、丸める前の基準の額で並ぶ。#6860 の試験）、係数のない国が理由つきで
外れること、基準を替えた表（同じ表の割り直し）でも並びが同じこと、前のターンの順位は
前のターンの表で比べること、ターン確定で公式の表が保存されること。
"""

from __future__ import annotations

from importlib import import_module

import pytest
from django.apps import apps as django_apps

from server.turns.services import run_turn
from server.web import rankings
from server.world import models as m

pytestmark = pytest.mark.django_db


def _set_stat(island_id: int, turn: int, name: str, value: float) -> None:
    m.StatRecord.objects.update_or_create(
        island_id=island_id, turn=turn, name=name, defaults={"value": value}
    )


def _set_official(world: m.World, turn: int, anchor: int, rates: dict[int, float]) -> None:
    ext = world.ext or {}
    tables = ext.setdefault("rankings", {}).setdefault("official", {})
    tables[str(turn)] = {"anchor": anchor, "rates": {str(k): v for k, v in rates.items()}}
    world.ext = ext
    world.save(update_fields=["ext"])


def _gdp_rows(data: dict) -> list[dict]:
    return next(c["rows"] for c in data["categories"] if c["name"] == "gdp")


def _world_with_gdp():
    """1 ターン進めて、GDP を 島1=500・島2=100.04・島3=100.03（自国通貨）にそろえた世界。"""
    run_turn(force=True)
    world = m.World.objects.get()
    a, b, c = m.Island.objects.order_by("id")
    _set_stat(a.id, 1, "gdp", 500.0)
    _set_stat(b.id, 1, "gdp", 100.04)
    _set_stat(c.id, 1, "gdp", 100.03)
    return world, (a, b, c)


def test_order_uses_official_table_and_display_currency_never_changes_it(world):
    """順位は公式の基準（丸める前の額）で決まり、比べる通貨を替えても変わらない。
    丸めると同額になる島同士でも、公式の並びは保たれる（#6860 の試験の形）。"""
    w, (a, b, c) = _world_with_gdp()
    # 基準は通貨1。基準の額は 島1=500、島2=1000.4、島3=1000.3
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0, c.id: 10.0})
    for base in (a.id, b.id, c.id):
        data = rankings.ranking_data(w, base)
        rows = _gdp_rows(data)
        assert [r["island"] for r in rows] == [b.id, c.id, a.id]
        assert [r["rank"] for r in rows] == [1, 2, 3]
        # 島2 と島3 は、どの通貨で見ても表示は同額に丸まる。それでも順位は基準の額の順
        assert rows[0]["text"] == rows[1]["text"]
        assert data["official"]["anchor"] == a.id
    # トップの島の一覧も同じ表で同じ並び
    table = rankings.top_data(w, a.id, rankings.directory(w))["table"]
    assert [r["island"] for r in table] == [b.id, c.id, a.id]


def test_rebased_table_with_another_anchor_keeps_order(world):
    """基準を替えた表（同じ係数表を新しい基準で割り直した物）でも、同じターンの並びは同じ。"""
    w, (a, b, c) = _world_with_gdp()
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0, c.id: 10.0})
    first = [r["island"] for r in _gdp_rows(rankings.ranking_data(w, a.id))]
    # 基準を通貨2 に割り直す（通貨1 の係数 10 で全部を割る）
    _set_official(w, 1, b.id, {a.id: 0.1, b.id: 1.0, c.id: 1.0})
    second = [r["island"] for r in _gdp_rows(rankings.ranking_data(w, b.id))]
    assert first == second == [b.id, c.id, a.id]


def test_unconvertible_island_is_excluded_with_reason(world):
    """係数のない国は 0 にせず、順位から外して理由（直せない）を出す。"""
    w, (a, b, c) = _world_with_gdp()
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0})  # 通貨3 の係数がない
    rows = _gdp_rows(rankings.ranking_data(w, a.id))
    assert [r["island"] for r in rows] == [b.id, a.id, c.id]
    assert rows[-1]["rank"] is None and rows[-1]["text"] == "直せない"


def test_previous_ranks_use_previous_turns_table(world):
    """前のターンの順位は、前のターンの公式の表で比べる（今の係数で作り直さない）。"""
    run_turn(force=True)
    run_turn(force=True)
    w = m.World.objects.get()
    a, b, c = m.Island.objects.order_by("id")
    # ターン1: 通貨2 の係数が大きく、島2 が 1 位（島2: 100×10=1000、島1: 500、島3: 10）
    _set_stat(a.id, 1, "gdp", 500.0)
    _set_stat(b.id, 1, "gdp", 100.0)
    _set_stat(c.id, 1, "gdp", 10.0)
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0, c.id: 1.0})
    # ターン2: 係数が変わり、島1 が 1 位（島1: 600、島2: 100、島3: 10）
    _set_stat(a.id, 2, "gdp", 600.0)
    _set_stat(b.id, 2, "gdp", 100.0)
    _set_stat(c.id, 2, "gdp", 10.0)
    _set_official(w, 2, a.id, {a.id: 1.0, b.id: 1.0, c.id: 1.0})
    table = rankings.top_data(w, a.id, rankings.directory(w))["table"]
    by_island = {r["island"]: r for r in table}
    assert by_island[a.id]["rank"] == 1
    assert by_island[a.id]["previous_rank"] == 2  # ターン1 の表では島1 は 2 位
    assert by_island[a.id]["move"] == 1
    assert by_island[b.id]["previous_rank"] == 1


def test_rankings_page_shows_official_anchor(client, world):
    """ランキングの画面に、基準の通貨と根拠（直近の窓で最も流通）が出る。"""
    w, (a, b, c) = _world_with_gdp()
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0, c.id: 10.0})
    html = client.get("/rankings/").content.decode()
    assert "順位は公式の基準で決まります" in html
    assert "いちばん流通している通貨" in html


def test_turn_finalization_saves_official_table(world):
    """ターンを確定すると、そのターンの公式の表が保存される（取引のない世界では
    人口の最大の国が基準）。"""
    run_turn(force=True)
    w = m.World.objects.get()
    snap = rankings.official_snapshot(w)
    assert snap is not None
    anchor, rates = snap
    populations = {
        r.island_id: r.value for r in m.StatRecord.objects.filter(turn=1, name="population")
    }
    assert anchor == max(sorted(populations), key=lambda i: populations[i])
    assert rates[anchor] == 1.0


def test_rankings_page_says_population_when_anchor_is_a_fallback(client, world):
    """人口で仮に決めた基準は、「いちばん流通している通貨」と言わない。"""
    w, (a, b, c) = _world_with_gdp()
    _set_official(w, 1, a.id, {a.id: 1.0, b.id: 10.0, c.id: 10.0})
    w.ext["rankings"]["official"]["1"]["by_population"] = True
    w.save(update_fields=["ext"])
    html = client.get("/rankings/").content.decode()
    assert "人口のいちばん多い国の通貨" in html and "いちばん流通している通貨" not in html


def test_seed_migration_runs_on_a_world(world):
    """公式順位を入れる移し: 世界があって基準がまだないとき、取引が足りなければ何も変えない。"""
    migration = import_module("server.world.migrations.0008_official_anchor_seed")
    _world_with_gdp()
    w = m.World.objects.get()
    w.ext.pop("rankings", None)
    w.save(update_fields=["ext"])
    migration.forward(django_apps, None)
    assert (m.World.objects.get().ext or {}).get("rankings", {}).get("anchor") is None
