"""fm84-grid-hookup2-1220 の集計（FM-84 の 2 版。線は 1 版 fm84-grid-hookup-1220 と同じ）: 民営の施設が「送電網につながっていない」（no_grid）施設×ターン・崩れ・実質 GDP と
人口・物価指数を切／入で並べ、合格線（tally.json）を判定する。no_grid のまま撤退した数、国営の no_grid、引き込みの
送電線を持った工事、参入しなかったわけが no_grid の島×ターン、居抜きの売りに出たつながっていない施設、民営の参入の
工事の数、財ごとの産出は参考に並べる。2 版では、民営の no_grid の施設×ターンを、島に発電所が 1 つもない
ターン（島じゅうの停電。この直しの外）と、発電所のあるターンの店・ほかの施設（一度も動かず・動いたことがある）に
分けた数と、店が入らなかったわけが no_grid_town の島×ターンも参考に並べる（判定には使わない）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^gh-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
PERIODS = ("t1_60", "t61_120", "t121_end")
DICTS = (
    "no_grid_turns",
    "no_grid_exits",
    "exits",
    "hookup_tiles",
    "goods",
    "real_output",
    "no_grid_split",
    "split_kinds",
)
SUMS = (
    "turns",
    "starved",
    "real_gdp",
    "population",
    "hookup_sites",
    "hookup_built",
    "block_no_grid",
    "block_no_grid_town",
    "sale_unplugged",
    "private_entries",
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def no_grid(f, who):
    """持ち主 who の no_grid の施設×ターン（全期間）。"""
    return sum((f.get("no_grid_turns") or {}).get(f"{who}|{p}", 0) for p in PERIODS)


def never_ran(f, who):
    """no_grid になった施設のうち、一度も動かなかった数 / 全部。"""
    recs = [r for r in (f.get("no_grid_facilities") or {}).values() if r[0] == who]
    return sum(1 for r in recs if not r[4]), len(recs)


def split_kinds(f):
    """民営の no_grid の施設×ターンのうち、島に発電所があったターンの分を、店（shop）とほかの施設、
    一度も動かなかった施設と動いたことのある施設に分けた数（記録の 6 番目は発電所が 1 つもなかったターン数）。"""
    out = {}
    for r in (f.get("no_grid_facilities") or {}).values():
        if r[0] != "private":
            continue
        lit = r[3] - (r[5] if len(r) > 5 else 0)
        kind = "shop" if r[1] == "shop" else "other"
        ran = "once" if r[4] else "never"
        key = f"{kind}|{ran}"
        out[key] = out.get(key, 0) + lit
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".grid.json"):
                out["grid"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    tot = {
        arm: {k: 0 for k in SUMS} | {k: {} for k in DICTS} | {"collapse": 0, "never": [0, 0]}
        for arm in ("off", "on")
    }
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 崩れ | 民営の no_grid の施設×ターン | 国営の no_grid の施設×ターン "
        "| 民営の no_grid の施設（一度も動かず / 全部） | no_grid のまま撤退（民営） | 引き込みの工事（建ち終えた） "
        "| 実質 GDP（最後の 50 ターン平均） | 人口（最後） | 物価指数（最後） |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("gh-off-", "gh-on-", 1)
        if "grid" not in data[name] or "grid" not in data.get(on, {}):
            continue
        pairs += 1
        fo, fn = data[name]["grid"], data[on]["grid"]
        for arm, d, f in (("off", data[name], fo), ("on", data[on], fn)):
            t = tot[arm]
            t["collapse"] += collapse(d)
            for k in SUMS:
                t[k] += f.get(k, 0)
            for k in DICTS:
                if k == "split_kinds":
                    continue
                for key, v in (f.get(k) or {}).items():
                    t[k][key] = t[k].get(key, 0) + v
            f["split_kinds"] = split_kinds(f)
            for key, v in f["split_kinds"].items():
                t["split_kinds"][key] = t["split_kinds"].get(key, 0) + v
            nr, nn = never_ran(f, "private")
            t["never"][0] += nr
            t["never"][1] += nn
        if fo.get("cpi_mean"):
            cpi_ratios.append(fn.get("cpi_mean", 0) / fo["cpi_mean"])

        def nev(f):
            a_, b_ = never_ran(f, "private")
            return f"{a_}/{b_}"

        lines.append(
            f"| {m['scenario']}-s{m['seed']} | {collapse(data[name])} → {collapse(data[on])} | "
            f"{no_grid(fo, 'private'):,} → {no_grid(fn, 'private'):,} | "
            f"{no_grid(fo, 'state'):,} → {no_grid(fn, 'state'):,} | {nev(fo)} → {nev(fn)} | "
            f"{(fo.get('no_grid_exits') or {}).get('private', 0)} → "
            f"{(fn.get('no_grid_exits') or {}).get('private', 0)} | "
            f"{fn.get('hookup_sites', 0)}（{fn.get('hookup_built', 0)}） | "
            f"{fo['real_gdp']:,.0f} → {fn['real_gdp']:,.0f} | "
            f"{fo['population']:,} → {fn['population']:,} | "
            f"{fo.get('cpi_mean', 0):.1f} → {fn.get('cpi_mean', 0):.1f} |"
        )
    o, n = tot["off"], tot["on"]

    def ratio(k):
        return n[k] / o[k] if o[k] else 0.0

    def ng(t, who):
        return sum(t["no_grid_turns"].get(f"{who}|{p}", 0) for p in PERIODS)

    def sk(t, kind):
        return sum(v for key, v in t["split_kinds"].items() if key.startswith(f"{kind}|"))

    cpi_mid = statistics.median(cpi_ratios) if cpi_ratios else 0.0
    priv_o, priv_n = ng(o, "private"), ng(n, "private")
    lines += [
        "",
        f"合計: 崩れ 切 {o['collapse']}・入 {n['collapse']}、民営の no_grid の施設×ターン 切 {priv_o:,}・"
        f"入 {priv_n:,}、実質 GDP {ratio('real_gdp'):.3f} 倍、人口 {ratio('population'):.3f} 倍、"
        f"物価指数の入÷切の中央値 {cpi_mid:.3f}",
        "",
        "## 合格線",
        "",
    ]
    checks = [
        (
            "民営の no_grid の施設×ターン（full 16 組の合計）が入で切の 50% 以下（切が 0 なら入も 0）",
            priv_n <= priv_o * 0.5 if priv_o else priv_n == 0,
            f"切 {priv_o:,}・入 {priv_n:,}",
        ),
        (
            "崩れの数の合計（full 16 組）が入で切 +30 の内",
            n["collapse"] <= o["collapse"] + 30,
            f"切 {o['collapse']}・入 {n['collapse']}",
        ),
        (
            "最後の 50 ターンの平均の実質 GDP と最後のターンの人口（full 16 組の合計）がどちらも入で切の 98% 以上",
            ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98,
            f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍",
        ),
        (
            "最後のターンの物価指数（島の平均）の入÷切の中央値が 1.05 以下",
            bool(cpi_ratios) and cpi_mid <= 1.05,
            f"中央値 {cpi_mid:.3f}",
        ),
    ]
    complete = pairs == PAIRS
    for text, ok, value in checks:
        lines.append(f"- {'合格' if ok else '不合格'}: {text}（{value}）")
    lines += [
        "",
        f"組の数 {pairs} / {PAIRS}" + ("" if complete else "（足りない組があるので判定は参考）"),
        "",
        "## 参考（full 16 組の合計、切 → 入）",
        "",
        f"- 国営の no_grid の施設×ターン: {ng(o, 'state'):,} → {ng(n, 'state'):,}",
        f"- 民営の no_grid の施設（一度も動かず / 全部）: {o['never'][0]}/{o['never'][1]} → "
        f"{n['never'][0]}/{n['never'][1]}",
        f"- no_grid のまま撤退（民営）: {o['no_grid_exits'].get('private', 0)} → "
        f"{n['no_grid_exits'].get('private', 0)}、撤退の全部（民営）: {o['exits'].get('private', 0)} → "
        f"{n['exits'].get('private', 0)}",
        f"- 引き込みの送電線を持った民営の工事: {n['hookup_sites']}（建ち終えた {n['hookup_built']}）、"
        f"線のマスの数ごと {dict(sorted(n['hookup_tiles'].items(), key=lambda kv: int(kv[0])))}",
        f"- 参入しなかったわけが no_grid の島×ターン: {o['block_no_grid']} → {n['block_no_grid']}、"
        f"店が入らなかったわけが no_grid_town の島×ターン: {o['block_no_grid_town']} → "
        f"{n['block_no_grid_town']}",
        "- 民営の no_grid の施設×ターンの内訳（2 版で足した参考。判定には使わない）:",
        f"  - 島に発電所が 1 つもないターン（島じゅうの停電。この直しの外）: "
        f"{o['no_grid_split'].get('private|plantless', 0):,} → "
        f"{n['no_grid_split'].get('private|plantless', 0):,}",
        f"  - 島に発電所があるターン: {o['no_grid_split'].get('private|plants', 0):,} → "
        f"{n['no_grid_split'].get('private|plants', 0):,}。そのうち店 "
        f"{sk(o, 'shop'):,} → {sk(n, 'shop'):,}、ほかの施設で一度も動かなかった物 "
        f"{o['split_kinds'].get('other|never', 0):,} → {n['split_kinds'].get('other|never', 0):,}、"
        f"ほかの施設で動いたことのある物 {o['split_kinds'].get('other|once', 0):,} → "
        f"{n['split_kinds'].get('other|once', 0):,}",
        f"- 居抜きの売りに出ていて、つながっていない、電力を使う施設×ターン: {o['sale_unplugged']:,} → "
        f"{n['sale_unplugged']:,}",
        f"- 民営の参入の工事: {o['private_entries']:,} → {n['private_entries']:,}",
        f"- 飢えで亡くなった人: {o['starved']:,} → {n['starved']:,}",
    ]
    lines += ["", "### 実質の産出（期間ごと、入÷切）", ""]
    for p in PERIODS:
        a_, b_ = o["real_output"].get(p, 0), n["real_output"].get(p, 0)
        lines.append(f"- {p}: {b_ / a_:.4f}" if a_ else f"- {p}: -")
    lines += ["", "### 財ごとの産出（121〜、入÷切、切の多い順に 15）", ""]
    goods = sorted(
        ((k.split("|", 1)[1], v) for k, v in o["goods"].items() if k.startswith("t121_end|")),
        key=lambda kv: -kv[1],
    )[:15]
    for g, v in goods:
        lines.append(f"- {g}: {n['goods'].get(f't121_end|{g}', 0) / v:.4f}" if v else f"- {g}: -")
    text = "\n".join(lines) + "\n"
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)


if __name__ == "__main__":
    main()
