"""W-203（C13）海外の商人の為替連動スイッチの A/B 計測集計スクリプト。

w313-bond-terms-1214/tally.py と同じ --manifest / --out インターフェースを持ち、
事前固定した (b) 方式の効果判定 2 本＋必須安全線 5 本（未判定 hold 条件・OFF=0 別記・
1〜240T 縮小前後・緊急食料商人別計上を含む）および品目別輸出入・外貨不足不成立率・
共通参考指標 3 点を table.md と tally-result.json に出力する。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from collections import Counter
from typing import Any

NAME = re.compile(
    r"^w203-(?P<arm>off|on)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
ARMS = ("off", "on")
EXPECTED_PAIR_KEYS = frozenset(
    {
        ("long", "plan", "17"),
        ("long", "plan", "18"),
        ("long", "plan", "19"),
        ("full", "plan", "1"),
        ("full", "plan", "2"),
        ("full", "plan", "3"),
        ("full", "independent", "1"),
        ("full", "independent", "2"),
        ("full", "open", "1"),
        ("full", "none", "1"),
        ("full", "none", "2"),
        ("full", "small", "1"),
    }
)
WINDOWS = (
    ("regular_pre", "通常商人 T1〜120（縮小前）"),
    ("regular_taper", "通常商人 T121〜240（縮小後）"),
    ("food", "緊急食料商人（全ターン）"),
)


def load(base: str, art: str) -> dict[str, Any]:
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def collapse_counts(summary: dict[str, Any] | None) -> dict[str, int]:
    c = (summary or {}).get("collapse") or {}
    return dict(c.get("counts", {}))


def _load_expected_runs() -> tuple[frozenset[str], frozenset[tuple[str, str, str]]]:
    ask_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ask.json")
    if os.path.exists(ask_path):
        with open(ask_path, encoding="utf-8") as fh:
            ask = json.load(fh)
        run_names: list[str] = []
        pair_keys: list[tuple[str, str, str]] = []
        for item in ask.get("runs", []):
            rname = item.get("name", "")
            m = NAME.match(rname)
            if m:
                run_names.append(rname)
                pair_keys.append((m["set"], m["scenario"], m["seed"]))
        if run_names:
            return frozenset(run_names), frozenset(pair_keys)
    run_names = [f"w203-{arm}-{st}-{sc}-s{sd}" for st, sc, sd in EXPECTED_PAIR_KEYS for arm in ARMS]
    return frozenset(run_names), EXPECTED_PAIR_KEYS


def _has_valid_summary(sm: Any) -> bool:
    return (
        isinstance(sm, dict)
        and isinstance(sm.get("collapse"), dict)
        and isinstance(sm["collapse"].get("counts"), dict)
    )


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _has_life_probe(pr: Any) -> bool:
    if not isinstance(pr, dict):
        return False
    short = pr.get("short")
    rows = pr.get("rows")
    retail = pr.get("retail")
    return (
        isinstance(short, dict)
        and isinstance(short.get("turns"), dict)
        and isinstance(rows, list)
        and len(rows) > 0
        and all(
            isinstance(r, dict)
            and "turn" in r
            and "population" in r
            and isinstance(r.get("island_real"), dict)
            for r in rows
        )
        and isinstance(retail, dict)
        and "bankrupt_only" in retail
    )


def per_run_growth(dd: dict[str, Any]) -> dict[str, Any]:
    rows = dd.get("rows") if isinstance(dd, dict) else None
    if not isinstance(rows, list) or not rows:
        return {"island": {}, "pop": 0}
    valid_rows = [r for r in rows if isinstance(r, dict) and "turn" in r]
    if not valid_rows:
        return {"island": {}, "pop": 0}
    last = max(r["turn"] for r in valid_rows)
    lo = last - 100
    isl: dict[str, list[float]] = {}
    pop = 0
    for r in valid_rows:
        if r["turn"] >= lo:
            island_real = _as_dict(r.get("island_real"))
            for k, v in island_real.items():
                isl.setdefault(k, []).append(v)
        if r["turn"] == last:
            pop += r.get("population", 0) or 0
    return {
        "island": {k: statistics.mean(v) for k, v in isl.items()},
        "pop": pop,
    }


def _med(vals: list[float]) -> float | None:
    return statistics.median(vals) if vals else None


def _verdict(ok: bool | None) -> str:
    return "hold" if ok is None else ("pass" if ok else "fail")


def _within_zero_or_ratio(off_v: float, on_v: float, mult: float) -> bool:
    return (on_v == 0) if off_v == 0 else (on_v <= mult * off_v)


def _empty_pe_bucket() -> dict[str, int]:
    return {
        "quote_checked": 0,
        "quote_mismatch": 0,
        "trade_checked": 0,
        "trade_mismatch": 0,
        "fx_effect_hits": 0,
        "fx_effect_price_hits": 0,
        "fx_effect_gap_hits": 0,
        "fx_effect_fill_changed": 0,
        "fx_effect_unverified": 0,
    }


def _empty_ref_bucket() -> dict[str, Any]:
    return {
        "debt_sum": 0.0,
        "ann_gdp_sum": 0.0,
        "debt_obs": 0,
        "mint_sum": 0.0,
        "tax_sum": 0.0,
        "rg_obs": 0,
        "rg_exceed": 0,
        "r_eff_sum": 0.0,
        "g_nom_sum": 0.0,
        "spread_sum": 0.0,
        "last_debt_sum": 0.0,
        "last_ann_gdp_sum": 0.0,
    }


def _merge_ref(dst: dict[str, dict[str, Any]], src: dict[str, Any]) -> None:
    for regime, vals in src.items():
        b = dst.setdefault(regime, _empty_ref_bucket())
        for k in (
            "debt_sum",
            "ann_gdp_sum",
            "debt_obs",
            "mint_sum",
            "tax_sum",
            "rg_obs",
            "rg_exceed",
            "r_eff_sum",
            "g_nom_sum",
            "spread_sum",
        ):
            b[k] += vals.get(k, 0)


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
            "summary_runs": 0,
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
            "trade_fac_failures": 0,
            "retail_failures": 0,
            "retail_bankrupt": 0,
            "quote_checked": 0,
            "quote_mismatch": 0,
            "trade_checked": 0,
            "trade_mismatch": 0,
            "fx_effect_hits": 0,
            "fx_effect_price_hits": 0,
            "fx_effect_gap_hits": 0,
            "fx_effect_fill_changed": 0,
            "fx_effect_unverified": 0,
            "pe_by_window": {w: _empty_pe_bucket() for w, _ in WINDOWS},
            "cpi_checked": 0,
            "cpi_mismatch": 0,
            "cpi_skipped_param_change": 0,
            "cpi_by_window": {w: {"checked": 0, "mismatch": 0} for w, _ in WINDOWS},
            "stick_obs": 0,
            "stick_hits": 0,
            "merchant_paid": 0,
            "merchant_sold": 0,
            "merchant_gap": 0,
            "merchant_import_qty": Counter(),
            "merchant_export_qty": Counter(),
            "bloc_import_qty": Counter(),
            "bloc_export_qty": Counter(),
            "import_try": Counter(),
            "import_short_money": Counter(),
            "import_short_any": Counter(),
            "ref_all": {},
            "ref_post": {},
        }
        for arm in ARMS
    }
    expected_run_names, expected_pair_keys = _load_expected_runs()
    loaded_runs: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    ignored_runs: list[str] = []

    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m or name not in expected_run_names:
            ignored_runs.append(name)
            continue
        probe_path: str | None = None
        exact_summary_path: str | None = None
        other_json_paths: list[str] = []
        for p in info.get("artifacts", {}).values():
            if p.endswith(".w203.json"):
                probe_path = p
            elif p.endswith(".json"):
                if os.path.basename(p) == f"{name}.json":
                    exact_summary_path = p
                else:
                    other_json_paths.append(p)
        if not probe_path:
            continue
        pr_data = load(base, probe_path)
        sm_data = None
        if exact_summary_path is not None:
            cand = load(base, exact_summary_path)
            if _has_valid_summary(cand):
                sm_data = cand
        if sm_data is None:
            for p in other_json_paths:
                cand = load(base, p)
                if _has_valid_summary(cand):
                    sm_data = cand
                    break
        loaded_runs[(m["arm"], m["set"], m["scenario"], m["seed"])] = {
            "probe": pr_data,
            "summary": sm_data,
        }

    pairs: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = []
    complete_summary_pairs: set[tuple[str, str, str]] = set()
    complete_life_pairs: set[tuple[str, str, str]] = set()

    for st, sc, sd in sorted(expected_pair_keys):
        off_entry = loaded_runs.get(("off", st, sc, sd))
        on_entry = loaded_runs.get(("on", st, sc, sd))
        if off_entry is None or on_entry is None:
            continue
        both_valid_summary = _has_valid_summary(off_entry["summary"]) and _has_valid_summary(
            on_entry["summary"]
        )
        both_life_probe = _has_life_probe(off_entry["probe"]) and _has_life_probe(on_entry["probe"])
        if both_valid_summary:
            complete_summary_pairs.add((st, sc, sd))
        if both_valid_summary and both_life_probe:
            complete_life_pairs.add((st, sc, sd))

        pair_side: dict[str, dict[str, Any]] = {}
        for arm, entry in (("off", off_entry), ("on", on_entry)):
            pr = entry["probe"]
            sm = entry["summary"]
            x = acc[arm]
            x["runs"] += 1
            if both_valid_summary:
                x["summary_runs"] += 1
                cc = collapse_counts(sm)
                x["collapse_total"] += sum(cc.values())
                x["collapse_by_kind"].update(cc)
            s = _as_dict(pr.get("short"))
            x["short"] += sum(_as_dict(s.get("turns")).values())
            x["long_all"] += sum(_as_dict(s.get("long_turns")).values())
            gw = _as_dict(pr.get("gdp_watch"))
            x["cb_heavy"] += gw.get("cb_heavy", 0) or 0
            x["cb_peak"] = max(x["cb_peak"], gw.get("cb_peak", 0.0) or 0.0)
            x["neg_gdp"] += gw.get("negative", 0) or 0

            bk = _as_dict(pr.get("banking"))
            x["cap_neg_turns"] += bk.get("capital_negative_turns", 0) or 0
            x["cap_def_sum"] += bk.get("capital_deficit_sum", 0.0) or 0.0
            x["under_reg_turns"] += bk.get("under_regulatory_turns", 0) or 0
            x["under_reg_def_sum"] += bk.get("under_regulatory_deficit_sum", 0.0) or 0.0
            x["bank_failures"] += bk.get("bank_failures_total", 0) or 0

            df = _as_dict(pr.get("defaults"))
            x["early_def_events"] += df.get("early_default_events", 0) or 0
            x["early_def_lost"] += df.get("early_default_lost", 0) or 0

            rt = _as_dict(pr.get("retail"))
            x["retail_failures"] += rt.get("failures_all", 0) or 0
            x["retail_bankrupt"] += rt.get("bankrupt_only", 0) or 0
            x["trade_fac_failures"] += rt.get("trade_facility_failures", 0) or 0

            pe = _as_dict(pr.get("price_exact"))
            x["quote_checked"] += pe.get("quote_checked", 0) or 0
            x["quote_mismatch"] += pe.get("quote_mismatch", 0) or 0
            x["trade_checked"] += pe.get("trade_checked", 0) or 0
            x["trade_mismatch"] += pe.get("trade_mismatch", 0) or 0
            x["fx_effect_hits"] += pe.get("fx_effect_hits", 0) or 0
            x["fx_effect_price_hits"] += pe.get("fx_effect_price_hits", 0) or 0
            x["fx_effect_gap_hits"] += pe.get("fx_effect_gap_hits", 0) or 0
            x["fx_effect_fill_changed"] += pe.get("fx_effect_fill_changed", 0) or 0
            x["fx_effect_unverified"] += pe.get("fx_effect_unverified", 0) or 0
            for wk, bv in _as_dict(pe.get("by_window")).items():
                dst_w = x["pe_by_window"].setdefault(wk, _empty_pe_bucket())
                bv_d = _as_dict(bv)
                for k in dst_w:
                    dst_w[k] += bv_d.get(k, 0) or 0

            cd = _as_dict(pr.get("cpi_decoupled"))
            x["cpi_checked"] += cd.get("checked", 0) or 0
            x["cpi_mismatch"] += cd.get("mismatch", 0) or 0
            x["cpi_skipped_param_change"] += cd.get("skipped_param_change", 0) or 0
            for wk, wv in _as_dict(cd.get("by_window")).items():
                dst_cw = x["cpi_by_window"].setdefault(wk, {"checked": 0, "mismatch": 0})
                wv_d = _as_dict(wv)
                dst_cw["checked"] += wv_d.get("checked", 0) or 0
                dst_cw["mismatch"] += wv_d.get("mismatch", 0) or 0

            fs = _as_dict(pr.get("fx_stability"))
            x["stick_obs"] += fs.get("stick_obs", 0) or 0
            x["stick_hits"] += fs.get("stick_hits", 0) or 0

            to = _as_dict(pr.get("trade_obs"))
            x["merchant_paid"] += to.get("merchant_paid", 0) or 0
            x["merchant_sold"] += to.get("merchant_sold", 0) or 0
            x["merchant_gap"] += to.get("merchant_gap", 0) or 0
            for ck in (
                "merchant_import_qty",
                "merchant_export_qty",
                "bloc_import_qty",
                "bloc_export_qty",
                "import_try",
                "import_short_money",
                "import_short_any",
            ):
                x[ck].update(_as_dict(to.get(ck)))

            cr = _as_dict(pr.get("common_ref"))
            _merge_ref(x["ref_all"], _as_dict(cr.get("all")))
            _merge_ref(x["ref_post"], _as_dict(cr.get("post_151")))
            has_post = any(
                (v.get("debt_obs", 0) or 0) > 0 or (v.get("mint_sum", 0) or 0) > 0
                for v in _as_dict(cr.get("post_151")).values()
                if isinstance(v, dict)
            )
            islands_map = _as_dict(pr.get("islands"))
            for irec in islands_map.values():
                if not isinstance(irec, dict):
                    continue
                reg = irec.get("regime", "?")
                rb_all = x["ref_all"].setdefault(reg, _empty_ref_bucket())
                rb_all["last_debt_sum"] += irec.get("last_debt", 0.0) or 0.0
                rb_all["last_ann_gdp_sum"] += irec.get("last_ann_gdp", 0.0) or 0.0
                if has_post:
                    rb_post = x["ref_post"].setdefault(reg, _empty_ref_bucket())
                    rb_post["last_debt_sum"] += irec.get("last_debt", 0.0) or 0.0
                    rb_post["last_ann_gdp_sum"] += irec.get("last_ann_gdp", 0.0) or 0.0

            pair_side[arm] = {
                "growth": per_run_growth(pr),
                "islands": islands_map,
                "has_summary": _has_valid_summary(sm),
            }
        pairs.append((st, sc, sd, pair_side["off"], pair_side["on"]))

    # 安全線③: OFF 側で低インフレ高債務島集合 S_jp を固定し、同一島で OFF vs ON を比較
    jp_islands_n = 0
    jp_off_def = 0
    jp_on_def = 0
    jp_off_bf = 0
    jp_on_bf = 0
    jp_cpi_ratios: list[float] = []

    # 安全線⑤: 終盤 100T 外貨保有（OFF>0 比と OFF=0 島別記）
    fx_hold_ratios: list[float] = []
    fx_hold_off_sum = 0.0
    fx_hold_on_sum = 0.0
    fx_zero_to_zero = 0
    fx_zero_to_pos = 0
    fx_zero_to_pos_on_sum = 0.0

    for _st, _sc, _sd, off_d, on_d in pairs:
        for iid, off_i in off_d["islands"].items():
            on_i = on_d["islands"].get(iid)
            if not on_i:
                continue
            if off_i.get("japan_matched"):
                jp_islands_n += 1
                jp_off_def += off_i.get("post_defaults", 0)
                jp_on_def += on_i.get("post_defaults", 0)
                jp_off_bf += off_i.get("post_bank_failures", 0)
                jp_on_bf += on_i.get("post_bank_failures", 0)
                c_off = off_i.get("last_cpi", 0.0)
                c_on = on_i.get("last_cpi", 0.0)
                if c_off and c_off > 0 and c_on and c_on > 0:
                    jp_cpi_ratios.append(c_on / c_off)

            h_off = off_i.get("late_fx_holdings_mean")
            h_on = on_i.get("late_fx_holdings_mean")
            if h_off is not None and h_on is not None:
                fx_hold_off_sum += h_off
                fx_hold_on_sum += h_on
                if h_off > 0:
                    fx_hold_ratios.append(h_on / h_off)
                elif h_on == 0:
                    fx_zero_to_zero += 1
                else:
                    fx_zero_to_pos += 1
                    fx_zero_to_pos_on_sum += h_on

    jp_cpi_med = _med(jp_cpi_ratios)
    fx_hold_med = _med(fx_hold_ratios)
    fx_hold_sum_ratio = (fx_hold_on_sum / fx_hold_off_sum) if fx_hold_off_sum > 0 else None

    isl_real_ratios: list[float] = []
    for _st, _sc, _sd, off_d, on_d in pairs:
        on_islands = on_d["growth"]["island"]
        for iid, off_v in off_d["growth"]["island"].items():
            if off_v <= 0 or iid not in on_islands:
                continue
            on_v = on_islands[iid]
            if isinstance(on_v, (int, float)) and not isinstance(on_v, bool):
                isl_real_ratios.append(on_v / off_v)
    pop_ratios = [
        on_d["growth"]["pop"] / off_d["growth"]["pop"]
        for _st, _sc, _sd, off_d, on_d in pairs
        if off_d["growth"]["pop"] > 0
    ]
    real_gdp_med = _med(isl_real_ratios)
    pop_med = _med(pop_ratios)

    off, on = acc["off"], acc["on"]
    all_life_complete = (
        complete_life_pairs == expected_pair_keys
        and complete_summary_pairs == expected_pair_keys
        and len(pairs) == len(expected_pair_keys)
    )
    off_stick_rate = (off["stick_hits"] / off["stick_obs"]) if off["stick_obs"] > 0 else 0.0
    on_stick_rate = (on["stick_hits"] / on["stick_obs"]) if on["stick_obs"] > 0 else 0.0

    def _f(n: float | int) -> str:
        return f"{n:,.0f}"

    def _fp(v: float | None, digits: int = 3) -> str:
        return "—" if v is None else f"{v:.{digits}f}"

    def _ratio_str(off_v: float | int, on_v: float | int) -> str:
        if off_v == 0 and on_v == 0:
            return "0→0"
        if off_v == 0:
            return f"+{_f(on_v)}" if on_v > 0 else _f(on_v)
        return f"{on_v / off_v:.3f}倍"

    # --- 合否判定（全 7 線、(b)方式、対象 0 件時は hold） ---
    price_ok: bool | None
    if on["quote_mismatch"] > 0 or on["trade_mismatch"] > 0:
        price_ok = False
    elif (
        not pairs
        or on["quote_checked"] == 0
        or on["trade_checked"] == 0
        or on["fx_effect_hits"] == 0
    ):
        price_ok = None
    else:
        price_ok = True

    cpi_ok: bool | None
    if on["cpi_mismatch"] > 0:
        cpi_ok = False
    elif not pairs or on["cpi_checked"] == 0:
        cpi_ok = None
    else:
        cpi_ok = True

    cap_ok = (
        (
            _within_zero_or_ratio(off["cap_neg_turns"], on["cap_neg_turns"], 1.2)
            and _within_zero_or_ratio(off["cap_def_sum"], on["cap_def_sum"], 1.2)
            and _within_zero_or_ratio(off["under_reg_turns"], on["under_reg_turns"], 1.2)
            and _within_zero_or_ratio(off["under_reg_def_sum"], on["under_reg_def_sum"], 1.2)
            and _within_zero_or_ratio(off["bank_failures"], on["bank_failures"], 1.2)
        )
        if pairs
        else None
    )

    trade_fac_lim = (
        2
        if off["trade_fac_failures"] == 0
        else max(off["trade_fac_failures"] + 2, int(off["trade_fac_failures"] * 1.1))
    )
    early_ok = (
        (
            on["early_def_events"] <= off["early_def_events"]
            and on["early_def_lost"] <= off["early_def_lost"]
            and on["trade_fac_failures"] <= trade_fac_lim
        )
        if pairs
        else None
    )

    jp_ok = (
        (jp_off_def >= jp_on_def and jp_off_bf >= jp_on_bf and 0.85 <= jp_cpi_med <= 1.15)
        if jp_islands_n > 0 and jp_cpi_med is not None
        else None
    )

    off_stockout = off["collapse_by_kind"].get("stockout", 0)
    on_stockout = on["collapse_by_kind"].get("stockout", 0)
    off_fc = off["collapse_by_kind"].get("firm_cascade", 0)
    on_fc = on["collapse_by_kind"].get("firm_cascade", 0)
    stockout_ok = _within_zero_or_ratio(off_stockout, on_stockout, 1.03)
    short_ok = _within_zero_or_ratio(off["short"], on["short"], 1.03)
    growth_ok = (
        real_gdp_med is not None
        and real_gdp_med >= 0.98
        and pop_med is not None
        and pop_med >= 0.98
    )
    fc_lim = 1 if off_fc == 0 else max(off_fc, int(off_fc * 1.1) + 1)
    fc_ok = on_fc <= fc_lim
    retail_lim = (
        2
        if off["retail_bankrupt"] == 0
        else max(off["retail_bankrupt"], int(off["retail_bankrupt"] * 1.1) + 2)
    )
    retail_ok = on["retail_bankrupt"] <= retail_lim
    collapse_ok = on["collapse_total"] <= off["collapse_total"] + 30
    life_ok = (
        (stockout_ok and short_ok and growth_ok and fc_ok and retail_ok and collapse_ok)
        if (all_life_complete and real_gdp_med is not None and pop_med is not None)
        else None
    )

    stick_ok = on_stick_rate <= off_stick_rate + 0.02
    if (
        off["stick_obs"] == 0
        or on["stick_obs"] == 0
        or fx_hold_med is None
        or fx_hold_sum_ratio is None
    ):
        fx_ok = None
    else:
        fx_ok = stick_ok and fx_hold_med >= 0.85 and fx_hold_sum_ratio >= 0.85

    # --- 品目別輸出入量 & 外貨不足不成立率テーブル ---
    all_goods = sorted(
        set(off["merchant_import_qty"])
        | set(on["merchant_import_qty"])
        | set(off["merchant_export_qty"])
        | set(on["merchant_export_qty"])
        | set(off["bloc_import_qty"])
        | set(on["bloc_import_qty"])
        | set(off["bloc_export_qty"])
        | set(on["bloc_export_qty"])
        | set(off["import_try"])
        | set(on["import_try"])
    )

    off_try_all = sum(off["import_try"].values())
    on_try_all = sum(on["import_try"].values())
    off_sm_all = sum(off["import_short_money"].values())
    on_sm_all = sum(on["import_short_money"].values())
    off_sa_all = sum(off["import_short_any"].values())
    on_sa_all = sum(on["import_short_any"].values())

    lines = [
        "## W-203（C13）海外の商人の為替連動 A/B 計測サマリー（(b) 方式）",
        "",
        f"- 完了ペア数: **{len(pairs)}/{len(expected_pair_keys)}**"
        f"（OFF {off['runs']} 本 / ON {on['runs']} 本、"
        f"summary 完備ペア: **{len(complete_life_pairs)}/{len(expected_pair_keys)}**"
        + (f"、予定外除外ラン: {len(ignored_runs)} 本" if ignored_runs else "")
        + "）",
        "",
        "| 指標 | 切（OFF） | 入（ON） | 比・差 |",
        "|---|---:|---:|---:|",
        f"| 効果① ON 提示単価不一致 / 検証数 | — | "
        f"{on['quote_mismatch']} / {_f(on['quote_checked'])} | — |",
        f"| 効果① ON 実約定単価・代金不一致 / 検証数（為替実効反映） | — | "
        f"{on['trade_mismatch']} / {_f(on['trade_checked'])} "
        f"(hits={_f(on['fx_effect_hits'])}: price={_f(on['fx_effect_price_hits'])}, "
        f"gap={_f(on['fx_effect_gap_hits'])}, fill_chg={_f(on['fx_effect_fill_changed'])}, "
        f"unverified={_f(on['fx_effect_unverified'])}) | — |",
        f"| 効果② ON 為替不変×CPI変動時単価変動 / 検証数 | — | "
        f"{on['cpi_mismatch']} / {_f(on['cpi_checked'])} "
        f"(skip_param={_f(on['cpi_skipped_param_change'])}) | — |",
        f"| 銀行自己資本<0（件数 / 不足額） | "
        f"{_f(off['cap_neg_turns'])} / {_f(off['cap_def_sum'])} | "
        f"{_f(on['cap_neg_turns'])} / {_f(on['cap_def_sum'])} | "
        f"{_ratio_str(off['cap_neg_turns'], on['cap_neg_turns'])} / "
        f"{_ratio_str(off['cap_def_sum'], on['cap_def_sum'])} |",
        f"| 銀行規制未満（件数 / 不足額） | "
        f"{_f(off['under_reg_turns'])} / {_f(off['under_reg_def_sum'])} | "
        f"{_f(on['under_reg_turns'])} / {_f(on['under_reg_def_sum'])} | "
        f"{_ratio_str(off['under_reg_turns'], on['under_reg_turns'])} / "
        f"{_ratio_str(off['under_reg_def_sum'], on['under_reg_def_sum'])} |",
        f"| 銀行破綻（累計） | {_f(off['bank_failures'])} | {_f(on['bank_failures'])} | "
        f"{_ratio_str(off['bank_failures'], on['bank_failures'])} |",
        f"| T1〜T72 早期不払い（件数 / 損失額） | "
        f"{_f(off['early_def_events'])} / {_f(off['early_def_lost'])} | "
        f"{_f(on['early_def_events'])} / {_f(on['early_def_lost'])} | "
        f"{on['early_def_events'] - off['early_def_events']:+d} |",
        f"| 商社・海運業倒産（累計） | {_f(off['trade_fac_failures'])} | "
        f"{_f(on['trade_fac_failures'])} | "
        f"{on['trade_fac_failures'] - off['trade_fac_failures']:+d} |",
        f"| 低インフレ高債務島 S_jp (n={jp_islands_n}) 不払い / 銀行破綻 / CPI島比中央値 | "
        f"{jp_off_def} / {jp_off_bf} | {jp_on_def} / {jp_on_bf} | {_fp(jp_cpi_med)} |",
        f"| 品切れ（島×財×T） | {_f(off['short'])} | {_f(on['short'])} | "
        f"{_ratio_str(off['short'], on['short'])} |",
        f"| `stockout` 崩れ（gate） | {_f(off_stockout)} | {_f(on_stockout)} | "
        f"{_ratio_str(off_stockout, on_stockout)} |",
        f"| `firm_cascade` 崩れ（gate） | {_f(off_fc)} | {_f(on_fc)} | {on_fc - off_fc:+d} |",
        f"| W-320 小売倒産（bankrupt / all） | "
        f"{off['retail_bankrupt']} / {off['retail_failures']} | "
        f"{on['retail_bankrupt']} / {on['retail_failures']} | "
        f"{on['retail_bankrupt'] - off['retail_bankrupt']:+d} |",
        f"| 崩れ総計（gate） | {_f(off['collapse_total'])} | {_f(on['collapse_total'])} | "
        f"{on['collapse_total'] - off['collapse_total']:+d} |",
        f"| 為替張り付き率（>=95% band） | "
        f"{off_stick_rate:.4f} ({_f(off['stick_hits'])}/{_f(off['stick_obs'])}) | "
        f"{on_stick_rate:.4f} ({_f(on['stick_hits'])}/{_f(on['stick_obs'])}) | "
        f"{on_stick_rate - off_stick_rate:+.4f} |",
        f"| 終盤100T 外貨保有（OFF>0島比中央値 n={len(fx_hold_ratios)} / 合計比） | "
        f"{_f(fx_hold_off_sum)} | {_f(fx_hold_on_sum)} | "
        f"{_fp(fx_hold_med)} / {_fp(fx_hold_sum_ratio)} |",
        f"| 終盤100T 外貨保有 OFF=0 島別記（0→0 / 0→正 / 0→正ON計） | "
        f"— | {fx_zero_to_zero}島 / {fx_zero_to_pos}島 | {_f(fx_zero_to_pos_on_sum)} |",
        f"| 商人取引総額（輸入 / 輸出 / 計画補助） | "
        f"{_f(off['merchant_paid'])} / {_f(off['merchant_sold'])} / "
        f"{_f(off['merchant_gap'])} | "
        f"{_f(on['merchant_paid'])} / {_f(on['merchant_sold'])} / "
        f"{_f(on['merchant_gap'])} | — |",
        f"| 外貨不足輸入不成立率（money / any） | "
        f"{(off_sm_all / off_try_all if off_try_all else 0):.4f} / "
        f"{(off_sa_all / off_try_all if off_try_all else 0):.4f} (n={_f(off_try_all)}) | "
        f"{(on_sm_all / on_try_all if on_try_all else 0):.4f} / "
        f"{(on_sa_all / on_try_all if on_try_all else 0):.4f} (n={_f(on_try_all)}) | — |",
        f"| 中銀国債>120ヶ月GDP（参考） | {_f(off['cb_heavy'])} (peak {off['cb_peak']:.1f}) | "
        f"{_f(on['cb_heavy'])} (peak {on['cb_peak']:.1f}) | "
        f"{on['cb_heavy'] - off['cb_heavy']:+d} |",
        "",
        f"- 実質 GDP（入÷切 島中央値, n={len(isl_real_ratios)}）: **{_fp(real_gdp_med)}**",
        f"- 最終人口（入÷切 組中央値, n={len(pop_ratios)}）: **{_fp(pop_med)}**",
        "",
        "### 効果①・②の窓別内訳（ON 群、通常 1〜240T 縮小前後＋緊急食料商人別計上）",
        "",
        "| 区分 | 提示単価不一致 / 検証数 | 約定不一致 / 検証数 | "
        "為替実効反映 (price/gap/fill_chg/unverified) | CPI 遮断不一致 / 検証数 |",
        "|---|---:|---:|---:|---:|",
    ]
    for wk, label in WINDOWS:
        pe_w = on["pe_by_window"].get(wk, _empty_pe_bucket())
        cw = on["cpi_by_window"].get(wk, {"checked": 0, "mismatch": 0})
        lines.append(
            f"| {label} | {pe_w['quote_mismatch']} / {_f(pe_w['quote_checked'])} | "
            f"{pe_w['trade_mismatch']} / {_f(pe_w['trade_checked'])} | "
            f"{_f(pe_w['fx_effect_hits'])} "
            f"({_f(pe_w['fx_effect_price_hits'])}/{_f(pe_w['fx_effect_gap_hits'])}/"
            f"{_f(pe_w['fx_effect_fill_changed'])}/{_f(pe_w['fx_effect_unverified'])}) | "
            f"{cw['mismatch']} / {_f(cw['checked'])} |"
        )

    lines.extend(
        [
            "",
            "### 共通参考指標 3 点（体制別・OFF→ON、12T＝年率換算）",
            "",
            "| 集計範囲 / 体制 | 総債務÷年GDP (全T平均) | 最終総債務÷年GDP | "
            "市中利払い÷税収 | 12T実効金利 / 名目GDP成長率 (差) | 実効金利>成長率 割合 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for scope_key, scope_label in (("post_151", "T>=151"), ("all", "全期間")):
        off_map = off[f"ref_{'post' if scope_key == 'post_151' else 'all'}"]
        on_map = on[f"ref_{'post' if scope_key == 'post_151' else 'all'}"]
        regimes = sorted(set(off_map) | set(on_map))
        for reg in [*regimes, "_total"]:
            if reg == "_total":

                def _sum_arm(mp: dict[str, dict[str, Any]]) -> dict[str, float]:
                    t = _empty_ref_bucket()
                    for rv in mp.values():
                        for k in t:
                            t[k] += rv.get(k, 0)
                    return t

                ro, rn = _sum_arm(off_map), _sum_arm(on_map)
                rlabel = f"{scope_label} / 全体"
            else:
                ro = off_map.get(reg, _empty_ref_bucket())
                rn = on_map.get(reg, _empty_ref_bucket())
                rlabel = f"{scope_label} / `{reg}`"

            def _fmt_ref(rb: dict[str, Any]) -> tuple[str, str, str, str, str]:
                d_ratio = rb["debt_sum"] / rb["ann_gdp_sum"] if rb["ann_gdp_sum"] > 0 else None
                ld_ratio = (
                    rb["last_debt_sum"] / rb["last_ann_gdp_sum"]
                    if rb["last_ann_gdp_sum"] > 0
                    else None
                )
                it_ratio = rb["mint_sum"] / rb["tax_sum"] if rb["tax_sum"] > 0 else None
                if rb["rg_obs"] > 0:
                    reff = rb["r_eff_sum"] / rb["rg_obs"]
                    gnom = rb["g_nom_sum"] / rb["rg_obs"]
                    spr = rb["spread_sum"] / rb["rg_obs"]
                    rg_str = f"{reff:.3f} / {gnom:.3f} ({spr:+.3f})"
                    ex_str = (
                        f"{rb['rg_exceed'] / rb['rg_obs']:.3f} ({rb['rg_exceed']}/{rb['rg_obs']})"
                    )
                else:
                    rg_str = "—"
                    ex_str = "—"
                return _fp(d_ratio), _fp(ld_ratio), _fp(it_ratio), rg_str, ex_str

            o1, o2, o3, o4, o5 = _fmt_ref(ro)
            n1, n2, n3, n4, n5 = _fmt_ref(rn)
            lines.append(
                f"| {rlabel} | {o1}→{n1} | {o2}→{n2} | {o3}→{n3} | {o4} → {n4} | {o5}→{n5} |"
            )

    lines.extend(
        [
            "",
            "### 参考観測: 品目別輸出入量・外貨不足不成立率（数量は milli 値、試行は件数）",
            "",
            "| 品目 | 商人輸入 (OFF→ON) | 商人輸出 (OFF→ON) | "
            "圏契約輸入 (OFF→ON) | 圏契約輸出 (OFF→ON) | 外貨不足率 money+prio (OFF→ON) |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for g in all_goods:
        o_try = off["import_try"].get(g, 0)
        n_try = on["import_try"].get(g, 0)
        o_rate = f"{off['import_short_any'].get(g, 0) / o_try:.3f}" if o_try else "—"
        n_rate = f"{on['import_short_any'].get(g, 0) / n_try:.3f}" if n_try else "—"
        m_imp = (
            f"{_f(off['merchant_import_qty'].get(g, 0))}→{_f(on['merchant_import_qty'].get(g, 0))}"
        )
        m_exp = (
            f"{_f(off['merchant_export_qty'].get(g, 0))}→{_f(on['merchant_export_qty'].get(g, 0))}"
        )
        b_imp = f"{_f(off['bloc_import_qty'].get(g, 0))}→{_f(on['bloc_import_qty'].get(g, 0))}"
        b_exp = f"{_f(off['bloc_export_qty'].get(g, 0))}→{_f(on['bloc_export_qty'].get(g, 0))}"
        lines.append(
            f"| `{g}` | {m_imp} | {m_exp} | {b_imp} | {b_exp} | "
            f"{o_rate}→{n_rate} ({o_try}→{n_try}) |"
        )

    result = [
        {
            "id": "w203-price-exact",
            "verdict": _verdict(price_ok),
            "note": (
                f"quote_mismatch={on['quote_mismatch']}/{on['quote_checked']}, "
                f"trade_mismatch={on['trade_mismatch']}/{on['trade_checked']}, "
                f"fx_effect_hits={on['fx_effect_hits']} "
                f"(price={on['fx_effect_price_hits']}, "
                f"gap={on['fx_effect_gap_hits']}, "
                f"fill_changed={on['fx_effect_fill_changed']}, "
                f"unverified={on['fx_effect_unverified']})"
            ),
        },
        {
            "id": "w203-cpi-decoupled",
            "verdict": _verdict(cpi_ok),
            "note": (
                f"mismatch={on['cpi_mismatch']}/{on['cpi_checked']}, "
                f"skipped_param={on['cpi_skipped_param_change']}"
            ),
        },
        {
            "id": "w203-bank-capital",
            "verdict": _verdict(cap_ok),
            "note": (
                f"cap<0={off['cap_neg_turns']}->{on['cap_neg_turns']}, "
                f"cap_def={off['cap_def_sum']:.0f}->{on['cap_def_sum']:.0f}, "
                f"under_reg={off['under_reg_turns']}->{on['under_reg_turns']}, "
                f"bank_fail={off['bank_failures']}->{on['bank_failures']}"
            ),
        },
        {
            "id": "w203-early-default",
            "verdict": _verdict(early_ok),
            "note": (
                f"early_def={off['early_def_events']}->{on['early_def_events']}, "
                f"lost={off['early_def_lost']}->{on['early_def_lost']}, "
                f"trade_fac_fail={off['trade_fac_failures']}->"
                f"{on['trade_fac_failures']} (lim={trade_fac_lim})"
            ),
        },
        {
            "id": "w203-japan-type",
            "verdict": _verdict(jp_ok),
            "note": (
                f"n={jp_islands_n}, defaults={jp_off_def}->{jp_on_def}, "
                f"bank_fail={jp_off_bf}->{jp_on_bf}, cpi_med_ratio={_fp(jp_cpi_med)}"
            ),
        },
        {
            "id": "w203-life-retail",
            "verdict": _verdict(life_ok),
            "note": (
                f"summary_pairs={len(complete_life_pairs)}/{len(expected_pair_keys)}, "
                + (f"ignored_runs={len(ignored_runs)}, " if ignored_runs else "")
                + f"stockout={off_stockout}->{on_stockout}, "
                f"short={off['short']}->{on['short']}, "
                f"real_gdp={_fp(real_gdp_med)}, pop={_fp(pop_med)}, "
                f"fc={off_fc}->{on_fc}, "
                f"retail={off['retail_bankrupt']}->{on['retail_bankrupt']}, "
                f"collapse={off['collapse_total']}->{on['collapse_total']}"
            ),
        },
        {
            "id": "w203-fx-stability",
            "verdict": _verdict(fx_ok),
            "note": (
                f"stick_rate={off_stick_rate:.4f}->{on_stick_rate:.4f}, "
                f"fx_hold_med={_fp(fx_hold_med)} (n={len(fx_hold_ratios)}), "
                f"fx_hold_sum_ratio={_fp(fx_hold_sum_ratio)}, "
                f"off_zero(0->0={fx_zero_to_zero},0->pos={fx_zero_to_pos},"
                f"on_sum={fx_zero_to_pos_on_sum:.0f})"
            ),
        },
    ]

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": result}, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
