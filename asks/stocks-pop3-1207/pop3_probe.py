"""株式市場を入にした世界（small 種 2）で、330 ターン目ごろに炭鉱が止まり、火力発電所の燃料が切れて
店が一度に閉じる組の、止まるまでの道を見る（stocks-pop3-1207。stocks-pop2-1207 の続き）。
版は stocks-s1b-1207 と同じ。パッチ無し。

- 決めたターンの終わりに世界の写し（simulate.save_snapshot の形）を残す。続きは写しから短く回して見る。
- 決めた範囲のターンは、島ごとに、新しく出た文（種類と引数）と、炭鉱・火力発電所の状態を残す。

    python pop3_probe.py --arm on --snaps 100,200,300 --detail 300-350 \
        --scenario small --seed 2 --turns 350 --name pop3-on-small-s2
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import entity_of

ARMS = {"off": False, "on": True}
WATCH = ("mine", "thermal_power_plant")


def plain(value, depth=0):
    """JSON に書ける形にする（深い所や長い並びは切る）。"""
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if depth > 3:
        return str(value)[:80]
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple, set)):
        return [plain(v, depth + 1) for v in list(value)[:40]]
    return str(value)[:80]


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    snaps = {int(t) for t in argv[argv.index("--snaps") + 1].split(",") if t}
    lo, hi = (int(t) for t in argv[argv.index("--detail") + 1].split("-"))
    on = ARMS[arm]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name", "--snaps", "--detail"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []

    def load_game(path=None):
        game = original(path)
        game.config.raw["stocks"]["enabled"] = on
        config = game.config
        run = game.engine.run_turn

        def run_turn(world):
            before = {i.id: {id(e) for e in i.log} for i in world.islands.values()}
            report = run(world)
            t = world.turn
            if lo <= t <= hi:
                for island in world.islands.values():
                    if not island.has_economy:
                        continue
                    seen = before.get(island.id, set())
                    new = [
                        {"kind": e.kind, "args": plain(e.args)}
                        for e in island.log
                        if id(e) not in seen
                    ]
                    watched = []
                    for f in island.facilities:
                        if f.kind not in WATCH:
                            continue
                        watched.append({
                            "id": f.id,
                            "kind": f.kind,
                            "recipe": f.recipe,
                            "owner": f.owner,
                            "accounting": f.accounting,
                            "built": f.built,
                            "workers": f.workers,
                            "rate": f.operating_rate,
                            "status": f.status,
                            "entity": entity_of(config, f),
                            "money": ledger.money(island, entity_of(config, f)),
                            "stock": {g: sum(n for _, n in lots) for g, lots in f.stock.items()},
                            "economy": plain(f.economy),
                        })
                    rows.append({"turn": t, "island": island.id, "logs": new, "watch": watched})
            if t in snaps:
                simulate.save_snapshot(world, f"{name}-t{t}.snap.json.gz")
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.pop3.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "rows": rows}, fh, ensure_ascii=False)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
