"""w238-keep-food2-1220 の集計: 資本家階級がお金で食べきれなかった島×ターン・飢えで亡くなった人・崩れ・実質 GDP と
人口・物価指数を切／入で並べ、合格線（tally.json。回す前に決めた 5 本で、1 回目の測り w238-keep-food-1220 と同じ）を
判定する。層ごとの食べきれなかった島×ターンと亡くなった人、株担保の返済と電気代の前に残した額、貸し倒れの額、家計の
電気（窓口の頼み: 層ごとに届いた割合と、5 割未満の島×ターン、払えずに使えなかった割合）は参考に並べる。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^kf2-(?P<arm>off|on)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
PAIRS = 16
LAYERS = ("owners", "general", "jobless", "engineers")
LAYER_LABELS = {"owners": "資本家階級", "general": "一般", "jobless": "失業", "engineers": "技術者"}


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def mean(total, n):
    return total / n if n else float("nan")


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
            if p.endswith(".keep.json"):
                out["keep"] = load(base, p)
            elif p.endswith(".json"):
                out["summary"] = load(base, p)
        data[name] = out

    def collapse(d):
        return sum(((d.get("summary") or {}).get("collapse") or {}).get("counts", {}).values())

    keys = ("owners_money", "starved", "collapse", "real_gdp", "population", "kept", "power_kept", "write_off")
    tot = {arm: dict.fromkeys(keys, 0) for arm in ("off", "on")}
    by_layer = {arm: {k: {layer: 0 for layer in LAYERS} for k in ("short", "money", "starved_by")}
                for arm in ("off", "on")}
    power = {arm: {"sum": {layer: 0.0 for layer in LAYERS}, "n": {layer: 0 for layer in LAYERS},
                   "dark": {layer: 0 for layer in LAYERS}, "all_sum": 0.0, "all_n": 0, "all_dark": 0,
                   "un_sum": 0.0, "un_n": 0, "bought": 0} for arm in ("off", "on")}
    cpi_ratios = []
    lines = [
        "## full の組（切 → 入）",
        "",
        "| 組 | 資本家階級がお金で食べきれなかった島×ターン | 飢えで亡くなった人 | 崩れ | 実質 GDP（最後の 50 ターン平均） "
        "| 人口（最後） | 物価指数（最後） | 家計に届いた電気が 5 割未満の島×ターン（参考） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    pairs = 0
    for name in sorted(data):
        m = NAME.match(name)
        if not m or m["arm"] != "off":
            continue
        on = name.replace("kf2-off-", "kf2-on-", 1)
        if "keep" not in data[name] or "keep" not in data.get(on, {}):
            continue
        if "summary" not in data[name] or "summary" not in data[on]:
            continue
        pairs += 1
        row = {}
        for arm, run in (("off", name), ("on", on)):
            k = data[run]["keep"]
            vals = {
                "owners_money": k["money"].get("owners", 0),
                "starved": k["starved"],
                "collapse": collapse(data[run]),
                "real_gdp": k["real_gdp"],
                "population": k["population"],
                "kept": k["pledge_food_kept"],
                "power_kept": k.get("power_food_kept", 0),
                "write_off": k["write_off"],
            }
            for key, v in vals.items():
                tot[arm][key] += v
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
            row[arm] = (vals, k["cpi_mean"], k.get("power_all_dark", 0))
        if row["off"][1]:
            cpi_ratios.append(row["on"][1] / row["off"][1])
        (o, oc, od), (n, nc, nd) = row["off"], row["on"]
        lines.append(
            f"| {m['scenario']} 種 {m['seed']} | {o['owners_money']} → {n['owners_money']} | {o['starved']} → {n['starved']} "
            f"| {o['collapse']} → {n['collapse']} | {o['real_gdp']:.4g} → {n['real_gdp']:.4g} "
            f"| {o['population']:,} → {n['population']:,} | {oc:.1f} → {nc:.1f} | {od} → {nd} |"
        )
    whole = pairs == PAIRS
    off, on = tot["off"], tot["on"]

    def ratio(k):
        return on[k] / off[k] if off[k] else (1.0 if on[k] == 0 else float("inf"))

    money_ok = on["owners_money"] <= 0.10 * off["owners_money"] if off["owners_money"] else on["owners_money"] == 0
    starved_ok = on["starved"] <= 1.05 * off["starved"]
    collapse_ok = on["collapse"] <= off["collapse"] + 30
    growth_ok = ratio("real_gdp") >= 0.98 and ratio("population") >= 0.98
    cpi_med = statistics.median(cpi_ratios) if cpi_ratios else float("nan")
    cpi_ok = bool(cpi_ratios) and cpi_med <= 1.05
    lines += [
        "",
        f"組 {pairs} / {PAIRS}。",
        "",
        "## 合計（full 16 組）",
        "",
        "| | 切 | 入 | 入 ÷ 切 |",
        "|---|---|---|---|",
    ]
    for key, label in (
        ("owners_money", "資本家階級がお金で食べきれなかった島×ターン"),
        ("starved", "飢えで亡くなった人"),
        ("collapse", "崩れ"),
        ("real_gdp", "実質 GDP（最後の 50 ターン平均）"),
        ("population", "人口（最後）"),
        ("kept", "株担保の返済で残した額（参考）"),
        ("power_kept", "電気代の前に残した額（参考）"),
        ("write_off", "貸し倒れの額（参考）"),
    ):
        shown = "－" if not off[key] and on[key] else f"{ratio(key):.3f}"
        lines.append(f"| {label} | {off[key]:,.0f} | {on[key]:,.0f} | {shown} |")
    lines.append(f"| 物価指数（最後）の入 ÷ 切 の中央値 | | | {cpi_med:.3f} |")
    lines += ["", "## 層ごと（参考、full 16 組の合計。切 → 入）", "",
              "| 層 | 食べきれなかった島×ターン | うちお金 | 飢えで亡くなった人 |", "|---|---|---|---|"]
    for layer in LAYERS:
        b0, b1 = by_layer["off"], by_layer["on"]
        lines.append(
            f"| {LAYER_LABELS[layer]} | {b0['short'][layer]} → {b1['short'][layer]} | {b0['money'][layer]} → {b1['money'][layer]} "
            f"| {b0['starved_by'][layer]} → {b1['starved_by'][layer]} |"
        )
    p0, p1 = power["off"], power["on"]
    lines += ["", "## 家計の電気（参考、窓口の頼み。full 16 組。切 → 入）", "",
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

    def verdict(ok):
        return "hold" if not whole else ("pass" if ok else "fail")

    result = {
        "lines": [
            {"id": "owners_money", "verdict": verdict(money_ok),
             "note": f"{off['owners_money']} → {on['owners_money']}"},
            {"id": "starved", "verdict": verdict(starved_ok), "note": f"{off['starved']} → {on['starved']}（{ratio('starved'):.3f} 倍）"},
            {"id": "collapse", "verdict": verdict(collapse_ok),
             "note": f"{off['collapse']} → {on['collapse']}（{on['collapse'] - off['collapse']:+d}）"},
            {"id": "growth", "verdict": verdict(growth_ok),
             "note": f"実質 GDP {ratio('real_gdp'):.3f} 倍・人口 {ratio('population'):.3f} 倍"},
            {"id": "cpi", "verdict": verdict(cpi_ok), "note": f"中央値 {cpi_med:.3f}"},
        ]
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
