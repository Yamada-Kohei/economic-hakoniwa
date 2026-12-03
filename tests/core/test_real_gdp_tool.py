"""測りの集計の実質 GDP の数え方（tools/measure/real_gdp.py）。

物価指数がゼロ近くの島が 1 つあっても合計が跳ねず、除いた島が書き出されることを確かめる。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "measure"))

import real_gdp  # noqa: E402


def rows(island: int, gdp: float, cpi: float, population: int = 1000, turns=range(1, 11)):
    return [
        {"t": t, "island": island, "gdp": gdp, "cpi": cpi, "population": population} for t in turns
    ]


def test_island_real_gdp_skips_tiny_cpi_and_empty_islands():
    assert real_gdp.island_real_gdp(200.0, 200.0, 10) == 100.0
    assert real_gdp.island_real_gdp(200.0, 0.001, 10) is None
    assert real_gdp.island_real_gdp(200.0, 0.0, 10) is None
    assert real_gdp.island_real_gdp(200.0, 100.0, 0) is None


def test_one_island_with_tiny_cpi_does_not_dominate_the_total():
    data = rows(1, 1_000.0, 100.0) + rows(2, 2_000.0, 200.0) + rows(3, -500.0, 0.0001)
    s = real_gdp.summarize(data, last=5)
    assert s["total"] == 2_000.0  # 1,000 + 1,000。島 3 の -5 億は入らない
    assert s["median"] == 1_000.0
    assert set(s["excluded"]) == {3}
    assert s["excluded"][3]["turns"] == 5
    assert s["window"] == (6, 10)


def test_island_counted_only_in_turns_it_can_be_counted():
    data = rows(1, 1_000.0, 100.0, turns=range(1, 6)) + rows(1, 1_000.0, 1.0, turns=range(6, 11))
    s = real_gdp.summarize(data, last=10)
    assert s["islands"] == {1: 1_000.0}
    assert s["excluded"][1]["turns"] == 5
    assert s["excluded"][1]["first"] == 6


def test_paired_ratio_uses_same_islands():
    off = {1: 100.0, 2: 200.0, 3: 1e12}
    on = {1: 110.0, 2: 220.0, 3: 1.0}
    p = real_gdp.paired_ratio(off, on)
    assert p["median"] == 1.1
    assert p["islands"] == 3


def test_report_reads_series_files(tmp_path):
    a = tmp_path / "off.jsonl"
    b = tmp_path / "on.jsonl"
    a.write_text(
        "\n".join(json.dumps(r) for r in rows(1, 100.0, 100.0) + rows(2, 50.0, 0.01)),
        encoding="utf-8",
    )
    b.write_text(
        "\n".join(json.dumps(r) for r in rows(1, 110.0, 100.0) + rows(2, 60.0, 100.0)),
        encoding="utf-8",
    )
    text = real_gdp.report([a, b], last=5, floor=real_gdp.CPI_FLOOR, min_population=1)
    assert "除いた: 島 2" in text
    assert "同じ島どうしの比の中央値 1.1000（1 島）" in text


def test_one_turn_spike_does_not_move_the_island_value_and_is_listed():
    data = rows(1, 1_000.0, 100.0)
    data[7] = {**data[7], "gdp": 1e16}  # 8 ターン目だけ桁違い（plan 種 17 の島 22 の形）
    s = real_gdp.summarize(data, last=10)
    assert s["islands"][1] == 1_000.0
    assert [(e["island"], e["t"]) for e in s["spikes"]] == [(1, 8)]


def test_island_with_negative_gdp_is_listed():
    data = rows(1, 1_000.0, 100.0) + rows(2, -300.0, 100.0)
    s = real_gdp.summarize(data, last=10)
    assert s["negative"] == {2: -300.0}
    assert s["total"] == 1_000.0  # マイナスの島は合計に足さない
