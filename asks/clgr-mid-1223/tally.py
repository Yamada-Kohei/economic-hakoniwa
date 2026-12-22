"""clgr-mid-1223 の集計: 切と、途中から 4 つを入にした回し（mid）を、full の同じ 16 組で並べ、合格線（tally.json）を
判定する。入にした直後の動き・水力の出力・資材の値段・農場や漁港の倒産の内わけは参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^clgm-(?P<arm>off|mid)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
ARMS = ("off", "mid")
KINDS = {"farm": "農場", "ranch": "牧場", "fishing_port": "漁港", "lumber_camp": "林業場"}
GOODS = ("機械", "鋼鉄", "燃料", "魚", "肉", "木材")
WINDOWS = ((-12, -1), (0, 2), (3, 5), (6, 11), (12, 23), (24, 59), (60, 199))
# track の並び
T, GDP, CPI, POP, SHORT, DARK, ISLANDS, PLANTS, MADE, WORKS, FAILED, CLOSED = range(12)


def num(x):
    return f"{x:,.0f}"


def table(head, body):
    if not body:
        return ["（なし）", ""]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(str(c).replace("|", "・") for c in row) + " |" for row in body] + [""]


def median(values):
    return statistics.median(values) if values else None


def show(x, digits=3):
    return "-" if x is None else f"{x:.{digits}f}"


class Data:
    def __init__(self, manifest):
        with open(manifest, encoding="utf-8") as fh:
            man = json.load(fh)
        base = man.get("work_dir") or os.path.dirname(os.path.abspath(manifest))
        self.runs = {}
        for name, info in sorted(man["runs"].items()):
            m = NAME.match(name)
            if not m:
                continue
            got = {}
            for p in info.get("artifacts", {}).values():
                part = "probe" if p.endswith(".probe.json") else "summary" if p.endswith(".json") else ""
                if part:
                    with open(os.path.join(base, p), encoding="utf-8") as fh:
                        got[part] = json.load(fh)
            if len(got) == 2:
                self.runs[m["arm"], m["scenario"], int(m["seed"])] = got
        worlds = sorted({k[1:] for k in self.runs})
        self.worlds = [w for w in worlds if all((a, *w) in self.runs for a in ARMS)]

    def probe(self, arm, world):
        return self.runs[arm, *world]["probe"]

    def collapses(self, arm, world):
        found = self.runs[arm, *world]["summary"].get("collapse") or {}
        return sum((found.get("counts") or {}).values())

    def total(self, arm, get):
        return sum(get(self.probe(arm, w)) for w in self.worlds)

    def window(self, arm, world, span):
        """入にしたターンを 0 として、span の間の track の行と、同じターンの値段。"""
        p = self.probe(arm, world)
        lo, hi = p["start"] + span[0], p["start"] + span[1]
        return [(r, v) for r, v in zip(p["track"], p["prices"], strict=True) if lo <= r[T] <= hi]


def verdicts(d):
    def judge(name, ok, note):
        word = "hold" if len(d.worlds) != PAIRS else "pass" if ok else "fail"
        return {"id": name, "verdict": word, "note": note}

    if not d.worlds:
        return [judge(n, False, "そろった組がない") for n in ("mid_collapse", "mid_growth", "mid_cpi", "mid_shortage")]
    off, mid = (sum(d.collapses(a, w) for w in d.worlds) for a in ARMS)
    gdp, pop = (d.total("mid", lambda p, k=k: p[k]) / d.total("off", lambda p, k=k: p[k]) for k in ("real_gdp", "population"))
    cpi = median([d.probe("mid", w)["cpi_mean"] / d.probe("off", w)["cpi_mean"] for w in d.worlds])
    a, b = (
        d.total(arm, lambda p: p["after"].get("shortage", 0)) / d.total(arm, lambda p: p["after"].get("island_turns", 0))
        for arm in ARMS
    )
    return [
        judge("mid_collapse", mid <= off + 15, f"切 {off} → 途中から入 {mid}（{mid - off:+d}）"),
        judge("mid_growth", gdp >= 0.98 and pop >= 0.98, f"実質 GDP {gdp:.3f} 倍、人口 {pop:.3f} 倍"),
        judge("mid_cpi", cpi <= 1.05, f"途中から入÷切 の中央値 {cpi:.3f}（{len(d.worlds)} 組）"),
        judge("mid_shortage", b <= a + 0.01, f"入にした後の平均 切 {a:.4f} → 途中から入 {b:.4f}（{b - a:+.4f}）"),
    ]


def pairs_part(d):
    body = []
    for w in d.worlds:
        p, q = d.probe("off", w), d.probe("mid", w)
        after = [x["after"].get("shortage", 0) / max(1, x["after"].get("island_turns", 0)) for x in (p, q)]
        body.append(
            [
                f"{w[0]}-s{w[1]}",
                f"{d.collapses('off', w)} → {d.collapses('mid', w)}",
                f"{sum(p['hits'].values())} → {sum(q['hits'].values())}",
                *(f"{q[k] / p[k]:.3f}" for k in ("real_gdp", "population", "cpi_mean")),
                f"{after[0]:.4f} → {after[1]:.4f}",
                f"{p['after'].get('starved', 0)} → {q['after'].get('starved', 0)}",
            ]
        )
    head = [
        "組",
        "崩れ（全部）",
        "崩れ（入の後に当たった島）",
        "実質 GDP",
        "人口",
        "物価",
        "電気の不足（入の後）",
        "飢え（入の後）",
    ]
    out = ["## 組ごと（切 → 途中から入。GDP・人口・物価は切との比）", "", *table(head, body)]
    kinds = sorted({k for a in ARMS for w in d.worlds for k in d.probe(a, w)["hits"]})
    body = [[k, *(num(d.total(a, lambda p, k=k: p["hits"].get(k, 0))) for a in ARMS)] for k in kinds]
    return [*out, "崩れの種類ごと（入にした後に当たった島の数）", "", *table(["種類", "切", "途中から入"], body)]


def after_part(d):
    out = ["## 入にした前と後（入にしたターンを 0 とする。16 組。比は 途中から入÷切 の中央値）", ""]
    body = []
    for span in WINDOWS:
        rows = {a: [d.window(a, w, span) for w in d.worlds] for a in ARMS}
        if not any(rows["mid"]):
            continue

        def ratio(col, rows=rows):
            got = []
            for x, y in zip(rows["off"], rows["mid"], strict=True):
                low, high = sum(r[col] for r, _ in x), sum(r[col] for r, _ in y)
                if low:
                    got.append(high / low)
            return got

        def both(col, rows=rows):
            return " → ".join(num(sum(r[col] for part in rows[a] for r, _ in part)) for a in ARMS)

        def output(arm, rows=rows):
            plants = sum(r[PLANTS] for part in rows[arm] for r, _ in part)
            return show(sum(r[MADE] for part in rows[arm] for r, _ in part) / plants if plants else None, 2)

        gdp = ratio(GDP)
        body.append(
            [
                f"{span[0]}〜{span[1]}",
                f"{show(median(gdp))}（いちばん低い組 {show(min(gdp) if gdp else None)}）",
                show(median(ratio(CPI))),
                both(DARK),
                f"{output('off')} → {output('mid')}",
                both(WORKS),
                both(FAILED),
                both(CLOSED),
            ]
        )
    head = ["ターン", "実質 GDP", "物価", "停電の島×ターン", "水力の出力", "段階の工事の始まり", "倒産", "撤退"]
    out += table(head, body)
    body = []
    for span in WINDOWS:
        cells = []
        for i in range(len(GOODS)):
            got = []
            for w in d.worlds:
                x, y = (sum(v[i] for _, v in d.window(a, w, span)) for a in ARMS)
                if x and y:
                    got.append(y / x)
            cells.append(show(median(got)))
        body.append([f"{span[0]}〜{span[1]}", *cells])
    out += ["資材と品の値段（計画経済でない島の中央値。途中から入÷切 の、組の中央値）", ""]
    return out + table(["ターン", *GOODS], body)


def months_part(d):
    """入にした直後の 12 か月を 1 か月ずつ。平均では薄まる落ち込みを見る（ネオン #9859）。"""
    out = ["## 入にした直後の 12 か月（16 組の和。切 → 途中から入）", ""]
    body = []
    for k in range(-1, 12):
        rows = {a: [r for w in d.worlds for r, _ in d.window(a, w, (k, k))] for a in ARMS}
        if not rows["mid"]:
            continue

        def cell(get, rows=rows, digits=0):
            return " → ".join(f"{get(rows[a]):,.{digits}f}" for a in ARMS)

        body.append(
            [
                f"{k:+d}" if k else "0（入）",
                cell(lambda x: sum(r[DARK] for r in x)),
                cell(lambda x: sum(r[SHORT] for r in x) / sum(r[ISLANDS] for r in x), digits=4),
                cell(lambda x: sum(r[MADE] for r in x) / max(1, sum(r[PLANTS] for r in x)), digits=2),
                cell(lambda x: sum(r[WORKS] for r in x)),
                cell(lambda x: sum(r[FAILED] for r in x)),
            ]
        )
    worst = max(
        (
            (sum(r[DARK] for r, _ in d.window("mid", w, (0, 11))) - sum(r[DARK] for r, _ in d.window("off", w, (0, 11))), w)
            for w in d.worlds
        ),
        default=None,
    )
    out += table(["月", "停電の島", "電気の不足の平均", "水力の出力", "段階の工事の始まり", "倒産"], body)
    if worst:
        out += [f"12 か月の停電の島×ターンがいちばん増えた組: {worst[1][0]}-s{worst[1][1]}（切 {worst[0]:+d}）", ""]
    return out


def failures_part(d):
    out = ["## 農場・牧場・漁港・林業場の倒産（計画経済でない島。段階と、前の月の終わりの借入）", ""]
    body, causes = [], []
    for kind, label in KINDS.items():
        for side, when in (("pre", "前"), ("post", "後")):
            for grade in ("0", "1", "2"):
                for debt in ("なし", "運転", "建設", "運転と建設"):
                    key = f"{kind}|{grade}|{debt}|{side}"
                    cells = []
                    for a in ARMS:
                        alive = sum(d.probe(a, w)["alive"].get(key, 0) for w in d.worlds)
                        n = sum(v for w in d.worlds for k, v in d.probe(a, w)["failed"].items() if k.startswith(f"{key}|"))
                        cells.append(f"{num(n)} / {num(alive)}（{1000 * n / alive:.2f}）" if alive else "-")
                    if any(c != "-" for c in cells):
                        body.append([label, when, f"段階 {grade}", debt, *cells])
        found = {
            k.split("|", 4)[1] + "|" + k.split("|", 4)[4]
            for a in ARMS
            for w in d.worlds
            for k in d.probe(a, w)["failed"]
            if k.startswith(f"{kind}|") and "|post|" in k
        }
        for one in sorted(found):
            grade, why = one.split("|", 1)
            cells = [
                num(
                    sum(
                        v
                        for w in d.worlds
                        for k, v in d.probe(a, w)["failed"].items()
                        if k.startswith(f"{kind}|{grade}|") and k.endswith(f"|post|{why}")
                    )
                )
                for a in ARMS
            ]
            causes.append([label, f"段階 {grade}", *why.split("|"), *cells])
    head = ["施設", "入の前か後か", "段階", "借入", "切: 倒産 / 施設×ターン（千あたり）", "途中から入"]
    out += table(head, body)
    out += ["倒産のきっかけ（入にした後）", ""]
    return out + table(["施設", "段階", "きっかけ", "遅れた融資", "切", "途中から入"], causes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    d = Data(a.manifest)
    result = {"lines": verdicts(d)}
    out = []
    if len(d.worlds) != PAIRS:
        out += [f"（2 つの腕がそろった組が {len(d.worlds)} / {PAIRS} なので、判定は保留）", ""]
    out += ["## 線", ""]
    out += table(["線", "判定", "数"], [[r["id"], r["verdict"], r["note"]] for r in result["lines"]])
    if d.worlds:
        out += pairs_part(d) + months_part(d) + after_part(d) + failures_part(d)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
