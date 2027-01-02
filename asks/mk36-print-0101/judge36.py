"""mk36 の判定: お金を刷った国の物価（家計の払う上限 MK-36 ＋ 為替の値幅 FX-147 ＋ 外貨預金 FX-145）。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。揺れ = 組ごとの差の標準偏差 × √組の数。

切（off）と外貨預金だけ（fd）の腕は、w55-flight-0101 の w55-off-*・w55-on-* をそのまま使う。

    python3 -I judge36.py <crisis か plain> <w55-flight-0101 の by-run> <mk36 の by-run>
    JUDGE_ARM=print python3 -I judge36.py crisis …  # 3 つとも入が外れた時
"""

import json
import os
import statistics
import sys

NAMES = {"off": "w55-off-", "fd": "w55-on-", "print": "mk36-print-", "all": "mk36-all-", "again": "mk36-off-"}
LABEL = {"off": "全部切", "fd": "外貨預金だけ", "print": "MK-36 と値幅", "all": "3 つとも"}
SETS = {"crisis": 16, "plain": 16}
MAIN = os.environ.get("JUDGE_ARM", "all")  # 判定する腕。外貨預金が線に外れた時だけ、JUDGE_ARM=print で「MK-36 と値幅」を読む
FOODS = ("food", "fish", "meat", "grain")
SINCE = {"crisis": ("t97_120", "t121_156", "t157_end"), "plain": ("t61_120", "t121_180", "t181_300", "t301_end")}
LIMIT = 0.094  # 物価の見込みのうち、お金を刷った分がこれを超えた月から、家計の上限が動く
# 刷っている国
HIGHER, REACH = 0.9, 0.5  # 物価の伸びが切より高い国の割合・実際の伸び ÷ 見込みの真ん中
THIN = 0.8  # 預金 ÷ 月の GDP が切より低い国の割合
CATCH = (0.8, 1.25)  # 決済通貨の値段 ÷ 輸入する財の自国の値段（刷り始めの月 = 1）の真ん中
CALM, BACK, MONTHS, LATE = 0.20, 0.7, 24, 0.1  # やめた後、この月の内に伸びが年 20% を切る国の割合・204 ターン目にまだ 20% を超える国の割合
DRAIN, FEW = 0.10, 0.25  # 1 年に出ていくお金が年の GDP のこの割合を超える国は、この割合まで
CRISIS = 0.90  # 刷っている国の家計が買った量
# ほかの国（w55-flight-0101 と同じ）
AMOUNT, GROWTH = 0.99, 0.98
FAILS, WORSE, IDLE, PRICE = 1.05, 1.10, 0.003, 1.05  # どれも、超えて、しかも増えが揺れの 2 倍より大きければ外れ
BANK = 2.5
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
        arm = next((a for a, head in NAMES.items() if name.startswith(head)), None)
        if arm is None:
            continue
        key = name[len(NAMES[arm]) :]
        if (key.split("-")[0] in ("mild", "hard")) != (kind == "crisis"):
            continue
        if not os.path.exists(f"{root}/{name}/{name}.w55.json"):
            print(f"- **結果が無い** {name}")
            continue
        with open(f"{root}/{name}/{name}.w55.json", encoding="utf-8") as fh:
            run = json.load(fh)
        run["crash"] = 0
        if kind == "plain":
            with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
                run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(key, {})[arm] = run
    return data


def one(run, c):
    """危機の国 1 つの、刷る 36 か月とその後の数（月の並びは 85 ターン目から）。"""
    seq = run["months"][c]
    if len(seq) < 72 or not seq[0]["rate"]:
        return None
    goods, weight = run["traded"][c], run["traded"][c]["weight"]
    kept = {g: w for g, w in weight.items() if goods["first"].get(g) and goods["last"].get(g)}
    traded = sum(w * goods["last"][g] / goods["first"][g] for g, w in kept.items()) / max(1e-9, sum(kept.values()))
    units = [(m["households"] + m["firms"]) / m["rate"] for m in seq]
    year = [seq[i]["cpi"] / max(1e-9, seq[i - 12]["cpi"]) - 1 for i in range(12, len(seq))]  # 13 か月目から
    drain = max(
        sum((units[i] - units[i - 1]) * seq[i]["rate"] for i in range(k, k + 12)) / max(1.0, sum(m["gdp"] for m in seq[k : k + 12])) for k in range(1, len(seq) - 11)
    )
    return {
        "up": (seq[35]["cpi"] / max(1e-9, seq[0]["cpi"])) ** (12 / 35) - 1,
        "expected": statistics.mean(m["expected"] for m in seq[:36]),
        "saved": seq[35]["deposits"] / max(1.0, seq[35]["gdp"]),
        "match": seq[35]["rate"] / seq[0]["rate"] / max(1e-9, traded),
        "back": next((n + 1 for n, g in enumerate(year[24:]) if g < CALM), None),  # 37 か月目から数えて何か月目か
        "low": 100 * min(year[24:60]),
        "last": year[-1],
        "drain": drain,
        "share": seq[35]["share"],
        "hungry": sum((m["fed"] or 1) < 0.95 for m in seq[:36]),
        "dark": sum((m.get("dark") or 0) > 0 for m in seq[:36]),
        "wage": (seq[35].get("wage") or 0) / seq[35]["cpi"] / max(1e-9, (seq[0].get("wage") or 0) / seq[0]["cpi"]) if seq[0].get("wage") else None,
    }


def main(kind, *roots):
    data, since = read(kind, roots), SINCE[kind]
    again = {k: v for k, v in data.items() if "again" in v and "off" in v}
    marks = ("digest84", "digest") if kind == "crisis" else ("made_last", "cpi_last", "population", "real_gdp")
    for key, v in again.items():
        same = all(v["again"].get(m) == v["off"].get(m) for m in marks)
        print(f"- {'合格' if same else '**外れ**'} 切の腕を回し直した {key}: {'w55-flight-0101 と同じ' if same else '違う。ここで止めて、わけを調べる'}")
    pairs = {k: (v["off"], v[MAIN]) for k, v in sorted(data.items()) if "off" in v and MAIN in v}
    if not pairs:
        raise SystemExit("組がない")
    n = len(pairs)
    whole = "" if n == SETS[kind] else "（途中）"
    say = lambda ok, text: print(f"- {'合格' if ok else '**外れ**'}{whole} {text}")  # noqa: E731
    print(f"## 全部切 → {LABEL[MAIN]}入（{kind}、{n} / {SETS[kind]} 組）")
    sets = {"calm": ("calm",), "other": ("other",), "planned": ("planned",)} if kind == "crisis" else {"other": ("calm", "other", "issuer"), "planned": ("planned",)}
    names = {"calm": "資本取引が自由な国", "other": "ほかの国", "planned": "計画経済の国", "crisis": "刷っている国", "free": "計画経済でない国"}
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
    printing = {"bought": ("t85_96", "t97_120"), "since": ("t121_156", "t157_end")}  # 刷る間・やめた後
    for name, periods in printing.items():
        view[f"crisis.{name}"] = lambda r, periods=periods: cells(r["level"], 0, groups=("crisis",), since=periods)

    def both(name, base="off"):
        rows = [(view[name](v[base]), view[name](v[MAIN])) for v in data.values() if base in v and MAIN in v]
        gaps = [b - a for a, b in rows]
        return sum(a for a, _ in rows), sum(b for _, b in rows), sum(gaps), statistics.stdev(gaps) * len(gaps) ** 0.5 if len(gaps) > 1 else 0.0

    s = {name: both(name) for name in view}
    worse = lambda name, limit: s[name][1] > limit * s[name][0] and s[name][2] > 2 * s[name][3]  # noqa: E731

    def words(name):
        off, on, moved, wide = s[name]
        if name.split(".")[-1] in ("level", "idle"):
            return f"{off / n:,.4g} → {on / n:,.4g}（差 {moved / n:+,.3g} ± {wide / n:,.3g}）"
        return f"{off:,.5g} → {on:,.5g}（{on / off if off else 0:.3f} 倍、差 {moved:+,.3g} ± {wide:,.3g}）"

    if kind == "crisis":
        rows = {a: [] for a in LABEL}
        for key, v in sorted(data.items()):
            for arm in LABEL:
                for c in (v.get(arm) or {}).get("months", {}):
                    if (got := one(v[arm], c)) is not None:
                        rows[arm].append({"key": key, "c": c, **got})
        by = {a: {(r["key"], r["c"]): r for r in rs} for a, rs in rows.items()}
        mid = lambda rs, k: statistics.median(r[k] for r in rs) if rs else 0.0  # noqa: E731
        print("腕 | 国 | 物価の伸び 年% | ÷ 見込み | 預金÷月 GDP | 通貨÷輸入財 | 年 20% を切るまで（月）| やめた後の最低 年% | 204 ターン目 年% | 流出の最大 %GDP | 外貨% | 食べ物・停電の足りない月（1 国あたり）| 実質賃金")
        for push in ("hard", "mild"):
            for arm in LABEL:
                rs = [r for r in rows[arm] if r["key"].startswith(push)]
                if rs:
                    back = [r["back"] for r in rs if r["back"]]
                    pay = [r["wage"] for r in rs if r["wage"]]
                    print(f"  {push} {LABEL[arm]} | {len(rs)} | {100 * mid(rs, 'up'):.0f} | {statistics.median(r['up'] / max(1e-9, r['expected']) for r in rs):.2f} | {mid(rs, 'saved'):.1f} | {mid(rs, 'match'):.2f} | {statistics.median(back) if back else 0:.0f}（{len(back)}）| {mid(rs, 'low'):.0f} | {100 * mid(rs, 'last'):.0f} | {100 * mid(rs, 'drain'):.1f} | {100 * mid(rs, 'share'):.1f} | {sum(r['hungry'] for r in rs) / len(rs):.1f}・{sum(r['dark'] for r in rs) / len(rs):.1f} | {statistics.median(pay) if pay else 0:.2f}")  # fmt: skip
        hard = [r for r in rows[MAIN] if r["key"].startswith("hard") and (r["key"], r["c"]) in by["off"]]
        off_of = lambda r: by["off"][r["key"], r["c"]]  # noqa: E731
        up, thin = sum(r["up"] > off_of(r)["up"] for r in hard), sum(r["saved"] < off_of(r)["saved"] for r in hard)
        reach = statistics.median(r["up"] / max(1e-9, r["expected"]) for r in hard) if hard else 0.0
        say(hard and up >= HIGHER * len(hard) and reach >= REACH, f"1 物価が刷ったお金に見合って上がる（激しい世界）: 切より高い国 {up} / {len(hard)}、実際 ÷ 見込みの真ん中 {reach:.2f}")
        say(hard and thin >= THIN * len(hard), f"2 預金がたまり続けない（激しい世界）: 預金 ÷ 月の GDP が切より低い国 {thin} / {len(hard)}")
        say(hard and CATCH[0] <= mid(hard, "match") <= CATCH[1], f"3 通貨が追いつく（激しい世界）: 通貨 ÷ 輸入する財の自国の値段の真ん中 {mid(hard, 'match'):.2f}")
        every = rows[MAIN]
        back, late = sum(r["back"] is not None and r["back"] <= MONTHS for r in every), sum(r["last"] > CALM for r in every)
        say(back >= BACK * len(every) and late <= LATE * len(every), f"4 やめれば戻る: 24 か月の内に物価の伸びが年 20% を切る国 {back} / {len(every)}、204 ターン目に 20% を超える国 {late}")
        drained = sum(r["drain"] > DRAIN for r in every)
        say(drained <= FEW * len(every), f"5 お金が出ていきすぎない: 1 年の流出が GDP の 10% を超えた国 {drained} / {len(every)}（最大 {100 * max(r['drain'] for r in every):.1f}%）")
        say(s["crisis.bought"][1] >= CRISIS * s["crisis.bought"][0], f"6 刷っている国の家計が買った量（刷る 36 か月）: {words('crisis.bought')}")
    else:
        both_in = {k: v[MAIN] for k, v in data.items() if "fd" in v and MAIN in v}
        loud, wide = (sorted(k for k, r in both_in.items() if test(r)) for test in (lambda r: max(r["printed"].values()) > LIMIT, lambda r: r["widened"]))
        quiet = [k for k in both_in if k not in loud and k not in wide]
        same = [k for k in quiet if all(data[k]["fd"].get(m) == data[k]["all"].get(m) for m in marks)]
        say(len(same) == len(quiet), f"10 刷った分が年 9.4% を超えた月も、値幅を広げた月も無い世界は、外貨預金だけの腕と同じ: {len(same)} / {len(quiet)}（超えた月のある世界 {len(loud)}、広げた月のある世界 {len(wide)}）")
    for g in sets:
        say(s[f"{g}.bought"][1] >= AMOUNT * s[f"{g}.bought"][0], f"7 {names[g]}の家計が買った量: {words(f'{g}.bought')}")
    say(not worse("free.fails", FAILS), f"7 倒産と閉鎖の始め（刷っている国と計画経済の国を除く）: {words('free.fails')}")
    say(not (s["free.idle"][2] / n > IDLE and s["free.idle"][2] > 2 * s["free.idle"][3]), f"7 失業率（同じ）: {words('free.idle')}")
    for g in ("free", "planned"):
        say(not worse(f"{g}.lack", FAILS), f"7 {names[g]}の 4 つの食べ物の足りない割合の和: {words(f'{g}.lack')}")
        say(not worse(f"{g}.dark", WORSE), f"7 {names[g]}の停電: {words(f'{g}.dark')}")
    for name, label in (("free.failed", "破綻した銀行の数"), ("free.thin", "自己資本が下限を割った銀行×月")):
        _, _, moved, wide = s[name]
        say(moved <= BANK * wide or moved <= 0, f"8 {label}（刷っている国と計画経済の国を除く）: {words(name)}")
    off_books = sum(r["mismatch"] + (r.get("books_off") or 0) for v in data.values() for a, r in v.items() if a in ("print", "all", "again"))
    say(not off_books, f"9 帳簿の食い違い {off_books}")
    if kind == "plain":
        level = statistics.median(view["free.level"](b) / view["free.level"](a) for a, b in pairs.values())
        say(level <= PRICE, f"11 家計が買った物の値段の高さの、組の比の真ん中 {level:.3f}")
        for name, label in (("made", "終わりの 50 ターンの作った物の量"), ("people", "終わりの人口")):
            say(s[name][1] >= GROWTH * s[name][0], f"11 {label}: {words(name)}")
        say(s["crash"][1] <= s["crash"][0] + ROOM, f"11 崩れ: {words('crash')}")
    print("見るだけ:")
    for g in ("crisis", "free", "planned"):
        for name, label in (("made", "作った量"), ("idle", "失業率"), ("dark", "停電"), ("fails", "倒産と閉鎖の始め"), ("lack", "食べ物の足りない割合の和"), ("underfed", "食べられた割合 0.95 未満の島×月"), ("failed", "破綻した銀行"), ("thin", "自己資本が下限を割った銀行×月")):
            print(f"  - {names[g]}の{label}: {words(f'{g}.{name}')}")
    if kind == "crisis":
        print(f"  - 刷っている国の家計が買った量（やめた後）: {words('crisis.since')}")
    print(f"  - 死んだ人: {words('deaths')}")
    fled = {k: v[MAIN].get("calm_fled") or [] for k, v in data.items() if MAIN in v}
    print(f"  - 自国の実質の目減りが年 1 割を超えたことのない国の、逃がした外貨のある国×月（{LABEL[MAIN]}入）: {sum(map(len, fled.values()))}（世界 {sum(1 for x in fled.values() if x)} / {len(fled)}）")
    for base in ("fd", "print"):
        rows_ = {name: both(name, base) for name in view if name.endswith((".bought", ".level"))}
        if any(v[0] for v in rows_.values()):
            print(f"  - {LABEL[base]} と比べた家計の買った量: " + "、".join(f"{names[k.split('.')[0]]} {v[1] / v[0]:.3f} 倍" for k, v in rows_.items() if k.endswith(".bought") and v[0]))


if __name__ == "__main__":
    main(*sys.argv[1:])
