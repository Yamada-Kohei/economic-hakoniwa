"""Step 0: 現行 main の国債・銀行・為替・預金滞留を 4 軸で数え直す診断プローブ。

w333b-1207（MK-50 入）と同等の `cb_heavy` 指標を含め、以下 4 軸を 1 つの軽量 JSON に出す:
1. 中銀国債 > GDP 120 か月分の体制別・独立有無別・期間別・上位島別分解
2. 国債純増の原因別分解（基礎赤字／市中・中銀利払い／中銀納付／国営出資 BK-13／銀行救済・満期構成）
3. 銀行損益（利子内訳・貸し倒れ・実現損益・評価損益）・利ざや・自己資本割れ・破綻要因分解
4. 開放市場島での外貨壁（輸入の why='money'、為替バンド fx.band 張り付き、外貨準備・スワップ）
   vs 国内預金滞留（預金/年GDP、高インフレ、品切れ）

使い方:
    python step0_bond_diag.py --scenario plan --seed 17 --turns 1200 \
        --name long-plan-s17 --out long-plan-s17.diag.json
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import banks, books, debt, funds
from hakoniwa_core.economy.debt import annual_gdp, market_debt
from hakoniwa_core.state import IslandState
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import traders, traders_of
from hakoniwa_core.units import BASIS

START = 151  # w333_probe.py の cb_heavy / gdp_watch 開始ターン
LONG_SHORTAGE = 3
PERIODS = (
    ("T13-120", 13, 120),
    ("T121-300", 121, 300),
    ("T301-500", 301, 500),
    ("T501-1200", 501, 1200),
)


def _period_of(t: int) -> str | None:
    for label, lo, hi in PERIODS:
        if lo <= t <= hi:
            return label
    return None


def _summarize_samples(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"n": 0, "mean": 0.0, "p90": 0.0, "max": 0.0}
    s = sorted(vals)
    n = len(s)
    idx90 = min(n - 1, int(0.9 * (n - 1)))
    return {
        "n": n,
        "mean": round(sum(s) / n, 6),
        "p90": round(s[idx90], 6),
        "max": round(s[-1], 6),
    }


def _scan_journal(island: IslandState, bank_set: set[str]) -> tuple[dict[str, int], dict[str, int]]:
    """1 島・1 ターンの仕訳から政府キャッシュフローと銀行利子内訳を厳密に集計する。"""
    gov: dict[str, int] = {
        "non_bond_in": 0,
        "bond_issue_cash": 0,
        "cb_payment": 0,
        "bond_interest_market": 0,
        "bond_interest_cb": 0,
        "bond_redemption_market": 0,
        "bond_redemption_cb": 0,
        "state_firm_injection": 0,
        "bank_rescue_cash": 0,
        "primary_out": 0,
    }
    bank_int: dict[str, int] = {
        "bond_interest": 0,
        "reserve_interest": 0,
        "cb_loan_interest": 0,
        "interbank_net": 0,
        "deposit_interest": 0,
        "loan_interest": 0,
    }
    treasury_moves = set(funds.TREASURY_MOVES)
    journal = island.journal
    n = len(journal)
    other_treasury_out = 0
    bank_cap_inj = 0

    for i, e in enumerate(journal):
        kind = e.kind
        amt = e.amount
        debit = e.debit
        credit = e.credit

        # 政府出資（BK-13 国営施設 vs 銀行資本注入）
        if kind == "capital_injection":
            if debit.startswith("gov/equity/fac:"):
                gov["state_firm_injection"] += amt
            elif debit.startswith("gov/equity/bank:"):
                bank_cap_inj += amt
                gov["bank_rescue_cash"] += amt

        # 国庫出入り（TREASURY_MOVES 除く）
        if kind not in treasury_moves:
            if debit == ledger.TREASURY_ACCOUNT:
                if kind == "bond_issue":
                    gov["bond_issue_cash"] += amt
                elif kind == "cb_payment":
                    gov["cb_payment"] += amt
                else:
                    gov["non_bond_in"] += amt
            elif credit == ledger.TREASURY_ACCOUNT:
                if kind == "bond_interest":
                    # _settle(GOV, payee):
                    # CB なら 1 仕訳のみ、bank/nr なら直後に受取仕訳が続く
                    nxt = journal[i + 1] if i + 1 < n else None
                    if (
                        nxt is not None
                        and nxt.kind == "bond_interest"
                        and nxt.amount == amt
                        and (
                            nxt.debit.endswith("/reserve/cb")
                            or nxt.debit.endswith("/nr_deposit/cb")
                        )
                    ):
                        gov["bond_interest_market"] += amt
                        who = nxt.debit.split("/")[0]
                        if who in bank_set:
                            bank_int["bond_interest"] += amt
                    else:
                        gov["bond_interest_cb"] += amt
                elif kind == "bond_redemption":
                    nxt = journal[i + 1] if i + 1 < n else None
                    if (
                        nxt is not None
                        and nxt.kind == "bond_redemption"
                        and nxt.amount == amt
                        and (
                            nxt.debit.endswith("/reserve/cb")
                            or nxt.debit.endswith("/nr_deposit/cb")
                        )
                    ):
                        gov["bond_redemption_market"] += amt
                    else:
                        gov["bond_redemption_cb"] += amt
                elif kind in ("deposit_insurance", "bank_bailout"):
                    gov["bank_rescue_cash"] += amt
                else:
                    other_treasury_out += amt

        # 銀行の準備預金利子・CB借入利子・銀行間利子
        if kind == "interest_reserve" and debit.endswith("/reserve/cb"):
            who = debit.split("/")[0]
            if who in bank_set:
                bank_int["reserve_interest"] += amt
        elif kind == "interest_cb_loan" and credit.endswith("/reserve/cb"):
            who = credit.split("/")[0]
            if who in bank_set:
                bank_int["cb_loan_interest"] += amt
        elif (
            kind == "interest_interbank"
            and debit.endswith("/reserve/cb")
            and credit.endswith("/reserve/cb")
        ):
            lender = debit.split("/")[0]
            borrower = credit.split("/")[0]
            if lender in bank_set:
                bank_int["interbank_net"] += amt
            if borrower in bank_set:
                bank_int["interbank_net"] -= amt
        elif kind == "interest_deposit" and credit.endswith("/issued/deposit"):
            # ledger.pay(bank, holder): 同一行なら 1 仕訳、他行決済なら直後に reserve/cb 仕訳
            payer_bank = credit.split("/")[0]
            if i + 1 < n:
                nxt = journal[i + 1]
                if (
                    nxt.kind == "interest_deposit"
                    and nxt.debit.endswith("/reserve/cb")
                    and nxt.credit.endswith("/reserve/cb")
                ):
                    payer_bank = nxt.credit.split("/")[0]
            if payer_bank in bank_set:
                bank_int["deposit_interest"] += amt
        elif kind == "interest_loan":
            if debit.startswith("bank:") and "/loan:" in debit:
                # 未払い利息の元本組入れ
                lender = debit.split("/")[0]
                if lender in bank_set:
                    bank_int["loan_interest"] += amt
            elif (
                credit.endswith("/deposit/" + credit.split("/")[2])
                if "/deposit/" in credit
                else False
            ):
                # 借り手が預金払い -> debit は lender/issued/deposit か
                # 直後の lender/reserve/cb
                lender = None
                if debit.endswith("/issued/deposit"):
                    lender = debit.split("/")[0]
                    if i + 1 < n:
                        nxt = journal[i + 1]
                        if (
                            nxt.kind == "interest_loan"
                            and nxt.debit.endswith("/reserve/cb")
                            and nxt.credit.endswith("/reserve/cb")
                        ):
                            lender = nxt.debit.split("/")[0]
                elif debit.endswith("/reserve/cb"):
                    lender = debit.split("/")[0]
                if lender in bank_set:
                    bank_int["loan_interest"] += amt
            elif debit.endswith("/reserve/cb") and credit == ledger.TREASURY_ACCOUNT:
                pass

    # other_treasury_out には state_firm_injection と bank_cap_inj の資金支払分も含まれる
    gov["primary_out"] = max(0, other_treasury_out - gov["state_firm_injection"] - bank_cap_inj)
    return gov, bank_int


def _parse_args(argv: list[str]) -> tuple[str | None, str | None, str | None, list[str]]:
    out_path: str | None = None
    gate_out: str | None = None
    run_name: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out" and i + 1 < len(argv):
            out_path = argv[i + 1]
            i += 2
        elif a == "--gate-out" and i + 1 < len(argv):
            gate_out = argv[i + 1]
            i += 2
        elif a == "--name" and i + 1 < len(argv):
            run_name = argv[i + 1]
            i += 2
        else:
            rest.append(a)
            i += 1
    return out_path, gate_out, run_name, rest


def main(argv: list[str]) -> int:
    out_path, gate_out, run_name, rest = _parse_args(argv)
    if out_path is None:
        if run_name:
            out_path = f"{run_name}.diag.json"
        else:
            out_path = "step0.diag.json"
    if gate_out is None and run_name:
        gate_out = f"{run_name}.json"

    original = simulate.load_game
    state: dict[str, Any] = {
        "total_turns": 0,
        "cb_watch_151": {"island_turns": 0, "cb_heavy": 0, "cb_peak": 0.0, "negative": 0},
        "cb_watch_all": {"island_turns": 0, "cb_heavy": 0, "cb_peak": 0.0},
        "by_regime_heavy_151": defaultdict(
            lambda: {"island_turns": 0, "cb_heavy": 0, "cb_peak": 0.0}
        ),
        "by_indep_heavy_151": defaultdict(
            lambda: {"island_turns": 0, "cb_heavy": 0, "cb_peak": 0.0}
        ),
        "period_ratios": defaultdict(lambda: defaultdict(list)),
        "islands_meta": {},
        "island_heavy": {},
        "axis2_regime": defaultdict(Counter),
        "axis2_top_islands": defaultdict(Counter),
        "maturity_snapshots": {},
        "axis3_regime": defaultdict(Counter),
        "axis3_rates": defaultdict(lambda: defaultdict(list)),
        "axis3_failure_causes": [],
        "axis4_regime": defaultdict(Counter),
        "axis4_samples": defaultdict(lambda: defaultdict(list)),
        "axis4_why": defaultdict(Counter),
        "prev_fx": {},
    }

    def load_game(path=None):
        game = original(path)
        config = game.config
        reg_ratio = float(config.get("banking.regulatory_ratio"))
        fx_band = float(config.get("fx.band"))
        term_names = {v["turns"]: k for k, v in game.defs.bond_terms().items()}
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            state["total_turns"] = t
            period = _period_of(t)
            snapshot_now = t in (12, 60, 120, 300, 500, 1200)

            for island in world.islands.values():
                if not island.has_economy:
                    continue
                iid = island.id
                s = island.stats
                regime = island.regime.get("economy", "?")
                indep = bool(island.policy.cb_independent)
                indep_key = "indep" if indep else "dep"
                state["islands_meta"][iid] = regime

                gdp_m = float(s.get("gdp", 0) or 0)
                gdp_y = float(annual_gdp(island.economy) or 0)
                cb_bonds = float(s.get("bonds.central_bank", 0) or 0)
                tot_debt = float(s.get("debt", 0) or 0)
                mkt_debt = float(market_debt(island))
                cpi = float(s.get("cpi", 0) or 0)
                infl = float(s.get("inflation", 0) or 0)

                # --- 軸① ---
                if t >= START:
                    state["cb_watch_151"]["island_turns"] += 1
                    state["by_regime_heavy_151"][regime]["island_turns"] += 1
                    state["by_indep_heavy_151"][indep_key]["island_turns"] += 1
                    if gdp_m < 0:
                        state["cb_watch_151"]["negative"] += 1
                    if gdp_m > 0:
                        ratio_m = cb_bonds / gdp_m
                        state["cb_watch_151"]["cb_peak"] = max(
                            state["cb_watch_151"]["cb_peak"], ratio_m
                        )
                        state["by_regime_heavy_151"][regime]["cb_peak"] = max(
                            state["by_regime_heavy_151"][regime]["cb_peak"], ratio_m
                        )
                        state["by_indep_heavy_151"][indep_key]["cb_peak"] = max(
                            state["by_indep_heavy_151"][indep_key]["cb_peak"], ratio_m
                        )
                        if cb_bonds > 120.0 * gdp_m:
                            state["cb_watch_151"]["cb_heavy"] += 1
                            state["by_regime_heavy_151"][regime]["cb_heavy"] += 1
                            state["by_indep_heavy_151"][indep_key]["cb_heavy"] += 1

                state["cb_watch_all"]["island_turns"] += 1
                if gdp_m > 0:
                    ratio_m = cb_bonds / gdp_m
                    state["cb_watch_all"]["cb_peak"] = max(
                        state["cb_watch_all"]["cb_peak"], ratio_m
                    )
                    if cb_bonds > 120.0 * gdp_m:
                        state["cb_watch_all"]["cb_heavy"] += 1

                rec = state["island_heavy"].get(iid)
                if rec is None:
                    rec = {
                        "island": iid,
                        "regime": regime,
                        "cb_independent_first_turn": t if indep else None,
                        "cb_independent_last": indep,
                        "first_heavy_turn": None,
                        "heavy_turns_151": 0,
                        "heavy_turns_all": 0,
                        "peak_turn": t,
                        "peak_cb_to_gdp": 0.0,
                        "final_cb_to_gdp": 0.0,
                        "final_cpi": cpi,
                        "final_debt_ratio": 0.0,
                        "final_cb_share": 0.0,
                        "final_total_debt": tot_debt,
                        "final_cb_bonds": cb_bonds,
                        "final_annual_gdp": gdp_y,
                    }
                    state["island_heavy"][iid] = rec
                else:
                    if indep and rec["cb_independent_first_turn"] is None:
                        rec["cb_independent_first_turn"] = t
                    rec["cb_independent_last"] = indep

                if gdp_m > 0:
                    ratio_m = cb_bonds / gdp_m
                    if ratio_m > rec["peak_cb_to_gdp"]:
                        rec["peak_cb_to_gdp"] = ratio_m
                        rec["peak_turn"] = t
                    if cb_bonds > 120.0 * gdp_m:
                        rec["heavy_turns_all"] += 1
                        if t >= START:
                            rec["heavy_turns_151"] += 1
                            if rec["first_heavy_turn"] is None:
                                rec["first_heavy_turn"] = t
                    rec["final_cb_to_gdp"] = ratio_m
                rec["final_cpi"] = cpi
                rec["final_debt_ratio"] = float(s.get("debt_ratio", 0) or 0)
                rec["final_cb_share"] = (cb_bonds / tot_debt) if tot_debt > 0 else 0.0
                rec["final_total_debt"] = tot_debt
                rec["final_cb_bonds"] = cb_bonds
                rec["final_annual_gdp"] = gdp_y

                if period is not None and gdp_y > 0:
                    pr = state["period_ratios"][f"{regime}:{period}"]
                    pr["cb_to_annual_gdp"].append(cb_bonds / gdp_y)
                    pr["debt_to_annual_gdp"].append(tot_debt / gdp_y)
                    pr["market_to_annual_gdp"].append(mkt_debt / gdp_y)

                # --- 軸② & 軸③ (仕訳スキャン) ---
                bank_entities = banks.bank_list(island)
                bank_set = set(bank_entities)
                gov_cf, bank_int = _scan_journal(island, bank_set)
                a2 = state["axis2_regime"][regime]
                for k, v in gov_cf.items():
                    a2[k] += v
                    state["axis2_top_islands"][iid][k] += v
                a2["primary_balance"] += gov_cf["non_bond_in"] - gov_cf["primary_out"]
                state["axis2_top_islands"][iid]["primary_balance"] += (
                    gov_cf["non_bond_in"] - gov_cf["primary_out"]
                )
                underwritten = int(island.scratch.get("bond_stats", {}).get("underwritten", 0) or 0)
                a2["bonds_underwritten"] += underwritten
                state["axis2_top_islands"][iid]["bonds_underwritten"] += underwritten
                for entry in island.log:
                    if entry.kind in ("bond_default", "bond_default_ordered"):
                        lost = int(entry.args.get("amount", 0) or 0)
                        a2["bond_default_lost"] += lost
                        state["axis2_top_islands"][iid]["bond_default_lost"] += lost

                if snapshot_now:
                    snap = state["maturity_snapshots"].setdefault(str(t), defaultdict(Counter))
                    sc = snap[regime]
                    for b in island.bonds:
                        face = debt.outstanding(island, b)
                        if face <= 0:
                            continue
                        tname = term_names.get(b.term, f"other_{b.term}")
                        sc[f"face.{tname}"] += face
                        sc["face.total"] += face
                        if debt.remaining(b, t) <= 12:
                            sc["face.due_12t"] += face
                    sc["debt.cb"] += int(cb_bonds)
                    sc["debt.market"] += int(mkt_debt)
                    sc["debt.foreign"] += int(s.get("bonds.foreign", 0) or 0)

                # --- 軸③ (銀行損益・利ざや・資本割れ) ---
                a3 = state["axis3_regime"][regime]
                for k, v in bank_int.items():
                    a3[f"jnl.{k}"] += v
                bank_fac_ids = {banks.bank_number(b): b for b in bank_entities}
                book_by_fac = {
                    b.facility: b.items for b in island.books if b.facility in bank_fac_ids
                }
                for items in book_by_fac.values():
                    for bk in (
                        books.INTEREST,
                        books.WAGES,
                        books.DEPRECIATION,
                        books.WRITE_OFF,
                        books.REALIZED,
                        books.FX_REALIZED,
                        books.VALUATION,
                        books.TAX,
                        books.DIVIDEND,
                        books.PROFIT,
                    ):
                        a3[f"book.{bk}"] += int(items.get(bk, 0) or 0)

                a3r = state["axis3_rates"][regime]
                a3r["policy_rate"].append(island.policy.policy_rate / BASIS)
                a3r["deposit_rate"].append(island.policy.deposit_rate / BASIS)
                loan_bal_sum = 0
                loan_rate_weighted = 0
                for loan in island.loans:
                    bal = banks.outstanding(island, loan)
                    if bal > 0:
                        loan_bal_sum += bal
                        loan_rate_weighted += bal * loan.rate
                if loan_bal_sum > 0:
                    a3r["loan_rate"].append(loan_rate_weighted / loan_bal_sum / BASIS)

                for bank in bank_entities:
                    f = banks.facility_of(island, bank)
                    if f is None:
                        continue
                    failed_turn = f.economy.get("failed")
                    if failed_turn is None:
                        a3["active_bank_turns"] += 1
                        num = banks.bank_number(bank)
                        nw = banks.net_worth(island, config, bank, t)
                        cr = banks.capital_ratio(island, config, bank, t)
                        margin = f.economy.get("margin")
                        if margin is not None:
                            a3r["margin"].append(margin / BASIS)
                        if nw < 0:
                            a3["capital_negative_turns"] += 1
                        if (math.isfinite(cr) and cr < reg_ratio) or (
                            not math.isfinite(cr) and nw < 0
                        ):
                            a3["under_regulatory_turns"] += 1
                    elif failed_turn == t:
                        a3["bank_failures_total"] += 1
                        reason = f.economy.get("failed_reason", "unknown")
                        a3[f"bank_failures_{reason}"] += 1
                        num = banks.bank_number(bank)
                        items = book_by_fac.get(num, {})
                        b_val = banks.bond_value(island, config, bank, t)
                        l_val = banks.loans_of(island, bank)
                        r_val = banks.reserves_of(island, bank)
                        state["axis3_failure_causes"].append(
                            {
                                "turn": t,
                                "island": iid,
                                "regime": regime,
                                "bank": bank,
                                "reason": reason,
                                "net_worth": banks.net_worth(island, config, bank, t),
                                "valuation": int(items.get(books.VALUATION, 0) or 0),
                                "write_off": int(items.get(books.WRITE_OFF, 0) or 0),
                                "profit": int(items.get(books.PROFIT, 0) or 0),
                                "bond_value": b_val,
                                "loans": l_val,
                                "reserves": r_val,
                            }
                        )

                # --- 軸④ (外貨壁 vs 国内預金滞留) ---
                a4 = state["axis4_regime"][regime]
                a4s = state["axis4_samples"][regime]
                a4["island_turns"] += 1
                deposits = float(s.get("money.deposits", 0) or 0)
                hh_dep = float(s.get("layer.general.deposits", 0) or 0) + float(
                    s.get("layer.owners.deposits", 0) or 0
                )
                if gdp_y > 0:
                    a4s["deposits_to_annual_gdp"].append(deposits / gdp_y)
                    a4s["hh_deposits_to_annual_gdp"].append(hh_dep / gdp_y)
                    a4s["fx_reserves_to_annual_gdp"].append(
                        float(s.get("fx.reserves", 0) or 0) / gdp_y
                    )
                    a4s["fx_swap_borrowed_to_annual_gdp"].append(
                        float(s.get("fx.swap.borrowed", 0) or 0) / gdp_y
                    )
                if tot_debt > 0:
                    a4s["foreign_bonds_share"].append(
                        float(s.get("bonds.foreign", 0) or 0) / tot_debt
                    )
                if t > 12:
                    if infl > 0.15:
                        a4["high_infl_15_turns"] += 1
                    if infl > 0.50:
                        a4["high_infl_50_turns"] += 1
                    a4s["cpi_from_13"].append(cpi)
                short_map = island.economy.ext.get("shortage", {}) or {}
                for n_short in short_map.values():
                    a4["shortage_good_turns"] += 1
                    if n_short >= LONG_SHORTAGE:
                        a4["long_shortage_good_turns"] += 1

                for f in traders_of(island, config, t):
                    st = traders.state_of(f)
                    if st.get("bank_wall") == t:
                        a4["trader_bank_wall_turns"] += 1
                    for item in traders.goods_of(f).values():
                        why = item.get("why")
                        if why:
                            state["axis4_why"][regime][why] += 1
                        mwhy = item.get("why_market")
                        if mwhy:
                            state["axis4_why"][regime][f"market:{mwhy}"] += 1

                prev_rates = state["prev_fx"].get(iid)
                cur_rates = dict(fxrates.rates(island))
                if prev_rates is not None:
                    for c_key, new_e in cur_rates.items():
                        old_e = prev_rates.get(c_key)
                        if old_e and old_e > 0:
                            a4["fx_pair_turns"] += 1
                            move = abs(new_e - old_e) / old_e
                            if move >= 0.99 * fx_band:
                                a4["fx_band_hit_turns"] += 1
                                if new_e > old_e:
                                    a4["fx_band_depreciation_hits"] += 1
                                else:
                                    a4["fx_band_appreciation_hits"] += 1
                state["prev_fx"][iid] = cur_rates

            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game

    gate_info: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as tmpdir:
        actual_gate_out = gate_out or str(Path(tmpdir) / "gate.json")
        sim_args = [*rest, "--gate", "--out", actual_gate_out]
        code = simulate.main(sim_args)
        if os.path.exists(actual_gate_out):
            with open(actual_gate_out, encoding="utf-8") as fh:
                gd = json.load(fh)
            gate_info = {
                "collapse_counts": gd.get("collapse", {}).get("counts", {}),
                "early": gd.get("early", {}),
                "windows": {
                    w: {
                        "failures": wd.get("gate", {}).get("failures", 0),
                        "counts": wd.get("counts", {}),
                    }
                    for w, wd in gd.get("windows", {}).items()
                },
            }

    if gate_out and not os.path.exists(gate_out):
        return code or 1

    # 上位重債務・中銀保有島（heavy_turns_151 降順、peak_cb_to_gdp 降順で上位 15 島）
    ranked_islands = sorted(
        state["island_heavy"].values(),
        key=lambda r: (r["heavy_turns_151"], r["heavy_turns_all"], r["peak_cb_to_gdp"]),
        reverse=True,
    )
    top_islands = ranked_islands[:15]
    top_ids = {r["island"] for r in top_islands}

    payload = {
        "args": rest,
        "turns": state["total_turns"],
        "gate": gate_info,
        "axis1_cb_heavy": {
            "cb_watch_151": state["cb_watch_151"],
            "cb_watch_all": state["cb_watch_all"],
            "by_regime_151": dict(state["by_regime_heavy_151"]),
            "by_indep_151": dict(state["by_indep_heavy_151"]),
            "period_ratios": {
                k: {m: _summarize_samples(vs) for m, vs in metrics.items()}
                for k, metrics in sorted(state["period_ratios"].items())
            },
            "top_islands": top_islands,
        },
        "axis2_debt_drivers": {
            "by_regime": {r: dict(c) for r, c in sorted(state["axis2_regime"].items())},
            "top_islands": {
                str(iid): {
                    "regime": state["islands_meta"].get(iid, "?"),
                    **dict(state["axis2_top_islands"][iid]),
                }
                for iid in sorted(top_ids)
            },
            "maturity_snapshots": {
                t: {r: dict(c) for r, c in sorted(by_r.items())}
                for t, by_r in sorted(
                    state["maturity_snapshots"].items(), key=lambda kv: int(kv[0])
                )
            },
        },
        "axis3_banking": {
            "by_regime": {r: dict(c) for r, c in sorted(state["axis3_regime"].items())},
            "rates_by_regime": {
                r: {m: _summarize_samples(vs) for m, vs in metrics.items()}
                for r, metrics in sorted(state["axis3_rates"].items())
            },
            "failure_causes": state["axis3_failure_causes"][:100],
            "failure_causes_total": len(state["axis3_failure_causes"]),
        },
        "axis4_open_fx_vs_deposits": {
            "by_regime": {r: dict(c) for r, c in sorted(state["axis4_regime"].items())},
            "samples_by_regime": {
                r: {m: _summarize_samples(vs) for m, vs in metrics.items()}
                for r, metrics in sorted(state["axis4_samples"].items())
            },
            "trader_why_by_regime": {r: dict(c) for r, c in sorted(state["axis4_why"].items())},
        },
    }
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    return 0 if os.path.exists(out_path) else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
