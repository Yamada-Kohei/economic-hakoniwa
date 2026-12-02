"""W-200 直し 2 の測り（直し 1 の台本に、切り替えの名前と両方で入にする切り替えを選べるようにした物）: 品切れの食べ物の値段が作り手の費用まで上がり、新しい作り手が入るか。

切り替え market.import_floor_needs_order（既定は切）を --switch off/on で選び、場面・種・ターン数を
回す。計算は変えない（切り替えは台本が config の raw を実行時に書き換える）。出す物:

- ``<name>.json``: measure の結果のまとめ（simulate --out と同じ形。崩れ・物価を measure compare
  でそのまま比べられる）
- ``<name>.w200.json``: 食べ物（穀物・魚・加工食品・肉）の品切れの数え
  - 品切れ = その財の市場の記録で、売りが 0 で買いたい量がある島×ターン
  - 12 ターン以上続いた品切れの島×財×ターン、続いた長さ、途切れた数
  - 品切れの間の「値段 ÷ 新しい作り手の参入の値段」（市場の段が値段の探りで見た参入の値段）
  - 品切れの間に、輸入が引き合う値段が今の値段より安かった島×ターンを、前のターンに島の商社が
    輸入の注文を出せなかった（外す対象）か、出せた（前のとおり）かで分けた数
  - 品切れの島に新しく建った作り手（農場・漁港・食料工場・牧場）の数
  - 計画経済の島（公定価格）と、それ以外の島（市場・混合）を分ける
  - 長い品切れの上位 40 件（島・財・始まり・長さ・最後の値段 ÷ 参入の値段）

使い方:
    python w200_probe.py --switch off --scenario plan --seed 1 --turns 500 --name w200-off-plan-s1
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time

from hakoniwa_core import measure
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.game import load_game
from hakoniwa_core.gate import Recorder
from hakoniwa_core.modules import firms
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders

FOODS = ("grain", "fish", "food", "meat")
MAKERS = {"farm": "grain", "fishing_port": "fish", "food_factory": "food", "ranch": "meat"}
LONG = 12
MARKET_MODULE = "hakoniwa_core.modules.market"

# 市場の段の値段の探りで見た値（島, 財）→ 値。毎ターンの初めに空にする
LANDED: dict[tuple[int, str], tuple[int, bool]] = {}
ENTERING: dict[tuple[int, str], int | None] = {}


def _from_record() -> object | None:
    """呼び手が市場の段の記録（Market._record）なら、その ctx を返す。"""
    frame = sys._getframe(2)
    if frame.f_code.co_name == "_record" and frame.f_globals.get("__name__") == MARKET_MODULE:
        return frame.f_locals.get("ctx")
    return None


def _wrap(game):
    prospects = traders.prospects
    entry_price = firms.entry_price
    blocked = traders.import_blocked

    def seen_prospects(island, defs, config, only=None):
        found = prospects(island, defs, config, only)
        ctx = _from_record()
        if ctx is not None:
            for good in FOODS:
                p = found.get(good)
                if p is not None and p.import_floor > 0:
                    LANDED[(island.id, good)] = (
                        p.import_floor,
                        blocked(island, game.config, good, ctx.turn),
                    )
        return found

    def seen_entry(island, ctx, good):
        price = entry_price(island, ctx, good)
        if good in FOODS and _from_record() is not None:
            ENTERING[(island.id, good)] = price
        return price

    traders.prospects = seen_prospects
    firms.entry_price = seen_entry


class Tally:
    def __init__(self) -> None:
        self.run: dict[tuple[int, str], dict] = {}  # 続いている品切れ
        self.spells: list[dict] = []  # 終わった（と最後に続いていた）品切れ
        self.cls: dict[str, dict] = {}
        self.built: dict[int, set[int]] = {}

    def bucket(self, cls: str, good: str) -> dict:
        per = self.cls.setdefault(cls, {})
        return per.setdefault(
            good,
            {
                "stockout": 0,
                "long": 0,
                "ended": 0,
                "ratios": [],
                "trigger": 0,
                "open_import": 0,
                "new_makers": 0,
                "new_makers_in_stockout": 0,
            },
        )

    def record(self, world, game) -> None:
        turn = world.turn
        for iid, island in sorted(world.islands.items()):
            cls = "planned" if planning.is_planned(island, game.defs) else "market"
            records = {m.good: m for m in island.markets}
            built = {f.id: f.kind for f in island.facilities if f.built and f.kind in MAKERS}
            before = self.built.get(iid)
            if before is not None:
                for fid, kind in built.items():
                    if fid in before:
                        continue
                    good = MAKERS[kind]
                    b = self.bucket(cls, good)
                    b["new_makers"] += 1
                    if (iid, good) in self.run:
                        b["new_makers_in_stockout"] += 1
            self.built[iid] = set(built)
            for good in FOODS:
                r = records.get(good)
                key = (iid, good)
                b = self.bucket(cls, good)
                out = r is not None and r.supply <= 0 and r.demand > 0
                if not out:
                    spell = self.run.pop(key, None)
                    if spell is not None:
                        b["ended"] += 1
                        if spell["turns"] >= LONG:
                            b["long"] += spell["turns"]
                        self.spells.append(spell)
                    continue
                b["stockout"] += 1
                spell = self.run.setdefault(
                    key,
                    {"island": iid, "good": good, "cls": cls, "start": turn, "turns": 0},
                )
                spell["turns"] += 1
                entering = ENTERING.get(key)
                if entering:
                    ratio = round(r.price / entering, 3)
                    b["ratios"].append(ratio)
                    spell["ratio"] = ratio
                landed = LANDED.get(key)
                if landed is not None and landed[0] < r.price:
                    if landed[1]:
                        b["trigger"] += 1
                    else:
                        b["open_import"] += 1

    def finish(self) -> dict:
        for spell in self.run.values():
            if spell["turns"] >= LONG:
                self.bucket(spell["cls"], spell["good"])["long"] += spell["turns"]
            self.spells.append(spell | {"open": True})
        out: dict = {}
        for cls, per in self.cls.items():
            out[cls] = {}
            for good, b in per.items():
                ratios = b.pop("ratios")
                b["ratio_n"] = len(ratios)
                b["ratio_median"] = statistics.median(ratios) if ratios else None
                b["ratio_ge_1"] = sum(1 for x in ratios if x >= 1) / len(ratios) if ratios else None
                lengths = [s["turns"] for s in self.spells if s["cls"] == cls and s["good"] == good]
                b["spells"] = len(lengths)
                b["spells_long"] = sum(1 for n in lengths if n >= LONG)
                b["spell_max"] = max(lengths, default=0)
                out[cls][good] = b
        top = sorted(self.spells, key=lambda s: -s["turns"])[:40]
        return {"classes": out, "top": top}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--switch", choices=("off", "on"), required=True)
    parser.add_argument(
        "--key", default="floor_skips_starved", help="切／入を選ぶ market の切り替えの名前"
    )
    parser.add_argument(
        "--base-on", action="append", default=[], help="両方の側で入にする market の切り替え"
    )
    parser.add_argument("--scenario", default="plan", choices=sorted(measure.SCENARIOS))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--turns", type=int, default=500)
    parser.add_argument("--name", required=True)
    args = parser.parse_args(argv)

    game = load_game(None)
    for key in args.base_on:
        game.config.raw["market"][key] = True
    game.config.raw["market"][args.key] = args.switch == "on"
    _wrap(game)
    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, game.config, game.defs)
    recorder = Recorder(world, game.defs, game.config)
    meter = measure.Measure(world, game.defs, game.config, None, 12, scenario.war)
    tally = Tally()
    started = time.perf_counter()
    for _ in range(args.turns):
        LANDED.clear()
        ENTERING.clear()
        measure.queue_scenario_orders(world, scenario, game.defs, game.config)
        game.engine.run_turn(world)
        recorder.record(world)
        meter.record(world)
        tally.record(world, game)
        # simulate.py と同じ後片付け（stats・markets・trades は残す）
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()
    seconds = time.perf_counter() - started
    data = measure.result(
        scenario,
        args.seed,
        args.turns,
        scenario.islands,
        recorder,
        meter,
        seconds,
        world_digest(world),
        world,
    )
    with open(f"{args.name}.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    extra = {
        "probe": "w200",
        "switch": args.switch,
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "seconds": round(seconds, 1),
        "collapse": data["collapse"]["counts"],
        "inflation_mean": data["windows"]
        .get(str(args.turns), {})
        .get("summary", {})
        .get("inflation.mean"),
        **tally.finish(),
    }
    with open(f"{args.name}.w200.json", "w", encoding="utf-8") as f:
        json.dump(extra, f, ensure_ascii=False, indent=1)
    print(f"{args.name}: {args.turns} ターン、{round(seconds, 1)} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
