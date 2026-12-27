"""命令の無い世界（場面 none）で、家計の電気の段の注文（LB-47 `power.household_curve`）を
途中から入にした時の品切れを、島ごと・財ごとに書き出す。計算は変えない（読むだけ）。

腕: --arm off（main の既定のまま）、hc（151 ターン目の計算から `power.household_curve` を入にする。
min-shipment-1227 の hc と同じ）。

書く物:
- short: ターンごとの [買い手のいた 島×財, うち売りが 0 だった数（品切れ）, 買えなかった割合の和]。
  島で作ったことのある財だけ、小売りは入れない（min-shipment-1227 の short の初めの 3 つと同じ）
- track: ターンごとの [実質 GDP, 物価指数の島の平均, 人口, 失業率の島の平均]
- islands: 島 → 25 ターンごと（151〜175 が "0"、…、276〜300 が "5"）の
  - short: 財 → [買い手のいたターン, うち品切れ, 買えなかった割合の和, 買いたい量の和, 約定の量の和,
    値段の和]
  - power: [家計の要る量, 届いた量, 施設の要る量, 届いた量, 売りに出た発電, 使った量, 値段の和,
    送電網×ターン, 発電が売れ残ったのに要る量の 5% も届かなかった層, 家計の電気代, 施設の電気代]
  - makers: 財（WATCHED）→ [作る施設×ターン, 操業率の和, {今の様子: 施設×ターン}, 作った量]
  - state: [実質 GDP の和, 物価指数の和, 失業率の和, ターン数]

    python power_none_probe.py --arm off|hc --scenario none --seed 1 --turns 300 \\
        --name pn-off-none-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import gate, simulate
from hakoniwa_core.modules.production import Production
from hakoniwa_core.units import money_of

CURVE = "household_curve"
# none の世界で品切れの多い財（min-shipment-1227 の none で数えた）と、その原料
WATCHED = (
    "clothing",
    "electricity",
    "consumer_goods",
    "building_materials",
    "food",
    "meat",
    "machinery",
    "steel",
    "stone",
    "cotton",
)
FLIP, SPAN, DARK = 151, 25, 0.05
# 土台（名前, main afce91a1a の既定の値）。違えば止める
BASE: tuple[tuple[str, Any], ...] = (
    ("trade.min_shipment", 0),
    ("firms.receiver_limits.enabled", False),
    ("firms.receiver_limits.budget", False),
    ("firms.refinery_cracking", True),
    ("power.household_curve", False),
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Record:
    def __init__(self, start: int) -> None:
        self.turn = 0
        self.start = start
        self.short: dict[int, list[float]] = {}
        self.track: list[list[float]] = []
        self.islands: dict[int, dict[int, dict[str, Any]]] = {}

    def cell(self, island: Any, turn: int) -> dict[str, Any] | None:
        """島の、このターンが入る 25 ターンの箱。入にするターンより前は書かない。"""
        if turn < self.start:
            return None
        spans = self.islands.setdefault(island.id, {})
        empty = {"short": {}, "power": [0] * 11, "makers": {}, "state": [0.0, 0.0, 0.0, 0]}
        return spans.setdefault((turn - self.start) // SPAN, empty)

    def install(self) -> None:
        me = self
        watch = gate.Recorder._watch
        note, market = Production._note_homes, Production._power_market
        now: list[Any] = [None]

        def watched(gatekeeper, island, turn, rec, w):
            watch(gatekeeper, island, turn, rec, w)
            row = me.short.setdefault(turn, [0, 0, 0.0])
            box = me.cell(island, turn)
            for m in island.markets:
                if m.good == gatekeeper.retail or m.demand <= 0 or m.good not in w.made:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                got = (1, int(m.supply <= 0), min(1.0, max(0.0, left / m.demand)))
                for k, n in enumerate(got):
                    row[k] += n
                if box is not None:
                    cell = box["short"].setdefault(m.good, [0, 0, 0.0, 0, 0, 0])
                    for k, n in enumerate((*got, m.demand, m.volume, m.price)):
                        cell[k] += n

        def note_homes(notice, layer_got, buyers, owners, orders, got_of, result):
            box = now[0]
            if box is not None:
                sums, layers = box["power"], {}
                for i, b in enumerate(buyers):
                    at = 0 if b.layer else 2
                    sums[at] += b.need
                    sums[at + 1] += got_of[i]
                    sums[9 if b.layer else 10] += money_of(result.price, got_of[i])
                    if b.layer and b.need > 0:
                        cell = layers.setdefault(b.layer, [0, 0])
                        cell[0] += b.need
                        cell[1] += got_of[i]
                sums[4] += result.supply
                sums[5] += result.volume
                sums[6] += result.price
                sums[7] += 1
                if result.supply > result.volume:
                    sums[8] += sum(1 for need, got in layers.values() if got < DARK * need)
            return note(notice, layer_got, buyers, owners, orders, got_of, result)

        def power_market(this, island, runs, ctx, *args, **kwargs):
            now[0] = me.cell(island, ctx.turn)
            try:
                return market(this, island, runs, ctx, *args, **kwargs)
            finally:
                now[0] = None

        gate.Recorder._watch = watched
        Production._note_homes = staticmethod(note_homes)
        Production._power_market = power_market

    def after(self, world: Any, game: Any) -> None:
        gdp = cpi_sum = jobless = 0.0
        n = pop = 0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            n += 1
            gdp += real
            cpi_sum += cpi
            jobless += float(s.get("unemployment", 0) or 0)
            pop += sum(tile.population for tile in island.tiles)
            box = self.cell(island, world.turn)
            if box is None:
                continue
            for k, x in enumerate((real, cpi, float(s.get("unemployment", 0) or 0), 1)):
                box["state"][k] += x
            for f in island.facilities:
                if not f.built or not f.recipe:
                    continue
                recipe = game.defs.facilities[f.kind].get("recipes", {}).get(f.recipe, {})
                for good in recipe.get("outputs", {}):
                    if good in WATCHED:
                        made = box["makers"].setdefault(good, [0, 0, {}, 0])
                        made[0] += 1
                        made[1] += f.operating_rate
                        why = (f.status or "-").split(":")[0]
                        made[2][why] = made[2].get(why, 0) + 1
            for good in WATCHED:
                amount = s.get(f"production.{good}", 0)
                if amount:
                    box["makers"].setdefault(good, [0, 0, {}, 0])[3] += amount
        self.track.append(
            [round(gdp), round(cpi_sum / max(1, n), 3), int(pop), jobless / max(1, n)]
        )

    def out(self) -> dict[str, Any]:
        turns = range(1, len(self.track) + 1)
        for spans in self.islands.values():
            for box in spans.values():
                for cell in box["short"].values():
                    cell[2] = round(cell[2], 3)
                box["state"] = [round(x, 4) for x in box["state"]]
        return {
            "start": self.start,
            "short": [[round(x, 3) for x in self.short.get(t, [0, 0, 0.0])] for t in turns],
            "track": [[a, b, c, round(d, 5)] for a, b, c, d in self.track],
            "islands": self.islands,
        }


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    flip, rest = take(rest, "--flip")  # 手元の短い試しだけ
    if arm not in ("off", "hc") or not name:
        raise SystemExit("--arm off|hc と --name が要る")
    start = int(flip) if flip else FLIP
    record = Record(start)
    record.install()
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        for key, value in BASE:
            if game.config.get(key) != value:
                raise SystemExit(f"土台の {key} が {value!r} でない（{game.config.get(key)!r}）")
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            if arm == "hc" and world.turn + 1 == start:
                game.config.raw["power"][CURVE] = True
            report = run(world)
            record.after(world, game)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    out = {"arm": arm, "args": rest, "base": [list(x) for x in BASE], **record.out()}
    with open(f"{name}.pn.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, len(out["track"]), "ターン")
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".pn.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
