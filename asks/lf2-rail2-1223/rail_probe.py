"""lf2-rail2: 貨物駅（freight.rail、設計書 18 の段 2、既定は切）を、線路を敷いた世界で、段 1 だけの時と比べる
（1 回目の測り lf2-rail-1222 の後に、人の雇い方と燃料の買い方を直した形）。

- どちらの腕も、段 1（freight.weight）は建国から入。--lay のターンの後に、島ごとに 16・32・64 マスの線路を同じ
  決まりで敷く（rail_lines.py）
- 腕: --arm track（段 1 だけのまま）・rail（--t0 のターンの次から段 2 を入にする。元の取れる見込みの島に国営の
  駅が 1 つ置かれる。LF-22。公開世界は途中から入にするので）
- 数える物（読むだけで、計算は変えない）:
  - 駅のある島×ターン: 運べた割合とそのわけ・運びたかった荷・人・利益・燃料切れ・鉄道の割合（重さ × 道のり）
  - YEAR（12）ターンごと: 駅のある島で、その時の荷のまま駅のない時と比べた島の運ぶ費用の差（freight.outlook の
    gain）。駅のない線路の島で、駅を置けば得になったか
  - 財ごとの、鉄道で運びたかった重さと約定の重さ（重い荷が鉄道に乗っているか）
  - 運賃 ÷ GDP（駅の分も入れる）・割り増し・運転手と駅の人・実質 GDP・人口・物価・食べられた割合・崩れ
    （simulate --gate）

    python rail_probe.py --arm track|rail --lay 120 --t0 150 --scenario plan --seed 1 --turns 500 --name lf2b-rail-...
"""

from __future__ import annotations

import copy
import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import game as game_module
from hakoniwa_core import gate, measure, simulate, stock
from hakoniwa_core.economy import freight as fr
from hakoniwa_core.economy import rail
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk
from hakoniwa_core.trade import unit_tons
from hakoniwa_core.units import BASIS, QUANTITY_SCALE

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import rail_lines  # 線路の敷き方（同じ包みの rail_lines.py）

YEAR = 12  # 見込みを数え直すターンの間隔
# 駅の 1 年分を足していく数: ターン・運びたかった荷・運んだ荷（× 運べた割合）・燃料か人が足りず荷の半分も運べなかったターン・
# 災害や線路切れで止まったターン・利益・売上と、その費用（人・燃料〔買った分 − 手元に増えた分〕・設備の傷み）
YEARLY = ("turns", "asked", "moved", "dry", "few", "halted", "profit", "sales", "wages", "fuel", "wear")
UNFED = 0.95
WARMUP = 6  # 駅が動き出すまでの試し運転（最初の何ターンかは、運べた割合の線に入れない）
LOGS = ("station_placed", "station_not_needed", "station_not_placed", "rail_shrunk")


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int, t0: int) -> str:
    """期間: 切り替えまで・切り替えの後の 100 ターン・その後。"""
    return "p1" if t <= t0 else "p2" if t <= t0 + 100 else "p3"


class Goods:
    """財ごとの、約定した重さと、鉄道で運びたかった重さ・走る量（トン、トン × マス）。数えるだけ。"""

    def __init__(self) -> None:
        self.on = False
        self.defs: Any = None
        self.good = ""
        self.rows: dict[str, list[float]] = {}  # 財 → [約定の重さ, 鉄道で運びたかった重さ, その走る量]

    def install(self) -> None:
        goods = self
        settle, pairs, book = mk.Market._settle, mk.Market._pairs, fr.Depot.book

        def settle_with_good(self, island, ctx, good, *rest):
            goods.good = good
            return settle(self, island, ctx, good, *rest)

        def counted_pairs(island, orders, result, routes):
            found = pairs(island, orders, result, routes)
            tons = unit_tons(goods.defs, goods.good) / QUANTITY_SCALE
            if goods.on and tons > 0:
                goods.row(goods.good)[0] += tons * sum(qty for _, _, qty in found)
            return found

        def counted_book(self, good, qty, paid, *rates):
            if goods.on:
                tons, row = qty * unit_tons(self.defs, good) / QUANTITY_SCALE, goods.row(good)
                for rate in rates:
                    if isinstance(rate, fr.Fare):
                        row[1] += tons * rate.ride.tons / 2
                        row[2] += tons * rate.ride.haul / 2
            return book(self, good, qty, paid, *rates)

        mk.Market._settle = settle_with_good
        mk.Market._pairs = staticmethod(counted_pairs)
        fr.Depot.book = counted_book

    def row(self, good: str) -> list[float]:
        return self.rows.setdefault(good, [0.0, 0.0, 0.0])


def look(island: Any, defs: Any, config: Any, station: Any) -> Any:
    """駅 station があるときの見込み。島の途中の計算（scratch）を汚さないよう、浅い写しで数える。"""
    probe = copy.copy(island)
    probe.scratch = {}
    return fr.outlook(probe, defs, config, station)


def best_look(island: Any, defs: Any, config: Any) -> Any:
    """駅のない島に、一番得な大きさの駅を置いたと見たときの見込み（置き方は LF-22 と同じ。空いたマスは見ない）。"""
    probe = copy.copy(island)
    probe.scratch = {}
    line = rail.longest_line(probe, defs, config)
    if len(line) < 2:
        return None
    cx, cy = island.capital or (island.size // 2, island.size // 2)
    x, y = min(line, key=lambda p: (abs(p[0] - cx) + abs(p[1] - cy), p[1], p[0]))
    kind = config.get("freight.rail.facility")
    sizes = range(1, defs.facilities[kind]["max_size"] + 1)
    looks = [fr.outlook(probe, defs, config, rail.plan_station(config, x, y, k)) for k in sizes]
    return max(looks, key=lambda found: found.gain)


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    lay_at, rest = take(rest, "--lay")
    early, rest = take(rest, "--t0")
    if arm not in ("track", "rail") or not name or lay_at is None or early is None:
        raise SystemExit("--arm track|rail と --lay・--t0・--name が要る")
    t_lay, t0 = int(lay_at), int(early)
    goods = Goods()
    goods.install()
    out: dict[str, Any] = {
        "arm": arm,
        "lay": t_lay,
        "t0": t0,
        "args": rest,
        "turns": 0,
        "tiles": {},  # 島 → 敷いた線路のマス数
        "station": {},  # "名前|長さ|期間" → 駅のある島×ターンの数の和
        "causes": {},  # "わけ|期間" → 運べた割合が 1 に届かなかった駅×ターン
        "yearly": {},  # "名前|長さ|期間" → YEAR ターンごとの見込みの数の和
        "goods": {},  # 財 → [約定の重さ, 鉄道で運びたかった重さ, その走る量]（駅のある島、t0 の後）
        "island": {},  # "名前|長さ|期間" → 線路のある島×ターンの数の和（運賃・割り増し・人）
        "logs": [],  # 駅の知らせ [ターン, 島, 種類, 引数]
        "log_kinds": {},
        "underfed": {},  # 期間 → 食べられた割合 0.95 未満の島×ターン
        "real_output": {},
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "rows": [],  # 線路のある島の YEAR ターンごとの行（後で 1 島ずつ見る）
        "year": {},  # 島 → この年の YEARLY の和（行に書いたら 0 に戻す）
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    original, load_config = simulate.load_game, game_module.load_config
    generate, orders = simulate.generate_world, measure.queue_scenario_orders

    def switched(path: Any, on: bool) -> Any:
        """段 1 が入で、段 2 が on の決まりで読み直したゲーム（貨物駅の定義は、入のときだけある）。"""

        def load_switched(*args: Any, **kwargs: Any) -> Any:
            config = load_config(*args, **kwargs)
            config.raw["freight"]["weight"]["enabled"] = True
            config.raw["freight"]["rail"]["enabled"] = on
            return config

        game_module.load_config = load_switched
        try:
            return original(path)
        finally:
            game_module.load_config = load_config

    def load_game(path: Any = None) -> Any:
        game = switched(path, False)
        # rail の腕は、T0 までの計算（世界作り・場面の命令・ターン）を段 2 が切のゲームで、その次のターンからを入の
        # ゲームで行う。測りの部品（simulate --gate）は施設の定義を引くので、貨物駅のあるほうを渡す
        later = switched(path, True) if arm == "rail" else game
        run, run_later = game.engine.run_turn, later.engine.run_turn
        simulate.generate_world = lambda seed, islands, *_: generate(seed, islands, game.config, game.defs)

        def queue(world: Any, scenario: Any, *_: Any) -> Any:
            now = later if world.turn >= t0 else game
            return orders(world, scenario, now.defs, now.config)

        measure.queue_scenario_orders = queue

        def run_turn(world: Any) -> Any:
            if world.turn == t_lay:
                for island in world.islands.values():
                    out["tiles"][str(island.id)] = rail_lines.lay(island, game.defs, game.config)
            now = later if world.turn >= t0 else game
            config, defs = now.config, now.defs
            goods.on, goods.defs, goods.rows = world.turn >= t0, defs, {}
            report = run_later(world) if now is later else run(world)
            t = world.turn
            p = period(t, t0)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    if entry.kind in LOGS:
                        out["logs"].append([t, island.id, entry.kind, dict(entry.args)])
                if not island.has_economy:
                    continue
                i, s = island.id, island.stats
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                cpi, nominal = float(s.get("cpi", 0) or 0), float(s.get("gdp", 0) or 0)
                if cpi:
                    gdp += nominal * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                fed = s.get("food.ratio")
                if fed is not None and fed < UNFED:
                    add(out["underfed"], p, 1)
                add(out["real_output"], p, gate.real_output(s, prices0[i]))
                if t > t0 and out["tiles"].get(str(i)):
                    record(out, island, defs, config, t, t0, p)
            if goods.on and arm == "rail":
                for good, row in goods.rows.items():
                    kept = out["goods"].setdefault(good, [0.0, 0.0, 0.0])
                    for k in range(3):
                        kept[k] += row[k]
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        later.engine.run_turn = run_turn
        return later

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.lf2.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.lf2.json"]
    print("simulate の戻り値", code, arm, "ターン", out["turns"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


def record(out: dict, island: Any, defs: Any, config: Any, t: int, t0: int, p: str) -> None:
    """線路のある島の 1 ターンの数（島の段が終わった後。読むだけ）。"""
    books = {b.facility: b.items for b in island.books}
    kind = config.get("freight.rail.facility")
    station = next((f for f in island.facilities if f.kind == kind and f.built), None)
    carrier = next((f for f in island.facilities if f.kind == config.get("freight.facility")), None)
    length = rail_lines.length_of(island)
    s = island.stats
    fee = books.get(carrier.id, {}).get("sales", 0) if carrier is not None else 0
    fee += books.get(station.id, {}).get("sales", 0) if station is not None else 0
    nominal = float(s.get("gdp", 0) or 0)
    # 駅のある島とない島を分けて足す（track の腕には駅がないので、島の番号で組にするのは集計の側）
    where = f"{'s' if station is not None else 'n'}{length}|{p}"
    for k, v in (
        ("n", 1),
        ("fee_gdp", fee / nominal if nominal > 0 else 0.0),
        ("surcharge", island.economy.freight.get("surcharge", BASIS) / BASIS),
        ("surcharged", int(island.economy.freight.get("surcharge", BASIS) > BASIS)),
        ("drivers", carrier.workers if carrier is not None else 0),
        ("rail_people", station.workers if station is not None else 0),
    ):
        add(out["island"], f"{k}|{where}", v)
    row = {"turn": t, "island": island.id, "fee": fee, "gdp": nominal}
    yearly = (t - t0) % YEAR == 0
    year = out["year"].setdefault(str(island.id), dict.fromkeys(YEARLY, 0))
    if station is None:
        if yearly and rail.on(config):
            found = best_look(island, defs, config)
            if found is not None:
                add(out["yearly"], f"none_n|{length}|{p}", 1)
                add(out["yearly"], f"none_worth|{length}|{p}", int(found.gain > 0))
        if yearly:
            out["rows"].append(row)
            year.update(dict.fromkeys(YEARLY, 0))
        return
    e, key = station.economy, f"{length}|{p}"
    asked = (e.get(rail.ASKED) or [[0, 0, 0]])[-1]
    share, cause = e.get(rail.SHARE, 0) / BASIS, e.get(rail.CAUSE, "")
    tons, planned = asked[0] / 1000, rail.plan_tons(config, station)
    profit = books.get(station.id, {}).get("profit", 0)
    sales = books.get(station.id, {}).get("sales", 0)
    fuel = sum(stock.total(station.stock, g) for g in config.get("freight.rail.fuel"))
    running = fac.on_map(station) and not e.get("closing") and not station.ext.get("occupied")
    # 線路が切れた月と災害の月は、止まるのが決まりどおりなので分けて数える
    waiting = t <= t0 + WARMUP or not running or cause in (rail.TRACK, rail.HALTED)
    for k, v in (
        ("n", 1),
        ("counted", int(not waiting)),
        ("stuck", int(not waiting and share < 0.5)),
        ("share", share),
        ("asked", tons),
        ("moved", tons * share),
        ("haul", asked[2] / 1000 * share),
        ("filled", int(tons >= planned)),  # 計画の荷に届いた駅
        ("filled_ok", int(tons >= planned and profit >= 0)),
        ("ok", int(profit >= 0)),
        ("dry", int(fuel <= 0)),
        ("workers", station.workers),
        ("losing", int(rail.losing(config, station) > 0)),
        ("rail_share", fr.rail_share(island, config) or 0.0),
    ):
        add(out["station"], f"{k}|{key}", v)
    if cause:
        add(out["causes"], f"{cause}|{p}", 1)
    items = books.get(station.id, {})
    for k, v in (
        ("turns", 1),
        ("asked", tons),
        ("moved", tons * share),
        ("dry", int(cause == rail.FUEL and share < 0.5)),
        ("few", int(cause == rail.STAFF and share < 0.5)),
        ("halted", int(not running or cause in (rail.TRACK, rail.HALTED))),
        ("profit", profit),
        ("sales", sales),
        ("wages", items.get("wages", 0)),
        ("fuel", items.get("purchases", 0) + items.get("freight", 0) - items.get("inventory_change", 0)),
        ("wear", items.get("depreciation", 0)),
    ):
        year[k] += v
    if yearly:
        found = look(island, defs, config, station)
        for k, v in (
            ("n", 1),
            ("worth", int(found.gain >= 0)),
            ("gain", found.gain / nominal if nominal > 0 else 0.0),
        ):
            add(out["yearly"], f"{k}|{key}", v)
        row |= {
            "size": fac.size_of(station),
            "asked": round(tons, 1),
            "planned": planned,
            "expected": round(found.load.tons, 1),
            "share": share,
            "cause": cause,
            "workers": station.workers,
            "profit": profit,
            "spared": round(found.spared),
            "cost": round(found.cost),
            "gain": round(found.gain),
            **{f"year_{k}": year[k] for k in YEARLY if k not in ("asked", "moved")},
            **{f"year_{k}": round(year[k] / year["turns"], 1) for k in ("asked", "moved")},
        }
        year.update(dict.fromkeys(YEARLY, 0))
        out["rows"].append(row)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
