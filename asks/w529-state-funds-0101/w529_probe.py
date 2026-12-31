"""w529: 国営の施設に国が用意する運転資金の直しの測り。game.yaml の値を替えるだけで、計算は変えない（板寄せの答えと帳簿は読むだけ）。

- BK-62 `firms.state_funds_at_traded`（台帳 W-529。既定は切）: 国営の施設に国が用意する運転資金を、売り買いのあった値段で見る
- 腕: --arm base（切）・pay（入）。どちらも、次に出す見込みの版の姿の上（値札が在庫で動く MK-71 は入、原料の在庫の埋め方
  market.input_adjust は 0.5。どちらも見直し待ち）
- 世界: 新しく作る世界は simulate と同じ指定（--scenario open --seed 701 --turns 500）。
  育った世界は --grow 41 --turns 240（種 41〜56 の 49 島の世界を作り、84 ターン目までは、どの腕も base の形で回す。85 ターン目から
  腕の切り替えを入にして、240 ターン目まで続ける。10 島は一度も命令なし、10 島は 36 ターン目で命令が止まり、29 島は標準の計画の
  命令を毎ターン出す）。84 ターン目の指紋 digest84 は、同じ種なら腕によらず同じになる。数えるのは 85 ターン目から
- 数えは「体制|期間」（体制は planned と other）ごとの和で <名前>.w529.json に書く。w477-market-tag-0101 の台本と同じ数えに、次を足した。
  boom は [島×ターン, 国の預金が月の GDP（直近 12 か月の平均）の 120 か月分を超えた数, 24 か月分を超えた数, 中央銀行の持つ国債が
  120 か月分を超えた数（W-333 の測りと同じ見方）]。inject は、政府が国営の施設に
  出資した額 ÷ その月の GDP の和。wild は [値段のある財×島×ターン, 売り手がいないのに値段が初めの 100 倍を超えていた数]

    python w529_probe.py --arm pay --scenario open --seed 701 --turns 500 --name w529-pay-open-s701
    python w529_probe.py --arm pay --grow 41 --turns 240 --name w529-pay-grow-s41
"""

from __future__ import annotations

import json
import math
import os
import sys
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

# 腕 → 入にする切り替え（firms の下）
ARMS = {"base": (), "pay": ("state_funds_at_traded",)}
NEXT = 0.5  # 原料の在庫の埋め方（market.input_adjust。次に出す見込みの値）
BOOM, SWELL, WILD = 120, 24, 100  # 国の預金が GDP の何か月分か（2 つ）と、値段が初めの何倍か
SHORT = 0.02  # 買えなかった量が売りの量のこの割合を超えれば「足りない」
POWER_SHORT = 0.97  # 売りが買いたい量のこの割合を下回れば停電
STOPPED = 100  # 稼働率がこの千分率に届かない工場は「止まっている」
SPLIT = 0.5  # 売り手どうしの売れた割合がこれより離れれば「全部と 0 に割れた」
ZIG = 0.02  # 続く 2 か月の値段の動きが逆向きで、どちらもこれより大きければ「1 か月おきに逆へ動いた」
GROWTH, SIZE = 84, 49  # 育った世界の、腕を分ける前のターン数と島の数
FOODS = ("grain", "fish", "meat", "food")
EVENTS = (
    "private_entry", "private_entry_small", "private_growth", "grade_started", "facility_bankrupt", "facility_closed", "facility_closing",
    "private_site_abandoned", "facility_grown", "facility_expanded",
)  # fmt: skip
SPENDS = ("households", "construction", "inventory", "warehouse", "exports", "imports")
NEW = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
COPY = ((96, "t85_96"), (168, "t97_168"), (240, "t169_240"))  # 育った世界の初めの 12 ターンは読まない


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
        self.asleep = copy  # 育った世界の、腕を分けるまで（数えない）
        self.arm, self.periods, self.last = arm, COPY if copy else NEW, "t241_end" if copy else "t301_end"
        tables = (
            "cells", "people", "real_gdp_by", "spend", "made", "cpi", "jobless", "underfed", "deaths",
            "depth", "short", "no_offer", "bought", "power", "prices", "left", "fac_turns", "stopped", "swing",
            "events", "split", "money", "log_kinds", "rates", "grades", "level", "zig", "home",
            "boom", "inject", "wild", "topped",
        )  # fmt: skip
        self.out: dict[str, Any] = {"arm": arm, "turns": 0, "starved": 0} | {t: {} for t in tables}
        self.first: dict[int, dict[str, int]] = {}  # 島 → 初めの値段
        self.targets: dict[tuple[int, int], int] = {}  # (島, 施設) → 前のターンの作る量の目標
        self.past: dict[tuple[int, str], tuple[int, float]] = {}  # (島, 財) → 前のターンの値段と、その前からの動き
        self.gdp: list[float] = []
        self.gdps: dict[int, list[float]] = {}  # 島 → 直近 12 ターンの GDP
        self.volume: list[float] = []  # ターンごとの、作った物の量（初めの値段で足した額）
        self.now = ("", "")  # 今計算している市場の、島の「体制|期間」と財

    def period(self, t: int) -> str:
        return next((name for end, name in self.periods if t <= end), self.last)

    def switch_on(self, game: Any) -> None:
        for name in ARMS[self.arm]:
            game.config.raw["firms"][name] = True

    def load(self) -> Any:
        game = ORIGINAL()
        market, firms = game.config.raw["market"], game.config.raw["firms"]
        assert market["ask_follows_stock"] is True and market["input_adjust"] == 0.25, "版が違う（MK-71 は入、在庫の埋め方は 0.25）"
        assert hasattr(mk, "stock_drawdown"), "MK-71 の直した形が入っていない"
        assert firms["state_funds_at_traded"] is False, "直しが入っていない"
        market["input_adjust"] = NEXT
        if not self.asleep:
            self.switch_on(game)
        self.out["switch"] = {"state_funds_at_traded": firms["state_funds_at_traded"], "input_adjust": NEXT}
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
            if self.asleep:
                return run(world)
            mk.auction.clear, mk.Market._clear_book = watched, clear_book
            try:
                report = run(world)
            finally:
                mk.auction.clear, mk.Market._clear_book = clear, book
            self.out["turns"] += 1
            self.volume.append(0.0)
            seen = [self.look(i, world.turn, defs, config) for i in world.islands.values() if i.has_economy]
            self.out["made_last"] = sum(self.volume[-50:]) / len(self.volume[-50:])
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
            was, move = self.past.get((island.id, r.good), (0, 0.0))
            now = r.price / was - 1 if was > 0 else 0.0
            if r.volume > 0 and move and was > 0:
                cell(out["zig"], f"{r.good}|{key}", 1, now * move < 0 and min(abs(now), abs(move)) > ZIG)
            self.past[island.id, r.good] = (r.price, now)
            if r.good in FOODS:
                asked = list((r.buyers or {}).get("household") or ()) + [0, 0, 0, 0]
                short = asked[0] - asked[1] + asked[3]  # 頼んだが買えなかった量と、取り分が足りずに頼まなかった量
                if short + asked[1] > 0:
                    cell(out["home"], f"{r.good}|{key}", 1, short / (short + asked[1]))
            unmet = mk.unmet_demand(island, config, r)
            lack = unmet - max(0, r.supply - r.volume)
            if r.supply <= 0 < unmet:
                add(out["depth"], f"{r.good}|{key}", 1.0)
                add(out["no_offer"], f"{r.good}|{key}", 1)
            elif lack > SHORT * r.supply:
                add(out["depth"], f"{r.good}|{key}", lack / (unmet + r.volume))
                add(out["short"], f"{r.good}|{key}", 1)
        offered = {r.good for r in island.markets if r.supply > 0}
        for good, price in island.economy.prices.items():
            if first.get(good) and price > 0:
                cell(out["prices"], f"{good}|{key}", 1, math.log(price / first[good]))
                cell(out["wild"], key, 1, good not in offered and price > WILD * first[good])
        for f in island.facilities:
            if not f.built:
                continue
            add(out["fac_turns"], f"{f.kind}|{key}", 1)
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
                start, price = first.get(good, 0), island.economy.prices.get(good, 0)
                if start and price > 0:  # 家計が買った物を、初めの値段で足した額と、今の値段で足した額
                    cell(out["level"], key, money_of(start, qty), money_of(price, qty))
        ratio = s.get("food.ratio")
        if ratio is not None:
            add(out["underfed"], key, ratio < 0.95)
        out["starved"] += int(s.get("population.starved", 0) or 0)
        add(out["deaths"], key, int(s.get("population.deaths", 0) or 0))
        idle = float(s.get("unemployment", 0) or 0)
        cell(out["jobless"], key, 1, idle > 0.2, idle)
        cpi, gdp = float(s.get("cpi", 0) or 0), float(s.get("gdp", 0) or 0)
        real = gdp * 100.0 / cpi if cpi else 0.0
        add(out["cells"], key, 1)
        past = self.gdps.setdefault(island.id, [])
        past.append(gdp)
        del past[:-12]
        usual = max(1.0, sum(past) / len(past))
        saved = float(s.get("money.deposits", 0) or 0)
        held = float(s.get("bonds.central_bank", 0) or 0)
        cell(out["boom"], key, 1, saved > BOOM * usual, saved > SWELL * usual, held > BOOM * usual)
        paid = sum(
            e.amount for e in island.journal
            if e.kind == "capital_injection" and e.debit.startswith("fac:") and e.credit.startswith("bank:")
        )  # fmt: skip
        add(out["inject"], key, paid / usual)
        add(out["topped"], key, float(s.get("firms.sites_topped_up", 0) or 0) / usual)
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
                worth = money_of(first[good], value)
                add(out["made"], f"{good}|{key}", worth)
                self.volume[-1] += worth
        living = sum(tile.population for tile in island.tiles)
        add(out["people"], key, living)
        return real, living, cpi


ORIGINAL = simulate.load_game


def run_grow(watch: Watch, seed: int, turns: int) -> int:
    game = watch.load()
    defs, config = game.defs, game.config
    world = simulate.generate_world(seed, SIZE, config, defs)
    off = 0
    while world.turn < turns:
        if world.turn == GROWTH:
            watch.out["digest84"] = simulate.world_digest(world)
            watch.asleep = False
            watch.switch_on(game)
            watch.out["switch"] = {"state_funds_at_traded": game.config.raw["firms"]["state_funds_at_traded"], "input_adjust": NEXT}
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
    grow, rest = take(rest, "--grow")
    if arm not in ARMS or not name:
        raise SystemExit("--arm base|pay と --name が要る")
    began = time.time()
    watch = Watch(arm, bool(grow))
    watch.out["args"] = argv
    wanted = [f"{name}.w529.json"]
    if grow:
        turns, rest = take(rest, "--turns")
        if turns is None or int(turns) <= GROWTH or rest:
            raise SystemExit(f"--grow <種> には --turns <{GROWTH} より大きい数> が要る")
        code = run_grow(watch, int(grow), int(turns))
    else:
        simulate.load_game = lambda path=None: watch.load()
        code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
        wanted.append(f"{name}.json")
    watch.out["seconds"] = round(time.time() - began)
    with open(f"{name}.w529.json", "w", encoding="utf-8") as fh:
        json.dump(watch.out, fh, ensure_ascii=False)
    print("戻り値", code, arm, watch.out["turns"], "ターン", watch.out["seconds"], "秒 人口", watch.out["population"], "飢え", watch.out["starved"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
