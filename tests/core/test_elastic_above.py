"""家計の消費財の注文に、いつもの値段の上の段も足す（W-320。household.elastic_above）。

前は「いつもの値段の 1.05 倍」を超えたとたんに注文が 0 になり、消費財の値段が少し上がると取引が
数ターン止まって、品物に付く小売りの売上が消え、店のチェーンが固まって倒れていた。"""

from __future__ import annotations

from hakoniwa_core.modules.market import consumer_tiers, high_tiers
from hakoniwa_core.units import money_of, part, qty_for

TIERS = [0.95, 1.0, 1.05]
HIGH = ([1.15, 1.3, 1.5], 1.0)


def test_off_has_no_order_above_the_top_tier():
    orders = consumer_tiers(1_000_000, 1000, TIERS, 0, 0)
    assert max(limit for _, limit in orders) == 1050


def test_on_buys_less_at_higher_tiers_and_keeps_the_budget():
    budget, price, tax = 1_000_000, 1000, 500
    orders = consumer_tiers(budget, price, TIERS, 0, tax, high=HIGH)
    limits = [limit for _, limit in orders]
    assert limits == sorted(limits, reverse=True)
    assert max(limits) == 1500  # いつもの値段の 1.5 倍の段まで買う
    # どの段まで約定しても、使う額は budget を超えない（上の段ほど少なく使う）
    total = 0
    for qty, limit in orders:
        total += qty
        assert money_of(limit + part(limit, tax), total) <= budget + limit
    # 一番上の段（1.05 倍）より下は今までと同じ量になる
    at_top = qty_for(budget, 1050 + part(1050, tax))
    upto_top = sum(q for q, limit in orders if limit >= 1050)
    assert upto_top == at_top


def test_high_tiers_reads_the_toggle():
    settings = {
        "elastic_above": False,
        "consumer_goods_high_tiers": [1.2],
        "consumer_goods_high_elasticity": 1.0,
    }
    assert high_tiers(settings) is None
    settings["elastic_above"] = True
    assert high_tiers(settings) == ([1.2], 1.0)
