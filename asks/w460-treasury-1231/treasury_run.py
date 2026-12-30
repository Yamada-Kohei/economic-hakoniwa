"""国庫が国庫直営の施設に払った分を、国庫に残す額に少なく数える直し（台帳 W-460。FS-33 `bonds.inside_once`）を、切と入で比べる。
計算は変えず、game.yaml の値を 1 つ替えるだけ。

数えは w444-planned-1230 の台本（w444_planned_probe.py。--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と
<名前>.w444.json を同じ形で書く。足した数えは <名前>.treasury.json（"体制|期間" ごとの和。額は物価指数で割った物、gdp は年でなく月）:
- cells: 島×ターン
- money: gdp・households（家計の消費）・construction・inventory・warehouse・exports・imports・treasury（国庫。市中銀行の政府の預金を含む）・
  debt（国債の残高）・interest（利払い）・spending（国債を除く支出）・inside（そのうち国庫直営の施設と国の倉庫に払った分）・subsidy（値段の差の補助）
- gap: [GDP の生産の側と支出の側の差が 0 でない島×ターン, 差の一番大きい値]
- arrears: 国（国庫）の賃金の遅配がある島×ターン、arrears_fac: 国営の施設で賃金の遅配がある島×ターン
- works: 公共事業（インフラの工事）が、国庫のお金が足りずに止まっている島×ターン、sites: 国の施設の工事が、同じわけで資材を買えない島×ターン
- hurt: 上の遅配（国か国営の施設）か、工事の止まり（works・sites）の、どちらかがある島×ターン（線 5 の数）
- reserve: "項目|体制|期間" → [見積もりのある島×ターン, 取り置きが見積もり（年の予算の月割りまで）に届かない島×ターン, 足りない割合の和]

    python treasury_run.py --arm on --scenario plan --seed 131 --turns 500 --name w460-on-full-plan-s131
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import arrears, facility_entity, funds
from hakoniwa_core.modules import infrastructure as infra
from hakoniwa_core.state import OWNER_STATE

import w444_planned_probe as probe

SPEND = ("households", "construction", "inventory", "warehouse", "exports", "imports")


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ("off", "on"):
        raise SystemExit("--arm off|on が要る")
    name = argv[argv.index("--name") + 1]
    tables = (
        "cells",
        "money",
        "gap",
        "arrears",
        "arrears_fac",
        "works",
        "sites",
        "hurt",
        "reserve",
    )
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0} | {t: {} for t in tables}
    original, opened = simulate.load_game, funds.open_treasury
    now = {"turn": 0}

    def open_treasury(island, estimates, order, caps):
        opened(island, estimates, order, caps)
        key = f"{island.regime.get('economy')}|{probe.period(now['turn'])}"
        reserved = funds.fiscal_state(island)["reserved"]
        for item in funds.items(order):  # 順に無い項目（trade）は、もともと取り置かない
            estimate = estimates.get(item, 0)
            want = max(0, estimate)
            if item in caps:
                want = min(want, max(0, caps[item]))
            if want <= 0:
                continue
            row = out["reserve"].setdefault(f"{item}|{key}", [0, 0, 0.0])
            row[0] += 1
            lack = want - reserved.get(item, 0)
            if lack > 0:
                row[1] += 1
                row[2] += lack / want

    def look(island: Any, turn: int) -> None:
        key = f"{island.regime.get('economy')}|{probe.period(turn)}"
        s = island.stats
        probe.add(out["cells"], key, 1)
        cpi = float(s.get("cpi", 0) or 0)
        if cpi:
            spent = {k: v for k, v in funds.spent(island).items() if k != funds.BONDS}
            values = {k: s.get(f"gdp.spend.{k}", 0) or 0 for k in SPEND} | {
                "gdp": s.get("gdp", 0) or 0,
                "treasury": s.get("treasury", 0) or 0,
                "debt": s.get("debt", 0) or 0,
                "interest": s.get("fiscal.out.bond_interest", 0) or 0,
                "subsidy": s.get("fiscal.out.price_gap_subsidy", 0) or 0,
                "spending": sum(spent.values()),
                "inside": funds.paid_inside(island),
            }
            for k, v in values.items():
                probe.add(out["money"], f"{k}|{key}", v * 100.0 / cpi)
        gap = float(s.get("gdp.gap", 0) or 0)
        row = out["gap"].setdefault(key, [0, 0.0])
        row[0] += gap > 0
        row[1] = max(row[1], gap)
        state = [f for f in island.facilities if f.owner == OWNER_STATE]
        late = arrears.total(island, ledger.GOV) > 0
        late_fac = any(arrears.total(island, facility_entity(f.id)) > 0 for f in state)
        works = infra.works_state(island)
        stuck = (
            bool(works.get("stalled"))
            and works.get("why") == "funds"
            and funds.limit_of(island, infra.PAYER) == funds.TREASURY_LIMIT
        )
        sites = any(
            f.ext.get("no_materials_turns") and f.ext.get("short_funds") == funds.TREASURY_LIMIT
            for f in state
        )
        for table, hit in (
            ("arrears", late),
            ("arrears_fac", late_fac),
            ("works", stuck),
            ("sites", sites),
            ("hurt", late or late_fac or stuck or sites),
        ):
            probe.add(out[table], key, int(hit))

    def load_game(path=None):
        game = original(path)
        raw = game.config.raw["bonds"]
        if raw["inside_once"] is not False:  # 名前の無い版は KeyError で止まる
            raise SystemExit("bonds.inside_once の既定が切でない版")
        raw["inside_once"] = arm == "on"
        out["switch"] = game.config.get("bonds.inside_once")
        run = game.engine.run_turn

        def run_turn(world):
            now["turn"] = world.turn + 1
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game, funds.open_treasury = load_game, open_treasury
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.treasury.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("腕", arm, "遅配か工事の止まり", {k: v for k, v in out["hurt"].items() if v})
    return code or (0 if os.path.exists(f"{name}.treasury.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
