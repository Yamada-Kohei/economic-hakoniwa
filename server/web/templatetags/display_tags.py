"""金額など、画面で共通に使う表示の規則。"""

from __future__ import annotations

from django import template
from django.utils.html import json_script

from server.web import display

register = template.Library()


@register.filter
def qty(value):
    """量と数の書き方（W-343・UI-116。hakoniwa_core.units.quantity_text）: 10 以上は整数に
    四捨五入して三桁区切り、10 未満は小数第 1 位まで（1 に満たない量は有効数字 2 桁）。数でない
    物（None・文字）はそのまま返す（default が効く）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    return display.quantity_text(value)


@register.filter
def exact(value):
    """命令や契約に書いた量（W-343・UI-116。display.exact_number_text）: 書いたとおりに三桁区切りで
    書き、丸めない（契約の量・入札の量・名指しの輸出の量など）。数でない物はそのまま返す。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    return display.exact_number_text(value)


@register.filter
def currency_prefix(symbol: str) -> str:
    """金額の前に置く通貨記号を整える。記号単体の表示には使わない。"""
    return display.currency_prefix(symbol)


@register.filter
def standing_short(row: dict) -> str:
    """市場の一覧の決まった売り買いの短い文（売る 1,000 トン・指値 38,000 など。Q.2086）。"""
    return display.standing_short(row) if row else ""


@register.simple_tag
def currency_names() -> str:
    """通貨（番号は国の番号）の名前を、画面の JS（static/js/reports/amount-note.js）へ渡す。"""
    return json_script(display.currency_names(), "currency-names")


@register.inclusion_tag("web/island_nav.html", takes_context=True)
def island_nav(context) -> dict:
    """島の画面の入口と、今の入口の中のタブ（UI-71。server/web/island_nav.py）。"""
    from server.web import island_nav as nav

    island = context["island"]
    return nav.nav(
        island.id,
        context.get("page", ""),
        context.get("plan_label", ""),
        bool(context.get("mine")),
    )
