"""w203-why4-1220 の集計（受付の自動集計）。

記録だけの回しなので、合否の線は 1 本だけ: 37 本の最後のターンの状態の指紋（digest）が、w203-jitter2-1219 の
同じ引数の本（expected.json）と全部同じで、足した記録（.why-island.json・.why-fac.json・.why-shops.json）がそろって
読めること。.why-shops.json は、名簿の時点（T1・101・201…）が全部そろい、名簿の店の数が .why-island.json の同じ
ターンの動いている店（商店と百貨店）の数と合い、区切りの行の census が 1 の数が名簿の店の数と合うことも見る。
全部そろえば pass、digest の違う本・欠け・読めない記録が 1 つでもあれば hold（記録がゲームの中身を変えたか、
回し方が違う。見てから決める）。小売と連鎖倒産のわけの読みは、この台本ではしない（担当が記録を読んで書く）。

table.md には本ごとに、digest と code_fingerprint の照らし、島の行の数、差し押さえと閉鎖の件の数（店かどうか別）、
名簿の時点と行の数、区切りの行の数、店の参入の行の数、記録の大きさを並べる。code_fingerprint は参考（判定には使わない）。

使い方:
    python tally.py --manifest MANIFEST.json --out OUT_DIR    （受付の集計）
    python tally.py --local DIR --out OUT_DIR                 （手元。DIR に <name>.json などを置く）
    --expected FILE で照らす先を替えられる（手元の確かめ用）。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
from collections import Counter
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = re.compile(r"^why4-(?:on|off)(?:1985|1995|2005|2015)-(?:long|full)-[a-z]+-s[0-9]+$")
SUFFIXES = (
    ("island", ".why-island.json"),
    ("fac", ".why-fac.json"),
    ("shops", ".why-shops.json"),
    ("json", ".json"),
)
LINE = "w203-why4-same"


def _load(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _slot(name: str, base: str) -> str | None:
    if not base.startswith(name):
        return None
    rest = base[len(name) :]
    for key, suffix in SUFFIXES:
        if rest == suffix:
            return key
    return None


def runs_from_manifest(man_path: str) -> dict[str, dict[str, str]]:
    man = _load(man_path)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(man_path))
    out: dict[str, dict[str, str]] = {}
    for name, info in (man.get("runs") or {}).items():
        if not NAME.match(name):
            continue
        slot: dict[str, str] = {}
        for p in (info.get("artifacts") or {}).values():
            key = _slot(name, os.path.basename(p))
            if key:
                slot[key] = p if os.path.isabs(p) else os.path.join(base, p)
        out[name] = slot
    return out


def runs_from_dir(d: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for p in sorted(glob.glob(os.path.join(d, "why4-*.json"))):
        bn = os.path.basename(p)
        for key, suffix in SUFFIXES:
            if bn.endswith(suffix):
                name = bn[: -len(suffix)]
                if NAME.match(name):
                    out.setdefault(name, {})[key] = p
                break
    return out


def _mb(path: str) -> float:
    return round(os.path.getsize(path) / 1e6, 1)


def check_run(name: str, exp: dict[str, Any], slot: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    row: dict[str, Any] = {"name": name, "source": exp["source"]}
    problems: list[str] = []
    for key, suffix in SUFFIXES:
        if key not in slot:
            problems.append(f"{name}: {suffix} が無い")
    if "json" in slot:
        try:
            d = _load(slot["json"])
            row["digest"] = d.get("digest")
            row["fp"] = d.get("code_fingerprint")
            row["turns"] = d.get("turns")
            row["seconds"] = d.get("seconds")
            if d.get("digest") != exp["digest"]:
                problems.append(f"{name}: digest が {exp['source']} と違う（{str(d.get('digest'))[:16]} と {exp['digest'][:16]}）")
            if d.get("turns") != exp["turns"]:
                problems.append(f"{name}: ターンの数が違う（{d.get('turns')} と {exp['turns']}）")
        except (OSError, ValueError) as exc:
            problems.append(f"{name}: .json が読めない（{exc.__class__.__name__}）")
    if "island" in slot:
        try:
            d = _load(slot["island"])
            width = len(d["columns"])
            rows = d["rows"]
            n = sum(len(v) for v in rows.values())
            bad = sum(1 for v in rows.values() for r in v if len(r) != width)
            last = max((r[0] for v in rows.values() for r in v), default=None)
            row["islands"] = len(rows)
            row["regimes"] = dict(Counter(d.get("regimes", {}).values()))
            row["island_rows"] = n
            row["island_last_t"] = last
            row["island_mb"] = _mb(slot["island"])
            cols = d["columns"]
            i_run, j_run = cols.index("shop.run"), cols.index("store.run")
            running: Counter = Counter()
            for v in rows.values():
                for r in v:
                    running[r[0]] += (r[i_run] or 0) + (r[j_run] or 0)
            row["_running"] = running
            if bad:
                problems.append(f"{name}: .why-island.json の列の数の合わない行が {bad} 行")
            if n == 0:
                problems.append(f"{name}: .why-island.json に行が無い")
            if row.get("turns") is not None and last != row["turns"]:
                problems.append(f"{name}: .why-island.json の最後のターン {last} がターンの数 {row['turns']} と違う")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{name}: .why-island.json が読めない（{exc.__class__.__name__}）")
    if "fac" in slot:
        try:
            d = _load(slot["fac"])
            width = len(d["columns"])
            ev = d["events"]
            kinds = Counter((e["what"], bool(e.get("shop"))) for e in ev)
            bad = sum(1 for e in ev for r in e["rows"] if len(r) != width)
            over = sum(1 for e in ev if len(e["rows"]) > d["window"])
            row["seized_shop"] = kinds[("seized", True)]
            row["seized_other"] = kinds[("seized", False)]
            row["closing_shop"] = kinds[("closing", True)]
            row["fac_mb"] = _mb(slot["fac"])
            if bad or over:
                problems.append(f"{name}: .why-fac.json の行の形が合わない（列 {bad}・窓より長い {over}）")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{name}: .why-fac.json が読めない（{exc.__class__.__name__}）")
    if "shops" in slot:
        try:
            d = _load(slot["shops"])
            block = d["block"]
            cw, sw, ew = len(d["census_columns"]), len(d["columns"]), len(d["entry_columns"])
            census, blocks, entry = d["census"], d["blocks"], d["entry"]
            bad = (
                sum(1 for r in census if len(r) != cw)
                + sum(1 for r in blocks if len(r) != sw)
                + sum(1 for r in entry if len(r) != ew)
            )
            ti = d["census_columns"].index("t")
            points = Counter(r[ti] for r in census)
            ci, bi = d["columns"].index("census"), d["columns"].index("t0")
            flagged = Counter(r[bi] for r in blocks if r[ci] == 1)
            row["census_points"] = len(points)
            row["census_rows"] = len(census)
            row["block_rows"] = len(blocks)
            row["entry_rows"] = len(entry)
            row["shops_mb"] = _mb(slot["shops"])
            if bad:
                problems.append(f"{name}: .why-shops.json の列の数の合わない行が {bad} 行")
            if not blocks or not entry:
                problems.append(f"{name}: .why-shops.json に区切りか参入の行が無い")
            off = sorted(t for t in points if (t - 1) % block != 0)
            if off:
                problems.append(f"{name}: .why-shops.json の名簿に区切りの初めでない時点 {off[:5]}")
            # 名簿の店の数を、島の記録の同じターンの動いている店（商店と百貨店）の数と照らす。動いている店が
            # 0 軒の時点（建国から始まる組の T1 など）は名簿の行も 0 で正しい
            turns = row.get("turns")
            first = d.get("first_t")
            running = row.get("_running")
            if isinstance(turns, int) and isinstance(first, int) and running is not None:
                want = [t for t in range(first, turns + 1) if (t - 1) % block == 0]
                diff = [t for t in sorted(set(want) | set(points)) if running.get(t, 0) != points.get(t, 0)]
                if diff:
                    problems.append(f"{name}: 名簿の店の数が .why-island.json の動いている店の数と違う時点 {diff[:5]}")
                row["census_points"] = sum(1 for t in want if points.get(t, 0) > 0)
            if flagged != points:
                problems.append(f"{name}: 区切りの行の census の数が名簿の店の数と合わない")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{name}: .why-shops.json が読めない（{exc.__class__.__name__}）")
    row.pop("_running", None)
    return row, problems


def build(expected: dict[str, dict[str, Any]], runs: dict[str, dict[str, str]]) -> tuple[str, dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for name, exp in expected.items():
        if name not in runs:
            problems.append(f"{name}: 成果物が 1 つも無い")
            rows.append({"name": name, "source": exp["source"]})
            continue
        row, probs = check_run(name, exp, runs[name])
        rows.append(row)
        problems += probs
    extra = sorted(set(runs) - set(expected))
    problems += [f"{n}: 頼みに無い本" for n in extra]
    same = sum(1 for r in rows if r.get("digest") is not None and r.get("digest") == expected[r["name"]]["digest"])
    fp_same = sum(1 for r in rows if r.get("fp") is not None and r.get("fp") == expected[r["name"]]["code_fingerprint"])
    lines = [
        "# w203-why4-1220: 小売の倒産と連鎖倒産のわけを見る記録だけの回し（100 ターンごとの店の名簿つき）",
        "",
        f"digest が w203-jitter2-1219 の同じ引数の本と同じ: {same} / {len(expected)} 本"
        f"（code_fingerprint が同じ: {fp_same} 本、参考）",
        "",
        "| 本 | 元の本 | digest | 島 | 島の行 | 最後のターン | 店の差し押さえ | ほかの差し押さえ | 店の閉鎖 | 名簿の時点 | 名簿の行 "
        "| 区切りの行 | 参入の行 | 島の記録 MB | 施設の記録 MB | 店の記録 MB | 秒 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        exp = expected[r["name"]]
        if r.get("digest") is None:
            dg = "無い"
        elif r["digest"] == exp["digest"]:
            dg = f"同じ `{exp['digest'][:8]}`"
        else:
            dg = f"**違う** `{str(r['digest'])[:8]}`（元 `{exp['digest'][:8]}`）"
        cells = [
            r["name"],
            r["source"],
            dg,
            r.get("islands", ""),
            r.get("island_rows", ""),
            r.get("island_last_t", ""),
            r.get("seized_shop", ""),
            r.get("seized_other", ""),
            r.get("closing_shop", ""),
            r.get("census_points", ""),
            r.get("census_rows", ""),
            r.get("block_rows", ""),
            r.get("entry_rows", ""),
            r.get("island_mb", ""),
            r.get("fac_mb", ""),
            r.get("shops_mb", ""),
            round(r["seconds"]) if isinstance(r.get("seconds"), (int, float)) else "",
        ]
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    lines.append("")
    if problems:
        lines.append("## 見つかった食い違い（判定は保留）")
        lines.append("")
        lines += [f"- {p}" for p in problems]
        lines.append("")
    verdict = "pass" if not problems and same == len(expected) else "hold"
    note = (
        f"{len(expected)} 本とも digest が w203-jitter2-1219 の同じ引数の本と同じで、記録がそろった（記録はゲームの中身を変えていない）"
        if verdict == "pass"
        else f"食い違い {len(problems)} 件（table.md）。digest が同じ本 {same} / {len(expected)}"
    )
    return "\n".join(lines), {"lines": [{"id": LINE, "verdict": verdict, "note": note}]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--local")
    ap.add_argument("--out", required=True)
    ap.add_argument("--expected", default=os.path.join(HERE, "expected.json"))
    a = ap.parse_args()
    expected = _load(a.expected)["runs"]
    if a.manifest:
        runs = runs_from_manifest(a.manifest)
    elif a.local:
        runs = runs_from_dir(a.local)
    else:
        raise SystemExit("--manifest か --local が要る")
    table, result = build(expected, runs)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(table + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main()
