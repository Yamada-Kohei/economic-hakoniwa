"""W-313（ST-8）国債の自動発行の満期分散スイッチ（bonds.diversified_auto_terms.enabled）
の切／入 A/B 計測プローブ。

simulate を --gate --out つきで回し、config の raw を実行時に切り替えて <name>.w313.json を出力する。
Codex 指摘（#8861）を踏まえ、12 ターン満期比率・単発最大借り換え額には _make_up（bonds_backstop）
および _roll_central_bank（bonds_rolled）を含む全発行・全残存国債を算入する。

使い方:
    python w313_probe.py --arm off|on --scenario plan --seed 17 --turns 1200 --name w313-off-long-plan-s17
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy import banks, debt, retail
from hakoniwa_core.economy.debt import annual_gdp

EVERY = 10
START = 151
EARLY_END = 72
LONG_RUN = 3
ARMS = {"off": False, "on": True}
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
RETAIL_BANKRUPT_KINDS = ("facility_bankrupt", "foreclosure_demolished")
ROLLOVER_LOG_KINDS = {
    "bonds_refinanced",
    "bonds_refinanced_closed",
    "bonds_backstop",
    "bonds_rolled",
    "bonds_rolled_any",
}
REDEEM_LOG_KINDS = {
    "bonds_redeemed",
    "bonds_redeemed_any",
}
ISSUE_LOG_KINDS = ROLLOVER_LOG_KINDS | {"bonds_issued", "bonds_issued_closed"}


def _retail_facility_kinds(defs: Any, config: Any) -> set[str]:
    good = retail.good_of(config)
    kinds: set[str] = set()
    for kind, spec in defs.facilities.items():
        for recipe in (spec.get("recipes") or {}).values():
            if good in (recipe.get("outputs") or {}):
                kinds.add(kind)
                break
    return kinds


def _rows(world: Any) -> list[dict[str, Any]]:
    groups: dict[str, list[Any]] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row: dict[str, Any] = {
            "turn": world.turn,
            "regime": regime,
            "islands": len(islands),
            "population": 0,
            "gdp": 0.0,
            "real_gdp": 0.0,
            "cpi_sum": 0.0,
            "island_real": {},
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            if cpi:
                row["island_real"][str(island.id)] = gdp * 100.0 / cpi
            row["cpi_sum"] += cpi
        out.append(row)
    return out


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    enabled = ARMS[arm]
    rest: list[str] = []
    skip = False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)

    original = simulate.load_game
    rows: list[dict[str, Any]] = []
    short = {"turns": Counter(), "long_turns": Counter()}
    gdp_watch = {"island_turns": 0, "negative": 0, "cb_heavy": 0, "cb_peak": 0.0}
    islands_metrics: dict[str, dict[str, Any]] = {}
    banking = {
        "active_bank_turns": 0,
        "capital_negative_turns": 0,
        "capital_deficit_sum": 0.0,
        "under_regulatory_turns": 0,
        "under_regulatory_deficit_sum": 0.0,
        "bank_failures_total": 0,
    }
    defaults = {
        "early_default_events": 0,
        "early_default_lost": 0,
        "total_default_events": 0,
        "total_default_lost": 0,
    }
    japan_type = {
        "turns": 0,
        "default_events": 0,
        "bank_failures": 0,
        "islands": set(),
    }
    retail_stats = {
        "failures_all": 0,
        "bankrupt_only": 0,
        "all_facility_failures": 0,
    }

    def load_game(path=None):
        game = original(path)
        game.config.raw.setdefault("bonds", {}).setdefault("diversified_auto_terms", {})[
            "enabled"
        ] = enabled
        config = game.config
        reg_ratio = float(config.get("banking.regulatory_ratio"))
        retail_kinds = _retail_facility_kinds(game.defs, config)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn

            for island in world.islands.values():
                if not island.has_economy:
                    continue
                iid = str(island.id)
                regime = island.regime.get("economy", "?")
                s = island.stats
                gdp_m = float(s.get("gdp", 0) or 0)
                gdp_y = float(annual_gdp(island.economy) or 0)
                cb_bonds = float(s.get("bonds.central_bank", 0) or 0)
                tot_debt = float(s.get("debt", 0) or 0)
                infl = float(s.get("inflation", 0) or 0)
                debt_ratio = float(s.get("debt_ratio", 0) or 0)
                cb_share = (cb_bonds / tot_debt) if tot_debt > 0 else 0.0

                rec = islands_metrics.setdefault(
                    iid,
                    {
                        "regime": regime,
                        "due12_ratio_sum": 0.0,
                        "due12_ratio_n": 0,
                        "max_rollover_to_gdp": 0.0,
                        "max_redeemed_to_gdp": 0.0,
                        "max_gross_issue_to_gdp": 0.0,
                    },
                )

                # --- 狙った効果（12 ターン満期比率・単発最大借り換え額 / 年間 GDP） ---
                if t >= 13:
                    total_face = 0
                    due_12t_face = 0
                    for b in island.bonds:
                        face = debt.outstanding(island, b)
                        if face <= 0:
                            continue
                        total_face += face
                        if debt.remaining(b, t) <= 12:
                            due_12t_face += face
                    if total_face > 0:
                        rec["due12_ratio_sum"] += due_12t_face / total_face
                        rec["due12_ratio_n"] += 1

                rollover_amt = 0
                redeemed_amt = 0
                gross_issue_amt = 0
                turn_defaults = 0
                turn_bank_failures = 0

                by_policy = (
                    island.policy.bond_unsold == "underwrite"
                    and not island.policy.cb_independent
                )
                prev_entry = None
                for entry in island.log:
                    k = entry.kind
                    args = entry.args or {}
                    skip_dup_backstop = False
                    if not by_policy and k == "bonds_backstop" and prev_entry is not None:
                        pk = prev_entry.kind
                        pargs = prev_entry.args or {}
                        if (
                            pk in ("bonds_refinanced", "bonds_refinanced_closed")
                            and pargs.get("term") == args.get("term")
                            and int(pargs.get("central_bank", 0) or 0) == int(args.get("amount", 0) or 0)
                        ):
                            skip_dup_backstop = True
                    if k in ROLLOVER_LOG_KINDS and not skip_dup_backstop:
                        rollover_amt += int(args.get("amount", 0) or 0)
                    if k in REDEEM_LOG_KINDS:
                        redeemed_amt += int(args.get("amount", 0) or 0)
                    if k in ISSUE_LOG_KINDS and not skip_dup_backstop:
                        gross_issue_amt += int(args.get("amount", 0) or 0)
                    prev_entry = entry
                    if k in ("bond_default", "bond_default_ordered"):
                        lost = int(args.get("amount", 0) or 0)
                        turn_defaults += 1
                        defaults["total_default_events"] += 1
                        defaults["total_default_lost"] += lost
                        if t <= EARLY_END:
                            defaults["early_default_events"] += 1
                            defaults["early_default_lost"] += lost
                    if k in FAIL_KINDS:
                        retail_stats["all_facility_failures"] += 1
                        if args.get("facility") in retail_kinds:
                            retail_stats["failures_all"] += 1
                            if k in RETAIL_BANKRUPT_KINDS:
                                retail_stats["bankrupt_only"] += 1

                if t >= 13 and gdp_y > 0:
                    rec["max_rollover_to_gdp"] = max(
                        rec["max_rollover_to_gdp"], rollover_amt / gdp_y
                    )
                    rec["max_redeemed_to_gdp"] = max(
                        rec["max_redeemed_to_gdp"], redeemed_amt / gdp_y
                    )
                    rec["max_gross_issue_to_gdp"] = max(
                        rec["max_gross_issue_to_gdp"], gross_issue_amt / gdp_y
                    )

                # --- 安全線 ①: 銀行資本割れ・破綻（capital_ratio の分母 = loans_of に合わせる） ---
                for bank in banks.bank_list(island):
                    f = banks.facility_of(island, bank)
                    if f is None:
                        continue
                    failed_turn = f.economy.get("failed")
                    if failed_turn is None:
                        banking["active_bank_turns"] += 1
                        nw = banks.net_worth(island, config, bank, t)
                        loans = banks.loans_of(island, bank)
                        if nw < 0:
                            banking["capital_negative_turns"] += 1
                            banking["capital_deficit_sum"] += float(-nw)
                        if loans > 0:
                            req_cap = reg_ratio * loans
                            if nw < req_cap:
                                banking["under_regulatory_turns"] += 1
                                banking["under_regulatory_deficit_sum"] += float(req_cap - nw)
                        elif nw < 0:
                            banking["under_regulatory_turns"] += 1
                            banking["under_regulatory_deficit_sum"] += float(-nw)
                    elif failed_turn == t:
                        banking["bank_failures_total"] += 1
                        turn_bank_failures += 1

                # --- 安全線 ③: 低インフレ・高債務（日本型） ---
                if t >= START and infl < 0.03 and (
                    (debt_ratio >= 1.5 and cb_share >= 0.30)
                    or (gdp_m > 0 and cb_bonds >= 12.0 * gdp_m)
                ):
                    japan_type["turns"] += 1
                    japan_type["default_events"] += turn_defaults
                    japan_type["bank_failures"] += turn_bank_failures
                    japan_type["islands"].add(iid)

                # --- 安全線 ④: 品切れ・参考指標 ---
                found = island.economy.ext.get("shortage", {}) or {}
                for good, n_short in found.items():
                    short["turns"][good] += 1
                    if n_short >= LONG_RUN:
                        short["long_turns"][good] += 1

                if t >= START:
                    gdp_watch["island_turns"] += 1
                    if gdp_m < 0:
                        gdp_watch["negative"] += 1
                    if gdp_m > 0:
                        ratio_m = cb_bonds / gdp_m
                        gdp_watch["cb_peak"] = max(gdp_watch["cb_peak"], ratio_m)
                        if cb_bonds > 120.0 * gdp_m:
                            gdp_watch["cb_heavy"] += 1

            if t % EVERY == 0:
                rows.extend(_rows(world))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])

    islands_summary = {
        iid: {
            "regime": rec["regime"],
            "due12_ratio_mean": (
                rec["due12_ratio_sum"] / rec["due12_ratio_n"] if rec["due12_ratio_n"] > 0 else None
            ),
            "due12_ratio_n": rec["due12_ratio_n"],
            "max_rollover_to_gdp": rec["max_rollover_to_gdp"],
            "max_redeemed_to_gdp": rec["max_redeemed_to_gdp"],
            "max_gross_issue_to_gdp": rec["max_gross_issue_to_gdp"],
        }
        for iid, rec in sorted(islands_metrics.items(), key=lambda kv: int(kv[0]))
    }

    out = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "gdp_watch": gdp_watch,
        "islands": islands_summary,
        "banking": banking,
        "defaults": defaults,
        "japan_type": {
            "turns": japan_type["turns"],
            "default_events": japan_type["default_events"],
            "bank_failures": japan_type["bank_failures"],
            "island_count": len(japan_type["islands"]),
        },
        "retail": retail_stats,
    }
    with open(f"{name}.w313.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
