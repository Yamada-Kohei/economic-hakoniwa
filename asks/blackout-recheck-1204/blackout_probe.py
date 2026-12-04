"""倒れた発電所の後の停電と、代わりの発電所の着工までのターン数を数える測り（W-254 の確かめ直し。コードは触らない）。

切 = #672 の前の動き（power.target_skips_halted を切）、入 = 今の main の既定。台本が game.yaml の値を
切り替える（版は同じ）。simulate を --gate --out つきで回し、毎ターン島ごとに数える:
- 発電所（category=power）の番号の組の増減: 前のターンにあって今ない = 取り壊し（倒れた）、今あって前にない = 着工
- 取り壊しから同じ島の次の着工までのターン数（同じターンは 0）。まだ着工していないものは打ち切りとして数える
- 電力不足（power.shortage）が 5% 超の島×ターン、電力不足の合計、取り壊しから着工までの間の電力不足が 5% 超の島×ターン
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口

    python blackout_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name bo-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    out = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "island_turns": 0,
        "plant_turns": 0,
        "falls": [],  # {island, turn, kind, start: 着工のターン or None}
        "starts": 0,
        "short5": 0,
        "short_sum": 0.0,
        "short5_in_gap": 0,
        "gap_island_turns": 0,
        "real_gdp": 0.0,
        "population": 0,
    }
    history: list[float] = []
    prev: dict[int, dict[int, str]] = {}
    open_falls: dict[int, list[dict]] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["power"]["target_skips_halted"] = arm == "on"
        defs = game.defs
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            turn = int(getattr(world, "turn", out["turns"] + 1))
            out["turns"] += 1
            gdp = pop = 0.0
            for iid, island in world.islands.items():
                if not island.has_economy:
                    continue
                cur = {f.id: f.kind for f in island.facilities if defs.facilities[f.kind].get("category") == "power"}
                out["plant_turns"] += sum(1 for f in island.facilities if f.built and defs.facilities[f.kind].get("category") == "power")
                before = prev.get(iid)
                if before is not None:
                    for fid, kind in before.items():
                        if fid not in cur:
                            rec = {"island": iid, "turn": turn, "kind": kind, "start": None}
                            out["falls"].append(rec)
                            open_falls.setdefault(iid, []).append(rec)
                    new = [fid for fid in cur if fid not in before]
                    if new:
                        out["starts"] += len(new)
                        for rec in open_falls.pop(iid, []):
                            rec["start"] = turn
                prev[iid] = cur
                s = island.stats
                short = float(s.get("power.shortage", 0) or 0)
                out["island_turns"] += 1
                out["short_sum"] += short
                gap = bool(open_falls.get(iid))
                if short > 0.05:
                    out["short5"] += 1
                if gap:
                    out["gap_island_turns"] += 1
                    if short > 0.05:
                        out["short5_in_gap"] += 1
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                pop += sum(t.population for t in island.tiles)
            history.append(gdp)
            out["real_gdp"] = sum(history[-50:]) / len(history[-50:])
            out["population"] = int(pop)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    gaps = [r["start"] - r["turn"] for r in out["falls"] if r["start"] is not None]
    out["gaps"] = gaps
    out["censored"] = sum(1 for r in out["falls"] if r["start"] is None)
    with open(f"{name}.blackout.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code, {k: v for k, v in out.items() if k not in ("falls", "gaps")}, "gaps", sorted(gaps))
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.blackout.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
