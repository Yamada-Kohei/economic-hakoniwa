"""組の参入（自動車工場と部品工場など、FM-72）を、合わせて 1 つの事業として扱う切り替え（FM-112 `firms.group_project`、台帳 W-505）を
入にする前の測り。計算は変えない（読むだけ）。

腕: --arm off（main の既定）、on（初めのターンから入）
世界は 2 通り
- 新しい世界: --scenario plan --seed 1 --turns 500（simulate の場面。出力 <名前>.json は simulate --gate --out）
- 49 島の写しの続き: --copy 23|24 --shift 10000 --turns 240（手元で 84 ターン回した 49 島の世界。公開の世界の物ではない。10 島は
  一度も命令なし、10 島は 36 ターン目で命令が止まり、29 島は標準の計画の命令を毎ターン出す。--shift だけ種をずらす。もう動いている
  世界で入にするのと同じ形）

数える物（どの腕も同じ）は <名前>.gp.json に書く
- lands: 島 → 10 ターンごとの並び（COLUMNS の順。どれも 10 ターンの合計）。free = 計画経済でないターンの数。made = 作った量 − 工場が
  使った量、bought = 家計の買った量（家を建てる資材は除く）。どちらも、どの島・どのターンも同じ初めの値段で足した量
- groups: 組の参入 1 つごと。原料の工場（maker）と使う工場（user）の、始めた・建った・消えたターンと、建った後の 24 か月に動かなかった
  月。part は始めた時の大きさ、grown は終わりの大きさ（1000 が全力）。old は、数え始める前に始まっていた組
- fresh: 数え始めてから建った民営の施設の種類ごと（組で建った物は「種類|組」）の [建った数, 24 か月までに見た月, 動かない月,
  25〜60 か月に見た月, 動かない月]
- goods: 財 → 10 ターンごとの約定の量（世界の合計）。自動車・部品・鋼鉄・鉄くず
- plants: 10 ターンごとの [民営の施設×月, 動かない施設×月]（計画経済でない島）
- short: 島 → 財 → [作ったことのあるターンの分, 作ったことの無いターンの分]。どちらも [買い手のいたターン, うち売りが 0 だったターン
  （品切れ）, 買いたい量のうち買えなかった割合の和]。小売りは入れない。作ったことの無い財は、島の市場で売り買いされたことのある物だけ
- blocks: 「施設|参入を見送ったわけ」→ 島×ターン

    python group_project_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name gp-off-plan-s1
    python group_project_probe.py --arm off|on --copy 23 --shift 10000 --turns 240 --name gp-off-c23-d10000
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
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market

BLOCK, YOUNG, LATER = 10, 24, 60
COLUMNS = (
    *("turns", "free", "made", "bought", "gdp", "consumption", "population", "jobless", "high"),
    *("dead", "underfed", "dark", "bankrupt", "closed", "entered", "cpi"),
)
HOUSING = ("steel", "building_materials", "wood", "machinery", "stone")  # 家計が家を建てるのに買う資材
GOODS = ("automobile", "auto_parts", "steel", "iron_scrap")
GROUP_FOR = "group_for"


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
        self.plants: list[list[float]] = []
        self.goods: dict[str, list[list[float]]] = {g: [] for g in GOODS}
        self.short: dict[int, dict[str, list[list[float]]]] = {}
        self.made: dict[int, set[str]] = {}
        self.traded: dict[int, set[str]] = {}
        self.groups: dict[str, dict[str, Any]] = {}
        self.fresh: dict[str, list[int]] = {}
        self.young: dict[tuple[int, int], list[Any]] = {}  # (島, 施設) → [種類, 建ったターン]
        self.known: set[tuple[int, int]] = set()  # 数え始めた時に、もうあった施設（工事中も）
        self.paired: set[tuple[int, int]] = set()  # 組の参入で建った施設
        self.blocks: dict[str, int] = {}
        self.price: dict[int, dict[str, int]] = {}  # 島 → 初めの値段
        self.bought: dict[int, float] = {}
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

    def begin(self, world: Any) -> None:
        """数え始める（1 ターン目の計算の前）。もう始まっている組と、もう建っている施設を控える。"""
        self.first = world.turn + 1
        for island in world.islands.values():
            for f in island.facilities:
                self.known.add((island.id, f.id))
                if f.ext.get(GROUP_FOR):
                    self.group(island, f, old=True)

    def group(self, island: Any, f: Any, old: bool) -> None:
        mark = f.ext[GROUP_FOR]
        self.paired |= {(island.id, x) for x in (f.id, mark.get("partner")) if x is not None}
        self.groups[f"{island.id}-{f.id}"] = {
            "free": island.regime.get("economy") != "planned",
            "old": old,
            "maker": f.kind,
            "user": mark["kind"],
            "part": fac.part_of(f),
            "size": mark.get("part"),
            "start": self.turn,
            "done": None,
            "gone": None,
            "end": None,
            "partner": mark.get("partner"),
            "pstart": self.turn if mark.get("partner") else None,
            "pdone": None,
            "pgone": None,
            "idle": [0, 0],  # 原料の工場: 建ってから 24 か月までの [見た月, 動かない月]
            "pidle": [0, 0],  # 使う工場
            "all": [0, 0],  # 原料の工場: 建ってからずっと
            "pall": [0, 0],
        }

    def after(self, world: Any) -> None:
        self.turn = world.turn
        plants, bought, self.bought = self.cell(self.plants, 2), self.bought, {}
        volumes = {g: self.cell(rows, 1) for g, rows in self.goods.items()}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            free = island.regime.get("economy") != "planned"
            self.land(island, free, bought.get(island.id, 0.0))
            self.markets(island, volumes)
            self.facilities(island, free, plants)
            block = island.economy.finance.get("entry_block") or {}
            if block:
                key = f"{block['facility']}|{block['reason']}"
                self.blocks[key] = self.blocks.get(key, 0) + 1

    def land(self, island: Any, free: bool, bought: float) -> None:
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

    def facilities(self, island: Any, free: bool, plants: list[float]) -> None:
        by = {f.id: f for f in island.facilities}
        for f in island.facilities:
            if f.ext.get(GROUP_FOR) and f"{island.id}-{f.id}" not in self.groups:
                self.group(island, f, old=False)
            if f.owner != "private" or not f.built:
                continue
            idle = int(f.operating_rate <= 0)
            if free:
                plants[0] += 1
                plants[1] += idle
            key = (island.id, f.id)
            if key in self.known:
                continue
            since = self.young.setdefault(key, [f.kind, self.turn])[1]
            row = self.fresh.setdefault(f"{f.kind}|組" if key in self.paired else f.kind, [0] * 5)
            row[0] += since == self.turn
            age = self.turn - since
            if age < LATER:
                at = 1 if age < YOUNG else 3
                row[at] += 1
                row[at + 1] += idle
        for key, g in self.groups.items():
            iid, fid = map(int, key.split("-"))
            if iid == island.id:
                self.follow(g, by.get(fid), by)
                if g["partner"]:
                    self.paired.add((iid, g["partner"]))

    def follow(self, g: dict[str, Any], f: Any, by: dict[int, Any]) -> None:
        mark = (f.ext.get(GROUP_FOR) if f else None) or {}
        if f is None:
            g["gone"] = g["gone"] or self.turn
        else:
            if mark.get("partner") and g["partner"] is None:
                g["partner"], g["pstart"] = mark["partner"], self.turn
            if not mark and g["end"] is None:
                g["end"] = self.turn
            self.watch(g, f, "done", "idle", "all")
        p = by.get(g["partner"]) if g["partner"] else None
        if g["partner"] and p is None:
            g["pgone"] = g["pgone"] or self.turn
        elif p is not None:
            self.watch(g, p, "pdone", "pidle", "pall")

    def watch(self, g: dict[str, Any], f: Any, done: str, young: str, every: str) -> None:
        g["grown" if done == "done" else "pgrown"] = fac.part_of(f)
        if not f.built:
            return
        g[done] = g[done] or self.turn
        for k, n in ((every, 1), (young, int(self.turn - g[done] < YOUNG))):
            g[k][0] += n
            g[k][1] += n * int(f.operating_rate <= 0)

    def result(self) -> dict[str, Any]:
        def tidy(rows: list[list[float]]) -> list[list[float]]:
            return [[round(x, 4) for x in row] for row in rows]

        return {
            "columns": list(COLUMNS),
            "first": self.first,
            "lands": {i: tidy(rows) for i, rows in self.lands.items()},
            "plants": tidy(self.plants),
            "goods": {g: [row[0] for row in rows] for g, rows in self.goods.items()},
            "groups": self.groups,
            "fresh": self.fresh,
            "blocks": self.blocks,
            "short": {
                i: {g: [[a, b, round(c, 3)] for a, b, c in sides] for g, sides in cells.items()}
                for i, cells in self.short.items()
            },
        }


def set_arm(game: Any, arm: str) -> None:
    rule = game.config.raw["firms"]
    if rule.get("group_project") is not False:
        raise SystemExit("firms.group_project が切でない（FM-112 の無い版か、もう入にした版）")
    rule["group_project"] = arm == "on"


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
    probe.begin(world)
    for _ in range(turns):
        ahead = world.turn + 1
        for island in world.islands.values():
            if active(island.id, ahead):
                queue_orders(island, plan_turn(island, game.defs, game.config, ahead))
        for part in (plan_trade(world, game.defs, game.config), plan_war(world, game.defs, game.config)):
            for i, orders in part.items():
                if active(i, ahead):
                    queue_orders(world.islands[i], orders)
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
            if probe.first is None:
                probe.begin(world)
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
    with open(f"{name}.gp.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(arm, name, more, "組", len(probe.groups), out["seconds"], "秒")
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if copy or os.path.exists(f"{name}.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
