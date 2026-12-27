"""power-none-1228 の集計: 命令の無い世界（場面 none）で、家計の電気の段の注文（LB-47）を途中から
入にした時の品切れの増えが、見ていない世界でも出るかを読む。

線 new_short は、見ていない種（前の測り min-shipment-1227 で見た 1・2 のほか）だけで読む。種 1・2
は、記録の台本が計算を変えていないかの確かめ（線 same）と、わけを見る表にだけ使う。
足した回しがあれば、その manifest.json も一緒に渡す（読むのは両方の種を合わせた組）。

    python3 tally.py --manifest <作業フォルダ>/manifest.json [足した分の manifest.json] \\
        --out <作業フォルダ>/script-out
"""

import argparse
import json
import os
import re
import statistics

RUN = re.compile(r"^pn-(?P<arm>off|hc)-none-s(?P<seed>[0-9]+)$")
SEEN = (1, 2)
FLIP, SPAN, BLOCKS = 151, 25, 6
SEEN_GAP = 0.337  # 種 1・2 の差の平均（ポイント）。この大きさを見分けられない揺れなら保留
FIRST_PAIRS = 10  # 足す前の、見ていない組の数。これより多ければ保留にしない
# min-shipment-1227 の同じ組・同じ腕の、最後の世界の指紋
DIGESTS = {
    ("off", 1): "ea21edb6d82a9e16290ebfe8ad549ce1bfa881e27a6a45336feb19d9922e431d",
    ("hc", 1): "5429d8ae43c8cd4f5a0f10a927bb938c5259640f0549b5f3392f5fbcfde5b6ba",
    ("off", 2): "331d99f98245eb2b8f8feb34034c63af20ee5d01d03491cb5d6fd81a11cc62c0",
    ("hc", 2): "394dc40042daf923ea0c6da75cdf2ee2937c4a346eb33a3e984a605ca94576ee",
}
(
    HOME_NEED,
    HOME_GOT,
    WORK_NEED,
    WORK_GOT,
    OFFERED,
    USED,
    PRICE,
    GRIDS,
    DARK,
    HOME_BILL,
    WORK_BILL,
) = range(11)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def read_runs(manifests):
    """種 → 腕 → {"gate": simulate の出力, "probe": 台本の出力}。両方そろった走りだけ。"""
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
                if p.endswith(".pn.json"):
                    got["probe"] = load(base, p)
                elif p.endswith(".json"):
                    got["gate"] = load(base, p)
            if len(got) == 2:
                runs.setdefault(int(m["seed"]), {})[m["arm"]] = got
    return runs


def usable(runs):
    """2 つの腕がそろい、入にする前のターンが全部同じ種だけ。外した種はわけと一緒に返す。"""
    good, dropped = {}, []
    for seed, arms in sorted(runs.items()):
        if len(arms) < 2:
            dropped.append(f"種 {seed}: 片方の腕だけ")
            continue
        a, b = arms["off"]["probe"], arms["hc"]["probe"]
        if any(a[k][: FLIP - 1] != b[k][: FLIP - 1] for k in ("short", "track")):
            dropped.append(f"種 {seed}: 入にする前のターンが違う")
        else:
            good[seed] = arms
    return good, dropped


def mean_err(values):
    """平均と標準誤差。"""
    if len(values) < 2:
        return (values[0] if values else 0.0), float("inf")
    return statistics.mean(values), statistics.stdev(values) / len(values) ** 0.5


def gap(values, digits=3, unit=""):
    mean, err = mean_err(values)
    if err == float("inf"):
        return f"{mean:+.{digits}f}{unit}"
    mark = f"（{abs(mean) / err:.1f} 倍）" if err else ""
    return f"{mean:+.{digits}f} ± {err:.{digits}f}{unit}{mark}"


def rate(run, first=FLIP, last=10**9, column=1):
    """品切れの率（%）。column 2 なら買えなかった割合の平均。"""
    rows = run["probe"]["short"][first - 1 : last]
    buyers = sum(r[0] for r in rows)
    return 100.0 * sum(r[column] for r in rows) / buyers if buyers else 0.0


def boxes(run):
    """(島, 期間の番号, 箱) を順に返す。"""
    for iid, spans in run["probe"]["islands"].items():
        for at, box in spans.items():
            yield int(iid), int(at), box


def power(run, island=None):
    sums = [0] * 11
    for iid, _, box in boxes(run):
        if island is None or iid == island:
            sums = [a + b for a, b in zip(sums, box["power"], strict=True)]
    return sums


def share(got, need):
    return 100.0 * got / need if need else 0.0


def gone(run):
    """(島, 財) → [買い手のいたターン, 品切れ, 買えなかった割合の和, 買いたい量, 約定, 値段]。"""
    out = {}
    for iid, _, box in boxes(run):
        for good, cell in box["short"].items():
            row = out.setdefault((iid, good), [0] * len(cell))
            for k, x in enumerate(cell):
                row[k] += x
    return out


def makers(run, island, good):
    """[作る施設×ターン, 操業率の平均（%）, 作った量, 多いほうから 3 つの様子]。"""
    count = rates = made = 0
    why = {}
    for iid, _, box in boxes(run):
        row = box["makers"].get(good) if iid == island else None
        if row:
            count, rates, made = count + row[0], rates + row[1], made + row[3]
            for k, n in row[2].items():
                why[k] = why.get(k, 0) + n
    top = sorted(why.items(), key=lambda x: -x[1])[:3]
    return count, rates / count / 10 if count else 0.0, made, "・".join(f"{k} {n}" for k, n in top)


def table(head, body):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(str(x) for x in row) + " |" for row in body])


def judge(runs, new):
    lines = []
    want = {k: v for k, v in DIGESTS.items() if k[1] in runs}
    same = [k for k, v in want.items() if runs[k[1]][k[0]]["gate"].get("digest") == v]
    verdict = (
        "pass" if len(same) == len(DIGESTS) else "hold" if len(want) < len(DIGESTS) else "fail"
    )
    note = f"{len(same)} / {len(DIGESTS)} 本の指紋が min-shipment-1227 と同じ"
    lines.append({"id": "same", "verdict": verdict, "note": note})
    gaps = [rate(runs[s]["hc"]) - rate(runs[s]["off"]) for s in new]
    mean, err = mean_err(gaps)
    if len(new) < FIRST_PAIRS:
        verdict = "hold"
    elif mean > 2 * err:
        verdict = "fail"
    elif len(new) <= FIRST_PAIRS and 2 * err > SEEN_GAP:
        verdict = "hold"
    else:
        verdict = "pass"
    base = statistics.mean(rate(runs[s]["off"]) for s in new) if new else 0.0
    note = f"見ていない {len(new)} 組で、切 {base:.3f}% から {gap(gaps, unit=' ポイント')}"
    lines.append({"id": "new_short", "verdict": verdict, "note": note})
    return lines


def pair_table(runs):
    head = [
        "種",
        "品切れの率 切",
        "入",
        "差",
        "買えなかった割合の差",
        "実質 GDP の比",
        "失業率の差",
    ]
    head += ["物価の比（最後）", "崩れ 切→入", "家計に届いた割合 切→入", "施設に届いた割合 切→入"]
    head += ["電気の値段の比", "家計の電気代の比", "届かなかった層 切→入"]
    body = []
    for seed, arms in runs.items():
        off, hc = arms["off"], arms["hc"]
        a, b = (x["probe"]["track"][FLIP - 1 :] for x in (off, hc))
        p, q = power(off), power(hc)
        jobs = 100 * (sum(r[3] for r in b) - sum(r[3] for r in a)) / len(a)
        fell = [
            sum((x["gate"].get("collapse") or {}).get("counts", {}).values()) for x in (off, hc)
        ]
        body.append(
            [
                f"{seed}{'（見た種）' if seed in SEEN else ''}",
                f"{rate(off):.3f}%",
                f"{rate(hc):.3f}%",
                f"{rate(hc) - rate(off):+.3f}",
                f"{rate(hc, column=2) - rate(off, column=2):+.3f}",
                f"{sum(r[0] for r in b) / sum(r[0] for r in a):.4f}",
                f"{jobs:+.2f}",
                f"{b[-1][1] / a[-1][1]:.4f}",
                f"{fell[0]}→{fell[1]}",
                f"{share(p[HOME_GOT], p[HOME_NEED]):.2f}%→{share(q[HOME_GOT], q[HOME_NEED]):.2f}%",
                f"{share(p[WORK_GOT], p[WORK_NEED]):.2f}%→{share(q[WORK_GOT], q[WORK_NEED]):.2f}%",
                f"{(q[PRICE] / q[GRIDS]) / (p[PRICE] / p[GRIDS]):.3f}",
                f"{q[HOME_BILL] / max(1, p[HOME_BILL]):.3f}",
                f"{p[DARK]}→{q[DARK]}",
            ]
        )
    return table(head, body)


def span_table(runs, new):
    body = []
    for k in range(BLOCKS):
        first, last = FLIP + k * SPAN, FLIP + (k + 1) * SPAN - 1
        gaps = [rate(runs[s]["hc"], first, last) - rate(runs[s]["off"], first, last) for s in new]
        base = statistics.mean(rate(runs[s]["off"], first, last) for s in new)
        real = [
            sum(r[0] for r in runs[s]["hc"]["probe"]["track"][first - 1 : last])
            / sum(r[0] for r in runs[s]["off"]["probe"]["track"][first - 1 : last])
            for s in new
        ]
        body.append([f"{first}〜{last}", f"{base:.3f}%", gap(gaps), gap([x - 1 for x in real], 4)])
    return table(["ターン", "切の品切れの率", "差（ポイント）", "実質 GDP の比 − 1"], body)


def good_table(runs, new):
    rows = {}
    for at, seed in enumerate(new):
        for side, arm in enumerate(("off", "hc")):
            for (_, good), cell in gone(runs[seed][arm]).items():
                row = rows.setdefault(good, [[[0, 0], [0, 0]] for _ in new])
                row[at][side][0] += cell[0]
                row[at][side][1] += cell[1]
    body = []
    for good, row in sorted(rows.items(), key=lambda x: -sum(w[0][1] for w in x[1])):
        buyers = sum(w[0][0] for w in row)
        base = sum(w[0][1] for w in row)
        gaps = [w[1][1] - w[0][1] for w in row]
        if base or any(gaps):
            each = f"{base / len(new):.1f}"
            body.append([good, f"{share(base, buyers):.2f}%", each, gap(gaps, 1)])
    head = ["財", "切の品切れの率", "切の品切れ（1 世界あたりの 島×ターン）", "差"]
    return table(head, body)


def group_table(runs, new):
    """家計の電気が変わった島と、変わらない島で、品切れの差を分ける。"""
    names = (
        "切で、値段が高くて届かなかった層のあった島",
        "ほかの、家計に届いた割合が 1 ポイント以上増えた島",
        "ほかの、1 ポイント以上減った島",
        "ほとんど変わらない島",
    )
    count = {n: [] for n in names}
    gaps = {n: [] for n in names}
    for seed in new:
        off, hc = runs[seed]["off"], runs[seed]["hc"]
        a, b = gone(off), gone(hc)
        islands = sorted({i for i, _, _ in boxes(off)} | {i for i, _, _ in boxes(hc)})
        one, two = dict.fromkeys(names, 0), dict.fromkeys(names, 0)
        for island in islands:
            p, q = power(off, island), power(hc, island)
            moved = share(q[HOME_GOT], q[HOME_NEED]) - share(p[HOME_GOT], p[HOME_NEED])
            name = names[0 if p[DARK] else 1 if moved >= 1 else 2 if moved <= -1 else 3]
            one[name] += 1
            two[name] += sum(c[1] for (i, _), c in b.items() if i == island)
            two[name] -= sum(c[1] for (i, _), c in a.items() if i == island)
        for n in names:
            count[n].append(one[n])
            gaps[n].append(two[n])
    body = [[n, f"{statistics.mean(count[n]):.1f}", gap(gaps[n], 1)] for n in names]
    return table(
        ["島の分け", "1 世界あたりの島", "品切れの差（1 世界あたりの 島×財×ターン）"], body
    )


def change_table(runs, seeds, top=12):
    """品切れの増えた・減った 島×財 の、作り手と電気の様子。"""
    rows = []
    for seed in seeds:
        a, b = (gone(runs[seed][arm]) for arm in ("off", "hc"))
        for key in sorted(set(a) | set(b)):
            was, now = a.get(key, [0] * 6), b.get(key, [0] * 6)
            if was[1] != now[1]:
                rows.append((now[1] - was[1], seed, *key, was, now))
    rows.sort(key=lambda r: (-r[0], r[1:4]))
    up = [r for r in rows if r[0] > 0]
    down = [r for r in rows if r[0] < 0]
    more, less = sum(r[0] for r in up), sum(r[0] for r in down)
    text = (
        f"品切れの増えた 島×財 は {len(up)}（合わせて {more:+d}）、減った 島×財 は {len(down)}"
        f"（合わせて {less:+d}）。増えの大きい {top} と、減りの大きい {top}。\n\n"
    )
    body = []
    for d, seed, island, good, was, now in up[:top] + down[-top:]:
        off, hc = runs[seed]["off"], runs[seed]["hc"]
        m, n = makers(off, island, good), makers(hc, island, good)
        p, q = power(off, island), power(hc, island)
        body.append(
            [
                f"種 {seed} 島 {island}",
                good,
                f"{was[1]}→{now[1]}（{d:+d}）",
                f"{m[0]}→{n[0]}",
                f"{m[1]:.0f}%→{n[1]:.0f}%",
                f"{m[2]:.0f}→{n[2]:.0f}",
                m[3],
                n[3],
                f"{share(p[HOME_GOT], p[HOME_NEED]):.1f}%→{share(q[HOME_GOT], q[HOME_NEED]):.1f}%",
                f"{share(p[WORK_GOT], p[WORK_NEED]):.1f}%→{share(q[WORK_GOT], q[WORK_NEED]):.1f}%",
                f"{(q[PRICE] / max(1, q[GRIDS])) / max(1e-9, p[PRICE] / max(1, p[GRIDS])):.2f}",
            ]
        )
    head = [
        "島",
        "財",
        "品切れ 切→入",
        "作る施設×ターン",
        "操業率の平均",
        "作った量",
        "様子 切",
        "様子 入",
    ]
    head += ["家計に届いた割合", "施設に届いた割合", "電気の値段の比"]
    return text + table(head, body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    runs, dropped = usable(read_runs(args.manifest))
    new = [s for s in runs if s not in SEEN]
    lines = judge(runs, new)
    seeds = "・".join(map(str, runs))
    text = [
        "# power-none-1228: 命令の無い世界で、家計の電気を途中から入にした時の品切れ",
        f"そろった種: {seeds}。" + (f"外した物: {'、'.join(dropped)}。" if dropped else ""),
        "\n".join(f"- {x['id']}: 【{x['verdict']}】{x['note']}" for x in lines),
        "## 組ごと（151 ターン目から後。割合の差はポイント）",
        pair_table(runs) if runs else "そろった組が無い",
    ]
    if new:
        text += [
            "## 25 ターンごと（見ていない種）",
            span_table(runs, new),
            "## 財ごと（見ていない種）",
            "たくさんの財を見るので、2 倍を超える財が 1 つ 2 つ出るのは、揺れでも起こる。",
            good_table(runs, new),
            "## 家計の電気が変わった島と変わらない島（見ていない種）",
            group_table(runs, new),
            "## 品切れの変わった 島×財（見ていない種）",
            change_table(runs, new),
        ]
    seen = [s for s in runs if s in SEEN]
    if seen:
        text += ["## 品切れの変わった 島×財（見た種 1・2）", change_table(runs, seen)]
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n\n".join(text) + "\n")
    with open(os.path.join(args.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
