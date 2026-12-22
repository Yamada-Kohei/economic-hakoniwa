"""商社の買う圏・売る圏の選び直し（FX-107、trade.fresh_bloc_choice）と、2 番目の圏からの輸入
（FX-108、trade.second_bloc_import）を、貿易圏を重ねた世界で比べる測り。腕は 3 つ: 切（off）・
段 1（one、FX-107 だけ入）・段 1＋段 2（two、両方入）。計算は版のままで、台本は切り替えだけを
config の raw に書く。

標準の計画（autoplan.plan_trade）は貿易の始まった島を全部 1 つの圏に入れるので、2 つ以上の圏に入る
島がなく、この直しでは計算が 1 つも変わらない。だから圏の命令だけを差し替えて、圏を重ねる（3 つの
腕で同じ命令）:
- overlap3（名前の o）: 島の東西の順に、西半分・真ん中の半分・東半分の 3 つの圏。真ん中の島は 2 つの
  圏に入る
- public（名前の p）: 公開の世界のターン 330 の入り方（圏に入る 29 島の型を、島の番号の順に
  当てる）。29 島のうち 19 島が 2 つ以上の圏に入る形

simulate を --gate --out つきで回し、毎ターン数える（<name>.fx107.json。読むだけで、計算は
変えない）。
キーは「計画経済 planned か ほか other | 2 つ以上の圏 multi か、それより少ない single | 期間」。
額は、財の決まった値段（initial_prices）で足す:
- 輸入: 注文した額 ordered・買えた額 got、注文の数（出した・売りの 0 の圏に出した・前のターンと圏が
  替わった）
- 届かなかった額 short（5% 以上届かない注文）と、そのうち同じ島の入っている別の圏に、引き合って
  払える売れ残りがあった額 alt（5 ターンに 1 回。月の偏りが出ないよう、12 と割り切れない間）
- 輸出: 売りに出した額 offered・圏で売れた額 sold と、売れ残りのうち別の圏に買い残しがあった額
  sell_alt（5 ターンに 1 回）
- 市場経済・混合経済の商社の輸入の注文が止まったわけ why（額。段 3 を始めるかの線に使う）
- 2 つ以上の圏に分けた注文の数と、1 つ目でない圏に出した額 split
- 島の市場の買いたい量 home_demand と、そのうち商社の輸出の買いを除いて買えなかった量 home_unmet
  （貿易できる財だけ。額）
- 商社の数・閉じた数・倒産した数、廃棄した荷の額 trader_waste、赤字の商社の赤字の和 trader_loss と
  損益の和 trader_profit（どちらも島の物価指数で割る）
- 国際収支の食い違い、世界の確かめの問題、実質 GDP（島の組ごとの和 real_gdp も）・人口・物価指数、
  計算の秒数
- 参考の欄「買いたい量のうち買えなかった割合」（unmet_reference.py をそのまま使う。キーは unmet_*）

--arm time は、3 つの腕の世界を同じプログラムの中で 1 ターンずつ交互に回し、1 ターンの計算の時間
（CPU）だけを比べる（<name>.json と <name>.fx107.json に同じ物を書く）。

    python fx107_probe.py --arm off|one|two --pattern overlap3|public --scenario plan --seed 1 \
        --turns 500 --name fx107-two-plan-p-s1
    python fx107_probe.py --arm time --pattern public --scenario plan --seed 1 --turns 200 \
        --name fx107-time-plan-p-s1
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from unmet_reference import Unmet  # noqa: E402

from hakoniwa_core import autoplan, measure, simulate  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.game import load_game as load_plain_game  # noqa: E402
from hakoniwa_core.modules import market as market_mod  # noqa: E402
from hakoniwa_core.modules import trade as trade_mod  # noqa: E402
from hakoniwa_core.modules.trade import check  # noqa: E402
from hakoniwa_core.trade import blocs as blocs_mod  # noqa: E402
from hakoniwa_core.trade import fx as fxrates  # noqa: E402
from hakoniwa_core.trade import traders  # noqa: E402
from hakoniwa_core.units import BASIS, QUANTITY_SCALE  # noqa: E402

ARMS = {"off": (False, False), "one": (True, False), "two": (True, True)}
# 公開の世界のターン 330 の圏の入り方（圏に入る 29 島。圏の番号だけで、島の番号も名前も入れない）
PUBLIC = [
    [1, 2, 4], [2], [2], [2], [4, 8], [2], [2, 4, 8], [2, 4], [1, 2, 3, 4, 8], [1, 2, 3, 4],
    [4], [2], [1, 2], [4, 8], [2, 4], [4, 5], [4], [4], [1, 2, 4, 8], [1, 2, 3, 4, 8],
    [2, 3, 4], [3, 4], [4, 6], [4, 8], [4], [1, 2, 4, 7, 8], [8], [1, 3, 4, 5, 6], [2, 4],
]  # fmt: skip
SAMPLE = 5  # 別の圏の売れ残り・買い残しを数える間（ターン）
SHORT = 20  # 注文の 1/20（5%）以上届かなければ、足りなかったと数える
LAST = 50  # 実質 GDP を平均する最後のターン数
LOGS = ("facility_closing", "facility_bankrupt")  # 施設を閉じた・倒産した記録


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_300" if t <= 300 else "t301_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str, default: str | None = None) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


# --- 圏を重ねる標準の計画 ---------------------------------------------------------------


def members_of(pattern: str, world, ready: list[int]) -> dict[str, list[int]]:
    """圏の名前 → 入る島（ready は貿易の始まった島）。"""
    if pattern == "overlap3":
        order = sorted(ready, key=lambda i: (world.islands[i].wx, i))
        n = len(order)
        west, middle, east = order[: n // 2], order[n // 4 : n - n // 4], order[n // 2 :]
        return {"西圏": west, "中圏": middle, "東圏": east}
    out = defaultdict(list)
    for k, i in enumerate(sorted(ready)):
        for b in PUBLIC[k % len(PUBLIC)]:
            out[f"圏{b}"].append(i)
    return {k: v for k, v in sorted(out.items()) if len(v) >= 2}


def overlapped_plan(pattern: str):
    """autoplan.plan_trade の代わり（圏を作る・入る命令だけ。ほかの決まりは元と同じ）。"""

    def plan_trade(world, defs, config):
        ready = [
            i
            for i in world.island_ids()
            if world.islands[i].has_economy and autoplan.trade.started(world.islands[i])
        ]
        if len(ready) < 2:
            return {}
        existing = {b["name"]: b for b in blocs_mod.blocs(world)}
        reps = {b["rep"] for b in blocs_mod.blocs(world)}
        creating: set[str] = set()
        joining: dict[int, set] = defaultdict(set)
        for i in ready:
            for o in world.islands[i].orders:
                if o.status != autoplan.ORDER_PENDING:
                    continue
                if o.kind == "create_bloc":
                    creating.add(o.payload.get("name"))
                    reps.add(i)
                elif o.kind == "join_bloc":
                    joining[i].add(o.payload.get("bloc"))
        plans: dict[int, list] = {}
        for name, members in members_of(pattern, world, ready).items():
            if len(members) < 2:
                continue
            bloc = existing.get(name)
            if bloc is None:
                if name in creating:
                    continue
                free = [i for i in members if i not in reps] or members
                founder = max(free, key=lambda i: (autoplan.population_of(world.islands[i]), -i))
                reps.add(founder)
                plans.setdefault(founder, []).append(("create_bloc", {"name": name, "open": True}))
                continue
            for i in members:
                if (
                    i not in bloc["members"]
                    and i not in bloc["applicants"]
                    and bloc["id"] not in joining[i]
                ):
                    plans.setdefault(i, []).append(("join_bloc", {"bloc": bloc["id"]}))
        return plans

    return plan_trade


def set_arm(config, arm: str) -> None:
    fresh, second = ARMS[arm]
    config.raw["trade"]["fresh_bloc_choice"] = fresh
    config.raw["trade"]["second_bloc_import"] = second


# --- 数える -----------------------------------------------------------------------------


class Counter:
    """1 ターンの注文と売りを、貿易の段の中の入り口を包んで控え、ターンの後に数える。"""

    def __init__(self) -> None:
        self.orders: list[tuple] = []  # (圏, 財, 島, 商社, 注文, 買えた量, 指値)
        self.offers: list[tuple] = []  # (圏, 財, 島, 出した量, 売れた量, 指値)
        self.sells: tuple = ([], [])
        self.last: dict[tuple, tuple] = {}  # (島, 財) → (ターン, 注文を出した圏)
        self.out: dict[str, dict] = {
            k: {}
            for k in (
                "ordered", "got", "orders_n", "nosupply_n", "seq_n", "moved_n", "short", "alt",
                "offered", "sold", "sell_left", "sell_alt", "why", "split_n", "split_second",
                "home_demand", "home_unmet", "traders", "traders_closed", "trader_waste",
                "trader_loss", "trader_profit", "island_turns", "real_gdp",
            )
        }  # fmt: skip

    def install(self) -> None:
        cls = trade_mod._Round
        refund, drop, record = cls._refund, cls._drop_blocked, cls._record_bloc
        me = self

        def _refund(self, bloc, good, placed, got, price, *rest):
            for order, bid in placed:
                bought = min(order.quantity, got.get(id(order), 0))
                me.orders.append(
                    (bloc["id"], good, bid.island, bid.facility.id, order.quantity, bought)
                )
            return refund(self, bloc, good, placed, got, price, *rest)

        def _drop_blocked(self, good, buys, sells, bids, asks):
            res = drop(self, good, buys, sells, bids, asks)
            me.sells = (res[1], res[3])
            return res

        def _record_bloc(self, bloc, good, price, result, volume):
            (sells, asks), me.sells = me.sells, ([], [])
            for order, ask, sold in zip(sells, asks, result.sold, strict=True):
                me.offers.append(
                    (bloc["id"], good, ask.island, order.quantity, sold, order.limit or 0)
                )
            return record(self, bloc, good, price, result, volume)

        cls._refund, cls._drop_blocked, cls._record_bloc = _refund, _drop_blocked, _record_bloc

    def new_turn(self) -> None:
        self.orders.clear()
        self.offers.clear()

    def count(self, world, defs, config, price0: dict[str, int]) -> None:
        t = world.turn
        out = self.out
        p = period(t)
        group = {}
        for i, island in world.islands.items():
            if not island.has_economy:
                continue
            planned = traders.is_planned(island)
            multi = len(traders.views(island)) > 1
            group[i] = f"{'planned' if planned else 'other'}|{'multi' if multi else 'single'}|{p}"
            add(out["island_turns"], group[i], 1)
            cpi = float(island.stats.get("cpi", 0) or 0)
            if cpi:
                gdp = float(island.stats.get("gdp", 0) or 0) * 100.0 / cpi
                add(out["real_gdp"], group[i], gdp)
        value = {g: v / QUANTITY_SCALE for g, v in price0.items()}
        by_bloc = {b["id"]: b for b in blocs_mod.blocs(world)}
        self._home(world, defs, group, value)
        self._imports(world, defs, config, t, group, value, by_bloc)
        self._exports(world, t, group, value, by_bloc)
        self._traders(world, config, t, group, value)

    def _home(self, world, defs, group, value) -> None:
        """島の市場で、買いたい量と買えなかった量（貿易できる財だけ。商社の輸出の買いは除く）。"""
        goods = set(trade_mod.tradable_goods(defs))
        for i, key in group.items():
            island = world.islands[i]
            for record in island.markets:
                if record.good not in goods or record.demand <= 0:
                    continue
                v = value.get(record.good, 0)
                add(self.out["home_demand"], key, record.demand * v)
                add(self.out["home_unmet"], key, traders.home_unmet(island, record) * v)

    def _imports(self, world, defs, config, t, group, value, by_bloc) -> None:
        out = self.out
        placed: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
        by_trader: dict[tuple, dict[int, int]] = defaultdict(dict)
        for bloc, good, i, fid, qty, got in self.orders:
            row = placed[(i, good, bloc)]
            row[0] += qty
            row[1] += got
            parts = by_trader[(i, fid, good)]
            parts[bloc] = parts.get(bloc, 0) + qty
        for (i, fid, good), parts in by_trader.items():
            if len(parts) < 2 or i not in group:
                continue
            f = next((x for x in world.islands[i].facilities if x.id == fid), None)
            first = traders.goods_of(f).get(good, {}).get("bm") if f is not None else None
            if first not in parts:  # 次のターンの圏に替わった後なら、量の一番多い圏を 1 つ目とみる
                first = max(parts, key=parts.get)
            add(out["split_n"], group[i], 1)
            rest = sum(q for b, q in parts.items() if b != first)
            add(out["split_second"], group[i], rest * value.get(good, 0))
        now: dict[tuple, set] = defaultdict(set)
        for (i, good, bloc), (qty, got) in placed.items():
            if i not in group:
                continue
            key, v = group[i], value.get(good, 0)
            add(out["ordered"], key, qty * v)
            add(out["got"], key, got * v)
            add(out["orders_n"], key, 1)
            if not by_bloc[bloc].get("supply", {}).get(good, 0):
                add(out["nosupply_n"], key, 1)
            before = self.last.get((i, good))
            if before is not None and before[0] == t - 1:
                add(out["seq_n"], key, 1)
                if bloc not in before[1]:
                    add(out["moved_n"], key, 1)
            now[(i, good)].add(bloc)
        for key, blocs in now.items():
            self.last[key] = (t, blocs)
        if t % SAMPLE:
            return
        for (i, good, bloc), (qty, got) in sorted(placed.items()):
            short = qty - got
            if i not in group or short * SHORT < qty:
                continue
            island, v = world.islands[i], value.get(good, 0)
            add(out["short"], group[i], short * v)
            if len(traders.views(island)) < 2:
                continue
            other = 0
            for key in traders.views(island):
                b = by_bloc.get(int(key))
                if b is None or b["id"] == bloc:
                    continue
                left = b.get("supply", {}).get(good, 0) - b.get("volume", {}).get(good, 0)
                if left > 0 and self._would_buy(island, defs, config, key, good):
                    other += left
            add(out["alt"], group[i], min(short, other) * v)

    @staticmethod
    def _would_buy(island, defs, config, key: str, good: str) -> bool:
        """圏 key だけなら、その財の輸入が引き合い、決済通貨も払えるか（様子はすぐ戻す）。"""
        state = traders.island_state(island)
        full, far = state["blocs"], state.pop(traders.FAR, None)
        if full[key]["currency"] not in traders.payable_currencies(island, config):
            if far is not None:
                state[traders.FAR] = far
            return False
        state["blocs"] = {key: full[key]}
        try:
            p = traders.prospects(island, defs, config, only=good).get(good)
        finally:
            state["blocs"] = full
            if far is not None:
                state[traders.FAR] = far
        if p is None or p.import_bloc is None:
            return False
        return traders.is_planned(island) or traders.importable(p)

    def _exports(self, world, t, group, value, by_bloc) -> None:
        out = self.out
        rows: dict[tuple, list[int]] = defaultdict(lambda: [0, 0, 0])
        for bloc, good, i, qty, sold, limit in self.offers:
            row = rows[(i, good, bloc)]
            row[0] += qty
            row[1] += sold
            row[2] = max(row[2], limit)
        for (i, good, bloc), (qty, sold, limit) in rows.items():
            if i not in group:
                continue
            key, v = group[i], value.get(good, 0)
            add(out["offered"], key, qty * v)
            add(out["sold"], key, sold * v)
            left = qty - sold
            if t % SAMPLE or left * SHORT < qty:
                continue
            add(out["sell_left"], key, left * v)
            island = world.islands[i]
            floor = limit * fxrates.rate(island, by_bloc[bloc]["currency"]) // BASIS
            other = 0
            for k in traders.views(island):
                b = by_bloc.get(int(k))
                if b is None or b["id"] == bloc:
                    continue
                want = b.get("demand", {}).get(good, 0) - b.get("volume", {}).get(good, 0)
                price = b["prices"].get(good, 0)
                if want > 0 and price * fxrates.rate(island, b["currency"]) // BASIS >= floor:
                    other += want
            add(out["sell_alt"], key, min(left, other) * v)

    def _traders(self, world, config, t, group, value) -> None:
        out = self.out
        kind = config.get("trade.trader_facility")
        for i, key in group.items():
            island = world.islands[i]
            ids = {f.id for f in traders.traders_of(island, config)}
            index = float(island.stats.get("cpi", 0) or 0) / 100.0 or 1.0
            for row in island.books:
                if row.facility in ids:
                    profit = row.items.get("profit", 0) / index
                    add(out["trader_profit"], key, profit)
                    if profit < 0:
                        add(out["trader_loss"], key, -profit)
            for f in traders.traders_of(island, config):
                add(out["traders"], key, 1)
                if key.startswith("planned"):
                    continue
                for good, item in traders.goods_of(f).items():
                    tried = item.get(traders.IMPORT_TRY)
                    if not tried or tried[0] != t:
                        continue
                    add(out["why"], f"{item.get('why')}|{key}", tried[1] * value.get(good, 0))
            for e in island.log:
                if e.kind in LOGS and e.args.get("facility") == kind:
                    add(out["traders_closed"], f"{e.kind}|{key}", 1)
                elif e.kind == "trader_written_off":  # 売れ残って廃棄した荷（量は見せる前の単位）
                    units = float(e.args["amount"]) * QUANTITY_SCALE
                    add(out["trader_waste"], key, units * value.get(e.args["good"], 0))


# --- 回す -------------------------------------------------------------------------------


def run_arm(arm: str, pattern: str, name: str, rest: list[str]) -> int:
    out: dict = {
        "arm": arm, "pattern": pattern, "args": rest, "turns": 0, "blocs": [],
        "bop_mismatch": 0, "bop_first": [], "check_problem_turns": 0, "check_first": [],
        "real_gdp_last": 0.0, "population": 0, "price_index": 0.0, "seconds": {}, "series": [],
    }  # fmt: skip
    counter = Counter()
    counter.install()
    ref = Unmet(market_mod)
    ref.install()
    prices0: dict[int, dict] = {}
    history: list[float] = []
    box: dict = {}
    measure.plan_trade = overlapped_plan(pattern)
    original_load = simulate.load_game

    def load_game(path=None):
        game = original_load(path)
        defs, config = game.defs, game.config
        set_arm(config, arm)
        box["price0"] = initial_prices(defs, config)
        food = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            counter.new_turn()
            ref.new_turn()
            t0 = time.process_time()
            report = run(world)
            add(out["seconds"], period(world.turn), time.process_time() - t0)
            counter.count(world, defs, config, box["price0"])
            count_world(world, defs, config, food)
            return report

        game.engine.run_turn = run_turn
        return game

    def count_world(world, defs, config, food) -> None:
        t = world.turn
        p = period(t)
        out["turns"] = t
        problems = check(world)
        if problems:
            out["check_problem_turns"] += 1
            if len(out["check_first"]) < 5:
                out["check_first"].append([t, problems[:3]])
        gdp, pop, cpis = 0.0, 0, []
        for i, island in sorted(world.islands.items()):
            if not island.has_economy:
                continue
            s = island.stats
            if "bop.current" in s and s["bop.current"] != s.get("bop.financial"):
                out["bop_mismatch"] += 1
                if len(out["bop_first"]) < 5:
                    out["bop_first"].append([t, i, s["bop.current"], s.get("bop.financial")])
            if i not in prices0:
                prices0[i] = initial_prices(defs, config, island.resources)
            grp = "planned" if traders.is_planned(island) else "other"
            ref.island(island, f"{grp}|{p}", prices0[i], food)
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                cpis.append(cpi)
            pop += sum(tile.population for tile in island.tiles)
        history.append(gdp)
        out["real_gdp_last"] = sum(history[-LAST:]) / len(history[-LAST:])
        out["population"] = pop
        out["price_index"] = sum(cpis) / len(cpis) if cpis else 0.0
        if t % 25 == 0:
            out["blocs"] = [len(b["members"]) for b in blocs_mod.blocs(world)]
            got = sum(v for k, v in counter.out["got"].items() if "|multi|" in k)
            out["series"].append(
                {"turn": t, "real_gdp": gdp, "population": pop, "got_multi": got}  # got は累計
            )

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(counter.out)
    out.update(ref.out)
    with open(f"{name}.fx107.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code)
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fx107.json") else 1


def run_time(pattern: str, name: str, rest: list[str]) -> int:
    """3 つの腕の世界を、同じプログラムの中で 1 ターンずつ交互に回して、計算の時間を比べる。"""
    from hakoniwa_core.state.generate import generate_world

    scenario = measure.SCENARIOS[take(rest, "--scenario", "plan")[0]]
    seed, turns = int(take(rest, "--seed", "1")[0]), int(take(rest, "--turns", "200")[0])
    islands = int(take(rest, "--islands", str(scenario.islands))[0])
    measure.plan_trade = overlapped_plan(pattern)
    worlds = {}
    for arm in ARMS:
        game = load_plain_game(None)
        set_arm(game.config, arm)
        worlds[arm] = (game, generate_world(seed, islands, game.config, game.defs))
    seconds: dict[str, dict[str, float]] = {arm: {} for arm in ARMS}
    order = list(ARMS)
    for t in range(1, turns + 1):
        for arm in order:
            game, world = worlds[arm]
            measure.queue_scenario_orders(world, scenario, game.defs, game.config)
            t0 = time.process_time()
            game.engine.run_turn(world)
            add(seconds[arm], period(t), time.process_time() - t0)
            for island in world.islands.values():
                island.scratch.clear()
                island.journal.clear()
                island.books.clear()
        order = order[1:] + order[:1]  # 回す順の癖が出ないよう、ターンごとにずらす
    out = {"arm": "time", "pattern": pattern, "args": rest, "turns": turns, "seconds": seconds}
    for path in (f"{name}.json", f"{name}.fx107.json"):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False)
    off = sum(v for k, v in seconds["off"].items() if k != "t1_60") or 1.0
    ratios = {
        arm: round(sum(v for k, v in s.items() if k != "t1_60") / off, 4)
        for arm, s in seconds.items()
    }
    print("計算の時間（61 ターン目から後、切に対する比）", ratios)
    return 0


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    pattern, rest = take(rest, "--pattern")
    name, rest = take(rest, "--name")
    if arm not in (*ARMS, "time") or pattern not in ("overlap3", "public") or not name:
        print("--arm off|one|two|time・--pattern overlap3|public・--name が要る", file=sys.stderr)
        return 2
    if arm == "time":
        return run_time(pattern, name, rest)
    return run_arm(arm, pattern, name, rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
