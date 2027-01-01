"""設備の世代（FM-90、台帳 W-534）を、読むだけで数える。計算は変えない。

    out = gen_watch.install(on)   # simulate を回す前に 1 回（on: equipment.generations.enabled）
    gen_watch.save(out, name)     # 終わった後に {name}.gen.json を書く

書く物:

- rows: 国×ターンごとの [ターン, 島, 計画経済か, 買いたい分が市場で買えた月か, 一人当たりの実質の所得（家計の
  所得の合計 ÷ 籠の値段）, 失業率, 平均の年式（段）, 水準（段）]。籠が作れない月は 4・5 番目が 0・null
- filled: 国×ターンの、籠の品目ごとの「そろった」数（"組|50 ターンの区切り" → [月, 食料, 衣料, 燃料, 住まい]）
- works: "組|持ち主|種類|50 ターンの区切り" → 作り直しの [着工, 完成, 取りやめ, 完成した工事にかかった額]
- gdp: "組|50 ターンの区切り" → 名目 GDP の和（工事の額を並べるため）
- expo: "組|持ち主|遅れの組|50 ターンの区切り" → 設備を持つ施設の [施設×月, 稼働率の和（1000 分の 1）, 次の月に
  無くなっていた数]。遅れの組 = 水準 − 年式（0: 0.5 段まで・1: 1.5 段まで・2: 2.5 段まで・3: それより遅れ）、
  new: この 60 ターンに作り直した施設（遅れの組と重ねて数える）
- stock: 100 ターンごとの、"ターン|組|持ち主|種類" → [数, 大きさの和, 大きさ × 年式の和]
"""

from __future__ import annotations

import json
from typing import Any

import basket
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import equipment, generations
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules import renewal
from hakoniwa_core.turn.engine import Engine

BLOCK, STOCK, NEW = 50, 100, 60


def whole(b: dict | None) -> bool:
    """買いたい分が市場で買えた月か（値段が折り合わず買わなかった分は、足りないと数えない）。"""
    if not b or not b["cost"]:
        return False
    lack = b["lack"]
    return (
        b["filled"][0] >= 0.99
        and (lack.get("clothing") or 0) <= 0.01
        and (lack.get("fuel") or 0) <= 0.01
        and b["filled"][3] >= 0.90
    )


def install(on: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"on": on, "rows": [], "filled": {}, "works": {}, "gdp": {}, "expo": {}}
    out["stock"] = {}
    known: dict[str, Any] = {}
    groups: dict[int, str] = {}  # 島 → 組（このターン）
    last: dict[tuple[int, int], list[str]] = {}  # (島, 施設) → 前のターンに数えた expo の鍵
    fresh: dict[tuple[int, int], int] = {}  # (島, 施設) → 作り直しの済んだターン
    now = [0]
    load, run = simulate.load_game, Engine.run_turn
    opened, completed, dropped = renewal._open_site, renewal.complete, renewal.drop
    ended = [False]  # complete の中で drop に替わったか

    def load_game(path=None):
        game = load(path)
        node = game.config.raw["equipment"]["generations"]
        node["enabled"] = on
        out["setting"] = dict(node)
        return game

    def add(table: str, key: str, values: list) -> None:
        row = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def work(island, site, values: list) -> None:
        block = (now[0] - 1) // BLOCK * BLOCK
        add("works", f"{groups.get(island.id, 'other')}|{site.owner}|{site.kind}|{block}", values)

    def open_site(island, ctx, target, private):
        site = opened(island, ctx, target, private)
        work(island, site, [1, 0, 0, 0])
        return site

    def complete(island, site, ctx):
        ended[0] = False
        target, cost = fac.expansion_of(site), site.economy.get("capital", 0)
        completed(island, site, ctx)
        if not ended[0]:
            work(island, site, [0, 1, 0, cost])
            fresh[(island.id, target)] = ctx.turn

    def drop(island, site, ctx):
        ended[0] = True
        work(island, site, [0, 0, 1, 0])
        dropped(island, site, ctx)

    def lag_of(level: float, f) -> str:
        gap = level - generations.vintage_of(f) / generations.FULL
        return "0" if gap <= 0.5 else "1" if gap <= 1.5 else "2" if gap <= 2.5 else "3"

    def record(world, defs, config) -> None:
        if not known:
            known.update(basket.prepare(defs, config))
        turn = world.turn
        block = (turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            planned = planning.is_planned(island, defs)
            group = groups[island.id] = "planned" if planned else "other"
            b = basket.read(island, defs, config, known)
            s, ok = island.stats, whole(b)
            real = b["income"] / b["cost"] if b and b["cost"] else None
            vintage, level = s.get("equipment.vintage"), int(island.ext.get(generations.LEVEL, 0))
            out["rows"].append(
                [
                    turn,
                    island.id,
                    int(planned),
                    int(ok),
                    None if real is None else float(f"{real:.5g}"),
                    round(s.get("unemployment", 0) or 0, 4),
                    None if vintage is None else round(vintage, 2),
                    level,
                ]
            )
            if b:
                lack = b["lack"]
                add(
                    "filled",
                    f"{group}|{block}",
                    [
                        1,
                        int(b["filled"][0] >= 0.99),
                        int((lack.get("clothing") or 0) <= 0.01),
                        int((lack.get("fuel") or 0) <= 0.01),
                        int(b["filled"][3] >= 0.90),
                    ],
                )
            add("gdp", f"{group}|{block}", [int(s.get("gdp", 0) or 0)])
            alive: dict[int, list[str]] = {}
            for f in island.facilities:
                if not f.built or not equipment.has_equipment(defs, config, f):
                    continue
                keys = [f"{group}|{f.owner}|{lag_of(level, f)}|{block}"]
                done = fresh.get((island.id, f.id))
                if done is not None and turn - done <= NEW:
                    keys.append(f"{group}|{f.owner}|new|{block}")
                for key in keys:
                    add("expo", key, [1, f.operating_rate or 0, 0])
                alive[f.id] = keys
                if turn % STOCK == 0:
                    size = fac.size_of(f)
                    aged = size * generations.vintage_of(f)
                    add("stock", f"{turn}|{group}|{f.owner}|{f.kind}", [1, size, aged])
            for i, fid in [k for k in last if k[0] == island.id and k[1] not in alive]:
                for key in last.pop((i, fid)):
                    out["expo"][key][2] += 1
            for fid, keys in alive.items():
                last[(island.id, fid)] = keys

    def turned(self, world, *args, **kwargs):
        now[0] = world.turn + 1
        result = run(self, world, *args, **kwargs)
        record(world, self.defs, self.config)
        return result

    simulate.load_game = load_game
    renewal._open_site, renewal.complete, renewal.drop = open_site, complete, drop
    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    with open(f"{name}.gen.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
