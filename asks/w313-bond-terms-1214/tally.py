"""W-313（ST-8）国債満期分散スイッチの A/B 計測集計スクリプト。

w333b-1207/tally.py と同じ --manifest / --out インターフェースを持ち、
事前承認済みの効果判定 2 本＋必須 4 安全線の合否を表（table.md）と JSON（tally-result.json）に出す。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from collections import Counter
from typing import Any

NAME = re.compile(r"^w313-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on")
TARGET_SCENARIOS = {"plan", "independent"}


def load(base: str, art: str) -> dict[str, Any]:
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse_counts(summary: dict[str, Any] | None) -> dict[str, int]:
    c = (summary or {}).get("collapse") or {}
    return dict(c.get("counts", {}))


def per_run_growth(dd: dict[str, Any]) -> dict[str, Any]:
    rows = dd["rows"]
    if not rows:
        return {"island": {}, "pop": 0}
    last = max(r["turn"] for r in rows)
    lo = last - 100
    isl: dict[str, list[float]] = {}
    pop = 0
    for r in rows:
        if r["turn"] >= lo:
            for k, v in r.get("island_real", {}).items():
                isl.setdefault(k, []).append(v)
        if r["turn"] == last:
            pop += r["population"]
    return {
        "island": {k: statistics.mean(v) for k, v in isl.items()},
        "pop": pop,
    }


def _med(vals: list[float]) -> float | None:
    return statistics.median(vals) if vals else None


def _verdict(ok: bool | None) -> str:
    return "hold" if ok is None else ("pass" if ok else "fail")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))

    acc: dict[str, dict[str, Any]] = {
        arm: {
            "runs": 0,
            "short": 0,
            "long_all": 0,
            "cb_heavy": 0,
            "cb_peak": 0.0,
            "neg_gdp": 0,
            "collapse_total": 0,
            "collapse_by_kind": Counter(),
            "cap_neg_turns": 0,
            "cap_def_sum": 0.0,
            "under_reg_turns": 0,
            "under_reg_def_sum": 0.0,
            "bank_failures": 0,
            "early_def_events": 0,
            "early_def_lost": 0,
            "total_def_events": 0,
            "total_def_lost": 0,
            "japan_turns": 0,
            "japan_defaults": 0,
            "japan_bank_failures": 0,
            "retail_failures": 0,
            "retail_bankrupt": 0,
            "all_fac_failures": 0,
        }
        for arm in ARMS
    }
    paired_data: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        d: dict[str, Any] = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".w313.json"):
                d["probe"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        if "probe" not in d:
            continue
        arm, st, sc, sd = m["arm"], m["set"], m["scenario"], m["seed"]
        pr = d["probe"]
        x = acc[arm]
        x["runs"] += 1
        s = pr.get("short", {})
        x["short"] += sum(s.get("turns", {}).values())
        x["long_all"] += sum(s.get("long_turns", {}).values())
        gw = pr.get("gdp_watch", {})
        x["cb_heavy"] += gw.get("cb_heavy", 0)
        x["cb_peak"] = max(x["cb_peak"], gw.get("cb_peak", 0.0))
        x["neg_gdp"] += gw.get("negative", 0)

        cc = collapse_counts(d.get("summary"))
        x["collapse_total"] += sum(cc.values())
        x["collapse_by_kind"].update(cc)

        bk = pr.get("banking", {})
        x["cap_neg_turns"] += bk.get("capital_negative_turns", 0)
        x["cap_def_sum"] += bk.get("capital_deficit_sum", 0.0)
        x["under_reg_turns"] += bk.get("under_regulatory_turns", 0)
        x["under_reg_def_sum"] += bk.get("under_regulatory_deficit_sum", 0.0)
        x["bank_failures"] += bk.get("bank_failures_total", 0)

        df = pr.get("defaults", {})
        x["early_def_events"] += df.get("early_default_events", 0)
        x["early_def_lost"] += df.get("early_default_lost", 0)
        x["total_def_events"] += df.get("total_default_events", 0)
        x["total_def_lost"] += df.get("total_default_lost", 0)

        jp = pr.get("japan_type", {})
        x["japan_turns"] += jp.get("turns", 0)
        x["japan_defaults"] += jp.get("default_events", 0)
        x["japan_bank_failures"] += jp.get("bank_failures", 0)

        rt = pr.get("retail", {})
        x["retail_failures"] += rt.get("failures_all", 0)
        x["retail_bankrupt"] += rt.get("bankrupt_only", 0)
        x["all_fac_failures"] += rt.get("all_facility_failures", 0)

        paired_data[(arm, st, sc, sd)] = {
            "growth": per_run_growth(pr),
            "islands": pr.get("islands", {}),
        }

    pairs: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = []
    for (arm, st, sc, sd), on_d in sorted(paired_data.items()):
        if arm == "on" and ("off", st, sc, sd) in paired_data:
            pairs.append((st, sc, sd, paired_data[("off", st, sc, sd)], on_d))

    # 効果①・②（全組および plan/independent 対象組の島中央値）
    def _bond_medians(subset_filter: set[str] | None) -> dict[str, Any]:
        off_due12, on_due12, ratio_due12 = [], [], []
        off_roll, on_roll, ratio_roll = [], [], []
        for _st, sc, _sd, off_d, on_d in pairs:
            if subset_filter is not None and sc not in subset_filter:
                continue
            for iid, off_i in off_d["islands"].items():
                on_i = on_d["islands"].get(iid)
                if not on_i:
                    continue
                d_off = off_i.get("due12_ratio_mean")
                d_on = on_i.get("due12_ratio_mean")
                if d_off is not None and d_on is not None:
                    off_due12.append(d_off)
                    on_due12.append(d_on)
                    if d_off > 0:
                        ratio_due12.append(d_on / d_off)
                r_off = off_i.get("max_rollover_to_gdp", 0.0)
                r_on = on_i.get("max_rollover_to_gdp", 0.0)
                off_roll.append(r_off)
                on_roll.append(r_on)
                if r_off > 0:
                    ratio_roll.append(r_on / r_off)
        return {
            "n_islands": len(off_due12),
            "off_due12_med": _med(off_due12),
            "on_due12_med": _med(on_due12),
            "due12_ratio_med": _med(ratio_due12),
            "off_roll_med": _med(off_roll),
            "on_roll_med": _med(on_roll),
            "roll_ratio_med": _med(ratio_roll),
        }

    target_eff = _bond_medians(TARGET_SCENARIOS)
    all_eff = _bond_medians(None)

    # 実質 GDP・人口比（入÷切 の中央値）
    isl_real_ratios = [
        on_d["growth"]["island"][iid] / off_v
        for _st, _sc, _sd, off_d, on_d in pairs
        for iid, off_v in off_d["growth"]["island"].items()
        if iid in on_d["growth"]["island"] and off_v > 0 and on_d["growth"]["island"][iid] > 0
    ]
    pop_ratios = [
        on_d["growth"]["pop"] / off_d["growth"]["pop"]
        for _st, _sc, _sd, off_d, on_d in pairs
        if off_d["growth"]["pop"] > 0
    ]
    real_gdp_med = _med(isl_real_ratios)
    pop_med = _med(pop_ratios)

    off, on = acc["off"], acc["on"]

    def _f(n: float | int) -> str:
        return f"{n:,.0f}"

    def _fp(v: float | None) -> str:
        return "—" if v is None else f"{v:.3f}"

    def _med_ratio(off_v: float | None, on_v: float | None) -> float | None:
        if off_v is None or on_v is None or off_v <= 0:
            return None
        return on_v / off_v

    def _cap_diff_str(off_v: float | int, on_v: float | int) -> str:
        if off_v == 0 and on_v == 0:
            return "0→0"
        if off_v == 0:
            return f"+{_f(on_v)}" if on_v > 0 else _f(on_v)
        return f"{on_v / off_v:.3f}倍"

    target_due12_med_r = _med_ratio(target_eff["off_due12_med"], target_eff["on_due12_med"])
    target_roll_med_r = _med_ratio(target_eff["off_roll_med"], target_eff["on_roll_med"])
    all_due12_med_r = _med_ratio(all_eff["off_due12_med"], all_eff["on_due12_med"])
    all_roll_med_r = _med_ratio(all_eff["off_roll_med"], all_eff["on_roll_med"])

    lines = [
        "## W-313（ST-8）A/B 計測サマリー",
        "",
        f"- 完了ペア数: **{len(pairs)}**（OFF {off['runs']} 本 / ON {on['runs']} 本）",
        "",
        "| 指標 | 切（OFF） | 入（ON） | 比・差 |",
        "|---|---:|---:|---:|",
        f"| 対象組（plan/independent）12T満期比率（島中央値, n={target_eff['n_islands']}） | "
        f"{_fp(target_eff['off_due12_med'])} | {_fp(target_eff['on_due12_med'])} | "
        f"中央値比 {_fp(target_due12_med_r)} (個別比 {_fp(target_eff['due12_ratio_med'])}) |",
        f"| 対象組（plan/independent）単発最大借り換え/年GDP（島中央値） | "
        f"{_fp(target_eff['off_roll_med'])} | {_fp(target_eff['on_roll_med'])} | "
        f"中央値比 {_fp(target_roll_med_r)} (個別比 {_fp(target_eff['roll_ratio_med'])}) |",
        f"| 全組 12T満期比率（島中央値, n={all_eff['n_islands']}） | "
        f"{_fp(all_eff['off_due12_med'])} | {_fp(all_eff['on_due12_med'])} | "
        f"中央値比 {_fp(all_due12_med_r)} (個別比 {_fp(all_eff['due12_ratio_med'])}) |",
        f"| 全組 単発最大借り換え/年GDP（島中央値） | "
        f"{_fp(all_eff['off_roll_med'])} | {_fp(all_eff['on_roll_med'])} | "
        f"中央値比 {_fp(all_roll_med_r)} (個別比 {_fp(all_eff['roll_ratio_med'])}) |",
        f"| 銀行自己資本<0（件数 / 不足額） | {_f(off['cap_neg_turns'])} / {_f(off['cap_def_sum'])} | "
        f"{_f(on['cap_neg_turns'])} / {_f(on['cap_def_sum'])} | "
        f"{_cap_diff_str(off['cap_neg_turns'], on['cap_neg_turns'])} / {_cap_diff_str(off['cap_def_sum'], on['cap_def_sum'])} |",
        f"| 銀行規制未満（件数 / 不足額） | {_f(off['under_reg_turns'])} / {_f(off['under_reg_def_sum'])} | "
        f"{_f(on['under_reg_turns'])} / {_f(on['under_reg_def_sum'])} | "
        f"{_cap_diff_str(off['under_reg_turns'], on['under_reg_turns'])} / {_cap_diff_str(off['under_reg_def_sum'], on['under_reg_def_sum'])} |",
        f"| 銀行破綻（累計件数） | {_f(off['bank_failures'])} | {_f(on['bank_failures'])} | {on['bank_failures'] - off['bank_failures']:+d} |",
        f"| T1〜T72 早期不払い（件数 / 損失額） | {_f(off['early_def_events'])} / {_f(off['early_def_lost'])} | "
        f"{_f(on['early_def_events'])} / {_f(on['early_def_lost'])} | "
        f"{on['early_def_events'] - off['early_def_events']:+d} |",
        f"| 低インフレ高債務（日本型）不払い / 銀行破綻 | {off['japan_defaults']} / {off['japan_bank_failures']} (T={_f(off['japan_turns'])}) | "
        f"{on['japan_defaults']} / {on['japan_bank_failures']} (T={_f(on['japan_turns'])}) | — |",
        f"| 品切れ（島×財×T） | {_f(off['short'])} | {_f(on['short'])} | "
        f"{_fp(on['short'] / off['short'] if off['short'] else None)} |",
        f"| `stockout` 崩れ（gate） | {_f(off['collapse_by_kind'].get('stockout', 0))} | "
        f"{_f(on['collapse_by_kind'].get('stockout', 0))} | "
        f"{_fp(on['collapse_by_kind'].get('stockout', 0) / off['collapse_by_kind'].get('stockout', 1) if off['collapse_by_kind'].get('stockout', 0) else None)} |",
        f"| `firm_cascade` 崩れ（gate） | {_f(off['collapse_by_kind'].get('firm_cascade', 0))} | "
        f"{_f(on['collapse_by_kind'].get('firm_cascade', 0))} | "
        f"{on['collapse_by_kind'].get('firm_cascade', 0) - off['collapse_by_kind'].get('firm_cascade', 0):+d} |",
        f"| W-320 小売倒産（bankrupt / all） | {off['retail_bankrupt']} / {off['retail_failures']} | "
        f"{on['retail_bankrupt']} / {on['retail_failures']} | {on['retail_bankrupt'] - off['retail_bankrupt']:+d} |",
        f"| 崩れ総計（gate） | {_f(off['collapse_total'])} | {_f(on['collapse_total'])} | {on['collapse_total'] - off['collapse_total']:+d} |",
        f"| 中銀国債>120ヶ月GDP（参考） | {_f(off['cb_heavy'])} (peak {off['cb_peak']:.1f}) | "
        f"{_f(on['cb_heavy'])} (peak {on['cb_peak']:.1f}) | {on['cb_heavy'] - off['cb_heavy']:+d} |",
        "",
        f"- 実質 GDP（入÷切 島中央値, n={len(isl_real_ratios)}）: **{_fp(real_gdp_med)}**",
        f"- 最終人口（入÷切 組中央値, n={len(pop_ratios)}）: **{_fp(pop_med)}**",
        "",
    ]

    # 判定ロジック
    eff_source = target_eff if target_eff["n_islands"] > 0 else None
    mat_ok = None
    if eff_source and eff_source["off_due12_med"] and eff_source["on_due12_med"] is not None:
        mat_ok = (eff_source["on_due12_med"] / eff_source["off_due12_med"]) <= 0.65

    roll_ok = None
    if eff_source and eff_source["off_roll_med"] and eff_source["on_roll_med"] is not None:
        roll_ok = (eff_source["on_roll_med"] / eff_source["off_roll_med"]) <= 0.65

    def _within_1_2(off_v: float, on_v: float) -> bool:
        return on_v == 0 if off_v == 0 else (on_v <= 1.2 * off_v)

    cap_ok = (
        _within_1_2(off["cap_neg_turns"], on["cap_neg_turns"])
        and _within_1_2(off["cap_def_sum"], on["cap_def_sum"])
        and _within_1_2(off["under_reg_turns"], on["under_reg_turns"])
        and _within_1_2(off["under_reg_def_sum"], on["under_reg_def_sum"])
    ) if pairs else None

    early_ok = (
        on["early_def_events"] <= off["early_def_events"]
        and on["early_def_lost"] <= off["early_def_lost"]
    ) if pairs else None

    jp_ok = (
        on["japan_defaults"] <= off["japan_defaults"]
        and on["japan_bank_failures"] <= off["japan_bank_failures"]
    ) if (off["japan_turns"] > 0 or on["japan_turns"] > 0) else None

    off_stockout = off["collapse_by_kind"].get("stockout", 0)
    on_stockout = on["collapse_by_kind"].get("stockout", 0)
    off_fc = off["collapse_by_kind"].get("firm_cascade", 0)
    on_fc = on["collapse_by_kind"].get("firm_cascade", 0)
    stockout_ok = (on_stockout == 0) if off_stockout == 0 else (on_stockout <= 1.03 * off_stockout)
    short_ok = (on["short"] == 0) if off["short"] == 0 else (on["short"] <= 1.03 * off["short"])
    growth_ok = (
        real_gdp_med is not None and real_gdp_med >= 0.98
        and pop_med is not None and pop_med >= 0.98
    )
    fc_ok = on_fc <= max(off_fc, int(off_fc * 1.1) + 1)
    retail_ok = on["retail_bankrupt"] <= max(off["retail_bankrupt"], int(off["retail_bankrupt"] * 1.1) + 2)
    collapse_ok = on["collapse_total"] <= off["collapse_total"] + 30
    life_ok = (stockout_ok and short_ok and growth_ok and fc_ok and retail_ok and collapse_ok) if pairs else None

    result = [
        {
            "id": "w313-maturity",
            "verdict": _verdict(mat_ok),
            "note": f"target n={target_eff['n_islands']}, off={_fp(target_eff['off_due12_med'])}, on={_fp(target_eff['on_due12_med'])}, med_ratio={_fp(target_due12_med_r)}, pair_ratio_med={_fp(target_eff['due12_ratio_med'])} (all n={all_eff['n_islands']}: {_fp(all_eff['off_due12_med'])}->{_fp(all_eff['on_due12_med'])}, med_ratio={_fp(all_due12_med_r)})",
        },
        {
            "id": "w313-rollover",
            "verdict": _verdict(roll_ok),
            "note": f"target n={target_eff['n_islands']}, off={_fp(target_eff['off_roll_med'])}, on={_fp(target_eff['on_roll_med'])}, med_ratio={_fp(target_roll_med_r)}, pair_ratio_med={_fp(target_eff['roll_ratio_med'])} (all n={all_eff['n_islands']}: {_fp(all_eff['off_roll_med'])}->{_fp(all_eff['on_roll_med'])}, med_ratio={_fp(all_roll_med_r)})",
        },
        {
            "id": "w313-bank-capital",
            "verdict": _verdict(cap_ok),
            "note": f"cap<0: {off['cap_neg_turns']}->{on['cap_neg_turns']}, cap_def={off['cap_def_sum']:.0f}->{on['cap_def_sum']:.0f}, under_reg: {off['under_reg_turns']}->{on['under_reg_turns']}, under_reg_def={off['under_reg_def_sum']:.0f}->{on['under_reg_def_sum']:.0f}",
        },
        {
            "id": "w313-early-default",
            "verdict": _verdict(early_ok),
            "note": f"events {off['early_def_events']}->{on['early_def_events']}, lost {off['early_def_lost']}->{on['early_def_lost']}",
        },
        {
            "id": "w313-japan-type",
            "verdict": _verdict(jp_ok),
            "note": f"T={off['japan_turns']}->{on['japan_turns']}, defaults={off['japan_defaults']}->{on['japan_defaults']}, bank_fail={off['japan_bank_failures']}->{on['japan_bank_failures']}",
        },
        {
            "id": "w313-life-retail",
            "verdict": _verdict(life_ok),
            "note": f"stockout={off_stockout}->{on_stockout}, short={off['short']}->{on['short']}, real_gdp={_fp(real_gdp_med)}, pop={_fp(pop_med)}, retail_bankrupt={off['retail_bankrupt']}->{on['retail_bankrupt']}, collapse={off['collapse_total']}->{on['collapse_total']}",
        },
    ]

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
