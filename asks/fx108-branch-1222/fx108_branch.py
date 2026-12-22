"""2 番目の圏からの輸入（FX-108、trade.second_bloc_import。段 2）を、同じ世界の途中から枝分かれ
させて比べる測り。商社の圏の選び直し（FX-107、trade.fresh_bloc_choice。段 1）を途中のターンから
入にした時の確かめも、同じ台本でする。

1 回目の測り fx107-bloc-choice-1222 は、初めのターンから別々に進めた世界を比べた。世界の道筋が
分かれるので、島の市場で買えなかった割合は 16 組でも ±3.7% 揺れ、線の幅（2%）より大きかった。
この台本は、土台の世界を進め、決めたターン（--points）ごとにまるごと写し、写しだけ切り替えを足して、
土台と一緒に --window ターン進めて比べる。写した時は同じ世界なので、差のほとんどは切り替えから
来る。途中のターンから入にするのは、公開の世界と同じ形でもある。

--arms に「土台,枝」を書く（off 両方切・one 段 1 だけ入・two 両方入）:
- one,two: 段 1 が入の世界に、途中から段 2 を足す
- off,one: 両方切の世界に、途中から段 1 を足す

圏の重ね方（--pattern）と数え方は fx107_probe.py をそのまま使う（標準の計画は圏が 1 つで、
この 2 つを入れても計算が変わらないので、圏の命令だけを差し替える）。島の組（計画経済か・2 つ以上の
圏か）は写した時の形で決め、枝でも同じ島を数える。期間は、写してから 1〜12 ターン目が w1、
その後が w2。

キーは「計画経済 planned か ほか other | 2 つ以上の圏 multi か single | b<写したターン>.<期間>」。
fx107_probe.py の数に足す物:
- 財ごとの、買いたい量 good_demand・買えなかった量 good_unmet・届いた輸入 good_got（額。
  キーの頭に財）
- 枝の終わりの人口と物価指数 ends
- 土台の世界の、扱える重さで止まった輸入の額と、その島で次の商社が開かなかったわけ cap_why
  （setup.entry の順に見て、初めに当たった決まり。61 ターン目から、枝の外のターンも。段 3 の
  得意な品と圏と、商社の数を増やすのと、どちらを先に見るかの材料）

    python fx108_branch.py --arms one,two --pattern overlap3|public --scenario plan --seed 1 \\
        --points 100,180,260,340,420 --window 60 --name fx108-two-plan-p-s1
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fx107_probe as probe  # noqa: E402
from fx107_probe import add, period, take  # noqa: E402
from unmet_reference import Unmet  # noqa: E402

from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core import measure  # noqa: E402
from hakoniwa_core.economy import is_stopped  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.game import load_game  # noqa: E402
from hakoniwa_core.modules import market as market_mod  # noqa: E402
from hakoniwa_core.modules import trade as trade_mod  # noqa: E402
from hakoniwa_core.modules.trade import check  # noqa: E402
from hakoniwa_core.simulate import world_digest  # noqa: E402
from hakoniwa_core.state.generate import generate_world  # noqa: E402
from hakoniwa_core.trade import blocs as blocs_mod  # noqa: E402
from hakoniwa_core.trade import setup, traders, traders_of  # noqa: E402
from hakoniwa_core.units import QUANTITY_SCALE  # noqa: E402

FIRST = 12  # 写してからこのターンまでは w1（切り替えた直後）、その後は w2
CAP_FROM = 61  # 扱える重さの記録を始めるターン
GOODS = ("good_demand", "good_unmet", "good_got")


class Lane(probe.Counter):
    """1 つの腕の数え。注文と売りの控えは、包んだ入り口（hook）と同じ入れ物を読む。"""

    def __init__(self, hook: probe.Counter) -> None:
        super().__init__()
        self.orders, self.offers = hook.orders, hook.offers
        self.out.update({k: {} for k in GOODS})
        self.unmet: dict[str, dict] = {k: {} for k in Unmet(None).out}
        self.ends: dict[str, dict] = {}
        self.bop_mismatch = 0
        self.problem_turns = 0
        self.seconds = 0.0

    def tally(self, world, defs, config, price0, kinds: dict[int, str], label: str) -> None:
        group = {i: f"{k}|{label}" for i, k in kinds.items() if world.islands[i].has_economy}
        for i, key in group.items():
            stats = world.islands[i].stats
            add(self.out["island_turns"], key, 1)
            cpi = float(stats.get("cpi", 0) or 0)
            if cpi:
                add(self.out["real_gdp"], key, float(stats.get("gdp", 0) or 0) * 100.0 / cpi)
        value = {g: v / QUANTITY_SCALE for g, v in price0.items()}
        by_bloc = {b["id"]: b for b in blocs_mod.blocs(world)}
        self._home(world, defs, group, value)
        self._goods(world, defs, group, value)
        self._imports(world, defs, config, world.turn, group, value, by_bloc)
        self._exports(world, world.turn, group, value, by_bloc)
        self._traders(world, config, world.turn, group, value)

    def _goods(self, world, defs, group, value) -> None:
        goods = set(trade_mod.tradable_goods(defs))
        for i, key in group.items():
            island = world.islands[i]
            for record in island.markets:
                if record.good not in goods or record.demand <= 0:
                    continue
                v, k = value.get(record.good, 0), f"{record.good}|{key}"
                add(self.out["good_demand"], k, record.demand * v)
                add(self.out["good_unmet"], k, traders.home_unmet(island, record) * v)
        for _, good, i, _, _, got in self.orders:
            if i in group:
                add(self.out["good_got"], f"{good}|{group[i]}", got * value.get(good, 0))


def kinds_of(world) -> dict[int, str]:
    """経済のある島 → 島の組。"""
    out = {}
    for i, island in world.islands.items():
        if island.has_economy:
            planned = "planned" if traders.is_planned(island) else "other"
            out[i] = f"{planned}|{'multi' if len(traders.views(island)) > 1 else 'single'}"
    return out


def no_more_traders(island, defs, config) -> str:
    """動いている商社のある島で、次の民営の商社が開かないわけ（setup.entry の順に見て、初めに
    当たった決まり。読むだけ）。"""
    kind = config.get("trade.trader_facility")
    current = [f for f in island.facilities if f.kind == kind]
    working = [f for f in current if f.built and not is_stopped(f)]
    working = [f for f in working if not traders.awaiting_cargo(f)]
    limit = fac.island_limit(defs, island, kind)
    if not working:
        return "no_trader"
    if limit is not None and len(current) >= limit:
        return "limit"  # 島に置ける数の上限
    if any(not f.built for f in current):
        return "building"  # 前の 1 社がまだ建っている
    active = [f for f in traders_of(island, config) if not traders.awaiting_cargo(f)]
    busy = [traders.volume_share(config, f) for f in active]
    if not busy or min(len(f.economy["trade"].get("volume", [])) for f in active) < config.get(
        "trade.entry_turns"
    ):
        return "young"  # 記録のターン数が足りない
    if sum(busy) / len(busy) <= config.get("trade.entry_threshold") and not setup._missed_pays(
        island, defs, config
    ):
        return "not_paying"  # 扱った重さが 8 割に届かず、取り逃した儲けも参入の線に届かない
    if not setup.owners_can_fund(island, defs, config):
        return "funds"  # 資産を持つ層が出資できない
    if setup._free_office(island, defs, kind) is None:
        return "office"  # 空いたオフィス街のマスがない
    return "open"  # 次の参入の段で開く


def count_capacity(world, defs, config, price0, out: dict) -> None:
    """扱える重さで止まった輸入の額を、その島で次の商社が開かなかったわけごとに足す。"""
    for island in world.islands.values():
        if not island.has_economy or traders.is_planned(island):
            continue
        tried = stopped = 0.0
        for f in traders_of(island, config):
            for good, item in traders.goods_of(f).items():
                row = item.get(traders.IMPORT_TRY)
                if not row or row[0] != world.turn:
                    continue
                amount = row[1] * price0.get(good, 0) / QUANTITY_SCALE
                tried += amount
                if item.get("why") == trade_mod.WHY_CAPACITY:
                    stopped += amount
        p = period(world.turn)
        add(out, f"tried|{p}", tried)
        if stopped:
            add(out, f"{no_more_traders(island, defs, config)}|{p}", stopped)


def main(argv: list[str]) -> int:
    arms, rest = take(argv, "--arms")
    pattern, rest = take(rest, "--pattern")
    name, rest = take(rest, "--name")
    scene, rest = take(rest, "--scenario", "plan")
    seed, rest = take(rest, "--seed", "1")
    points, rest = take(rest, "--points", "")
    window, rest = take(rest, "--window", "60")
    scenario = measure.SCENARIOS[scene]
    islands, rest = take(rest, "--islands", str(scenario.islands))
    names = (arms or "").split(",")
    marks, span = [int(p) for p in points.split(",") if p], int(window)
    ok = len(names) == 2 and set(names) <= set(probe.ARMS) and names[0] != names[1]
    if rest or not ok or pattern not in ("overlap3", "public") or not name or not marks:
        print("--arms 土台,枝・--pattern overlap3|public・--name・--points が要る", file=sys.stderr)
        return 2
    if any(b - a < span for a, b in zip(marks, marks[1:], strict=False)):
        print("枝が重なる: --points の間は --window 以上にする", file=sys.stderr)
        return 2

    measure.plan_trade = probe.overlapped_plan(pattern)
    hook = probe.Counter()
    hook.install()
    ref = Unmet(market_mod)
    ref.install()
    games, lanes = {}, {}
    for arm in names:
        games[arm], lanes[arm] = load_game(None), Lane(hook)
        probe.set_arm(games[arm].config, arm)
    trunk, branch = names
    defs = games[trunk].defs
    price0 = initial_prices(defs, games[trunk].config)
    food = {g for g, d in defs.goods.items() if "food" in d}
    prices0: dict[int, dict] = {}
    cap: dict[str, float] = {}

    def step(arm: str, world, kinds: dict[int, str] | None = None, label: str = "") -> None:
        game, lane = games[arm], lanes[arm]
        measure.queue_scenario_orders(world, scenario, game.defs, game.config)
        hook.new_turn()
        ref.new_turn()
        t0 = time.process_time()
        game.engine.run_turn(world)
        if kinds is not None:
            lane.seconds += time.process_time() - t0
            lane.tally(world, defs, game.config, price0, kinds, label)
            lane.problem_turns += bool(check(world))
            ref.out = lane.unmet
            for i, kind in kinds.items():
                island = world.islands[i]
                if not island.has_economy:
                    continue
                s = island.stats
                if "bop.current" in s and s["bop.current"] != s.get("bop.financial"):
                    lane.bop_mismatch += 1
                if i not in prices0:
                    prices0[i] = initial_prices(defs, game.config, island.resources)
                ref.island(island, f"{kind.replace('|', '.')}|{label}", prices0[i], food)
        if arm == trunk and world.turn >= CAP_FROM:
            count_capacity(world, defs, game.config, price0, cap)
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()

    base = generate_world(int(seed), int(islands), games[trunk].config, defs)
    blocs_at: dict[int, list[int]] = {}
    for mark in marks:
        while base.turn < mark:
            step(trunk, base)
        kinds = kinds_of(base)
        blocs_at[mark] = [len(b["members"]) for b in blocs_mod.blocs(base)]
        worlds = {trunk: base, branch: copy.deepcopy(base)}
        for lane in lanes.values():
            lane.last = {}  # 前のターンの圏は、枝ごとに数え直す
        order = [trunk, branch]
        for k in range(1, span + 1):
            label = f"b{mark}.{'w1' if k <= FIRST else 'w2'}"
            for arm in order:
                step(arm, worlds[arm], kinds, label)
            order.reverse()  # 計算の時間に、回す順の癖が出ないように
        for arm, world in worlds.items():
            alive = [world.islands[i] for i in kinds if world.islands[i].has_economy]
            cpis = [float(island.stats.get("cpi", 0) or 0) for island in alive]
            lanes[arm].ends[f"b{mark}"] = {
                "population": sum(t.population for island in alive for t in island.tiles),
                "price_index": sum(cpis) / max(1, len(cpis)),
                "islands": len(alive),
            }
        print(f"枝 {mark}: 圏 {blocs_at[mark]}、島 {len(kinds)}", flush=True)
    out = {
        "trunk": trunk, "branch": branch, "pattern": pattern, "scenario": scene,
        "seed": int(seed), "islands": int(islands), "points": marks, "window": span,
        "first": FIRST, "blocs": blocs_at, "cap_why": cap, "digest": world_digest(base),
        "lanes": {
            arm: {
                **lane.out, **lane.unmet, "ends": lane.ends, "seconds": lane.seconds,
                "bop_mismatch": lane.bop_mismatch, "check_problem_turns": lane.problem_turns,
            }
            for arm, lane in lanes.items()
        },
    }  # fmt: skip
    with open(f"{name}.fx108.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("終わり", base.turn, out["digest"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
