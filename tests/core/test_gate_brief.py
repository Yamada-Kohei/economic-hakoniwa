"""関門の「短い外れ」の判定（GT-53）。

落ちにしないのは、1 年より短い間に、目安の 2 倍の幅の内で、値段が自分で目安の内へ戻った外れだけ。
長く続く・大きく跳ねる・戻らない・何度も繰り返す外れは、今までどおり落ちる。関門がその財の値段を
見始めるターンより前に終わった外れは、もともと見ないので数えない。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hakoniwa_core import gate
from tests.core.test_gate import BRIEF_REACH, BRIEF_TURNS, MERCHANT_CALM, _excuse_brief

LOW, HIGH = gate.PRICE_RANGE
S = gate.START
LAST = S + 100


def _record(out: dict[int, float]) -> SimpleNamespace:
    """T1〜T(LAST) が初めの値段のままで、out のターンだけ外れた財 1 つの記録。"""
    return SimpleNamespace(price_ratio={"cotton": {t: 1.0 for t in range(1, LAST + 1)} | out})


def test_a_short_rise_that_comes_back_is_left_out():
    rec = _record({S + 60: 4.02, S + 61: 4.34})
    notes = _excuse_brief(rec, {})
    assert not any(t in rec.price_ratio["cotton"] for t in (S + 60, S + 61))
    assert len(rec.price_ratio["cotton"]) == LAST - 2
    assert len(notes) == 1 and "4.34 倍" in notes[0]
    assert f"2 ターン（T{S + 60}〜T{S + 61}）" in notes[0]


def test_a_short_fall_that_comes_back_is_left_out():
    rec = _record({S + 70: LOW * 0.9})
    assert _excuse_brief(rec, {})
    assert S + 70 not in rec.price_ratio["cotton"]


@pytest.mark.parametrize(
    "out",
    [
        {S + t: HIGH + 0.1 for t in range(40, 40 + BRIEF_TURNS)},  # 1 年続く
        {S + t: HIGH + 0.1 for t in range(10, 10 + 7 * BRIEF_TURNS, 7)},  # 何度も繰り返す
        {S + 50: HIGH * BRIEF_REACH + 0.1},  # 大きく跳ねる
        {S + 50: LOW / BRIEF_REACH - 0.01},  # 大きく落ちる
        {LAST - 1: HIGH + 0.1, LAST: HIGH + 0.1},  # 戻らないまま終わる
    ],
    ids=["long", "again", "spike", "crash", "end"],
)
def test_other_moves_are_still_judged(out):
    rec = _record(out)
    before = dict(rec.price_ratio["cotton"])
    assert _excuse_brief(rec, {}) == []
    assert rec.price_ratio["cotton"] == before


def test_the_last_move_stays_when_it_does_not_come_back():
    """前の短い外れが戻っていても、終わりの戻らない外れは残す。"""
    rec = _record({S + 50: HIGH + 0.1, LAST: HIGH + 0.1})
    _excuse_brief(rec, {})
    ratios = rec.price_ratio["cotton"]
    assert S + 50 not in ratios and ratios[LAST] > HIGH


def test_turns_without_a_sale_count_as_away():
    """売り買いのないターンは値段の記録がないが、目安を外れたままの間として数える。"""
    rec = _record({S + 40: HIGH + 0.1})
    for t in range(41, 40 + BRIEF_TURNS):
        del rec.price_ratio["cotton"][S + t]  # 次の売り買いは 12 ターン後で、目安の内
    assert _excuse_brief(rec, {}) == []
    rec = _record({S + 40: HIGH + 0.1})
    for t in range(41, 39 + BRIEF_TURNS):
        del rec.price_ratio["cotton"][S + t]  # 11 ターン後
    assert _excuse_brief(rec, {}) and S + 40 not in rec.price_ratio["cotton"]


def test_moves_before_the_gate_starts_do_not_count():
    """立ち上げの間の長い外れ・大きな跳ね上がりがあっても、後の短い外れは外し、記録にも書かない。"""
    early = {t: HIGH * BRIEF_REACH + 1 for t in range(20, 20 + 2 * BRIEF_TURNS)}
    early |= {S - 1: HIGH + 0.1}  # 見始めるターンには戻っている
    rec = _record(early | {S + 60: HIGH + 0.1})
    (note,) = _excuse_brief(rec, {})
    assert f"1 ターン（T{S + 60}〜T{S + 60}）" in note
    ratios = rec.price_ratio["cotton"]
    assert S + 60 not in ratios and all(ratios[t] == r for t, r in early.items())
    assert _excuse_brief(_record(early), {}) == []


def test_a_gap_in_trade_across_the_start_does_not_bring_early_moves_in():
    """見始める前に外れて売り買いが途絶え、見始めた後の売り買いで内へ戻った外れも、見る間には外れて
    いないので数えない（売り買いのない間も、後の短い外れも、巻き添えにしない）。"""
    early = {t: HIGH * BRIEF_REACH + 1 for t in range(S - 20, S - 8)}
    rec = _record(early | {S + 60: HIGH + 0.1})
    for t in range(S - 8, S + 6):
        del rec.price_ratio["cotton"][t]  # 次の売り買いは S + 6 で、目安の内
    (note,) = _excuse_brief(rec, {})
    assert f"1 ターン（T{S + 60}〜T{S + 60}）" in note
    ratios = rec.price_ratio["cotton"]
    assert S + 60 not in ratios and all(ratios[t] == r for t, r in early.items())


@pytest.mark.parametrize(
    ("before", "after", "excused"), [(5, 2, True), (BRIEF_TURNS - 1, 1, False)]
)
def test_a_move_across_the_start_counts_from_its_first_turn(before, after, excused):
    """見始めるターンをまたぐ外れは、その前の分も長さに数える（T115〜T121 なら 7 ターン）。"""
    rec = _record({t: HIGH + 0.1 for t in range(S - before, S + after)})
    notes = _excuse_brief(rec, {})
    assert (S in rec.price_ratio["cotton"]) is not excused
    assert [f"{before + after} ターン（T{S - before}〜" in n for n in notes] == [True] * excused


def test_a_good_made_later_is_judged_from_its_own_first_turn():
    """島で作り始めるのが後になった財は、初めて作ってから 1 年の後から見る（gate.START より前の
    こともある）。その前の外れは数えず、後の短い外れは外す。"""
    first = {"cotton": 30}
    start = 30 + MERCHANT_CALM + 1
    assert start < S
    early = {t: HIGH + 0.1 for t in range(20, 20 + BRIEF_TURNS)}
    rec = _record(early | {start + 5: HIGH + 0.1})
    (note,) = _excuse_brief(rec, first)
    ratios = rec.price_ratio["cotton"]
    assert f"（T{start + 5}〜" in note and start + 5 not in ratios and early.keys() <= ratios.keys()
    rec = _record({t: HIGH + 0.1 for t in range(start + 5, start + 5 + BRIEF_TURNS)})
    assert _excuse_brief(rec, first) == []  # 見始めた後に 1 年続く外れは、T120 より前でも落ちる
