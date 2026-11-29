"""船の荷の重さは、見せる 1 単位の実際の重さ（goods.yaml の freight_weight）で数える。公開世界
#25/123: 自動車が 1 台 37.5 トン（25 倍）で数えられ、港の扱える量を使い切って契約が欠けた。"""

from __future__ import annotations

import pytest

from hakoniwa_core.game import load_game
from hakoniwa_core.trade import qty_of_weight, unit_weight, weight
from hakoniwa_core.units import QUANTITY_SCALE, to_milli

DEFS = load_game().defs
GOODS = sorted(g for g, spec in DEFS.goods.items() if spec.get("freight_weight", 0) > 0)


def shown_tons(load: int) -> float:
    return load / QUANTITY_SCALE * DEFS.weight_scale()


@pytest.mark.parametrize("good", GOODS)
def test_load_matches_the_real_weight_of_the_shown_amount(good):
    shown = 1000  # 見せる量（自動車なら 1000 台、穀物なら 1000 トン）
    qty = to_milli(shown / DEFS.display_scale(good))
    expected = shown * DEFS.goods[good]["freight_weight"]
    assert shown_tons(weight(DEFS, good, qty)) == pytest.approx(expected, rel=0.001, abs=0.03)
    # 重さから戻した量も同じ（港や船の空きに積める量）
    assert qty_of_weight(DEFS, good, weight(DEFS, good, qty)) == pytest.approx(qty, rel=0.001)


def test_cars_are_one_and_a_half_tons_each():
    cars = to_milli(410)  # #25/123 の売りの自動車 410 台
    assert shown_tons(weight(DEFS, "automobile", cars)) == pytest.approx(615.0)
    assert shown_tons(unit_weight(DEFS, "automobile")) == pytest.approx(1.5)


def test_port_room_counts_cars_by_their_real_weight():
    """港の残り 50,000 トン（見せる量）に、自動車は 1 台 1.5 トンで 33,333 台まで入る。"""
    room = to_milli(50000 / DEFS.weight_scale())
    cars = qty_of_weight(DEFS, "automobile", room) / QUANTITY_SCALE
    assert cars == pytest.approx(33333, abs=1)
