"""施設の工事も土木業者に頼む（contractor.sites。既定は切）の切／入の測り（W-284）。

simulate を --gate --out つきで回し（崩れの数え）、毎ターン島ごとに数えた物を <名前>.sites.json に書く:
- 失業率の 1 ターンの変化の絶対値の合計と数（T50 から。仕事の揺れ）
- 建ち上がった施設の数（工事中に見た施設が建った数）
- 土木業者が消えた数（倒産・撤退・取り壊し）
- 業者が施設の工事に届けた量・インフラに届けた量・直営の人数の合計
- 最後のターンの実質 GDP（GDP ÷ 物価指数）と人口

    python sites_probe.py --switch off|on --scenario plan --seed 1 --turns 500 --name w284-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

FROM = 50


def main(argv: list[str]) -> int:
    switch = argv[argv.index("--switch") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--switch", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    out = {
        "switch": switch,
        "args": rest,
        "swing_sum": 0.0,
        "swing_n": 0,
        "built": 0,
        "contractor_gone": 0,
        "contracted_sites": 0.0,
        "contracted_infra": 0.0,
        "direct": 0,
        "real_gdp": 0.0,
        "population": 0,
        "unemployment_mean": 0.0,
    }
    memo = {"unemp": {}, "unbuilt": set(), "contractors": set(), "u_sum": 0.0, "u_n": 0}

    def load_game(path=None):
        game = original(path)
        game.config.raw["contractor"]["sites"] = switch == "on"
        kind = game.config.get("contractor.facility")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            _count(world, kind)
            return report

        game.engine.run_turn = run_turn
        return game

    def _count(world, kind):
        unbuilt, alive = set(), set()
        gdp = pop = 0.0
        for iid, island in sorted(world.islands.items()):
            if not island.has_economy:
                continue
            s = island.stats
            u = float(s.get("unemployment", 0) or 0)
            before = memo["unemp"].get(iid)
            if before is not None and world.turn >= FROM:
                out["swing_sum"] += abs(u - before)
                out["swing_n"] += 1
                memo["u_sum"] += u
                memo["u_n"] += 1
            memo["unemp"][iid] = u
            out["contracted_sites"] += float(s.get("works.contracted_sites", 0) or 0)
            out["contracted_infra"] += float(s.get("works.contracted", 0) or 0)
            out["direct"] += int(s.get("works.direct", 0) or 0)
            for f in island.facilities:
                key = (iid, f.id)
                if not f.built:
                    unbuilt.add(key)
                elif key in memo["unbuilt"]:
                    out["built"] += 1
                if f.kind == kind and f.built:
                    alive.add(key)
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
            pop += sum(t.population for t in island.tiles)
        out["contractor_gone"] += len(memo["contractors"] - alive)
        memo["contractors"] = alive
        memo["unbuilt"] = unbuilt
        out["real_gdp"], out["population"] = gdp, int(pop)

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["unemployment_mean"] = memo["u_sum"] / memo["u_n"] if memo["u_n"] else 0.0
    with open(f"{name}.sites.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    # 崩れがあると simulate は 0 以外を返す。結果のファイルができていれば測りとしては済み
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.sites.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
