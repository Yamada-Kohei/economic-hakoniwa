"""w393-step: w393_push_probe.py に、腕 step（1 段まで必ず上げる形）を足した物。

- step: 印の付いた作り手は、次のターンの操業目標を 1 段（market.target_step、全力の 1 割）までは必ず
  上げる。印が無くても 1 段以上上がる作り手には何も足さない。操業目標の側だけで使う（合図は切と同じ）

もとの台本の説明:

w393-push: MK-60 `market.food_share_sold_out`（台帳 W-393）の売り切れの印が、食品工場の利益を
減らす元を分ける、記録だけの回し（ネオンの見直し #10057 の記録 A〜C）。w393_why_probe.py に、印の
使い道を分ける腕と記録を足した物。

印は 2 つの所で使われる: 操業目標の見直し（operating_target。売り切れの上乗せ）と、建て増しの合図
（record_missed）。腕:

- off（切）・on（今の形）・fish / food（印を 1 つの財だけに）: w393-why-1227 と同じ計算
- target: 印を操業目標だけに使う / missed: 印を建て増しの合図だけに使う
- stuck: 印が無ければ操業目標が上がらない作り手だけに、操業目標の側だけで使う（ネオンの勧める形）
- stuckm: 操業目標は stuck と同じで、建て増しの合図は on と同じ
- small: 売れ残りの合計が SMALL（1000 分の 1 単位）以内の月だけ印を付ける（取り分の切り捨ての
  端数だけ）

足した記録（grp・期間は前と同じ）:

- push: 施設の種類 × 財 × grp × 期間 × 残りの大きさ（残り ÷ 売りに出した量）ごとの、印の付いた
  施設×ターンと、印がある時・ない時の操業目標の差（どの腕でも、印が付けば両方を計算する。使うのは
  腕の決まりの側だけ）
- pull: 同じ物の、建て増しの合図（売り逃した割合）の差
- all: 印の有り無しによらない、施設×ターンと作る量の和（上乗せの大きさを割る分母）
- food: 島 × 12 ターンごとの、加工食品の印・上乗せ・売れ残り・値引き・見切り・値段・食品工場の
  損益・倒産（記録 A）

    python w393_push_probe.py --arm on --scenario plan --seed 13 --turns 500 --name push-on-plan-s13
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from collections import deque
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import banks, equipment, facility_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import failures, firms
from hakoniwa_core.modules import market as mk
from hakoniwa_core.units import round_money

ARMS = dict.fromkeys(
    ("off", "on", "fish", "food", "target", "missed", "stuck", "stuckm", "small", "step"), True
)
ARMS["off"] = False
SMALL = (
    10  # small の腕で、印を付ける売れ残りの合計の上限（1000 分の 1 単位。層ごとの切り捨ての端数）
)
LEFT_BINS = ((0.001, "a_0.1%"), (0.01, "b_1%"), (0.03, "c_3%"), (0.1, "d_10%"), (0.3, "e_30%"))
YEAR = 12
KINDS = ("food_factory", "farm", "fishing_port", "ranch")
FOODS = ("grain", "fish", "meat", "food")
GOODS = (*FOODS, "luxury_crop", "cotton", "fuel", "crude_oil", "chemicals")
ITEMS = (
    "sales",
    "purchases",
    "wages",
    "electricity",
    "freight",
    "interest",
    "inventory_change",
    "depreciation",
    "subsidy",
    "profit",
)
ROW = (
    "t",
    *ITEMS,
    "target",
    "rate",
    "workers",
    "offered",
    "sold",
    "tag",
    "cash",
    "debt",
    "status",
    "recipe",
    "price",  # 作る物の値段 ÷ 初めの値段 ÷ 物価
    "supply",  # 作る物の市場の売り・約定・買えなかった量
    "volume",
    "unmet",
    "makers",  # 同じ種類の施設の数（島）
    "young",  # そのうち、建って 24 ターンの内の物
)
PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
HIST = 24
BIN = 20
ISL_OTHER = (
    "makers",
    "rate",
    "offered",
    "sold",
    "in",
    "out",
    "closed",
    "food_lack",
    "food_left",
    "hh_food",
    "hh_fish",
    "hh_meat",
    "hh_grain",
    "p_food",
    "p_grain",
    "p_fish",
    "grain_lack",
    "fish_lack",
    "farms",
    "farm_rate",
    "farm_out",
)
ISL_PLANNED = (
    "waits",
    "farms_ports",
    "ff_supply",
    "ff_volume",
    "ff_unmet",
    "p_fuel",
    "made_fuel",
    "crude_supply",
    "crude_volume",
    "crude_unmet",
    "refineries",
    "refinery_rate",
    "refinery_wait",
)


FOOD_ROW = (
    "n",
    "makers",
    "months",  # 印の付いた工場が 1 つでもあった月
    "tagged",  # 印の付いた工場×月
    "extra",  # 印があるために増える分（作る量。1000 分の 1 単位）
    "used",  # そのうち、この腕で使った分
    "made",  # 食品工場の作った量の見込み（全力 × 稼働率）
    "supply",
    "volume",
    "left",
    "unmet",
    "clear_offered",  # 値引きの売り（MK-41）
    "clear_sold",
    "late_offered",  # 持ち越せずに指値なしで出した分
    "late_sold",
    "price",  # 物価で割った値段（初めを 1 とする）
    "sales",
    "purchases",
    "wages",
    "profit",
    "loss",
    "st_target",  # 「売れない」で絞っている工場×月
    "in",
    "out",
    "closed",
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def age_class(a: int) -> str:
    return "0-24" if a <= 24 else "25-60" if a <= 60 else "61-120" if a <= 120 else "121-"


def add(table: dict, key: str, values: dict[str, float]) -> None:
    row = table.setdefault(key, {})
    for k, v in values.items():
        if v:
            row[k] = row.get(k, 0) + v


def only_goods(allowed: set[str]) -> None:
    """売り切れの印（MK-60）を allowed の財だけに残す。"""
    update = mk.Market._update_prices

    def update_prices(market, island, ctx, books, results):
        done = update(market, island, ctx, books, results)
        for f in island.facilities:
            tag = f.economy.get(mk.SOLD_OUT)
            if tag:
                keep = [g for g in tag if g in allowed]
                if keep:
                    f.economy[mk.SOLD_OUT] = keep
                else:
                    del f.economy[mk.SOLD_OUT]
        left = island.scratch.get(mk.SOLD_OUT_LEFT)
        if left:
            island.scratch[mk.SOLD_OUT_LEFT] = {g: v for g, v in left.items() if g in allowed}
        return done

    mk.Market._update_prices = update_prices


def only_small() -> None:
    """売れ残りの合計が SMALL より大きい財の印を外す（small の腕）。"""
    update = mk.Market._update_prices

    def update_prices(market, island, ctx, books, results):
        done = update(market, island, ctx, books, results)
        left = island.scratch.get(mk.SOLD_OUT_LEFT, {})
        big = {g for g, v in left.items() if v > SMALL}
        if big:
            for f in island.facilities:
                tag = f.economy.get(mk.SOLD_OUT)
                if tag:
                    keep = [g for g in tag if g not in big]
                    if keep:
                        f.economy[mk.SOLD_OUT] = keep
                    else:
                        del f.economy[mk.SOLD_OUT]
            island.scratch[mk.SOLD_OUT_LEFT] = {g: v for g, v in left.items() if g not in big}
        return done

    mk.Market._update_prices = update_prices


class Push:
    """印がある時・ない時の、操業目標と建て増しの合図を両方計算して、腕の決まりの側を使う。"""

    def __init__(self, arm: str, out: dict[str, Any]) -> None:
        self.arm, self.out = arm, out
        self.turn = 0
        self.year: dict[int, dict[str, float]] = {}  # 島 → このターンの加工食品の印と上乗せ

    def left_bin(self, island, good: str) -> str:
        m = next((m for m in island.markets if m.good == good), None)
        left = island.scratch.get(mk.SOLD_OUT_LEFT, {}).get(good, 0)
        share = left / m.supply if m and m.supply else 0.0
        return next((name for top, name in LEFT_BINS if share < top), "f_30%-")

    def note(self, table: str, island, f, good: str, values: dict[str, float]) -> None:
        grp = "planned" if island.regime.get("economy") == "planned" else "other"
        key = f"{f.kind}|{good}|{grp}|{period(self.turn)}|{self.left_bin(island, good)}"
        add(self.out[table], key, values)

    def install(self) -> None:
        target, missed = mk.operating_target, mk.record_missed

        def operating_target(island, f, ctx):
            eco = f.economy
            tags = eco.get(mk.SOLD_OUT)
            if not tags:
                return target(island, f, ctx)
            now = eco.get("target", fac.FULL)
            before = dict(eco.get("expected", {}))
            eco[mk.SOLD_OUT] = []  # 並びを変えないように、消さずに空にする
            plain = target(island, f, ctx)
            seen = dict(eco["expected"])
            eco["expected"].clear()
            eco["expected"].update(before)
            eco[mk.SOLD_OUT] = tags
            marked = target(island, f, ctx)
            use = marked
            if self.arm == "missed" or (self.arm in ("stuck", "stuckm") and plain > now):
                use = plain
                eco["expected"].clear()
                eco["expected"].update(seen)
            if self.arm == "step":  # 印が無くても 1 段以上上がるなら足さない。足すのは 1 段まで
                one = round_money(ctx.config.get("market")["target_step"] * fac.FULL + 0.5)
                use = max(plain, min(marked, now + one))
                if use == plain:
                    eco["expected"].clear()
                    eco["expected"].update(seen)
            full = fac.outputs_of(ctx.defs, f)
            for good in tags:
                extra = fac.scale(full.get(good, 0), max(0, marked - plain))
                used = fac.scale(full.get(good, 0), max(0, use - plain))
                self.note(
                    "push",
                    island,
                    f,
                    good,
                    {
                        "n": 1,
                        "rising": 1 if plain > now else 0,
                        "top": 1 if plain >= fac.FULL or f.operating_rate >= fac.FULL else 0,
                        "differs": 1 if marked > plain else 0,
                        "steps": marked - plain,
                        "extra": extra,
                        "used": used,
                        "stuck_extra": extra if plain <= now else 0,
                    },
                )
                if good == "food":
                    row = self.year.setdefault(island.id, {})
                    row["tagged"] = row.get("tagged", 0) + 1
                    row["extra"] = row.get("extra", 0) + extra
                    row["used"] = row.get("used", 0) + used
            return use

        def record_missed(island, f, ctx):
            eco = f.economy
            tags = eco.get(mk.SOLD_OUT)
            left = island.scratch.get(mk.SOLD_OUT_LEFT, {})
            if not tags:
                if self.arm in (
                    "target",
                    "stuck",
                    "step",
                ):  # 合図に印を使わない腕は、割る方にも足さない
                    island.scratch[mk.SOLD_OUT_LEFT] = {}
                missed(island, f, ctx)
                island.scratch[mk.SOLD_OUT_LEFT] = left
                return
            before = list(eco[mk.MISSED]) if mk.MISSED in eco else None
            eco[mk.SOLD_OUT] = []
            island.scratch[mk.SOLD_OUT_LEFT] = {}
            missed(island, f, ctx)
            plain = list(eco[mk.MISSED]) if mk.MISSED in eco else None
            if before is None:
                eco.pop(mk.MISSED, None)
            else:
                eco[mk.MISSED] = before
            eco[mk.SOLD_OUT] = tags
            island.scratch[mk.SOLD_OUT_LEFT] = left
            missed(island, f, ctx)
            marked = eco.get(mk.MISSED)
            if plain and marked:
                for good in tags:
                    a, b = plain[-1], marked[-1]
                    self.note(
                        "pull", island, f, good, {"n": 1, "was": a > 0, "now": b > 0, "rise": b - a}
                    )
            if self.arm in ("target", "stuck", "step") and plain is not None:
                eco[mk.MISSED] = plain
            return

        mk.operating_target = operating_target
        mk.record_missed = record_missed


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    if arm in FOODS:
        only_goods({arm})
    if arm == "small":
        only_small()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "row": ROW,
        "isl_other": ISL_OTHER,
        "isl_planned": ISL_PLANNED,
        "fac": {},
        "age": {},
        "mkt": {},
        "buy": {},
        "sell": {},
        "isl": {},
        "bank": [],
        "entry": [],
        "gone": [],
        "closing": [],
        "push": {},
        "pull": {},
        "all": {},
        "food_row": FOOD_ROW,
        "food": {},
    }
    push = Push(arm, out)
    push.install()
    built: dict[tuple[int, int], int] = {}  # (島, 施設) → はじめて建った物として見たターン
    kinds: dict[tuple[int, int], str] = {}
    hist: dict[tuple[int, int], deque] = {}
    prices0: dict[int, dict] = {}
    price_level: dict[int, float] = {}
    crowd: dict[tuple[int, str], list[int]] = {}  # (島, 種類) → [数, 建って 24 ターンの内の数]
    clock = {"t": 0}

    def makes(defs, f) -> list[str]:
        return [g for g, q in fac.recipe_of(defs, f)["outputs"].items() if q]

    def snap(island, f, book, defs) -> list[Any]:
        cpi = float(island.stats.get("cpi", 0) or 0) or price_level.get(island.id, 100.0)
        items = book.items if book else {}
        offered = sold = 0
        for o, s, _ in f.economy.get("sales", {}).values():
            offered, sold = offered + o, sold + s
        good = next(iter(makes(defs, f)), "")
        market = next((m for m in island.markets if m.good == good), None)
        start = prices0.get(island.id, {}).get(good)
        price = island.economy.prices.get(good, 0) / start * 100.0 / cpi if start else 0.0
        entity = facility_entity(f.id)
        makers, young = crowd.get((island.id, f.kind), [0, 0])
        return [
            clock["t"],
            *(round(items.get(k, 0) * 100.0 / cpi) for k in ITEMS),
            f.economy.get("target", fac.FULL),
            f.operating_rate,
            f.workers,
            offered,
            sold,
            1 if f.economy.get(mk.SOLD_OUT) else 0,
            round(ledger.money(island, entity) * 100.0 / cpi),
            round(banks.debt_of(island, entity) * 100.0 / cpi),
            f.status,
            f.recipe,
            round(price, 4),
            market.supply if market else 0,
            market.volume if market else 0,
            mk.unmet_demand(island, CONFIG[0], market) if market else 0,
            makers,
            young,
        ]

    CONFIG: list[Any] = [None]
    original = failures.bankrupt

    def bankrupt(island, ctx, f, run=None):
        if f.kind in KINDS:
            key = (island.id, f.id)
            book = next((b for b in island.books if b.facility == f.id), None)
            running = "closing" not in f.economy if run is None else run
            rows = [r for r in hist.get(key, ()) if r[0] != clock["t"]]
            out["bank"].append(
                {
                    "t": clock["t"],
                    "i": island.id,
                    "id": f.id,
                    "kind": f.kind,
                    "recipe": f.recipe,
                    "makes": makes(ctx.defs, f),
                    "run": running,
                    "built": built.get(key, 0),
                    "owner": f.owner,
                    "condition": equipment.condition(f),
                    "rows": [*rows, snap(island, f, book, ctx.defs)],
                }
            )
        return original(island, ctx, f, run)

    failures.bankrupt = bankrupt
    firms.bankrupt = bankrupt
    load = simulate.load_game

    def load_game(path=None):
        game = load(path)
        section = game.config.raw["market"]
        if not isinstance(section.get("food_share_sold_out"), bool):
            raise KeyError("market.food_share_sold_out")
        section["food_share_sold_out"] = ARMS[arm]
        if not mk.food_unmet_signal_on(game.config):
            raise RuntimeError("market.food_unmet_signal が切では、MK-60 は効かない")
        defs, config = game.defs, game.config
        CONFIG[0] = config
        run = game.engine.run_turn

        def run_turn(world):
            clock["t"] = world.turn + 1
            push.turn = world.turn + 1
            push.year.clear()
            for island in world.islands.values():
                if island.has_economy:
                    level = float(island.stats.get("cpi", 0) or 0)
                    price_level[island.id] = level or 100.0
                    if island.id not in prices0:
                        prices0[island.id] = initial_prices(defs, config, island.resources)
            report = run(world)
            t = clock["t"] = world.turn
            out["turns"] += 1
            p, slot = period(t), (t - 1) // BIN
            for island in world.islands.values():
                if island.has_economy:
                    look(island, defs, config, t, p, slot)
            return report

        game.engine.run_turn = run_turn
        return game

    def look(island, defs, config, t: int, p: str, slot: int) -> None:
        i = island.id
        planned = island.regime.get("economy") == "planned"
        grp = "planned" if planned else "other"
        cpi = float(island.stats.get("cpi", 0) or 0) or price_level.get(i, 100.0)
        start = prices0.setdefault(i, initial_prices(defs, config, island.resources))
        records = {m.good: m for m in island.markets}
        real: dict[str, float] = {}
        lack: dict[str, float] = {}
        for g in GOODS:
            price, first = island.economy.prices.get(g), start.get(g)
            real[g] = price / first * 100.0 / cpi if price and first else 0.0
            m = records.get(g)
            if m is None:
                continue
            unmet = mk.unmet_demand(island, config, m)
            want, left = unmet + m.volume, max(0, m.supply - m.volume)
            lack[g] = max(0, unmet - left) / want if want else 0.0
            add(
                out["mkt"],
                f"{g}|{grp}|{p}",
                {
                    "n": 1,
                    "real": real[g],
                    "supply": m.supply,
                    "volume": m.volume,
                    "unmet": unmet,
                    "lack": lack[g],
                    "left": left,
                    "short": 1 if unmet - left > 0.02 * m.supply else 0,
                },
            )
            for side, rows in (("buy", m.buyers), ("sell", m.sellers)):
                for who, row in rows.items():
                    add(out[side], f"{g}|{grp}|{p}|{who}", {"want": row[0], "got": row[1]})
        books = {b.facility: b for b in island.books}
        mine = [f for f in island.facilities if f.kind in KINDS and f.built]
        for kind in KINDS:
            same = [f for f in mine if f.kind == kind]
            young = sum(1 for f in same if t - built.setdefault((i, f.id), t) < HIST)
            crowd[(i, kind)] = [len(same), young]
        alive = set()
        sums = dict.fromkeys(("makers", "rate", "offered", "sold", "farms", "farm_rate"), 0)
        waits = 0
        for f in mine:
            key = (i, f.id)
            alive.add(key)
            row = snap(island, f, books.get(f.id), defs)
            if key not in hist:
                hist[key] = deque(maxlen=HIST)
                kinds[key] = f.kind
                if t > 1:
                    out["entry"].append([t, i, f.id, f.kind, f.recipe, f.owner])
            hist[key].append(row)
            v = dict(zip(ROW, row, strict=True))
            seized = "foreclosed" in f.economy
            who = "seized" if seized else f.owner if f.owner in ("private", "state") else "other"
            values = {k: v[k] for k in ROW if k not in ("t", "status", "recipe")}
            for k in ("price", "supply", "volume", "unmet"):
                values.pop(k)
            state = f.status.split(":")[0] or "full"
            values.update(
                n=1,
                loss=1 if v["profit"] < 0 else 0,
                closing=1 if "closing" in f.economy else 0,
                **{f"st_{state}": 1},
            )
            if state in ("input", "input_price"):
                values[f"st_{f.status}"] = 1
            made = "+".join(makes(defs, f)) or "-"
            add(out["fac"], f"{f.kind}|{made}|{f.recipe}|{who}|{grp}|{p}", values)
            slim = {
                k: values[k] for k in ("n", "sales", "profit", "rate", "offered", "sold", "loss")
            }
            add(out["age"], f"{f.kind}|{made}|{age_class(t - built[key])}|{who}|{grp}|{p}", slim)
            if f.economy.get("closing") == t:
                idle, loss = f.economy.get("idle_turns", 0), f.economy.get("loss_streak", 0)
                out["closing"].append(
                    [t, i, f.id, f.kind, made, t - built[key], idle, loss, v["debt"], v["cash"]]
                )
            if f.kind == "food_factory":
                sums["makers"] += 1
                sums["rate"] += f.operating_rate
                sums["offered"] += v["offered"]
                sums["sold"] += v["sold"]
            elif f.kind == "farm":
                sums["farms"] += 1
                sums["farm_rate"] += f.operating_rate
            if f.kind in ("farm", "fishing_port") and f.status.endswith(":fuel"):
                waits += 1
        for key in [k for k in hist if k[0] == i and k not in alive]:
            last = hist.pop(key)[-1]
            out["gone"].append(
                [t, i, key[1], kinds.pop(key), built.pop(key), last[ROW.index("status")]]
            )
        for f in mine:
            full = fac.outputs_of(defs, f)
            for good in makes(defs, f):
                if good in FOODS:
                    amount = fac.scale(full.get(good, 0), f.operating_rate)
                    add(out["all"], f"{f.kind}|{good}|{grp}|{p}", {"n": 1, "made": amount})
        log: dict[tuple[str, str], int] = {}
        for e in island.log:
            k = (e.kind, (e.args or {}).get("facility", ""))
            log[k] = log.get(k, 0) + 1

        def bought(good: str) -> int:
            m = records.get(good)
            return m.buyers.get("household", [0, 0])[1] if m else 0

        market = records.get("food")
        if not planned and market:
            mark = push.year.get(i, {})
            row = dict.fromkeys(FOOD_ROW, 0)
            row.update(n=1, months=1 if mark else 0, **mark)
            row.update(
                supply=market.supply,
                volume=market.volume,
                left=max(0, market.supply - market.volume),
                unmet=mk.unmet_demand(island, config, market),
                price=real["food"],
            )
            for f in mine:
                if f.kind != "food_factory" or f.owner != "private":
                    continue
                full = fac.outputs_of(defs, f).get("food", 0)
                book = books.get(f.id)
                items = book.items if book else {}
                sale = f.economy.get(mk.CLEARANCE, {}).get("food", {})
                late = f.economy.get("late_sales", {}).get("food", [0, 0])
                row["makers"] += 1
                row["made"] += fac.scale(full, f.operating_rate)
                row["clear_offered"] += sale.get("offered", 0)
                row["clear_sold"] += sale.get("sold", 0)
                row["late_offered"] += late[0]
                row["late_sold"] += late[1]
                for k in ("sales", "purchases", "wages", "profit"):
                    row[k] += round(items.get(k, 0) * 100.0 / cpi)
                row["loss"] += 1 if items.get("profit", 0) < 0 else 0
                row["st_target"] += 1 if f.status == "target" else 0
            row["in"] = log.get(("private_entry", "food_factory"), 0)
            row["out"] = log.get(("facility_bankrupt", "food_factory"), 0)
            row["closed"] = log.get(("facility_closed", "food_factory"), 0)
            box = out["food"].setdefault(f"{i}|{(t - 1) // YEAR}", [0] * len(FOOD_ROW))
            for k, name_ in enumerate(FOOD_ROW):
                box[k] = round(box[k] + row[name_], 4)
        cell = out["isl"].setdefault(f"{i}|{slot}|{grp}", [0])
        cell[0] += 1
        if planned:
            fuel, crude = records.get("fuel"), records.get("crude_oil")
            plants = [f for f in island.facilities if f.built and f.kind == "refinery"]
            values = [
                waits,
                crowd[(i, "farm")][0] + crowd[(i, "fishing_port")][0],
                fuel.supply if fuel else 0,
                fuel.volume if fuel else 0,
                mk.unmet_demand(island, config, fuel) if fuel else 0,
                real["fuel"],
                float(island.stats.get("production.fuel", 0) or 0),
                crude.supply if crude else 0,
                crude.volume if crude else 0,
                mk.unmet_demand(island, config, crude) if crude else 0,
                len(plants),
                sum(f.operating_rate for f in plants),
                sum(1 for f in plants if f.status.startswith("input")),
            ]
        else:
            food = records.get("food")
            values = [
                sums["makers"],
                sums["rate"],
                sums["offered"],
                sums["sold"],
                log.get(("private_entry", "food_factory"), 0),
                log.get(("facility_bankrupt", "food_factory"), 0),
                log.get(("facility_closed", "food_factory"), 0),
                lack.get("food", 0.0),
                max(0, food.supply - food.volume) if food else 0,
                bought("food"),
                bought("fish"),
                bought("meat"),
                bought("grain"),
                real["food"],
                real["grain"],
                real["fish"],
                lack.get("grain", 0.0),
                lack.get("fish", 0.0),
                sums["farms"],
                sums["farm_rate"],
                log.get(("facility_bankrupt", "farm"), 0),
            ]
        if len(cell) == 1:
            cell.extend([0] * len(values))
        for k, v in enumerate(values, start=1):
            cell[k] = round(cell[k] + v, 4)

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    with gzip.open(f"{name}.why.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    wanted = [f"{name}.json", f"{name}.why.json.gz"]
    print("simulate の戻り値", code, arm, "倒産の記録", len(out["bank"]), "ターン", out["turns"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
