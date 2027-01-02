"""bank: 銀行の配当・売り買いの無い国債の利回り・利回りの上限（BK-65・BK-66・BK-67）の測り。計算は変えない。

w55-flight-0101・mk36-print-0101 の台本と同じ世界・同じ数え方で、腕と、数える物を足しただけ。

- 腕: --arm off（全部切）・pay（BK-65・BK-66 だけ入）・base（お金と物価の 3 つ: MK-36・FX-147・FX-145 が入）・rich（base ＋ BK-65・
  BK-66）・full（rich ＋ BK-67）。名前の終わりに p が付く腕（basep・richp・fullp）は、FX-145（外貨預金）だけ切
- 途中から入: --from 300 なら、300 ターン目まで全部切で回し、301 ターン目から腕の切り替えを入にする（ふだんの世界だけ）
- 借りて配る国の世界: --crisis 739 --push borrow --turns 204。種 739 の 49 島の世界を 84 ターン目まで切で回し、85 ターン目から腕の
  切り替えを入にする。資本取引が「自由」な国のうち番号の若い 3 つで、120 ターン目までの 36 か月、月の GDP と同じ額の 1 年の国債を
  毎月足して売り、**売れた分だけ**家計へ配る（中央銀行は新しい発行を引き受けない。売れ残りは支出を削る）。121 ターン目に元へ戻し、
  204 ターン目まで続ける。遊ぶ人の命令ではなく、国債を上限まで出し続けた国を作るための測りの道具
- お金を刷る国の世界: --crisis 739 --push hard --turns 204（mk36-print-0101 と同じ）
- ふだんの世界: simulate と同じ指定（--scenario open --seed 721 --turns 500）
- 数えは「組|期間」ごとの和で <名前>.w55.json に書く。組は crisis・calm（資本取引が自由な、残りの国）・other（自由でない、計画経済でない
  国）・planned・issuer（決済通貨を出す国）。ほかに
  bal  : 自己資本 ÷ 預金・国の借金 ÷ 年の GDP・利払い ÷ 国の収入・利回りが上限の月 など
  gap  : 区分ごとの、国債の利回りと、市中銀行が今の持ち高で求める利回りとの開き（1.5 ポイントを超えた月の数と、開きの和）
  bond_log: 国債のできごと（発行・売れ残り・買い支え・不履行）の数
  track: 国ごとに 50 ターンおきの [ターン, 組, 自己資本 ÷ 預金, 借金 ÷ 年の GDP, 利払い ÷ 収入, 1〜3 年の利回り, 銀行の数, 物価,
         家計の買った量（初めの値段、50 ターンの和）, 食べ物の足りない月, 停電の月, 中央銀行が買い支えた月, 利回りが上限の月, 不履行]
  lent : 借りて配る国の、売れて配れた額（月ごと）

    python bank_probe.py --arm pay --scenario open --seed 721 --turns 500 --name bank-pay-open-s721
    python bank_probe.py --arm pay --from 300 --scenario open --seed 721 --turns 500 --name bank-late-open-s721
    python bank_probe.py --arm full --crisis 739 --push borrow --turns 204 --name bank-full-borrow-s739
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate
from hakoniwa_core.autoplan import plan_trade, plan_turn, plan_war, queue_orders
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.market import auction
from hakoniwa_core.modules import bonds as bn
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules import trade as tr
from hakoniwa_core.trade import blocs, policy, traders
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import money_of

PRINTED = (("household", "price_outlook"), ("fx", "crisis_band", "enabled"))
FLIGHT = ("fx", "foreign_deposits", "enabled")
RICH = ("banking", "pay_out_when_rich")
IDLE, SHUT = ("bonds", "idle_yields_follow"), ("bonds", "shut_at_cap")
LOSSES = ("banking", "count_late_losses")  # BK-68: 決算の後の貸し倒れも損益に入れる（BK-65 と一緒に入にする）
ARMS = {
    "off": (), "pay": (RICH, LOSSES, IDLE), "base": (*PRINTED, FLIGHT), "rich": (*PRINTED, FLIGHT, RICH, LOSSES, IDLE), "full": (*PRINTED, FLIGHT, RICH, LOSSES, IDLE, SHUT),
    "basep": PRINTED, "richp": (*PRINTED, RICH, LOSSES, IDLE), "fullp": (*PRINTED, RICH, LOSSES, IDLE, SHUT),
}  # fmt: skip
# お金の刷り方 → (国が買い上げる食べ物の、先月売れた量に対する割合, ほかの暮らしの財の割合, 刷って家計に配るお金が月の GDP の何倍か)
PUSH = {"mild": (0.5, 0.5, 0.0), "hard": (0.5, 0.8, 1.0)}
PRINT = 36  # お金を刷る月の数
BORROW = {"borrow": 1.0, "borrow_half": 0.5}  # 国債を売ったお金を毎月家計へ配る（月の GDP の何倍か。売れ残りは支出を削る。中央銀行は引き受けない）
BASKET = {"grain", "food", "fish", "meat", "clothing", "consumer_goods", "luxury_crop", "fuel"}
SKIP = ("set_taxes", "set_labor_policy", "set_budget", "warehouse_trade")  # お金を刷る間、標準の計画から外す命令
KEEP = ("cb_independent", "bond_unsold", "income_tax", "consumption_tax", "corporate_tax", "unemployment_benefit", "minimum_wage")
LAYERS = ("owners", "engineers", "general")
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
MIDDLE = 300
NEW = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
COPY = ((96, "t85_96"), (120, "t97_120"), (156, "t121_156"))  # 危機の世界（刷る 36 か月のうち初めの 12 か月は分ける）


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


GROUPS: dict[int, str] = {}  # 島 → 組（ターンの初めに決める）


def group(island: Any) -> str:
    return GROUPS.get(island.id, "other")


def sort_out(world: Any, defs: Any, crisis: list[int]) -> None:
    """島を組に分ける。危機の国は初めに決めたまま、ほかは今の体制と資本取引の制限で。"""
    issuers = {c for i in world.islands for c in blocs.currencies_of(world, i)}
    for i, island in world.islands.items():
        if not island.has_economy:
            continue
        free = policy.capital_controls(island, defs) == policy.FREE
        GROUPS[i] = (
            "crisis" if i in crisis else "issuer" if i in issuers else "planned" if traders.is_planned(island) else "calm" if free else "other"
        )


def active(i: int, turn: int) -> bool:
    """命令を出す島か（写しを作った時と同じ。公開の世界の、手を入れていない国の割合に合わせてある）。"""
    return not (i % 5 == 0 or (i % 5 == 1 and turn > 36))


class Watch:
    def __init__(self, arm: str, copy: bool, later: int = 0) -> None:
        self.asleep = copy  # 育った世界の、腕を分けるまで（数えない）
        self.later = later  # このターンまで切で回し、次のターンから腕の切り替えを入にする（0 なら初めから）
        self.arm, self.periods, self.last = arm, COPY if copy else NEW, "t157_end" if copy else "t301_end"
        tables = (
            "cells", "people", "real_gdp_by", "spend", "made", "cpi", "jobless", "underfed", "deaths",
            "depth", "short", "no_offer", "bought", "power", "prices", "left", "fac_turns", "stopped", "swing",
            "events", "split", "money", "log_kinds", "rates", "grades", "level", "zig", "home",
            "flight", "share", "banks", "moves",
        )  # fmt: skip
        self.out: dict[str, Any] = {"arm": arm, "turns": 0, "starved": 0, "mismatch": 0, "crisis": [], "months": {}, "traded": {}, "calm_held": [], "printed": {}, "widened": {}} | {t: {} for t in tables}
        self.first: dict[int, dict[str, int]] = {}  # 島 → 初めの値段
        self.targets: dict[tuple[int, int], int] = {}  # (島, 施設) → 前のターンの作る量の目標
        self.past: dict[tuple[int, str], tuple[int, float]] = {}  # (島, 財) → 前のターンの値段と、その前からの動き
        self.gdp: list[float] = []
        self.rates: dict[tuple[int, str], int] = {}  # (島, 通貨) → 前のターンのレート
        self.worst: dict[int, float] = {}  # 島 → これまででいちばん大きい目減り
        self.fifty: dict[int, list[float]] = {}  # 島 → 前の track からの、買った量・食べ物・停電・買い支え・上限・不履行
        self.crisis: list[int] = []
        self.volume: list[float] = []  # ターンごとの、作った物の量（初めの値段で足した額）
        self.now = ("", "")  # 今計算している市場の、島の「体制|期間」と財

    def period(self, t: int) -> str:
        return next((name for end, name in self.periods if t <= end), self.last)

    def switch_on(self, game: Any) -> None:
        for *path, last in ARMS[self.arm]:
            node = game.config.raw
            for name in path:
                node = node[name]
            assert node[last] is False, last
            node[last] = True

    def load(self) -> Any:
        game = ORIGINAL()
        for path in (*PRINTED, FLIGHT, RICH, LOSSES, IDLE, SHUT):
            assert game.config.get(".".join(path)) is False, "版が違う"
        if not self.asleep and not self.later:
            self.switch_on(game)
        self.out["switch"] = [game.config.get(".".join(p)) for p in (*PRINTED, FLIGHT, RICH, LOSSES, IDLE, SHUT)]
        defs, config = game.defs, game.config
        run, clear, book = game.engine.run_turn, auction.clear, mk.Market._clear_book
        quote = bn.Bonds._quote_idle

        def quoted(island, ctx):
            # 売り買いの無い区分の利回りを動かした後の、区分ごとの利回りと、市中銀行が今の持ち高で求める利回りとの開き
            quote(island, ctx)
            if self.asleep:
                return
            was = island.scratch.get("bond_burden")
            yields, key = island.economy.finance.get("yields") or [], f"{group(island)}|{self.period(ctx.turn)}"
            for k, turns in enumerate(ctx.config.get("bonds.bucket_terms")[: len(yields)]):
                gap = (bn.asked_yield(island, ctx, turns) - yields[k]) / 100
                cell(self.out.setdefault("gap", {}), f"{k}|{key}", 1, abs(gap) > 1.5, abs(gap), yields[k] >= 1999)
            if was is None:
                island.scratch.pop("bond_burden", None)
            else:
                island.scratch["bond_burden"] = was

        bn.Bonds._quote_idle = staticmethod(quoted)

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
            if self.later and world.turn == self.later:
                self.switch_on(game)
                self.out["switch"] = [config.get(".".join(p)) for p in (*PRINTED, FLIGHT, RICH, LOSSES, IDLE, SHUT)]
                self.out["later"] = [world.turn, simulate.world_digest(world)]
            if world.turn == MIDDLE:  # 途中から入の腕が、ここまで切の腕と同じ道を通ったかを見るため
                self.out["digest300"] = simulate.world_digest(world)
            sort_out(world, defs, self.crisis)
            mk.auction.clear, mk.Market._clear_book = watched, clear_book
            try:
                report = run(world)
            finally:
                mk.auction.clear, mk.Market._clear_book = clear, book
            self.out["turns"] += 1
            self.volume.append(0.0)
            self.out["mismatch"] += len(tr.fxmoney.reconcile(world))
            seen = [self.look(i, world.turn, defs, config) for i in world.islands.values() if i.has_economy]
            for island in world.islands.values():
                if island.has_economy:
                    self.money(world, island, config)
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
        for good, price in island.economy.prices.items():
            if first.get(good) and price > 0:
                cell(out["prices"], f"{good}|{key}", 1, math.log(price / first[good]))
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
            if "bond" in entry.kind or "default" in entry.kind:
                add(out.setdefault("bond_log", {}), f"{entry.kind}|{key}", 1)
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


    def money(self, world: Any, island: Any, config: Any) -> None:
        """外貨への逃げ・為替・銀行。統計と帳簿を読むだけ。"""
        out, s, turn = self.out, island.stats, world.turn
        key = f"{group(island)}|{self.period(turn)}"
        issuers = [c for c in blocs.currencies_of(world, island.id) if c != island.id]
        home = world.islands.get(issuers[0]) if issuers else None
        mine = float(s.get("inflation.expected", 0) or 0)
        theirs = float(home.stats.get("inflation.expected", 0) or 0) if home else 0.0
        loss = mine - float(s.get("deposit_rate", 0) or 0) / 100 - max(0.0, theirs)
        self.worst[island.id] = max(self.worst.get(island.id, -9.0), loss)
        printed = float(s.get("inflation.expected.monetization", 0) or 0)
        out["printed"][str(island.id)] = round(max(out["printed"].get(str(island.id), -9.0), printed), 4)
        if wide := sum(k.startswith("fx.width.") for k in s):  # 為替の値幅を広げた板の数
            out["widened"][str(island.id)] = out["widened"].get(str(island.id), 0) + wide
        saved = sum(float(s.get(f"layer.{n}.deposits", 0) or 0) for n in LAYERS)
        held, firms = (float(s.get(f"fx.holdings.{n}", 0) or 0) for n in ("households", "firms"))
        share = held / max(1.0, held + saved)
        cell(out["flight"], key, 1, loss > 0.10, loss > 0.20, held + firms > 0)
        cell(out["share"], key, 1, share, loss > 0.10 and share)
        if held + firms > 0 and self.worst[island.id] <= 0.10:
            out["calm_held"].append([island.id, turn, round(100 * share, 2)])
        ratios = [v for k, v in s.items() if k.startswith("bank.") and k.endswith(".capital_ratio")]
        worth = [v for k, v in s.items() if k.startswith("bank.") and k.endswith(".net_worth")]
        floor = config.get("banking.capital_floor")
        year = 12 * max(1.0, float(s.get("gdp", 0) or 0))
        worthy, owed = sum(worth), sum(v for k, v in s.items() if k.startswith("bank.") and k.endswith(".deposits"))
        lent = sum(v for k, v in s.items() if k.startswith("bank.") and k.endswith(".loans"))
        debt, burden = float(s.get("debt", 0) or 0) / year, min(5.0, float(s.get("bonds.burden", 0) or 0))
        rate, mine_cb = float(s.get("yield.1", 0) or 0), float(s.get("bonds.central_bank", 0) or 0) / year
        written = 12 * float(s.get("loans.write_off", 0) or 0) / max(1, owed)  # 損益に入った貸し倒れ ÷ 預金（年。BK-68）
        cell(out.setdefault("bal", {}), key, 1, worthy / max(1, owed), debt, burden, rate >= 19.99, owed / year, lent / year, len(worth), rate, mine_cb, written)
        top, default = float(s.get("yield.1", 0) or 0) >= 19.99, (island.economy.finance.get("default_turn") == turn)
        kinds = {e.kind for e in island.log}
        tally = self.fifty.setdefault(island.id, [0.0] * 6)
        first, got = self.first.get(island.id) or {}, island.scratch.get("household_bought") or {}
        month = (
            sum(money_of(first.get(g, 0), q) for g, q in got.items() if q), float(s.get("food.ratio", 1) or 1) < 0.95,
            float(s.get("power.short_supply", 0) or 0) > 0.03, "bonds_backstop" in kinds, top, default,
        )  # fmt: skip
        for n, v in enumerate(month):
            tally[n] += v
        if turn % 50 == 0:
            row = [turn, group(island), round(worthy / max(1, owed), 4), round(float(s.get("debt", 0) or 0) / year, 3)]
            row += [round(float(s.get("bonds.burden", 0) or 0), 3), round(float(s.get("yield.1", 0) or 0), 2), len(worth)]
            row += [round(float(s.get("cpi", 0) or 0), 1), *(int(v) for v in tally)]
            out.setdefault("track", {}).setdefault(str(island.id), []).append(row)
            self.fifty[island.id] = [0.0] * 6
        cell(out["banks"], key, len(worth), sum(v < floor for v in ratios), sum(v < 0 for v in worth), int(s.get("banks.failed", 0) or 0))
        rates = {str(c): fxrates.rate(island, int(c)) for c in fxrates.rates(island)}
        for c, now in rates.items():
            was = self.rates.get((island.id, c))
            if was:
                step = now / was - 1
                cell(out["moves"], key, 1, abs(step), abs(step) > 0.0205)
            self.rates[island.id, c] = now
        if island.id in self.crisis:
            c = str(issuers[0]) if issuers else ""
            traded = out["traded"].setdefault(str(island.id), {"first": {}, "last": {}, "weight": {}})  # 輸入する財の自国の値段（刷る間の始まりと終わり）
            month, cpi = turn - GROWTH, max(1e-9, float(s.get("cpi", 0) or 0))
            if month in (1, PRINT):
                traded["first" if month == 1 else "last"] = {m.good: m.price for m in island.markets}
            if PRINT - 12 < month <= PRINT:
                for m in island.markets:
                    bought = float(s.get(f"import.{m.good}", 0) or 0)
                    if bought:
                        traded["weight"][m.good] = round(traded["weight"].get(m.good, 0) + bought / cpi, 1)
            out["months"].setdefault(str(island.id), []).append({
                "turn": turn, "cpi": round(float(s.get("cpi", 0) or 0), 2), "expected": round(mine, 4), "loss": round(loss, 4), "issuer": round(theirs, 4),
                "abroad": round(float(home.stats.get("cpi", 0) or 0), 2) if home else 0,
                "share": round(share, 5), "households": held, "firms": firms, "deposits": saved, "gdp": float(s.get("gdp", 0) or 0),
                "rate": rates.get(c), "to": s.get("fx.flight.to"), "wanted": s.get(f"fx.wanted.{c}"), "volume": s.get(f"fx.volume.{c}"),
                "reserves": s.get("fx.reserves"), "borrowed": s.get("fx.swap.borrowed"), "jobless": s.get("unemployment"), "fed": s.get("food.ratio"),
                "failed": s.get("banks.failed"), "banks": len(worth), "imports": s.get("trade.imports"), "exports": s.get("trade.exports"),
                "debt": s.get("debt"), "burden": s.get("bonds.burden"), "y": [s.get(f"yield.{k}") for k in range(4)], "cb": s.get("bonds.central_bank"), "under": s.get("bonds.underwritten"), "stock": [s.get(f"bank.{n.split('.')[1]}.net_worth") for n in s if n.startswith("bank.") and n.endswith(".net_worth")],
                "stability": s.get("politics.stability"), "halted": s.get("politics.halted"), "pop": s.get("population"),
                "printed": round(printed, 4), "wage": s.get("wage.average"), "width": s.get(f"fx.width.{c}"), "dark": s.get("power.short_supply"),
            })  # fmt: skip


def squeeze(island: Any, push: str) -> int:
    """国が、中央銀行の刷ったお金で、暮らしの財を市場から買い上げる（戦時の買い上げの形）。決めは命令でなく直に入れる。
    月の終わりに家計へ配るお金を返す。"""
    p, economy = island.policy, island.economy
    if push in BORROW:
        p.cb_independent, p.bond_unsold = False, "cut"
        gift = int(BORROW[push] * float(island.stats.get("gdp", 0) or 0))
        economy.finance["extra_issue"] = {"amount": gift, "term": "bond_1y"}
        return gift
    food, other, cash = PUSH[push]
    p.cb_independent, p.bond_unsold = False, "underwrite"
    p.income_tax = p.consumption_tax = p.corporate_tax = 0
    p.unemployment_benefit = 10000
    bill = 0
    for m in island.markets:
        quantity, limit = int(m.volume * (food if m.good in FOODS else other)), int(m.price * 1.1) + 1
        if m.good in BASKET and quantity > 0:
            economy.ext.setdefault("warehouse_orders", []).append({"good": m.good, "side": "buy", "quantity": quantity, "limit": limit})
            bill += quantity * limit // 1000
    p.budget["warehouse"] = bill * 12 + 12
    gift = int(cash * float(island.stats.get("gdp", 0) or 0))
    economy.finance["underwrite_order"] = {"amount": bill + gift, "term": "bond_1y"}
    return gift


def hand_out(island: Any, gift: int) -> None:
    """刷ったお金を、技術者と一般の家計に、人数で割って配る（遊ぶ人の命令には無い。物価を上げるための測りの道具）。"""
    gift = min(gift, max(0, ledger.money(island, ledger.GOV)))
    homes = {n: h for n, h in island.economy.households.items() if n in ("engineers", "general")}
    people = sum(h["persons"] for h in homes.values())
    for name, home in homes.items():
        part = gift * home["persons"] // max(1, people)
        if part > 0:
            ledger.pay(island, ledger.GOV, f"hh:{name}", part, "unemployment_benefit")
            if home.get("income"):
                home["income"][-1] += part


ORIGINAL = simulate.load_game


def run_crisis(watch: Watch, seed: int, turns: int, push: str) -> int:
    game = watch.load()
    defs, config = game.defs, game.config
    world = simulate.generate_world(seed, SIZE, config, defs)
    off, before = 0, {}
    while world.turn < turns:
        ahead = world.turn + 1
        if world.turn == GROWTH:
            watch.out["digest84"] = simulate.world_digest(world)
            watch.asleep = False
            watch.switch_on(game)
            watch.out["switch"] = [config.get(".".join(p)) for p in (*PRINTED, FLIGHT, RICH, LOSSES, IDLE, SHUT)]
            issuers = sorted({c for i in world.islands for c in blocs.currencies_of(world, i)})
            free = [
                i for i, isl in world.islands.items()
                if isl.has_economy and policy.capital_controls(isl, defs) == policy.FREE and not traders.is_planned(isl) and i not in issuers and active(i, ahead)
            ]  # fmt: skip
            watch.crisis = watch.out["crisis"] = free[:3]
            watch.out["issuers"], watch.out["free"] = issuers, free
            for c in issuers:
                world.islands[c].policy.capital_controls = policy.FREE
            before = {i: {k: getattr(world.islands[i].policy, k) for k in KEEP} | {"warehouse": world.islands[i].policy.budget.get("warehouse")} for i in watch.crisis}
        printing, gifts = GROWTH < ahead <= GROWTH + PRINT, {}
        for island in world.islands.values():
            if not active(island.id, ahead):
                continue
            orders = plan_turn(island, defs, config, ahead)
            if island.id in watch.crisis and printing:
                orders = [o for o in orders if o[0] not in SKIP]
                gifts[island.id] = squeeze(island, push)
            elif island.id in watch.crisis and ahead == GROWTH + PRINT + 1:  # 元の決めに戻す
                was = before[island.id]
                for k in KEEP:
                    setattr(island.policy, k, was[k])
                if was["warehouse"] is None:
                    island.policy.budget.pop("warehouse", None)
                else:
                    island.policy.budget["warehouse"] = was["warehouse"]
                island.economy.finance.pop("underwrite_order", None)
            queue_orders(island, orders)
        for part in (plan_trade(world, defs, config), plan_war(world, defs, config)):
            for i, orders in part.items():
                if active(i, ahead):
                    queue_orders(world.islands[i], orders)
        game.engine.run_turn(world)
        for i, gift in gifts.items():
            if push in BORROW:  # 売れた分だけ配る（このターンの初めの bonds_issued が、足した発行）
                first = next((e for e in world.islands[i].log if e.kind in ("bonds_issued", "bonds_unsold")), None)
                gift = min(gift, first.args["amount"]) if first is not None and first.kind == "bonds_issued" else 0
                watch.out.setdefault("lent", {}).setdefault(str(i), []).append(gift)
            hand_out(world.islands[i], gift)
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
    crisis, rest = take(rest, "--crisis")
    push, rest = take(rest, "--push")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    later, rest = take(rest, "--from")
    if later and (crisis or int(later) <= 0):
        raise SystemExit("--from はふだんの世界だけ")
    began = time.time()
    watch = Watch(arm, bool(crisis), int(later or 0))
    watch.out["args"] = argv
    wanted = [f"{name}.w55.json"]
    if crisis:
        turns, rest = take(rest, "--turns")
        if turns is None or int(turns) <= GROWTH or push not in (*PUSH, *BORROW) or rest:
            raise SystemExit(f"--crisis <種> には --push {'|'.join((*PUSH, *BORROW))} と --turns <{GROWTH} より大きい数> が要る")
        code = run_crisis(watch, int(crisis), int(turns), push)
    else:
        simulate.load_game = lambda path=None: watch.load()
        code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
        wanted.append(f"{name}.json")
    watch.out["seconds"] = round(time.time() - began)
    with open(f"{name}.w55.json", "w", encoding="utf-8") as fh:
        json.dump(watch.out, fh, ensure_ascii=False)
    print("戻り値", code, arm, watch.out["turns"], "ターン", watch.out["seconds"], "秒 人口", watch.out["population"], "飢え", watch.out["starved"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
