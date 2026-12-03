"""物価指数（CPI）がゼロ近くに落ちる島を探す調べ（測りの集計で実質 GDP が跳ねる穴の原因の調べ）。

default-on-ship-reqb-1202 の「長い」組（plan 種 17〜22・1200 ターン、切）と同じ版・同じ種で回し、
物価指数を足す関数（hakoniwa_core.economy.stats.update_cpi）を包んで、島ごと・ターンごとに次を残す。
ゲームの計算は変えない（包みは入力を読んで、元の関数をそのまま呼ぶだけ）。

- 10 ターンおき: 島ごとの体制・人口・名目 GDP・物価指数
- 1 ターンで物価指数が 0.7 倍未満か 1.43 倍超に動いた時と、物価指数が 20 未満の時（島ごとに最初の 40 回まで）:
  財ごとの重み（家計が直近に買った量）・前の値段・今の値段・その財の約定の有無と量、その島のそのターンのログの種類
- 島ごとの物価指数の最小・最後と、その時のターン

    python cpi_probe.py --scenario plan --seed 17 --turns 1200 --autoplan --name cpi-plan-s17
"""

from __future__ import annotations

import json
import sys
from collections import Counter

from hakoniwa_core import simulate
from hakoniwa_core.economy import stats as cpi_stats
from hakoniwa_core.modules import records as records_mod

EVERY = 10
DOWN, UP, LOW = 0.7, 1.43, 20.0
MAX_EVENTS = 40


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    i = argv.index("--name")
    rest = argv[:i] + argv[i + 2 :]
    original_update = cpi_stats.update_cpi
    owner: dict[int, object] = {}  # id(economy) -> island
    current = {"turn": 0}
    rows: list[dict] = []
    events: dict[int, list] = {}
    extremes: dict[int, dict] = {}
    logs_seen: dict[int, Counter] = {}

    def update_cpi(economy, defs, config, prices, bought, traded=None):
        island = owner.get(id(economy))
        goods = cpi_stats.basket(defs)
        weight_turns = config.get("records.cpi_weight_turns")
        last_cpi = economy.cpi_history[-1] if economy.cpi_history else cpi_stats.BASE_CPI
        paid_before = dict(economy.ext.get(cpi_stats.PAID, {}))
        hist_last = {g: economy.price_history.get(g, [prices.get(g, 0)])[-1] for g in goods}
        weights = {g: sum(economy.bought_history.get(g, [])[-weight_turns:]) for g in goods}
        cpi = original_update(economy, defs, config, prices, bought, traded)
        if island is None:
            return cpi
        iid = island.id
        ratio = cpi / last_cpi if last_cpi > 0 else 0.0
        ex = extremes.setdefault(iid, {"min": cpi, "min_t": current["turn"], "max": cpi, "max_t": current["turn"]})
        if cpi < ex["min"]:
            ex["min"], ex["min_t"] = cpi, current["turn"]
        if cpi > ex["max"]:
            ex["max"], ex["max_t"] = cpi, current["turn"]
        ex["last"], ex["last_t"] = cpi, current["turn"]
        if (ratio < DOWN or ratio > UP or cpi < LOW) and len(events.setdefault(iid, [])) < MAX_EVENTS:
            paid_after = economy.ext.get(cpi_stats.PAID, {})
            detail = {}
            for g in goods:
                prev = paid_before.get(g, hist_last[g]) if traded is not None else hist_last[g]
                now = paid_after.get(g, prices.get(g, 0)) if traded is not None else prices.get(g, 0)
                if weights[g] or prev != now:
                    detail[g] = {
                        "w": weights[g],
                        "prev": prev,
                        "now": now,
                        "quote": prices.get(g, 0),
                        "traded": (traded or {}).get(g),
                        "bought": bought.get(g, 0),
                    }
            events[iid].append(
                {
                    "t": current["turn"],
                    "cpi_before": last_cpi,
                    "cpi": cpi,
                    "ratio": ratio,
                    "regime": island.regime.get("economy", "?"),
                    "dual": bool(island.ext.get("plan", {}).get("dual")) if isinstance(island.ext.get("plan"), dict) else None,
                    "population": sum(t.population for t in island.tiles),
                    "goods": detail,
                    "log": dict(Counter(e.kind for e in island.log)),
                }
            )
        return cpi

    cpi_stats.update_cpi = update_cpi
    records_mod.update_cpi = update_cpi
    original_load = simulate.load_game

    def load_game(path=None):
        game = original_load(path)
        run = game.engine.run_turn

        def run_turn(world):
            owner.clear()
            for island in world.islands.values():
                owner[id(island.economy)] = island
            current["turn"] = world.turn + 1
            report = run(world)
            t = world.turn
            if t % EVERY == 0:
                for island in world.islands.values():
                    s = island.stats
                    rows.append(
                        {
                            "t": t,
                            "island": island.id,
                            "regime": island.regime.get("economy", "?"),
                            "econ": bool(island.has_economy),
                            "population": s.get("population", 0),
                            "gdp": s.get("gdp", 0),
                            "cpi": s.get("cpi", 0),
                        }
                    )
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest)
    with open(f"{name}.cpi.json", "w", encoding="utf-8") as fh:
        json.dump({"args": rest, "every": EVERY, "rows": rows, "extremes": extremes, "events": events}, fh)
    return 0 if code in (0, 1) else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
