"""オフのままの切り替え 2 つを入にする前の測り。計算は変えない（読むだけ）。

- 荷（MK-53 `trade.min_shipment`、台帳 W-337）: 圏の市場で、見せる単位の 1 単位に満たない荷だけを出さずに、次の荷に足す
- 畑（FM-95 `firms.idle_by_hand`、台帳 W-423）: 操業目標が 0 で止まった、機械か肥料ありの畑は、手作業（肥料なし）のほうが
  安く作れるなら、手作業で動き始めるとみる

腕: --arm off（2 つとも切。main の既定）、on（荷を初めから入）、mid（切で回した世界を、途中のターンから荷を入。--turns 500 なら
301、300 なら 151 ターン目から。もう動いている公開の世界で入にするのと同じ形）、hand（畑を初めから入）。

数える物（どの腕も同じ。額は、その島の物価指数で割って建国のころの値段にそろえた物）:
- world: 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人。崩れ・物の消費は
  simulate の出力（<名前>.json）を読む
- track: ターンごとの数の並び（TRACK の順）。jobless_free は計画経済でない島の失業率（%、島の平均）
- short: 島 → 財 → [島で作ったことのあるターンの分, 作ったことの無いターンの分]。どちらも [買い手のいたターン, うち売りが 0 だった
  ターン（品切れ）, 買いたい量のうち買えなかった割合の和, 入にするターンから後の同じ 3 つ]。小売りは入れない。作ったことの
  無い財は、島の市場で売り買いされたことのある物だけ（純輸入の財）
- arrive: 圏の市場で買って船出した荷（二国間の契約は入れない）。財ごとの量（計算の量）・口の数・見せる単位で 1 単位に
  満たない口の数。期間（t1_36・t37_・late。late は途中から入の腕が入になるターンから後。どの腕も同じ所で切る）ごと
- waiting: 圏の市場で、買いがあって売りが 0 で、1 単位たまるのを待つ売り手がいた 圏×財×ターン。raised = 値段が前のターンより
  上がった数。続けて起きた物は 1 つにまとめ、[続いたターン数, 圏, 財, 始まり, 続く前の値段に比べたいちばん高い値段の倍率] で、
  runs = 長さの上位 20、rises = 倍率の上位 20、climbed = 倍率が 10 倍を超えた物の全部
- price_jump: 圏の値段が 13 ターン目の 100 倍を超えたことのある 圏×財。[圏, 財, 13 ターン目の値段（後から値段の付いた財は初めの
  値段）, いちばん高い値段, そのターン, 待つ売り手だけがいたターン数]
- carry: 1 単位に満たない輸入の注文をためている 商社×財×ターン。full = 1 単位たまったのに、まだ買えていない数。goods = 財ごとの
  [ためている数, うち買えていない数, 1 つの商社で買えないまま続いた最長のターン数]
- farms: 止まった畑（農場・牧場・漁港・林業場。鍵は 施設の種類|計画経済か|期間、期間は t1_120・t121_300・t301_）
  - idle: 操業目標が 0 で止まっている、機械か肥料ありの畑×ターン（閉鎖の途中と差し押さえの物を除く）
  - hand: そのうち、手作業（肥料なし）のほうが 1 単位を安く作れる物
  - ready: そのうち、手作業の費用が今の値段の内にある物
  - tag: そのうち、買い手がいるのに、在庫が値札の高さで 1 つも売れなかった物（売りに出した量の全部が、値段より高い値札）
  - stuck: そのうち、畑が今使っている見方の費用（値札の下限）が値段より高い物。**測りの主な線**。MK-63 で値札を下げている途中の
    だけの畑を外す（ネオンの見直し #10102）
  - empty: ready のうち、在庫が無くて売りに出しておらず、今の見方の費用では赤字の物（採算のほうで動き出せない形。#10102）
  - glut: ready のうち、値札は値段の内なのに 1 つも売れなかった物（ほかの売り手が買い手を満たした、ただの売れ残り）
  - restart: hand の畑が動き始めた数。halt_bought・halt_price・halt_other: 動き始めて 12 ターンの内にまた止まった数を、間に
    燃料か肥料を使った物・値段が手作業の費用を下回った物・ほか、に分けた物
- broken: 倒産した施設の数（施設の種類|計画経済か）
- log_kinds: ログの種類ごとの数

    python cargo_hand_probe.py --arm off|on|mid|hand --scenario plan --seed 1 --turns 500 --name ch-off-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, lots, simulate
from hakoniwa_core.economy import freight, idle, is_stopped
from hakoniwa_core.economy.prices import unit_floor
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.trade import blocs, is_shipping, traders
from hakoniwa_core.units import QUANTITY_SCALE

ARMS = ("off", "on", "mid", "hand")
FLIP = {500: 301, 300: 151}  # mid の腕が入になるターン（--turns → このターンの計算から入）
JUMP, JUMP_FROM, CLIMB, TOP = 100, 13, 10, 20
AGAIN = 12  # 動き始めてからこのターン数の内にまた止まれば数える
FARMS = ("farm", "ranch", "fishing_port", "lumber_camp")
GOOD_OF = {fac.FUEL_SHARE: fac.FUEL, fac.FERTILIZER_SHARE: fac.FERTILIZER}
TRACK = (
    "gdp",
    "cpi",
    "population",
    "starved",
    "imports",
    "traders",
    "lines",
    "ships",
    "jobless",
    "jobless_free",
    "islands_free",
    "underfed",
)


def add(d: dict, key: Any, value: float = 1) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Cargo:
    """圏の市場の荷・値段と、島の市場の品切れ。"""

    def __init__(self, start: int) -> None:
        self.turn = 0
        self.start = start
        self.first: dict[tuple[int, str], int] = {}  # (圏, 財) → 13 ターン目より後の初めの値段
        self.peak: dict[tuple[int, str], tuple[int, int]] = {}  # (圏, 財) → (最高の値段, ターン)
        self.waited: dict[tuple[int, str], int] = {}  # (圏, 財) → 待つ売り手だけがいたターン数
        # 続いている待ち: [始まり, 続く前の値段, その間の最高の値段]
        self.open: dict[tuple[int, str], list] = {}
        self.runs: list[tuple] = []
        self.stuck: dict[tuple[int, str], int] = {}  # (商社, 財) → 1 単位を買えないまま続くターン数
        self.short: dict[int, dict[str, list[list[float]]]] = {}
        self.out: dict[str, Any] = {
            "arrive": {},
            "waiting": {"n": 0, "raised": 0, "goods": {}},
            "carry": {"n": 0, "full": 0, "goods": {}},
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
                weighs = bool(rnd.defs.goods[good].get("freight_weight"))
                part["tiny"] += int(weighs and qty * scale < QUANTITY_SCALE)
            return ship(rnd, seller, buyer, good, batches, *args, **kwargs)

        def record_bloc(rnd, bloc, good, price, result, volume):
            key = (bloc["id"], good)
            before = bloc["prices"].get(good)
            waits = getattr(rnd, "waiting", {}).get(key, 0)
            if waits and result.demand > 0 and result.supply <= 0:
                part = me.out["waiting"]
                part["n"] += 1
                part["raised"] += int(bool(before) and price > before)
                add(part["goods"], good)
                add(me.waited, key)
                row = me.open.setdefault(key, [me.turn, before or price, price])
                row[2] = max(row[2], price)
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
            cells = me.short.setdefault(island.id, {})
            for m in island.markets:
                known = m.good in w.made or m.good in w.traded
                if m.good == gatekeeper.retail or m.demand <= 0 or not known:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                cell = cells.setdefault(m.good, [[0, 0, 0.0] * 2, [0, 0, 0.0] * 2])[int(m.good not in w.made)]
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= me.start)

        gate.Recorder._watch = watched

    def close(self, key: tuple[int, str]) -> None:
        row = self.open.pop(key, None)
        if row is not None:
            start, was, top = row
            self.runs.append((self.turn - start, *key, start, round(top / max(1, was), 3)))

    def carried(self, config: Any, goods: Any, f: Any, good: str, item: dict) -> None:
        """商社 f が財 good の輸入の注文をためていれば数える。"""
        held, key, carry = item.get(traders.CARRY, 0), (f.id, good), self.out["carry"]
        full = held >= lots.shipment(config, goods, good).least
        if not held or not full:
            self.stuck.pop(key, None)
        if held:
            row = carry["goods"].setdefault(good, [0, 0, 0])
            carry["n"] += 1
            row[0] += 1
            if full:
                add(self.stuck, key)
                carry["full"] += 1
                row[1] += 1
                row[2] = max(row[2], self.stuck[key])

    def finish(self, world: Any) -> dict[str, Any]:
        self.turn += 1
        for key in list(self.open):
            self.close(key)
        part = self.out["waiting"]
        part["runs"] = sorted(self.runs, reverse=True)[:TOP]
        part["rises"] = sorted(self.runs, key=lambda r: -r[4])[:TOP]
        part["climbed"] = [r for r in self.runs if r[4] > CLIMB]
        self.out["price_jump"] = [
            [*key, self.first[key], price, turn, self.waited.get(key, 0)]
            for key, (price, turn) in sorted(self.peak.items())
            if price > JUMP * self.first[key]
        ]
        self.out["short"] = {
            iid: {g: [[round(x, 3) for x in side] for side in sides] for g, sides in cells.items()}
            for iid, cells in self.short.items()
        }
        self.out["prices_end"] = {str(b["id"]): dict(sorted(b["prices"].items())) for b in blocs.blocs(world)}
        return self.out


class Farms:
    """操業目標が 0 で止まった、機械か肥料ありの畑。"""

    NAMES = (
        *("idle", "hand", "ready", "tag", "stuck", "empty", "glut"),
        *("restart", "halt_bought", "halt_price", "halt_other"),
    )

    def __init__(self) -> None:
        self.out: dict[str, dict[str, int]] = {name: {} for name in self.NAMES}
        self.waiting: dict[tuple, list] = {}  # (島, 施設) → 手作業のほうが安いのに止まっている畑の、選ぶ鍵
        self.started: dict[tuple, list] = {}  # (島, 施設) → [動き始めたターン, その鍵, 間に燃料か肥料を使ったか]

    def after(self, island: Any, defs: Any, config: Any, turn: int) -> None:
        group = "planned" if island.regime.get("economy") == "planned" else "other"
        when = "t1_120" if turn <= 120 else "t121_300" if turn <= 300 else "t301_"
        found = [(f, keys) for f in island.facilities if not is_stopped(f) and (keys := idle.idle_shares(defs, f))]
        rates = freight.rates_of(island, defs, config, [f for f, _ in found]) if found else {}
        recs = {m.good: m for m in island.markets}
        still, by_hand, below = set(), {}, set()
        for f, keys in found:
            if not self.halted(defs, f, keys):
                continue  # 動いていて、作物を替えている途中の畑
            cell = f"{f.kind}|{group}|{when}"
            still.add(f.id)
            add(self.out["idle"], cell)
            best = idle.cheaper_shares(island, defs, config, f, keys, rates[f.id])
            chosen = [k for k in keys if best[k] < fac.FULL]
            if not chosen:
                continue
            by_hand[f.id] = chosen
            add(self.out["hand"], cell)
            good = next(iter(fac.outputs_of(defs, fac.steady(f))))
            price = island.economy.prices.get(good, 0)

            def cost(shares: dict, f: Any = f, good: str = good) -> int:
                seen = replace(f, economy={**f.economy, **shares})
                wage = f.economy.get("wage", 0)
                return unit_floor(defs, config, seen, good, island.economy.prices, wage, rates[f.id])

            if cost(best) > price:
                below.add(f.id)
                continue
            add(self.out["ready"], cell)
            offered, sold, priced_out = f.economy.get("sales", {}).get(good, (0, 0, 0))
            wanted = good in recs and recs[good].demand > 0
            high = cost({}) > price  # 畑が今使っている見方の費用（値札の下限）
            if offered > 0 and not sold and wanted:
                if priced_out >= offered:
                    add(self.out["tag"], cell)
                    if high:
                        add(self.out["stuck"], cell)
                else:
                    add(self.out["glut"], cell)
            elif offered <= 0 and high:
                add(self.out["empty"], cell)
        self.restarts(island, defs, still, by_hand, below, f"{group}|{when}", turn)

    @staticmethod
    def halted(defs: Any, f: Any, keys: list[str]) -> bool:
        """操業目標が 0（使う分が 0 になるほど小さい）か。"""
        need = fac.recipe_of(defs, fac.steady(f), fuelled=False)["inputs"]
        target = f.economy.get("target", fac.FULL)
        return any(fac.scale(need[GOOD_OF[key]], target) <= 0 for key in keys)

    def restarts(self, island, defs, still, by_hand, below, key, turn) -> None:
        """手作業のほうが安いのに止まっていた畑が動き始めたか、また止まったか。"""
        for f in island.facilities:
            me = (island.id, f.id)
            if me not in self.waiting and me not in self.started and f.id not in by_hand:
                continue
            cell = f"{f.kind}|{key}"
            if not f.built or is_stopped(f):
                self.waiting.pop(me, None)
                self.started.pop(me, None)
            elif f.id in still:
                if me in self.started:
                    since, _, bought = self.started.pop(me)
                    if turn - since <= AGAIN:
                        why = "bought" if bought else "price" if f.id in below else "other"
                        add(self.out[f"halt_{why}"], cell)
                if f.id in by_hand:
                    self.waiting[me] = by_hand[f.id]
                else:
                    self.waiting.pop(me, None)
            elif me in self.waiting:
                add(self.out["restart"], cell)
                self.started[me] = [turn, self.waiting.pop(me), False]
            elif me in self.started:  # 動き始めた次の月から（手元の割合は雇用の段の初めに決まる）
                now = fac.recipe_of(defs, f)["inputs"]
                if any(now.get(GOOD_OF[k], 0) > 0 for k in self.started[me][1]):
                    self.started[me][2] = True


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")  # 手元の短い試しだけ
    turns, _ = take(rest, "--turns")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit(f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）")
    if not hasattr(lots, "in_turns"):
        raise SystemExit("荷の新しい形が入っていない版（lots.in_turns が無い）")
    cargo, farms = Cargo(start), Farms()
    cargo.install()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "start": start,
        "turns": 0,
        "columns": list(TRACK),
        "track": [],
        "starved": 0,
        "broken": {},
        "log_kinds": {},
    }
    gdps: list[float] = []
    original, last = simulate.load_game, []

    def after(world: Any, game: Any) -> None:
        config, defs = game.config, game.defs
        row = dict.fromkeys(TRACK, 0.0)
        cpis, n = [], 0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s, n = island.stats, n + 1
            free = island.regime.get("economy") != "planned"
            for entry in island.log:
                add(out["log_kinds"], entry.kind)
                if entry.kind == "facility_bankrupt":
                    kind = (entry.args or {}).get("facility", "?")
                    add(out["broken"], f"{kind}|{'other' if free else 'planned'}")
            cpi, jobless = float(s.get("cpi", 0) or 0), 100 * float(s.get("unemployment", 0) or 0)
            if cpi:
                row["gdp"] += float(s.get("gdp", 0) or 0) * 100 / cpi
                row["imports"] += float(s.get("trade.imports", 0) or 0) * 100 / cpi
                cpis.append(cpi)
            row["population"] += sum(tile.population for tile in island.tiles)
            row["starved"] += int(s.get("population.starved", 0) or 0)
            row["ships"] += float(s.get("ships", 0) or 0)
            row["jobless"] += jobless
            row["jobless_free"] += jobless * free
            row["islands_free"] += free
            row["underfed"] += float(s.get("food.ratio", 1) or 0) < 0.95
            row["lines"] += sum(1 for f in island.facilities if f.built and is_shipping(config, f))
            for f in traders.traders_of(island, config):
                row["traders"] += int(f.built)
                for good, item in traders.goods_of(f).items():
                    cargo.carried(config, defs.goods, f, good, item)
            farms.after(island, defs, config, world.turn)
        row["cpi"] = sum(cpis) / len(cpis) if cpis else 0.0
        row["jobless"] /= max(1, n)
        row["jobless_free"] /= max(1, row["islands_free"])
        gdps.append(row["gdp"])
        out["turns"] += 1
        out["starved"] += int(row["starved"])
        out["real_gdp"] = sum(gdps[-50:]) / len(gdps[-50:])
        out["population"] = int(row["population"])
        out["cpi_mean"] = row["cpi"]
        out["track"].append([round(row[key], 5) for key in TRACK])

    def load_game(path: Any = None) -> Any:
        game = original(path)
        trade, firms = game.config.raw["trade"], game.config.raw["firms"]
        if trade["min_shipment"] != 0 or firms["idle_by_hand"] is not False:
            raise SystemExit("trade.min_shipment か firms.idle_by_hand が初めから入（切の腕が切にならない）")
        trade["min_shipment"] = int(arm == "on")
        firms["idle_by_hand"] = arm == "hand"
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            cargo.turn = world.turn + 1
            if arm == "mid" and cargo.turn == start:
                trade["min_shipment"] = 1
                out["flipped"] = start
            report = run(world)
            after(world, game)
            last[:] = [world]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    if last:
        out |= cargo.finish(last[0])
    out["farms"] = farms.out
    with open(f"{name}.ch.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, json.dumps({k: out.get(k) for k in ("real_gdp", "population")}))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".ch.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
