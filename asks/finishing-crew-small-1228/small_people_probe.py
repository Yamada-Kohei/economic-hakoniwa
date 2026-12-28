"""小さい世界（small）の人口が、工事が仕上がるターンの作業員の賃金を払う切り替え（LB-51・FM-98、
台帳 W-427）で減るかどうかと、減るならそのわけを数える。計算は変えない（読むだけ）。

finishing_crew_probe.py（finishing-crew-1228・finishing-crew-more-1228 と同じ物。1 字も変えていない）を
そのまま回し、生まれる人と亡くなる人の割合の内わけを、もう 1 つの出力 <名前>.pp.json に足す。

people: ターンごとの数の並び（COLUMNS の順）。どれも世界の全部の島の和で、people（層の物は
layer_people）で割ると、人数で重みを付けた平均になる。
- people: 亡くなる割合を決める時の、マスに住む人数
- births・deaths: そのターンに生まれた人・亡くなった人（飢えのほか）
- water: 人数 × 上下水道の整備度（0〜1）
- water_risk: 人数 × (1 − 整備度) × 混み具合（亡くなる割合の式の水の項。population.deaths の water を
  掛けると、1 年に亡くなる人になる）
- food_gap: 人数 × (1 − 食事の質)（式の食べ物の項。population.deaths の food を掛ける）
- crowd: 人数 × 過密の度合い（population.overcrowding の deaths・births が掛かる）
- layer_people: 家計の層の人数の和
- birth_rate: 層の人数 × 式の生まれる割合（1 年。飢えと過密で減る前）
- learned: 層の人数 × (1 − 教育水準) ^ population.births.education（式の教育の項）
- income: 層の人数 × 層の実質の所得 ^ −population.births.income（式の所得の項）
- education: 層の人数 × 教育水準（0〜1）
- schools・universities: 建っている学校・大学の数
- works_queued: インフラの工事の待ちのマス、works_workers: インフラの工事の人手

    python small_people_probe.py --arm off|on --scenario small --seed 13 --turns 500 --name <名前>
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core.modules import population as pop

import finishing_crew_probe as crew

COLUMNS = (
    "people",
    "births",
    "deaths",
    "water",
    "water_risk",
    "food_gap",
    "crowd",
    "layer_people",
    "birth_rate",
    "learned",
    "income",
    "education",
    "schools",
    "universities",
    "works_queued",
    "works_workers",
)
rows: list[list[float]] = []
now = dict.fromkeys(COLUMNS, 0.0)
last = {"crowd": 0.0}


def share(value: float) -> float:
    return max(0.0, min(1.0, value))


def install() -> None:
    crowding, death_rate, birth_rate = pop.crowding, pop.death_rate, pop.birth_rate
    after = crew.Record.after

    def seen_crowding(population: int, capacity: int) -> float:
        last["crowd"] = crowding(population, capacity)
        return last["crowd"]

    def seen_death_rate(water: int, quality: float, people: int, ctx: Any) -> float:
        # 同じマスの過密の度合いが、すぐ前に数えられている（Population.run_island）
        spec = ctx.config.get("population.deaths")
        clean = share(water / fac.FULL)
        now["people"] += people
        now["water"] += people * clean
        now["water_risk"] += people * (1 - clean) * share(people / spec["crowd"])
        now["food_gap"] += people * (1 - share(quality))
        now["crowd"] += people * last["crowd"]
        return death_rate(water, quality, people, ctx)

    def seen_birth_rate(island: Any, income: float, ctx: Any) -> float:
        rate = birth_rate(island, income, ctx)
        island.scratch.setdefault("seen_births", []).append((income, rate))
        return rate

    def seen_after(record: Any, world: Any, config: Any) -> None:
        after(record, world, config)
        spec = config.get("population.births")
        for island in world.islands.values():
            calls = island.scratch.pop("seen_births", [])
            if not island.has_economy:
                continue
            now["births"] += island.stats.get("population.births", 0)
            now["deaths"] += island.stats.get("population.deaths", 0)
            learned = share(island.economy.education / fac.FULL)
            # 層ごとに 1 度ずつ、家計の並びの順に呼ばれ、終わりにもう 1 度（層の分からない人の分）
            for h, (income, rate) in zip(island.economy.households.values(), calls, strict=False):
                n = h["persons"]
                now["layer_people"] += n
                now["birth_rate"] += n * rate
                now["learned"] += n * (1 - learned) ** spec["education"]
                now["income"] += n * max(spec["income_floor"], income) ** (-spec["income"])
                now["education"] += n * learned
            built = [f.kind for f in island.facilities if f.built]
            now["schools"] += built.count("school")
            now["universities"] += built.count("university")
            now["works_queued"] += island.stats.get("infra.queued", 0)
            now["works_workers"] += island.stats.get("works.workers", 0)
        rows.append([round(now[c], 4) for c in COLUMNS])
        now.update(dict.fromkeys(COLUMNS, 0.0))

    pop.crowding, pop.death_rate, pop.birth_rate = seen_crowding, seen_death_rate, seen_birth_rate
    crew.Record.after = seen_after


def main(argv: list[str]) -> int:
    name, _ = crew.take(argv, "--name")
    install()
    code = crew.main(argv)
    with open(f"{name}.pp.json", "w", encoding="utf-8") as fh:
        json.dump({"columns": list(COLUMNS), "people": rows}, fh, ensure_ascii=False)
    return code if os.path.exists(f"{name}.pp.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
