"""group-project の集計: 組の参入（自動車工場と部品工場など、FM-72）を、合わせて 1 つの事業として扱う切り替え（FM-112
firms.group_project、台帳 W-505）を、切のまま（off）と入（on）で並べて、合格線（tally.json。回す前に決めた物）を判定する。

- 走りは 2 通り: 新しい世界（full と同じ 16 組。初めから入）と、49 島の写しの続き（16 組。途中から入。もう動いている世界で入にする形）
- 直したい物（組の工場の止まり・両方が建った割合・自動車の売れた量）は写しの続きで、害が無いかは両方で読む
- 産出と消費は量で読む: 作った量 − 工場が使った量（付加価値の量）と、家計の買った量を、どの島・どのターンも同じ初めの値段で足した額

    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

import argparse
import json
import math
import os
import re
import statistics

RUN = re.compile(r"^gp-(?P<arm>off|on)-(?P<world>[a-z]+-s[0-9]+|c(?:23|24)-d[0-9]+)$")


def scenes(four, two):
    """full と同じ形の 16 組。plan と small は種 four、ほかの場面は種 two。"""
    some = {f"{k}-s{n}" for k in ("plan", "small") for n in four}
    return some | {f"{k}-s{n}" for k in ("open", "none", "independent", "war") for n in two}


def copies(first):
    return {f"c{c}-d{d}" for c in (23, 24) for d in range(first, first + 8000, 1000)}


# 側 → (初めの 16 組, 足した 16 組。README の読み方 2)
WORLDS = {
    "copy": (copies(10000), copies(18000)),
    "new": (scenes(range(301, 305), (301, 302)), scenes(range(305, 309), (303, 304))),
}
COLLAPSE = {16: (30, 15), 32: (42, 21)}  # 崩れの合計と、うち取引の途絶えの、切からの増えの線（組の数ごと）
BLOCK, FIRST, SKIP = 10, 120, 10  # SKIP = 写しの続きで、入にした直後の読まないターン
CAR = "automobile_plant"
WIDE = 0.5
TINY, POINT = {"付加価値の量": 0.3, "家計の買った量": 0.3, "失業率": 0.2}, 0.2  # これより小さい悪化は外れにしない（% と、ポイント）


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def read_runs(manifests):
    """世界 → 腕 → {"gate": simulate の出力（新しい世界だけ）, "probe": 台本の出力}。"""
    runs = {}
    for path in manifests:
        with open(path, encoding="utf-8") as fh:
            man = json.load(fh)
        base = man.get("work_dir") or os.path.dirname(os.path.abspath(path))
        for name, info in sorted(man["runs"].items()):
            m = RUN.match(name)
            if not m:
                continue
            got = {}
            for p in (info.get("artifacts") or {}).values():
                if p.endswith(".gp.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if "probe" in got and (re.match("c2", m["world"]) or "gate" in got):
                runs.setdefault(m["world"], {})[m["arm"]] = got
    return runs


# --- 1 本の走りから読む値 -----------------------------------------------------------------------


def total(run, name, first=1, end=None, planned=False):
    """計画経済でない島（planned なら計画経済の島）の、数え始めから first〜end ターン目の合計。経済体制の替わった 10 ターンは割合で分ける。"""
    p = run["probe"]
    at, free, turns = (p["columns"].index(k) for k in (name, "free", "turns"))
    out = 0.0
    for rows in p["lands"].values():
        for row in rows[(first - 1) // BLOCK : None if end is None else end // BLOCK]:
            if row[turns]:
                share = row[free] / row[turns]
                out += row[at] * (1 - share if planned else share)
    return out


def rate(name, first=1, end=None):
    return lambda run: total(run, name, first, end) / max(1, total(run, "turns", first, end))


def last_block(run, name):
    p = run["probe"]
    at = p["columns"].index(name)
    return sum(row[at] for rows in p["lands"].values() for row in rows[-50 // BLOCK :]) / 50


def cpi_end(run):
    p = run["probe"]
    at, turns = p["columns"].index("cpi"), p["columns"].index("turns")
    return statistics.mean(rows[-1][at] / rows[-1][turns] for rows in p["lands"].values() if rows[-1][turns])


def kinds(run):
    return (run["gate"].get("collapse") or {}).get("counts") or {}


def goods(run, good, first=1):
    return sum(run["probe"]["goods"][good][(first - 1) // BLOCK :])


def idle(run, user=CAR, old=False):
    """組で始まった 2 つの工場の、建ってから 24 か月までの [見た月, 動かない月]。user は使う工場（None なら全部）。"""
    out = [0, 0]
    for g in run["probe"]["groups"].values():
        if (user is None or g["user"] == user) and g["old"] == old:
            for side in ("idle", "pidle"):
                out[0] += g[side][0]
                out[1] += g[side][1]
    return out


def fates(run, user=CAR, spare=36):
    """（組の数, 両方が建った数, 片方だけが建った数）。終わりの spare か月に始まった組は、まだ建つ途中なので数えない。"""
    p = run["probe"]
    last = p["first"] + p["turns"] - 1
    some = [g for g in p["groups"].values() if g["user"] == user and not g["old"] and g["start"] <= last - spare]
    both = sum(1 for g in some if g["done"] and g["pdone"])
    one = sum(1 for g in some if bool(g["done"]) != bool(g["pdone"]))
    return len(some), both, one


def idle_plants(run, first=1):
    rows = run["probe"]["plants"][(first - 1) // BLOCK :]
    return 100 * sum(r[1] for r in rows) / max(1, sum(r[0] for r in rows))


# --- 比べ ---------------------------------------------------------------------------------------


def mean_err(gaps):
    return statistics.mean(gaps), statistics.stdev(gaps) / len(gaps) ** 0.5


def text(gaps, unit="%"):
    if len(gaps) < 2:
        return "—"
    mean, err = mean_err(gaps)
    return f"{mean:+.2f} ± {err:.2f}{unit}" + (f"（{mean / err:+.1f} 倍）" if err else "")


class Compare:
    """切と入を、両方そろった組で比べる。side は new（新しい世界）か copy（写しの続き）。"""

    def __init__(self, runs, side):
        first, more = WORLDS[side]
        both = {w for w, r in runs.items() if len(r) == 2}
        want = first | more if both >= more else first  # 足した 16 組が全部そろえば、合わせた 32 組で読む
        self.side, self.pairs, self.full = side, sorted(both & want), both >= want
        self.off = [runs[w]["off"] for w in self.pairs]
        self.on = [runs[w]["on"] for w in self.pairs]
        self.start = 1 if side == "new" else 1 + SKIP

    def longer(self, end):
        """end ターン目まで回った組だけの比べ（期間ごとの表）。"""
        some = object.__new__(Compare)
        some.__dict__.update(self.__dict__)
        keep = [k for k, r in enumerate(self.off) if r["probe"]["turns"] >= end]
        some.pairs, some.off, some.on = ([x[k] for k in keep] for x in (self.pairs, self.off, self.on))
        return some

    def logs(self, value):
        some = [(value(a), value(b)) for a, b in zip(self.off, self.on, strict=True)]
        return [100 * math.log(b / a) for a, b in some if a > 0 and b > 0]

    def gaps(self, value):
        return [value(b) - value(a) for a, b in zip(self.off, self.on, strict=True)]

    def sums(self, value):
        return sum(map(value, self.off)), sum(map(value, self.on))

    def line(self, name, ok, note, hold=False):
        hold = hold and len(self.pairs) <= 16  # 32 組でも見分けられなければ外れ
        if not self.full:
            note += f"（{len(self.pairs)} 組しかそろっていない）"
        verdict = "hold" if hold or not self.full else "pass" if ok else "fail"
        return {"id": f"{self.side}_{name}", "verdict": verdict, "note": note}

    # 直したい物（写しの続きだけ）
    def idle(self):
        share = [[100 * x[1] / max(1, x[0]) for x in map(idle, some)] for some in (self.off, self.on)]
        gaps = [b - a for a, b in zip(*share, strict=True)]
        mean, err = mean_err(gaps)
        (am, ai), (bm, bi) = ([sum(c) for c in zip(*map(idle, some), strict=True)] for some in (self.off, self.on))
        a, b = 100 * ai / max(1, am), 100 * bi / max(1, bm)
        note = f"動かない月 {ai:,} ÷ {am:,} → {bi:,} ÷ {bm:,}（{a:.1f}% → {b:.1f}%）、組ごとの差 {text(gaps, ' ポイント')}"
        return self.line("idle", mean < -2 * err and b <= 0.8 * a, note)

    def both(self):
        off, on = ([sum(c) for c in zip(*map(fates, some), strict=True)] for some in (self.off, self.on))
        a, b = off[1] / max(1, off[0]), on[1] / max(1, on[0])
        err = math.sqrt(sum(p * (1 - p) / max(1, n) for p, n in ((a, off[0]), (b, on[0]))))
        note = f"両方が建った組 {off[1]} ÷ {off[0]} → {on[1]} ÷ {on[0]}（{100 * a:.0f}% → {100 * b:.0f}%）、片方だけ {off[2]} → {on[2]}"
        return self.line("both", b - a > 2 * err and on[2] < off[2], note)

    def cars(self, least):
        gaps = self.logs(lambda r: goods(r, "automobile", self.start))
        mean, err = mean_err(gaps)
        ok = mean >= 100 * math.log(least)
        note = f"自動車の売れた量 {text(gaps)}（線 {least} 倍）"
        return self.line("cars", ok, note, hold=not ok and mean + 2 * err >= 0)

    # 害が無いか（両方）
    def lives(self):
        return {
            "付加価値の量": self.logs(lambda r: total(r, "made", self.start)),
            "家計の買った量": self.logs(lambda r: total(r, "bought", self.start)),
            "失業率": [-g for g in self.gaps(rate("jobless", self.start))],
        }

    def better(self):
        got = {k: mean_err(v) for k, v in self.lives().items()}
        bad = [k for k, (m, e) in got.items() if m < -2 * e and m < -TINY[k]]
        note = "、".join(f"{k} {m:+.2f} ± {e:.2f}" for k, (m, e) in got.items()) + "（失業率は下がった分。ポイント）"
        return self.line("lives", not bad, note)

    def least(self, name, values, line):
        got = {k: math.exp(statistics.mean(self.logs(v)) / 100) for k, v in values.items()}
        note = "・".join(f"{k} {x:.4f} 倍" for k, x in got.items()) + f"（線 {line} 倍）"
        return self.line(name, all(x >= line for x in got.values()), note)

    def collapse(self):
        a, b = self.sums(lambda r: sum(kinds(r).values()))
        c, d = self.sums(lambda r: kinds(r).get("no_trade", 0))
        most, cut = COLLAPSE[32 if len(self.pairs) > 16 else 16]
        note = f"崩れ {a} → {b}（{b - a:+d}。線 +{most}）、取引の途絶え {c} → {d}（{d - c:+d}。線 +{cut}）"
        return self.line("collapse", b <= a + most and d <= c + cut, note)

    def cpi(self):
        mid = statistics.median(cpi_end(b) / cpi_end(a) for a, b in zip(self.off, self.on, strict=True))
        return self.line("cpi", 0.95 <= mid <= 1.05, f"中央値 {mid:.4f}")

    def no_more(self, name, gaps, base, unit, wide=None):
        mean, err = mean_err(gaps)
        vague = wide is not None and 2 * err > wide
        note = f"切 {base} から {text(gaps, unit)}" + ("。揺れが広く、見分けられない" if vague else "")
        return self.line(name, (mean <= 2 * err or mean <= POINT) and not vague, note, hold=vague)

    def fails(self):
        def count(r):
            return total(r, "bankrupt", self.start) + total(r, "closed", self.start)

        a, b = self.sums(count)
        gaps = self.gaps(count)
        mean, err = mean_err(gaps)
        note = f"{a:,.0f} → {b:,.0f}（{b / max(1, a):.3f} 倍。線 1.05 倍か、1 組あたり {text(gaps, ' 件')} の 2 倍の内）"
        return self.line("fails", b <= 1.05 * a or mean <= 2 * err, note)

    def short_rates(self, side, what):
        """組ごとの（切, 入）の率（%）。作ったことのある財は、両方の腕で作った財だけ（ネオンの #10202）。純輸入の財は、両方の腕で
        一度も作られなかった 島×財 だけ。"""
        out = []
        for pair in zip(self.off, self.on, strict=True):
            cells = []
            for run in pair:
                got = {}
                for iid, some in run["probe"]["short"].items():
                    for good, sides in some.items():
                        if side == 1 and sides[0][0]:
                            continue
                        if sides[side][0]:
                            row = got.setdefault(good if side == 0 else (iid, good), [0, 0.0])
                            row[0] += sides[side][0]
                            row[1] += sides[side][what]
                cells.append(got)
            same = set(cells[0]) & set(cells[1])
            out.append([100 * sum(g[k][1] for k in same) / max(1, sum(g[k][0] for k in same)) for g in cells])
        return out


def judge(runs):
    out = []
    for side in ("copy", "new"):
        cmp = Compare(runs, side)
        if len(cmp.pairs) < 2:
            out += [{"id": f"{side}_{n}", "verdict": "hold", "note": "組が足りない"} for n in names(side)]
            continue
        if side == "copy":
            out += [cmp.idle(), cmp.both(), cmp.cars(0.95)]
        out.append(cmp.better())
        if side == "new":
            early = {
                "付加価値の量": lambda r: total(r, "made", 1, FIRST),
                "家計の買った量": lambda r: total(r, "bought", 1, FIRST),
            }
            out.append(cmp.least("founding", early, 0.99))
        whole = {
            "付加価値の量": lambda r: last_block(r, "made"),
            "人口": lambda r: last_block(r, "population"),
        }
        plan = {
            "計画経済の島の付加価値の量": lambda r: total(r, "made", 1, None, True),
            "計画経済の島の家計の買った量": lambda r: total(r, "bought", 1, None, True),
        }
        out += [cmp.least("growth", whole, 0.98), cmp.least("planned", plan, 0.98)]
        if side == "new":
            out.append(cmp.collapse())
        out.append(cmp.cpi())
        made, bought = cmp.short_rates(0, 1), cmp.short_rates(1, 2)
        for name, got, wide in (("short", made, WIDE), ("import", bought, None)):
            base = f"{statistics.mean(a for a, _ in got):.3f}%"
            out.append(cmp.no_more(name, [b - a for a, b in got], base, " ポイント", wide))
        for name, scale in (("high", 100), ("dark", 1), ("underfed", 100)):
            value = lambda r, c=name, s=scale: s * rate(c, cmp.start)(r)  # noqa: E731
            base = f"{statistics.mean(map(value, cmp.off)):.3f}%"
            out.append(cmp.no_more(name, cmp.gaps(value), base, " ポイント"))
        out.append(cmp.fails())
    return out


def names(side):
    first = ("idle", "both", "cars", "lives") if side == "copy" else ("lives", "founding")
    middle = ("growth", "planned", "cpi") if side == "copy" else ("growth", "planned", "collapse", "cpi")
    return (*first, *middle, "short", "import", "high", "dark", "underfed", "fails")


# --- 参考の表 -----------------------------------------------------------------------------------


def table(head, body):
    cells = [f"| {' | '.join(head)} |", "|" + "---|" * len(head)]
    return [*cells, *(f"| {' | '.join(str(c).replace('|', '・') for c in row)} |" for row in body)]


def group_table(runs):
    """使う工場ごとの、組の行方（終わりの 36 か月に始まった組と、数え始める前に始まっていた組は除く）。"""
    body = []
    for side, label in (("copy", "写しの続き"), ("new", "新しい世界")):
        cmp = Compare(runs, side)
        users = sorted({g["user"] for r in cmp.off + cmp.on for g in r["probe"]["groups"].values()})
        for user in users:
            for arm, some in (("切", cmp.off), ("入", cmp.on)):
                n, both, one = (sum(c) for c in zip(*(fates(r, user) for r in some), strict=True))
                seen, still = (sum(c) for c in zip(*(idle(r, user) for r in some), strict=True))
                sizes = [
                    (g.get("size") or 1000, g.get("pgrown") or 0)
                    for r in some
                    for g in r["probe"]["groups"].values()
                    if g["user"] == user and not g["old"]
                ]
                small = sum(s < 1000 for s, _ in sizes)
                row = [label, user, arm, n, both, one, n - both - one, f"{still:,} ÷ {seen:,}"]
                body.append([*row, f"{100 * still / max(1, seen):.1f}%", f"{small} ÷ {len(sizes)}"])
    head = ("世界", "使う工場", "腕", "組", "両方が建った", "片方だけ", "どちらも無し", "動かない月", "割合", "小さく始めた組")
    return table(head, body)


def fresh_table(runs):
    """数え始めてから建った民営の工場の、建ってから 24 か月と、25〜60 か月の、動かない月の割合。"""
    body = []
    for side, label in (("copy", "写しの続き"), ("new", "新しい世界")):
        cmp, sums = Compare(runs, side), {}
        for arm, some in (("切", cmp.off), ("入", cmp.on)):
            for r in some:
                for kind, row in r["probe"]["fresh"].items():
                    cell = sums.setdefault(kind, {"切": [0] * 5, "入": [0] * 5})[arm]
                    for k, x in enumerate(row):
                        cell[k] += x
        for kind, got in sorted(sums.items(), key=lambda x: -x[1]["切"][0])[:24]:
            row = [label, kind]
            for a, b in ((1, 2), (3, 4)):
                row.append(" → ".join(f"{100 * got[x][b] / max(1, got[x][a]):.1f}%" for x in ("切", "入")))
            body.append([*row, f"{got['切'][0]:,} → {got['入'][0]:,}"])
    return table(("世界", "施設", "24 か月までの止まり", "25〜60 か月", "建った数"), body)


def period_table(runs):
    body = []
    for side, label, spans in (
        ("copy", "写しの続き", ((11, 60), (61, 120), (121, 180), (181, 240))),
        ("new", "新しい世界", ((1, 60), (61, 120), (121, 240), (241, 300), (301, 400), (401, 500))),
    ):
        whole = Compare(runs, side)
        for first, end in spans:
            cmp = whole.longer(end)
            if len(cmp.pairs) < 2:
                continue
            row = [label, f"{first}〜{end}", len(cmp.pairs)]
            for col in ("made", "bought", "gdp", "consumption", "population"):
                row.append(text(cmp.logs(lambda r, c=col, a=first, b=end: total(r, c, a, b))))
            for good in ("automobile", "steel"):

                def sold(r, g=good, a=first, b=end):
                    return 1 + sum(r["probe"]["goods"][g][(a - 1) // BLOCK : b // BLOCK])

                row.append(text(cmp.logs(sold)))
            for col, scale in (("jobless", 1), ("dark", 1), ("underfed", 100)):
                row.append(text([scale * x for x in cmp.gaps(rate(col, first, end))], ""))
            fails = cmp.gaps(lambda r, a=first, b=end: total(r, "bankrupt", a, b) + total(r, "closed", a, b))
            body.append([*row, text(fails, " 件")])
    head = ("世界", "ターン", "組", "付加価値の量", "家計の買った量", "実質 GDP（÷ 物価）", "消費（÷ 物価）", "人口")
    return table((*head, "自動車の約定", "鋼鉄の約定", "失業率", "停電", "食べ物の不足", "倒産と閉鎖"), body)


def block_table(runs):
    body = []
    for side, label in (("copy", "写しの続き"), ("new", "新しい世界")):
        cmp, sums = Compare(runs, side), {}
        for k, some in enumerate((cmp.off, cmp.on)):
            for r in some:
                for why, n in r["probe"]["blocks"].items():
                    if why.startswith((CAR, "electric_furnace")):
                        sums.setdefault(why, [0, 0])[k] += n
        body += [[label, why, f"{a:,}", f"{b:,}"] for why, (a, b) in sorted(sums.items(), key=lambda x: -max(x[1]))]
    return table(("世界", "施設と見送ったわけ", "切", "入"), body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    opts = ap.parse_args()
    runs = read_runs(opts.manifest)
    lines = judge(runs)
    os.makedirs(opts.out, exist_ok=True)
    count = {v: sum(x["verdict"] == v for x in lines) for v in ("pass", "fail", "hold")}
    result = {"verdict": "fail" if count["fail"] else "hold" if count["hold"] else "pass", "lines": lines, "count": count}
    with open(os.path.join(opts.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    marks = {"pass": "合格", "fail": "外れ", "hold": "保留"}
    out = [f"# group-project の集計: {marks[result['verdict']]}（合格 {count['pass']}・外れ {count['fail']}・保留 {count['hold']}）", ""]
    out += table(("線", "判定", "数"), [(x["id"], marks[x["verdict"]], x["note"]) for x in lines])
    for title, make in (
        ("組の行方", group_table),
        ("新しく建った民営の工場の止まり（組で建った物は「・組」）", fresh_table),
        ("期間ごとの差（計画経済でない島。自動車と鋼鉄は世界の合計）", period_table),
        ("参入を見送ったわけ（自動車工場と電炉、島×ターン）", block_table),
    ):
        out += ["", f"## {title}", "", *make(runs)]
    with open(os.path.join(opts.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    print(result["verdict"], count)


if __name__ == "__main__":
    main()
