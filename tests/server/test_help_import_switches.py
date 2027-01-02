"""手引きの、切り替えのある決まり（商社の仕入れ W-364・発電所の雇い方 W-254・動き出すときの手元の
資金 W-427・民営の施設の建つ場所 W-440・商人の値段に掛ける物価の上限 W-426・技術者の賃金の目安
W-435。どれも既定で入）の説明は、その切り替えが入のときだけ出る。"""

from __future__ import annotations

import pytest

from server.game import get_game


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "texts"),
    [
        (
            "trade.steady_import",
            (
                "狙う量を減らさずに仕入れを続けます",
                "消費財・嗜好品・自動車のように、買うのを後に回せる物は、島に作り手がいれば続けません",
                "その下限に取り分（5%）を乗せた値段から",
            ),
        ),
        ("trade.steady_luxury_cover", ("のように、買うのを後に回せる物は",)),
        ("trade.trader_expand", ("今ある商社が支店と倉庫を足して",)),
        ("loans.trade_rollover", ("荷や外貨を担保に借り直して返せます",)),
        (
            "power.staffing.enabled",
            (
                "送電網の需要に30%の余裕を足した量",
                "1ターンに10%まで、費用を払える範囲で",
                "技術者が足りない発電所も、同じように技術者の賃金を上げ",
            ),
        ),
        ("power.staffing.engineers", ("技術者が足りない発電所も、同じように",)),
        ("power.fuel_reserve_in_demand", ("商社は、発電所が備えに買い足す分も見て",)),
        ("power.fuel_reserve_in_plan", ("輸入する燃料の量を決めます。",)),
        ("power.fuel_pays_ask", ("売れ残った燃料を売り手の言い値で買い足します",)),
        ("power.own_fuel.enabled", ("作った燃料の一部で発電して、全力の50%まで動きます",)),
        (
            "trade.unsold_frees_capacity",
            ("売れ残った分の重さは、同じターンのほかの物の輸出や輸入に回ります",),
        ),
        ("trade.planned_loss_cover", ("赤字なら、国庫が補給金で残らず埋めます",)),
        ("fx.rate_moves_by_size", ("わずかな取引しかない通貨は、レートもわずかしか動きません",)),
        (
            "market.ask_follows_stock",
            ("作る量より多く売れて在庫が減っていくと希望価格を少しずつ上げ",),
        ),
        (
            "market.share_near_asks.enabled",
            ("希望価格の差が 5% までの売り手どうしで、売れる量を分け合います",),
        ),
        ("firms.entry_counts_imports", ("商社が続けて輸入していれば、採算が合うときに建ちます",)),
        ("firms.site_by_return", ("見込みの利益率が一番高いマスです",)),
        ("labor.pay_finishing_crew", ("動き出すときの支払い（全力で3ターン分）",)),
        (
            "labor.engineer_pay_cap",
            (
                "目安は島の平均賃金の2倍で",
                "目安より高くなった技術者の賃金は",
                "休止の間に、技術者の賃金は島の目安に戻ります",
            ),
        ),
        (
            "infrastructure.connect_first",
            ("並んだ順によらず維持の初めに引きます。並べていない線は引きません。",),
        ),
        (
            "records.paid_level_turns",
            ("ここで掛ける物価には上限があります。", "何倍かを出し、その 1.1 倍までです。"),
        ),
    ],
)
def test_the_manual_explains_a_switch_only_while_it_is_on(client, world, monkeypatch, path, texts):
    *head, last = path.split(".")
    node = get_game().config.raw
    for key in head:
        node = node[key]
    for on in (False, True):
        monkeypatch.setitem(node, last, type(node[last])(on))
        page = client.get("/help/").content.decode()
        assert [text in page for text in texts] == [on] * len(texts)
