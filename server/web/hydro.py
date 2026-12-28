"""水力発電所の水の見せ方（FM-45・FM-87。UI-127）。

地図のマスの欄・施設のページ・施設の一覧・電力の注意が、同じ数と同じ文を使います。水の計算は
hakoniwa_core/nature.py にあり、ここは見せるだけです。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature
from hakoniwa_core.dates import is_year_end
from hakoniwa_core.economy import is_stopped
from hakoniwa_core.state import Facility
from server.game import get_game
from server.web import display
from server.world import models as m
from server.world.repository import facility_from_row, load_island

# 水力の出せる量の合計が、平年の年の平均のこの割合に届かないときだけ、電力の注意に水のことを書く
# （年の平均の前後のわずかな上げ下げを、電力が足りないわけのように見せない）
SCARCE = 0.95


def water_spec(kind: str, recipe: str) -> Mapping[str, Any] | None:
    """施設の種類と作り方の、川の水の決まり（水力発電所でなければ None）。"""
    recipes = get_game().defs.facilities.get(kind, {}).get("recipes", {})
    return nature.water_spec(recipes.get(recipe, {}))


def plant(row: m.Island, f: m.Facility | Facility) -> dict[str, Any] | None:
    """水力発電所 f の水（ほかの施設は None）: 今月使う水 percent・場所の年の平均 site・今年の雨
    year（どれも %）と、ダムの湖の水 lake・ためられる量 storage（全力の水の何か月分か。W-154）と、
    この先 1 年でいちばん水の少ない月 low。rows は画面に出す行（見出しと文）。集水域は周りのマスの
    地形で決まり、近くの水力発電所と水を分け合うので、島の全部を読む。"""
    spec = water_spec(f.kind, f.recipe)
    if spec is None:
        return None
    defs, island = get_game().defs, load_island(row)
    here = nature.water_factor(island, defs, spec, f.x, f.y, weather=False)
    out: dict[str, Any] = {
        "kind": f.kind,
        "kind_name": defs.name("facilities", f.kind, display.defs_lang(defs)),
        "percent": round(nature.water_factor(island, defs, spec, f.x, f.y) * 100),
        "year": round(nature.rain_year(island) * 100),
        "site": round(here * 100),
    }
    lake = nature.lake_of(island, defs, spec, f.x, f.y)
    if lake is not None:
        out["lake"] = round(lake, 1)
        out["storage"] = spec["storage"]
    ahead = nature.months_ahead(island, defs, f.x, f.y, row.world.turn)
    if ahead:
        low = min(ahead)
        out["low"] = {
            "turn": row.world.turn + 1 + ahead.index(low),
            "percent": round(low * 100),
        }
    # 12 月のターンの後は、先 1 年の雨がもう決まっている（ほかの月は、年明けの後を平年並みとみる）
    out["rows"] = _rows(out, rain_known=is_year_end(row.world.turn))
    return out


def _rows(water: dict[str, Any], rain_known: bool) -> list[dict[str, str]]:
    if "lake" not in water:  # 季節の流れを見ない世界と、湖の水がまだ決まっていない発電所
        text = gettext("{percent}%（場所は {site}%、今年の雨は平年の {year}%）")
        rows = [(gettext("水の量（全力に対して）"), text.format(**water))]
    else:
        text = gettext(
            "{percent}%。稼働率とは別に、出力に掛かります"
            "（場所は年の平均で {site}%、今年の雨は平年の {year}%）"
        )
        lake = gettext("全力の水の {lake} か月分（ためられるのは {storage} か月分）")
        rows = [
            (gettext("今月の水の量（全力に対して）"), text.format(**water)),
            (gettext("ダムの湖の水"), lake.format(**water)),
        ]
    low = water.get("low")
    if low is not None:
        text = (
            gettext("1 年を通して全力で動ける見込みです")
            if low["percent"] >= 100
            else gettext("水がいちばん少ないのは{turn}で、全力の {percent}% の見込みです")
        )
        if not rain_known:
            text += gettext("（年が明けた後の雨は平年並みとみた計算）")
        when = display.turn_text(low["turn"])
        rows.append((gettext("この先 1 年の水"), text.format(turn=when, percent=low["percent"])))
    return [{"label": label, "text": text} for label, text in rows]


def _storage(f: Facility) -> float | None:
    """季節の流れを見て動いた水力発電所 f の、湖にためられる水（全力の水の何か月分か）。季節の流れを
    見ない世界と、完成してからまだ動く月が来ていない発電所と、ほかの施設は None。"""
    spec = water_spec(f.kind, f.recipe)
    return spec.get("storage") if spec is not None and nature.FLOW in f.ext else None


def month(f: Facility) -> dict[str, Any] | None:
    """施設の一覧に出す、水力発電所 f の今月の水（マスを読まずに分かる分。_storage が None なら
    None）。"""
    storage = _storage(f)
    if storage is None:
        return None
    percent = round(f.ext[nature.FLOW]["release"] * 100 / nature.FULL)
    return {
        "percent": percent,
        "lake": round(f.ext.get(nature.LAKE, 0) / nature.FULL, 1),
        "storage": storage,
        "text": gettext("今月の水 {percent}%").format(percent=percent),
    }


def shortage_note(row: m.Island) -> str:
    """電力が足りないときの注意に添える文: 動いている水力発電所の今月の水で出せる量の合計が、平年の
    年の平均より少なければ、その割合。水が足りているときと、水力発電所のない島では空。"""
    game = get_game()
    defs, power = game.defs, game.config.get("power.good")
    plants = [
        f
        for f in map(facility_from_row, row.facilities.filter(built=True))
        if _storage(f) is not None and not is_stopped(f)
    ]
    if all(f.ext[nature.FLOW]["release"] >= nature.FULL for f in plants):
        return ""
    island = load_island(row)
    now = usual = 0.0
    for f in plants:
        full = fac.recipe_of(defs, f)["outputs"].get(power, 0)
        spec = water_spec(f.kind, f.recipe) or {}
        now += full * f.ext[nature.FLOW]["release"] / nature.FULL
        usual += full * nature.water_outlook(island, defs, spec, f.x, f.y, weather=False)
    if usual <= 0 or now >= usual * SCARCE:
        return ""
    return gettext("水力発電所の水が少なく、出せる量は平年の平均の {percent}% です").format(
        percent=math.floor(now / usual * 100 + 1e-9)
    )
