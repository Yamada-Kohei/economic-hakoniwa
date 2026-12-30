"""売り手のいない財の値段の上げ探りを、安い買い注文で止めない形（台帳 W-470。MK-69 `market.search_past_bids`）を、
切と入で比べる。計算は変えず、game.yaml の値を 1 つ替えるだけ。

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.gone.json（"体制" は planned / mixed / market、"期間" は 50 ターンごと）:
- goods: "財|体制|期間" → [島×ターン, 実質の値段（値段 ÷ 物価の高さ）の和, 売りに出た量, 買いたい量, 約定, 家計の約定,
  家計が買いたいのに売りが無い島×ターン]
- gaps: 家計が買いたいのに売りが無いターンが 3 つ以上続いた所 [財, 島, 始まりのターン, 長さ]
- made: 島 → その島で作った事のある財
- entries: 民営の参入 [始めたターン, 島, 種類, 作り方, 大きさ（1000 が 1 つ分）, 何を作り始めたか（1 は 3 ターン以上売りの
  無かった家計の財、2 は 3 ターン以上売りの無かったほかの財〔原料・資材など〕、0 はそのほか）, 店か, 36 ターンのうちに
  だめになったわけ（bankrupt 倒産・closing 閉鎖・gone 工事の取りやめ・null 残っている）, そのターン, 動き出したターン（null は
  工事中のまま）]。建て増しは入れない

    python gone_run.py --arm on --scenario plan --seed 175 --turns 500 --name w470-on-full-plan-s175
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import w444_planned_probe as probe

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import retail
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.modules import firms

WATCH = 36  # 建て始めてから、残っているかを見るターン数
SEIZED = "foreclosed"


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ("off", "on"):
        raise SystemExit("--arm off|on が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0}
    out |= {"goods": {}, "gaps": [], "made": {}, "entries": []}
    made: dict[int, set[str]] = {}
    gap: dict[tuple[int, str], int] = {}
    void: dict[tuple[int, str], int] = {}  # 買いたい人がいるのに売りの無い財（家計に限らない）→ 始まり
    young: dict[int, dict[int, list[Any]]] = {}
    original, enter = simulate.load_game, firms.EntryExit._try_enter

    def missing(record: Any) -> bool:
        """家計が買いたいのに、売りが 1 つも無い月か。"""
        home = record.buyers.get("household") or [0, 0, 0, 0]
        return record.supply <= 0 < home[0] + (home[3] if len(home) > 3 else 0)

    def _try_enter(self, island, ctx, *rest, **more):
        entered = enter(self, island, ctx, *rest, **more)
        if not entered:
            return entered
        f = island.facilities[-1]
        if fac.EXPANDS in f.ext:
            return entered
        outputs = ctx.defs.facilities[f.kind]["recipes"][f.recipe]["outputs"]
        # 参入の段は市場の段の後なので、今のターンの記録も数える
        now = {r.good for r in island.markets if missing(r)}
        since = {g: gap.get((island.id, g), ctx.turn) for g in outputs if g in now}
        why = int(any(ctx.turn - t + 1 >= 3 for t in since.values()))
        if not why:
            now = {r.good for r in island.markets if r.supply <= 0 < r.demand}
            since = [void.get((island.id, g), ctx.turn) for g in outputs if g in now]
            why = 2 if any(ctx.turn - t + 1 >= 3 for t in since) else 0
        shop = int(retail.is_shop(ctx.defs, f.kind))
        row = [ctx.turn, island.id, f.kind, f.recipe, fac.part_of(f), why, shop, None, None, None]
        out["entries"].append(row)
        young.setdefault(island.id, {})[f.id] = row
        return entered

    firms.EntryExit._try_enter = _try_enter

    def look(island: Any, turn: int, config: Any) -> None:
        when = f"{island.regime.get('economy')}|{(turn - 1) // 50 * 50 + 1}"
        level = max(1e-9, price_level(island.economy, config))
        known = made.setdefault(island.id, set())
        for key, value in island.stats.items():
            if key.startswith("production.") and value:
                known.add(key[11:])
        for r in island.markets:
            home = r.buyers.get("household") or [0, 0, 0, 0]
            none = missing(r)
            row = out["goods"].setdefault(f"{r.good}|{when}", [0, 0.0, 0, 0, 0, 0, 0])
            for i, v in enumerate(
                (1, r.price / level, r.supply, r.demand, r.volume, home[1], int(none))
            ):
                row[i] += v
            key = (island.id, r.good)
            if r.supply <= 0 < r.demand:
                void.setdefault(key, turn)
            else:
                void.pop(key, None)
            if none:
                gap.setdefault(key, turn)
            elif key in gap:
                since = gap.pop(key)
                if turn - since >= 3:
                    out["gaps"].append([r.good, island.id, since, turn - since])
        rows = young.get(island.id)
        if rows:
            here = {f.id: f for f in island.facilities}
            for number, row in list(rows.items()):
                f = here.get(number)
                if f is not None and f.built and row[9] is None:
                    row[9] = turn
                if f is None:
                    fate = "gone"
                elif SEIZED in f.economy:
                    fate = "bankrupt"
                elif "closing" in f.economy:
                    fate = "closing"
                else:
                    fate = None
                if fate is not None:
                    row[7], row[8] = fate, turn
                if fate is not None or turn - row[0] >= WATCH:
                    del rows[number]

    def load_game(path=None):
        game = original(path)
        spec = game.config.raw["market"]  # 名前の無い版は KeyError で止まる
        if spec["search_past_bids"] is not False:
            raise SystemExit("market.search_past_bids の既定が切でない版")
        spec["search_past_bids"] = arm == "on"
        out["switch"] = game.config.get("market.search_past_bids")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    end = out["turns"] + 1
    for (i, good), since in sorted(gap.items()):
        if end - since >= 3:
            out["gaps"].append([good, i, since, end - since])
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.gone.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    ways = [row[5] for row in out["entries"]]
    fish = sum(g[3] for g in out["gaps"] if g[0] == "fish")
    print("腕", arm, "参入", len(ways), "うち売りの無かった財", ways.count(1), ways.count(2), "魚の無い月", fish)  # fmt: skip
    return code or (0 if os.path.exists(f"{name}.gone.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
