"""forms.py <結果の zip を解いた by-run> [最後の何ターン=300]: 設備の世代の 2 つの形（on1: 公定価格の原価は設備の新しさを見ない、
on2: 見る）を、README の「読み方」の 2・3 のとおりに読む。計画経済の国だけ。python -I forms.py <所>"""
import collections, json, os, re, statistics as st, sys

D = sys.argv[1]; BACK = int(sys.argv[2]) if len(sys.argv) > 2 else 300
ARMS = ("off", "on1", "on2"); runs = collections.defaultdict(dict)
for n in sorted(os.listdir(D)):
    m = re.match(r"[a-z0-9]+-(off|on1|on2)-full-([a-z]+)-s(\d+)$", n)
    if m and os.path.exists(os.path.join(D, n, n + ".gen.json")):
        runs[m[2], int(m[3])][m[1]] = json.load(open(os.path.join(D, n, n + ".gen.json")))
P = [k for k, v in sorted(runs.items()) if len(v) == 3]; print("組", len(P), "そろわない", [k for k, v in runs.items() if len(v) != 3])
T, I, PLAN, OK, REAL, UN, VIN, LEV, SHOP, INCOME, CPI = range(11); pct = lambda x: f"{100 * x:+.2f}%"  # noqa: E731
se = lambda x: st.stdev(x) / len(x) ** 0.5 if len(x) > 1 else 0.0  # noqa: E731
POWER = "所得÷物価"
def of(r, col): return (r[INCOME] / r[CPI] if r[INCOME] and r[CPI] else None) if col == POWER else r[col]
def rel(k, arm, sel, col):
    """同じ島・同じターンの比。籠の列は、線 1 と同じく、買いたい分が市場で買えた月だけ。所得・物価は全部の月"""
    a, b = ({(r[I], r[T]): r for r in runs[k][x]["rows"]} for x in ("off", arm)); last = max(t for _, t in a); need = col in (REAL, SHOP)
    return [of(b[x], col) / of(a[x], col) - 1 for x in a if x in b and x[1] > last - BACK and a[x][PLAN] == sel == b[x][PLAN] and (not need or (a[x][OK] and b[x][OK])) and of(a[x], col) and of(b[x], col)]
print(f"\n== 一人当たりの実質の所得、切との比（最後の {BACK} ターン、島×ターンの中央値。組ごとの中央値の平均 ± 揺れ）")
M = {}
for col, name in ((SHOP, "所得÷籠（店の値段）"), (REAL, "所得÷籠（前からの数え方）"), (POWER, "所得÷物価指数"), (INCOME, "名目の所得"), (CPI, "物価指数")):
    for sel, who in ((1, "計画経済"), (0, "ほか"), (None, "全部")):
        row = []
        for arm in ("on1", "on2"):
            by = {k: [x for s in ((0, 1) if sel is None else (sel,)) for x in rel(k, arm, s, col)] for k in P}; every = [x for v in by.values() for x in v]
            med = {k: st.median(v) for k, v in by.items() if v}; M[col, sel, arm] = (st.median(every), med)
            row.append(f"{arm} {pct(st.median(every))}（{pct(st.mean(med.values()))} ± {100 * se(list(med.values())):.2f}）")
        print(f"  {name} {who}: ", "  ".join(row))
one, two = M[POWER, 1, "on1"], M[POWER, 1, "on2"]; up = sum(two[1][k] > one[1][k] for k in two[1])
# --- お金の流れ（計画経済の国ごとの、最後の 200 ターンの和） ---
def flows(k, arm):
    g = runs[k][arm]; names = g["flow_names"]; last = max(int(x.split("|")[1]) for x in g["flow"]); out = {}
    for key, v in g["flow"].items():
        i, block = key.split("|")
        if int(block) > last - min(200, BACK): out[i] = [x + y for x, y in zip(out.get(i, [0] * len(v)), v)]
    return {i: dict(zip(names, v)) for i, v in out.items()}
BOOK = ("purchases", "electricity", "freight", "wages", "interest")
def read(d):
    n, pop = d["months"], d["population"]; both = lambda x: d[f"state_kit.{x}"] + d[f"state_plain.{x}"] + d[f"private.{x}"]  # noqa: E731
    sales = both("sales"); profit = sales - sum(both(x) for x in BOOK)
    return {"_施設の儲け÷売上": profit / sales, "_施設の儲け÷GDP": profit / d["gdp"], "_工事の資材と賃金÷GDP": (d["build_materials"] + d["build_wages"]) / d["gdp"], "施設の世代の係数": d["factor"] / n, "平均賃金": d["average_wage"] / n,
            "公定価格 6 品": d["price6"] / n, "公定価格 全部": d["price_all"] / n, "物価指数": d["cpi"] / n, "所得/人": d["income"] / pop, "家計の買った量/人": d["bought_real"] / pop, "うち食べ物": d["bought_food_real"] / pop,
            "うち食べ物のほか": (d["bought_real"] - d["bought_food_real"]) / pop, "作った量/人": d["made_real"] / pop, "工事の資材（÷公定価格）/人": d["build_materials"] / (d["price_all"] / n) / pop, "国庫/人": d["treasury"] / pop, "名目 GDP/人": d["gdp"] / pop, "人口": pop / n}
F = {a: {} for a in ARMS}
for k in P:
    got = {a: flows(k, a) for a in ARMS}
    for i, d in got["off"].items():
        if d["planned"] == d["months"] and all(i in got[a] and got[a][i]["planned"] == got[a][i]["months"] for a in ARMS):
            for a in ARMS: F[a][k, i] = read(got[a][i])
keys = list(F["off"]); print(f"\n== 計画経済の国のお金の流れ（最後の {min(200, BACK)} ターン、{len(keys)} か国の中央値。_ は差（ポイント）、ほかは切との比）"); D2 = {}
for name in F["off"][keys[0]]:
    row = []
    for a in ("on1", "on2"):
        v = [F[a][x][name] - F["off"][x][name] if name[0] == "_" else F[a][x][name] / F["off"][x][name] - 1 for x in keys if name[0] == "_" or F["off"][x][name]]
        D2[a, name] = st.median(v); q = st.quantiles(v, n=4) if len(v) > 1 else (0, 0, 0)
        row.append(f"{a} {100 * st.median(v):+.2f}（四分位 {100 * q[0]:+.1f}〜{100 * q[2]:+.1f}、上がった国 {sum(x > 0 for x in v)}）")
    base = st.median(F["off"][x][name] for x in keys); print(f"  {name:<18} 切 {100 * base if name[0] == '_' else base:.4g}  ", "  ".join(row))
b1, b2 = D2["on1", "家計の買った量/人"], D2["on2", "家計の買った量/人"]; i = two[0] - one[0] >= 0.02 and up >= 0.75 * len(two[1]) and b2 > b1
print(f"\n読み方 2 のア: 所得÷物価指数 on2 − on1 = {100 * (two[0] - one[0]):+.2f} ポイント（+2 以上）、on2 が上の組 {up}/{len(two[1])}（4 分の 3 以上）、家計の買った量 on1 {100 * b1:+.2f}% → on2 {100 * b2:+.2f}%（on2 が上） → {'内' if i else '外'}")
t = st.median(F["on2"][x]["国庫/人"] / F["on1"][x]["国庫/人"] for x in keys if F["on1"][x]["国庫/人"]); print(f"読み方 2 のウ: 国庫 on2 ÷ on1 の中央値 {t:.3f}（0.9 以上） → {'内' if t >= 0.9 else '外'}")
p1, p2 = D2["on1", "_施設の儲け÷売上"], D2["on2", "_施設の儲け÷売上"]; rise = sum(F["on1"][x]["_施設の儲け÷売上"] > F["off"][x]["_施設の儲け÷売上"] for x in keys) / len(keys); fall = -D2["on1", "公定価格 6 品"]; gain = D2["on1", "施設の世代の係数"]
print(f"読み方 3 のカ: on1 の施設の儲け÷売上 {100 * p1:+.2f} ポイント（+1 以上）、上がった国 {100 * rise:.0f}%（60% 以上）、公定価格の下がり {100 * fall:+.2f}% が係数の伸び {100 * gain:+.2f}% の 4 分の 1 未満 → {'内' if p1 >= 0.01 and rise >= 0.6 and fall < gain / 4 else '外'}")
print(f"読み方 3 のキ: on2 の施設の儲け÷売上 {100 * p2:+.2f} ポイントが on1 の半分以下 → {'内' if p2 <= p1 / 2 else '外'}")
