"""量と数の書き方（W-343・UI-116、倭国さんのまとめ t/36 の Q.2080）: 画面と文面に出す量は、10 以上は
整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで、1 に満たない量は有効数字 2 桁（0.05 トンが
倍の 0.1 トンに見えないように）。ターンログの文の量も同じ書き方にする（前は {amount:g} で、大きな
量が 3.08642e+07 のようにも出ていた）。画面の JavaScript の formatQuantity も同じ決まり
（tests/js/quantity.test.mjs）。"""

from __future__ import annotations

import math
import re

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.log import format_log
from hakoniwa_core.units import quantity_text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (17806.9, "17,807"),
        (266.625, "267"),
        (12.5, "13"),  # 四捨五入（偶数への丸めではない）
        (9.95, "10"),
        (-1234.5, "-1,235"),
        (486183, "486,183"),
        (1_000_000.0, "1,000,000"),
        (0.73, "0.73"),
        (0.7, "0.7"),
        (0.996, "1"),
        (1.04, "1"),
        (2.25, "2.3"),
        (3.0, "3"),
        (3, "3"),
        (0.05, "0.05"),
        (0.125, "0.13"),
        (-0.25, "-0.25"),
        (0.049, "0.049"),
        (0.0012345, "0.0012"),
        (0, "0"),
        (0.0, "0"),
        (1e308, f"{1e308:,.0f}"),  # 桁の大きな量でも落ちない（打ち間違いの確かめに来る数）
    ],
)
def test_quantity_text(value, text):
    assert quantity_text(value) == text


@pytest.mark.parametrize("value", [None, "abc", True, math.nan, math.inf])
def test_quantity_text_leaves_what_is_not_a_number(value):
    assert quantity_text(value) == str(value)


def test_log_amounts_are_written_like_the_screens():
    defs = load_game().defs
    per_unit = defs.shown_amount("grain", 1)
    unit = defs.unit_name("grain", "ja")
    text = format_log(defs, "goods_spoiled", {"good": "grain", "amount": 1_234_567})
    # 期待の字も quantity_text で作る（round は偶数への丸めで四捨五入と違う。#9530）
    assert f"{quantity_text(1_234_567 * per_unit)} {unit}" in text and "e+" not in text
    small = format_log(defs, "goods_spoiled", {"good": "grain", "amount": 0.1 / per_unit})
    assert f" 0.1 {unit}" in small
    both = format_log(
        defs,
        "warehouse_buy_short",
        {"good": "grain", "amount": 30_000_000, "filled": 12_345.6, "reason": "-"},
    )
    assert re.findall(r"([\d,.]+) " + unit, both) == [
        quantity_text(30_000_000 * per_unit),
        quantity_text(12_345.6 * per_unit),
    ]
