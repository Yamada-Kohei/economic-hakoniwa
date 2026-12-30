"""段階のある 4 業種（農場・漁港・牧場・林業場）の財と施設を、島ごと・10 ターンごとに読むだけで数える。計算は変えない。
W-390 の判定の測りで魚の値段だけが線を超えた（1.053 倍）わけを見るための記録。

- goods: "島|財|区切り" → [ターン数, 値段の比の和, 買いたい量, 売りに出た量, 売れた量, 足りない量, 島の施設の売り, 同じく売れた,
  商社の輸入の売り, 同じく売れた, 海外の商人の売り, 同じく売れた, 商社の輸出の買い, 島の産出]
- kinds: "島|種類|区切り" → [施設×ターン, うち段階 1 以上, 働き手, 全力の働き手, 操業目標の和, 見込み÷全力の和, 閉鎖中, 差し押さえ中,
  全力の産出（傷みを引く）, 建って 12 ターンの内, 平均賃金の和]
- events: "島|種類|区切り|出来事" → 数
- looks: 段階を上げるかの見方ごとの [ターン, 島, 施設, 種類, 今の段階, 財, 今の全力, 後の全力, 見込み, 操業目標, 切の率, 入の率, 切の後の利益,
  入の後の利益, 費用, 線, 余地（生産性なし）, 余地（生産性あり）, 買いたい量の平均, 売りに出た量の平均, 足りない量の平均, 値段の比, 使い残しの力の平均]
"""

from __future__ import annotations

import json
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import firms
from hakoniwa_core.turn.engine import Engine

BLOCK = 10
GOODS = ("fish", "cotton", "grain", "luxury_crop", "meat", "wood")
KINDS = ("fishing_port", "farm", "ranch", "lumber_camp")
EVENTS = (
    "private_entry",
    "private_entry_small",
    "private_growth",
    "grade_started",
    "facility_bankrupt",
    "facility_closing",
    "facility_closed",
    "foreclosure_sold",
    "foreclosure_demolished",
)


def mean(rows: list[int]) -> float:
    return sum(rows) / len(rows) if rows else 0.0


def install() -> dict[str, Any]:
    out: dict[str, Any] = {"goods": {}, "kinds": {}, "events": {}, "looks": []}
    base: dict[int, dict[str, int]] = {}
    entry = firms.EntryExit
    look, spare_room, run = entry._grade_return, entry._market_room, Engine.run_turn
    memo: dict[tuple[int, int], dict[str, int]] = {}

    def first(island, defs, config) -> dict[str, int]:
        if island.id not in base:
            base[island.id] = initial_prices(defs, config, island.resources)
        return base[island.id]

    def looked(self, island, ctx, f, upper, step, prices, rate, room=None):
        """今の決まりの答えを返し、横で切と入の両方の見方を残す（世界は変えない）。"""
        result = look(self, island, ctx, f, upper, step, prices, rate, room)
        raw = ctx.config.raw["firms"]
        keep = raw["grade_expected_sales"]
        answers = {}
        try:
            for on in (False, True):
                raw["grade_expected_sales"] = on
                key = (ctx.turn, island.id, on)
                if key not in memo:
                    memo.clear() if len(memo) > 200 else None
                    memo[key] = spare_room(self, island, ctx)
                seen = memo[key]
                answers[on] = (look(self, island, ctx, f, upper, step, prices, rate, seen), seen)
        finally:
            raw["grade_expected_sales"] = keep
        defs, finance = ctx.defs, island.economy.finance
        now = fac.outputs_of(defs, fac.steady(f))
        later = fac.outputs_of(defs, self._graded(f, upper, step))
        good = max(now, key=now.get, default=None)
        if good is None:
            return result
        hist = {k: finance.get(k, {}).get(good, []) for k in ("demand", "supply", "shortages")}
        idle = finance.get(firms.SPARE, {}).get(good, [])
        idle = mean([sum(row.values()) for row in idle if isinstance(row, dict)])
        start = first(island, defs, ctx.config).get(good, 0)
        wage = f.economy.get("wage", island.economy.average_wage)
        cost = self._grade_cost(defs, f, step, prices, wage)
        (off, off_after), room_off = answers[False]
        (on, on_after), room_on = answers[True]
        row = [ctx.turn, island.id, f.id, f.kind, fac.grade_of(f), good, now[good]]
        row += [later.get(good, 0), f.economy.get("expected", {}).get(good)]
        row += [f.economy.get("target", fac.FULL), round(off, 4), round(on, 4), off_after, on_after]
        row += [round(cost), round(self._threshold(island, ctx), 4)]
        row += [room_off.get(good, 0), room_on.get(good, 0)]
        row += [round(mean(hist[k])) for k in ("demand", "supply", "shortages")]
        row += [round(prices.get(good, 0) / start, 3) if start else None, round(idle)]
        out["looks"].append(row)
        return result

    def record(world, defs, config) -> None:
        block = (world.turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            start = first(island, defs, config)
            for m in island.markets:
                if m.good not in GOODS or not start.get(m.good):
                    continue
                row = out["goods"].setdefault(f"{island.id}|{m.good}|{block}", [0, 0.0] + [0] * 12)

                def side(rows, *names, i=0):
                    return sum(rows.get(n, [0, 0])[i] for n in names)

                own = ("private", "state")
                add = [1, m.price / start[m.good], m.demand, m.supply, m.volume]
                add += [max(0, m.demand - m.supply)]
                add += [side(m.sellers, *own), side(m.sellers, *own, i=1)]
                add += [side(m.sellers, "trader"), side(m.sellers, "trader", i=1)]
                add += [side(m.sellers, "merchant"), side(m.sellers, "merchant", i=1)]
                add += [side(m.buyers, "trader", i=1)]
                add += [island.stats.get(f"production.{m.good}", 0)]
                for i, value in enumerate(add):
                    row[i] += value
            for f in island.facilities:
                if f.kind not in KINDS or not f.built:
                    continue
                row = out["kinds"].setdefault(f"{island.id}|{f.kind}|{block}", [0] * 11)
                made = fac.outputs_of(defs, fac.steady(f))
                full = sum(made.values())
                expected = sum(f.economy.get("expected", {}).get(g, 0) for g in made)
                add = [1, fac.grade_of(f) >= 1, f.workers]
                add += [fac.workers_needed(defs, f.kind, f.recipe) * fac.size_of(f)]
                add += [f.economy.get("target", fac.FULL)]
                add += [min(3.0, expected / full) if full else 0]
                add += ["closing" in f.economy, "foreclosed" in f.economy]
                add += [fac.scale(full, fac.equipment_cap(f))]
                add += [world.turn - f.economy.get("entered", -(10**9)) <= 12]
                add += [island.economy.average_wage]
                for i, value in enumerate(add):
                    row[i] += value
            for entry_ in island.log:
                kind = entry_.args.get("facility") if entry_.kind in EVENTS else None
                if kind in KINDS:
                    key = f"{island.id}|{kind}|{block}|{entry_.kind}"
                    out["events"][key] = out["events"].get(key, 0) + 1

    def turned(self, world, *args, **kwargs):
        result = run(self, world, *args, **kwargs)
        record(world, self.defs, self.config)
        return result

    entry._grade_return = looked
    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    for rows in (out["goods"], out["kinds"]):
        for row in rows.values():
            row[:] = [round(x, 3) if isinstance(x, float) else int(x) for x in row]
    with open(f"{name}.fish.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
