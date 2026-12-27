"""都市鉱山の数を、施設の画面と建設の確かめに出す（設計書 11 の UI-122。仕組みは設計書 5 の FM-88、
hakoniwa_core/economy/recycling.py）。

- 回収業者の施設（持ち主だけ。``stock``）: 都市鉱山にたまっている量・1 ターンに集められる量・続けて
  集められる見込み・島の回収業者の全力。
- 建設の確かめ（``build_notes``）: 回収業者なら、たまっている量・続けて集められる見込みと、建てた
  後の全力。くずを使う施設（電炉・銅くずの精錬）なら、集まる見込みで足りないときに、その数。

民営の回収業者と電炉は同じ見込みで建つかを決めるが、計画経済の島では国が建てるので、建てる前に
何か所分のくずがあるかを見られるようにする。鉄くずと都市鉱山が切の世界では何も出さない。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import recycling
from hakoniwa_core.state import Facility, IslandState
from server.game import get_game
from server.web import display


def stock(island: IslandState, f: Facility) -> list[dict[str, Any]]:
    """回収業者 f の集めるくずごとの、都市鉱山の量と見込み（見せる量）。ほかの施設は空。

    rows は「見る」の表の行（見出しと文）。施設のページと地図のマスの窓（panel.js）が、そのまま
    出す。"""
    game = get_game()
    defs, config = game.defs, game.config
    if not recycling.enabled(config) or not island.has_economy or not recycling.is_yard(defs, f):
        return []
    lang = display.defs_lang(defs)
    out = []
    for good in fac.recipe_of(defs, f)["outputs"]:
        name, unit = defs.name("goods", good, lang), defs.unit_name(good, lang)
        amounts = {
            # まだ集めていない量と、そのうち 1 ターンに島じゅうの回収業者で集められる量
            "left": display.exact_amount(recycling.pool(island).get(good, 0), good),
            "reach": display.exact_amount(recycling.available(island, config, good), good),
            # 1 ターンに続けて集められる見込み（直近に捨てた量から）と、島の回収業者の全力
            "steady": display.exact_amount(recycling.sustained(island, config, good), good),
            "capacity": display.exact_amount(recycling.capacity(island, defs, good), good),
        }
        texts = {key: display.quantity_text(value) for key, value in amounts.items()}
        shown = texts | {"unit": unit}
        held = gettext("{left} {unit}（1 ターンに島全体で {reach} {unit}まで集められます）")
        flow = gettext("1 ターンに {steady} {unit}（島の回収業者の全力は {capacity} {unit}）")
        rows = [
            {"label": gettext("都市鉱山の{name}").format(name=name), "text": held.format(**shown)},
            {"label": gettext("続けて集められる見込み"), "text": flow.format(**shown)},
        ]
        out.append({"good": good, "name": name, "unit": unit, **amounts, "rows": rows})
    return out


def build_notes(state: IslandState, kind: str, recipe: str | None) -> list[str]:
    """施設 kind を作り方 recipe で建てる・建て増すときの、島で集まるくずの見込みの文（くずに関わら
    ない施設、くずの足りる施設、作り方がまだ決まらないときは空）。"""
    game = get_game()
    defs, config = game.defs, game.config
    if not recycling.enabled(config) or not state.has_economy:
        return []
    fdef = defs.facilities[kind]
    spec = fdef["recipes"].get(recipe)
    if spec is None:
        return []
    out = []
    if fdef.get("urban_mine"):
        turns = config.get("recycling.flow_turns")
        for good, qty in spec["outputs"].items():
            steady = recycling.sustained(state, config, good)
            now = recycling.capacity(state, defs, good)
            left = recycling.pool(state).get(good, 0)
            text = gettext(
                "都市鉱山に今たまっている{good}は {left} {unit}で、続けて集められるのは 1 ターンに"
                "およそ {steady} {unit}の見込みです（直近 {turns} ターンに捨てた物から）。回収業者"
                "の全力は今 {now} {unit}で、これを建てると {after} {unit}になります。"
            )
            amounts = {"left": left, "steady": steady, "now": now, "after": now + qty}
            out.append(_text(text, good, turns=turns, **amounts))
            if now + qty > steady:
                text = gettext(
                    "続けて集められる見込みより多い分は、今たまっているくずを集め終わると"
                    "動けなくなります。"
                )
                out.append(text)
        return out
    for good, qty in spec.get("inputs", {}).items():
        if not recycling.collected(defs, good):
            continue
        steady = recycling.sustained(state, config, good)
        yards = recycling.capacity(state, defs, good)
        used = recycling.in_use(state, defs, good)
        supply = min(steady, yards)
        if supply - used >= qty:
            continue
        text = gettext(
            "この施設は全力で 1 ターンに{good}を {need} {unit}使います。この島で集まる見込みは"
            " {supply} {unit}で、今ある施設の分が {used} {unit}です。足りない分は、島の外から"
            "買えなければ動けません。"
        )
        out.append(_text(text, good, need=qty, supply=supply, used=used))
        if yards < steady:
            text = gettext(
                "回収業者を増やせば、{good}は続けて 1 ターンに {steady} {unit}まで集まる見込み"
                "です。"
            )
            out.append(_text(text, good, steady=steady))
    return out


def _text(text: str, good: str, turns: int | None = None, **amounts: int) -> str:
    """くず good の文。量（1000 分の 1）は見せる量に直す（書き方は UI-116）。"""
    defs = get_game().defs
    lang = display.defs_lang(defs)
    shown = {k: display.quantity_text(display.exact_amount(q, good)) for k, q in amounts.items()}
    return text.format(
        good=defs.name("goods", good, lang),
        unit=defs.unit_name(good, lang),
        turns=turns,
        **shown,
    )
