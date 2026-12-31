"""工場の原料の、在庫の目安との差を 1 ターンに埋める割合（MK-73 `market.input_adjust`、台帳 W-479）を 0.25 から 0.5 へ上げる前の
測り。計算は変えない（読むだけ）。

腕: --arm off（0.25。main の既定）、on（初めから 0.5）、mid（0.25 で回した世界を、途中のターンから 0.5。--turns 500 なら 301、
300 なら 151 ターン目から。もう動いている公開の世界で上げるのと同じ形）。

数える物（どの腕も同じ。gdp・consumption・stock は、その島の物価指数で割って建国のころの値段にそろえた物）:
- lands: 島 → 10 ターンごとの並び。1 つの並びは COLUMNS の順（どれも 10 ターンの合計。率は 100 倍した % の合計）。free = 計画
  経済でないターンの数（free の無い島×区切りは、計画経済か、国の無い島）。made = 作った量 − 工場が使った量、bought = 家計の
  買った量（家を建てる資材は除く）。どちらも、どの島・どのターンも同じ初めの値段で足した量（物価指数の道すじのずれを受けない）
- plants: 区切り → [原料を使う工場の席×ターン, そのうち「原料が足りない・高い・買うお金が無い」で止まったか減らした分,
  止まった後の 5 ターンの分]（計画経済でない島だけ。席 = 満員の時の働き手の数）
- hold: 区切り → [買った後の手元の原料の額, 次のターンに使う分の額]（計画経済でない島の原料を使う工場。学校など公務の施設・
  発電所の燃料・電気は除く。初めの値段で足した額。5 ターンに 1 回数える）。割ると「使う分の何か月分」
- sides: 区切り → makers（原料を作る施設: 畑・漁港・鉱山・油田・石切り場・伐採所）と users（原料を使う施設）ごとに
  [席×ターン, 動いた分（席×稼働率）, 前のターンからの稼働率の動きの大きさ（席×差の絶対値）, 閉鎖の件数, 倒産の件数]（計画
  経済でない島だけ。参考の表に使う。原料の作り手の悪化が、使い手の良化と打ち消し合って隠れていないかを見る）
- short: 島 → 財 → [島で作ったことのあるターンの分, 作ったことの無いターンの分]。どちらも [買い手のいたターン, うち売りが 0 だった
  ターン（品切れ）, 買いたい量のうち買えなかった割合の和, 上げるターンから後の同じ 3 つ]。小売りは入れない。作ったことの
  無い財は、島の市場で売り買いされたことのある物だけ（純輸入の財）
- needs（足した組だけ。参考の表に使う。mid_import が外れたわけを見る）: 島 → 財 → 上げるターンから後の [家計の買えた量, 施設の
  買えた量, 工場が次のターンに使う分, そのうち手元にある分]。どれも初めの値段で足した額。後ろの 2 つは、計画経済でない島の原料を使う
  工場だけを 5 ターンに 1 回数える（hold と同じ所）。割合を上げると、同じ量しか届かなくても、注文が増えるだけで「買いたい量のうち
  買えなかった割合」は上がるので、買えた量と、来月の分がそろっている割合を別に見る

    python input_adjust_probe.py --arm off|on|mid --scenario plan --seed 1 --turns 500 --name ia-off-plan-s1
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

ARMS = ("off", "on", "mid")
WAS, NOW = 0.25, 0.5  # 目安との差を 1 ターンに埋める割合
FLIP = {500: 301, 300: 151}  # mid の腕が上がるターン（--turns → このターンの計算から 0.5）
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
)
HOUSING = ("steel", "building_materials", "wood", "machinery", "stone")  # 家計が家を建てるのに買う資材
STOPS = ("input:", "input_price:", "funds:")
MAKERS = ("farm", "fishing_port", "mine", "oil_well", "quarry", "lumber_camp")  # 原料（財の表の tier 1）を作る施設
ENDS = {"facility_closed": 3, "facility_bankrupt": 4}  # ログの種類 → sides の列


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Probe:
    def __init__(self, start: int) -> None:
        self.turn, self.start = 0, start
        self.stopped: dict[tuple[int, int], int] = {}  # (島, 施設) → 原料のわけで最後に止まったターン
        self.short: dict[int, dict[str, list[list[float]]]] = {}
        self.lands: dict[int, list[list[float]]] = {}
        self.plants: list[list[float]] = []
        self.hold: list[list[float]] = []
        self.sides: dict[str, list[list[float]]] = {"makers": [], "users": []}
        self.rates: dict[tuple[int, int], int] = {}  # (島, 施設) → 前のターンの稼働率（1000 分の 1）
        self.price: dict[str, int] = {}  # 財 → 初めの値段（どの島も同じ）
        self.here = 0  # いま市場を計算している島
        self.bought: dict[int, float] = {}  # 島 → このターンに家計の買った量（初めの値段で足した額）
        self.needs: dict[int, dict[str, list[float]]] = {}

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
                if me.turn >= me.start:
                    for k, (_, party) in enumerate(book.buys):
                        if result.bought[k] and party.kind in (market.HOUSEHOLD, market.FACILITY):
                            some = me.need(me.here, good)
                            some[int(party.kind == market.FACILITY)] += result.bought[k] * me.price[good] / 1000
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
            made, used = (float(stats.get(f"{k}.{good}", 0) or 0) for k in ("production", "use"))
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
        return "users" if any(g != "electricity" for w in ways for g in w.get("inputs") or {}) else None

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
                rows[side][2] += seats * abs(f.operating_rate - (f.operating_rate if last is None else last)) / 1000
        for entry in island.log if free else ():
            side = self.side(defs, entry.args["facility"]) if entry.kind in ENDS else None
            if side is not None:
                rows[side][ENDS[entry.kind]] += 1

    def factories(self, island: Any, defs: Any, turn: int, row: list[float]) -> None:
        for f in island.facilities:
            if not f.built or not any(g != "electricity" for g in fac.recipe_of(defs, f)["inputs"]):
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
        power, row = config.get("power.good"), self.cell(self.hold, 2)
        for f in island.facilities:
            if not f.built or is_public_service(defs, f) or power_fuel.fuel_goods(defs, f):
                continue
            use = market.Market._input_needs(ctx, f, power, stockpile=False, on_hand=False)
            for good, qty in use:
                row[0] += stock.total(f.stock, good) * self.price[good] / 1000
                row[1] += qty * self.price[good] / 1000
                if turn >= self.start:
                    some = self.need(island.id, good)
                    some[2] += qty * self.price[good] / 1000
                    some[3] += min(qty, stock.total(f.stock, good)) * self.price[good] / 1000

    def result(self) -> dict[str, Any]:
        return {
            "columns": list(COLUMNS),
            "lands": {i: [[round(x, 4) for x in row] for row in rows] for i, rows in self.lands.items()},
            "plants": [[round(x) for x in row] for row in self.plants],
            "hold": [[round(x) for x in row] for row in self.hold],
            "sides": {k: [[round(x, 1) for x in row] for row in rows] for k, rows in self.sides.items()},
            "short": {
                i: {g: [[round(x, 3) for x in side] for side in sides] for g, sides in cells.items()}
                for i, cells in self.short.items()
            },
            "needs": {i: {g: [round(x, 1) for x in v] for g, v in some.items()} for i, some in self.needs.items()},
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
        raise SystemExit(f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）")
    probe = Probe(start)
    probe.install()
    out: dict[str, Any] = {"arm": arm, "args": rest, "start": start, "turns": 0}
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        rule = game.config.raw["market"]
        if rule.get("input_adjust") != WAS:
            raise SystemExit(f"market.input_adjust が {WAS} でない（MK-73 の無い版か、もう上げた版）")
        rule["input_adjust"] = NOW if arm == "on" else WAS
        probe.price = initial_prices(game.defs, game.config)
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            probe.turn = world.turn + 1
            if arm == "mid" and probe.turn == start:
                rule["input_adjust"] = NOW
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
