"""圏の市場の荷を最低 1 単位にそろえる形（MK-53 `trade.min_shipment`、台帳 W-337）を入にする前の測り。計算は
変えない（読むだけ）。

腕: --arm off（0 = 切。main の既定）、on（初めから 1）、mid（切で回した世界を、途中のターンから 1 にする。--turns 500 なら
301、300 なら 151 ターン目から。もう動いている公開の世界で入にするのと同じ形）、hc（荷は切のまま、同じターンから家計の電気の
段の注文 `power.household_curve` だけを入にする。家計の電気をもう 1 回だけ測ると決まった時だけ使う）、mb（同じターンから、荷と
家計の電気の 2 つとも入にする。2 つを一緒に入にしてよいかを見る）。

数える物（どちらの腕も同じ）:
- world: 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数
  （島の平均）、飢えで亡くなった人。崩れ・物の消費は simulate の出力（<名前>.json）を読む
- track: ターンごとの [実質 GDP, 物価指数, 人口, 飢え, 輸入の額 ÷ 物価指数, 商社の数, 海運業の数, 船の数,
  失業率の島の平均]
- arrive: 圏の市場で買って船出した荷（二国間の契約は入れない）。財ごとの量（計算の量）・口の数・見せる単位で
  1 単位に満たない口の数。期間（t1_36・t37_・late。late は mid の腕が入になるターンから後。どの腕も同じ所で切る）ごと
- waiting: 圏の市場で、買いがあって売りが 0 で、1 単位たまるのを待つ売り手がいた 圏×財×ターン（この時だけ、
  直した形の「待つ売り手も売り手に数える」が値段を動かす）。raised = 値段が前のターンより上がった数。goods = 財ごとの
  数。続けて起きた物は 1 つにまとめ、[続いたターン数, 圏, 財, 始まり, 続く前の値段に比べたいちばん高い値段の倍率] で、
  runs = 長さの上位 20、rises = 倍率の上位 20、climbed = 倍率が 10 倍を超えた物の全部。
  stairs = 間に 1 口の約定をはさんで途切れても続けて数えた物（待つ売り手だけのターンの値上がりを、圏×財ごとに全部
  掛け合わせた倍率の上位 20）。[待つ売り手だけのターンの数, 圏, 財, 初めのターン, 倍率]
- price_jump: 圏の値段が 13 ターン目の 100 倍を超えたことのある 圏×財。[圏, 財, 13 ターン目の値段（後から値段の付いた
  財は初めの値段）, いちばん高い値段, そのターン, 待つ売り手だけがいたターン数]
- carry: 1 単位に満たない輸入の注文をためている 商社×財×ターン。full = 1 単位たまったのに、まだ買えていない数。
  goods = 財ごとの [ためている数, うち買えていない数, 1 つの商社で買えないまま続いた最長のターン数]
- power: 家計の電気（島×層×ターン。[入にするターンより前, 後]）。cells = 発電が売れ残った数、priced_out = そのうち、電気の値段が
  前の形の指値を超えていて、要る量の 5% も届かなかった数（switches-on4-1227・switches-mid-1227 の目当てと同じ数え方）
- short: ターンごとの [買い手のいた 島×財, うち売りが 0 だった数（品切れ）, 買いたい量のうち買えなかった割合の和, 純輸入の財の同じ
  3 つ]。小売りは入れない。初めの 3 つは島で作ったことのある財だけ（switches-short-1227 の「品切れの月」と同じ数え方）。純輸入の財 =
  島で作ったことが無く、島の市場で売り買いされたことのある財
- short_goods: 上の 2 つの分け（made・import）ごとに、財 → [買い手のいた 島×ターン, うち品切れ, 買えなかった割合の和, 入にする
  ターンから後の同じ 3 つ]
- log_kinds: ログの種類ごとの数

    python min_shipment_probe.py --arm off|on|mid|hc|mb --scenario plan --seed 1 --turns 500 --name ms-off-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import gate, lots, simulate
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.production import Production
from hakoniwa_core.trade import blocs, is_shipping, traders
from hakoniwa_core.units import QUANTITY_SCALE

SWITCH = "min_shipment"
CURVE = "household_curve"
ARMS = ("off", "on", "mid", "hc", "mb")
FLIP = {500: 301, 300: 151}  # mid・hc・mb の腕が入になるターン（--turns → このターンの計算から入）
# どちらの腕でも同じ土台（名前, main の既定の値。違えば止める。--any-base なら見ない: 手元の試し）。
# 置く時に、その時の main の既定に合わせて make.py が書き足す
BASE: tuple[tuple[str, Any], ...] = (
    ("trade.fresh_bloc_choice", True),
    ("trade.second_bloc_import", True),
    ("trade.bloc_no_seller_hold", True),
    ("trade.reexport_unsold_imports", True),
    ("fx.import_due_bid", True),
    ("freight.weight.enabled", True),
    ("recycling.enabled", True),
    ("trade.plan_sees_spare", True),
    ("trade.returned_cargo_keeps", True),
    ("trade.unmet_without_stockpile", True),
    ("infrastructure.estimate_after_work", True),
    ("firms.receiver_limits.enabled", False),
    ("firms.receiver_limits.budget", False),
    ("firms.refinery_cracking", True),
)
JUMP, JUMP_FROM, CLIMB, TOP = 100, 13, 10, 20


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Power:
    """値段が高くて電気が届かなかった家計の層を、統計（UI-89 の _note_homes）と同じ所で数える。"""

    DARK = 0.05  # 要る量のこの割合も届かなければ「ほとんど届かない」

    def __init__(self, start: int) -> None:
        self.start = start
        self.limits: dict[int, int] = {}  # 買い手の id → 前の形（1 本の注文）の指値
        self.cells: dict[str, list] = {}  # 層 → [要る量, 届いた量, 値段が前の形の指値を超えたか]
        self.out: dict[str, list[int]] = {"cells": [0, 0], "priced_out": [0, 0]}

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
            side = int(ctx.turn >= me.start)
            for need, got, over in me.cells.values():
                me.out["cells"][side] += 1
                me.out["priced_out"][side] += int(over and got < me.DARK * need)
            return rates

        Production._power_limit = staticmethod(power_limit)
        Production._household_steps = staticmethod(household_steps)
        Production._note_homes = staticmethod(note_homes)
        Production._power_market = power_market


class Record:
    def __init__(self, start: int) -> None:
        self.turn = 0
        self.start = start
        self.gdps: list[float] = []
        self.first: dict[tuple[int, str], int] = {}  # (圏, 財) → 13 ターン目より後の初めの値段
        self.peak: dict[tuple[int, str], tuple[int, int]] = {}  # (圏, 財) → (最高の値段, ターン)
        self.waited: dict[tuple[int, str], int] = {}  # (圏, 財) → 待つ売り手だけがいたターン数
        # 続いている待ち: [始まり, 続く前の値段, その間の最高の値段]
        self.open: dict[tuple[int, str], list] = {}
        self.runs: list[tuple] = []
        # 待つ売り手だけのターンの値上がりを掛け合わせた物: [初めのターン, 倍率]
        self.stairs: dict[tuple[int, str], list] = {}
        self.stuck: dict[tuple[int, str], int] = {}  # (商社, 財) → 1 単位を買えないまま続くターン数
        # ターン → [買い手のいた 島×財, うち品切れ, 買えなかった割合の和, 純輸入の財の同じ 3 つ]
        self.short: dict[int, list[float]] = {}
        self.out: dict[str, Any] = {
            "start": start,
            "turns": 0,
            "track": [],
            "starved": 0,
            "real_gdp": 0.0,
            "population": 0,
            "cpi_mean": 0.0,
            "arrive": {},  # 期間 → {"qty": {財: 量}, "n": 口, "tiny": 口}
            "waiting": {"n": 0, "raised": 0, "goods": {}},
            "carry": {"n": 0, "full": 0, "goods": {}},
            "short_goods": {"made": {}, "import": {}},
            "log_kinds": {},
        }

    def install(self) -> None:
        me, cls = self, trade_stage._Round
        ship, record = cls._ship, cls._record_bloc

        def sail(rnd, seller, buyer, good, batches, *args, **kwargs):
            if "bloc" in args:
                qty = sum(q for _, q in batches)
                when = "late" if me.turn >= me.start else "t1_36" if me.turn <= 36 else "t37_"
                part = me.out["arrive"].setdefault(when, {"qty": {}, "n": 0, "tiny": 0})
                add(part["qty"], good, qty)
                part["n"] += 1
                scale = rnd.defs.goods[good].get("display_scale", 1)
                part["tiny"] += int(qty * scale < QUANTITY_SCALE)
            return ship(rnd, seller, buyer, good, batches, *args, **kwargs)

        def record_bloc(rnd, bloc, good, price, result, volume):
            key = (bloc["id"], good)
            before = bloc["prices"].get(good)
            waits = getattr(rnd, "waiting", {}).get(key, 0)
            if waits and result.demand > 0 and result.supply <= 0:
                part = me.out["waiting"]
                part["n"] += 1
                part["raised"] += int(bool(before) and price > before)
                add(part["goods"], good, 1)
                add(me.waited, key, 1)
                row = me.open.setdefault(key, [me.turn, before or price, price])
                row[2] = max(row[2], price)
                stair = me.stairs.setdefault(key, [me.turn, 1.0])
                stair[1] *= price / max(1, before or price)
            else:
                me.close(key)
            if me.turn >= JUMP_FROM:
                me.first.setdefault(key, max(1, price))
                me.peak[key] = max(me.peak.get(key, (0, 0)), (price, me.turn))
            return record(rnd, bloc, good, price, result, volume)

        cls._ship, cls._record_bloc = sail, record_bloc
        watch = gate.Recorder._watch

        def watched(gatekeeper, island, turn, rec, w):
            watch(gatekeeper, island, turn, rec, w)
            row = me.short.setdefault(turn, [0, 0, 0.0, 0, 0, 0.0])
            for m in island.markets:
                known = m.good in w.made or m.good in w.traded
                if m.good == gatekeeper.retail or m.demand <= 0 or not known:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                side, at = ("made", 0) if m.good in w.made else ("import", 3)
                cell = me.out["short_goods"][side].setdefault(m.good, [0, 0, 0.0, 0, 0, 0.0])
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    row[at + k] += n
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= me.start)

        gate.Recorder._watch = watched

    def close(self, key: tuple[int, str]) -> None:
        row = self.open.pop(key, None)
        if row is not None:
            start, was, top = row
            times = round(top / max(1, was), 3)
            self.runs.append((self.turn - start, key[0], key[1], start, times))

    def after(self, world: Any, game: Any) -> None:
        out, config = self.out, game.config
        gdp = cpi_sum = imports = ships = jobless = 0.0
        n = pop = starved = found = shipping = 0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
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
            shipping += sum(1 for f in island.facilities if f.built and is_shipping(config, f))
            for f in traders.traders_of(island, config):
                found += int(f.built)
                for good, item in traders.goods_of(f).items():
                    self.carried(config, game.defs.goods, f, good, item)
        self.gdps.append(gdp)
        out["turns"] += 1
        out["starved"] += starved
        out["real_gdp"] = sum(self.gdps[-50:]) / len(self.gdps[-50:])
        out["population"] = int(pop)
        out["cpi_mean"] = cpi_sum / n if n else 0.0
        jobless = jobless / n if n else 0.0
        out["track"].append(
            [
                round(gdp),
                round(out["cpi_mean"], 3),
                int(pop),
                starved,
                round(imports),
                found,
                shipping,
                round(ships, 1),
                round(jobless, 5),
            ]
        )

    def carried(self, config: Any, goods: Any, f: Any, good: str, item: dict) -> None:
        """商社 f が財 good の輸入の注文をためていれば数える。"""
        held, key, carry = item.get(traders.CARRY, 0), (f.id, good), self.out["carry"]
        full = held >= lots.shipment(config, goods, good)
        if not held or not full:
            self.stuck.pop(key, None)
        if held:
            row = carry["goods"].setdefault(good, [0, 0, 0])
            carry["n"] += 1
            row[0] += 1
            if full:
                add(self.stuck, key, 1)
                carry["full"] += 1
                row[1] += 1
                row[2] = max(row[2], self.stuck[key])

    def finish(self, world: Any) -> None:
        self.turn += 1
        for key in list(self.open):
            self.close(key)
        part = self.out["waiting"]
        part["runs"] = sorted(self.runs, reverse=True)[:TOP]
        part["rises"] = sorted(self.runs, key=lambda r: -r[4])[:TOP]
        part["climbed"] = [r for r in self.runs if r[4] > CLIMB]
        stairs = [(self.waited[k], *k, first, round(x, 3)) for k, (first, x) in self.stairs.items()]
        part["stairs"] = sorted(stairs, key=lambda r: -r[4])[:TOP]
        self.out["price_jump"] = [
            [*key, self.first[key], price, turn, self.waited.get(key, 0)]
            for key, (price, turn) in sorted(self.peak.items())
            if price > JUMP * self.first[key]
        ]
        turns = range(1, self.out["turns"] + 1)
        self.out["short"] = [
            [round(x, 3) for x in self.short.get(t, [0, 0, 0.0, 0, 0, 0.0])] for t in turns
        ]
        for goods in self.out["short_goods"].values():
            for good, cell in goods.items():
                goods[good] = [round(x, 3) for x in cell]
        self.out["prices_end"] = {
            str(b["id"]): dict(sorted(b["prices"].items())) for b in blocs.blocs(world)
        }


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")
    any_base = "--any-base" in rest
    rest = [x for x in rest if x != "--any-base"]
    turns, _ = take(rest, "--turns")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit("--turns 500 か 300 だけ（ほかのときは --flip が要る）")
    if not hasattr(lots, "parcel"):
        raise SystemExit("端の扱いの作り直しが入っていない版（lots.parcel が無い）")
    record, power = Record(start), Power(start)
    record.install()
    power.install()
    original = simulate.load_game
    last: list = []

    def load_game(path: Any = None) -> Any:
        game = original(path)
        for key, value in () if any_base else BASE:
            if game.config.get(key) != value:
                raise SystemExit(f"土台の {key} が {value!r} でない（{game.config.get(key)!r}）")
        if game.config.raw["trade"][SWITCH] != 0:
            raise SystemExit("trade.min_shipment が初めから入（切の腕が切にならない）")
        if arm in ("hc", "mb") and game.config.raw["power"][CURVE] is not False:
            raise SystemExit("power.household_curve が初めから入（hc と mb の腕が比べにならない）")
        game.config.raw["trade"][SWITCH] = int(arm == "on")
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            record.turn = world.turn + 1
            if arm in ("mid", "hc", "mb") and record.turn == start:
                if arm != "hc":
                    game.config.raw["trade"][SWITCH] = 1
                if arm != "mid":
                    game.config.raw["power"][CURVE] = True
                record.out["flipped"] = record.turn
            report = run(world)
            record.after(world, game)
            last[:] = [world]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    if last:
        record.finish(last[0])
    out = {"arm": arm, "args": rest, "base": [list(x) for x in BASE], **record.out}
    out["power"] = power.out
    with open(f"{name}.ms.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("real_gdp", "population")})
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".ms.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
