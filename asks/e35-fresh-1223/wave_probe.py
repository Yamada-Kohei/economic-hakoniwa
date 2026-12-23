"""e35-wave-why-1223: 鉄くずと都市鉱山（FM-88）を入にした世界で、401 ターン目からの品切れ（自動車部品・自動車・アルミ）が
増えたわけを見る、記録だけの回し。計算は変えない（最後の指紋が、元の回しと同じになる）。

- 腕: --scrap on|off（鉄くずと都市鉱山）、--weight on|off（重さの運賃）。ほかの切り替えは差分のまま
- 数える物: STEP ターンごとの、世界の合計（財ごと）
  - 産出・売り・買いたい量・約定・島の輸入と輸出、値段（初めの値段の何倍か、島の中央値）
  - 品切れの島の数（作ったことがあり、買いたい人がいて、売りが 0）と、売りのある島の数
  - 圏の売り・買い・約定・値段（圏の合計。値段は初めの値段の何倍か、圏の平均）
  - 施設の種類ごとの、建っている数・工事中・稼働率の和・傷み具合の和・止まっているわけの数
  - 商社が輸入しなかったわけ（why・why_market）の数
- 施設の出来事（参入・倒産・撤退など）の一覧（EVENT_KINDS の施設だけ）
- 島×財で最初に「品切れ」（gate と同じ数え方）になったときの様子: 作る施設・使う施設・最後に無くなった施設・圏の売り・
  商社の欄

    python wave_probe.py --scrap on --weight off --scenario plan --seed 1 --turns 500 --name e35w-on-off-plan-s1
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import deque
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.gate import STOCKOUT_MISSING, STOCKOUT_TURNS
from hakoniwa_core.trade import island_state, traders

STEP = 4
GOODS = ("auto_parts", "automobile", "aluminium", "bauxite", "steel", "machinery", "chemicals", "electronics", "iron_ore", "iron_scrap")
KINDS = {
    "auto_parts_plant": "auto_parts",
    "automobile_plant": "automobile",
    "aluminium_smelter": "aluminium",
    "steel_mill": "steel",
    "electric_furnace": "steel",
    "machinery_plant": "machinery",
    "scrap_yard": "iron_scrap",
}
USERS = {
    "auto_parts": ("automobile_plant",),
    "aluminium": ("auto_parts_plant", "electronics_plant", "shipyard"),
    "steel": ("machinery_plant", "auto_parts_plant", "automobile_plant"),
    "machinery": (),
}
EVENT_KINDS = ("auto_parts_plant", "automobile_plant", "aluminium_smelter")
SKIP = ("facility_stopped", "facility_restarted", "facility_started")


def add(d: dict, key: str, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    scrap, rest = take(argv, "--scrap")
    weight, rest = take(rest, "--weight")
    name, rest = take(rest, "--name")
    if scrap not in ("on", "off") or weight not in ("on", "off") or not name:
        raise SystemExit("--scrap on|off と --weight on|off と --name が要る")
    out: dict[str, Any] = {"scrap": scrap, "weight": weight, "args": rest, "step": STEP, "rows": {}, "events": [], "hits": []}
    made: dict[int, set[str]] = {}
    missing: dict[tuple[int, str], deque] = {}
    hit: set[tuple[int, str]] = set()
    ended: dict[tuple[int, str], list] = {}
    prices0: dict[int, dict] = {}
    original_config = simulate.load_game.__globals__["load_config"]
    original_game = simulate.load_game

    def load_config(*args, **kwargs):
        config = original_config(*args, **kwargs)
        config.raw["recycling"]["enabled"] = scrap == "on"  # 定義を読み込む前に決める（作り方と施設に効く）
        return config

    simulate.load_game.__globals__["load_config"] = load_config

    def load_game(path=None):
        game = original_game(path)
        config, defs = game.config, game.defs
        config.raw["freight"]["weight"]["enabled"] = weight == "on"
        out["switches"] = {k: config.get(k) for k in ("recycling.enabled", "recycling.mill_charge", "freight.weight.enabled")}
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            row = out["rows"].setdefault(str((t - 1) // STEP), {})
            add(row, "n", 1)
            blocs = world.ext.get("trade", {}).get("blocs") or []
            ratios: dict[str, list[float]] = {g: [] for g in GOODS}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i, s = island.id, island.stats
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                grp = "計画" if island.regime.get("economy") == "planned" else "市場"
                mine = made.setdefault(i, set())
                mine.update(k.removeprefix("production.") for k, v in s.items() if k.startswith("production.") and v > 0)
                facilities = island.facilities
                for f in facilities:
                    if f.kind not in KINDS:
                        continue
                    k = f"{f.kind}|{grp}"
                    if not f.built:
                        add(row, f"工事|{k}", 1)
                        continue
                    add(row, f"数|{k}", 1)
                    add(row, f"稼働|{k}", f.operating_rate)
                    add(row, f"傷み|{k}", float(f.economy.get("condition", 0) or 0))
                    add(row, f"わけ|{f.kind}|{f.status or '-'}", 1)
                for e in island.log:
                    args = e.args or {}
                    kind = args.get("facility")
                    if kind in EVENT_KINDS and not e.kind.startswith(SKIP):
                        reason = args.get("reason") or args.get("good") or ""
                        out["events"].append([t, i, kind, e.kind, reason])
                        if any(x in e.kind for x in ("clos", "bankrupt", "worn", "scrap", "remov", "demol")):
                            ended[(i, KINDS[kind])] = [t, kind, e.kind, reason]
                markets = {m.good: m for m in island.markets}
                goods_rows = {}
                for f in traders.traders_of(island, config):
                    for g, item in traders.goods_of(f).items():
                        if g in GOODS:
                            goods_rows.setdefault(g, []).append(item)
                for g in GOODS:
                    p0 = prices0[i].get(g)
                    if p0:
                        ratios[g].append(island.economy.prices.get(g, p0) / p0)
                    for label, stat in (("産出", "production"), ("輸入", "import"), ("輸出", "export")):
                        v = float(s.get(f"{stat}.{g}", 0) or 0)
                        if v:
                            add(row, f"{label}|{g}", v)
                    for item in goods_rows.get(g, ()):
                        why = item.get("why") or "-"
                        add(row, f"商社|{g}|{item.get('dir')}|{why}|{item.get('why_market') or '-'}", 1)
                    m = markets.get(g)
                    if m is None:
                        continue
                    add(row, f"売り|{g}", m.supply)
                    add(row, f"買い|{g}", m.demand)
                    add(row, f"約定|{g}", m.volume)
                    if m.supply > 0:
                        add(row, f"売りのある島|{g}", 1)
                    gone = m.demand > 0 and m.supply <= 0
                    if gone and g in mine:
                        add(row, f"品切れの島|{g}", 1)
                    if m.supply > 0 or (i, g) in missing:
                        recent = missing.setdefault((i, g), deque(maxlen=STOCKOUT_TURNS))
                        recent.append(gone)
                        if gone and g in mine and sum(recent) >= STOCKOUT_MISSING and (i, g) not in hit:
                            hit.add((i, g))
                            views = island_state(island).get("blocs") or {}
                            out["hits"].append(
                                {
                                    "t": t,
                                    "i": i,
                                    "体制": island.regime.get("economy"),
                                    "財": g,
                                    "買い": m.demand,
                                    "値段": round(island.economy.prices.get(g, 0) / p0, 3) if p0 else None,
                                    "作る施設": [
                                        [f.kind, f.recipe, bool(f.built), f.status, f.operating_rate, sorted({"closing", "foreclosed"} & set(f.economy))]
                                        for f in facilities
                                        if KINDS.get(f.kind) == g
                                    ],
                                    "使う施設": [[f.kind, f.recipe, bool(f.built), f.status, f.operating_rate] for f in facilities if f.kind in USERS.get(g, ())],
                                    "最後に無くなった施設": ended.get((i, g)),
                                    "圏": [
                                        [b["id"], *(int((b.get(k) or {}).get(g, 0)) for k in ("supply", "demand", "volume", "prices"))]
                                        for b in blocs
                                        if str(b["id"]) in views
                                    ],
                                    "商社": goods_rows.get(g, []),
                                    "船の足りなさ": float(s.get("trade.unpaid", 0) or 0),
                                }
                            )
            for g, v in ratios.items():
                if v:
                    add(row, f"値段|{g}", statistics.median(v))
            for b in blocs:
                for k, label in (("supply", "圏の売り"), ("demand", "圏の買い"), ("volume", "圏の約定")):
                    for g in GOODS:
                        v = (b.get(k) or {}).get(g, 0)
                        if v:
                            add(row, f"{label}|{g}", v)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for row in out["rows"].values():
        for k, v in row.items():
            row[k] = round(v, 4)
    with open(f"{name}.wave.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, scrap, weight)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
