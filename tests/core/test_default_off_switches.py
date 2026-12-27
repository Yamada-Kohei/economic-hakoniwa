"""既定が切の切り替えの一覧（docs/plan/default-off-switches.md）を確かめる。

game.yaml に `名前: false` の切り替えが増えたのに一覧の表 A に行が無いと落ちる（道具は
tools/spec/default_off_switches.py）。足すときの手順は一覧の「足し方」にある。
"""

from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "default_off_switches", REPO / "tools" / "spec" / "default_off_switches.py"
)
tool = importlib.util.module_from_spec(_spec)
sys.modules["default_off_switches"] = tool
_spec.loader.exec_module(tool)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_game_yaml_switches_are_all_listed():
    """game.yaml で既定が切の切り替えは、全部一覧の表 A にある（一覧にだけある物もない）。"""
    found = tool.problems(_read(tool.GAME_YAML), _read(tool.REGISTRY))
    assert found == [], (
        "既定が切の切り替えの一覧（docs/plan/default-off-switches.md）とずれています。"
        "足し方は一覧の先頭にあります:\n- " + "\n- ".join(found)
    )


GAME = textwrap.dedent(
    """\
    market:
      shortage_response: false   # 切
      state_bid_match: true      # 入
    trade:
      plan_fx_reserved: 0
      offtake:
        enabled: false           # 入れ子の下
        goods: [coal]
    autoplan:
      fiscal_consolidation: false
    """
)

REGISTRY = textwrap.dedent(
    """\
    ## 表 A: false が既定の切り替え

    | 名前 | 何をするか | W | 測り |
    |---|---|---|---|
    | `market.shortage_response` | a | b | c |
    | `trade.offtake.enabled` | a | b | c |

    ## 表 B: 0 で切

    | 名前 | 何をするか | W | 測り |
    |---|---|---|---|
    | `trade.plan_fx_reserved` | a | b | c |

    ## 入る予定

    | 名前 | 何をするか | W | 測り |
    |---|---|---|---|
    | `autoplan.fiscal_consolidation` | a | b | c |

    ## 入にした物

    | 名前 | わけ |
    |---|---|
    | `market.state_bid_match` | 入 |
    """
)


def _landed(registry: str) -> str:
    """「入る予定」の行を表 A へ移した後の一覧。"""
    pending_row = "| `autoplan.fiscal_consolidation` | a | b | c |\n"
    offtake_row = "| `trade.offtake.enabled` | a | b | c |\n"
    return registry.replace(pending_row, "").replace(offtake_row, offtake_row + pending_row)


def test_finds_off_booleans_including_nested_ones():
    keys = [s.key for s in tool.find_default_off(GAME)]
    assert keys == [
        "market.shortage_response",
        "trade.offtake.enabled",
        "autoplan.fiscal_consolidation",
    ]
    # 値が 0 の数や、入（true）は拾わない
    assert "trade.plan_fx_reserved" not in keys
    assert "market.state_bid_match" not in keys


def test_reads_off_words_as_off():
    keys = [s.key for s in tool.find_default_off("a:\n  x: off\n  y: no\n  z: 'false'\n")]
    assert keys == ["a.x", "a.y"]  # 引用符つきの文字列は真偽の値ではない


def test_pending_row_must_move_to_table_a_when_it_lands():
    found = tool.problems(GAME, REGISTRY)
    assert len(found) == 1
    assert "autoplan.fiscal_consolidation" in found[0]
    assert "表 A へ移して" in found[0]


def test_unlisted_switch_fails():
    game = GAME + "population:\n  return_to_land: false\n"
    registry = _landed(REGISTRY)
    found = tool.problems(game, registry)
    assert len(found) == 1
    assert "population.return_to_land" in found[0]
    assert "表 A にありません" in found[0]


def test_switch_turned_on_must_leave_table_a():
    game = GAME.replace("shortage_response: false", "shortage_response: true")
    registry = _landed(REGISTRY)
    found = tool.problems(game, registry)
    assert len(found) == 1
    assert "market.shortage_response" in found[0]
    assert "入にした物" in found[0]


def test_zero_switch_in_table_b_must_stay_zero():
    registry = _landed(REGISTRY)
    assert tool.problems(GAME, registry) == []
    found = tool.problems(GAME.replace("plan_fx_reserved: 0", "plan_fx_reserved: 1"), registry)
    assert len(found) == 1 and "trade.plan_fx_reserved" in found[0]
    missing = tool.problems(GAME.replace("plan_fx_reserved: 0", "other: 0"), registry)
    assert len(missing) == 1 and "game.yaml にありません" in missing[0]


def test_duplicate_rows_are_reported():
    registry = REGISTRY.replace(
        "| `market.shortage_response` | a | b | c |\n",
        "| `market.shortage_response` | a | b | c |\n| `market.shortage_response` | a | b | c |\n",
    )
    assert any("2 行" in line for line in tool.problems(GAME, registry))


def test_removed_rows_are_watched():
    """「消した物」の節に同じ名前が 2 行ある・表 A か表 B へ戻したのに行が残る、を知らせる。"""
    registry = _landed(REGISTRY) + textwrap.dedent(
        """
        ## 消した物（記録）

        | 名前 | 何をするか | W | 測り | 試験 |
        |---|---|---|---|---|
        | `market.old_rule` | a | b | c | d |
        """
    )
    assert tool.problems(GAME, registry) == []
    found = tool.problems(GAME, registry + "| `market.old_rule` | a | b | c | d |\n")
    assert len(found) == 1 and "消した物" in found[0] and "2 行" in found[0]
    for back in ("market.shortage_response", "trade.plan_fx_reserved"):
        found = tool.problems(GAME, registry.replace("market.old_rule", back))
        assert len(found) == 1 and back in found[0] and "消した物" in found[0]
