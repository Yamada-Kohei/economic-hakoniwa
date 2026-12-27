"""switches-short2-1227 の集計: switches-short-1227 に足した 24 組。同じ世界どうしで、切（いまの main）
との差を見る。線は、初めの 24 組と足した 24 組を合わせた 48 組で読む（合わせた数は、この台本の FIRST に
初めの 24 組の「切」と「3 つとも入」を書き込んである）。「管財人だけ入」と「製油所だけ入」の初めの 24 組は、
これを置いた時にまだそろっていなかったので、ここでは足した 24 組の数だけを出し、判定は hold にする
（48 組の判定は、両方の成果物がそろってからスレッドが同じ見方で出す）。

python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
python3 tally.py --dir <成果物のフォルダ> --out <出力>   （手元で読むとき）
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

# 初めの 24 組（switches-short-1227）の、腕 → 世界 → [化学品, 燃料, どの財も, 崩れ, 銀行の破綻, 産出（100 万）,
# 原油, 化学品寄りの施設×ターン, 製油所の施設×ターン]
FIRST = json.loads(
    """{
  "off": {
    "independent-s81": [261, 69, 1655, 11, 0, 11325.739, 1, 0, 4793],
    "independent-s82": [180, 17, 1792, 10, 2, 11877.883, 0, 0, 5007],
    "independent-s83": [131, 7, 1548, 11, 1, 10825.759, 16, 0, 4691],
    "independent-s84": [304, 38, 1795, 15, 0, 10827.382, 10, 0, 5340],
    "independent-s85": [53, 12, 2272, 15, 0, 10285.816, 27, 0, 3990],
    "independent-s86": [294, 61, 1551, 14, 2, 10840.813, 15, 0, 5447],
    "independent-s87": [252, 242, 2068, 14, 0, 10419.854, 0, 0, 5253],
    "independent-s88": [199, 39, 1774, 14, 2, 9676.443, 9, 0, 5034],
    "open-s71": [161, 34, 1389, 8, 0, 11793.814, 6, 0, 5705],
    "open-s72": [119, 50, 1579, 12, 0, 10223.026, 10, 0, 4407],
    "open-s73": [173, 19, 1430, 12, 0, 10621.708, 0, 0, 4848],
    "open-s74": [214, 70, 1253, 5, 0, 11924.599, 6, 0, 5279],
    "open-s75": [107, 46, 1653, 13, 0, 10024.073, 4, 0, 3910],
    "open-s76": [140, 29, 1608, 10, 0, 11512.529, 9, 0, 4211],
    "open-s77": [229, 57, 1528, 13, 0, 10907.309, 0, 0, 5651],
    "open-s78": [110, 16, 2372, 18, 0, 8138.444, 2, 0, 4338],
    "plan-s61": [98, 48, 1514, 9, 0, 11062.11, 7, 0, 4073],
    "plan-s62": [253, 62, 1910, 14, 0, 11633.623, 1, 0, 5907],
    "plan-s63": [222, 15, 1610, 13, 0, 11364.108, 1, 0, 5310],
    "plan-s64": [196, 17, 1345, 9, 0, 11749.104, 7, 0, 5414],
    "plan-s65": [207, 57, 1219, 7, 1, 12044.738, 0, 0, 5950],
    "plan-s66": [109, 7, 1643, 11, 0, 10717.033, 11, 0, 5048],
    "plan-s67": [194, 50, 1469, 6, 0, 11617.867, 19, 0, 5184],
    "plan-s68": [266, 20, 1499, 8, 0, 11698.136, 0, 0, 5200]
  },
  "all": {
    "independent-s81": [198, 63, 1543, 11, 0, 10918.921, 2, 0, 4760],
    "independent-s82": [274, 65, 1726, 13, 2, 12350.34, 4, 240, 5261],
    "independent-s83": [170, 21, 1599, 13, 1, 10728.299, 75, 33, 4853],
    "independent-s84": [296, 33, 1839, 10, 0, 10506.85, 4, 74, 5132],
    "independent-s85": [80, 19, 2406, 17, 1, 8536.253, 11, 0, 3526],
    "independent-s86": [191, 57, 1629, 12, 1, 10998.584, 31, 63, 5111],
    "independent-s87": [299, 184, 1936, 12, 0, 10961.627, 0, 0, 5545],
    "independent-s88": [247, 31, 2243, 13, 1, 9846.669, 9, 0, 4840],
    "open-s71": [178, 33, 1478, 6, 0, 12025.027, 27, 367, 5565],
    "open-s72": [124, 37, 1564, 8, 0, 10303.879, 4, 106, 4710],
    "open-s73": [187, 44, 1556, 12, 0, 10377.871, 28, 0, 4494],
    "open-s74": [181, 60, 1690, 7, 0, 11885.156, 13, 0, 5191],
    "open-s75": [122, 34, 1745, 11, 0, 10216.686, 6, 0, 3837],
    "open-s76": [193, 49, 1727, 9, 0, 11598.888, 13, 80, 4306],
    "open-s77": [215, 36, 1721, 7, 0, 11139.74, 0, 0, 6235],
    "open-s78": [171, 25, 2140, 16, 0, 7909.873, 14, 0, 4221],
    "plan-s61": [136, 30, 2394, 16, 0, 10470.282, 16, 60, 3878],
    "plan-s62": [220, 47, 2302, 14, 0, 12036.153, 3, 52, 5480],
    "plan-s63": [197, 21, 1915, 11, 0, 10425.757, 15, 137, 5344],
    "plan-s64": [204, 51, 1481, 11, 0, 11545.033, 10, 51, 5107],
    "plan-s65": [182, 43, 1240, 7, 0, 11668.966, 0, 167, 5837],
    "plan-s66": [136, 21, 1592, 8, 0, 11222.65, 30, 41, 4870],
    "plan-s67": [175, 29, 1592, 7, 0, 11358.223, 26, 71, 5269],
    "plan-s68": [312, 42, 1854, 13, 0, 11588.434, 0, 68, 5468]
  }
}"""
)
FIELDS = ("chem", "fuel", "gone", "count", "banks", "output", "crude", "petro", "refineries")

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


def pooled(data: dict, arm: str) -> tuple[list[dict], list[dict]]:
    """初めの 24 組と足した組を合わせた、同じ並びの (切, 腕)。"""
    base, other = [], []
    for w in sorted(FIRST["off"]):
        base.append(dict(zip(FIELDS, FIRST["off"][w], strict=True)))
        other.append(dict(zip(FIELDS, FIRST[arm][w], strict=True)))
    for w in both(data, "off", arm):
        for rows, a in ((base, "off"), (other, arm)):
            r = data[a][w]
            rows.append(r | {k: r["moves"][k] for k in ("petro", "refineries")})
    return base, other


def judge(data: dict, arm: str, whole: bool) -> list[dict]:
    """線 6 本。all は 48 組を合わせて読み、rl と rc は足した組の数だけを出して hold。"""
    if arm == "all":
        base, other = pooled(data, arm)
    else:
        worlds = both(data, "off", arm)
        base, other = ([data[a][w] for w in worlds] for a in ("off", arm))
    n = len(base)
    lines = []
    for key in (*SPREAD, "output"):
        start = sum(r[key] for r in base) / n if n else 0.0
        mean, error, t = spread([b[key] - a[key] for a, b in zip(base, other, strict=True)])
        if key in SPREAD:
            good = t <= LIMIT
            note = f"1 つの世界で {start:.2f} から {mean:+.2f} ± {error:.2f}（{t:+.1f}、{n} 組）"
        else:
            good = start + mean >= start * OUTPUT
            note = f"切の {1 + mean / start:.4f} 倍（{n} 組）" if start else "切の産出が 0"
        verdict = "pass" if good else "fail"
        if arm == "all":
            unused = sum(r["petro"] for r in other) < USED * sum(r["refineries"] for r in other)
            if not whole or (unused and good and key in ("chem", "fuel")):
                verdict = "hold"
        else:
            verdict, note = "hold", f"足した組だけの数。{note}"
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

    out = [
        "# switches-short2-1227（足した 24 組だけの表。腕と線は README。48 組の判定は tally-result.json）"
    ]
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
