"""小さい世界の組ごとの差（切 → 入）と、平均 ± 誤差（組の間のばらつき ÷ √組）。
python3 -I smallread.py <結果の置き場> <名前の頭（w494s- など）> <名前の真ん中（-small-s など）> <種,…>"""
import json, math, os, statistics as st, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tally as T
base, head, mid = sys.argv[1:4]
seeds = []
for x in sys.argv[4].split(","):
    lo, _, hi = x.partition("-")
    seeds += range(int(lo), int(hi or lo) + 1)
rows = []
for s in seeds:
    a, b = (T.view(base, f"{head}{x}{mid}{s}") for x in ("off", "on"))
    if a is None or b is None:
        print("無い組", s); continue
    def q(v):
        w = v["w"]; job = lambda i: T.total(w["jobless"], "other", take=lambda x: x[i])
        return {"失業 20% 超の島×月": job(1), "失業の平均 %": 100 * job(2) / max(1, job(0)),
                "足りない割合の和": T.total(w["goods_depth"], "other", late=False), "停電の和": T.total(v["s"]["dark"], "other", take=lambda x: x[1]),
                "倒産と閉鎖": sum(T.total(w["events"], e) for e in ("facility_bankrupt", "facility_closed")), "ln 実質 GDP": math.log(w["real_gdp"]),
                "ln 人口": math.log(w["population"]), "参入": len(v["s"]["entries"]), "見送るはずの参入": T.covered(v), "崩れ": sum(v["gate"]["collapse"]["counts"].values())}
    rows.append((s, q(a), q(b)))
print("組", len(rows), "計算が同じ組", [s for s, a, b in rows if a == b])
for k in rows[0][1]:
    d = [b[k] - a[k] for _, a, b in rows]; A = st.mean(a[k] for _, a, _ in rows); B = st.mean(b[k] for *_, b in rows)
    m, e = st.mean(d), (st.stdev(d) / math.sqrt(len(d)) if len(d) > 1 else float("nan"))
    print(f"{k}: {A:.3f} → {B:.3f}（差 {m:+.3f} ± {e:.3f}、{m / e if e else 0:+.1f} 倍、増えた組 {sum(x > 0 for x in d)}・減った組 {sum(x < 0 for x in d)}）", [round(x, 2) for x in d] if len(d) <= 20 else "")
