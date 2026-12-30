"""w440-why の集計（記録だけ。合否の線は無い）: 民営の施設を採算の合う場所に建てる直し（FM-100・FM-93）の切と入で、
301 ターン目からの倒産のわけ・新旧の生産性の差・船が減った組の荷と海運の採算を比べる。

    python tally.py --manifest manifest.json --out <入れ物>
"""

import argparse
import collections
import json
import math
import os
import re
import statistics

RUN = re.compile(r"^w440why-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")
WHEN = {"121〜300": (121, 300), "301〜": (301, 10**9)}
WORDS = {
    "sales": "売れ残り（買い手・売れ行き）", "loss": "全力で動けたが赤字", "inputs": "原料が届かない", "power": "電気が足りない",
    "funds": "運転資金が足りない", "workers": "人手が足りない", "engineers": "技術者が足りない", "equipment": "設備の傷み", "rest": "ほか",
}
AGES = {"young": "参入から 48 ターンの内", "grown": "48 ターンより後まで育った物", "given": "初めからあった物"}
ENERGY = ("fuel", "coal", "crude_oil")


def load(base, p):
    with open(p if os.path.isabs(p) else os.path.join(base, p), encoding="utf-8") as fh:
        return json.load(fh)


def spread(values):
    n = len(values)
    return statistics.stdev(values) * math.sqrt(n) if n > 1 else 0.0


def words(a, b, digits=0):
    """切と入の組ごとの和 → 「切 → 入（倍、差 ± 揺れ）」。"""
    x, y = sum(a), sum(b)
    d = [q - p for p, q in zip(a, b, strict=True)]
    times = f"{y / x:.3f} 倍" if x else "-"
    return f"{x:,.{digits}f} → {y:,.{digits}f} | {times} | {sum(d):+,.{digits}f} ± {spread(d):,.{digits}f}"


def why(row):
    """直近 12 ターンで一番長かった、全力で動けなかったわけ。全力の月が一番長ければ loss（赤字）。"""
    months = {g: row["m_" + g] for g in ("full", "sales", "inputs", "power", "funds", "workers", "engineers", "equipment", "rest")}
    top = max(months.values())
    # 同じ長さなら、動けなかったわけを先に取る（full は最後）
    for g in ("inputs", "power", "sales", "funds", "workers", "engineers", "equipment", "rest", "full"):
        if months[g] == top:
            return "loss" if g == "full" else g
    return "rest"


def rows_of(run):
    names = run["probe"]["fields"]
    return [dict(zip(names, r, strict=True)) for r in run["probe"]["fails"]]


def within(row, span):
    return span[0] <= row["turn"] <= span[1]


def table(title, head, lines):
    return ["", f"### {title}", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + lines


def part_fails(pairs):
    rows = {arm: [rows_of(p[arm]) for p in pairs.values()] for arm in ARMS}
    out = []
    for name, span in WHEN.items():
        lines = []
        count = lambda f, span=span: tuple([sum(1 for r in rs if within(r, span) and f(r)) for rs in rows[arm]] for arm in ARMS)  # noqa: E731
        lines.append("| 全部 | " + words(*count(lambda r: True)) + " |")
        lines.append("| そのうち、店 | " + words(*count(lambda r: r["kind"] == "shop")) + " |")
        for age, word in AGES.items():
            lines.append(f"| {word} | " + words(*count(lambda r, age=age: r["age"] == age)) + " |")
        for g, word in WORDS.items():
            lines.append(f"| わけ: {word} | " + words(*count(lambda r, g=g: why(r) == g)) + " |")
        lines.append("| わけ: 原料のうち、燃料・石炭・原油 | " + words(*count(lambda r: why(r) == "inputs" and r["input"] in ENERGY)) + " |")
        for g, word in WORDS.items():
            lines.append(f"| 育った物の、わけ: {word} | " + words(*count(lambda r, g=g: r["age"] == "grown" and why(r) == g)) + " |")
        out += table(f"倒産のわけ（計画経済でない国の民営、{name} ターン）", ["見た物", "切 → 入", "倍", "差 ± 揺れ"], lines)
    return out


def part_age(pairs):
    out = []
    for name, span in WHEN.items():
        lines = []
        for word, f in (
            ("48 ターンより後まで残った物と、初めからの物で、同じ島の同じ業種に新しい施設がある", lambda r: True),
            ("そのうち、売れ残り・赤字で倒れた", lambda r: why(r) in ("sales", "loss")),
            ("そのうち、原料・電気が足りずに倒れた", lambda r: why(r) in ("inputs", "power")),
        ):
            cells = []
            for arm in ARMS:
                got = [r for p in pairs.values() for r in rows_of(p[arm]) if within(r, span) and r["age"] != "young" and r["kind"] != "shop" and r["new"] and r["new_productivity"] and f(r)]
                low = sum(r["productivity"] < r["new_productivity"] for r in got)
                mid = statistics.median(r["productivity"] / r["new_productivity"] for r in got) if got else 0
                cells.append(f"{len(got):,} 件・新しい施設より低い {low / max(1, len(got)):.1%}・比の中央の値 {mid:.3f}")
            lines.append(f"| {word} | " + " | ".join(cells) + " |")
        alive = []
        for arm in ARMS:
            n = s = low = 0
            for p in pairs.values():
                for key, (a, b, c) in p[arm]["probe"]["alive"].items():
                    kind, at = key.rsplit("|", 1)
                    at = int(at)
                    if kind != "shop" and span[0] // 60 * 60 <= at <= span[1]:
                        n, s, low = n + a, s + b, low + c
            alive.append(f"{n:,} 施設×ターン・新しい施設より低い {low / max(1, n):.1%}・比の平均 {s / max(1, n):.3f}")
        lines.append("| 参考: 倒れていない古い施設（同じ島の同じ業種に新しい施設がある） | " + " | ".join(alive) + " |")
        out += table(f"新しい施設と、倒れた古い施設の生産性（店を除く、{name} ターン）", ["見た物", "切", "入"], lines)
    return out


def part_kinds(pairs):
    more = collections.Counter()
    base = collections.Counter()
    for p in pairs.values():
        for arm, sign in (("off", -1), ("on", 1)):
            for r in rows_of(p[arm]):
                if r["turn"] > 300:
                    more[r["kind"], why(r)] += sign
                    base[r["kind"]] += sign < 0
    kinds = collections.Counter()
    for (kind, _), n in more.items():
        kinds[kind] += n
    lines = []
    for kind, n in kinds.most_common(12):
        parts = sorted(((g, more[kind, g]) for g in WORDS), key=lambda v: -abs(v[1]))[:3]
        lines.append(f"| {kind} | {base[kind]:,} | {n:+,} | " + "・".join(f"{WORDS[g]} {v:+,}" for g, v in parts if v) + " |")
    return table("301 ターン目から、倒産が増えた業種（差の大きい順）", ["業種", "切の数", "差", "わけの差（大きい 3 つ）"], lines)


def part_sea(pairs):
    late = lambda key: int(key) >= 300  # noqa: E731
    def total(run, name, need=late):
        return sum(c.get(name, 0) for k, c in run["probe"]["ship"].items() if need(k))
    fewer = {k: total(p["on"], "ships") < total(p["off"], "ships") for k, p in pairs.items()}
    out = []
    for word, keep in (("船が減った組", True), ("船が減っていない組", False)):
        some = [p for k, p in pairs.items() if fewer[k] is keep]
        if not some:
            continue
        two = lambda f, some=some: tuple([f(p[arm]) for p in some] for arm in ARMS)  # noqa: E731
        weight = lambda run, need: sum(v for k, v in run["probe"]["cargo"].items() if late(k.rsplit("|", 1)[1]) and need(k.split("|")[0]))  # noqa: E731
        lines = [
            "| 海運業の施設×ターン | " + words(*two(lambda r: total(r, "cells"))) + " |",
            "| 船（隻×ターン） | " + words(*two(lambda r: total(r, "ships"))) + " |",
            "| 動いている船（隻×ターン） | " + words(*two(lambda r: total(r, "busy"))) + " |",
            "| 港で扱った量 | " + words(*two(lambda r: total(r, "handled"))) + " |",
            "| 海運業の稼ぎ÷年の GDP の和 | " + words(*two(lambda r: total(r, "earned")), digits=3) + " |",
            "| 運賃の和（島×ターン） | " + words(*two(lambda r: total(r, "rate"))) + " |",
            "| 船を全部出す 1 ターン分の燃料を持っていない海運業×ターン | " + words(*two(lambda r: total(r, "fuel_low"))) + " |",
            "| 海運業の燃料の、仕入れの目安に足りない割合の和 | " + words(*two(lambda r: total(r, "fuel_gap")), digits=1) + " |",
            "| 圏の市場で売れた荷の重さ | " + words(*two(lambda r: weight(r, lambda g: True))) + " |",
            "| 燃料の足りない割合の和 | " + words(*two(lambda r: sum(v for k, v in r["probe"]["short"].items() if k.startswith("fuel|") and late(k.split("|")[1]))), digits=1) + " |",
        ]
        goods = collections.Counter()
        for p in some:
            for arm, sign in (("off", -1), ("on", 1)):
                for k, v in p[arm]["probe"]["cargo"].items():
                    if late(k.rsplit("|", 1)[1]):
                        goods[k.split("|")[0]] += sign * v
        for g, _ in sorted(goods.items(), key=lambda v: v[1])[:6]:
            lines.append(f"| 荷の重さ: {g}（減りの大きい順） | " + words(*two(lambda r, g=g: weight(r, lambda x: x == g))) + " |")
        out += table(f"{word}（{len(some)} 組、301 ターン目から）", ["見た物", "切 → 入", "倍", "差 ± 揺れ"], lines)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        m = RUN.match(name)
        if not m:
            continue
        run = {}
        for p in info.get("artifacts", {}).values():
            key = "probe" if p.endswith(".why.json") else "summary" if p.endswith(".json") else None
            if key:
                run[key] = load(base, p)
        if len(run) == 2:
            data.setdefault((m["scenario"], int(m["seed"])), {})[m["arm"]] = run
    pairs = {k: v for k, v in sorted(data.items()) if set(ARMS) <= set(v)}
    text = [f"# w440-why: 場所の選び方をオンにした世界の、倒産と船のわけ（{len(pairs)} 組: " + "・".join(f"{s} 種{n}" for s, n in pairs) + "）"]
    text += part_fails(pairs) + part_age(pairs) + part_kinds(pairs) + part_sea(pairs)
    digests = [f"{s}-s{n} {arm} {p[arm]['summary'].get('digest', '')[:16]}" for (s, n), p in pairs.items() for arm in ARMS]
    text += ["", "指紋（w440-site2-1230 の同じ名前の回しと同じはず）: " + "、".join(digests)]
    missed = sum(p[arm]["probe"]["missed"] for p in pairs.values() for arm in ARMS)
    text += ["", f"倒産の知らせと、見つけた施設の数が合わなかった分: {missed:,}"]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text) + "\n")
    print("組", len(pairs))


if __name__ == "__main__":
    main()
