"""w55 の判定: 家計と会社の外貨預金（FX-145）。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。揺れ = 組ごとの差の標準偏差 × √組の数。

    python3 -I judge55.py <crisis か plain> <by-run のあるフォルダ> [<もう 1 つの by-run>…]
"""

import json
import os
import re
import statistics
import sys

NAME = re.compile(r"^w55-(?P<arm>off|on)-(?P<key>[a-z]+-s[0-9]+)$")
PUSHES = ("mild", "hard")
SETS = {"crisis": 16, "plain": 16}
FOODS = ("food", "fish", "meat", "grain")
SINCE = {"crisis": ("t97_120", "t121_156", "t157_end"), "plain": ("t61_120", "t121_180", "t181_300", "t301_end")}
# 危機の国
PART = 0.7  # 「7 割以上の国で」
BIG, ENOUGH, HALF = 0.20, 0.02, 0.5  # 目減りがこれより大きい国の、この割合以上が外貨、半分以上の国で（板に外貨の売りが無い月は替えられない）
DRAIN, FEW = 0.10, 0.25  # 1 年に出ていくお金が年の GDP のこの割合を超える国は、この割合まで
CATCH = 1.25  # 決済通貨の値段 ÷ 輸入する財の自国の値段（どちらも刷り始めの月を 1 とした高さ）の真ん中は、ここまで
CHEAP = 2.7  # 刷る間に、通貨が物価（CPI）よりどれだけ安くなるか（いちばん深い月。真ん中の国）
STAY = 0.5  # 刷り終わって 3 年後の外貨の割合 ÷ 刷り終わった月の割合が、これより大きい（PART 以上の国で）
CRISIS = 0.90  # 危機の国の家計が買った量
# ほかの国
AMOUNT, GROWTH = 0.99, 0.98
FAILS, WORSE, IDLE, PRICE = 1.05, 1.10, 0.003, 1.05  # どれも、超えて、しかも増えが揺れの 2 倍より大きければ外れ
BANK = 2.5  # 銀行: 悪い方への差 ÷ 揺れ がこれを超えれば外れ
ROOM = 42


def cells(table, at=None, first=None, groups=None, since=()):
    s = 0.0
    for k, v in table.items():
        parts = k.split("|")
        if parts[-1] not in since or (groups and parts[-2] not in groups) or (first and parts[0] not in first):
            continue
        s += v if at is None else v[at]
    return s


def read(kind, roots):
    data = {}
    for root, name in sorted((place, run) for place in roots for run in os.listdir(place)):
        m = NAME.match(name)
        if not m or (m["key"].split("-")[0] in PUSHES) != (kind == "crisis"):
            continue
        with open(f"{root}/{name}/{name}.w55.json", encoding="utf-8") as fh:
            run = json.load(fh)
        run["crash"] = 0
        if kind == "plain":
            with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
                run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(m["key"], {})[m["arm"]] = run
    return {k: (v["off"], v["on"]) for k, v in sorted(data.items()) if len(v) == 2}


def flight(pairs):
    """危機の国ごとの行（月の並びは 85 ターン目から）。"""
    rows = []
    for key, (off, on) in pairs.items():
        for c, seq in on["months"].items():
            was = off["months"][c]
            if len(seq) < 72 or not seq[0]["rate"] or not was[0]["rate"]:
                continue
            units = [(m["households"] + m["firms"]) / m["rate"] for m in seq]
            drain = max(
                sum((units[i] - units[i - 1]) * seq[i]["rate"] for i in range(k, k + 12)) / max(1.0, sum(m["gdp"] for m in seq[k : k + 12]))
                for k in range(1, len(seq) - 11)
            )
            late = sum(seq[i]["to"] is None and units[i] > units[i - 1] * 1.0005 + 1 for i in range(1, len(seq)))  # 逃げる訳の無い月に増えた月
            goods, weight = on["traded"][c], on["traded"][c]["weight"]
            kept = {g: w for g, w in weight.items() if goods["first"].get(g) and goods["last"].get(g)}
            traded = sum(w * goods["last"][g] / goods["first"][g] for g, w in kept.items()) / max(1e-9, sum(kept.values()))
            rows.append({
                "key": key, "c": c, "loss": statistics.mean(m["loss"] for m in seq[24:36]), "s36": seq[35]["share"], "s72": seq[71]["share"], "drain": drain,
                "rate": seq[35]["rate"] / seq[0]["rate"], "rate_off": was[35]["rate"] / was[0]["rate"], "cpi": seq[35]["cpi"] / max(1e-9, seq[0]["cpi"]),
                "match": seq[35]["rate"] / seq[0]["rate"] / max(1e-9, traded), "deep": max(m["rate"] / seq[0]["rate"] / max(1e-9, m["cpi"] / seq[0]["cpi"]) * (m["abroad"] / max(1e-9, seq[0]["abroad"])) for m in seq[:36]),
                "cpi_off": was[35]["cpi"] / max(1e-9, was[0]["cpi"]), "late": late,
            })  # fmt: skip
    return rows


def main(kind, *roots):
    pairs, since = read(kind, roots), SINCE[kind]
    if not pairs:
        raise SystemExit("組がない")
    whole = "" if len(pairs) == SETS[kind] else "（途中）"
    say = lambda ok, text: print(f"- {'合格' if ok else '**外れ**'}{whole} {text}")  # noqa: E731
    print(f"## 切 → 入（{kind}、{len(pairs)} / {SETS[kind]} 組）")
    sets = {"calm": ("calm",), "other": ("other",), "planned": ("planned",)} if kind == "crisis" else {"other": ("calm", "other", "issuer"), "planned": ("planned",)}
    names = {"calm": "資本取引が自由な国", "other": "ほかの国", "planned": "計画経済の国", "crisis": "危機の国", "free": "計画経済でない国"}
    fails = ("facility_bankrupt", "facility_closing")
    view = {}
    for g, groups in (sets | {"crisis": ("crisis",), "free": ("calm", "other", "issuer")}).items():
        at = dict(groups=groups, since=since)
        view[f"{g}.bought"] = lambda r, at=at: cells(r["level"], 0, **at)
        view[f"{g}.level"] = lambda r, at=at: cells(r["level"], 1, **at) / max(1, cells(r["level"], 0, **at))
        view[f"{g}.made"] = lambda r, at=at: cells(r["made"], **at)
        view[f"{g}.lack"] = lambda r, at=at: cells(r["depth"], None, FOODS, **at)
        view[f"{g}.dark"] = lambda r, at=at: cells(r["power"], 2, **at)
        view[f"{g}.idle"] = lambda r, at=at: cells(r["jobless"], 2, **at) / max(1, cells(r["jobless"], 0, **at))
        view[f"{g}.underfed"] = lambda r, at=at: cells(r["underfed"], **at)
        view[f"{g}.failed"] = lambda r, at=at: cells(r["banks"], 3, **at)
        view[f"{g}.thin"] = lambda r, at=at: cells(r["banks"], 1, **at)
        view[f"{g}.fails"] = lambda r, gs=groups: sum(v for k, v in r["events"].items() if k.split("|")[0] in fails and k.split("|")[2] in gs and k.split("|")[3] in since)
    view |= {"crash": lambda r: r["crash"], "made": lambda r: r["made_last"], "people": lambda r: r["population"], "deaths": lambda r: cells(r["deaths"], since=since)}

    def both(name):
        off, on = ([view[name](p[i]) for p in pairs.values()] for i in (0, 1))
        gaps = [b - a for a, b in zip(off, on, strict=True)]
        return sum(off), sum(on), sum(gaps), statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0

    s = {name: both(name) for name in view}
    n = len(pairs)
    worse = lambda name, limit: s[name][1] > limit * s[name][0] and s[name][2] > 2 * s[name][3]  # noqa: E731

    def words(name):
        off, on, moved, wide = s[name]
        if name.split(".")[-1] in ("level", "idle"):
            return f"{off / n:,.4g} → {on / n:,.4g}（差 {moved / n:+,.3g} ± {wide / n:,.3g}）"
        return f"{off:,.5g} → {on:,.5g}（{on / off if off else 0:.3f} 倍、差 {moved:+,.3g} ± {wide:,.3g}）"

    if kind == "crisis":
        rows = flight(pairs)
        print("危機の国: 目減り%（25〜36 か月目）| 外貨% 36 → 72 か月目 | 1 年の流出の最大 %GDP | 決済通貨 切 → 入 | 物価 切 → 入 | 通貨÷輸入財 | 実質の安さの最大")
        for x in rows:
            print(f"  {x['key']} {x['c']} | {100 * x['loss']:.0f} | {100 * x['s36']:.1f} → {100 * x['s72']:.1f} | {100 * x['drain']:.1f} | {x['rate_off']:.2f} → {x['rate']:.2f} | {x['cpi_off']:.2f} → {x['cpi']:.2f} | {x['match']:.2f} | {x['deep']:.2f}")
        mild, hard = ([x for x in rows if x["key"].startswith(p)] for p in PUSHES)
        big = [x for x in hard if x["loss"] > BIG]
        cheap, ran = (lambda part: sum(x["rate"] > x["rate_off"] for x in part)), (lambda part: sum(x["s36"] >= ENOUGH for x in part))  # noqa: E731
        more = lambda part: statistics.median(x["rate"] / x["rate_off"] for x in part) if part else 0.0  # noqa: E731
        say(hard and cheap(hard) >= PART * len(hard), f"1 通貨が安くなる（激しい世界）: 36 か月目の決済通貨の値段が切より高い国 {cheap(hard)} / {len(hard)}（切との比の真ん中 {more(hard):.3f}）")
        say(big and ran(big) >= HALF * len(big), f"2 逃げる（激しい世界）: 目減りが年 20% を超えた {len(big)} か国のうち、36 か月目に 2% 以上が外貨 {ran(big)}")
        catch, deep = (statistics.median(x[k] for x in rows) for k in ("match", "deep"))
        say(sum(x["drain"] > DRAIN for x in rows) <= FEW * len(rows), f"4 逃げすぎない: 1 年の流出が GDP の 10% を超えた国 {sum(x['drain'] > DRAIN for x in rows)} / {len(rows)}（最大 {100 * max(x['drain'] for x in rows):.1f}%）")
        say(catch <= CATCH and deep <= CHEAP, f"5 下がりすぎない: 通貨 ÷ 輸入する財の自国の値段の真ん中 {catch:.2f}、物価より安くなるいちばん深い月の真ん中 {deep:.2f} 倍")
        kept, late = [x["s72"] / x["s36"] for x in rows if x["s36"] >= ENOUGH], sum(x["late"] for x in rows)
        good = sum(k > STAY for k in kept)
        say(not late and good >= PART * len(kept), f"6 落ち着いたら新しくは逃げず、急には戻らない: 逃げる訳の無い月に外貨が増えた月 {late}、3 年後も刷り終わった月の半分より多く残る国 {good} / {len(kept)}")
        print(f"- 見るだけ（ゆるい世界）: 決済通貨の値段が切より高い国 {cheap(mild)} / {len(mild)}（切との比の真ん中 {more(mild):.3f}）、2% 以上が外貨の国 {ran(mild)}")
        say(s["crisis.bought"][1] >= CRISIS * s["crisis.bought"][0], f"7 危機の国の家計が買った量: {words('crisis.bought')}")
    held = sum(len(on["calm_held"]) for _, on in pairs.values())
    say(not held, f"3 落ち着いた国は逃げない: 目減りが 10% を超えたことのない国の、外貨のある月 {held}")
    for g in sets:
        say(s[f"{g}.bought"][1] >= AMOUNT * s[f"{g}.bought"][0], f"{names[g]}の家計が買った量: {words(f'{g}.bought')}")
    say(not worse("free.fails", FAILS), f"倒産と閉鎖の始め（危機の国と計画経済の国を除く）: {words('free.fails')}")
    say(not (s["free.idle"][2] / n > IDLE and s["free.idle"][2] > 2 * s["free.idle"][3]), f"失業率（同じ）: {words('free.idle')}")
    for g in ("free", "planned"):
        say(not worse(f"{g}.lack", FAILS), f"{names[g]}の 4 つの食べ物の足りない割合の和: {words(f'{g}.lack')}")
        say(not worse(f"{g}.dark", WORSE), f"{names[g]}の停電: {words(f'{g}.dark')}")
    for name, label in (("free.failed", "破綻した銀行の数"), ("free.thin", "自己資本が下限を割った銀行×月")):
        off, on, moved, wide = s[name]
        say(moved <= BANK * wide or moved <= 0, f"{label}（危機の国と計画経済の国を除く）: {words(name)}")
    off_books = sum(r["mismatch"] + (r.get("books_off") or 0) for pair in pairs.values() for r in pair)
    say(not off_books, f"帳簿の食い違い {off_books}")
    if kind == "plain":
        level = statistics.median(view["free.level"](b) / view["free.level"](a) for a, b in pairs.values())
        say(level <= PRICE, f"家計が買った物の値段の高さの、組の比の真ん中 {level:.3f}")
        for name, label in (("made", "終わりの 50 ターンの作った物の量"), ("people", "終わりの人口")):
            say(s[name][1] >= GROWTH * s[name][0], f"{label}: {words(name)}")
        say(s["crash"][1] <= s["crash"][0] + ROOM, f"崩れ: {words('crash')}")
    same = sum(a.get("digest") == b.get("digest") for a, b in pairs.values()) if kind == "crisis" else 0
    print("見るだけ:")
    for g in ("crisis", "free", "planned"):
        for name, label in (("made", "作った量"), ("idle", "失業率"), ("dark", "停電"), ("fails", "倒産と閉鎖の始め"), ("lack", "食べ物の足りない割合の和"), ("underfed", "食べられた割合 0.95 未満の島×月"), ("failed", "破綻した銀行"), ("thin", "下限を割った銀行×月"), ("level", "買った物の値段の高さ")):
            print(f"  - {names[g]}の{label}: {words(f'{g}.{name}')}")
    print(f"  - 死んだ人: {words('deaths')}")
    if kind == "crisis":
        print("  - 84 ターン目までが同じ組", sum(a["digest84"] == b["digest84"] for a, b in pairs.values()), "/", n, "終わりまで同じ組", same)


if __name__ == "__main__":
    main(*sys.argv[1:])
