"""MCP の summary の答えを、AI のアプリが途中で切らない大きさにする。

2026-12-05 Steam 版で AI をつないだ時、summary の答えが約 68KB あり、AI のアプリが途中で切って
JSON として読めなかった（本人の確かめ）。summary は公開世界の MCP も同じ道具なので、ここで直す。

- 答えが SUMMARY_LIMIT（UTF-8 のバイト）以下なら何もしない。
- 超えたら、長い一覧を頭の数件にし、外した数を「<名前>_more」に書く。
- それでも超えたら、詳しい所（GDP の内訳・企業など）から外し、omitted に「それを読む道具」を書く。
- 全部ほしい時は summary に full: true を渡す（compact しない）。

画面（/api/islands/<島>/summary）の答えは替えない。MCP の道具の答えだけを小さくする。
"""

from __future__ import annotations

import json
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.utils.translation import gettext

# AI のアプリが道具の答えを切る所よりずっと下に置く
SUMMARY_LIMIT = 20_000
# 長くなる一覧と、頭の何件まで残すか（名前の道筋。島の資源など、全部が要る一覧は切らない）
CUTS: dict[tuple[str, ...], int] = {
    ("indicators",): 24,
    ("goods",): 12,
    ("events",): 12,
    ("notable_changes",): 12,
    ("losing",): 8,
    ("bonds_due",): 8,
    ("facilities", "slowdown"): 8,
    ("facilities", "fuel_short"): 8,
    ("facilities", "construction"): 8,
    ("firms", "list"): 5,
    ("trade", "partners"): 5,
    # 命令の列は、行政力の高い国ほど長く並べられる（OV-30。行政力 6 なら 72 件）。長い列だけで答えが
    # 上限を超えないように、どの国でも並べられる数（orders.base_queue）まで。全部は report の orders
    ("orders", "pending"): 30,
    ("contract_cargo", "short"): 5,
    ("contract_cargo", "short_for"): 5,
}
# それでも大きい時に外す順（前ほど先に外す）と、外した物を読む道具
DROP_ORDER = (
    ("gdp_breakdown", "report page=economy"),
    ("firms", "report page=economy"),
    ("yields", "report page=economy"),
    ("yield_capped_buckets", "report page=facilities"),
    ("food_security", "report page=market"),
    ("population_changes", "stats"),
    ("happiness", "stats"),
    ("military", "report page=military"),
    ("retail", "report page=market"),
    ("services", "report page=market"),
    ("public_works", "report page=facilities"),
    ("budget_shares", "report page=fiscal"),
    ("contract_cargo", "report page=trade"),
    ("trade", "report page=trade"),
    ("goods", "report page=market"),
    ("facilities", "report page=facilities"),
)


def size(value: Any) -> int:
    """MCP の答えにした時の大きさ（mcp._dump と同じ書き方の UTF-8 のバイト）。"""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), cls=DjangoJSONEncoder)
    return len(text.encode("utf-8"))


def _cut_lists(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """CUTS の一覧を頭の数件にし、外した数を「<名前>_more」に書く。切ったかも返す。"""
    data = dict(data)
    cut = False
    for path, limit in CUTS.items():
        parent = data
        for key in path[:-1]:
            child = parent.get(key)
            if not isinstance(child, dict):
                break
            parent[key] = child = dict(child)  # 元の答えは替えない
            parent = child
        else:
            name = path[-1]
            value = parent.get(name)
            if isinstance(value, list) and len(value) > limit:
                parent[name] = value[:limit]
                parent[f"{name}_more"] = len(value) - limit
                cut = True
    return data, cut


def compact_summary(data: Any, limit: int | None = None) -> Any:
    """summary の答えを limit（既定は SUMMARY_LIMIT）に収まるまで小さくする（収まればそのまま）。"""
    limit = SUMMARY_LIMIT if limit is None else limit
    if not isinstance(data, dict) or size(data) <= limit:
        return data
    data, cut = _cut_lists(data)
    omitted: dict[str, str] = {}
    for key, tool in DROP_ORDER:
        if size(data) <= limit:
            break
        if key in data:
            data.pop(key)
            omitted[key] = tool
    if omitted:
        data["omitted"] = {
            "note": gettext("答えを小さくするために外した所と、それを読む道具"),
            "parts": omitted,
        }
    if cut:
        data["trimmed"] = gettext(
            "長い一覧は頭の数件だけです（<名前>_more が残りの数）。"
            "全部は report・stats か、summary の full: true で読めます。"
        )
    return data
