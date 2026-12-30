"""手引きの、切り替えのある直し（商社の仕入れ W-364・発電所の雇い方 W-254・動き出すときの手元の
資金 W-427）の説明は、その切り替えが入のときだけ出る。"""

from __future__ import annotations

import pytest

from server.game import get_game


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "texts"),
    [
        (
            "trade.steady_import",
            ("狙う量を減らさずに仕入れを続けます", "その下限に取り分（5%）を乗せた値段から"),
        ),
        ("trade.trader_expand", ("今ある商社が支店と倉庫を足して",)),
        ("loans.trade_rollover", ("荷や外貨を担保に借り直して返せます",)),
        (
            "power.staffing.enabled",
            ("送電網の需要に30%の余裕を足した量", "1ターンに10%まで、費用を払える範囲で"),
        ),
        ("firms.entry_counts_imports", ("商社が続けて輸入していれば、採算が合うときに建ちます",)),
        ("labor.pay_finishing_crew", ("動き出すときの支払い（全力で3ターン分）",)),
    ],
)
def test_the_manual_explains_a_switch_only_while_it_is_on(client, world, monkeypatch, path, texts):
    *head, last = path.split(".")
    node = get_game().config.raw
    for key in head:
        node = node[key]
    for on in (False, True):
        monkeypatch.setitem(node, last, on)
        page = client.get("/help/").content.decode()
        assert [text in page for text in texts] == [on] * len(texts)
