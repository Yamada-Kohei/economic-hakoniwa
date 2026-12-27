"""PR #963 の 5 つの直しを一緒に入にすると品切れが増えるわけを分ける、短い回し（2026-12-27）。

24 島 × 96 ターン。海外の商人は 24 ターンから減って 48 ターンで去る形に縮める（長い回しでは 120 → 240
ターン）。版は 4 つの切り替えがみな入の形で、腕で切にする。W-386 は切り替えが無く、どの腕にも入っている。

腕（--arm）: off（4 つとも切）・p363・p406・p381・p378（その 1 つだけ入）・four（W-363 だけ切）・
five（みな入）

書く物: {name}.json（simulate の要約）と {name}.gone.json

- want・gone: 島で作ったことのある財に買い手のいた島×財×ターンと、そのうち売りに出なかった数（関門の
  品切れと同じ見方を、続いた長さによらず 1 ターンごとに数える）
- any: 財 → [買い手のいた数, 売りに出なかった数, 作ったことのある分, うち売りに出なかった数]（どの財も）
- rows: "島|財" → [ターン, 値段, 買いたい量, 作る施設の数, うち動いている数, 商社の扱い, 作る施設]
- load: 島 → [ターン, 商社, 扱える重さ, 輸出の荷, うち島に戻した荷, 輸入の荷, 重さで断った財の数]
- fac: 島 → 12 ターンごとの施設の数、tot: ターン → [実質の産出, 人口, 輸出, 輸入]
- unmet: 買えなかった割合の足し上げ（会議 #9614・#9623 の参考の欄と同じ分け）

    python five_short.py --arm five --scenario plan --seed 11 --turns 96 --islands 24 --name fs-five-plan-s11
"""

from __future__ import annotations

import json
import sys
from typing import Any

from hakoniwa_core import gate, simulate, stock
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.trade import traders

SWITCHES = {
    "p363": "trade.plan_sees_spare",
    "p406": "infrastructure.estimate_after_work",
    "p381": "trade.returned_cargo_keeps",
    "p378": "trade.unmet_without_stockpile",
}
ARMS = {
    "off": (),
    **{k: (k,) for k in SWITCHES},
    "four": ("p406", "p381", "p378"),
    "five": tuple(SWITCHES),
}
MERCHANT = {"turns": 48, "taper_from": 24}
HALF = 48  # 買えなかった割合は、商人が去る前と後で分けて足す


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
    out |= {"load": {}, "fac": {}, "tot": {}, "regime": {}, "switches": {}}
    unmet = Unmet()
    load_game = simulate.load_game

    def loaded(path=None):
        game = load_game(path)
        for key, switch in SWITCHES.items():
            if game.config.get(switch) is not True:
                raise SystemExit(f"土台が違う: {switch} が入でない")
            set_value(game.config.raw, switch, key in ARMS[arm])
            out["switches"][switch] = game.config.get(switch)
        for key, value in MERCHANT.items():
            set_value(game.config.raw, f"foreign_merchant.{key}", value)
        return game

    simulate.load_game = loaded
    watch, record = gate.Recorder._watch, gate.Recorder.record

    def trader_rows(island, config, good: str) -> list:
        rows = []
        for f in traders.traders_of(island, config):
            it = traders.goods_of(f).get(good)
            if it:
                held = (it.get("held") or [0])[0] or 0
                row = [it.get("dir"), it.get("m", 0), it.get("x", 0), held, it.get("transit", 0)]
                rows.append([*(v // 1000 if isinstance(v, int) else v for v in row)])
                rows[-1].append(str(it.get("why") or ""))
        return rows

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
        config = self.config
        out["regime"][island.id] = island.regime.get("economy")
        key = "a" if turn <= HALF else "b"
        unmet.island(island, key, self.initial[island.id])
        s = island.stats
        tot = out["tot"].setdefault(turn, [0, 0, 0, 0])
        for k, stat in enumerate(("output.real", "population", "trade.exports", "trade.imports")):
            tot[k] += s.get(stat) or 0
        back_after = 2 * config.get("trade.clearance_turns")
        for f in traders.traders_of(island, config):
            sent = back = bought = full = 0
            for good, it in traders.goods_of(f).items():
                weight = trade_mod.weight(self.defs, good, stock.total(f.stock, good))
                if it.get("dir") == traders.EXPORT:
                    sent += weight
                    back += weight if it.get("age", 0) >= back_after else 0
                else:
                    bought += weight
                full += str(it.get("why")) == trade_mod.WHY_CAPACITY
            row = [traders.capacity(config, f), sent, back, bought]
            row = [turn, f.id, *(v // 1000 for v in row), full]
            out["load"].setdefault(island.id, []).append(row)
        if turn % 12 == 0:
            count: dict[str, int] = {}
            for f in island.facilities:
                k = f"{f.kind}:{f.recipe}:{f.owner[0]}" + ("" if f.built else ":site")
                count[k] = count.get(k, 0) + 1
            out["fac"].setdefault(island.id, {})[turn] = count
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
            plants = makers(self, island, m.good)
            row = [turn, m.price, m.demand // 1000, len(plants), sum(p[3] > 0 for p in plants)]
            row += [trader_rows(island, config, m.good), plants]
            out["rows"].setdefault(f"{island.id}|{m.good}", []).append(row)

    def recorded(self, world) -> None:
        record(self, world)
        unmet.side.clear()

    gate.Recorder._watch, gate.Recorder.record = watched, recorded
    code = simulate.main([*rest, "--out", f"{name}.json"])
    out["unmet"] = unmet.out
    with open(f"{name}.gone.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
