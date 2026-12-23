"""MCP の summary は、大きい国でも AI のアプリが途中で切らない大きさで返す（2026-12-05）。

Steam 版で AI をつないだ時、summary の答えが約 68KB あり、AI のアプリが途中で切って JSON として
読めなかった。公開世界の MCP も同じ道具なので、本体で小さくする。画面の API は替えない。
"""

from __future__ import annotations

import json

from server.game import get_game
from server.web import mcp, mcp_compact
from tests.server.test_ai_players import _keyed, _players, _tool


def _big() -> dict:
    return {
        "island": {"producible": [f"p{i}" for i in range(30)]},
        "indicators": [{"key": f"k{i}", "label": "あ" * 40} for i in range(60)],
        "goods": [{"good": f"g{i}", "name": "い" * 200} for i in range(60)],
        "gdp_breakdown": {"sides": ["う" * 3000 for _ in range(5)]},
        "facilities": {"slowdown": [{"text": "え" * 300} for _ in range(40)]},
        "todo": [{"text": "お"} for _ in range(3)],
        "turn": 12,
    }


def test_compact_summary_cuts_lists_then_drops_details():
    big = _big()
    out = mcp_compact.compact_summary(big)
    assert mcp_compact.size(out) < mcp_compact.SUMMARY_LIMIT + 1000
    assert len(out["indicators"]) == 24 and out["indicators_more"] == 36
    assert out.get("goods_more") == 48 or out["omitted"]["parts"].get("goods")
    assert out["facilities"]["slowdown_more"] == 32
    assert out["todo"] == big["todo"] and out["turn"] == 12
    assert out["omitted"]["parts"]["gdp_breakdown"] == "report page=economy"
    assert "full: true" in out["trimmed"]
    assert len(out["island"]["producible"]) == 30  # 全部が要る一覧は切らない
    assert len(big["indicators"]) == 60 and "slowdown_more" not in big["facilities"]  # 元は替えない


def test_long_order_queue_keeps_its_head_and_tells_where_to_read_the_rest(db):
    """行政力の高い国の長い命令の列（OV-30）だけで、答えが上限を超えない。列を置き換える前に全部を
    読むように、AI への説明にも書く（頭だけを送り直すと、残りが消える）。"""
    base = get_game().config.get("orders.base_queue")
    waiting = [{"id": i, "kind": "build_housing", "text": "住宅の建設" * 8} for i in range(72)]
    orders = {"admin_power": 6, "max_queue": 72, "pending": waiting, "last_results": []}
    big = {**_big(), "orders": orders}
    out = mcp_compact.compact_summary(big)
    assert [o["id"] for o in out["orders"]["pending"]] == list(range(base))
    assert out["orders"]["pending_more"] == 72 - base and out["orders"]["max_queue"] == 72
    assert mcp_compact.size(out) < mcp_compact.SUMMARY_LIMIT + 1000
    assert len(orders["pending"]) == 72 and "pending_more" not in orders  # 元は替えない
    for text in (mcp.INSTRUCTIONS, mcp.TOOLS_BY_NAME["set_orders"].description):
        assert "pending_more" in str(text) and "page=orders" in str(text)


def test_small_summary_is_untouched():
    small = {"indicators": [{"key": "a"}] * 30, "turn": 1}
    assert mcp_compact.compact_summary(small) is small


def test_mcp_summary_is_compacted_unless_full(world, monkeypatch):
    (owner, viewer, _), (island, _, _) = _players(world)
    from server.accounts import keys

    _, token = keys.issue(owner)
    ai = _keyed(token)
    monkeypatch.setattr(mcp_compact, "SUMMARY_LIMIT", 300)
    text, error = _tool(ai, "summary", island=island.id)
    assert not error
    small = json.loads(text)
    text, error = _tool(ai, "summary", island=island.id, full=True)
    assert not error
    full = json.loads(text)
    assert len(text.encode()) > 300
    assert mcp_compact.size(small) < mcp_compact.size(full)
    assert "omitted" in small or "trimmed" in small
    assert "omitted" not in full and "trimmed" not in full
    page = ai.get(f"/api/islands/{island.id}/summary").json()  # 画面の API は全部のまま
    assert "omitted" not in page
