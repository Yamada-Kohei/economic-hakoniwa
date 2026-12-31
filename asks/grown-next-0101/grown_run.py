"""育った世界の写しを取る（合否なし）。次の版の候補（main 903f317c2。W-487・W-488 の直しは当てるが、
2 つとも切のまま）で長く回し、決めたターンの世界の写しを書く。写しは、直しの試しを手元の短い続きで
比べる時の始まりに使う。

計算は変えない。数えは restock_run.py（--arm off）と w444_planned_probe.py をそのまま使い、
<名前>.json・<名前>.w444.json・<名前>.set.json を同じ形で書く。足す物:
- <名前>.t<ターン>.json.gz: そのターンの終わりの世界の写し（simulate の --save と同じ形。
  測りの途中の状態は入れない）
- <名前>.why.json（計画経済でない国だけ）:
  - fuel: "燃料|わけ|期間" → 燃料が無いか高くて買えず、稼働が 5 割に届かない火力の施設×月。
    わけは、その月までの 6 か月に島の商社の、その燃料の輸入の注文が止まったわけのうち、いちばん
    多い物（同じ数なら新しい月の物）。止まっていなければ、ship（荷が船の上）・zero（輸入の向きだが
    狙う量が 0）・none（輸入の向きでない）・free（止まっていない）
  - want: "わけ|期間" → 商社が輸入しようとした財×月（狙う量が 0 より大きい物）。わけは ok か、
    注文が止まったわけ
  - left: "財|わけ|期間" → 同じ数えを、財ごとに

    python grown_run.py --scenario plan --seed 333 --turns 500 --save 240,420 --name grown-plan-s333
"""

from __future__ import annotations

import collections
import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.economy import power_fuel
from hakoniwa_core.trade import traders

import restock_run
import w444_planned_probe as probe

BACK = 6  # 燃料切れの月から、さかのぼって見る月の数（その月を入れる）


def reason(past: list[tuple[str, str | None, int]]) -> str:
    """past（古い順の、(向き, わけ, 船の上の荷)）から、燃料が無いわけを 1 つ選ぶ。"""
    blocked = [why for kind, why, _ in past if kind == "want" and why]
    if blocked:
        count = collections.Counter(blocked)
        top = max(count.values())
        return next(why for why in reversed(blocked) if count[why] == top)
    if any(ship > 0 for _, _, ship in past):
        return "ship"
    if any(kind == "want" for kind, _, _ in past):
        return "free"
    return "zero" if any(kind == "zero" for kind, _, _ in past) else "none"


def main(argv: list[str]) -> int:
    saves, argv = probe.take(argv, "--save")
    name = argv[argv.index("--name") + 1]
    turns = {int(t) for t in (saves or "").split(",") if t}
    out: dict[str, Any] = {"saved": [], "turns": 0}
    out |= {k: collections.Counter() for k in ("fuel", "want", "left")}
    past: dict[tuple[int, str], list[tuple[str, str | None, int]]] = {}
    original = simulate.load_game

    def look(island: Any, turn: int, defs: Any, config: Any) -> None:
        if not island.has_economy or traders.is_planned(island):
            return
        when = probe.period(turn)
        month: dict[str, tuple[str, str | None, int]] = {}
        for f in traders.traders_of(island, config):
            for good, item in traders.goods_of(f).items():
                if item.get("dir") != traders.IMPORT:
                    continue
                want = item.get("m", 0) > 0
                why = item.get("why")
                if want:
                    out["want"][f"{why or 'ok'}|{when}"] += 1
                    out["left"][f"{good}|{why or 'ok'}|{when}"] += 1
                kind, ship = "want" if want else "zero", int(item.get("transit", 0) or 0)
                seen = month.get(good)
                if seen is None or (seen[0] == "zero" and want):
                    month[good] = (kind, why, ship + (seen[2] if seen else 0))
                else:
                    month[good] = (seen[0], seen[1], seen[2] + ship)
        thermal = [f for f in island.facilities if f.built and power_fuel.is_thermal(defs, f)]
        goods = {g for f in thermal for g in power_fuel.fuel_goods(defs, f)} | set(month)
        for good in goods:
            rows = past.setdefault((island.id, good), [])
            rows.append(month.get(good, ("none", None, 0)))
            del rows[:-BACK]
        for f in thermal:
            stop = (f.status or "").split(":")[0] in ("input", "input_price")
            if not stop or f.operating_rate >= fac.FULL // 2:
                continue
            fuels = [g for g in power_fuel.fuel_goods(defs, f) if not stock.total(f.stock, g)]
            for good in fuels[:1] or ["-"]:
                why = reason(past.get((island.id, good), []))
                out["fuel"][f"{good}|{why}|{when}"] += 1

    def load_game(path=None):
        game = original(path)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                look(island, world.turn, game.defs, game.config)
            if world.turn in turns:
                file = f"{name}.t{world.turn}.json.gz"
                simulate.save_snapshot(world, file)
                out["saved"].append(file)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = restock_run.main(["--arm", "off", *argv])
    with open(f"{name}.why.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    missing = [t for t in turns if not os.path.exists(f"{name}.t{t}.json.gz")]
    print("写し", out["saved"], "取れなかったターン", missing)
    return code or (1 if missing else 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
