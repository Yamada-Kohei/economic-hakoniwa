"""経済の画面の「統計を選んで表示」に、統計の内部名がそのまま出ないこと（ChatGPT の画面の試し、
2026-12-08）。"""

from __future__ import annotations

import pytest
from django.utils import translation

from hakoniwa_core.economy import banks
from server.turns.services import run_turn
from server.web import reports
from tests.server.test_stocks_page import _market_island

pytestmark = pytest.mark.django_db


def test_the_statistics_picker_shows_no_internal_name(client, world):
    """市場経済の島を回して出た統計は、表示名で選べる。表示名のない中の記録（見張りの値など）は
    選び肢に並べない。"""
    island = _market_island(client, world, turns=14)
    for _ in range(2):
        run_turn(world.id)
    last = island.stats.order_by("-turn").values_list("turn", flat=True).first()
    island.stats.create(turn=last, name="market.grain.hungry_tag", value=12)
    rows = reports.stat_choices(island, True)
    assert len(rows) > 300
    assert [r["name"] for r in rows if r["label"] == r["name"]] == []
    names = {r["name"] for r in rows}
    assert "market.grain.hungry_tag" not in names
    # 名前を付けた物は選べる（この島で出ている物のどれか）
    named = {"power.short_supply", "power.household.general", "subsistence.offered"}
    assert named & names


@pytest.mark.parametrize(
    ("name", "label", "unit"),
    [
        ("fx.swap.relieved_lent", "融通の貸しを借りの再編で帳消しにした額の累計", "money"),
        ("fx.swap.relieved_owed", "融通の借りが借りの再編で帳消しになった額の累計", "money"),
        ("fx.swap.repaid_other_lent", "融通の貸しをほかの外貨で返してもらった額の累計", "money"),
        ("fx.swap.repaid_other_owed", "融通の借りをほかの外貨で返した額の累計", "money"),
        ("infra.auto_queued", "役所が公共事業費の残りで並べたインフラの工事", " マス"),
        ("labor.term_ended", "有期の契約を更新せずに辞めてもらった人（1ターン）", "人"),
        (
            "loans.pledge_food_kept",
            "株を担保にした借入の返済のうち食べ物の額を残して払わなかった額（1ターン）",
            "money",
        ),
        (
            "loans.pledge_paid_late",
            "株を担保にした借入の返済のうち配当の後に払った額（1ターン）",
            "money",
        ),
        ("market.grain.at_prev", "穀物の前のターンの値段で売り買いできた量", "good:grain"),
        ("partner.merchant.imports", "輸入・海外の商人", "money"),
        ("partner.merchant.exports.coal", "輸出・海外の商人・石炭", "money"),
        ("partner.merchant.imports.freight", "輸入・海外の商人・運賃", "money"),
        (
            "partner_route.merchant.imports.contract",
            "輸入・海外の商人（二国間契約の経路）",
            "money",
        ),
        ("power.household.general", "労働者階級の家計に届いた電気の割合", "%"),
        ("power.household_unaffordable", "料金を払えずに使えなかった割合", "%"),
        ("power.short_supply", "電力の不足率", "%"),
        ("power.shortage", "使わなかった割合", "%"),
        ("subsistence.offered", "自給の農家が売りに出した穀物（1ターン）", "good:grain"),
        ("subsistence.sold", "自給の農家が売った穀物（1ターン）", "good:grain"),
        ("warehouse.food_refill", "穀物の備蓄の買い足しに払った額（1ターン）", "money"),
        ("works.contracted_sites", "土木業者が施設の工事に届けた分", "人"),
    ],
)
def test_statistics_that_had_no_name_have_one(world, name, label, unit):
    shown, shown_unit = reports.stat_label(name)
    assert label in str(shown) and str(shown_unit) == unit


def test_a_trading_partner_island_is_named(world):
    island = world.islands.first()
    shown, _ = reports.stat_label(f"partner.{island.id}.exports")
    assert shown == f"輸出・{island.name}"


@pytest.mark.parametrize("lang", ["ja", "en"])
@pytest.mark.parametrize(
    "purpose",
    [banks.WORKING, banks.CONSTRUCTION, banks.MORTGAGE, banks.PLEDGE, banks.RECEIVER],
)
def test_every_loan_purpose_has_a_name(world, purpose, lang):
    """融資の残高・新しい借入・貸し倒れは、使い道の名前で出る。管財人の運転資金は loan_receiver の
    まま、英語の表示では使い道が日本語のまま出ていた。"""
    with translation.override(lang):
        for name in (f"loans.{purpose}", f"loans.{purpose}_new", f"loans.{purpose}_write_off"):
            label, unit = reports.stat_label(name)
            assert "loan_" not in str(label) and str(unit) == "money"
            assert lang == "ja" or str(label).isascii(), label
