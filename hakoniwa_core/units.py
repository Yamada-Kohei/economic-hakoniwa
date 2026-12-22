"""量とお金の単位。

財の量は 1000 分の 1 単位の整数で持ちます（定義データには 2.5 のように普通に書けます）。
お金は通貨の最小単位の整数、値段は財 1 単位（1000 分の 1 単位で 1000）あたりのお金で持ちます。
率と金利は 1万分の1 の整数（3% は 300）で持ちます。丸め（切り捨て）はこのファイルだけで行います。
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

QUANTITY_SCALE = 1000
BASIS = 10000  # 率の 100%（1万分の1 の単位）
# 数の大きさの限り。ゲームの釣り合いの数ではなく、ありえない大きさの数を止めるための数なので、定義
# データでなくここに置く。MAX_NUMBER は、命令に書ける数（プラスもマイナスも。OV-29）と、中央銀行が
# 1 回に作るお金（OV-31）。MAX_PRICE は、初めの値段に物価を掛けて決める 1 単位の値段と、物価の指数が
# 建国のときの何倍になるか（OV-31）で、命令に書ける値段（orders.yaml の maximum）と同じ
MAX_NUMBER = 10**15
MAX_PRICE = 10**12


def to_milli(value: float | int) -> int:
    """定義データに書いた量を内部の整数に直す。丸めはここだけで行う。"""
    return round(value * QUANTITY_SCALE)


def from_milli(value: int) -> float:
    return value / QUANTITY_SCALE


def to_basis(rate: float) -> int:
    """設定に書いた率（0.05 など）を 1万分の1 の整数に直す。"""
    return round(rate * BASIS)


def money_of(price: int, qty: int) -> int:
    """値段 price の財 qty（1000 分の 1 単位）の代金（切り捨て）。"""
    return price * qty // QUANTITY_SCALE


def qty_for(money: int, price: int) -> int:
    """お金 money で値段 price の財が買える量（1000 分の 1 単位、切り捨て）。"""
    if price <= 0:
        return 0
    return money * QUANTITY_SCALE // price


def unit_price(money: int, qty: int) -> int:
    """量 qty（1000 分の 1 単位）に払ったお金 money の、1 単位あたりの値段（切り捨て）。"""
    if qty <= 0:
        return 0
    return money * QUANTITY_SCALE // qty


def part(amount: int, rate: int) -> int:
    """amount の rate / 1万（切り捨て）。税・運賃・配当の額に使う。"""
    return amount * rate // BASIS


def scale_price(price: int, factor: float) -> int:
    """値段に倍率を掛ける（切り捨て、最低 1）。値段の見直しに使う。"""
    return max(1, math.floor(price * factor))


def round_money(value: float) -> int:
    """小数のお金を整数に（切り捨て）。"""
    return math.floor(value)


def quantity_text(value: float | int) -> str:
    """画面と文面に出す量と数の書き方（W-343・UI-116）: 10 以上は整数に四捨五入して三桁区切り、
    10 未満は小数第 1 位まで（末尾の .0 は付けない）。四捨五入で 0 になってしまう小さな量（0.04
    トンなど）だけ有効数字 2 桁で書く。計算には使わない。数でない物はそのまま文字にする。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if not math.isfinite(value):
        return str(value)
    if value == 0:
        return "0"
    if abs(value) >= 2**53:  # これより大きな float は整数だけで、Decimal の丸めの桁も越えうる
        return f"{value:,.0f}"
    exact = Decimal(repr(value))
    if abs(value) >= 10:
        return f"{exact.quantize(Decimal(1), rounding=ROUND_HALF_UP):,}"
    digits = 1
    if exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) == 0:
        digits = 1 - math.floor(math.log10(abs(value)))  # 有効数字 2 桁
    text = f"{exact.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP):f}"
    return text.rstrip("0").rstrip(".")
