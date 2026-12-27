"""契約の荷の船（trade.contract_carriage、設計書 19 の段 1）の測り直し sh2-carriage-1227 の続きの集計。

sh2-carriage-1227 の README の「読み方」で、回す前に決めてあった続きの 2 つだけを読む。
- 線 1: 切の指紋を、差分を当てない土台（sh2-base-1227）の指紋 main-digests.json と比べる。1 回目は、記録の台本が、状態に
  残る運賃の率の表に行を足していたので、直した台本で 4 本だけ回し直す
- 線 9-7: 途中から入の崩れ・産出・人口・物価を、1 回目の 16 組（old16.json。1 回目の記録から写した数）と、新しい種の
  16 組を合わせた 32 組で読む。数え方と幅は 1 回目と同じ。崩れの幅（+30）は 16 組の合計の線なので、組の数に比べて直す
- ほかの表は参考（合否には使わない）"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"^sh3-(?P<arm>off|late|same)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)(?P<plain>-plain)?$")
PAIRS = 32
LAST = 50  # 「最後」に平均するターン数
SPAN = 50  # 時期ごとの表の幅
OUT_FROM, OUT_SHIPS, OUT_SHARE = 200, 10, 0.95  # 船が出払った月（前の線 10 の数え方。ここでは参考）
KEYS = ("output", "imports", "fleet", "busy")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def ratio(a: float, b: float) -> float:
    return a / b if b else (1.0 if not a else math.inf)


class Run:
    """1 本の走り（数え方は sh2-carriage-1227 の集計と同じ）。"""

    def __init__(self, probe: dict, summary: dict) -> None:
        self.rows = probe["rows"]
        self.first, self.switch = probe["first"], probe["switch"]
        self.digests = probe["digests"]
        self.collapse = sum(((summary.get("collapse") or {}).get("counts") or {}).values())
        self.end = int(self.rows[-1]["t"])

    def add(self, key: str, after: int, until: int | None = None) -> float:
        until = until or self.end
        return sum(r.get(key, 0.0) for r in self.rows if after < r["t"] <= until)

    def last(self, key: str) -> float:
        """最後の LAST ターンの平均。"""
        return self.add(key, self.end - LAST) / LAST

    def cpi(self) -> float:
        row = self.rows[-1]
        return ratio(row.get("cpi", 0.0), row.get("cpi_n", 0.0))


def all_out(run: Run) -> int:
    """OUT_FROM より後で、世界の船が OUT_SHIPS 隻以上あり、その OUT_SHARE 以上が出払ったターンの一番長い続き。"""
    best = streak = 0
    for r in run.rows:
        if r["t"] <= OUT_FROM:
            continue
        full = r.get("fleet", 0) >= OUT_SHIPS and r.get("busy", 0) >= OUT_SHARE * r["fleet"]
        streak = streak + 1 if full else 0
        best = max(best, streak)
    return best


def numbers(run: Run) -> dict:
    """合わせて読むのに要る数。"""
    spans = range(run.switch, run.end - SPAN + 1, SPAN)
    return {
        "end": run.end,
        "collapse": run.collapse,
        "output": run.last("output"),
        "population": run.rows[-1]["population"],
        "cpi": run.cpi(),
        "fleet": run.last("fleet"),
        "busy": run.last("busy"),
        "all_out": all_out(run),
        "orders": {k: run.add(f"ev_{k}", run.switch) for k in ("placed", "delivered", "late", "unpaid")},
        "spans": {str(lo + 1): {k: run.add(k, lo, lo + SPAN) / SPAN for k in KEYS} for lo in spans},
    }


def gap(pairs: list[dict], key: str) -> tuple[float, float]:
    """途中から入と切の差（切の合計に対する %）と、組ごとの差のばらつきから出した標準誤差。"""
    base = sum(p["off"][key] for p in pairs)
    parts = [100 * ratio(p["late"][key] - p["off"][key], base) for p in pairs]
    return sum(parts), math.sqrt(len(parts)) * statistics.stdev(parts) if len(parts) > 1 else math.inf


def growth(pairs: list[dict]) -> tuple[bool, str]:
    """線 9-7（数え方は 1 回目と同じ。崩れの幅は 16 組あたり）。"""
    limit = 30 * len(pairs) / 16
    collapse = sum(p["late"]["collapse"] - p["off"]["collapse"] for p in pairs)
    output = ratio(sum(p["late"]["output"] for p in pairs), sum(p["off"]["output"] for p in pairs))
    people = ratio(sum(p["late"]["population"] for p in pairs), sum(p["off"]["population"] for p in pairs))
    cpi = statistics.median(ratio(p["late"]["cpi"], p["off"]["cpi"]) for p in pairs)
    return (
        collapse <= limit and output >= 0.98 and people >= 0.98 and cpi <= 1.05,
        f"{len(pairs)} 組: 崩れ {collapse:+d}（許す幅 +{limit:.0f}）・実質の産出 {output:.4f} 倍・人口 {people:.4f} 倍・物価の中央の値 {cpi:.4f} 倍",
    )


def judge(old: dict, new: dict, same: dict, base: dict) -> dict:
    out: dict[str, tuple[bool | None, str]] = {}
    if set(same) != set(base):
        out["same"] = (None, f"比べる指紋がそろっていない（{len(same)} 本）")
    else:
        bad = [k for k, r in sorted(same.items()) if r.digests != base[k]]
        out["same"] = (not bad, f"{len(same)} 本のうち違う物 {len(bad)} 本" + (f"（{'・'.join(bad)}）" if bad else ""))
    pairs = [*old.values(), *new.values()]
    out["late_growth"] = growth(pairs) if len(pairs) == PAIRS else (None, f"そろった組が {len(pairs)} 組しかない")
    return out


def tables(old: dict, new: dict) -> list[str]:
    groups = {"1 回目の 16 組": list(old.values()), "新しい種の組": list(new.values())}
    groups = {k: v for k, v in groups.items() if v} | {"合わせて": [*old.values(), *new.values()]}
    lines = ["## 途中から入の、切との差（% は切の合計に対する差。± は組ごとの差のばらつきから出した標準誤差の 2 倍）", ""]
    lines += ["| 組 | 崩れ | 実質の産出（最後の 50 ターン） | 人口（最後のターン） | 海に出ている船 | 船の数 |", "|---|---|---|---|---|---|"]
    for name, pairs in groups.items():
        cells = [f"{a:+.2f} ± {2 * se:.2f}" for a, se in (gap(pairs, k) for k in ("output", "population", "busy", "fleet"))]
        lines.append(f"| {name}（{len(pairs)}） | {sum(p['late']['collapse'] - p['off']['collapse'] for p in pairs):+d} | " + " | ".join(cells) + " |")
    lines += ["", "## 時期ごとの、途中から入 ÷ 切（その時期に回っている組をまとめて）", ""]
    lines += ["| ターン | 組 | 実質の産出 | 輸入 | 船の数 | 海に出ている船 |", "|---|---|---|---|---|---|"]
    whole = groups["合わせて"]
    for lo in sorted({int(s) for p in whole for s in p["off"]["spans"]}):
        there = [p for p in whole if str(lo) in p["off"]["spans"]]
        cells = [
            f"{ratio(sum(p['late']['spans'][str(lo)][k] for p in there), sum(p['off']['spans'][str(lo)][k] for p in there)):.3f}" for k in KEYS
        ]
        lines.append(f"| {lo}〜{lo + SPAN - 1} | {len(there)} | " + " | ".join(cells) + " |")
    lines += ["", "## 組ごと（切 → 途中から入）", ""]
    lines += [
        "| 組 | 崩れ | 実質の産出（倍） | 人口（倍） | 物価（倍） | 船が出払った月の続き（T201 から） | 切り替えの後の注文（隻）: 頼んだ・届いた・期日に届かず取り消し・払えず取り消し |",
        "|---|---|---|---|---|---|---|",
    ]
    for key, p in [*sorted(old.items()), *sorted(new.items())]:
        a, b = p["off"], p["late"]
        ordered = " → ".join("・".join(f"{x['orders'][k]:.0f}" for k in ("placed", "delivered", "late", "unpaid")) for x in (a, b))
        cells = [f"{ratio(b[k], a[k]):.3f}" for k in ("output", "population", "cpi")]
        lines.append(f"| {key} | {a['collapse']} → {b['collapse']} | " + " | ".join(cells) + f" | {a['all_out']} → {b['all_out']} | {ordered} |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = load(Path(args.manifest))
    work = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    found: dict[str, dict] = {}
    same: dict[str, Run] = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        files = [work / p for p in info.get("artifacts", {}).values()]
        probe = next((p for p in files if p.name.endswith(".sh2.json") and p.exists()), None)
        summary = next((p for p in files if p.name.endswith(".json") and not p.name.endswith(".sh2.json") and p.exists()), None)
        if probe is None or summary is None:
            continue
        run = Run(load(probe), load(summary))
        key = f"{m['scenario']}-s{m['seed']}"
        if m["arm"] == "same":
            same[key + (m["plain"] or "")] = run
        else:
            found.setdefault(key, {})[m["arm"]] = numbers(run)
    old = load(HERE / "old16.json")
    new = {k: p for k, p in found.items() if len(p) == 2}
    verdicts = judge(old, new, same, load(HERE / "main-digests.json"))
    declared = [line["id"] for line in load(HERE / "tally.json")["lines"]]
    assert sorted(declared) == sorted(verdicts), (declared, sorted(verdicts))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.md").write_text("\n".join(tables(old, new)) + "\n", encoding="utf-8")
    word = {True: "pass", False: "fail", None: "hold"}
    result = {"lines": [{"id": i, "verdict": word[verdicts[i][0]], "note": verdicts[i][1]} for i in declared]}
    (out / "tally-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
