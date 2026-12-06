"""世界の写し（simulate --save）2 つが、株主の名簿のほかは 1 字も違わないかを確かめる。

株式市場の段 1 の 1a（株数と株主の名簿。設計書 16 SM-01）の確かめの道具です。名簿を足す前の版と
足した後の版で同じ場面・同じ種・同じターン数を回し、最後の写しを比べます。企業の記録の名簿の欄
（shares・issued・listed）だけを外して、世界の状態・統計・市場・約定がみな同じなら「同じ」です。
後の写しについて、名簿の確かめ（出した株 = 名簿の株数の和）と、株主が資本家階級だけか（比べの
前提）も見ます。写しの横に同じ名前の結果の JSON（--out）と時系列（--series）があれば、それも
比べます（結果は指紋と秒数の欄のほか、時系列はバイトまで）。1 つでも違えば終了コード 1。

    python tools/measure/same_snapshots.py before/plan-s1.snap.json after/plan-s1.snap.json
    python tools/measure/same_snapshots.py before/ after/     # フォルダの中の同じ名前の写しを全部
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import Any

REGISTER_KEYS = ("shares", "issued", "listed")  # economy/shares.py の SHARES・ISSUED・LISTED
OWNERS = "hh:owners"
PARTS = ("world", "stats", "markets", "trades")


def read(path: Path) -> dict[str, Any]:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def firms_of(data: dict[str, Any]) -> list[tuple[Any, str, dict[str, Any]]]:
    """写しの中の企業の記録（島, 番号, 記録）。"""
    out = []
    for island in data["world"]["islands"]:
        for key, rec in island["economy"].get("firms", {}).items():
            out.append((island["id"], key, rec))
    return out


def strip(data: dict[str, Any]) -> dict[str, Any]:
    """名簿の欄を外した写し（元は書き換えない）。"""
    data = json.loads(json.dumps(data))
    for _, _, rec in firms_of(data):
        for key in REGISTER_KEYS:
            rec.pop(key, None)
    return data


def first_difference(a: Any, b: Any, where: str = "") -> str | None:
    """初めに違う所の場所と値（同じなら None）。"""
    if type(a) is not type(b):
        return f"{where}: 型が違う（{type(a).__name__} と {type(b).__name__}）"
    if isinstance(a, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a or key not in b:
                return f"{where}/{key}: 片方にしかない"
            found = first_difference(a[key], b[key], f"{where}/{key}")
            if found:
                return found
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{where}: 長さが違う（{len(a)} と {len(b)}）"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            found = first_difference(x, y, f"{where}[{i}]")
            if found:
                return found
        return None
    return None if a == b else f"{where}: {a!r} と {b!r}"


def register_notes(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """写しの名簿の様子（知らせ）と問題。"""
    notes: list[str] = []
    problems: list[str] = []
    private = with_register = others = shares_total = 0
    for island, key, rec in firms_of(data):
        table = rec.get("shares") or {}
        if rec.get("owner") != "private":
            if table:
                problems.append(f"島 {island} の国営企業 {key} が名簿を持っている")
            continue
        private += 1
        if not table:
            continue
        with_register += 1
        shares_total += sum(table.values())
        if sum(table.values()) != rec.get("issued"):
            problems.append(f"島 {island} の企業 {key}: 出した株が名簿の株数の和と違う")
        if any(count <= 0 for count in table.values()):
            problems.append(f"島 {island} の企業 {key}: 株数が 1 より小さい株主がいる")
        if set(table) != {OWNERS}:
            others += 1
    notes.append(
        f"民営の企業 {private} 社のうち名簿あり {with_register} 社、株の合計 {shares_total}"
    )
    if others:
        problems.append(f"株主が資本家階級だけでない企業が {others} 社（比べの前提が崩れている）")
    return notes, problems


def compare(before: Path, after: Path) -> tuple[bool, list[str]]:
    """同じか、と中身の行。"""
    a, b = read(before), read(after)
    lines: list[str] = []
    same = True
    sa, sb = strip(a), strip(b)
    for part in PARTS:
        found = first_difference(sa.get(part), sb.get(part), part)
        if found:
            same = False
            lines.append(f"違う: {found}")
    notes, problems = register_notes(b)
    lines += notes
    if problems:
        same = False
        lines += [f"問題: {p}" for p in problems]
    return same, lines


RESULT_SKIP = ("digest", "code_fingerprint", "seconds")  # 名簿や版や時間で違って当たり前の欄


def compare_siblings(before: Path, after: Path) -> tuple[bool, list[str]]:
    """写しの横の結果の JSON（--out）と時系列（--series）も比べる（両方にあるときだけ）。結果の
    JSON は、状態の指紋・計算の中身の指紋・かかった秒数のほかが同じ、時系列はバイトまで同じ。"""
    lines: list[str] = []
    same = True
    stem = before.name.split(".snap.json")[0]
    a_out, b_out = before.with_name(f"{stem}.json"), after.with_name(f"{stem}.json")
    if a_out.exists() and b_out.exists():
        a, b = read(a_out), read(b_out)
        for key in RESULT_SKIP:
            a.pop(key, None)
            b.pop(key, None)
        found = first_difference(a, b, "結果")
        same = same and not found
        lines.append(f"違う: {found}" if found else "結果の JSON も同じ（指紋と秒数の欄のほか）")
    a_series, b_series = before.with_name(f"{stem}.jsonl"), after.with_name(f"{stem}.jsonl")
    if a_series.exists() and b_series.exists():
        equal = a_series.read_bytes() == b_series.read_bytes()
        same = same and equal
        lines.append("時系列もバイトまで同じ" if equal else "違う: 時系列")
    return same, lines


def pairs(first: Path, second: Path) -> list[tuple[str, Path, Path]]:
    if first.is_file():
        return [(first.name, first, second)]
    names = sorted(p.name for p in first.glob("*.snap.json*") if (second / p.name).exists())
    return [(name, first / name, second / name) for name in names]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("before", help="名簿を足す前の版の写し（かフォルダ）")
    parser.add_argument("after", help="足した後の版の写し（かフォルダ）")
    args = parser.parse_args(argv)
    found = pairs(Path(args.before), Path(args.after))
    if not found:
        print("比べる写しがありません")
        return 2
    failed = 0
    for name, before, after in found:
        same, lines = compare(before, after)
        also, more = compare_siblings(before, after)
        same, lines = same and also, lines + more
        failed += 0 if same else 1
        print(f"{name}: {'同じ（名簿のほかは 1 字も違わない）' if same else '違う'}")
        for line in lines:
            print(f"  {line}")
    print(f"{len(found)} 組のうち、違う組 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
