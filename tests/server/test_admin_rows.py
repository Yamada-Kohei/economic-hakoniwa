"""管理画面から行を消せない表（UI-40。W-372・W-375）。"""

from __future__ import annotations

import pytest
from django.contrib import admin

from server.economy import models as em
from server.turns.services import run_turn
from server.world import models as m
from server.world.admin_base import KeepRowsAdmin

pytestmark = pytest.mark.django_db

# ターンの更新に関わる表のうち、管理画面から行を消してよい物。世界は丸ごと消す（島の中身も一緒に
# 消える）。在庫は消した分の品物がなくなるだけ、命令は待っている分を外すだけ。残りは済んだターンの
# 記録
FREE = {
    "world.World",
    "world.Stock",
    "world.StatRecord",
    "economy.MarketRecord",
    "economy.BlocMarketRecord",
    "economy.FacilityBook",
    "orders.Order",
    "turns.TurnLog",
    "turns.Backup",
}


@pytest.fixture
def running(world):
    """1 ターン進めて、勘定と国債ができた世界。融資はまだないので 1 件足す。"""
    run_turn(force=True)
    island = m.Island.objects.order_by("id").first()
    loan = {"lender": "bank:1", "borrower": "hh:general", "purpose": "mortgage"}
    em.Loan.objects.create(island=island, number=1, principal=1, term=12, start=1, **loan)
    return world


@pytest.mark.parametrize("model", [m.Tile, m.Facility, em.Account, em.Loan, em.Bond])
def test_rows_the_next_turn_needs_cannot_be_deleted(admin_client, running, model):
    """島の今の状態の行は、1 つ欠けると次のターンの計算が止まるか、相手のない残高が帳簿に残る。
    一覧にも 1 行の画面にも「削除」を出さず、番地を直に開いても断る。"""
    row = model.objects.order_by("id").last()  # 管理画面の一覧は新しい順
    table = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
    listing = admin_client.get(table).content.decode()
    assert f"{table}{row.pk}/change/" in listing and 'value="delete_selected"' not in listing
    page = admin_client.get(f"{table}{row.pk}/change/").content.decode()
    assert 'name="_save"' in page and f"{table}{row.pk}/delete/" not in page
    chosen = {"action": "delete_selected", "_selected_action": [row.pk], "post": "yes"}
    admin_client.post(table, chosen)
    res = admin_client.post(f"{table}{row.pk}/delete/", {"post": "yes"}, follow=True)
    assert "消せません" in res.content.decode()
    assert model.objects.filter(pk=row.pk).exists()


def test_tiles_on_the_island_page_have_no_delete_box(admin_client, world):
    """島の画面の中のマスの欄にも「削除」の印を出さない。"""
    island = m.Island.objects.order_by("id").first()
    page = admin_client.get(f"/admin/world/island/{island.pk}/change/").content.decode()
    assert 'name="tiles-0-terrain"' in page and "-DELETE" not in page


def test_deleting_the_world_still_takes_these_rows(admin_client, running):
    """世界ごと消すときは一緒に消える（消す権限まで外すと、世界も消せなくなる）。"""
    admin_client.post(f"/admin/world/world/{running.pk}/delete/", {"post": "yes"})
    assert not m.World.objects.exists()
    for model in (m.Tile, m.Facility, em.Account, em.Loan, em.Bond):
        assert not model.objects.exists()


def test_every_table_of_a_turn_is_sorted_by_whether_rows_may_go():
    """ターンの更新に関わる表を管理画面に足すとき、行を消してよいかと、消せないわけの文を決め忘れない。"""
    tables = {
        model._meta.label: table
        for model, table in admin.site._registry.items()
        if model._meta.app_label in {"world", "economy", "orders", "turns"}
    }
    kept = {label for label, table in tables.items() if isinstance(table, KeepRowsAdmin)}
    assert tables.keys() - kept == FREE
    assert [label for label in kept if not tables[label].kept_because] == []
