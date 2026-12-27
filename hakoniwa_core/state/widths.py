"""保存する整数の幅。計算は大きさに限りのない整数で進むので、DB の列に入らない数ができることがある。
書き戻しで落ちると、どの国の何の数かが分からないので、帳簿の確かめ（records の段）で先に見つける
（GT-55。設計書 12 確かめ方「つまずいたターンの守り」）。

WIDTHS は、ターンの計算が書く整数の列の全部。列を足したときの書き忘れと、幅の違いは、
tests/server/test_turn_relief.py が server のモデルと突き合わせて見つける。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any

from hakoniwa_core.state.model import IslandState

INT16 = 2**15 - 1
INT32 = 2**31 - 1
INT64 = 2**63 - 1

# server のモデルの名前 → 列 → 入る一番大きい数
WIDTHS: dict[str, dict[str, int]] = {
    "Tile": {"population": INT32, "pollution": INT32},
    "Facility": {
        "number": INT32,
        "progress": INT32,
        "workers": INT32,
        "operating_rate": INT32,
        "priority": INT16,
    },
    "Stock": {"made_turn": INT32, "quantity": INT64},
    "Account": {"balance": INT64},
    "Bond": {"number": INT32, "issued": INT32, "term": INT32, "rate": INT32, "face": INT64},
    "Loan": {
        "number": INT32,
        "principal": INT64,
        "term": INT32,
        "start": INT32,
        "rate": INT32,
        "installment": INT64,
        "repay_from": INT32,
        "arrears": INT32,
    },
    "JournalEntry": {"amount": INT64},
    "Trade": {"quantity": INT64, "amount": INT64},
    "MarketRecord": {
        "price": INT64,
        "volume": INT64,
        "demand": INT64,
        "supply": INT64,
        "unmet": INT64,
    },
    "FacilityBook": {"facility": INT32, "deposit": INT64, "debt": INT64, "inventory": INT64},
}
# 列の名前が、計算の側の名前と違う物
ATTRIBUTES = {"number": "id"}


def problems(island: IslandState) -> list[str]:
    """列に入らない数を、どこの何の数かと一緒に返す（空なら問題なし）。数でない値（NaN）と無限大も
    入らない数に数える。"""
    found = []
    for table, label, rows in _tables(island):
        for column, limit in WIDTHS[table].items():
            name = ATTRIBUTES.get(column, column)
            for row in rows:
                value = getattr(row, name)
                if value is not None and not -limit <= value <= limit:
                    found.append(f"{label(row)}の {column} が {value}")
    limit = WIDTHS["Account"]["balance"]
    found += [
        f"勘定 {name} の残高が {value}"
        for name, value in island.accounts.items()
        if not -limit <= value <= limit
    ]
    made_limit, limit = WIDTHS["Stock"]["made_turn"], WIDTHS["Stock"]["quantity"]
    for place, stock in _stocks(island):
        for good, batches in stock.items():
            for made, quantity in batches:
                if not (-limit <= quantity <= limit and -made_limit <= made <= made_limit):
                    found.append(f"{place}の在庫 {good} が {quantity}（作られたターン {made}）")
    return [f"保存できない大きさの数: {text}" for text in found]


def _tables(
    island: IslandState,
) -> Iterator[tuple[str, Callable[[Any], str], Iterable[Any]]]:
    """(モデルの名前, 行の呼び方, 行)。勘定と在庫は、行の形が違うので別に見る。"""
    yield "Tile", lambda t: f"マス ({t.x}, {t.y}) ", island.tiles
    yield "Facility", lambda f: f"施設 {f.id} ", island.facilities
    yield "Bond", lambda b: f"国債 {b.id} ", island.bonds
    yield "Loan", lambda x: f"融資 {x.id} ", island.loans
    yield "JournalEntry", lambda e: f"仕訳 {e.kind}（{e.debit} ← {e.credit}）", island.journal
    yield "Trade", lambda t: f"約定 {t.good}（{t.buyer} ← {t.seller}）", island.trades
    yield "MarketRecord", lambda r: f"市場の記録 {r.good} ", island.markets
    yield "FacilityBook", lambda b: f"施設 {b.facility} の帳簿", island.books


def _stocks(island: IslandState) -> Iterator[tuple[str, dict[str, list[list[int]]]]]:
    yield "国の倉庫", island.warehouse
    for f in island.facilities:
        yield f"施設 {f.id} ", f.stock
