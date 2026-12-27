"""ターンログの文面づくり。ログには文の種類と引数（名前）だけを保存し、文面は表示のときに作る。"""

from __future__ import annotations

import re
import string
from typing import Any

from hakoniwa_core.dates import Calendar
from hakoniwa_core.defs import Defs
from hakoniwa_core.i18n import gettext
from hakoniwa_core.units import quantity_text

# 引数の名前ごとに、どの表示名に置き換えるか
_ARG_KINDS = {
    "order": "orders",
    "reason": "messages",
    "delivery": "messages",
    "facility": "facilities",
    "good": "goods",
    "terrain": "terrain",
    "level": "settlements",
    "axis": "messages",
    "field": "messages",
    "accounting": "messages",
    "zone": "messages",
    "item": "messages",
    "term": "finance",
    "entry": "messages",
    "dismissal": "messages",
    "unsold": "messages",
    "unsold_before": "messages",
    "method": "messages",
    "subsidy": "messages",
    "infra": "infrastructure",
    "climate": "climate",
    "army": "army",
    "recipe": "recipes",
    "industry": "industries",
    "mode": "messages",
    "holder": "messages",
    "politics": "regimes",
    "head_of_state": "regimes",
    "economy": "regimes",
    "before": "regimes",
    "building": "messages",
    "policy": "messages",
    "clause": "messages",  # 条約の条項（フェーズ4-1。値は clause_<種類>）
    "why": "messages",  # 条約を破ったわけ（値は why_<わけ>）
    "grade": "messages",  # 農場の段階（値は grade_<段階の名前>。W-190）
}
# マスを持たない施設（x, y が負）の場所の書き方: 文面の OFF_MAP_FROM の文を OFF_MAP_TO の文に
# 置き換える（どちらも messages の鍵。日本語なら「({x}, {y}) の」を「島の」に）
OFF_MAP_FROM = "off_map_tile"
OFF_MAP_TO = "off_map_place"
# 文面の {turn:date} のように書いた引数（ターンの数）は、その時点の暦の日付で書く（format_turn）
DATE_SPEC = "date"


def _off_map(args: dict[str, Any]) -> bool:
    x, y = args.get("x"), args.get("y")
    return isinstance(x, int) and isinstance(y, int) and (x < 0 or y < 0)


def _recipe_names(defs: Defs, facility: str, lang: str) -> str:
    """施設の生産方式の、命令に書く名前と表示名（「wood（木材から製造）」）。試し遊びでは、
    違う名前を書くと「その生産方式はありません」だけで、使える名前が分からなかった。表示名は画面と
    同じ決め方（defs.recipe_name。表示名のない基本の方式は、作る物の名前）。"""
    recipes = defs.facilities.get(facility, {}).get("recipes", {})
    return gettext("・").join(
        gettext("{name}（{recipe}）").format(name=r, recipe=defs.recipe_name(facility, r, lang))
        for r in recipes
    )


def format_turn(defs: Defs, turn: int, calendar: Calendar | None = None, lang: str = "ja") -> str:
    """ある時点のターンの書き方。暦があれば「箱庭暦32年11月（ターン 383）」、なければ
    「ターン 383」。

    文面は定義データの messages（calendar_date・calendar_before・calendar_turn・turn_point）。
    """
    if calendar is None:
        return defs.name("messages", "turn_point", lang).format(turn=turn)
    date = calendar.date(turn)
    if date is None:  # 暦の始まる前（ターン 0）
        shown = defs.name("messages", "calendar_before", lang).format(calendar=calendar.name)
    else:
        shown = defs.name("messages", "calendar_date", lang).format(
            calendar=calendar.name, year=date[0], month=date[1]
        )
    return defs.name("messages", "calendar_turn", lang).format(date=shown, turn=turn)


# 文面の中で量と値段を見分ける形（W-30）: 「{amount:g} {unit}」の amount は量、
# 「1{unit}あたり {price:,}」（「あたり約」も）の price は 1 単位あたりの値段。見せるときに財の
# display_scale で量を掛け、値段を割る。語順は言語で違うので、日本語の文で見分けて、ほかの言語の
# 文にも同じ引数で効かせる（引数の名前はどの言語でも同じ）
_AMOUNT_BEFORE_UNIT = re.compile(r"\{(\w+)(?::[^}]*)?\} ?\{unit\}")
_PRICE_PER_UNIT = re.compile(r"1\{unit\}あたり約? ?\{(\w+)")


def _scale_goods_args(
    defs: Defs,
    good: str,
    source: str,
    template: str,
    args: dict[str, Any],
    shown: dict[str, Any],
) -> str:
    """財の文の量と値段を、見せる単位に直す（記録は計算の単位のまま、文にするときだけ）。量は
    画面と同じ書き方の文字にする（W-343・UI-116: 10 以上は整数で三桁区切り、10 未満は小数第 1 位
    まで、1 に満たない量は有効数字 2 桁）ので、文面の {amount:g} の書式は外して返す。どの引数が
    量と値段かは日本語の文 source で見分け、直すのは出す言語の文 template。"""
    for key in dict.fromkeys(_AMOUNT_BEFORE_UNIT.findall(source)):
        value = args.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            shown[key] = quantity_text(defs.shown_amount(good, value))
            template = re.sub(r"\{" + key + r":[^}]*\}", "{" + key + "}", template)
    for key in _PRICE_PER_UNIT.findall(source):
        if isinstance(args.get(key), (int, float)):
            shown[key] = defs.shown_price(good, args[key])
    return template


def _contract_period(defs: Defs, args: dict[str, Any], lang: str) -> str:
    """契約の申し込みの文で、番号の後ろに続ける期間（W-395）。期間を残す前の記録は書かない。"""
    if args.get("period") == "indefinite":
        return defs.name("messages", "contract_period_indefinite", lang)
    if args.get("turns") is None:
        return ""
    return defs.name("messages", "contract_period_turns", lang).format(turns=args["turns"])


def format_log(
    defs: Defs,
    kind: str,
    args: dict[str, Any],
    lang: str = "ja",
    calendar: Calendar | None = None,
) -> str:
    """文の種類と引数から文面を作る。reason の文に引数があれば reason_args に入れておく。

    calendar は、文面の {turn:date} のような時点を書く暦（サーバーは世界の暦を渡す）。
    """
    template = defs.name("messages", kind, lang)
    if _off_map(args):  # 運送業・海運業のようなマスを持たない施設は、島全体の施設として書く
        for tongue in dict.fromkeys((lang, "ja")):  # その言語に無く、日本語の文になったときも
            template = template.replace(
                defs.name("messages", OFF_MAP_FROM, tongue),
                defs.name("messages", OFF_MAP_TO, tongue),
            )
    shown = {
        k: defs.name(_ARG_KINDS[k], v, lang) if k in _ARG_KINDS and isinstance(v, str) else v
        for k, v in args.items()
        if k != "reason_args"
    }
    if isinstance(args.get("good"), str):
        shown.setdefault("unit", defs.unit_name(args["good"], lang))
        source = defs.name("messages", kind)
        template = _scale_goods_args(defs, args["good"], source, template, args, shown)
    if isinstance(args.get("goods"), list):
        names = [defs.name("goods", g, lang) for g in args["goods"]]
        shown["goods"] = gettext("・").join(names) or defs.name("messages", "none", lang)
    if isinstance(args.get("clauses"), list):  # 条約の条項 [種類, ...]（フェーズ4-1）
        names = [defs.name("messages", f"clause_{c}", lang) for c in args["clauses"]]
        shown["clauses"] = gettext("・").join(names)
    if isinstance(args.get("stages"), list):  # つまずいたターンに休んだ段（GT-57）
        names = [defs.name("messages", f"stage_{s}", lang) for s in args["stages"]]
        shown["stages"] = gettext("・").join(names)
    if isinstance(args.get("industries"), list):  # 重点産業（フェーズ3-4）
        names = [defs.name("industries", g, lang) for g in args["industries"]]
        shown["industries"] = gettext("・").join(names) or defs.name("messages", "none", lang)
    for key in ("terms", "terms_before"):  # 国債の期間と割合 [[期間, %], ...]
        if isinstance(args.get(key), list):
            names = [f"{defs.name('finance', t, lang)} {p}%" for t, p in args[key]]
            shown[key] = gettext("・").join(names)
    if "{recipes}" in template and isinstance(args.get("facility"), str):
        shown["recipes"] = _recipe_names(defs, args["facility"], lang)
    if "{contract_period}" in template:
        shown["contract_period"] = _contract_period(defs, args, lang)
    if isinstance(args.get("reason"), str):
        shown["reason"] = format_log(
            defs, args["reason"], args.get("reason_args") or {}, lang, calendar
        )
    try:
        for _, key, spec, _ in list(string.Formatter().parse(template)):
            if key and spec == DATE_SPEC and isinstance(shown.get(key), int):
                shown[key] = format_turn(defs, shown[key], calendar, lang)
                template = template.replace(f"{{{key}:{DATE_SPEC}}}", f"{{{key}}}")
        return template.format(**shown)
    except (KeyError, IndexError, ValueError):
        return f"{template} {shown}"
