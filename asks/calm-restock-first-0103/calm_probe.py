"""工場の原料の注文のうち、来月使う分を超える「積み増し」の分だけを、品薄の月に高く買わない形の下見
（試作 `market.calm_restock`、台帳 W-479 の続き）。計算は変えない（読むだけ）。原料の足りない分を埋める割合
（MK-73 `market.input_adjust`）は 0.5 が元。

腕: --arm off（0.25。今の main）、on（初めから 0.5）、calm（初めから 0.5 ＋ 積み増しは今の値段まで・順番は
いちばん後）、calmu（同じ。値段の上限は、今の値段と直近 12 か月の平均の、値幅の上端の低い方）、calmx（0.25 で
積む分は今までどおりで、0.5 に上げて増える分だけを、今の値段まで・いちばん後の順番で買う）、mid・midcalm・
midcalmu・midcalmx（0.25 で回した世界を、途中のターン --flip から、上の 4 つの形にする。もう動いている世界で替えるのと
同じ形）。

数える物は input-adjust-1231（同じ件の長い測り）と同じで、次を足す。
- lands の列 plants（建っている施設の数）・wood（木材の値段が初めの 0.25 倍に届かないターン）・sold（木材が
  市場にあったターン）
- dry: 区切り → [直近 12 か月、毎月だれかが買えなかった原料の、買った後の手元の額, 次のターンに使う分の額,
  ほかの原料の手元の額, 使う分の額]（計画経済でない島の工場。5 ターンに 1 回。積み増しの注文の買い残しは
  「買えなかった」に数えない）。長い品薄の島で、積み増しが止まったままにならないかを見る
- piled: 区切り → [積み増しの注文の額, そのうち買えた額]（初めの値段で足した額。calm の腕だけに出る）

    python calm_probe.py --arm calm --scenario plan --seed 401 --turns 200 --flip 101 --name cr-calm-plan-s401
"""

from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate, stock
from hakoniwa_core.economy import is_public_service, power_fuel
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market

ARMS = ("off", "on", "calm", "calmu", "calmx", "mid", "midcalm", "midcalmu", "midcalmx")
CALM = {
    "calm": "last",
    "calmu": "usual",
    "calmx": "extra",
}  # 腕の終わりの名前 → market.calm_restock
WAS, NOW = 0.25, 0.5  # 目安との差を 1 ターンに埋める割合
FLIP = {
    500: 301,
    300: 151,
}  # mid の腕が上がるターン（--turns → このターンの計算から 0.5）
BLOCK, AFTER = 10, 5
COLUMNS = (
    "turns",
    "free",
    "gdp",
    "consumption",
    "population",
    "jobless",
    "high",
    "dead",
    "underfed",
    "dark",
    "bankrupt",
    "closed",
    "stock",
    "cpi",
    "made",
    "bought",
    "plants",
    "wood",
    "sold",
)
DRY = 12  # この月の数だけ続けて、だれかが買えなかった財を「長い品薄」と数える
HOUSING = (
    "steel",
    "building_materials",
    "wood",
    "machinery",
    "stone",
)  # 家計が家を建てるのに買う資材
STOPS = ("input:", "input_price:", "funds:")
MAKERS = (
    "farm",
    "fishing_port",
    "mine",
    "oil_well",
    "quarry",
    "lumber_camp",
)  # 原料（財の表の tier 1）を作る施設
ENDS = {"facility_closed": 3, "facility_bankrupt": 4}  # ログの種類 → sides の列


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Probe:
    def __init__(self, start: int) -> None:
        self.turn, self.start = 0, start
        self.stopped: dict[
            tuple[int, int], int
        ] = {}  # (島, 施設) → 原料のわけで最後に止まったターン
        self.short: dict[int, dict[str, list[list[float]]]] = {}
        self.lands: dict[int, list[list[float]]] = {}
        self.plants: list[list[float]] = []
        self.hold: list[list[float]] = []
        self.sides: dict[str, list[list[float]]] = {"makers": [], "users": []}
        self.rates: dict[
            tuple[int, int], int
        ] = {}  # (島, 施設) → 前のターンの稼働率（1000 分の 1）
        self.price: dict[str, int] = {}  # 財 → 初めの値段（どの島も同じ）
        self.here = 0  # いま市場を計算している島
        self.bought: dict[
            int, float
        ] = {}  # 島 → このターンに家計の買った量（初めの値段で足した額）
        self.needs: dict[int, dict[str, list[float]]] = {}
        self.gone: dict[
            tuple[int, str], int
        ] = {}  # (島, 財) → だれかが買えなかった月の続き
        self.dry: list[list[float]] = []
        self.piled: list[list[float]] = []

    def cell(self, rows: list[list[float]], size: int) -> list[float]:
        at = (self.turn - 1) // BLOCK
        while len(rows) <= at:
            rows.append([0.0] * size)
        return rows[at]

    def need(self, island: int, good: str) -> list[float]:
        return self.needs.setdefault(island, {}).setdefault(good, [0.0] * 4)

    def install(self) -> None:
        me, record = self, market.Market._record_shortages.__func__

        def recorded(cls, books, results, stale):
            for good, book in books.items():
                result = results.get(good)
                if result is None:
                    continue
                missed = False
                for k, (order, party) in enumerate(book.buys):
                    pile = party.stockpile and party.kind == market.FACILITY
                    if not pile and party.kind in (market.HOUSEHOLD, market.FACILITY):
                        missed |= result.bought[k] < order.quantity
                    if pile:
                        row = me.cell(me.piled, 2)
                        row[0] += order.quantity * me.price[good] / 1000
                        row[1] += result.bought[k] * me.price[good] / 1000
                me.gone[me.here, good] = (
                    me.gone.get((me.here, good), 0) + 1 if missed else 0
                )
                if me.turn >= me.start:
                    for k, (_, party) in enumerate(book.buys):
                        if result.bought[k] and party.kind in (
                            market.HOUSEHOLD,
                            market.FACILITY,
                        ):
                            some = me.need(me.here, good)
                            some[int(party.kind == market.FACILITY)] += (
                                result.bought[k] * me.price[good] / 1000
                            )
                if good in HOUSING:
                    continue
                for k, (_, party) in enumerate(book.buys):
                    if party.kind == market.HOUSEHOLD:
                        got = result.bought[k] * me.price[good] / 1000
                        me.bought[me.here] = me.bought.get(me.here, 0.0) + got
            return record(cls, books, results, stale)

        market.Market._record_shortages = classmethod(recorded)
        run = market.Market.run_island

        def staged(stage, island, ctx):
            me.here = island.id
            return run(stage, island, ctx)

        market.Market.run_island = staged
        watch = gate.Recorder._watch

        def watched(gatekeeper, island, turn, rec, w):
            watch(gatekeeper, island, turn, rec, w)
            cells = me.short.setdefault(island.id, {})
            for m in island.markets:
                known = m.good in w.made or m.good in w.traded
                if m.good == gatekeeper.retail or m.demand <= 0 or not known:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                sides = cells.setdefault(m.good, [[0, 0, 0.0] * 2, [0, 0, 0.0] * 2])
                cell = sides[int(m.good not in w.made)]
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= me.start)

        gate.Recorder._watch = watched

    def made(self, stats: Any) -> float:
        """作った量 − 工場が使った量を、初めの値段で足した額。"""
        out = 0.0
        for good, price in self.price.items():
            made, used = (
                float(stats.get(f"{k}.{good}", 0) or 0) for k in ("production", "use")
            )
            out += (made - used) * price
        return out

    def after(self, world: Any, game: Any) -> None:
        plants = self.cell(self.plants, 3)
        bought, self.bought = self.bought, {}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            free = island.regime.get("economy") != "planned"
            cpi = float(s.get("cpi", 0) or 0)
            jobless = 100 * float(s.get("unemployment", 0) or 0)
            real = 100 / cpi if cpi else 0.0
            wood = float(island.economy.prices.get("wood", 0) or 0)
            row = self.cell(self.lands.setdefault(island.id, []), len(COLUMNS))
            for k, value in enumerate(
                (
                    1,
                    free,
                    float(s.get("gdp", 0) or 0) * real,
                    float(s.get("gdp.spend.households", 0) or 0) * real,
                    float(s.get("population", 0) or 0),
                    jobless,
                    jobless >= 20,
                    float(s.get("population.deaths", 0) or 0),
                    float(s.get("food.ratio", 1) or 0) < 0.95,
                    100 * float(s.get("power.short_supply", 0) or 0),
                    float(s.get("firms.bankrupt", 0) or 0),
                    float(s.get("firms.closed", 0) or 0),
                    float(s.get("gdp.spend.inventory", 0) or 0) * real,
                    cpi,
                    self.made(s),
                    bought.get(island.id, 0.0),
                    sum(f.built for f in island.facilities),
                    0 < wood < 0.25 * self.price["wood"],
                    wood > 0,
                )
            ):
                row[k] += value
            self.swings(island, game.defs, free)
            if free:
                self.factories(island, game.defs, world.turn, plants)
                if world.turn % 5 == 0:
                    self.materials(island, game, world.turn)

    def side(self, defs: Any, kind: str) -> str | None:
        if kind in MAKERS:
            return "makers"
        some = defs.facilities[kind]
        ways = [some, *(some.get("recipes") or {}).values()]
        return (
            "users"
            if any(g != "electricity" for w in ways for g in w.get("inputs") or {})
            else None
        )

    def swings(self, island: Any, defs: Any, free: bool) -> None:
        """原料の作り手と使い手の、稼働率とその動き、閉鎖と倒産。前のターンの稼働率は、どの島の分も覚える。"""
        rows = {k: self.cell(v, 5) for k, v in self.sides.items()}
        for f in island.facilities:
            side = self.side(defs, f.kind) if f.built else None
            if side is None:
                continue
            key, seats = (island.id, f.id), fac.workers_of(defs, f)
            last, self.rates[key] = self.rates.get(key), f.operating_rate
            if free:
                rows[side][0] += seats
                rows[side][1] += seats * f.operating_rate / 1000
                rows[side][2] += (
                    seats
                    * abs(
                        f.operating_rate - (f.operating_rate if last is None else last)
                    )
                    / 1000
                )
        for entry in island.log if free else ():
            side = (
                self.side(defs, entry.args["facility"]) if entry.kind in ENDS else None
            )
            if side is not None:
                rows[side][ENDS[entry.kind]] += 1

    def factories(self, island: Any, defs: Any, turn: int, row: list[float]) -> None:
        for f in island.facilities:
            if not f.built or not any(
                g != "electricity" for g in fac.recipe_of(defs, f)["inputs"]
            ):
                continue
            seats, key = fac.workers_of(defs, f), (island.id, f.id)
            row[0] += seats
            if (f.status or "").startswith(STOPS):
                self.stopped[key] = turn
                row[1] += seats
            elif turn - self.stopped.get(key, -99) <= AFTER:
                row[2] += seats

    def materials(self, island: Any, game: Any, turn: int) -> None:
        """工場の手元の原料の額と、次のターンに使う分の額（初めの値段）。"""
        defs, config = game.defs, game.config
        ctx = SimpleNamespace(defs=defs, config=config, turn=turn)
        power, row, dry = (
            config.get("power.good"),
            self.cell(self.hold, 2),
            self.cell(self.dry, 4),
        )
        for f in island.facilities:
            if (
                not f.built
                or is_public_service(defs, f)
                or power_fuel.fuel_goods(defs, f)
            ):
                continue
            use = market.Market._input_needs(
                ctx, f, power, stockpile=False, on_hand=False
            )
            for good, qty in use:
                row[0] += stock.total(f.stock, good) * self.price[good] / 1000
                row[1] += qty * self.price[good] / 1000
                k = 0 if self.gone.get((island.id, good), 0) >= DRY else 2
                dry[k] += stock.total(f.stock, good) * self.price[good] / 1000
                dry[k + 1] += qty * self.price[good] / 1000
                if turn >= self.start:
                    some = self.need(island.id, good)
                    some[2] += qty * self.price[good] / 1000
                    some[3] += (
                        min(qty, stock.total(f.stock, good)) * self.price[good] / 1000
                    )

    def result(self) -> dict[str, Any]:
        return {
            "columns": list(COLUMNS),
            "lands": {
                i: [[round(x, 4) for x in row] for row in rows]
                for i, rows in self.lands.items()
            },
            "plants": [[round(x) for x in row] for row in self.plants],
            "hold": [[round(x) for x in row] for row in self.hold],
            "dry": [[round(x) for x in row] for row in self.dry],
            "piled": [[round(x) for x in row] for row in self.piled],
            "sides": {
                k: [[round(x, 1) for x in row] for row in rows]
                for k, rows in self.sides.items()
            },
            "short": {
                i: {
                    g: [[round(x, 3) for x in side] for side in sides]
                    for g, sides in cells.items()
                }
                for i, cells in self.short.items()
            },
            "needs": {
                i: {g: [round(x, 1) for x in v] for g, v in some.items()}
                for i, some in self.needs.items()
            },
        }


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")  # 手元の短い試しだけ
    turns, _ = take(rest, "--turns")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit(
            f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）"
        )
    late, form = arm.startswith("mid"), CALM.get(arm.removeprefix("mid"))
    probe = Probe(start)
    probe.install()
    out: dict[str, Any] = {"arm": arm, "args": rest, "start": start, "turns": 0}
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        rule = game.config.raw["market"]
        if rule.get("input_adjust") != WAS:
            raise SystemExit(
                f"market.input_adjust が {WAS} でない（MK-73 の無い版か、もう上げた版）"
            )
        if "calm_restock" not in rule:
            raise SystemExit("market.calm_restock の試作が当たっていない")
        rule["input_adjust"] = WAS if arm == "off" or late else NOW
        rule["calm_restock"] = None if late else form
        probe.price = initial_prices(game.defs, game.config)
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            probe.turn = world.turn + 1
            if late and probe.turn == start:
                rule["input_adjust"], rule["calm_restock"] = NOW, form
                out["flipped"] = start
            report = run(world)
            probe.after(world, game)
            out["turns"] += 1
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    out |= probe.result()
    with open(f"{name}.ia.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, out["turns"], "ターン")
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".ia.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
