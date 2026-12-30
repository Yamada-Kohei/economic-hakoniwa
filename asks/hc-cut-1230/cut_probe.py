"""家計の電気の段の注文（LB-47 `power.household_curve`。電気に使える額は、必需品の予算の
`power.household_necessity_share` まで。台帳 W-434）が、発電のとても足りない島と、失業手当の無い島の暮らしを、切の形より
悪くしないかを見る測り。計算は変えない（世界の側だけを、わざと悪くする）。

命令の無い小さな世界（場面 none、--islands 島）を、切のまま --before ターン回し、途中の --young ターンと終わりで写しを取り、
写しから 5 つの場面を、切（off）と入（on）で --after ターンずつ回す。
- cut30・cut60: 計画経済でない島の発電所を小さくして、出せる電気を要る量の 3 割・6 割にし、新しい発電所は建てさせない
- poor: 失業手当を 0 にする（発電は減らさない。発電所は建ててよい）
- poor30: 失業手当を 0 にし、発電を 3 割に減らす（発電所は建ててよい）
- young30: できて間もない（--young ターンの）写しから、cut30 と同じ事をする

書く物（<名前>.json）: 場面 → 腕 → 減らした島（写しの時に計画経済でない島）ごとの、終わりの 12 ターンと 36 ターンの平均
（COLUMNS の順）と、腕ごとのターンの平均の並び（track）。
- quality 食事の質（general_quality・jobless_quality は一般の層・失業者の分）、food_ratio 食べた割合（%。general_food・
  jobless_food も同じ）、death_rate 亡くなる人（飢えを除く。1 年に 1,000 人あたり）、starved 飢えで亡くなる人（同）、
  unemployment 失業率（%）、short_supply 本当の停電（%）、price 電気料金（千）、home・jobless_home 一般の家庭・失業者の
  家庭に届いた電気（%）、bill 電気代 ÷ 使う額（%）、gdp 実質 GDP（百万）、happiness 幸福度、hungry 食べられなかった失業者
  （人口の %）、fled 村へ逃げた人、plant_size 建っている発電所の大きさ
- dark 一般の家庭の電気がほぼ 0%（0.5% 未満）のターンの割合、jobless_dark 失業者のいるターンのうち、その電気がほぼ 0% の割合

    python cut_probe.py --seed 11 --name hcc-none-s11
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import measure, nature
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.defs import load_defs
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import firms as firm_stage
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.turn import Engine

# この形で測る（違えば止める）。power の下
FORM = {"household_curve": False, "household_necessity_share": 0.15, "household_share": 0.3}
SCENARIO = "none"
# 場面 → （発電を要る量の何倍にするか。None なら減らさない, 新しい発電所を建てさせないか, 失業手当を 0 にするか,
# できて間もない写しから回すか）
CASES: dict[str, tuple[float | None, bool, bool, bool]] = {
    "cut30": (0.3, True, False, False),
    "cut60": (0.6, True, False, False),
    "poor": (None, False, True, False),
    "poor30": (0.3, False, True, False),
    "young30": (0.3, True, False, True),
}
ARMS = ("off", "on")
DARK, SPANS = 0.005, (12, 36)
COLUMNS = (
    "quality",
    "death_rate",
    "unemployment",
    "food_ratio",
    "short_supply",
    "price",
    "home",
    "jobless_home",
    "bill",
    "gdp",
    "happiness",
    "hungry",
    "fled",
    "plant_size",
    "dark",
    "jobless_dark",
    "general_quality",
    "jobless_quality",
    "starved",
    "general_food",
    "jobless_food",
)


def is_plant(kind: Any) -> bool:
    return str(kind).endswith("power_plant")


def build(on: bool) -> tuple[Any, Any, Any]:
    config = load_config(default_config_path())
    settings = config.raw["power"]
    for key, value in FORM.items():
        if settings.get(key) != value:
            raise SystemExit(f"power.{key} が {value!r} でない（{settings.get(key)!r}）")
    settings["household_curve"] = on
    defs = load_defs(config)
    return config, defs, Engine(defs, config, build_registry(defs))


def cut(world: Any, defs: Any, config: Any, islands: set[int], depth: float) -> None:
    """発電所を小さくして、出せる電気を、前のターンの要る量の depth 倍までにする（建設中の発電所は無くす）。"""
    power = config.get("power.good")
    for iid in islands:
        island = world.islands[iid]
        island.facilities = [f for f in island.facilities if f.built or not is_plant(f.kind)]
        plants = [f for f in island.facilities if is_plant(f.kind)]
        full = sum(fac.scale(fac.recipe_of(defs, f)["outputs"][power], fac.productivity_of(f)) for f in plants)
        ratio = min(1.0, island.stats["power.demand"] * 1000 * depth / max(1, full))
        for f in plants:
            f.ext[fac.PART] = max(1, round(fac.part_of(f) * ratio))
            f.workers = round(f.workers * ratio)


def block(engine: Any, islands: set[int]) -> Any:
    """島 islands に、民営の新しい発電所と建て増しを起こさせない（もうけの見込みを大きな赤字にする）。戻す関数を返す。"""
    estimate, value = engine.formulas["entry_return"], firm_stage.site_value

    def entry_return(island: Any, ctx: Any, kind: Any, *args: Any, **kwargs: Any) -> Any:
        if is_plant(kind) and island.id in islands:
            return -9.0
        return estimate(island, ctx, kind, *args, **kwargs)

    def site_value(island: Any, ctx: Any, f: Any, freight: Any) -> Any:
        if is_plant(f.kind) and island.id in islands:
            return None
        return value(island, ctx, f, freight)

    engine.formulas["entry_return"] = entry_return
    firm_stage.site_value = site_value

    def undo() -> None:
        firm_stage.site_value = value

    return undo


def read(island: Any) -> dict[str, float | None]:
    s = island.stats
    people = max(1.0, float(s.get("population", 0) or 0))
    cpi = float(s.get("cpi", 0) or 0) or 100.0

    def got(name: str, times: float = 1.0) -> float | None:
        return None if s.get(name) is None else float(s[name]) * times

    jobless = float(s.get("layer.jobless.persons", 0) or 0)
    eaten = s.get("layer.jobless.food")
    home, lit = got("power.household.general"), got("power.household.jobless")
    planned = float(s.get("households.planned", 0) or 0)
    plants = [f for f in island.facilities if is_plant(f.kind) and f.built]
    layers = island.scratch.get("layer_facts") or {}  # このターンの、層ごとの食べ物の事

    def meal(layer: str) -> float | None:
        return None if layer not in layers else 10 * float(layers[layer]["quality"])

    return {
        "quality": got("happiness_part.food_quality"),
        "death_rate": 12_000 * float(s.get("population.deaths", 0) or 0) / people,
        "unemployment": got("unemployment", 100),
        "food_ratio": got("food.ratio", 100),
        "short_supply": got("power.short_supply", 100),
        "price": got("price.electricity", 0.001),
        "home": None if home is None else 100 * home,
        "jobless_home": None if lit is None or jobless <= 0 else 100 * lit,
        "bill": 100 * float(s.get("households.power", 0) or 0) / planned if planned else None,
        "gdp": float(s.get("gdp", 0) or 0) / cpi / 10_000,
        "happiness": got("happiness"),
        "hungry": 100 * jobless * (1 - (1.0 if eaten is None else float(eaten))) / people,
        "fled": float(s.get("population.fled_to_villages", 0) or 0),
        "plant_size": sum(fac.size_of(f) * fac.part_of(f) / 1000 for f in plants),
        "dark": float((home or 0.0) < DARK),
        "jobless_dark": None if jobless <= 0 else float((lit or 0.0) < DARK),
        "general_quality": meal("general"),
        "jobless_quality": None if jobless <= 0 else meal("jobless"),
        "starved": 12_000 * float(s.get("population.starved", 0) or 0) / people,
        "general_food": got("layer.general.food", 100),
        "jobless_food": None if jobless <= 0 else got("layer.jobless.food", 100),
    }


def mean(values: list[float | None]) -> float | None:
    some = [x for x in values if x is not None]
    return round(sum(some) / len(some), 6) if some else None


def trial(snapshot: bytes, case: str, arm: str, turns: int) -> dict[str, Any]:
    depth, blocked, poor, _ = CASES[case]
    config, defs, engine = build(arm == "on")
    world = pickle.loads(snapshot)
    islands = {i.id for i in world.islands.values() if i.regime["economy"] != "planned"}
    if poor:
        for island in world.islands.values():
            island.policy.unemployment_benefit = 0
    if depth is not None:
        cut(world, defs, config, islands, depth)
    undo = block(engine, islands) if blocked else lambda: None
    rows: dict[int, list[dict[str, float | None]]] = {iid: [] for iid in sorted(islands)}
    track = []
    try:
        for _ in range(turns):
            measure.queue_scenario_orders(world, measure.SCENARIOS[SCENARIO], defs, config)
            engine.run_turn(world)
            now = {iid: read(world.islands[iid]) for iid in rows}
            for iid, row in now.items():
                rows[iid].append(row)
            track.append([mean([r[c] for r in now.values()]) for c in COLUMNS])
    finally:
        undo()
    ends = {
        str(n): {iid: [mean([r[c] for r in got[-n:]]) for c in COLUMNS] for iid, got in rows.items()} for n in SPANS
    }
    return {"ends": ends, "track": track}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--islands", type=int, default=16)
    ap.add_argument("--young", type=int, default=24)
    ap.add_argument("--before", type=int, default=96)
    ap.add_argument("--after", type=int, default=48)
    a = ap.parse_args()
    began = time.perf_counter()
    config, defs, engine = build(False)
    world = generate_world(a.seed, a.islands, config, defs)
    if not 0 < a.young < a.before:
        raise SystemExit("--young は 1 から --before の前まで")
    snapshots: dict[int, bytes] = {}
    before: dict[int, dict[int, list[float | None]]] = {}
    regimes: dict[int, dict[int, str]] = {}
    for turn in range(1, a.before + 1):
        measure.queue_scenario_orders(world, measure.SCENARIOS[SCENARIO], defs, config)
        engine.run_turn(world)
        if turn not in (a.young, a.before):
            continue
        for island in world.islands.values():
            island.scratch.clear()  # 保存データに入らない、計算の途中の控え
        before[turn] = {i.id: [read(i)[c] for c in COLUMNS] for i in world.islands.values()}
        regimes[turn] = {i.id: i.regime["economy"] for i in world.islands.values()}
        snapshots[turn] = pickle.dumps(world)
    ages = {c: a.young if young else a.before for c, (*_, young) in CASES.items()}
    cases = {c: {arm: trial(snapshots[ages[c]], c, arm, a.after) for arm in ARMS} for c in CASES}
    out = {
        "seed": a.seed,
        "islands": a.islands,
        "young_turns": a.young,
        "before_turns": a.before,
        "after_turns": a.after,
        "columns": COLUMNS,
        "regimes": regimes,
        "climate": {i.id: nature.climate_of(i) for i in world.islands.values()},
        "before": before,
        "cases": cases,
        "seconds": round(time.perf_counter() - began, 1),
    }
    with open(f"{a.name}.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    counts = [len(cases[c]["off"]["ends"]["12"]) for c in ("cut30", "young30")]
    print("種", a.seed, "減らした島", *counts, "秒", out["seconds"])
    return 0 if os.path.exists(f"{a.name}.json") else 1


if __name__ == "__main__":
    sys.exit(main())
