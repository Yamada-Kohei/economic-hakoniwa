"""w238-keep-food3-1221 の集計: W-238 の 3 版（BK-58・MK-55 の 3 版・LB-50 の 3 版）の入 16 本を、2 回目の測り
w238-keep-food2-1220 の切 16 本（prev-1220.json の off。切の計算は 2 版と同じで、main とも同じ）と並べ、合格線
（tally.json。回す前に決めた 5 本で、1 回目・2 回目と同じ）を判定する。数え方は 2 回目の tally.py と同じ。

- 切の確かめ: この包みで切を 1 本だけ回す（kf3-off-full-none-s1）。最後の指紋が 2 回目の切（prev の off の
  none-s1）と違うか、出力が無ければ、5 本とも保留（hold）にする。
- 参考に、2 回目の入（2 版、prev-1220.json の v2on）を組ごとに並べ、島の作った量（初めの値段で数えた総産出
  output.real）・名目 GDP・雇われた人を、simulate の curve（12 ターンおき）の最後の 50 ターンの点の平均で並べる
  （実質 GDP の線は物価指数で割った値なので、作った量が減ったかを別に見るため）。"""

import argparse
import json
import os
import re
import statistics

ON = re.compile(r"^kf3-on-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
CHECK = "kf3-off-full-none-s1"
CHECK_PAIR = "none-s1"
PAIRS = 16
HERE = os.path.dirname(os.path.abspath(__file__))
LAYERS = ("owners", "general", "jobless", "engineers")
LAYER_LABELS = {"owners": "資本家階級", "general": "一般", "jobless": "失業", "engineers": "技術者"}
KEYS = ("owners_money", "starved", "collapse", "real_gdp", "population", "kept", "power_kept", "write_off",
        "output_real", "gdp", "employed")


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def mean(total, n):
    return total / n if n else float("nan")


def tail(curve, turns, key):
    """curve の最後の 50 ターンの点（t > turns − 50）の平均。"""
    pts = [row.get(key, 0) for row in curve if row.get("t", 0) > turns - 50]
    return sum(pts) / len(pts) if pts else 0.0


def values(keep, collapse_counts, curve, turns):
    return {
        "owners_money": keep["money"].get("owners", 0),
        "starved": keep["starved"],
        "collapse": sum((collapse_counts or {}).values()),
        "real_gdp": keep["real_gdp"],
        "population": keep["population"],
        "kept": keep["pledge_food_kept"],
        "power_kept": keep.get("power_food_kept", 0),
        "write_off": keep["write_off"],
        "output_real": tail(curve, turns, "output.real"),
        "gdp": tail(curve, turns, "gdp"),
        "employed": tail(curve, turns, "employed"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(os.path.join(HERE, "prev-1220.json"), encoding="utf-8") as fh:
        prev = json.load(fh)
    new = {}
    check = None
    for name, info in sorted(man["runs"].items()):
        m = ON.match(name)
        if not m and name != CHECK:
            continue
        out = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".keep.json"):
                out["keep"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        if "keep" not in out or "summary" not in out:
            continue
        if name == CHECK:
            check = out
        else:
            new[f"{m['scenario']}-s{m['seed']}"] = out

    want = prev["off"][CHECK_PAIR]["digest"]
    got = (check or {}).get("summary", {}).get("digest")
    same_off = got is not None and got == want

    tot = {arm: dict.fromkeys(KEYS, 0) for arm in ("off", "on", "v2")}
    by_layer = {arm: {k: {layer: 0 for layer in LAYERS} for k in ("short", "money", "starved_by")}
                for arm in ("off", "on")}
    power = {arm: {"sum": {layer: 0.0 for layer in LAYERS}, "n": {layer: 0 for layer in LAYERS},
                   "dark": {layer: 0 for layer in LAYERS}, "all_sum": 0.0, "all_n": 0, "all_dark": 0,
                   "un_sum": 0.0, "un_n": 0, "bought": 0} for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入。切は 2 回目の測り w238-keep-food2-1220 の切、入は 3 版）",
        "",
        "| 組 | 資本家階級がお金で食べきれなかった島×ターン | 飢えで亡くなった人 | 崩れ | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） | 家計に届いた電気が 5 割未満の島×ターン（参考） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    vs_v2 = [
        "## 2 版の入（2 回目の測り）→ 3 版の入（参考）",
        "",
        "| 組 | 最後の指紋 | お金で食べきれなかった島×ターン | 飢えで亡くなった人 | 崩れ | 実質 GDP | 人口 | 物価指数 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    made = [
        "## 作った量・名目 GDP・雇われた人（参考。curve の最後の 50 ターンの点の平均、切 → 入）",
        "",
        "| 組 | 作った量（初めの値段で数えた総産出） | 名目 GDP | 雇われた人 |",
        "|---|---|---|---|",
    ]
    pairs = 0
    for pair in sorted(prev["off"]):
        if pair not in new:
            continue
        pairs += 1
        p_off, p_v2, n = prev["off"][pair], prev["v2on"][pair], new[pair]
        turns = int(p_off["turns"])
        rows = {
            "off": (p_off["keep"], values(p_off["keep"], p_off["collapse"], p_off["curve"], turns)),
            "on": (n["keep"], values(n["keep"], (n["summary"].get("collapse") or {}).get("counts", {}),
                                     n["summary"].get("curve", []), turns)),
            "v2": (p_v2["keep"], values(p_v2["keep"], p_v2["collapse"], p_v2["curve"], turns)),
        }
        for arm, (k, vals) in rows.items():
            for key, v in vals.items():
                tot[arm][key] += v
            if arm == "v2":
                continue
            for key in ("short", "money", "starved_by"):
                for layer in LAYERS:
                    by_layer[arm][key][layer] += k[key].get(layer, 0)
            pw = power[arm]
            for layer in LAYERS:
                pw["sum"][layer] += k.get("power_sum", {}).get(layer, 0.0)
                pw["n"][layer] += k.get("power_n", {}).get(layer, 0)
                pw["dark"][layer] += k.get("power_dark", {}).get(layer, 0)
            pw["all_sum"] += k.get("power_all_sum", 0.0)
            pw["all_n"] += k.get("power_all_n", 0)
            pw["all_dark"] += k.get("power_all_dark", 0)
            pw["un_sum"] += k.get("unaffordable_sum", 0.0)
            pw["un_n"] += k.get("unaffordable_n", 0)
            pw["bought"] += k.get("power_bought", 0)
        (ko, o), (kn, nv), (k2, v2) = rows["off"], rows["on"], rows["v2"]
        if ko["cpi_mean"]:
            cpi_ratios.append(kn["cpi_mean"] / ko["cpi_mean"])
        scen, seed = pair.rsplit("-s", 1)
        label = f"{scen} 種 {seed}"
        lines.append(
            f"| {label} | {o['owners_money']} → {nv['owners_money']} | {o['starved']} → {nv['starved']} "
            f"| {o['collapse']} → {nv['collapse']} | {o['real_gdp']:.4g} → {nv['real_gdp']:.4g} "
            f"| {o['population']:,} → {nv['population']:,} | {ko['cpi_mean']:.1f} → {kn['cpi_mean']:.1f} "
            f"| {ko.get('power_all_dark', 0)} → {kn.get('power_all_dark', 0)} |"
        )
        same = "同じ" if n["summary"].get("digest") == p_v2["digest"] else "違う"
        vs_v2.append(
            f"| {label} | {same} | {v2['owners_money']} → {nv['owners_money']} | {v2['starved']} → {nv['starved']} "
            f"| {v2['collapse']} → {nv['collapse']} | {v2['real_gdp']:.4g} → {nv['real_gdp']:.4g} "
            f"| {v2['population']:,} → {nv['population']:,} | {k2['cpi_mean']:.1f} → {kn['cpi_mean']:.1f} |"
        )

        def r(key, top=nv, bottom=o):
            return top[key] / bottom[key] if bottom[key] else float("nan")

        made.append(
            f"| {label} | {o['output_real']:.4g} → {nv['output_real']:.4g}（{r('output_real'):.3f}） "
            f"| {o['gdp']:.4g} → {nv['gdp']:.4g}（{r('gdp'):.3f}） "
            f"| {o['employed']:,.0f} → {nv['employed']:,.0f}（{r('employed'):.3f}） |"
        )
    whole = pairs == PAIRS and same_off
    off, on, v2 = tot["off"], tot["on"], tot["v2"]

    def ratio(k):
        return on[k] / off[k] if off[k] else (1.0 if on[k] == 0 else float("inf"))

    money_ok = on["owners_money"] <= 0.10 * off["owners_money"] if off["owners_money"] else on["owners_money"] == 0
    starved_ok = on["starved"] <= 1.05 * off["starved"]
    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98
    cpi_med = statistics.median(cpi_ratios) if cpi_ratios else float("nan")
    cpi_ok = bool(cpi_ratios) and cpi_med <= 1.05
    check_note = (
        f"切の確かめ（{CHECK}）: 最後の指紋 {got or '無し'}、2 回目の切 {want}。"
        + ("同じ。" if same_off else "違うか無いので、5 本とも保留。")
    )
    lines += [
        "",
        f"組 {pairs} / {PAIRS}。{check_note}",
        "",
        "## 合計（full 16 組）",
        "",
        "| | 切 | 入（3 版） | 入 ÷ 切 | 2 版の入（参考） |",
        "|---|---|---|---|---|",
    ]
    for key, label in (
        ("owners_money", "資本家階級がお金で食べきれなかった島×ターン"),
        ("starved", "飢えで亡くなった人"),
        ("collapse", "崩れ"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均）"),
        ("population", "人口（最後）"),
        ("output_real", "作った量（初めの値段、curve の最後の 50 ターンの点の平均。参考）"),
        ("gdp", "名目 GDP（同。参考）"),
        ("employed", "雇われた人（同。参考）"),
        ("kept", "株担保の返済で残したために払わなかった額（参考。3 版で数えすぎを直した）"),
        ("power_kept", "食べ物の額を残したために電気代から削った額（参考。3 版から。2 版は残す基準の額。この測りの版の数え方で、送電網が 2 つ以上ある島では数えすぎる。ネオンの確かめ #9595 の後に直した数え方ではない）"),
        ("write_off", "貸し倒れの額（参考）"),
    ):
        shown = "－" if not off[key] and on[key] else f"{ratio(key):.3f}"
        lines.append(f"| {label} | {off[key]:,.0f} | {on[key]:,.0f} | {shown} | {v2[key]:,.0f} |")
    lines.append(f"| 物価指数（最後）の入 ÷ 切 の中央値 | | | {cpi_med:.3f} | |")
    lines += ["", "## 層ごと（参考、full 16 組の合計。切 → 入）", "",
              "| 層 | 食べきれなかった島×ターン | うちお金 | 飢えで亡くなった人 |", "|---|---|---|---|"]
    for layer in LAYERS:
        b0, b1 = by_layer["off"], by_layer["on"]
        lines.append(
            f"| {LAYER_LABELS[layer]} | {b0['short'][layer]} → {b1['short'][layer]} | {b0['money'][layer]} → {b1['money'][layer]} "
            f"| {b0['starved_by'][layer]} → {b1['starved_by'][layer]} |"
        )
    p0, p1 = power["off"], power["on"]
    lines += ["", "## 家計の電気（参考。full 16 組。切 → 入）", "",
              "家計に届いた電気の割合（power.household.<層>）の島×ターンの平均と、届いた割合が 5 割未満の島×ターン。家計全体は層の"
              "人数で重みづけた割合。",
              "",
              "| 層 | 届いた割合の平均 | 5 割未満の島×ターン | 数えた島×ターン |", "|---|---|---|---|"]
    for layer in LAYERS:
        lines.append(
            f"| {LAYER_LABELS[layer]} | {mean(p0['sum'][layer], p0['n'][layer]):.4f} → {mean(p1['sum'][layer], p1['n'][layer]):.4f} "
            f"| {p0['dark'][layer]} → {p1['dark'][layer]} | {p0['n'][layer]} → {p1['n'][layer]} |"
        )
    lines.append(
        f"| 家計全体 | {mean(p0['all_sum'], p0['all_n']):.4f} → {mean(p1['all_sum'], p1['all_n']):.4f} "
        f"| {p0['all_dark']} → {p1['all_dark']} | {p0['all_n']} → {p1['all_n']} |"
    )
    lines += ["", f"発電が余っているのに家計が払えずに使えなかった割合（power.household_unaffordable）の島×ターンの平均: "
              f"{mean(p0['un_sum'], p0['un_n']):.4f} → {mean(p1['un_sum'], p1['un_n']):.4f}",
              "",
              f"家計が買った電気の量（島×ターンの合計、1000 分の 1 の単位）: {p0['bought']:,} → {p1['bought']:,}"
              f"（{(p1['bought'] / p0['bought']) if p0['bought'] else float('nan'):.4f} 倍）"]
    lines += [""] + made + [""] + vs_v2

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    hold = "" if same_off else "（切の確かめが合わないので保留）"
    result = {
        "lines": [
            {"id": "owners_money", "verdict": verdict(money_ok),
             "note": f"{off['owners_money']} → {on['owners_money']}（{ratio('owners_money'):.3f} 倍）{hold}"},
            {"id": "starved", "verdict": verdict(starved_ok),
             "note": f"{off['starved']} → {on['starved']}（{ratio('starved'):.3f} 倍）{hold}"},
            {"id": "collapse", "verdict": verdict(collapse_ok),
             "note": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）{hold}"},
            {"id": "growth", "verdict": verdict(growth_ok),
             "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍{hold}"},
            {"id": "cpi", "verdict": verdict(cpi_ok), "note": f"中央値 {cpi_med:.3f}{hold}"},
        ]
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
