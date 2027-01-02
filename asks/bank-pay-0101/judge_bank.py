"""bank-pay-0101 の判定: 銀行の配当（BK-65）・決算の後の貸し倒れ（BK-68）・売り買いの無い国債の利回り（BK-66）。
線は、測りを頼む前に決めた（README.md と同じ数）。結果を見てから変えない。揺れ = 組ごとの差の標準偏差 × √組の数。

    python3 -I judge_bank.py pay <by-run>    # 初めから入（16 組）
    python3 -I judge_bank.py late <by-run>   # 300 ターン目から入（500 ターンの世界の 12 組。301 ターンから後だけを読む）
"""

import json
import os
import statistics
import sys

NAMES = {"off": "bank-off-", "pay": "bank-pay-", "late": "bank-late-"}
SETS = {"pay": 16, "late": 12}
SINCE = {"pay": ("t61_120", "t121_180", "t181_300", "t301_end"), "late": ("t301_end",)}
FOODS = ("food", "fish", "meat", "grain")
FREE = ("calm", "other", "issuer")  # 計画経済でない国
# 効き
PILED, LOWER, THIN = 0.15, 0.9, 0.2  # 切で自己資本が預金の 1 割 5 分を超えた国・そのうち切より低い国の割合・入の側の真ん中
STOPS = 1 / 3  # 途中から入: たまった分は返さない形なので、「真ん中が 2 割まで」の代わりに、オンにしてからの増えが切の増えの 3 分の 1 まで
LIGHTER = 0.75  # 国の借金 ÷ 年の GDP の、国の平均が切より低い組の割合
GAP = 0.1  # 利回りと、銀行の求める利回りの開きが 1.5 ポイントを超えた区分×月の割合（切に対して）
# 害
AMOUNT, GROWTH = 0.99, 0.98
FAILS, WORSE, IDLE, PRICE = 1.05, 1.10, 0.003, 1.05  # どれも、超えて、しかも増えが揺れの 2 倍より大きければ外れ
BANK, ROOM = 2.5, 42
HEAVY, STILL, CHEAP = 1.5, 0.02, 6.0  # 日本の型: 借金が年の GDP の 1.5 倍以上・物価の伸びが年 2% まで・1〜3 年の利回りが 6% まで
KEPT, JUMP = 0.98, 0.02


def cells(table, at=None, first=None, groups=None, since=()):
    s = 0.0
    for k, v in (table or {}).items():
        parts = k.split("|")
        if parts[-1] not in since or (groups and parts[-2] not in groups) or (first and parts[0] not in first):
            continue
        s += v if at is None else v[at] if at < len(v) else 0
    return s


def read(kind, root):
    data = {}
    for name in sorted(os.listdir(root)):
        arm = next((a for a, head in NAMES.items() if name.startswith(head)), None)
        if arm not in ("off", kind):
            continue
        if not os.path.exists(f"{root}/{name}/{name}.w55.json"):
            print(f"- **結果が無い** {name}")
            continue
        with open(f"{root}/{name}/{name}.w55.json", encoding="utf-8") as fh:
            run = json.load(fh)
        with open(f"{root}/{name}/{name}.json", encoding="utf-8") as fh:
            run["crash"] = sum(((json.load(fh).get("collapse") or {}).get("counts") or {}).values())
        data.setdefault(name[len(NAMES[arm]) :], {})[arm] = run
    return {k: v for k, v in data.items() if "off" in v and kind in v}


def rows(run, i):
    return {r[0]: r for r in run["track"].get(i, [])}


def rate(row, was):
    return (row[7] / max(1e-9, was[7])) ** (12 / (row[0] - was[0])) - 1


def japan(data, kind):
    """切の側で、真ん中の時点に借金が重く物価の静かな国（計画経済でない国）の、その後を比べる。"""
    found = []
    for key, v in data.items():
        for i in v["off"]["track"]:
            a, b = rows(v["off"], i), rows(v[kind], i)
            end = max(a)
            at = 300 if end >= 450 else 150
            if at not in a or at - 50 not in a or a[at][1] not in FREE or end not in b or at not in b:
                continue
            if not (a[at][3] >= HEAVY and a[at][5] <= CHEAP and rate(a[at], a[at - 50]) <= STILL):
                continue
            later = [t for t in a if t > at and t in b]
            bought = [sum(x[t][8] for t in later) for x in (a, b)]
            found.append({
                "key": key, "i": i, "bought": bought[1] / max(1, bought[0]), "jump": rate(b[end], b[at]) - rate(a[end], a[at]),
                "default": [sum(x[t][13] for t in later) for x in (a, b)], "top": [sum(x[t][12] for t in later) for x in (a, b)],
                "debt": (a[end][3], b[end][3]),
            })  # fmt: skip
    return found


def main(kind, root):
    data, since = read(kind, root), SINCE[kind]
    if not data:
        raise SystemExit("組がない")
    n = len(data)
    whole = "" if n == SETS[kind] else "（途中）"
    say = lambda ok, text: print(f"- {'合格' if ok else '**外れ**'}{whole} {text}")  # noqa: E731
    look = lambda text: print(f"  - {text}")  # noqa: E731
    print(f"## 切 → {'初めから入' if kind == 'pay' else '300 ターン目から入'}（{n} / {SETS[kind]} 組）")
    if kind == "late":
        same = sum(v["late"]["later"][1] == v["off"].get("digest300") for v in data.values())
        say(same == n, f"0 300 ターン目まで、切の腕と同じ世界: {same} / {n}")
    sets, names = {"free": FREE, "planned": ("planned",)}, {"free": "計画経済でない国", "planned": "計画経済の国"}
    fails = ("facility_bankrupt", "facility_closing")
    view = {}
    for g, groups in sets.items():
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
        view[f"{g}.top"] = lambda r, at=at: cells(r["bal"], 4, **at)
        view[f"{g}.banks"] = lambda r, gs=groups: per_country(r, gs, since)
        for name, spot in (("debt", 2), ("burden", 3), ("capital", 1), ("written", 10)):
            view[f"{g}.{name}"] = lambda r, gs=groups, spot=spot: last(r["bal"], spot, gs, since)
        view[f"{g}.default"] = lambda r, gs=groups: sum(v for k, v in (r.get("bond_log") or {}).items() if "default" in k.split("|")[0] and k.split("|")[1] in gs)
        view[f"{g}.unsold"] = lambda r, gs=groups: cells(r.get("bond_log"), None, ("bonds_unsold",), gs, ("t1_60",))
    view |= {"crash": lambda r: r["crash"], "made": lambda r: r["made_last"], "people": lambda r: r["population"], "deaths": lambda r: cells(r["deaths"], since=since)}

    def both(name):
        got = [(view[name](v["off"]), view[name](v[kind])) for v in data.values()]
        gaps = [b - a for a, b in got]
        return sum(a for a, _ in got), sum(b for _, b in got), sum(gaps), statistics.stdev(gaps) * n**0.5 if n > 1 else 0.0

    s = {name: both(name) for name in view}
    worse = lambda name, limit: s[name][1] > limit * s[name][0] and s[name][2] > 2 * s[name][3]  # noqa: E731

    def words(name):
        off, on, moved, wide = s[name]
        if name.split(".")[-1] in ("level", "idle", "debt", "burden", "capital", "written", "banks"):
            return f"{off / n:,.4g} → {on / n:,.4g}（差 {moved / n:+,.3g} ± {wide / n:,.3g}）"
        return f"{off:,.5g} → {on:,.5g}（{on / off if off else 0:.3f} 倍、差 {moved:+,.3g} ± {wide:,.3g}）"

    # --- 効き
    ends = []
    for key, v in data.items():
        for i in v["off"]["track"]:
            a, b = rows(v["off"], i), rows(v[kind], i)
            t = max(a)
            if t in b and a[t][1] in FREE and a[t][6] and b[t][6]:
                ends.append((a[t][2], b[t][2], a[t][3], b[t][3]))
    piled = [(a, b) for a, b, *_ in ends if a > PILED]
    lower, middle = sum(b < a for a, b in piled), statistics.median(b for _, b in piled) if piled else 9.9
    was = {"a": [], "b": []}  # 途中から入: オンにした時（300 ターン目）からの増え
    for v in data.values():
        for i in v["off"]["track"]:
            a, b = rows(v["off"], i), rows(v[kind], i)
            t = max(a)
            if kind == "late" and t in b and 300 in a and 300 in b and a[t][1] in FREE and a[t][6] and b[t][6] and a[t][2] > PILED:
                was["a"].append(a[t][2] - a[300][2])
                was["b"].append(b[t][2] - b[300][2])
    grew = [statistics.median(x) if x else 9.9 for x in was.values()]
    stopped = middle <= THIN if kind == "pay" else grew[1] <= STOPS * max(0, grew[0])
    more = "" if kind == "pay" else f"。300 ターン目からの増えの真ん中 切 {grew[0]:+.3f}・入 {grew[1]:+.3f}"
    say(piled and lower >= LOWER * len(piled) and stopped, f"1 自己資本がたまり続けない: 切で預金の 1 割 5 分を超えた国 {len(piled)} / {len(ends)} のうち、切より低い国 {lower}。真ん中 {statistics.median(a for a, _ in piled) if piled else 0:.2f} → {middle:.2f}{more}")
    lighter = sum(view["free.debt"](v[kind]) < view["free.debt"](v["off"]) for v in data.values())
    say(lighter >= LIGHTER * n, f"2 国の借金が軽くなる: 借金 ÷ 年の GDP の平均が切より低い組 {lighter} / {n}（{words('free.debt')}）")
    gap = [[cells(v[a].get("gap"), at, None, FREE, (last_of(v[a]),)) for v in data.values()] for a in ("off", kind) for at in (0, 1)]
    wide = [sum(gap[1]) / max(1, sum(gap[0])), sum(gap[3]) / max(1, sum(gap[2]))]
    say(wide[1] <= GAP * wide[0], f"3 利回りが止まったままにならない: 銀行の求める利回りとの開きが 1.5 ポイントを超えた区分×月（終わりの期間） {100 * wide[0]:.1f}% → {100 * wide[1]:.1f}%")
    # --- 害
    for g in sets:
        say(s[f"{g}.bought"][1] >= AMOUNT * s[f"{g}.bought"][0], f"4 {names[g]}の家計が買った量: {words(f'{g}.bought')}")
    say(not worse("free.fails", FAILS), f"5 倒産と閉鎖の始め（計画経済の国を除く）: {words('free.fails')}")
    say(not (s["free.idle"][2] / n > IDLE and s["free.idle"][2] > 2 * s["free.idle"][3]), f"5 失業率（同じ）: {words('free.idle')}")
    for g in sets:
        say(not worse(f"{g}.lack", FAILS), f"5 {names[g]}の 4 つの食べ物の足りない割合の和: {words(f'{g}.lack')}")
        say(not worse(f"{g}.dark", WORSE), f"5 {names[g]}の停電: {words(f'{g}.dark')}")
    for name, label in (("free.failed", "破綻した銀行の数"), ("free.thin", "自己資本が下限を割った銀行×月")):
        _, _, moved, wide_ = s[name]
        say(moved <= BANK * wide_ or moved <= 0, f"6 {label}（計画経済の国を除く）: {words(name)}")
    if kind == "pay":
        bad = s["free.default"][1] + s["planned.default"][1] - s["free.default"][0] - s["planned.default"][0]
        _, _, moved, wide_ = s["free.unsold"]
        say(bad <= 0 and (moved <= 2 * wide_ or moved <= 0), f"7 建国直後: 国債の不履行 {s['free.default'][0] + s['planned.default'][0]:.0f} → {s['free.default'][1] + s['planned.default'][1]:.0f}、建国から 60 ターンの国債の売れ残り {words('free.unsold')}")
    found = japan(data, kind)
    if found:
        mid = lambda k: statistics.median(r[k] for r in found)  # noqa: E731
        bust = sum(r["default"][1] for r in found) - sum(r["default"][0] for r in found)
        each = [r["bought"] for r in found]
        blur = 1.25 * statistics.stdev(each) / len(each) ** 0.5 if len(each) > 1 else 0.0  # 真ん中の値の揺れ
        fell = mid("bought") < KEPT and 1 - mid("bought") > 2 * blur
        say(not fell and mid("jump") <= JUMP and bust <= 0, f"8 借金が重くて物価の静かな国（日本の型）が崩れない: {len(found)} か国、家計の買った量の比の真ん中 {mid('bought'):.3f} ± {blur:.3f}、物価の伸びの差の真ん中 年 {100 * mid('jump'):+.2f} ポイント、不履行の増え {bust:.0f}（借金 ÷ 年の GDP の真ん中 {statistics.median(r['debt'][0] for r in found):.2f} → {statistics.median(r['debt'][1] for r in found):.2f}）")
    else:
        print("- 読めない 8 借金が重くて物価の静かな国（日本の型）が 1 つも無い")
    off_books = sum(r["mismatch"] for v in data.values() for a, r in v.items() if a == kind)
    say(not off_books, f"9 帳簿の食い違い {off_books}")
    level = statistics.median(view["free.level"](v[kind]) / max(1e-9, view["free.level"](v["off"])) for v in data.values())
    say(level <= PRICE, f"10 家計が買った物の値段の高さの、組の比の真ん中 {level:.3f}")
    for name, label in (("made", "終わりの 50 ターンの作った物の量"), ("people", "終わりの人口")):
        say(s[name][1] >= GROWTH * s[name][0], f"10 {label}: {words(name)}")
    say(s["crash"][1] <= s["crash"][0] + ROOM, f"10 崩れ: {words('crash')}")
    print("見るだけ:")
    for g in sets:
        for name, label in (("capital", "自己資本 ÷ 預金（終わりの期間の平均）"), ("debt", "借金 ÷ 年の GDP（同じ）"), ("burden", "利払い ÷ 収入（同じ）"), ("written", "損益に入った貸し倒れ ÷ 預金（年、同じ）"), ("top", "利回りが上限の国×月"), ("made", "作った量"), ("level", "値段の高さ"), ("idle", "失業率"), ("fails", "倒産と閉鎖の始め"), ("underfed", "食べられた割合 0.95 未満の島×月"), ("failed", "破綻した銀行"), ("thin", "下限を割った銀行×月")):  # fmt: skip
            look(f"{names[g]}の{label}: {words(f'{g}.{name}')}")
    for g in sets:
        look(f"{names[g]}の銀行の数（1 か国あたり、終わりの期間の平均）: {words(f'{g}.banks')}")
    look(f"死んだ人: {words('deaths')}")
    for name, label in (("bank_merged", "救済合併した銀行"), ("bank_opened", "新しく建った銀行"), ("bank_failed_capital", "自己資本が尽きて破綻した銀行")):
        was, now = (sum(v[arm]["log_kinds"].get(name, 0) for v in data.values()) for arm in ("off", kind))
        look(f"{label}（全部の国、走りの初めから終わりまで）: {was} → {now}")
    print("組ごと（計画経済でない国の、借金 ÷ 年の GDP・自己資本 ÷ 預金・家計の買った量の比・値段の高さの比）:")
    for key, v in data.items():
        a, b = v["off"], v[kind]
        pair = lambda name: f"{view[name](a):.2f} → {view[name](b):.2f}"  # noqa: E731, B023
        look(f"{key} | {pair('free.debt')} | {pair('free.capital')} | {view['free.bought'](b) / max(1, view['free.bought'](a)):.3f} | {view['free.level'](b) / max(1e-9, view['free.level'](a)):.3f}")


def last_of(run):
    """その走りの、終わりの期間の名前。"""
    return next(p for p in ("t301_end", "t181_300", "t121_180", "t61_120", "t1_60") if any(k.endswith("|" + p) for k in run["cells"]))


def per_country(run, groups, since):
    """終わりの期間の、1 か国あたりの銀行の数（ネオン #10582 の 6。配当が増えると、新しい銀行の入り方が変わりうる）。"""
    period = next((p for p in reversed(since) if any(k.endswith("|" + p) for k in run["cells"])), since[-1])
    return cells(run["banks"], 0, None, groups, (period,)) / max(1, cells(run["cells"], None, None, groups, (period,)))


def last(table, at, groups, since):
    """終わりの期間の、国×月の平均。"""
    period = next((p for p in reversed(since) if any(k.endswith("|" + p) for k in table)), since[-1])
    return cells(table, at, None, groups, (period,)) / max(1, cells(table, 0, None, groups, (period,)))


if __name__ == "__main__":
    main(*sys.argv[1:])
