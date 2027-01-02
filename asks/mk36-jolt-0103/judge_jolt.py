"""mk36-jolt の判定: お金を刷った国の直し（外貨預金 FX-145・家計の上限 MK-36・値幅 FX-147 の 3 つとも入）で、
ほかの国の食べ物の足りない割合が増えて見えたのは、本物か、切の側がたまたま良かっただけか。
線は、測りを頼む前に決めた（README.md と同じ）。結果を見てから変えない。

    python3 -I judge_jolt.py <crisis か plain> <mk36-jolt の by-run …> [--first <w55-flight-0101 の by-run> <mk36-print-0101 の by-run>]

1 つの世界の数は、揺らした回の平均。組 = 世界（切と 3 つとも入）。揺れ = 組ごとの差の標準偏差 × √組の数。
"""

import json
import os
import statistics
import sys

FOODS = ("food", "fish", "meat", "grain")
SINCE = {"crisis": ("t97_120", "t121_156", "t157_end"), "plain": ("t61_120", "t121_180", "t181_300", "t301_end")}
WORLDS = {"crisis": 16, "plain": 8}
GROUPS = {"free": ("calm", "other", "issuer"), "planned": ("planned",), "crisis": ("crisis",)}
NAMES = {"free": "計画経済でない国", "planned": "計画経済の国", "crisis": "刷っている国"}
FAILS = ("facility_bankrupt", "facility_closing")
# 主の線（新しく回した物だけで読む）: どれも、超えて、しかも増えが揺れの 2 倍より大きい時だけ外れ
MAIN = {"crisis": {"free.lack": 1.05}, "plain": {"free.lack": 1.05, "planned.dark": 1.10}}
# ほかの害の線（mk36-print-0101 の線 7 と同じ数）: 新しい物だけでも、元の物と合わせても外れた時だけ外れ
SIDE = {f"{g}.{k}": v for g in ("free", "planned") for k, v in (("bought", 0.99), ("fails", 1.05), ("idle", 0.003), ("lack", 1.05), ("dark", 1.10))}
LABEL = {"lack": "4 つの食べ物の足りない割合の和", "dark": "停電", "bought": "家計が買った量", "fails": "倒産と閉鎖の始め", "idle": "失業率", "thin": "自己資本が下限を割った銀行×月"}


def cells(table, at, groups, since, first=None):
    s = 0.0
    for k, v in table.items():
        parts = k.split("|")
        if parts[-1] in since and parts[-2] in groups and (first is None or parts[0] in first):
            s += v if at is None else v[at]
    return s


def value(r, name, since):
    group, item = name.split(".")
    gs = GROUPS[group]
    if item == "lack":
        return cells(r["depth"], None, gs, since, FOODS)
    if item == "dark":
        return cells(r["power"], 2, gs, since)
    if item == "bought":
        return cells(r["level"], 0, gs, since)
    if item == "idle":
        return cells(r["jobless"], 2, gs, since) / max(1, cells(r["jobless"], 0, gs, since))
    if item == "thin":
        return cells(r["banks"], 1, gs, since)
    return sum(v for k, v in r["events"].items() if k.split("|")[0] in FAILS and k.split("|")[2] in gs and k.split("|")[3] in since)


def read(kind, roots, heads):
    """{世界: {腕: [回ごとの結果]}}。heads は、腕 → 名前の頭。"""
    data = {}
    for root in roots:
        for name in sorted(os.listdir(root)):
            arm = next((a for a, head in heads.items() if name.startswith(head)), None)
            if arm is None:
                continue
            key = name[len(heads[arm]) :].split("-j")[0]
            if (key.split("-")[0] in ("mild", "hard")) != (kind == "crisis"):
                continue
            path = f"{root}/{name}/{name}.w55.json"
            if not os.path.exists(path):
                print(f"- **結果が無い** {name}")
                continue
            with open(path, encoding="utf-8") as fh:
                data.setdefault(key, {}).setdefault(arm, []).append(json.load(fh))
    return data


def compare(data, name, since):
    rows = [[statistics.mean(value(r, name, since) for r in v[a]) for a in ("off", "all")] for _, v in sorted(data.items()) if len(v) == 2]
    gaps = [b - a for a, b in rows]
    off, on = sum(a for a, _ in rows), sum(b for _, b in rows)
    return off, on, sum(gaps), statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0, len(rows), sum(g > 0 for g in gaps)


def worse(name, got, limit):
    off, on, moved, wide, n, _ = got
    if name.endswith(".bought"):
        return on < limit * off and -moved > 2 * wide
    if name.endswith(".idle"):
        return moved / n > limit and moved > 2 * wide
    return on > limit * off and moved > 2 * wide


def words(name, got):
    off, on, moved, wide, n, more = got
    if name.endswith(".idle"):
        return f"{off / n:.4f} → {on / n:.4f}（差 {moved / n:+.4f} ± {wide / n:.4f}、増えた世界 {more} / {n}）"
    return f"{off:,.5g} → {on:,.5g}（{on / off if off else 0:.3f} 倍、差 {moved:+,.4g} ± {wide:,.3g}、増えた世界 {more} / {n}）"


def main(argv):
    first = argv[argv.index("--first") + 1 :] if "--first" in argv else []
    kind, *roots = argv[: argv.index("--first")] if first else argv
    since = SINCE[kind]
    new = read(kind, roots, {"off": "mk36j-off-", "all": "mk36j-all-"})
    old = read(kind, first, {"off": "w55-off-", "all": "mk36-all-"}) if first else {}
    done = {k: v for k, v in new.items() if len(v) == 2}
    if not done:
        raise SystemExit("組がない")
    both = {k: {a: v[a] + old.get(k, {}).get(a, []) for a in ("off", "all")} for k, v in done.items()}
    times = sorted({len(v[a]) for v in done.values() for a in v})
    print(f"## {kind}: {len(done)} / {WORLDS[kind]} 世界、揺らした回 {times}{'' if len(done) == WORLDS[kind] else '（途中）'}")
    off = sum(r.get("books_off", 0) for v in done.values() for rs in v.values() for r in rs)
    print(f"- {'合格' if not off else '**外れ**'} 帳簿の食い違い {off}、飢え {sum(r['starved'] for v in done.values() for rs in v.values() for r in rs)}")
    for name, limit in MAIN[kind].items():
        got = compare(done, name, since)
        g, item = name.split(".")
        print(f"- {'**外れ**' if worse(name, got, limit) else '合格'} 主の線 {NAMES[g]}の{LABEL[item]}（{limit} 倍まで）: {words(name, got)}")
        if old:
            print(f"  - 元の物も合わせて: {words(name, compare(both, name, since))}")
        for p in since:
            print(f"  - {p}: {words(name, compare(done, name, (p,)))}")
    print("ほかの害の線（新しい物だけでも、元の物と合わせても外れた時だけ外れ）")
    for name, limit in SIDE.items():
        if name in MAIN[kind]:
            continue
        got, whole = compare(done, name, since), compare(both, name, since)
        g, item = name.split(".")
        bad = worse(name, got, limit) and worse(name, whole, limit)
        print(f"- {'**外れ**' if bad else '合格'} {NAMES[g]}の{LABEL[item]}: {words(name, got)}" + (f"／合わせて {words(name, whole)}" if old else ""))
    print("見るだけ")
    for name in ("crisis.lack", "crisis.dark", "crisis.bought", "free.thin", "planned.thin"):
        g, item = name.split(".")
        print(f"  - {NAMES[g]}の{LABEL[item]}: {words(name, compare(done, name, since))}")
    name = "free.lack"
    spread = {a: [statistics.pvariance([value(r, name, since) for r in v[a]]) * len(v[a]) / max(1, len(v[a]) - 1) for v in done.values()] for a in ("off", "all")}
    print("  - 同じ世界・同じ腕を揺らしただけの違い（計画経済でない国の食べ物、1 本の標準偏差）: " + "、".join(f"{'切' if a == 'off' else '入'} {statistics.mean(s) ** 0.5:.1f}" for a, s in spread.items()))
    for key, v in sorted(done.items()):
        print(f"  - {key}: " + " ／ ".join(f"{'切' if a == 'off' else '入'} " + " ".join(f"{value(r, name, since):.0f}" for r in v[a] + old.get(key, {}).get(a, [])) for a in ("off", "all")))


if __name__ == "__main__":
    main(sys.argv[1:])
