"""足りない財ごとの打てる手（「今月すべきこと」の品不足の行・最初の 1 年の「次にすること」）。

NEC の 3 年の試し（2026-12-06）で、足りない物を何でも「作る施設を建てる」と案内したため、
建てた工場・農場が売れ残って止まり、失業が増えた。嗜好品は温帯・寒冷の島では作れず（気候の倍率 0）、
小売り・サービスは町の店と商業地の百貨店が出す物で、遊ぶ人が建てる施設ではない。そこで財ごとに、
島の今の状態から打てる手を 1 つ選ぶ（新しい計算や先の見込みは入れない）:

- import: この島の気候・地下資源では、その財を作る作り方が 1 つもない → 輸入
- switch: 国営の施設に、作り方を替えればその財を作れる物がある → 生産方式の変更
- commerce: 町の店と商業地の百貨店が出す財（施設の site が town か zone が commercial の物だけ）
- build: それ以外 → 作る施設を建てるか輸入（建てる前に値段が費用に届くかを見る）

建国から SETTLE_TURNS の間は、作り始めの施設がそろうまでの品不足が多いので、build の手に
「続くようなら」を付ける。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core.state import OWNER_STATE, IslandState
from server.game import get_game
from server.web import display

SETTLE_TURNS = 6  # 建国からこのターン数の間は、作る施設を建てる手に「続くようなら」を付ける


def _recipes(good: str) -> list[tuple[str, str]]:
    """財 good を作る (施設の種類, 作り方)。"""
    defs = get_game().defs
    return [
        (kind, rid)
        for kind, fdef in defs.facilities.items()
        for rid, recipe in (fdef.get("recipes") or {}).items()
        if good in (recipe.get("outputs") or {})
    ]


def _commerce(kind: str) -> bool:
    fdef = get_game().defs.facilities[kind]
    return fdef.get("site") == "town" or fdef.get("zone") == "commercial"


def _switch(state: IslandState, good: str, kinds: set[str]) -> tuple[Any, str] | None:
    """作り方を替えれば good を作れる国営の施設と、その作り方の名前（止まっている施設を先に）。"""
    defs = get_game().defs
    found = sorted(
        (f for f in state.facilities if f.built and f.owner == OWNER_STATE and f.kind in kinds),
        key=lambda f: (not f.status, f.id),
    )
    for f in found:
        current = defs.facilities[f.kind]["recipes"].get(f.recipe) or {}
        if good in (current.get("outputs") or {}):
            continue  # 今の作り方でもう作っている（肥料を使う作り方への替えは、ここでは勧めない）
        for choice in display.recipe_choices(state, f):
            outputs = defs.facilities[f.kind]["recipes"][choice["recipe"]].get("outputs") or {}
            if good in outputs:
                return f, choice["name"]
    return None


def advice(
    state: IslandState, good: str, settling: bool = False, *, outside: bool = False
) -> dict[str, str]:
    """財 good の打てる手。kind（import・switch・commerce・build）と、文の続き text。"""
    defs = get_game().defs
    recipes = _recipes(good)
    usable = [
        (kind, rid) for kind, rid in recipes if fac.recipe_problem(defs, state, kind, rid) is None
    ]
    if recipes and not usable:
        if outside:
            return {
                "kind": "import",
                "text": gettext(
                    "この島の気候・地下資源では作れません。貿易圏に入って圏の市場から買うか、"
                    "「二国間契約の申し込み」で輸入します"
                ),
            }
        return {
            "kind": "import",
            "text": gettext(
                "この島の気候・地下資源では作れません。貿易圏の市場か「二国間契約の申し込み」で"
                "輸入します"
            ),
        }
    if recipes and all(_commerce(kind) for kind, _ in usable):
        zone = display.message("zone_commercial")
        return {
            "kind": "commerce",
            "text": gettext(
                "町の店と、{zone}に民間が建てる百貨店が出します。町の人口と、{zone}の指定を確かめます"
            ).format(zone=zone),
        }
    switch = _switch(state, good, {kind for kind, _ in usable})
    if switch is not None:
        f, recipe = switch
        name = display.facility_label(f)
        return {
            "kind": "switch",
            "text": gettext(
                "{name}（{x},{y}）の「生産方式の変更」で「{recipe}」に替えれば作れます"
            ).format(name=name, x=f.x, y=f.y, recipe=recipe),
        }
    if settling:
        return {
            "kind": "build",
            "text": gettext(
                "建国の直後は施設が動き出すまで品不足が出ます。続くようなら、品目のページで値段が"
                "作る費用に届いているかを見てから、作る施設を建てるか輸入します"
            ),
        }
    return {
        "kind": "build",
        "text": gettext(
            "品目のページで値段が作る費用に届いているかを見てから、作る施設を建てるか輸入します"
        ),
    }


def settling(island_row: Any) -> bool:
    """建国から SETTLE_TURNS の間か。"""
    founded = (island_row.ext or {}).get("founded_turn", 0)
    return island_row.world.turn - founded < SETTLE_TURNS
