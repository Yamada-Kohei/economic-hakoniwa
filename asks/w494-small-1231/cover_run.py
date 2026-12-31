"""今ある作り手の使い残しだけで買いたい量を賄える財には、値段の合図で新しい施設を建てない形（FM-110
`firms.entry_spare_covers_demand`、台帳 W-494）を、切と入で比べる。計算は変えず、game.yaml の値を替えるだけ。

腕: off = 版の既定のまま（切）、on = 入

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.cover.json（"組" は planned / other、"期間" は w444 と同じ）:
- entries: 民間の参入（店を除く）[ターン, 島, 施設, 種類, 作り方, 大きさ, 分けた種類, 買いたい量の平均 ÷ 産出, 使い残しの平均 ÷ 産出,
  組]。分けた種類は、short = 品切れの合図がある、covered = 値段の合図だけで、今ある作り手の使い残しが買いたい量の
  平均以上の月が 3 か月以上ある（この直しが見送る形）、price = 値段の合図だけ（そのほか）、other = 合図が無い（組の原料の工場など）
- after: 施設 → 動き出した後 1〜12・13〜24・25〜36 か月の稼働率の平均と、閉じたか [ターン]
- made: 島 → その島で作った事のある財
- fuel・dark: w487 の台本と同じ（火力の燃料切れと停電）

    python cover_run.py --arm on --scenario small --seed 281 --turns 500 --name w494c-on-full-small-s281
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import power_fuel
from hakoniwa_core.modules import firms

import w444_planned_probe as probe

SWITCH = "firms.entry_spare_covers_demand"
ARMS = {"off": False, "on": True}
SHOPS = ("shop", "department_store")


def mean(values: list[int]) -> float:
    return sum(values) / len(values) if values else 0.0


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm " + "|".join(ARMS) + " が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0, "entries": [], "after": {}}
    out |= {"fuel": {}, "dark": {}, "made": {}}
    made: dict[int, set[str]] = {}
    live: dict[int, dict[str, Any]] = {}  # 施設の番号 → 稼働率の記録
    original = simulate.load_game
    enter = firms.EntryExit._try_enter

    def row(table: str, key: str, values: tuple[Any, ...]) -> None:
        cells = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            cells[i] += v

    def sort(island: Any, ctx: Any, f: Any) -> list[Any]:
        """建った施設 f を、参入の合図で分ける（見るのは、参入の前に書かれた直近の記録）。"""
        finance, rules = island.economy.finance, ctx.config.get("firms")
        recipe = ctx.defs.facilities[f.kind]["recipes"][f.recipe]
        portion = fac.part_of(f)
        kind, share, room = "other", 0.0, 0.0
        for good, qty in recipe["outputs"].items():
            full = qty * portion / fac.FULL
            idle = firms.EntryExit._spare_for(recipe, finance.get("spare", {}).get(good, []))
            want = finance.get("demand", {}).get(good, [])
            short = finance.get("shortages", {}).get(good, [])
            gap = rules["entry_gap"] * full
            level = mean(want)
            pad = [0] * (len(short) - len(idle)) + idle
            lacks = sum(1 for s, q in zip(short, pad[-len(short) :] if short else [], strict=False) if s - q >= gap)
            share, room = max(share, level / full if full else 0), max(room, mean(idle) / full if full else 0)
            if lacks >= rules["shortage_turns"]:
                return ["short", share, room]
            if level > 0:
                many = sum(1 for q in idle if q >= gap) >= rules["shortage_turns"]
                cover = sum(1 for q in idle if q >= level) >= rules["shortage_turns"]
                price = island.economy.prices.get(good, 0)
                base = ctx.defs.goods[good].get("base_price", 0)
                if cover and not many:
                    kind = "covered"
                elif kind == "other" and not many and price > base:
                    kind = "price"
        return [kind, share, room]

    def try_enter(self: Any, island: Any, ctx: Any, blocks: Any, shops: Any = None) -> Any:
        before = {f.id for f in island.facilities}
        got = enter(self, island, ctx, blocks, shops)
        for f in island.facilities:
            if f.id in before or f.kind in SHOPS:
                continue
            kind, share, room = sort(island, ctx, f)
            grp = probe.group(island)
            out["entries"].append(
                [ctx.turn, island.id, f.id, f.kind, f.recipe, fac.part_of(f), kind, round(share, 4), round(room, 4), grp]
            )
            live[f.id] = {"island": island.id, "rates": [], "gone": None}
        return got

    def look(island: Any, turn: int, defs: Any) -> None:
        grp = probe.group(island)
        key = f"{grp}|{probe.period(turn)}"
        s = island.stats
        short = float(s.get("power.shortage", 0) or 0)
        row("dark", key, (1, short, int(short > 0.05), int(short > 0.2)))
        made.setdefault(island.id, set()).update(k[11:] for k, v in s.items() if k.startswith("production.") and v)
        here = {f.id: f for f in island.facilities}
        for f in here.values():
            if f.built and power_fuel.is_thermal(defs, f):
                stop = (f.status or "").split(":")[0] in ("input", "input_price")
                row("fuel", key, (1, int(stop and f.operating_rate < fac.FULL // 2)))
        for fid, rec in live.items():
            if rec["island"] != island.id or rec["gone"] is not None:
                continue
            f = here.get(fid)
            if f is None:
                rec["gone"] = turn
            elif f.built and len(rec["rates"]) < 36:
                rec["rates"].append(f.operating_rate)

    def load_game(path=None):
        game = original(path)
        if game.config.get(SWITCH) is not False:  # 名前の無い版も、ここで止まる
            raise SystemExit(f"{SWITCH} の既定が切でない版")
        probe.set_switch(game.config.raw, SWITCH, ARMS[arm])
        out["switch"] = bool(game.config.get(SWITCH))
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.defs)
            return report

        game.engine.run_turn = run_turn
        return game

    firms.EntryExit._try_enter = try_enter
    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    for fid, rec in live.items():
        r = rec["rates"]
        parts = [round(mean(r[a : a + 12]) / fac.FULL, 3) if len(r) >= a + 12 else None for a in (0, 12, 24)]
        out["after"][str(fid)] = [*parts, rec["gone"]]
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.cover.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    kinds: dict[str, int] = {}
    for e in out["entries"]:
        kinds[e[6]] = kinds.get(e[6], 0) + 1
    print("腕", arm, "参入（店を除く）", len(out["entries"]), kinds)
    return code or (0 if os.path.exists(f"{name}.cover.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
