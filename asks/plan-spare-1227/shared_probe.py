"""3 つの切り替えを、切の回しを共用して測る台本（包み primary-line-flow-1223）。

腕（--arm。書いていない物は切）:

- off: どれも切
- cl: 売れ残りの値引きの線を、売れ行きが戻った分だけ上げる（market.clearance_line_rises、MK-58、台帳 W-369）
- gr: 牧場・漁港・林業場の段階（firms.ranch_fishery_lumber_grades、FM-86、台帳 W-208）＋ 段階を上げる工事の採算の
  確かめを参入とそろえる（firms.grade_checks、FM-92）
- all: cl ＋ gr ＋ 水力の季節の流れとダムの湖（climate.seasonal_flow、FM-87、台帳 W-154）

段階と季節の流れは定義を読み込むときに入るので、台本が game.yaml の値を読み込みの前に切り替える（版はどの腕も同じ）。
simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）。崩れの数は simulate の出力。

{name}.probe.json の欄（grp は planned／other〔市場経済・混合経済〕、period は t1_60・t61_120・t121_end）:

- real_gdp・population・cpi_mean: 最後の 50 ターンの平均の実質 GDP、最後のターンの人口、物価指数（島の平均）。series は
  50 ターンごとの同じ 3 つ
- books・goods・spells: 値引きの売り（W-369。line_part.py の Sales）。spells は続けて出したターン数の区切りごとの数
- ends: "体制|50 ターンの区切り|施設の種類" → [倒産, 撤退]。sides: "倒産か撤退|売り手か買い手か" → 数（その前の 24 ターンに、
  自分が値引きの売りを出していれば売り手、原料を島の誰かが値引きで売っていれば買い手）
- unmet_*: 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論。line_part.py の Unmet と同じ数え方）
- grades・grade_logs・fuel_short・worn・workers・output_value: 農場・牧場・漁港・林業場の段階ごとの施設×ターン、段階の
  工事のログ、燃料が手元に足りない段階の施設、機械が 7 割を切った段階の施設、雇った働き手、産出の額（初めの値段）
- island_turns・unemployment・food_short・real_output・real_output_goods・real_gdp_by・price_end・starved
- shortage・short_supply・blackout: 電気の不足の和・売れて届かなかった割合の和・不足 5% 以上の島×ターン
- hydro: "気候帯|月" → [水力発電所×月, 使う水の和, 湖の水の和, 湖が空の発電所×月]（13 ターン目から。all だけ）
- watch: "財|買い手の分け|施設の種類|grp|period" → [買いたい量, 買えた量]（自動車・自動車部品・機械・鋼鉄。自動車が 2 割減った
  わけを見る）
- watch_market: "財|grp|period" → [買いたかった量, 売りたかった量, 売買の量, 作った量, 値段 ÷ 初めの値段の和, 島×ターン]
- watch_sellers: "財|売り手の分け|grp|period" → [売りに出た量, 売れた量]（trader は商社の輸入の荷）
- cars: "層|grp|period" → [人の和, 実質の所得 × 人の和, 欲しい台数の和, 持っている台数の和（どちらも 1000 分の 1 台）, 島×ターン]。
  実質の所得は household.base_income を 1 とした比で、欲しい台数はこの比で決まる（economy/needs.py の desired_cars）
- wage_real: "grp|period" → 実質の賃金（賃金の平均 ÷ 物価指数）の島×ターンの和
- makers: "施設の種類|止まったわけ|grp|period" → [施設×ターン, 稼働率の和]（同じ 4 つの財を作る施設。わけは施設の status）

    python shared_probe.py --arm off|cl|gr|all --scenario plan --seed 1 --turns 500 --name plf-gr-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, nature, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import month_of, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import needs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.turn import Engine

import line_part as lp

LINE = "market.clearance_line_rises"
GRADES = "firms.ranch_fishery_lumber_grades"
CHECKS = "firms.grade_checks"
FLOW = "climate.seasonal_flow"
SWITCHES = (LINE, GRADES, CHECKS, FLOW)
ARMS = {
    "off": (),
    "cl": (LINE,),
    "gr": (GRADES, CHECKS),
    "all": SWITCHES,
}
KINDS = ("farm", "ranch", "fishing_port", "lumber_camp")
GOODS = {"grain": "farm", "meat": "ranch", "fish": "fishing_port", "wood": "lumber_camp"}
PRICED = ("grain", "meat", "fish", "wood", "fuel", "machinery", "steel", "auto_parts", "automobile")
WATCH = ("automobile", "auto_parts", "machinery", "steel")
HYDRO = "hydro_power_plant"
WORN = 700  # 機械の割合（1000 分の 1）がこれを切った段階の施設を数える
BLACKOUT = 0.05  # 電気の不足がこれ以上の島×ターンを数える
SIDE_TURNS = 24  # 倒産・撤退の前の、値引きを見るターン数
ENDS = {"facility_bankrupt": 0, "facility_closed": 1}

add = lp._add


class Unmet(lp.Unmet):
    """買えなかった割合（line_part.py と同じ）に、WATCH の財の買い手ごとの量を足す。"""

    def __init__(self, market: Any, out: dict[str, Any]) -> None:
        super().__init__(market)
        self.detail: dict[
            int, tuple
        ] = {}  # 戻り値の dict の id → (その dict, {(分け, 施設の種類): [量, 約定]})
        self.watch = out
        self.turn = 1

    def install(self) -> None:
        super().install()
        market = self.market
        counted = market._by_group
        detail = self.detail

        def by_group(config, orders, filled, result=None):
            res = (
                counted(config, orders, filled) if result is None else counted(config, orders, filled, result)
            )
            rows: dict[tuple[str, str], list[int]] = {}
            for k, (order, party) in enumerate(orders):
                f = party.facility
                name = "public" if party.public else party.kind
                row = rows.setdefault((name, f.kind if f is not None else "-"), [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            detail[id(res)] = (res, rows)
            return res

        market._by_group = by_group
        orders = market.Market._car_orders

        def car_orders(this, island, ctx, books, layer, persons, income, *args, **kwargs):
            config = ctx.config
            row = self.watch["cars"].setdefault(f"{layer}|{self.key(island)}", [0, 0.0, 0, 0, 0])
            desired = needs.desired_cars(config, layer, persons, income)
            owned = needs.cars_owned(island, layer)
            for k, v in enumerate((persons, income * persons, desired, owned, 1)):
                row[k] += v
            return orders(this, island, ctx, books, layer, persons, income, *args, **kwargs)

        market.Market._car_orders = car_orders

    def key(self, island: Any) -> str:
        grp = "planned" if lp.regime_of(island) == "planned" else "other"
        return f"{grp}|{lp.period(self.turn)}"

    def new_turn(self, turn: int) -> None:
        super().new_turn()
        self.turn = turn
        self.detail.clear()

    def watched(self, island: Any, key: str, start: dict) -> None:
        for m in island.markets:
            if m.good not in WATCH:
                continue
            row = self.watch["watch_market"].setdefault(f"{m.good}|{key}", [0, 0, 0, 0, 0.0, 0])
            made = island.stats.get(f"production.{m.good}", 0) or 0
            price = m.price / start[m.good] if start.get(m.good) else 0.0
            for k, v in enumerate((m.demand, m.supply, m.volume, made, price, 1)):
                row[k] += v
            for name, (asked, sold) in m.sellers.items():
                row = self.watch["watch_sellers"].setdefault(f"{m.good}|{name}|{key}", [0, 0])
                row[0] += asked
                row[1] += sold
            got = self.detail.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            for (name, kind), (want, bought) in got[1].items():
                row = self.watch["watch"].setdefault(f"{m.good}|{name}|{kind}|{key}", [0, 0])
                row[0] += want
                row[1] += bought


class Sides:
    """倒産・撤退した施設が、その前に値引きの売りを出した側か、値引きの品を原料に買う側かを分ける。"""

    def __init__(self, out: dict[str, Any], sales: lp.Sales, defs: Any) -> None:
        self.out, self.sales, self.defs = out, sales, defs
        self.sold: dict[tuple[int, int], int] = {}  # (島, 施設) → 値引きの売りを出した最後のターン
        self.goods: dict[tuple[int, str], int] = {}  # (島, 財) → 値引きの売りが出た最後のターン
        self.places: dict[tuple[int, str, int, int], list[tuple[int, str]]] = {}

    def offers(self, turn: int) -> None:
        for island, fid, good in self.sales.offers:
            self.sold[island, fid] = turn
            self.goods[island, good] = turn

    def ended(self, island: Any, kind: str, args: dict, turn: int) -> None:
        near = turn - SIDE_TURNS
        found = self.places.get((island.id, args.get("facility"), args.get("x"), args.get("y")), [])
        seller = any(self.sold.get((island.id, fid), -(10**9)) >= near for fid, _ in found)
        buyer = False
        for _, recipe in found:
            made = self.defs.facilities[args["facility"]]["recipes"].get(recipe) or {}
            for good in made.get("inputs", {}):
                buyer = buyer or self.goods.get((island.id, good), -(10**9)) >= near
        side = {(1, 1): "both", (1, 0): "seller", (0, 1): "buyer"}.get((seller, buyer), "neither")
        add(self.out["sides"], f"{kind}|{side if found else 'unknown'}", 1)

    def remember(self, island: Any) -> None:
        for f in island.facilities:
            if f.built:
                place = (island.id, f.kind, *fac.position(f))  # 町の中の店は町のマス（ログの場所と同じ）
                self.places.setdefault(place, []).append((f.id, f.recipe))


def make_game(arm: str, path: str | None) -> Game:
    """切り替えを入れてから定義を読む（段階と季節の流れは、読み込みで定義に入る）。"""
    config = load_config(path or default_config_path())
    for name in SWITCHES:
        head, tail = name.split(".")
        if config.raw[head].get(tail) is not False:
            raise SystemExit(f"土台が違う: {name} = {config.raw[head].get(tail)!r}")
        config.raw[head][tail] = name in ARMS[arm]
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )


def main(argv: list[str]) -> int:
    arm, rest = lp.take(argv, "--arm")
    name, rest = lp.take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--name と --arm {'|'.join(ARMS)} が要る")
    out: dict[str, Any] = {"arm": arm, "args": rest, "turns": 0, "starved": 0}
    out |= {"real_gdp": 0.0, "population": 0, "cpi_mean": 0.0, "price_end": {}}
    for key in [
        "books",
        "goods",
        "spells",
        "ends",
        "sides",
        "series",
        "grades",
        "grade_logs",
        "fuel_short",
        "worn",
        "workers",
        "output_value",
        "island_turns",
        "unemployment",
        "food_short",
        "real_output",
        "real_output_goods",
        "real_gdp_by",
        "shortage",
        "short_supply",
        "blackout",
        "hydro",
        "watch",
        "watch_market",
        "watch_sellers",
        "cars",
        "wage_real",
        "makers",
    ]:
        out[key] = {}
    history: list[float] = []
    ref = Unmet(market_mod, out)
    ref.install()
    sales = lp.Sales(out)
    sales.install()
    prices0: dict[int, dict] = {}

    def load_game(path=None, *args, **kwargs):
        game = make_game(arm, path)
        defs, config = game.defs, game.config
        assert bool(fac.grade_steps(defs, "ranch")) == (GRADES in ARMS[arm])
        assert ("storage" in defs.facilities[HYDRO]["recipes"]["default"]["water"]) == (FLOW in ARMS[arm])
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        makers = {
            kind: {g for r in d["recipes"].values() for g in r["outputs"]} & set(WATCH)
            for kind, d in defs.facilities.items()
        }
        makers = {kind: goods for kind, goods in makers.items() if goods}
        sides = Sides(out, sales, defs)
        run = game.engine.run_turn

        def grades(f: Any, key: str) -> None:
            grade = fac.grade_of(f)
            add(out["grades"], f"{f.kind}|{grade}|{key}", 1)
            add(out["workers"], f"{f.kind}|{key}", f.workers)
            if grade:
                if f.economy.get(fac.FUEL_SHARE, fac.FULL) < fac.FULL:
                    add(out["fuel_short"], f"{f.kind}|{key}", 1)
                if fac.machine_ratio(f) < WORN:
                    add(out["worn"], f"{f.kind}|{key}", 1)

        def run_turn(world):
            ref.new_turn(world.turn + 1)
            sales.new_turn(world.turn + 1)
            report = run(world)
            t = sales.turn = world.turn
            p, month = lp.period(t), month_of(t)
            block = (t - 1) // lp.BLOCK * lp.BLOCK + 1
            out["turns"] += 1
            sides.offers(t)
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios: dict[str, list[float]] = {g: [] for g in PRICED}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                regime = lp.regime_of(island)
                grp = "planned" if regime == "planned" else "other"
                key = f"{grp}|{p}"
                start = prices0.get(island.id)
                if start is None:
                    start = prices0[island.id] = initial_prices(defs, config, island.resources)
                ref.island(island, key, start, food_goods)
                ref.watched(island, key, start)
                add(out["island_turns"], key, 1)
                add(out["unemployment"], key, float(s.get("unemployment", 0) or 0))
                add(out["food_short"], key, 1 if s.get("food.ratio", 1) < 1 else 0)
                add(out["wage_real"], key, float(s.get("wage.real", 0) or 0))
                short = float(s.get("power.shortage", 0) or 0)
                add(out["shortage"], key, short)
                add(out["short_supply"], key, float(s.get("power.short_supply", 0) or 0))
                add(out["blackout"], key, 1 if short >= BLACKOUT else 0)
                for f in island.facilities:
                    if not f.built:
                        continue
                    if f.kind in KINDS and fac.on_map(f):
                        grades(f, key)
                    if f.kind in makers and makers[f.kind] & set(
                        defs.facilities[f.kind]["recipes"][f.recipe]["outputs"]
                    ):
                        row = out["makers"].setdefault(f"{f.kind}|{f.status}|{key}", [0, 0])
                        row[0] += 1
                        row[1] += f.operating_rate
                    if f.kind == HYDRO and t > 12 and nature.FLOW in f.ext:
                        zone = f"{nature.climate_of(island)}|{month}"
                        row = out["hydro"].setdefault(zone, [0, 0, 0, 0])
                        lake = f.ext.get(nature.LAKE, 0)
                        for k, v in enumerate((1, f.ext[nature.FLOW]["release"], lake, lake == 0)):
                            row[k] += int(v)
                for good, kind in GOODS.items():
                    made = float(s.get(f"production.{good}", 0) or 0)
                    add(out["output_value"], f"{kind}|{key}", made * start.get(good, 0))
                for e in island.log:
                    kind = (e.args or {}).get("facility", "?")
                    if e.kind in ("grade_started", "grade_done"):
                        add(out["grade_logs"], f"{e.kind}|{kind}|{key}", 1)
                    elif e.kind in ENDS:
                        row = out["ends"].setdefault(f"{regime}|{block}|{kind}", [0, 0])
                        row[ENDS[e.kind]] += 1
                        sides.ended(island, e.kind, e.args, t)
                add(out["real_output"], key, gate.real_output(s, start))
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        good = k.removeprefix("production.")
                        add(out["real_output_goods"], f"{p}|{good}", v * start.get(good, 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                if grp == "other":
                    for g in PRICED:
                        now = island.economy.prices.get(g)
                        if now and start.get(g):
                            ratios[g].append(now / start[g])
            sides.places.clear()
            for island in world.islands.values():
                sides.remember(island)
            sales.close_turn(world.islands)
            out["price_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items() if v}
            history.append(gdp)
            out["real_gdp"] = sum(history[-50:]) / len(history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            if t % lp.BLOCK == 0:
                out["series"][str(t)] = [out["real_gdp"], int(pop), out["cpi_mean"]]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for turns in sales.runs.values():
        sales.end(None, turns)
    out.update(ref.out)
    with open(f"{name}.probe.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    total = [round(sum(row[k] for row in out["books"].values())) for k in range(7)]
    print("simulate の戻り値", code, "値引き", json.dumps(total), "実質 GDP", round(out["real_gdp"]))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.probe.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
