"""共同出資（FM-77）の入った small 種 2 の世界の、島 2 の失業 40.8% と気配の上がり続け（W-330）の中身を見る
（pool-ratchet-1206）。数えるだけで、版はパッチ無し（台本が config の raw を書き換える）。

    python pr_probe.py --arm off|on|on_qrs --scenario small --seed 2 --turns 500 --name pr-on-small-s2

arm: off＝共同出資を切、on＝入、on_qrs＝入で market.quote_rise_needs_supplier も入（W-330 の切り替え）。
5 ターンごとに島ごとの失業・雇い・止まった施設のわけ（status）・建った施設（private_entry）と共同出資の額、
気配が上がり続ける島×財の値段・量・注文・買い手の別を残す。
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import simulate

EVERY = 5
ARMS = {"off": (False, False), "on": (True, False), "on_qrs": (True, True)}
STATS = ("unemployment", "employed", "labor", "jobs.capacity", "jobless", "subsistence", "gdp", "cpi",
         "firms.pooled")


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    pool_on, qrs_on = ARMS[arm]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []
    entries: list[list] = []  # [ターン, 島, 施設の種類, 共同出資の額（そのターンの firms.pooled の増え）]
    closes: Counter = Counter()  # (島, ログの種類, 施設の種類) → 件数
    streak: Counter = Counter()
    last_price: dict[str, int] = {}
    ratchet_rows: dict[str, list] = {}  # 島×財 → [ターン, 値段, 量, 注文, 売り, 買い手の別]
    pooled_prev: dict[int, int] = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["pool_equity"]["enabled"] = pool_on
        game.config.raw["market"]["quote_rise_needs_supplier"] = qrs_on
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                pooled = island.stats.get("firms.pooled", 0) or 0
                gain = pooled - pooled_prev.get(island.id, 0) if pooled >= pooled_prev.get(island.id, 0) else pooled
                pooled_prev[island.id] = pooled
                for entry in island.log:
                    if entry.kind == "private_entry":
                        entries.append([t, island.id, entry.args.get("facility"), gain])
                    elif entry.kind in ("facility_closing", "facility_closed", "facility_bankrupt",
                                        "foreclosure_demolished", "facility_demolished"):
                        closes[(island.id, entry.kind, entry.args.get("facility"))] += 1
                for rec in island.markets:
                    key = f"{island.id}:{rec.good}"
                    price = rec.price or 0
                    prev = last_price.get(key)
                    last_price[key] = price
                    if rec.volume <= 0 and (rec.supply or 0) <= 0 and prev and price >= prev * 1.09:
                        streak[key] += 1
                    else:
                        streak[key] = 0
                    if streak[key] >= 3 or key in ratchet_rows:
                        if t % EVERY == 0 or streak[key] == 3:
                            ratchet_rows.setdefault(key, []).append(
                                [t, price, rec.volume, rec.demand, rec.supply, dict(rec.buyers)]
                            )
                if t % EVERY:
                    continue
                s = island.stats
                stopped: Counter = Counter()
                partial: Counter = Counter()
                workers_by_kind: Counter = Counter()
                for f in island.facilities:
                    if not f.built:
                        continue
                    why = f.status or ""
                    if f.operating_rate <= 0:
                        stopped[f"{f.kind}|{why}"] += 1
                    elif why:
                        partial[why.partition(":")[0] + ":" + why.partition(":")[2]] += 1
                    workers_by_kind[f.kind] += int(getattr(f, "workers", 0) or 0)
                rows.append({
                    "turn": t,
                    "island": island.id,
                    "regime": island.regime.get("economy", "?"),
                    "stats": {k: s.get(k) for k in STATS},
                    "stopped": dict(stopped),
                    "partial": dict(partial),
                    "workers": dict(workers_by_kind),
                })
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "entries": entries,
        "closes": [[k[0], k[1], k[2], n] for k, n in sorted(closes.items(), key=lambda kv: str(kv[0]))],
        "ratchets": ratchet_rows,
    }
    with open(f"{name}.dflt.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
