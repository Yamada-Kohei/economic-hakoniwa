"""switches-short-1227 の集計: 同じ世界どうしで、切（いまの main）との差を見る。

python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
python3 tally.py --dir <成果物のフォルダ> --out <出力>   （手元で読むとき）
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

NAME = re.compile(r"^sw-(?P<arm>[a-z0-9]+)-(?P<world>[a-z]+-s\d+)$")
TITLE = {
    "off": "切（いまの main）",
    "all": "3 つとも入（#961）",
    "rl": "管財人だけ入",
    "rc": "製油所だけ入",
}
KEYS = {
    "chem": "化学品の品切れの月",
    "fuel": "燃料の品切れの月",
    "gone": "品切れの月（どの財も）",
    "count": "崩れの件数",
    "banks": "銀行の破綻",
    "output": "実質の産出（100 万）",
    "crude": "原油の品切れの月",
    "population": "人口（万）",
    "jobless": "失業（万）",
    "factory": "工場が原料を買えなかった割合（49 か月目から、%）",
    "household": "家計が買えなかった割合（同、%）",
}
SPREAD = ("chem", "fuel", "gone", "count", "banks")  # 差の平均 ÷ 標準誤差で見る数
LIMIT = 2.0
OUTPUT = 0.98  # 実質の産出の合計は、切のこの割合以上
USED = 0.01  # 化学品寄りの施設×ターンがこの割合に届かなければ、製油所は確かめられていない
PERIODS = ((1, 96), (97, 192), (193, 300))
MOVES = {
    "refineries": "製油所×ターン",
    "petro": "うち化学品寄り",
    "receivers": "管財人の施設×ターン",
    "firms.receiver_converted": "清算に移った数",
    "receivership.written_down": "損に数えた額（100 万）",
    "labor.dismissed": "解雇（万人）",
}
SCALE = {"receivership.written_down": 1e6, "labor.dismissed": 1e4}


def read(folder: Path, name: str) -> dict | None:
    main, probe = folder / f"{name}.json", folder / f"{name}.sh.json"
    if not main.exists() or not probe.exists():
        return None
    g, d = json.loads(main.read_text("utf-8")), json.loads(probe.read_text("utf-8"))
    curve, at = g["curve"], {c: i for i, c in enumerate(d["columns"])}
    last = curve[-3:]  # 終わりの 3 つ（276・288・300 ターン目）
    turns = d["turns"]

    def total(column: str, first: int = 1, end: int = 10**9) -> float:
        k = at[column]
        return sum(t[k] or 0 for t in turns if first <= t[0] <= end)

    row = {
        "chem": total("gone.chemicals"),
        "fuel": total("gone.fuel"),
        "crude": total("gone.crude_oil"),
        "gone": total("gone"),
        "count": sum(g["collapse"]["counts"].values()),
        "banks": total("banks.failed"),
        "output": sum(c["output.real"] for c in last) / len(last) / 1e6,
        "population": curve[-1]["population"] / 1e4,
        "jobless": curve[-1]["jobless"] / 1e4,
        "goods": {k: v[3] for k, v in d["any"].items()},
        "kinds": dict(g["collapse"]["counts"]),
        "moves": {k: total(k) / SCALE.get(k, 1) for k in MOVES} | d["petro"],
        "parts": {
            f"{a}〜{b}": [total(f"gone.{x}", a, b) for x in ("chemicals", "fuel", "crude_oil")]
            + [total("gone", a, b), total("refineries", a, b), total("petro", a, b)]
            for a, b in PERIODS
        },
    }
    for key, cat in (("factory", "inputs|b"), ("household", "household|b")):
        want, got = d["unmet"].get(cat, (0, 0))
        row[key] = (1 - got / want) * 100 if want else 0.0
    plants: dict[str, int] = {}
    for k, n in d["fac"].get(str(g["turns"] // 12 * 12), {}).items():
        kind = k.split(":")[0] + ("（工事中）" if k.endswith(":site") else "")
        plants[kind] = plants.get(kind, 0) + n
    row["plants"] = plants
    return row


def spread(values: list[float]) -> tuple[float, float, float]:
    """平均・標準誤差・平均 ÷ 標準誤差。"""
    n = len(values)
    if n < 2:
        return 0.0, 0.0, 0.0
    mean = sum(values) / n
    error = math.sqrt(sum((x - mean) ** 2 for x in values) / (n - 1) / n)
    return mean, error, mean / error if error else 0.0


def both(data: dict, *arms: str) -> list[str]:
    return sorted(w for w in data.get(arms[0], {}) if all(w in data.get(a, {}) for a in arms))


def compare(data: dict, a: str, b: str, key: str) -> tuple[int, float, float, float, float]:
    worlds = both(data, a, b)
    n = len(worlds)
    base = sum(data[a][w][key] for w in worlds) / n if n else 0.0
    return n, base, *spread([data[b][w][key] - data[a][w][key] for w in worlds])


def judge(data: dict, arm: str, whole: bool) -> list[dict]:
    worlds = both(data, "off", arm)
    use = [sum(data[arm][w]["moves"][k] for w in worlds) for k in ("petro", "refineries")]
    unused = arm != "rl" and use[0] < USED * use[1]
    lines = []
    for key in (*SPREAD, "output"):
        n, base, mean, error, t = compare(data, "off", arm, key)
        if key in SPREAD:
            good = t <= LIMIT
            note = f"1 つの世界で {base:.2f} から {mean:+.2f} ± {error:.2f}（{t:+.1f}、{n} 組）"
        else:
            good = base + mean >= base * OUTPUT
            note = f"切の {1 + mean / base:.4f} 倍（{n} 組）" if base else "切の産出が 0"
        verdict = "pass" if good else "fail"
        if not whole or (unused and good and key in ("chem", "fuel")):
            verdict = "hold"
        lines.append({"id": f"{arm}_{key}", "verdict": verdict, "note": f"{TITLE[arm]}: {note}"})
    return lines


def table(title: str, head: list[str], rows: list[list[str]]) -> list[str]:
    out = ["", f"## {title}", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(r) + " |" for r in rows]


def report(data: dict) -> list[str]:
    arms = [a for a in TITLE if a in data]
    size = {a: len(data[a]) for a in arms}

    def average(a: str, pick) -> float:
        return sum(pick(r) for r in data[a].values()) / size[a]

    out = ["# switches-short-1227（腕と線は README）"]
    rows = [
        [TITLE[a], str(size[a]), *(f"{average(a, lambda r, k=k: r[k]):,.2f}" for k in KEYS)]
        for a in arms
    ]
    out += table("腕ごとの平均（1 つの世界あたり）", ["腕", "世界", *KEYS.values()], rows)
    kinds = sorted({w.split("-")[0] for a in arms for w in data[a]})
    for kind in ("", *kinds):
        some = {a: {w: r for w, r in data[a].items() if w.startswith(kind)} for a in arms}
        rows = []
        for a, b in (("off", "all"), ("off", "rl"), ("off", "rc"), ("rl", "all")):
            if not both(some, a, b):
                continue
            cells, n = [], 0
            for k in KEYS:
                n, base, mean, error, t = compare(some, a, b, k)
                share = f"、{mean / base * 100:+.1f}%" if base else ""
                cells.append(f"{mean:+,.2f} ± {error:,.2f}（{t:+.1f}{share}）")
            rows.append([f"{TITLE[a]} → {TITLE[b]}", str(n), *cells])
        title = "差（同じ世界どうし。平均 ± 標準誤差、かっこは平均 ÷ 標準誤差）"
        title += f": {kind} だけ（参考）" if kind else ""
        out += table(title, ["比べ", "組", *KEYS.values()], rows)
    names = {**MOVES, "to": "化学品寄りへ替わった数", "back": "戻った数"}
    rows = [
        [TITLE[a], *(f"{average(a, lambda r, k=k: r['moves'][k]):,.2f}" for k in names)]
        for a in arms
    ]
    out += table("製油所と管財人の動き（1 つの世界あたりの合計）", ["腕", *names.values()], rows)
    head = ["期間", "腕", "化学品の品切れ", "燃料", "原油", "どの財も", "製油所", "うち化学品寄り"]
    rows = []
    for part in (f"{a}〜{b}" for a, b in PERIODS):
        for a in arms:
            cells = [average(a, lambda r, k=k, p=part: r["parts"][p][k]) for k in range(6)]
            rows.append([part, TITLE[a], *(f"{v:,.2f}" for v in cells)])
    out += table("期間ごと（1 つの世界あたり、島×ターンか施設×ターン）", head, rows)
    for key, title in (
        ("goods", "財ごとの品切れの月"),
        ("kinds", "崩れの種類ごとの件数"),
        ("plants", "終わりの施設の数"),
    ):
        found = {k: [] for a in arms for r in data[a].values() for k in r[key]}
        for k in found:
            found[k] = [average(a, lambda r, k=k, key=key: r[key].get(k, 0)) for a in arms]
        top = sorted(found, key=lambda k: min(found[k]) - max(found[k]))[:14]
        rows = [[k, *(f"{v:.2f}" for v in found[k])] for k in top]
        title = f"{title}（1 つの世界あたり。腕の間の開きの大きい順）"
        out += table(title, ["", *(TITLE[a] for a in arms)], rows)
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest")
    p.add_argument("--dir")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    root = Path(args.dir) if args.dir else Path(args.manifest).parent / "artifacts"
    data: dict[str, dict[str, dict]] = {}
    for folder in sorted(x for x in root.iterdir() if x.is_dir()):
        m = NAME.match(folder.name)
        row = read(folder, folder.name) if m else None
        if row:
            data.setdefault(m["arm"], {})[m["world"]] = row
    worlds = set(data.get("off", {}))
    lines = []
    for arm in ("all", "rl", "rc"):
        lines += judge(data, arm, bool(worlds) and set(data.get(arm, {})) == worlds)
    target = Path(args.out)
    target.mkdir(parents=True, exist_ok=True)
    (target / "table.md").write_text("\n".join(report(data)) + "\n", encoding="utf-8")
    text = json.dumps({"lines": lines}, ensure_ascii=False, indent=1)
    (target / "tally-result.json").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
