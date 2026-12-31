"""民営の段階工事（農場・漁港・牧場・伐採場の機械化など。FM-52、台帳 W-390）を、読むだけで数える。計算は変えない。

    out = grade_watch.install()   # simulate を回す前に 1 回
    grade_watch.save(out, name)   # 終わった後に {name}.grade.json を書く

書く物:

- starts: 着工ごとの [ターン, 島, 施設, 種類, 上げる先の段階, 工事の借入の合計, [借入の番号…],
  そろえる機械の割合（1000 分の 1。FM-104 が切なら 1000）]
- refused: "種類|上げる先の段階|わけ" → 採算は合うと見たのに、お金が集まらず着工できなかった数
- done: 完成ごとの [ターン, 島, 施設, 種類, 段階, その月の終わりの機械の割合（1000 分の 1）]
- failed: 段階のある種類の施設の倒産ごとの [ターン, 島, 施設, 種類, 段階, 持ち主, 閉鎖の途中か,
  [[借入の番号, 目的, 続けて返せていない回数, 残り]…]]
- blocks: "種類|50 ターンの区切り" → [施設×ターン, うち段階 1, うち段階 2 以上, 働き手の和, 作った物を初めの
  値段で数えた和]（みなの島。作った物は、その種類の施設だけが作る財の、島の産出の統計）
- prices: "財|50 ターンの区切り" → [島×ターン, 初めの値段に対する比の和]（市場経済の島）
- machines: "種類|50 ターンの区切り" → 民営で機械を持つ段階の施設の [施設×ターン, 機械の割合の和,
  機械の割合が 95% に届かない施設×ターン, 機械の割合が操業の目標の 95% に届かない（使う分が足りず、
  手作業の混じる）施設×ターン]
"""

from __future__ import annotations

import json
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import banks, facility_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import construction, failures, firms
from hakoniwa_core.turn.engine import Engine

BLOCK = 50


def install() -> dict[str, Any]:
    out: dict[str, Any] = {"starts": [], "refused": {}, "done": [], "failed": []}
    out |= {"blocks": {}, "prices": {}, "goods": {}, "machines": {}}
    made: dict[str, list[str]] = {}  # 段階のある種類 → その種類の施設だけが作る財
    base: dict[int, dict[str, int]] = {}
    now = [0]
    fresh: dict[tuple[int, int], list] = {}  # この月に完成した（島, 施設）→ done の行
    build, finish = firms.EntryExit._build, construction._raise_grade
    fail, run = failures.bankrupt, Engine.run_turn

    def loans(island, fid: int) -> list:
        return sorted(banks.loans_by_borrower(island, facility_entity(fid)), key=lambda x: x.id)

    def built(self, island, ctx, kind, rname, pos, *args, **kwargs):
        grade = kwargs.get("grade")
        result = build(self, island, ctx, kind, rname, pos, *args, **kwargs)
        if grade is None:
            return result
        if result is not None:
            key = f"{kind}|{grade[0]}|{result[0]}"
            out["refused"][key] = out["refused"].get(key, 0) + 1
            return result
        target = fac.expansion_target(island, kind, *pos)
        site = next(x for x in reversed(island.facilities) if fac.expansion_of(x) == target.id)
        new = loans(island, site.id)
        total = sum(banks.outstanding(island, x) for x in new)
        ids = [x.id for x in new]
        part = int(site.ext.get(fac.PART, fac.FULL))
        out["starts"].append([ctx.turn, island.id, target.id, kind, grade[0], total, ids, part])
        return result

    def finished(island, defs, target, grade):
        result = finish(island, defs, target, grade)
        if target.owner == firms.OWNER_PRIVATE:
            row = [now[0], island.id, target.id, target.kind, grade]
            out["done"].append(row)
            fresh[island.id, target.id] = row
        return result

    def failed(island, ctx, f, run=None):
        if fac.grade_steps(ctx.defs, f.kind):
            rows = [
                [x.id, x.purpose, x.arrears, banks.outstanding(island, x)]
                for x in loans(island, f.id)
            ]
            closing = "closing" in f.economy
            row = [ctx.turn, island.id, f.id, f.kind, fac.grade_of(f), f.owner, closing, rows]
            out["failed"].append(row)
        return fail(island, ctx, f, run)

    def makers(defs) -> None:
        by_good: dict[str, set[str]] = {}
        for kind, entry in defs.facilities.items():
            for recipe in entry.get("recipes", {}).values():
                for good in recipe.get("outputs", {}):
                    by_good.setdefault(good, set()).add(kind)
        for kind in defs.facilities:
            if fac.grade_steps(defs, kind):
                made[kind] = sorted(g for g, kinds in by_good.items() if kinds == {kind})
        out["goods"] = made

    def record(world, defs, config) -> None:
        if not made:
            makers(defs)
        block = (world.turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            if island.id not in base:
                base[island.id] = initial_prices(defs, config, island.resources)
            first = base[island.id]
            for kind, goods in made.items():
                row = out["blocks"].setdefault(f"{kind}|{block}", [0, 0, 0, 0, 0.0])
                for f in island.facilities:
                    if f.kind == kind and f.built:
                        grade = fac.grade_of(f)
                        row[0] += 1
                        row[1] += grade == 1
                        row[2] += grade >= 2
                        row[3] += f.workers
                        if f.owner == firms.OWNER_PRIVATE and fac.machine_goods(defs, f):
                            share = fac.machine_ratio(f)
                            goal = f.economy.get("target", fac.FULL)
                            cells = out["machines"].setdefault(f"{kind}|{block}", [0, 0, 0, 0])
                            cells[0] += 1
                            cells[1] += share
                            cells[2] += share < 950
                            cells[3] += share < 0.95 * goal
                        if (island.id, f.id) in fresh:
                            fresh.pop((island.id, f.id)).append(fac.machine_ratio(f))
                for good in goods:
                    row[4] += island.stats.get(f"production.{good}", 0) * first.get(good, 0)
            if island.regime.get("economy") != "market":
                continue
            for good in sorted({g for goods in made.values() for g in goods}):
                price = island.economy.prices.get(good)
                if price and first.get(good):
                    row = out["prices"].setdefault(f"{good}|{block}", [0, 0.0])
                    row[0] += 1
                    row[1] += price / first[good]

    def turned(self, world, *args, **kwargs):
        now[0] = world.turn + 1
        result = run(self, world, *args, **kwargs)
        record(world, self.defs, self.config)
        for row in fresh.values():  # 完成した月の内に無くなった施設
            row.append(None)
        fresh.clear()
        return result

    firms.EntryExit._build = built
    construction._raise_grade = finished
    failures.bankrupt = firms.bankrupt = failed
    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    for row in out["blocks"].values():
        row[4] = round(row[4])
    for row in out["prices"].values():
        row[1] = round(row[1], 4)
    with open(f"{name}.grade.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
