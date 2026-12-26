"""関門の「短い外れ」の判定（GT-53）。

落ちにしないのは、1 年より短い間に、目安の 2 倍の幅の内で、値段が自分で目安の内へ戻った外れだけ。
長く続く・大きく跳ねる・戻らない・何度も繰り返す外れは、今までどおり落ちる。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import gate
from tests.core.test_gate import BRIEF_REACH, BRIEF_TURNS, _excuse_brief

LOW, HIGH = gate.PRICE_RANGE


def _record(out: dict[int, float], last: int = 100) -> SimpleNamespace:
    """T1〜T(last) が初めの値段のままで、out のターンだけ外れた財 1 つの記録。"""
    return SimpleNamespace(price_ratio={"cotton": {t: 1.0 for t in range(1, last + 1)} | out})


def test_a_short_rise_that_comes_back_is_left_out():
    rec = _record({60: 4.02, 61: 4.34})
    notes = _excuse_brief(rec)
    assert not any(t in rec.price_ratio["cotton"] for t in (60, 61))
    assert len(rec.price_ratio["cotton"]) == 98
    assert len(notes) == 1 and "2 ターン（T60〜T61）" in notes[0] and "4.34 倍" in notes[0]


def test_a_short_fall_that_comes_back_is_left_out():
    rec = _record({70: LOW * 0.9})
    assert _excuse_brief(rec)
    assert 70 not in rec.price_ratio["cotton"]


@pytest.mark.parametrize(
    "out",
    [
        {t: HIGH + 0.1 for t in range(40, 40 + BRIEF_TURNS)},  # 1 年続く
        {t: HIGH + 0.1 for t in range(20, 20 + 7 * BRIEF_TURNS, 7)},  # 何度も繰り返す
        {50: HIGH * BRIEF_REACH + 0.1},  # 大きく跳ねる
        {50: LOW / BRIEF_REACH - 0.01},  # 大きく落ちる
        {99: HIGH + 0.1, 100: HIGH + 0.1},  # 戻らないまま終わる
    ],
    ids=["long", "again", "spike", "crash", "end"],
)
def test_other_moves_are_still_judged(out):
    rec = _record(out)
    before = dict(rec.price_ratio["cotton"])
    assert _excuse_brief(rec) == []
    assert rec.price_ratio["cotton"] == before


def test_the_last_move_stays_when_it_does_not_come_back():
    """前の短い外れが戻っていても、終わりの戻らない外れは残す。"""
    rec = _record({50: HIGH + 0.1, 100: HIGH + 0.1})
    _excuse_brief(rec)
    assert 50 not in rec.price_ratio["cotton"] and rec.price_ratio["cotton"][100] > HIGH


def test_turns_without_a_sale_count_as_away():
    """売り買いのないターンは値段の記録がないが、目安を外れたままの間として数える。"""
    rec = _record({40: HIGH + 0.1})
    for t in range(41, 40 + BRIEF_TURNS):
        del rec.price_ratio["cotton"][t]  # 次の売り買いは 12 ターン後で、目安の内
    assert _excuse_brief(rec) == []
    rec = _record({40: HIGH + 0.1})
    for t in range(41, 39 + BRIEF_TURNS):
        del rec.price_ratio["cotton"][t]  # 11 ターン後
    assert _excuse_brief(rec) and 40 not in rec.price_ratio["cotton"]
