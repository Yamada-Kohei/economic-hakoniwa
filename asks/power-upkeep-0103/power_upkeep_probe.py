"""動いている民営の発電所が、採算を比べずに設備を直す切り替えを入にする前の測り。計算は変えない（読むだけ）。

切り替えは equipment.power_keeps_up と equipment.repair_with_subsidy の 2 つ（FM-115、台帳 W-530。既定は切）。
腕: --arm off（main の既定）、on（2 つとも、初めのターンから入）
世界は 2 通り
- 新しい世界: --scenario plan --seed 1 --turns 500
  （simulate の場面。出力 <名前>.json は simulate --gate --out）
- 49 島の写しの続き: --copy 23|24 --shift 10000 --turns 240
  手元で 84 ターン回した 49 島の世界。公開の世界の物ではない。10 島は一度も命令なし、10 島は 36 ターン目で
  命令が止まり、29 島は標準の計画の命令を毎ターン出す。--shift だけ種をずらす。もう動いている世界で入にする形

数える物（どの腕も同じ）は <名前>.pw.json に書く
- lands: 島 → 10 ターンごとの並び（COLUMNS の順。どれも 10 ターンの合計）。free = 計画経済でないターンの数。
  made = 作った量 − 工場が使った量、bought = 家計の買った量（家を建てる資材は除く）。どちらも、どの島・
  どのターンも同じ初めの値段で足した量。
  out = 停電（電気の買えた量が、買いたい量の 95% に届かない）のターン。
  worn = そのうち、傷みから来る物: 傷みがいちばんの縛りの発電所が、傷みで失った発電量（目標 − 設備の割合）の
  合計が、足りない量の半分以上。
  gone = 傷みきって（設備 3 割未満）閉じた発電所があり、その後に建った発電所がまだ無い 24 ターンの間の停電
  （worn と重ならない分）。price = 電気の値段 ÷ 初めの値段
- power: 島 → 10 ターンごとの [動いている民営の発電所×月, うち設備が操業目標より低い月, 設備の割合の和,
  閉じ始めた発電所, うち設備 3 割未満, 建った発電所, 傷みで失った発電量, 目標の分の発電量]（計画経済でない島。
  失った量 = 全力の量 ×（操業目標 − 設備の割合。低い時だけ）。初めの 2 つと後の 2 つは、動いている発電所だけ）
- fates: 閉じ始めた民営の発電所の [島, 種類, ターン, 設備の割合, 赤字の月]
- goods: 財 → 10 ターンごとの約定の量（世界の合計）。電気・石炭・機械・建材・鋼鉄
- plants: 10 ターンごとの [民営の施設×月, 動かない施設×月, うち電気が足りない月]（計画経済でない島）
- short: 島 → 財 → [作ったことのあるターンの分, 作ったことの無いターンの分]。どちらも [買い手のいたターン,
  うち売りが 0 だったターン（品切れ）, 買いたい量のうち買えなかった割合の和]。小売りは入れない。
  作ったことの無い財は、島の市場で売り買いされたことのある物だけ

    python power_upkeep_probe.py --arm off --scenario plan --seed 1 --turns 500 --name pu-off-plan-s1
    python power_upkeep_probe.py --arm on --copy 23 --shift 10000 --turns 240 --name pu-on-c23-d10000
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.autoplan import plan_trade, plan_turn, plan_war, queue_orders
from hakoniwa_core.economy import equipment
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market
from hakoniwa_core.state import OWNER_PRIVATE

BLOCK, AFTER = 10, 24
COLUMNS = (
    *("turns", "free", "made", "bought", "gdp", "consumption", "population", "jobless", "high"),
    *("dead", "underfed", "dark", "bankrupt", "closed", "entered", "cpi"),
    *("out", "worn", "gone", "price"),
)
HOUSING = ("steel", "building_materials", "wood", "machinery", "stone")  # 家計が家を建てるのに買う資材
GOODS = ("electricity", "coal", "machinery", "building_materials", "steel")
POWER = "electricity"
SWITCHES = ("power_keeps_up", "repair_with_subsidy")


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def active(i: int, turn: int) -> bool:
    """写しの続きで、命令を出す島か（写しを作った時と同じ）。"""
    return not (i % 5 == 0 or (i % 5 == 1 and turn > 36))


class Probe:
    def __init__(self, game: Any) -> None:
        self.game, self.turn, self.first = game, 0, None
        self.lands: dict[int, list[list[float]]] = {}
        self.power: dict[int, list[list[float]]] = {}
        self.plants: list[list[float]] = []
        self.goods: dict[str, list[list[float]]] = {g: [] for g in GOODS}
        self.short: dict[int, dict[str, list[list[float]]]] = {}
        self.made: dict[int, set[str]] = {}
        self.traded: dict[int, set[str]] = {}
        self.price: dict[int, dict[str, int]] = {}  # 島 → 初めの値段
        self.bought: dict[int, float] = {}
        self.aims: dict[tuple[int, int], int] = {}  # この月の操業目標（計算の前の値）
        self.shut: dict[tuple[int, int], int] = {}  # 閉じ始めた発電所 → ターン
        self.lost: dict[int, int] = {}  # 島 → 傷みきった発電所が閉じ始めた、いちばん新しいターン
        self.stood: dict[tuple[int, int], int] = {}  # 建っている発電所 → 初めて見たターン
        self.fates: list[list[Any]] = []
        self.here = 0

    def cell(self, rows: list[list[float]], size: int) -> list[float]:
        at = (self.turn - self.first) // BLOCK
        while len(rows) <= at:
            rows.append([0.0] * size)
        return rows[at]

    def install(self) -> None:
        """家計の買った量は、市場の計算の途中でしか分からないので、記録の所でのぞく（値は変えない）。"""
        me, record = self, market.Market._record_shortages.__func__

        def recorded(cls, books, results, stale):
            prices = me.price.get(me.here) or {}
            for good, book in books.items():
                result = results.get(good)
                if result is None or good in HOUSING:
                    continue
                for k, (_, party) in enumerate(book.buys):
                    if party.kind == market.HOUSEHOLD:
                        got = result.bought[k] * prices.get(good, 0) / 1000
                        me.bought[me.here] = me.bought.get(me.here, 0.0) + got
            return record(cls, books, results, stale)

        market.Market._record_shortages = classmethod(recorded)
        run = market.Market.run_island

        def staged(stage, island, ctx):
            me.here = island.id
            if island.id not in me.price:
                me.price[island.id] = initial_prices(ctx.defs, ctx.config, island.resources)
            return run(stage, island, ctx)

        market.Market.run_island = staged

    def is_power(self, f: Any) -> bool:
        return fac.recipe_of(self.game.defs, f)["outputs"].get(POWER, 0) > 0

    def before(self, world: Any) -> None:
        """計算の前に、操業目標を控える。数え始めなら、もう建っている発電所と、閉じている途中の発電所も。"""
        start = self.first is None
        self.first = self.first or world.turn + 1
        self.aims = {}
        for island in world.islands.values():
            for f in island.facilities:
                if not f.built or not self.is_power(f):
                    continue
                self.aims[island.id, f.id] = f.economy.get("target", fac.FULL)
                if start:
                    self.stood[island.id, f.id] = 0
                    if "closing" in f.economy:
                        self.shut[island.id, f.id] = 0

    def after(self, world: Any) -> None:
        self.turn = world.turn
        plants, bought, self.bought = self.cell(self.plants, 3), self.bought, {}
        volumes = {g: self.cell(rows, 1) for g, rows in self.goods.items()}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            free = island.regime.get("economy") != "planned"
            dark = self.stations(island, free)
            self.land(island, free, bought.get(island.id, 0.0), dark)
            self.markets(island, volumes)
            for f in island.facilities:
                if free and f.owner == OWNER_PRIVATE and f.built:
                    plants[0] += 1
                    plants[1] += f.operating_rate <= 0
                    plants[2] += (f.status or "").split(":")[0] == "power"

    def stations(self, island: Any, free: bool) -> tuple[int, int, int, float]:
        """発電所を見て、この月の（停電, 傷みから来る停電, 傷みきって閉じた後の停電, 電気の値段の比）を返す。"""
        config, defs = self.game.config, self.game.defs
        row = self.cell(self.power.setdefault(island.id, []), 8)
        worn, scrap = 0.0, round(config.get("equipment.scrap") * fac.FULL)
        for f in island.facilities:
            if not f.built or not self.is_power(f):
                continue
            key, cond = (island.id, f.id), equipment.condition(f)
            aim = min(fac.FULL, self.aims.get(key, fac.FULL))
            if key not in self.stood:
                self.stood[key] = self.turn
                row[5] += free
            if "closing" in f.economy:
                if key not in self.shut:
                    self.shut[key] = self.turn
                    if cond < scrap:
                        self.lost[island.id] = self.turn
                    if free and f.owner == OWNER_PRIVATE:
                        row[3] += 1
                        row[4] += cond < scrap
                        self.fates.append([island.id, f.kind, self.turn, cond, f.economy.get("loss_streak", 0)])
                continue
            self.shut.pop(key, None)  # 閉鎖の取りやめ
            full = fac.outputs_of(defs, fac.steady(f)).get(POWER, 0)
            gap = full * max(0, aim - cond) / fac.FULL
            if (f.status or "").split(":")[0] == "equipment":
                worn += gap
            if free and f.owner == OWNER_PRIVATE and f.operating_rate > 0:
                row[0] += 1
                row[1] += cond < aim
                row[2] += cond
                row[6] += gap / 1000
                row[7] += full * aim / fac.FULL / 1000
        m = next((m for m in island.markets if m.good == POWER), None)
        if m is None or m.demand <= 0:
            return 0, 0, 0, 1.0
        base = (self.price.get(island.id) or {}).get(POWER, 0)
        price = m.price / base if base else 1.0
        if m.volume >= m.demand * 0.95:
            return 0, 0, 0, price
        by_wear = worn >= (m.demand - m.volume) / 2
        gone = self.lost.get(island.id)
        empty = gone is not None and self.turn - gone <= AFTER
        if empty and any(i == island.id and t > gone and (i, x) not in self.shut for (i, x), t in self.stood.items()):
            empty = False
        return 1, int(by_wear), int(empty and not by_wear), price

    def land(self, island: Any, free: bool, bought: float, dark: tuple[int, int, int, float]) -> None:
        s = island.stats
        cpi = float(s.get("cpi", 0) or 0)
        real = 100 / cpi if cpi else 0.0
        jobless = 100 * float(s.get("unemployment", 0) or 0)
        prices, made = self.price.get(island.id) or {}, 0.0
        for name, value in s.items():
            if value and name.startswith("production."):
                made += value * prices.get(name[11:], 0)
            elif value and name.startswith("use."):
                made -= value * prices.get(name[4:], 0)
        values = (
            *(1, free, made, bought),
            float(s.get("gdp", 0) or 0) * real,
            float(s.get("gdp.spend.households", 0) or 0) * real,
            float(s.get("population", 0) or 0),
            *(jobless, jobless >= 20),
            float(s.get("population.deaths", 0) or 0),
            float(s.get("food.ratio", 1) or 0) < 0.95,
            100 * float(s.get("power.short_supply", 0) or 0),
            float(s.get("firms.bankrupt", 0) or 0),
            float(s.get("firms.closed", 0) or 0),
            float(s.get("firms.entered", 0) or 0),
            cpi,
            *dark,
        )
        row = self.cell(self.lands.setdefault(island.id, []), len(COLUMNS))
        for k, value in enumerate(values):
            row[k] += value

    def markets(self, island: Any, volumes: dict[str, list[float]]) -> None:
        made = self.made.setdefault(island.id, set())
        traded = self.traded.setdefault(island.id, set())
        made.update(k[11:] for k, v in island.stats.items() if k.startswith("production.") and v > 0)
        retail = self.game.config.get("retail.good")
        cells = self.short.setdefault(island.id, {})
        for m in island.markets:
            if m.good in volumes:
                volumes[m.good][0] += m.volume
            if m.volume > 0:
                traded.add(m.good)
            if m.good == retail or m.demand <= 0 or not (m.good in made or m.good in traded):
                continue
            left = m.demand - m.volume if m.unmet is None else m.unmet
            row = cells.setdefault(m.good, [[0, 0, 0.0], [0, 0, 0.0]])[int(m.good not in made)]
            row[0] += 1
            row[1] += int(m.supply <= 0)
            row[2] += min(1.0, max(0.0, left / m.demand))

    def result(self) -> dict[str, Any]:
        def tidy(rows: list[list[float]]) -> list[list[float]]:
            return [[round(x, 4) for x in row] for row in rows]

        return {
            "columns": list(COLUMNS),
            "first": self.first,
            "lands": {i: tidy(rows) for i, rows in self.lands.items()},
            "power": {i: tidy(rows) for i, rows in self.power.items()},
            "fates": self.fates,
            "plants": tidy(self.plants),
            "goods": {g: [row[0] for row in rows] for g, rows in self.goods.items()},
            "short": {
                i: {g: [[a, b, round(c, 3)] for a, b, c in sides] for g, sides in cells.items()}
                for i, cells in self.short.items()
            },
        }


def set_arm(game: Any, arm: str) -> None:
    rule = game.config.raw["equipment"]
    for name in SWITCHES:
        if rule.get(name) is not False:
            raise SystemExit(f"equipment.{name} が切でない（FM-115 の無い版か、もう入にした版）")
        rule[name] = arm == "on"


def copy_run(arm: str, copy: str, shift: int, turns: int) -> tuple[Probe, dict[str, Any]]:
    """49 島の写しの続き。"""
    game = simulate.load_game()
    set_arm(game, arm)
    probe = Probe(game)
    probe.install()
    # 包みは字のファイルだけなので、写しは base64 で運び、使う時に戻す
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, f"age-s{copy}.b64.txt"), encoding="ascii") as fh:
        packed = base64.b64decode(fh.read())
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, f"age-s{copy}.json.gz")
        with open(path, "wb") as fh:
            fh.write(packed)
        world, _ = simulate.read_snapshot(path)
    world.seed += shift
    for _ in range(turns):
        ahead = world.turn + 1
        for island in world.islands.values():
            if active(island.id, ahead):
                queue_orders(island, plan_turn(island, game.defs, game.config, ahead))
        for part in (plan_trade(world, game.defs, game.config), plan_war(world, game.defs, game.config)):
            for i, orders in part.items():
                if active(i, ahead):
                    queue_orders(world.islands[i], orders)
        probe.before(world)
        game.engine.run_turn(world)
        probe.after(world)
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()
    return probe, {"turns": turns, "digest": simulate.world_digest(world)}


def scene_run(arm: str, name: str, rest: list[str]) -> tuple[Probe, dict[str, Any]]:
    """新しい世界（simulate の場面）。"""
    original, held, count = simulate.load_game, {}, {"turns": 0}

    def load_game(path: Any = None) -> Any:
        game = original(path)
        set_arm(game, arm)
        probe = held["probe"] = Probe(game)
        probe.install()
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            probe.before(world)
            report = run(world)
            probe.after(world)
            count["turns"] += 1
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    count["code"] = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    return held["probe"], count


def main(argv: list[str]) -> int:
    began = time.time()
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    copy, rest = take(rest, "--copy")
    if arm not in ("off", "on") or not name:
        raise SystemExit("--arm off|on と --name が要る")
    if copy:
        shift, rest = take(rest, "--shift")
        turns, rest = take(rest, "--turns")
        if copy not in ("23", "24") or not shift or not turns or rest:
            raise SystemExit("--copy 23|24・--shift・--turns が要る")
        probe, more = copy_run(arm, copy, int(shift), int(turns))
    else:
        probe, more = scene_run(arm, name, rest)
    out = {"arm": arm, "args": argv, **more, **probe.result(), "seconds": round(time.time() - began)}
    with open(f"{name}.pw.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(arm, name, more, "閉じた発電所", len(probe.fates), out["seconds"], "秒")
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if copy or os.path.exists(f"{name}.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
