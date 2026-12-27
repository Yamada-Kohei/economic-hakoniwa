"""PR #961 で入にする 2 組を、W-363 と一緒にした時の短い回し（2026-12-27）。

2 組 = 管財人の歯止めと資金計画（firms.receiver_limits）、製油所の化学品寄りの作り方
（firms.refinery_cracking）。W-363（trade.plan_sees_spare）= 標準の計画が、圏に余っている原油を見て
製油所を建てる。12-27 に main へ入ったので、前の測り（switches-on4-1227・switches-mid-1227）では
一緒に回していない。

24 島 × 300 ターン。海外の商人は 24 ターンから減って 48 ターンで去る形に縮める（five-short-1227 と
同じ。W-363 が効くのは、原油を商人から買えない時なので）。300 ターンにするのは、化学品寄りの
作り方が、前の測りでは 120 ターン目まで 1 度も選ばれず、193 ターン目から製油所のある島の 2〜5% で
選ばれたため（96 ターンでは、入と切が同じ世界になる）。版は PR #961 の形（3 つの切り替えが入）で、
腕で切にする。

腕（--arm）:
- off: 3 つとも切（いまの main と同じ計算）
- all: 3 つとも入（PR #961 の形）
- rl: 管財人の歯止めと資金計画だけ入
- rc: 製油所の作り方だけ入

書く物: {name}.json（simulate の要約）と {name}.sh.json

- want・gone: 島で作ったことのある財に買い手のいた島×財×ターンと、そのうち売りに出なかった数
  （関門の品切れと同じ見方を、続いた長さによらず 1 ターンごとに数える）
- any: 財 → [買い手のいた数, 売りに出なかった数, 作ったことのある分, うち売りに出なかった数]
- rows: "島|財" → 売りに出なかったターンごとの [ターン, 値段, 買いたい量, 作る施設の数, うち動いて
  いる数]。化学品・燃料・原油だけは、作る施設の [種類, 持ち主, 作り方, 稼働率, 止まったわけ, 閉じる
  途中か] も足す
- turns: 1 ターンごとの数（名前は COLUMNS）
- petro: 化学品寄りへ替わった数・戻った数
- fac: 12 ターンごとの施設の数（"種類:作り方:持ち主"、工事中は後ろに :site）
- unmet: 買えなかった割合の足し上げ（会議 #9614・#9623 の参考の欄と同じ分け）

    python switches_short.py --arm all --scenario plan --seed 61 --turns 300 --islands 24 \\
        --name sw-all-plan-s61
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import gate, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import SEIZED, in_receivership
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.turn import Engine

LIMITS = "firms.receiver_limits.enabled"
BUDGET = "firms.receiver_limits.budget"
CRACK = "firms.refinery_cracking"
SWITCHES = (LIMITS, BUDGET, CRACK)
ARMS = {
    "off": (),
    "all": (LIMITS, BUDGET, CRACK),
    "rl": (LIMITS, BUDGET),
    "rc": (CRACK,),
}
# どの腕でも同じ土台（名前, 値）。違えば止める
BASE = (
    ("trade.plan_sees_spare", True),
    ("infrastructure.estimate_after_work", True),
    ("trade.returned_cargo_keeps", True),
    ("trade.unmet_without_stockpile", True),
    ("trade.fresh_bloc_choice", True),
    ("trade.contract_bloc_currency", True),
    ("recycling.enabled", True),
    ("power.household_curve", False),
    ("market.food_share_sold_out", False),
)
MERCHANT = {"turns": 48, "taper_from": 24}
HALF = 48  # 買えなかった割合は、商人が去る前と後で分けて足す
PETRO = "petrochemical"
WATCHED = ("chemicals", "fuel", "crude_oil")
FLOWS = (
    "firms.receiver_converted",
    "receivership.written_down",
    "labor.dismissed",
    "banks.failed",
)
COLUMNS = (
    "turn",
    "refineries",  # 建った製油所
    "petro",  # うち化学品寄り
    "rate",  # 製油所の稼働率の平均（1000 分の 1）
    "homes",  # 製油所のある島
    *(f"gone.{g}" for g in WATCHED),  # 品切れ（gone と同じ数え方）
    "gone",  # どの財も
    "receivers",  # 管財人が動かしている施設
    *FLOWS,
    *(f"price.{g}" for g in WATCHED),  # 値段の平均（初めの値段の何倍か。買い手のいる島）
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def set_value(raw: dict, path: str, value: Any) -> None:
    *keys, last = path.split(".")
    for k in keys:
        raw = raw[k]
    if type(raw[last]) is not type(value):
        raise TypeError(f"{path}: {raw[last]!r} → {value!r}")
    raw[last] = value


class Unmet:
    """買い注文のうち約定しなかった分（初めの値段で足す）。会議 #9614 の参考の欄と同じ分け。"""

    def __init__(self) -> None:
        self.side: dict[int, tuple] = {}  # 買い手の別の記録の id → (その記録, 分け → [注文, 約定])
        self.out: dict[str, list[float]] = {}
        by_group, left = market_mod._by_group, market_mod._with_left_out
        kinds = {
            market_mod.FACILITY: "inputs",
            market_mod.SITE: "build",
            market_mod.REPAIR: "repair",
        }

        def grouped(config, orders, filled, *rest):
            res = by_group(config, orders, filled, *rest)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market_mod.party_group(config, party)
                if g == market_mod.GROUP_HOUSEHOLD:
                    cat = "household"
                elif g in (market_mod.GROUP_PRIVATE, market_mod.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            self.side[id(res)] = (res, cats)
            return res

        def with_left_out(island, good, groups, *added):
            res = left(island, good, groups, *added)
            got = self.side.get(id(groups))
            if got is not None and got[0] is groups:
                self.side[id(res)] = (res, got[1])
            return res

        market_mod._by_group, market_mod._with_left_out = grouped, with_left_out

    def island(self, island: Any, key: str, start: dict) -> None:
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                row = self.out.setdefault(f"{cat}|{key}", [0.0, 0.0])
                row[0] += want * price
                row[1] += bought * price


def main(argv: list[str]) -> int:
    name, rest = take(argv, "--name")
    arm, rest = take(rest, "--arm")
    if not name or arm not in ARMS:
        raise SystemExit(f"--name と --arm {'|'.join(ARMS)} が要る")
    out: dict[str, Any] = {"arm": arm, "args": rest, "want": 0, "gone": 0, "any": {}, "rows": {}}
    out |= {"columns": COLUMNS, "turns": [], "petro": {"to": 0, "back": 0}, "fac": {}}
    out |= {"switches": {}, "base": {}}
    unmet = Unmet()
    recipes: dict[tuple, str] = {}  # (島, 施設) → 前のターンの作り方
    now = {"gone": 0, **dict.fromkeys(WATCHED, 0)}  # このターンの品切れ

    def loaded(path: Any = None) -> Game:
        config = load_config(path or default_config_path())
        for key, value in BASE:
            if config.get(key) is not value:
                raise SystemExit(f"土台が違う: {key} が {value} でない")
            out["base"][key] = value
        for key in SWITCHES:
            if config.get(key) is not True:
                raise SystemExit(f"土台が違う: {key} が入でない（PR #961 の版で回す）")
            set_value(config.raw, key, key in ARMS[arm])
            out["switches"][key] = config.get(key)
        for key, value in MERCHANT.items():
            set_value(config.raw, f"foreign_merchant.{key}", value)
        defs = load_defs(config)
        if (PETRO in defs.facilities["refinery"]["recipes"]) != (CRACK in ARMS[arm]):
            raise SystemExit("製油所の作り方が腕のとおりでない")
        registry = build_registry(defs)
        engine = Engine(defs, config, registry)
        return Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=engine,
            calendar=world_calendar(config),
        )

    simulate.load_game = loaded
    watch, record = gate.Recorder._watch, gate.Recorder.record

    def makers(self, island, good: str) -> list:
        rows = []
        for f in island.facilities:
            recipe = self.defs.facilities[f.kind]["recipes"].get(f.recipe, {})
            if f.built and good in recipe.get("outputs", {}):
                mark = "closing" if "closing" in f.economy else ""
                rows.append([f.kind, f.owner[0], f.recipe, f.operating_rate, str(f.status), mark])
        return rows

    def watched(self, island, turn, rec, w) -> None:
        watch(self, island, turn, rec, w)
        unmet.island(island, "a" if turn <= HALF else "b", self.initial[island.id])
        for m in island.markets:
            if m.good == self.retail or m.demand <= 0:
                continue
            made, none = m.good in w.made, m.supply <= 0
            z = out["any"].setdefault(m.good, [0, 0, 0, 0])
            for k, v in enumerate((1, none, made, made and none)):
                z[k] += int(v)
            out["want"] += made
            if not (made and none):
                continue
            out["gone"] += 1
            now["gone"] += 1
            plants = makers(self, island, m.good)
            row = [turn, m.price, m.demand // 1000, len(plants), sum(p[3] > 0 for p in plants)]
            if m.good in WATCHED:
                now[m.good] += 1
                row.append(plants)
            out["rows"].setdefault(f"{island.id}|{m.good}", []).append(row)

    def recorded(self, world) -> None:
        now.update(dict.fromkeys(now, 0))
        record(self, world)
        unmet.side.clear()
        n = petro = rate = homes = receivers = 0
        ratio: dict[str, list[float]] = {g: [] for g in WATCHED}
        flows = dict.fromkeys(FLOWS, 0)
        count: dict[str, int] = {}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            for k in FLOWS:
                flows[k] += int(island.stats.get(k, 0) or 0)
            here = 0
            for f in island.facilities:
                k = f"{f.kind}:{f.recipe}:{f.owner[0]}" + ("" if f.built else ":site")
                count[k] = count.get(k, 0) + 1
                receivers += isinstance(f.economy.get(SEIZED), dict) and in_receivership(f)
                if f.kind != "refinery" or not f.built:
                    continue
                here += 1
                rate += f.operating_rate
                petro += f.recipe == PETRO
                was = recipes.get((island.id, f.id), f.recipe)
                out["petro"]["to"] += was != PETRO and f.recipe == PETRO
                out["petro"]["back"] += was == PETRO and f.recipe != PETRO
                recipes[island.id, f.id] = f.recipe
            n += here
            homes += here > 0
            for m in island.markets:
                start = self.initial[island.id].get(m.good) if m.good in WATCHED else None
                if start and m.demand > 0:
                    ratio[m.good].append(m.price / start)
        if world.turn % 12 == 0:
            out["fac"][world.turn] = count
        row = [world.turn, n, petro, round(rate / n) if n else None, homes]
        row += [now[g] for g in WATCHED] + [now["gone"], receivers, *flows.values()]
        row += [round(sum(v) / len(v), 4) if v else None for v in ratio.values()]
        out["turns"].append(row)

    gate.Recorder._watch, gate.Recorder.record = watched, recorded
    code = simulate.main([*rest, "--out", f"{name}.json"])
    out["unmet"] = unmet.out
    with open(f"{name}.sh.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, out["gone"], out["petro"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".sh.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
