"""tally.py <結果の zip を解いた by-run> <on1|on2> [shop]: 設備の世代（FM-90、W-534）の切と入（on1 か on2）を、線 4 本と参考の
数で読む。shop を付けると、線 1 の実質の所得を、計画経済の国だけ家計が店で払う値段で数えた列で読む。python -I tally.py <所> on2 shop"""
import collections, json, math, os, re, statistics as st, sys

D, ARM, SHOP = sys.argv[1], sys.argv[2], "shop" in sys.argv[3:]
runs = collections.defaultdict(dict)
for n in sorted(os.listdir(D)):
    m = re.match(r"[a-z0-9]+-(off|on1|on2)-full-([a-z]+)-s(\d+)$", n)
    if m and m[1] in ("off", ARM) and os.path.exists(os.path.join(D, n, n + ".gen.json")):
        load = lambda ext: json.load(open(os.path.join(D, n, n + ext)))  # noqa: E731
        runs[m[2], int(m[3])]["off" if m[1] == "off" else "on"] = (load(".json"), load(".dig.json"), load(".gen.json"))
P = sorted(k for k, v in runs.items() if len(v) == 2)
print("組", len(P), "そろわない", sorted(k for k, v in runs.items() if len(v) != 2))
print("コード", {r[0]["code_fingerprint"][:10] for k in P for r in runs[k].values()})
se = lambda x: st.stdev(x) / len(x) ** 0.5 if len(x) > 1 else 0.0  # noqa: E731
pct = lambda x: f"{100 * x:+.2f}%"  # noqa: E731

# --- 線 1: 買いたい分が市場で買えた同じ種・島・ターンの、一人当たりの実質の所得の比（最後の 300 ターン） ---
T, I, PLAN, OK, REAL, UN, VIN, LEV = range(8)
REAL = 8 if SHOP else REAL
print("腕", ARM, "／ 実質の所得は", "店の値段（計画経済の国）" if SHOP else "前からの数え方")
def real_ratio(lo_back, hi_back, sel=None, scene=None):
    every, by = [], []
    for k in P:
        if scene and k[0] not in scene:
            continue
        a, b = ({(r[I], r[T]): r for r in runs[k][arm][2]["rows"]} for arm in ("off", "on"))
        last = max(t for _, t in a)
        rs = [b[x][REAL] / a[x][REAL] - 1 for x in a if x in b and last - lo_back < x[1] <= last - hi_back and (sel is None or a[x][PLAN] == sel)
              and a[x][OK] and b[x][OK] and a[x][REAL] and b[x][REAL]]
        if rs:
            every += rs; by.append(st.median(rs))
    return (st.median(every), by, len(every)) if every else (float("nan"), [], 0)
one, by, n = real_ratio(300, 0)
print(f"\n線 1 一人当たりの実質の所得（最後の 300 ターン、中央値）: {pct(one)}（組ごとの中央値の平均 {pct(st.mean(by))} ± {100 * se(by):.2f}、上がった組 {sum(x > 0 for x in by)}/{len(by)}、島×ターン {n}）")
for label, sel in (("計画経済", 1), ("ほか", 0)):
    v, b, m = real_ratio(300, 0, sel)
    if b: print(f"   {label}: {pct(v)}（組ごと {pct(st.mean(b))} ± {100 * se(b):.2f}、{m}）")
for lo, hi in ((300, 200), (200, 100), (100, 0)):
    v, b, m = real_ratio(lo, hi)
    if b: print(f"   終わりから {lo}〜{hi} ターン: {pct(v)}（組ごと {pct(st.mean(b))} ± {100 * se(b):.2f}）")
ok = {arm: [r[OK] for k in P for r in runs[k][arm][2]["rows"]] for arm in ("off", "on")}
print("   買えた月の割合（切・入）", [round(st.mean(ok[a]), 3) for a in ("off", "on")])

# --- 線 2・3・4 ---
col = {arm: [sum(runs[k][arm][0]["collapse"]["counts"].values()) for k in P] for arm in ("off", "on")}
d2 = sum(col["on"]) - sum(col["off"]); dd = [b - a for a, b in zip(col["off"], col["on"])]
def unemp(k, arm, sel=None):
    rows = runs[k][arm][2]["rows"]; last = max(r[T] for r in rows)
    v = [r[UN] for r in rows if r[T] > last - 100 and (sel is None or r[PLAN] == sel)]
    return st.mean(v) if v else None
du = [100 * (unemp(k, "on") - unemp(k, "off")) for k in P]
tot = {arm: st.mean(r[UN] for k in P for r in runs[k][arm][2]["rows"] if r[T] > max(x[T] for x in runs[k][arm][2]["rows"][-1:]) - 100) for arm in ("off", "on")}
ratio = lambda key: sum(runs[k]["on"][1][key] for k in P) / sum(runs[k]["off"][1][key] for k in P)  # noqa: E731
each = lambda key: [runs[k]["on"][1][key] / runs[k]["off"][1][key] for k in P]  # noqa: E731
d3 = 100 * (tot["on"] - tot["off"])
lines = [("1 一人当たりの実質の所得 +3% 以上", pct(one), one >= 0.03), ("2 崩れの合計 +30 の内", f"{sum(col['off'])} → {sum(col['on'])}（{d2:+d} ± {st.stdev(dd) * len(dd) ** .5 if len(dd) > 1 else 0:.0f}）", d2 <= 30),
         ("3 失業率（最後の 100 ターン）+2 ポイントの内", f"{100 * tot['off']:.2f} → {100 * tot['on']:.2f}%（{d3:+.2f}、組ごと {st.mean(du):+.2f} ± {se(du):.2f}）", d3 <= 2),
         ("4 実質 GDP 98% 以上", f"{ratio('real_gdp'):.4f}（組ごと {st.mean(each('real_gdp')):.4f} ± {se(each('real_gdp')):.4f}）", ratio("real_gdp") >= 0.98), ("4 人口 98% 以上", f"{ratio('population'):.4f}", ratio("population") >= 0.98)]
print("\n線"); [print("  ", "内" if good else "**外**", t, v) for t, v, good in lines]

# --- 参考: 版どうしの比べと同じ数 ---
def val(r):
    x, d, _ = r; lk, pw, jb = d["log_kinds"], d["power"], d["jobless"]
    short = lambda plan: sum(p.get("cap_short", 0) for k, p in pw.items() if k.endswith("|all") and k.startswith("planned|") == plan)  # noqa: E731
    return {"飢え": d["starved"], "倒産と閉鎖": lk.get("facility_bankrupt", 0) + lk.get("facility_closed", 0), "停電（ほか）": short(False), "停電（計画経済）": short(True),
            "失業 20% 超": sum(v[1] for v in jb.values()), "銀行の破綻": sum(v for k, v in lk.items() if k.startswith("bank_failed")), "会社の誕生": lk.get("private_entry", 0)}
print("\n| 参考 | 切 | 入 | 比 | 差 ± 揺れ |")
A, B = {k: val(runs[k]["off"]) for k in P}, {k: val(runs[k]["on"]) for k in P}
for n in A[P[0]]:
    a, b = [A[k][n] for k in P], [B[k][n] for k in P]; d = [y - x for x, y in zip(a, b)]
    print(f"| {n} | {sum(a):,} | {sum(b):,} | {sum(b) / sum(a) if sum(a) else float('nan'):.3f} | {sum(d):+,} ± {st.stdev(d) * len(d) ** .5 if len(d) > 1 else 0:,.0f} |")
print("物価の比の中央値", round(st.median(each("cpi_mean")), 4))
for cat in ("food", "hh_other", "inputs", "build"):
    want = lambda arm, g: sum(v for k in P for x, v in runs[k][arm][1]["unmet_want_real"].items() if x.startswith(f"{cat}|{g}|"))  # noqa: E731
    got = lambda arm, g: sum(v for k in P for x, v in runs[k][arm][1]["unmet_got_real"].items() if x.startswith(f"{cat}|{g}|"))  # noqa: E731
    print("買えなかった割合", cat, {g: [round(1 - got(a, g) / want(a, g), 4) if want(a, g) else None for a in ("off", "on")] for g in ("planned", "other")})

# --- 参考: 年式・作り直し ---
on = {k: runs[k]["on"][2] for k in P}
print("\nターンごとの 水準・平均の年式・年式 ÷ 水準（計画経済・ほか）")
for t in (60, 120, 180, 240, 300, 360, 420, 480, 500):
    row = []
    for sel in (1, 0):
        v = [(r[LEV], r[VIN]) for g in on.values() for r in g["rows"] if r[T] == t and r[PLAN] == sel and r[VIN] is not None]
        row.append((v[0][0], round(st.mean(x[1] for x in v), 2), round(st.mean(x[1] for x in v) / v[0][0], 2) if v[0][0] else None) if v else None)
    print("  ", t, row)
W = collections.defaultdict(lambda: [0, 0, 0, 0]); K = collections.defaultdict(lambda: [0, 0, 0, 0]); G = collections.Counter()
for g in on.values():
    for k, v in g["works"].items():
        grp, owner, kind, block = k.split("|")
        for i in range(4): W[grp, owner][i] += v[i]; K[owner, kind][i] += v[i]
    for k, v in g["gdp"].items(): G[k.split("|")[0]] += v[0]
print("作り直し（組・持ち主）[着工, 完成, 取りやめ]、工事の額 ÷ 名目 GDP（通貨の違う島の和なので目安）")
for k, v in sorted(W.items()): print("  ", k, v[:3], f"{100 * v[3] / G[k[0]]:.2f}%" if G[k[0]] else None)
print("種類ごと（多い順 14）", {f"{o}:{k}": v[:3] for (o, k), v in sorted(K.items(), key=lambda x: -x[1][0])[:14]})
E = collections.defaultdict(lambda: [0, 0, 0]); F = collections.defaultdict(lambda: [0, 0, 0])
for k in P:
    for src, dst in ((runs[k]["on"][2], E), (runs[k]["off"][2], F)):
        for key, v in src["expo"].items():
            grp, owner, lag, _ = key.split("|")
            for i in range(3): dst[grp, owner, lag][i] += v[i]
print("設備を持つ施設: 遅れの組ごとの [施設×月, 稼働率, 1 年に無くなる割合]（入。最後の行は切の全部）")
for (grp, owner) in sorted({k[:2] for k in E}):
    print("  ", grp, owner, {lag: (v[0], round(v[1] / v[0] / 1000, 3), f"{100 * 12 * v[2] / v[0]:.1f}%") for lag in ("0", "1", "2", "3", "new") if (v := E.get((grp, owner, lag))) and v[0]}, "切", {k[2]: (v[0], round(v[1] / v[0] / 1000, 3), f"{100 * 12 * v[2] / v[0]:.1f}%") for k, v in F.items() if k[:2] == (grp, owner)})
