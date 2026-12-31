"""w357: 電線がつながらずに動けない施設への電線を、維持の工事の初めに引く形 IN-47 `infrastructure.connect_first`（台帳 W-357。
既定は切）の測り。game.yaml の値を替えるだけで、計算は変えない（読むだけ）。

- 腕: --arm base（今の main の既定）・line（入）
- 世界: 新しく作る世界は simulate と同じ指定（--scenario plan --seed 431 --turns 500）。
  写しは --copy 23|24 --shift 20000 --turns 156（種 23・24 の 49 島の世界を前の版で 84 ターン回した age-s23・age-s24 の続き。
  10 島は一度も命令なし、10 島は 36 ターン目で命令が止まり、29 島は標準の計画の命令を毎ターン出す）
- 数えは「体制|期間」（体制は planned と other）ごとの和で <名前>.w469.json に書く。額は、そのターンの物価指数で割った物

    python w357_probe.py --arm line --scenario plan --seed 431 --turns 500 --name w357-line-plan-s431
    python w357_probe.py --arm line --copy 23 --shift 20000 --turns 156 --name w357-line-c23-d20000
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import tempfile
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.autoplan import plan_trade, plan_turn, plan_war, queue_orders
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.market import auction
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules import trade as tr
from hakoniwa_core.units import money_of

ARMS = ("base", "line")
SHORT = 0.02  # 買えなかった量が売りの量のこの割合を超えれば「足りない」
POWER_SHORT = 0.97  # 売りが買いたい量のこの割合を下回れば停電
STOPPED = 100  # 稼働率がこの千分率に届かない工場は「止まっている」
SPLIT = 0.5  # 売り手どうしの売れた割合がこれより離れれば「全部と 0 に割れた」
EVENTS = ("private_entry", "private_entry_small", "private_growth", "grade_started", "facility_bankrupt", "facility_closed", "facility_closing")
SPENDS = ("households", "construction", "inventory", "warehouse", "exports", "imports")
NEW = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
COPY = ((96, "t85_96"), (168, "t97_168"), (240, "t169_240"))  # 写しの初めの 12 ターンは読まない


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def cell(d: dict, key: Any, *values: float) -> None:
    row = d.setdefault(key, [0] * len(values))
    for n, v in enumerate(values):
        row[n] += v


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def group(island: Any) -> str:
    return "planned" if island.regime.get("economy") == "planned" else "other"


def active(i: int, turn: int) -> bool:
    """命令を出す島か（写しを作った時と同じ。公開の世界の、手を入れていない国の割合に合わせてある）。"""
    return not (i % 5 == 0 or (i % 5 == 1 and turn > 36))


class Watch:
    def __init__(self, arm: str, copy: bool) -> None:
        self.arm, self.periods, self.last = arm, COPY if copy else NEW, "t241_end" if copy else "t301_end"
        tables = (
            "cells", "people", "real_gdp_by", "spend", "made", "cpi", "jobless", "underfed", "deaths",
            "depth", "short", "no_offer", "bought", "power", "prices", "left", "fac_turns", "stopped", "swing",
            "events", "split", "money", "log_kinds", "rates", "grades", "no_grid", "queue",
        )  # fmt: skip
        self.out: dict[str, Any] = {"arm": arm, "turns": 0, "starved": 0} | {t: {} for t in tables}
        self.first: dict[int, dict[str, int]] = {}  # 島 → 初めの値段
        self.targets: dict[tuple[int, int], int] = {}  # (島, 施設) → 前のターンの作る量の目標
        self.gdp: list[float] = []
        self.now = ("", "")  # 今計算している市場の、島の「体制|期間」と財

    def period(self, t: int) -> str:
        return next((name for end, name in self.periods if t <= end), self.last)

    def load(self) -> Any:
        game = ORIGINAL()
        assert game.config.raw["market"]["share_near_asks"]["enabled"] is False  # 今の main の既定のまま
        assert game.config.raw["infrastructure"]["connect_first"] is False
        game.config.raw["infrastructure"]["connect_first"] = self.arm == "line"
        self.out["switch"] = game.config.raw["infrastructure"]["connect_first"]
        defs, config = game.defs, game.config
        run, clear, book = game.engine.run_turn, auction.clear, mk.Market._clear_book

        def watched(buys, sells, *args, **kw):
            result = clear(buys, sells, *args, **kw)
            if self.now[0] and result.volume > 0:
                rows = [
                    (s.quantity, got)
                    for s, got in zip(sells, result.sold, strict=True)
                    if s.quantity > 0 and auction.sell_limit(s) <= result.price
                ]
                offered = [s for s in sells if s.quantity > 0]
                left = sum(s.quantity for s in offered) - result.volume
                if len(offered) > 1 and left > SHORT * result.volume:
                    parts = [got / s.quantity for s, got in zip(sells, result.sold, strict=True) if s.quantity > 0]
                    key = f"{self.now[1]}|{self.now[0]}"
                    cell(self.out["split"], key, 1, max(parts) - min(parts) > SPLIT, len(rows) > 1)
            return result

        def clear_book(market, island, ctx, good, *rest):
            # 財の市場の 1 回目の板寄せだけを見る（2 回目のアウトレットは auction.clear を別に呼ぶ）
            self.now = (f"{group(island)}|{self.period(ctx.turn)}", good)
            try:
                return book(market, island, ctx, good, *rest)
            finally:
                self.now = ("", "")

        def run_turn(world):
            mk.auction.clear, mk.Market._clear_book = watched, clear_book
            try:
                report = run(world)
            finally:
                mk.auction.clear, mk.Market._clear_book = clear, book
            self.out["turns"] += 1
            seen = [self.look(i, world.turn, defs, config) for i in world.islands.values() if i.has_economy]
            self.gdp.append(sum(r for r, _, _ in seen))
            self.out["real_gdp"] = sum(self.gdp[-50:]) / len(self.gdp[-50:])
            self.out["population"] = int(sum(n for _, n, _ in seen))
            cpis = [math.log(c) for _, _, c in seen if c]
            self.out["cpi_last"] = math.exp(sum(cpis) / len(cpis)) if cpis else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    def look(self, island: Any, turn: int, defs: Any, config: Any) -> tuple[float, int, float]:
        out, s = self.out, island.stats
        key = f"{group(island)}|{self.period(turn)}"
        power = config.get("power.good")
        first = self.first.setdefault(island.id, initial_prices(defs, config, island.resources))
        for r in island.markets:
            if r.good == power:
                if r.demand > 0:
                    lack = max(0.0, 1 - r.supply / r.demand)
                    cell(out["power"], key, 1, r.supply < r.demand * POWER_SHORT, lack)
                continue
            if r.supply > 0:
                cell(out["left"], f"{r.good}|{key}", 1, max(0, r.supply - r.volume) / r.supply)
            unmet = mk.unmet_demand(island, config, r)
            lack = unmet - max(0, r.supply - r.volume)
            if r.supply <= 0 < unmet:
                add(out["depth"], f"{r.good}|{key}", 1.0)
                add(out["no_offer"], f"{r.good}|{key}", 1)
            elif lack > SHORT * r.supply:
                add(out["depth"], f"{r.good}|{key}", lack / (unmet + r.volume))
                add(out["short"], f"{r.good}|{key}", 1)
        for good, price in island.economy.prices.items():
            if first.get(good) and price > 0:
                cell(out["prices"], f"{good}|{key}", 1, math.log(price / first[good]))
        for f in island.facilities:
            if not f.built:
                continue
            add(out["fac_turns"], f"{f.kind}|{key}", 1)
            if (f.status or "").startswith("no_grid"):  # 電線がつながらずに動けない施設と、その働き手
                cell(out["no_grid"], f"{f.kind}|{f.owner}|{key}", 1, f.workers)
            target = f.economy.get("target")
            if not fac.outputs_of(defs, f) or target is None:
                continue
            add(out["stopped"], f"{f.kind}|{key}", f.operating_rate < STOPPED)
            add(out["rates"], f"{f.kind}|{key}", f.operating_rate / 1000)  # 稼働率の和（1 が全力）
            if fac.grade_steps(defs, f.kind):  # 農場などの機械化の段
                cell(out["grades"], f"{f.kind}|{key}", 1, fac.grade_of(f))
            was = self.targets.get((island.id, f.id))
            if was is not None:
                cell(out["swing"], f"{f.kind}|{key}", 1, abs(target - was))
            self.targets[island.id, f.id] = target
        for entry in island.log:
            add(out["log_kinds"], entry.kind, 1)
            if entry.kind in EVENTS:
                add(out["events"], f"{entry.kind}|{(entry.args or {}).get('facility', '?')}|{key}", 1)
        got = island.scratch.get("household_bought") or {}
        for good, qty in got.items():
            if qty:
                add(out["bought"], f"{good}|{key}", qty)
        ratio = s.get("food.ratio")
        if ratio is not None:
            add(out["underfed"], key, ratio < 0.95)
        out["starved"] += int(s.get("population.starved", 0) or 0)
        add(out["deaths"], key, int(s.get("population.deaths", 0) or 0))
        idle = float(s.get("unemployment", 0) or 0)
        cell(out["jobless"], key, 1, idle > 0.2, idle)
        cpi, gdp = float(s.get("cpi", 0) or 0), float(s.get("gdp", 0) or 0)
        cell(
            out["queue"], key, 1, int(s.get("infra.queued", 0) or 0),
            float(s.get("infra.road", 0) or 0), float(s.get("infra.water", 0) or 0),
        )  # fmt: skip
        real = gdp * 100.0 / cpi if cpi else 0.0
        add(out["cells"], key, 1)
        add(out["real_gdp_by"], key, real)
        if cpi:
            cell(out["cpi"], key, 1, math.log(cpi))
            for name in SPENDS:
                add(out["spend"], f"{name}|{key}", float(s.get(f"gdp.spend.{name}", 0) or 0) * 100.0 / cpi)
        if gdp > 0:
            for name in ("treasury", "debt", "fx.holdings", "fx.reserves"):
                add(out["money"], f"{name}|{key}", float(s.get(name, 0) or 0) / (12 * gdp))
        for name, value in s.items():
            head, _, good = name.partition(".")
            if head == "production" and good in first:
                add(out["made"], f"{good}|{key}", money_of(first[good], value))
        living = sum(tile.population for tile in island.tiles)
        add(out["people"], key, living)
        return real, living, cpi


ORIGINAL = simulate.load_game


def run_copy(watch: Watch, copy: str, shift: int, turns: int) -> int:
    game = watch.load()
    defs, config = game.defs, game.config
    # 包みは字のファイルだけなので、写しは base64 で運び、使う時に戻す
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, f"age-s{copy}.b64.txt"), encoding="ascii") as fh:
        packed = base64.b64decode(fh.read())
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, f"age-s{copy}.json.gz")
        with open(path, "wb") as fh:
            fh.write(packed)
        world, _ = simulate.read_snapshot(path)
    watch.out["start"] = world.turn
    world.seed += shift
    off = 0
    for _ in range(turns):
        ahead = world.turn + 1
        for island in world.islands.values():
            if active(island.id, ahead):
                queue_orders(island, plan_turn(island, defs, config, ahead))
        for part in (plan_trade(world, defs, config), plan_war(world, defs, config)):
            for i, orders in part.items():
                if active(i, ahead):
                    queue_orders(world.islands[i], orders)
        game.engine.run_turn(world)
        off += len(tr.check(world))
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()
    watch.out["books_off"] = off  # 帳簿の突き合わせの外れ
    watch.out["digest"] = simulate.world_digest(world)
    return 0


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    copy, rest = take(rest, "--copy")
    if arm not in ARMS or not name:
        raise SystemExit("--arm base|line と --name が要る")
    began = time.time()
    watch = Watch(arm, bool(copy))
    watch.out["args"] = argv
    wanted = [f"{name}.w469.json"]
    if copy:
        shift, rest = take(rest, "--shift")
        turns, rest = take(rest, "--turns")
        if copy not in ("23", "24") or shift is None or turns is None or rest:
            raise SystemExit("--copy 23|24 には --shift と --turns が要る")
        code = run_copy(watch, copy, int(shift), int(turns))
    else:
        simulate.load_game = lambda path=None: watch.load()
        code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
        wanted.append(f"{name}.json")
    watch.out["seconds"] = round(time.time() - began)
    with open(f"{name}.w469.json", "w", encoding="utf-8") as fh:
        json.dump(watch.out, fh, ensure_ascii=False)
    print("戻り値", code, arm, watch.out["turns"], "ターン", watch.out["seconds"], "秒 人口", watch.out["population"], "飢え", watch.out["starved"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
