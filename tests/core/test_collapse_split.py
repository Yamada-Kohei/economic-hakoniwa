"""崩れの表を「ターンの前後」と「島の体制」で分ける道具（台帳 P1）。

読むだけの道具なので、作った結果の JSON から、前後と体制の数が合い、数えない物（崩れに入れない
動き）が入らず、元の JSON を書き換えないことだけを確かめる。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "measure"))

import collapse_split  # noqa: E402


def found(kind: str, island: int, first: int, regime: str | None = "market") -> dict:
    line = (
        f"島 {island}（{regime}）: {kind}（{first} ターン目から）" if regime else f"{kind} {island}"
    )
    return {"kind": kind, "island": island, "first": first, "turns": 3, "what": [], "line": line}


def result(
    scenario: str, turns: int, items: list[dict], gate_lines: list[str] | None = None
) -> dict:
    return {
        "scenario": scenario,
        "seed": 1,
        "turns": turns,
        "collapse": {"start": 1, "counts": {}, "found": items, "trends": {"tech_spread": 9}},
        "windows": {str(turns): {"gate": {"lines": gate_lines or []}}},
    }


def test_split_by_turn_and_regime(tmp_path):
    items = [
        found("stockout", 1, 100, "market"),
        found("stockout", 2, 240, "planned"),  # 240 は前
        found("stockout", 3, 241, "planned"),  # 241 は後
        found("no_trade", 4, 300, "mixed"),
        found("firm_cascade", 5, 10, None),  # 崩れの行に体制がなく、関門の行にもない → 不明
        found("herding", 6, 50, None),  # 関門の行から体制を補う
    ]
    data = result("open", 500, items, ["島 6（planned）: 目安の外れ"])
    (tmp_path / "open-s1-t500.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")  # 読めない物は飛ばす
    before = (tmp_path / "open-s1-t500.json").read_bytes()

    counts = collapse_split.split_one(data)
    assert counts[("stockout", "before", "market")] == 1
    assert counts[("stockout", "before", "planned")] == 1
    assert counts[("stockout", "after", "planned")] == 1
    assert counts[("no_trade", "after", "mixed")] == 1
    assert counts[("firm_cascade", "before", "?")] == 1
    assert counts[("herding", "before", "planned")] == 1
    assert sum(counts.values()) == len(items)  # 崩れに入れない動き（trends）は入らない

    results = collapse_split.read_results([tmp_path])
    assert len(results) == 1
    text = collapse_split.render([("main", results)])
    assert "（1 組、うち 240 ターンより後まで回した組 1）" in text
    stock = next(line for line in text.splitlines() if line.startswith("| stockout"))
    # 以前（市場・混合・計画・不明）、後（市場・混合・計画・不明）、合計
    assert [c.strip() for c in stock.strip("|").split("|")] == [
        "stockout",
        "1",
        "0",
        "1",
        "0",
        "0",
        "0",
        "1",
        "0",
        "3",
    ]
    assert text.splitlines()[-1].startswith("| **合計**")

    out = tmp_path / "split.md"
    assert collapse_split.main([str(tmp_path), "--by-scenario", "--out", str(out)]) == 0
    assert "| open | stockout |" in out.read_text(encoding="utf-8")
    assert (tmp_path / "open-s1-t500.json").read_bytes() == before  # 元の結果は書き換えない


def test_short_runs_have_no_after_and_empty_input_fails(tmp_path):
    data = result("small", 120, [found("stockout", 1, 90, "market")])
    text = collapse_split.render([("short", [data])])
    assert "うち 240 ターンより後まで回した組 0" in text
    assert collapse_split.main([str(tmp_path)]) == 2  # 結果がなければ終了コード 2
