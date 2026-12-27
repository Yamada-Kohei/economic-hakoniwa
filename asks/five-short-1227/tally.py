"""five-short-1227 の集計: 世界ごとに腕の差をとり、差の平均を標準誤差で割って見る。

python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
python3 tally.py --dir <成果物のフォルダ> --out <出力>   （手元で読むとき）
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

NAME = re.compile(r"^fs-(?P<arm>[a-z0-9]+)-(?P<world>[a-z]+-s\d+)$")
TITLE = {
    "off": "4 つとも切",
    "p363": "W-363 だけ入",
    "p406": "W-406 だけ入",
    "p381": "W-381 だけ入",
    "p378": "W-378 だけ入",
    "four": "W-363 だけ切",
    "five": "みな入",
}
FIRST = ("off", "p363", "four", "five")  # 線と判断に使う腕。ほかの 3 つは参考
KEYS = {
    "gone": "品切れの月（前に作った財）",
    "count": "崩れの件数",
    "any": "売りに出ない月（どの財も）",
    "output": "最後の 12 か月の実質の産出",
    "factory": "工場が原料を買えなかった割合（49 か月目から、%）",
    "household": "家計が買えなかった割合（同、%）",
}
LINES = {
    "four_gone": ("off", "four", "gone"),
    "four_count": ("off", "four", "count"),
    "five_gone": ("four", "five", "gone"),
    "five_count": ("four", "five", "count"),
}
LIMIT = 2.0


def read(folder: Path, name: str) -> dict | None:
    main, probe = folder / f"{name}.json", folder / f"{name}.gone.json"
    if not main.exists() or not probe.exists():
        return None
    g, d = json.loads(main.read_text("utf-8")), json.loads(probe.read_text("utf-8"))
    last = [v for t, v in d["tot"].items() if int(t) > g["turns"] - 12]
    row = {
        "gone": d["gone"],
        "count": sum(g["collapse"]["counts"].values()),
        "any": sum(z[1] for z in d["any"].values()),
        "output": sum(v[0] for v in last),
    }
    for key, cat in (("factory", "inputs|b"), ("household", "household|b")):
        want, got = d["unmet"].get(cat, (0, 0))
        row[key] = (1 - got / want) * 100 if want else 0.0
    row["goods"] = {k: v[3] for k, v in d["any"].items()}
    plants = {}
    for kinds in d["fac"].values():
        for k, n in kinds.get(str(g["turns"] // 12 * 12), {}).items():
            kind = k.split(":")[0]
            plants[kind] = plants.get(kind, 0) + n
    row["plants"] = plants
    return row


def compare(data: dict, a: str, b: str, key: str) -> tuple[int, float, float, float, float]:
    worlds = [w for w in data.get(a, {}) if w in data.get(b, {})]
    diff = [data[b][w][key] - data[a][w][key] for w in worlds]
    n = len(diff)
    if n < 2:
        return n, 0.0, 0.0, 0.0, 0.0
    base = sum(data[a][w][key] for w in worlds) / n
    mean = sum(diff) / n
    error = math.sqrt(sum((x - mean) ** 2 for x in diff) / (n - 1) / n)
    return n, base, mean, error, mean / error if error else 0.0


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
    arms = [a for a in TITLE if a in data]
    out = ["## 腕ごとの平均（1 つの世界あたり）", ""]
    out += ["| 腕 | 世界 | " + " | ".join(KEYS.values()) + " |", "|---|---|" + "---|" * len(KEYS)]
    for a in arms:
        rows = list(data[a].values())
        cells = [f"{sum(r[k] for r in rows) / len(rows):,.2f}" for k in KEYS]
        out.append(f"| {TITLE[a]} | {len(rows)} | " + " | ".join(cells) + " |")
    out += ["", "## 差（同じ世界どうし。平均 ± 標準誤差、かっこは平均 ÷ 標準誤差）", ""]
    pairs = [("off", a) for a in arms if a != "off"] + [("four", "five"), ("p363", "five")]
    out += ["| 比べ | 組 | " + " | ".join(KEYS.values()) + " |", "|---|---|" + "---|" * len(KEYS)]
    for a, b in pairs:
        cells, n = [], 0
        for k in KEYS:
            n, base, mean, error, t = compare(data, a, b, k)
            share = f"、{mean / base * 100:+.1f}%" if base else ""
            cells.append(f"{mean:+,.2f} ± {error:,.2f}（{t:+.1f}{share}）")
        out.append(f"| {TITLE[a]} → {TITLE[b]} | {n} | " + " | ".join(cells) + " |")
    for key, title in (("goods", "財ごとの品切れの月（前に作った財）"), ("plants", "施設の数")):
        total = {a: {} for a in arms}
        for a in arms:
            for row in data[a].values():
                for k, v in row[key].items():
                    total[a][k] = total[a].get(k, 0) + v / len(data[a])
        names = {k for a in arms for k in total[a]}
        spread = {k: [total[a].get(k, 0) for a in arms] for k in names}
        top = sorted(names, key=lambda k: min(spread[k]) - max(spread[k]))[:14]
        out += ["", f"## {title}（1 つの世界あたり。腕の間の開きの大きい順）", ""]
        out += ["| | " + " | ".join(TITLE[a] for a in arms) + " |", "|---|" + "---|" * len(arms)]
        out += [f"| {k} | " + " | ".join(f"{v:.2f}" for v in spread[k]) + " |" for k in top]
    worlds = {a: set(data.get(a, {})) for a in FIRST}
    whole = all(worlds[a] and worlds[a] == worlds["off"] for a in FIRST)
    lines = []
    for line, (a, b, key) in LINES.items():
        n, base, mean, error, t = compare(data, a, b, key)
        verdict = "hold" if not whole else "pass" if t <= LIMIT else "fail"
        note = f"{TITLE[a]} → {TITLE[b]}: {base:.2f} から {mean:+.2f} ± {error:.2f}"
        lines.append({"id": line, "verdict": verdict, "note": f"{note}（{t:+.1f}、{n} 組）"})
    target = Path(args.out)
    target.mkdir(parents=True, exist_ok=True)
    (target / "table.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    text = json.dumps({"lines": lines}, ensure_ascii=False, indent=1)
    (target / "tally-result.json").write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
