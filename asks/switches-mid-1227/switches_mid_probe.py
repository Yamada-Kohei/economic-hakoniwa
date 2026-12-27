"""オフのまま main に入っている 4 つを、途中のターンから入にする形の見分け（switches-mid。switches-on4-1227 の
台本に、途中から一部だけを入にする腕と、作り手の消えた記録を足した物）。計算は変えない（読むだけ）。

- 家計の電気の段の注文（LB-47 `power.household_curve`）
- 管財人の歯止めと資金計画（BK-56・57、FM-78〜80 `firms.receiver_limits.enabled`・`.budget`）
- 製油所の化学品寄りの作り方（FM-76 `firms.refinery_cracking`）

腕: --arm off（4 つとも切）と、切で回した世界を途中のターンから入にする 4 つ（--turns 500 なら 301、300 なら
151 ターン目から。もう動いている公開の世界で入にするのと同じ形）: mrc（製油所だけ）、mrl（管財人の 2 つと
製油所）、mhc（家計の電気と製油所）、mid（4 つとも）。

製油所の切り替えは定義の読み込みで効く（requires_setting）ので、設定を替えてから定義を読む。途中から入の腕は、
切と入のゲームを 2 つ作っておき、動いているゲーム（simulate に渡す Running）と、記録の係の持つ定義を丸ごと替える
（鉄くずの台本 e35_probe.py の mid と同じ形）。

数える物（どの腕も同じ）:
- world: 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数
  （島の平均）、飢えで亡くなった人。崩れ・失業率・物の消費は simulate の出力（<名前>.json）を読む
- track: ターンごとの [実質 GDP, 物価指数, 人口, 飢え, 輸入の額 ÷ 物価指数, 商社の数, 海運業の数, 船の数,
  失業率の島の平均]（前の不合格は、商社と船が減って貿易が止まる形だった）
- power: 家計の層に届いた電気。dark = 発電が売れ残った送電網で、要る量の 5% も届かなかった島×層×ターン。
  cliff = 同じ網で、前の 1 本の注文なら 0 になっていた島×層×ターン（電気の値段が 使う額 × 0.3 ÷ 要る量
  を超えた）。cliff のうち 5% 以上届いた分（saved）が、家計の電気の切り替えが実際に効いた数
- receiver: 管財人が動かしている施設×ターン、運転資金の銀行の残高が返ってくる見込みの額（cover）と、その
  2 倍を超えた施設×ターン（over1・over2。late は、入にするターン ＋ 24 より後だけの分。経過措置で
  割って消す間は、わざと超えたままにする）、差し押さえから 24 ターンを超えて残る施設×ターン、売れた時・
  取り壊した時に返らなかった額（lost）、清算・償却・貸せなかった月の数。途中から入では、入にする前からの元金が残る
  施設×ターン（held。held_late は 24 ターンたった後だけ）と、入にしてからの 1 ターンずつの残り（held_owed）
- refinery: 建った製油所のある島×ターンと、そのうち化学品・燃料の品切れ（economy.ext["shortage"]。前の測り
  ship-exit-oil-1203 と同じ数え方）、化学品寄りで動いた施設×ターン。refinery_marks は、製油所の建ったことのある
  島ごとの 1 ターン 1 字の並び（. は製油所なし。1 = 化学品の品切れ、2 = 燃料の品切れ、4 = 化学品寄りで動く製油所が
  ある、の和）。替えた島だけの差を後から見るため（ネオンの確かめ #9894 の 3）
- season: 気候帯×月ごとの、一般の層に届いた電気の割合・幸福度・町が育った数（水力の渇水の月に、値段が
  上がった分だけ家計が控えることが、暮らしと町の育ちに響かないかを見る。ネオンの見直し #9892 の 2）
- after: 入にするターン（どの腕も同じターンで切る）の前 12 ターンと後 40 ターンの 1 ターンずつ
  （24 ターン後の期限で清算へ移った施設の取り壊しは 36 ターン後、銀行の破綻はその次のターンに出る。#9892 の 5）
- log_kinds: ログの種類ごとの数
- gone: 入にする 24 ターン前からの、財の作り手が消えた記録 [ターン, 島, 形, 施設, 作る財]。形は b = 倒産して差し
  押さえられた、c = 管財人が動かすのをやめて清算に移った、x = 施設が無くなった（取り壊し・閉鎖）。x の後の字は
  その前の様子（o = ふつう、r = 管財人が動かしていた、h = 差し押さえたまま止まっていた）。品切れの前に、その財の
  作り手が消えていたかを見るため

    python switches_mid_probe.py --arm off|mrc|mrl|mhc|mid --scenario plan --seed 1 --turns 500 \\
        --name so4-mrl-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import gate, measure, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import month_of, world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import SEIZED, in_receivership, receivership
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules.production import Production
from hakoniwa_core.nature import climate_of
from hakoniwa_core.trade import is_shipping, traders_of
from hakoniwa_core.turn import Engine

CURVE = "power.household_curve"
LIMITS = "firms.receiver_limits.enabled"
BUDGET = "firms.receiver_limits.budget"
CRACK = "firms.refinery_cracking"
SWITCHES = (CURVE, LIMITS, BUDGET, CRACK)
ARMS = {  # off のほかは、途中のターンからこの切り替えを入にする
    "off": (),
    "mrc": (CRACK,),
    "mrl": (LIMITS, BUDGET, CRACK),
    "mhc": (CURVE, CRACK),
    "mid": SWITCHES,
}
# どの腕でも同じ土台（名前, main の既定の値。違えば止める。--any-base なら見ない: 手元の試し）
BASE = (
    ("fx.import_due_bid", True),
    ("power.owners_keep_food", True),
    ("trade.fresh_bloc_choice", True),
    ("trade.second_bloc_import", True),
    ("trade.cargo_at_cost.gdp", True),
    ("trade.cargo_at_cost.profit", True),
    ("trade.foreign_carrier.caps_ship_price", True),
    ("climate.seasonal_flow", True),
    ("market.clearance_line_rises", True),
    ("firms.ranch_fishery_lumber_grades", True),
    ("firms.grade_checks", True),
    ("freight.weight.enabled", True),
    ("recycling.enabled", True),
    ("recycling.mill_charge", True),
    ("trade.contract_bloc_currency", True),
    ("producer_services.enabled", False),
)
FLIP = {500: 301, 300: 151}  # 入にするターン（--turns → このターンの計算から入）
PETRO = "petrochemical"
DARK = 0.05  # 要る量のこの割合も届かなければ「ほとんど届かない」
FLOWS = (  # 島の統計のうち、ターンごとに足す物
    "firms.receiver_converted",
    "firms.receiver_unpaid",
    "receivership.written_down",
    "receivership.unfunded",
    "receivership.relapsed",
    "receivership.swept",
    "receivership.interest_unpaid",
    "labor.dismissed",
    "banks.failed",
)


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def period(t: int) -> str:
    return "t1_120" if t <= 120 else "t121_300" if t <= 300 else "t301_end"


def group(island: Any) -> str:
    return "planned" if island.regime.get("economy") == "planned" else "other"


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def lookup(raw: dict, path: str) -> tuple[dict, str]:
    *head, last = path.split(".")
    for k in head:
        raw = raw[k]
    if last not in raw:
        raise KeyError(path)
    return raw, last


class Running:
    """simulate に渡す、動いているゲーム。途中で中身を入の物へ丸ごと替える。"""

    def __init__(self, game: Game) -> None:
        self.game = game

    config = property(lambda self: self.game.config)
    defs = property(lambda self: self.game.defs)
    registry = property(lambda self: self.game.registry)
    engine = property(lambda self: self.game.engine)
    calendar = property(lambda self: self.game.calendar)


def remember(cls: Any, seen: list) -> None:
    """simulate の中で作られる記録の係を seen に入れておく（途中で定義を替えるため）。"""
    original = cls.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    cls.__init__ = init


class Power:
    """家計の層に届いた電気を、統計（UI-89 の _note_homes）と同じ所で数える。"""

    def __init__(self) -> None:
        self.limits: dict[int, int] = {}  # 買い手の id → 前の形（1 本の注文）の指値
        self.cells: dict[str, list] = {}  # 層 → [売れ残った網の要る量, 届いた量, 前の形なら 0 か]
        self.out: dict[str, Any] = {
            "cells": {},  # "層|grp|期間" → 島×ターン
            "dark": {},
            "cliff": {},
            "saved": {},
            "dark_islands": {},  # 島 → dark の数
            "need": 0.0,
            "got": 0.0,
            "unaffordable_5": 0,  # 統計 power.household_unaffordable が 5% 以上の島×ターン
            "short_5": 0,  # 統計 power.short_supply が 5% 以上の島×ターン
        }

    def install(self) -> None:
        me = self
        market, steps, note = (
            Production._power_market,
            Production._household_steps,
            Production._note_homes,
        )
        limit_of = Production._power_limit

        def power_limit(island, ctx, b, reference, power):
            limit = limit_of(island, ctx, b, reference, power)
            if b.layer:
                me.limits[id(b)] = limit
            return limit

        def household_steps(island, ctx, b, budget, band, power, keep=0):
            me.limits[id(b)] = limit_of(island, ctx, b, 0, power)  # 前の形の指値（注文の前に見る）
            return steps(island, ctx, b, budget, band, power, keep)

        def note_homes(notice, layer_got, buyers, owners, orders, got_of, result):
            if result.supply > result.volume:
                for i, b in enumerate(buyers):
                    if b.layer and b.need > 0:
                        cell = me.cells.setdefault(b.layer, [0, 0, False])
                        cell[0] += b.need
                        cell[1] += got_of[i]
                        cell[2] |= me.limits.get(id(b), result.price) < result.price
            return note(notice, layer_got, buyers, owners, orders, got_of, result)

        def power_market(this, island, runs, ctx, *args, **kwargs):
            me.limits.clear()
            me.cells = {}
            rates = market(this, island, runs, ctx, *args, **kwargs)
            me.close(island, ctx.turn)
            return rates

        Production._power_limit = staticmethod(power_limit)
        Production._household_steps = staticmethod(household_steps)
        Production._note_homes = staticmethod(note_homes)
        Production._power_market = power_market

    def close(self, island: Any, turn: int) -> None:
        out, tail = self.out, f"{group(island)}|{period(turn)}"
        for layer, (need, got, cliff) in self.cells.items():
            key = f"{layer}|{tail}"
            add(out["cells"], key, 1)
            out["need"] += need / 1000
            out["got"] += got / 1000
            dark = got < DARK * need
            if dark:
                add(out["dark"], key, 1)
                add(out["dark_islands"], str(island.id), 1)
            if cliff:
                add(out["cliff"], key, 1)
                if not dark:
                    add(out["saved"], key, 1)


class Record:
    """1 ターンごとの記録。"""

    BEFORE, NEXT = 12, 40  # after に 1 ターンずつ残す範囲
    TERM = 24  # 管財人の期限（late の数え始め）

    def __init__(self, start: int | None) -> None:
        self.start = start
        self.gdps: list[float] = []
        self.lost = 0  # このターンに返らなかった管財人の運転資金
        self.held = 0  # このターンの終わりに残る、入にする前からの管財人の運転資金の元金
        self.out: dict[str, Any] = {
            "turns": 0,
            "track": [],
            "starved": 0,
            "real_gdp": 0.0,
            "population": 0,
            "cpi_mean": 0.0,
            "flows": {},  # "統計|期間" → 和
            "log_kinds": {},
            "receiver": {},  # "数える物|grp|期間" → 施設×ターン
            "receiver_max": 0.0,  # 運転資金の銀行の残高 ÷ 返ってくる見込みの額 の、いちばん大きい値
            "lost": {},  # 期間 → 売れた時・取り壊した時に返らなかった管財人の運転資金
            "held_owed": [],  # 入にしたターンから 1 ターンずつの held
            "season": {},  # "気候帯|月" → [島×ターン, 届いた電気の割合の和, 幸福度の和, 町が育った数]
            "refinery": {},  # "数える物|期間" → 島×ターンか施設×ターン
            "refinery_marks": {},  # 島 → 1 ターン 1 字
            "price_end": {},
            "after": {"start": start, "win": []},
            "gone": [],
        }
        self.makers: dict[int, dict] = {}  # 島 → 施設の id → (様子, 種類, 作り方)

    def install(self) -> None:
        me, original = self, receivership.write_off

        def write_off(island, f):
            lost = original(island, f)
            me.lost += lost
            return lost

        receivership.write_off = write_off

    def turn(self, world: Any, game: Any, prices0: dict, power: Power) -> None:
        out, t, config = self.out, world.turn, game.config
        p = period(t)
        flows = dict.fromkeys(FLOWS, 0.0)
        gdp = cpi_sum = pop = imports = ships = jobless = 0.0
        n = traders = shipping = starved = receivers = 0
        ratios: dict[str, list[float]] = {}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s, key = island.stats, f"{group(island)}|{p}"
            for k in FLOWS:
                flows[k] += float(s.get(k, 0) or 0)
            grew = 0
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
                grew += entry.kind == "settlement_grew"
            if "power.household.general" in s:
                row = out["season"].setdefault(f"{climate_of(island)}|{month_of(t)}", [0, 0, 0, 0])
                row[0] += 1
                row[1] += float(s["power.household.general"])
                row[2] += float(s.get("happiness", 0) or 0)
                row[3] += grew
            if float(s.get("power.household_unaffordable", 0) or 0) >= 0.05:
                power.out["unaffordable_5"] += 1
            if float(s.get("power.short_supply", 0) or 0) >= 0.05:
                power.out["short_5"] += 1
            starved += int(s.get("population.starved", 0) or 0)
            jobless += float(s.get("unemployment", 0) or 0)
            n += 1
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                imports += float(s.get("trade.imports", 0) or 0) * 100.0 / cpi
                cpi_sum += cpi
            ships += float(s.get("ships", 0) or 0)
            pop += sum(tile.population for tile in island.tiles)
            traders += sum(1 for f in traders_of(island, config) if f.built)
            refineries = []
            for f in island.facilities:
                if f.built and is_shipping(config, f):
                    shipping += 1
                if f.built and f.kind == "refinery":
                    refineries.append(f)
                if isinstance(f.economy.get(SEIZED), dict) and in_receivership(f):
                    receivers += 1
                    self.receiver(island, config, f, t, key)
            if refineries:
                short = island.economy.ext.get("shortage", {}) or {}
                ref = out["refinery"]
                add(ref, f"island_turns|{p}", 1)
                add(ref, f"chemicals_short|{p}", int("chemicals" in short))
                add(ref, f"fuel_short|{p}", int("fuel" in short))
                add(ref, f"fac_turns|{p}", len(refineries))
                petro = sum(f.recipe == PETRO for f in refineries)
                add(ref, f"petro|{p}", petro)
                mark = ("chemicals" in short) + 2 * ("fuel" in short) + 4 * (petro > 0)
                marks = out["refinery_marks"]
                marks[str(island.id)] = marks.get(str(island.id), "").ljust(t - 1, ".") + str(mark)
            if self.start is not None and t >= self.start - self.TERM:
                self.makers_gone(island, game.defs, t)
            if group(island) == "other":
                for good in ("electricity", "chemicals", "fuel", "building_materials"):
                    now, was = island.economy.prices.get(good), prices0[island.id].get(good)
                    if now and was:
                        ratios.setdefault(good, []).append(now / was)
        for k, v in flows.items():
            if v:
                add(out["flows"], f"{k}|{p}", v)
        lost, self.lost = self.lost, 0
        if lost:
            add(out["lost"], p, lost)
        held, self.held = self.held, 0
        if "flipped" in out and t >= self.start:
            out["held_owed"].append(held)
        self.gdps.append(gdp)
        out["turns"] += 1
        out["starved"] += starved
        out["real_gdp"] = sum(self.gdps[-50:]) / len(self.gdps[-50:])
        out["population"] = int(pop)
        out["cpi_mean"] = cpi_sum / n if n else 0.0
        out["price_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items()}
        jobless = jobless / n if n else 0.0
        out["track"].append(
            [
                round(gdp),
                round(out["cpi_mean"], 3),
                int(pop),
                starved,
                round(imports),
                traders,
                shipping,
                round(ships, 1),
                round(jobless, 5),
            ]
        )
        if self.start is not None and self.start - self.BEFORE <= t < self.start + self.NEXT:
            row = {"t": t, "receivers": receivers, "unemployment": round(jobless, 5)}
            row.update({k: round(v) for k, v in flows.items() if v})
            if lost:
                row["lost"] = lost
            out["after"]["win"].append(row)

    def makers_gone(self, island: Any, defs: Any, t: int) -> None:
        """財を作る施設が、前のターンから消えたか、差し押さえ・清算で様子を変えたのを gone に書く。"""
        now = {}
        for f in island.facilities:
            if f.built:
                seized = isinstance(f.economy.get(SEIZED), dict)
                state = "o" if not seized else "r" if in_receivership(f) else "h"
                now[f.id] = (state, f.kind, f.recipe)
        for key, (state, kind, recipe) in self.makers.get(island.id, {}).items():
            after = now[key][0] if key in now else "x"
            if after == state or after == "o" or (state, after) == ("h", "r"):
                continue
            made = defs.facilities[kind].get("recipes", {}).get(recipe, {}).get("outputs", {})
            if made:
                mark = {"x": f"x{state}", "r": "b", "h": "c" if state == "r" else "b"}[after]
                self.out["gone"].append([t, island.id, mark, kind, "+".join(sorted(made))])
        self.makers[island.id] = now

    def receiver(self, island: Any, config: Any, f: Any, t: int, key: str) -> None:
        out, seized = self.out, f.economy[SEIZED]
        rows = out["receiver"]
        add(rows, f"run|{key}", 1)
        late = self.start is not None and t >= self.start + self.TERM
        before = int(seized.get(receivership.BEFORE, 0))
        if before > 0:
            self.held += before
            add(rows, f"held|{key}", 1)
            if late:
                add(rows, f"held_late|{key}", 1)
        loans = receivership.owed(island, f) - int(seized.get(receivership.ADVANCE, 0))
        if loans > 0:
            add(rows, f"owing|{key}", 1)
            value = max(1, receivership.cover(island, config, f, t))
            out["receiver_max"] = max(out["receiver_max"], round(loans / value, 3))
            for name, limit in (("over1", value), ("over2", 2 * value)):
                if loans > limit:
                    add(rows, f"{name}|{key}", 1)
                    if late:
                        add(rows, f"{name}_late|{key}", 1)
            if t - int(seized.get("since", t)) >= config.get("firms.receiver_limits.loan_turns"):
                add(rows, f"old|{key}", 1)


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip_arg, rest = take(rest, "--flip")
    any_base = "--any-base" in rest
    rest = [x for x in rest if x != "--any-base"]
    turns_arg, _ = take(rest, "--turns")
    start = int(flip_arg) if flip_arg else FLIP.get(int(turns_arg or 0))
    late = arm != "off"  # 途中から入にする腕
    if late and start is None:
        raise SystemExit("--turns 500 か 300 だけ（ほかのときは --flip が要る）")
    if not hasattr(receivership, "tax_ahead"):
        raise SystemExit("管財人の直しの差分（carry-over.diff）が当たっていない")
    power, record = Power(), Record(start)
    power.install()
    record.install()
    base: dict[str, Any] = {}
    prices0: dict[int, dict] = {}
    watchers: list = []
    if late:
        for cls in (gate.Recorder, measure.Measure):
            remember(cls, watchers)

    def build(path: Any, on: tuple[str, ...]) -> Game:
        config = load_config(path or default_config_path())
        for key, value in BASE:
            base[key] = config.get(key) if not any_base else None
            if not any_base and config.get(key) is not value:
                raise SystemExit(f"土台の {key} が {value!r} でない（{config.get(key)!r}）")
        for key in SWITCHES:
            holder, last = lookup(config.raw, key)
            if holder[last] is not False:
                raise SystemExit(f"{key} が初めから入（切の腕が切にならない）")
            holder[last] = key in on
        defs = load_defs(config)
        if (PETRO in defs.facilities["refinery"]["recipes"]) != (CRACK in on):
            raise SystemExit("製油所の作り方が腕のとおりでない")
        registry = build_registry(defs)
        engine = Engine(defs, config, registry)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=engine,
            calendar=world_calendar(config),
        )
        run = engine.run_turn

        def run_turn(world: Any) -> Any:
            for island in world.islands.values():
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
            report = run(world)
            record.turn(world, game, prices0, power)
            if late and world.turn + 1 == start:
                switch(world)
            return report

        engine.run_turn = run_turn
        return game

    later: dict[str, Any] = {}

    def load_game(path: Any = None) -> Running:
        running = Running(build(path, ()))
        if late:
            later.update(running=running, on=build(path, ARMS[arm]))
        return running

    def switch(world: Any) -> None:
        """次のターンから入。動いているゲームと、記録の係の持つ設定と定義を入の物に替える（財の種類は
        変わらないので、初めの値段と財の並びはそのまま）。"""
        game = later["on"]
        later["running"].game = game
        record.out["flipped"] = world.turn + 1
        for w in watchers:
            for part in (w, getattr(w, "watch", None)):
                if hasattr(part, "defs"):
                    part.defs, part.config = game.defs, game.config

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    out = {"arm": arm, "args": rest, "switches": list(ARMS[arm]), "base": base, **record.out}
    out["power"] = power.out
    with open(f"{name}.so4.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("real_gdp", "population")})
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".so4.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
