"""calm-restock の集計（台帳 W-479 の続き、w331/calm/plan.md の読み方をそのまま当てる）: read_calm.py <結果のフォルダ> [種の足し]
組（場面と種）ごとの比か差を出し、16 組の平均 ± 標準誤差で読む。計画経済でない島は free が 1 の区切りの分。"""
import glob, json, math, os, re, sys
D = sys.argv[1]
RUN = re.compile(r"cr-(off|on|calmu|calmx|calm|midcalmu|midcalmx|midcalm|mid)-([a-z]+-s\d+)\.ia\.json$")
runs = {}
for p in glob.glob(os.path.join(D, "**", "*.ia.json"), recursive=True):
    m = RUN.search(os.path.basename(p))
    if m: runs.setdefault(m[2], {})[m[1]] = p
pairs = sorted(w for w, a in runs.items() if "off" in a and "on" in a)
def load(p):
    d = json.load(open(p, encoding="utf-8")); c = d["columns"]; d["ix"] = {k: i for i, k in enumerate(c)}; return d
def lands(d, name, blocks, free=True):
    """計画経済でない（free=False なら計画経済の）島の、区切り blocks の和"""
    k, t, fr = d["ix"][name], d["ix"]["turns"], d["ix"]["free"]; out = 0.0
    for rows in d["lands"].values():
        for b in blocks:
            if b < len(rows) and rows[b][t] and (rows[b][fr] * 2 >= rows[b][t]) == free: out += rows[b][k]
    return out
def stop(d, blocks):
    rows = [d["plants"][b] for b in blocks if b < len(d["plants"])]; seats = sum(r[0] for r in rows); return 100 * sum(r[1] for r in rows) / seats if seats else 0.0
def dry(d, blocks, k=0):
    rows = [d["dry"][b] for b in blocks if b < len(d["dry"])]; use = sum(r[k + 1] for r in rows); return sum(r[k] for r in rows) / use if use else None
def ms(v):
    v = [x for x in v if x is not None]; n = len(v); m = sum(v) / n if n else 0.0; return m, (sum((x - m) ** 2 for x in v) / (n - 1) / n) ** 0.5 if n > 1 else float("nan")
data = {w: {a: load(p) for a, p in runs[w].items()} for w in pairs}
last = max(len(d["plants"]) for w in data.values() for d in w.values()); E, L, M = range(0, 2), range(2, last), range(10, last)
print("組", len(pairs), "区切り", last); FORMS = ("calm", "calmu", "calmx"); fails = {k: [] for k in FORMS}
def judge(form, name, ok, note): print("   ", "合" if ok else "外", name, note); fails[form].append(name) if not ok else None
RATE = lambda d, name, blocks, free=True: lands(d, name, blocks, free) / max(1, lands(d, "turns", blocks, free))
def per(name, a, b, blocks, free=True, rel=True):
    out = []
    for w in pairs:
        x, y = (lands(data[w][k], name, blocks, free) if rel else RATE(data[w][k], name, blocks, free) for k in (a, b))
        if rel and x <= 0: continue
        out.append(100 * (y / x - 1) if rel else y - x)
    return ms(out) if out else (0.0, 0.0)
for form in FORMS:
    if not pairs or not all(form in data[w] for w in pairs): print(form, "無い"); continue
    print(f"== {form}")
    h, hs = per("bought", "on", form, E); o, os_ = per("bought", "off", form, E); n0, ns = per("bought", "off", "on", E)
    judge(form, "1 建国から 1〜20 か月の家計の買った量", h > 0 and o > -0.2, f"half より {h:+.2f} ± {hs:.2f}%、切より {o:+.2f} ± {os_:.2f}%（half は切より {n0:+.2f} ± {ns:.2f}%）")
    if last <= 2: print("   ", "（初めの 20 か月だけの回。2・3 は読まない）"); print("    参考（1〜20 か月）: 付加価値の量 half %+.2f ± %.2f・形 %+.2f ± %.2f%%、建っている施設 half %+.2f・形 %+.2f%%、原料切れの止まり 切 %.2f・half %.2f・形 %.2f%%、物価 half %+.2f・形 %+.2f%%、11〜20 か月の買った量 half %+.2f ± %.2f・形 %+.2f ± %.2f%%" % (*per("made", "off", "on", E), *per("made", "off", form, E), per("plants", "off", "on", E)[0], per("plants", "off", form, E)[0], *(ms([stop(data[w][k], E) for w in pairs])[0] for k in ("off", "on", form)), per("cpi", "off", "on", E)[0], per("cpi", "off", form, E)[0], *per("bought", "off", "on", range(1, 2)), *per("bought", "off", form, range(1, 2)))); print("   外れた線:", fails[form] or "無し"); continue
    if not all("mid" + form in data[w] for w in pairs): print("    途中からの腕が無い"); continue
    for label, a, b, c, blocks in (("建国から 21〜", "off", "on", form, L), ("途中から 101〜", "off", "mid", "mid" + form, M)):
        x, y, z = (ms([stop(data[w][k], blocks) for w in pairs])[0] for k in (a, b, c)); keep = (x - z) / (x - y) if x != y else 0
        judge(form, f"2 原料切れの止まり（{label}）", keep >= 0.8, f"切 {x:.2f} → half {y:.2f}・形 {z:.2f}%（減りの {100 * keep:.0f}%）")
        for name, jp in (("made", "付加価値の量"), ("bought", "家計の買った量")):
            d, s = per(name, b, c, blocks); judge(form, f"2 {jp}（{label}）", d > -2 * s, f"half より {d:+.2f} ± {s:.2f}%（half は切より {per(name, a, b, blocks)[0]:+.2f}%）")
        A, B = (sum(lands(data[w][k], n, blocks) for w in pairs for n in ("bankrupt", "closed")) for k in (b, c))
        judge(form, f"3 倒産と閉鎖（{label}）", B <= 1.05 * A or B - A <= 2 * math.sqrt(A + B), f"{A:,.0f} → {B:,.0f}（{B / max(1, A):.3f} 倍）")
        for name, jp in (("dark", "停電（%）"), ("underfed", "食べ物の足りない島×月"), ("jobless", "失業率（%）"), ("dead", "亡くなる人")):
            d, s = per(name, b, c, blocks, rel=False); judge(form, f"3 {jp}（{label}）", d <= 2 * s, f"half より {d:+.3f} ± {s:.3f}")
        d, s = per("bought", b, c, blocks, free=False); judge(form, f"3 計画経済の島の買った量（{label}）", d > -2 * s, f"half より {d:+.2f} ± {s:.2f}%")
        u, v, r = (ms([dry(data[w][k], blocks) for w in pairs])[0] for k in (a, b, c)); judge(form, f"足し 長い品薄の原料の手元（{label}）", r >= 0.9 * v or v == 0, f"切 {u:.2f}・half {v:.2f}・形 {r:.2f} か月分（ほかの原料 half {ms([dry(data[w][b], blocks, 2) for w in pairs])[0]:.2f}・形 {ms([dry(data[w][c], blocks, 2) for w in pairs])[0]:.2f}）")
    for label, a, b, c, blocks in (("建国から", "off", "on", form, range(0, last)), ("途中から", "off", "mid", "mid" + form, M)):
        q = [per("cpi", a, k, blocks) for k in (b, c)]; w1 = [sum(lands(data[w][k], "wood", blocks) for w in pairs) / max(1, sum(lands(data[w][k], "sold", blocks) for w in pairs)) * 100 for k in (a, b, c)]
        pl = [per("plants", a, k, blocks) for k in (b, c)]; pd = [[data[w][c]["piled"][i] for i in blocks if i < len(data[w][c]["piled"])] for w in pairs]; got = sum(r[1] for x in pd for r in x) / max(1, sum(r[0] for x in pd for r in x))
        print(f"    参考（{label}）: 物価 half {q[0][0]:+.2f}・形 {q[1][0]:+.2f}%、安い木材の島×月 切 {w1[0]:.2f}・half {w1[1]:.2f}・形 {w1[2]:.2f}%、建っている施設 half {pl[0][0]:+.2f}・形 {pl[1][0]:+.2f}%、積み増しの注文の買えた割合 {100 * got:.0f}%")
    print("   外れた線:", fails[form] or "無し")
