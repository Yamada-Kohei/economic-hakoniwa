"""w423-idle-farms: 止まった農場が動き出せない件（台帳 W-423）の直しと、1% 高いだけの値札が何か月も 1 つも売れない件（W-410）の
直しを、入にする前に測る。game.yaml の値を替えるだけで、計算は変えない。読むだけ。

  - MK-63 `market.unsold_ask_falls`: 値札が高くて 1 つも売れなかった売り手は、値札を下げる
  - FM-95 `firms.idle_by_hand`: 操業目標が 0 の、機械か肥料ありの畑は、安く作れるほうで動き始めるとみる

- 腕: --arm off（MK-60・61・62 が入の main）・mk63（MK-63 だけ入）・both（MK-63 と FM-95 が入）
- 数える物は w394_probe.py と同じに、次の 6 つを足した（鍵は 施設の種類|計画経済か|期間）:
  - idle: 操業目標が 0 で止まっている、機械か肥料ありの畑×ターン（閉鎖の途中と差し押さえの物を除く。燃料の側 FM-51 と
    肥料の側 FM-53 のどちらも数え、両方に当たる畑は 1 つと数える）
  - idle_hand: そのうち、手作業（肥料なし）のほうが 1 単位を安く作れる物（燃料や肥料が高い）
  - idle_ready: そのうち、今の値段で手作業（肥料なし）の費用は出るのに、機械（肥料あり）の費用では出ない物。W-423 の形
  - idle_ready_by: idle_ready を、手作業（肥料なし）で始めるのが安いのは燃料の側か（fuel）、肥料の側か（fertilizer）、両方か
    （both）で分けた物（鍵の頭に付く）
  - idle_stuck: idle_hand のうち、買い手がいるのに在庫が 1 つも売れなかった物
  - changing・changing_hand: 動いているが、作物を替えている途中で、新しい作物をまだ収穫していない畑（その作物に使う燃料か肥料が
    今月の分に入らない）×ターンと、そのうち手作業（肥料なし）のほうが安い物（ネオンの見直し #10061 で足した所）
  - restart・rehalt・rehalt_bought: 手作業のほうが安いのに止まっていた畑（idle_hand）が動き始めた数、そのうち 12 ターンの内に
    また止まった数、またその中で、間に燃料（肥料）を使った畑の数（高い燃料を買い直して止まる行き来。#10061）
  - underfed_why: 食べられた割合が 0.95 未満の島×ターンの分け（鍵は 計画経済か|期間|わけ）。lack = 食べ物を買いたい量の 1 割
    以上が買えなかった、price = そうでなく、穀物の値段が初めの 2 倍を超えた、other = どちらでもない（所得など）
  - underfed_by: 島ごとの、食べられた割合が 0.95 未満のターンの数

    python w423_probe.py --arm off|mk63|both --scenario plan --seed 63 --turns 500 --name w423-both-full-plan-s63
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from dataclasses import replace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import freight, idle, is_stopped
from hakoniwa_core.economy.prices import initial_prices, unit_floor
from hakoniwa_core.modules import market as mk

SWITCHES = ("firms.idle_by_hand", "market.unsold_ask_falls")
ARMS = {"off": (False, False), "mk63": (False, True), "both": (True, True)}
CHEM = "chemicals"
HIGH = (2, 3, 5)  # 初めの値段のこの倍を超えた
KINDS = ("farm", "consumer_goods_factory", "food_factory", "textile_mill")  # 作り方を数える施設（化学品を使う物が多い）
GOOD_OF = {fac.FUEL_SHARE: fac.FUEL, fac.FERTILIZER_SHARE: fac.FERTILIZER}
SIDE = {fac.FUEL_SHARE: "fuel", fac.FERTILIZER_SHARE: "fertilizer"}
AGAIN = 12  # 動き始めてからこのターン数の内にまた止まれば、行き来と数える
EVENTS = (
    "private_entry",
    "private_entry_small",
    "facility_bankrupt",
    "facility_closing",
    "facility_closed",
)

# --- 参考の欄の部品（unmet_reference.py と同じ） -------------------------------------------------

UNMET_TOP = {
    "food": ("household",),
    "hh_other": ("household",),
    "inputs": ("factory",),
    "build": ("factory", "equipment"),
    "repair": ("factory", "equipment"),
    "fac_other": ("factory",),
}
TAILS = (20, 50)  # 裾: 買えなかった割合がこの % 以上の島×ターン（境目は仮）
UNMET_KEYS = (
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


class Unmet:
    def __init__(self, market: Any) -> None:
        self.market = market
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, orders, filled, result=None):
            if result is None:
                res = original(config, orders, filled)
            else:
                res = original(config, orders, filled, result)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market.party_group(config, party)
                if g == market.GROUP_HOUSEHOLD:
                    cat = "hh"
                elif g in (market.GROUP_PRIVATE, market.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        market._by_group = by_group
        # main 591e1a6c（#959）から、市場の記録に残る dict は、注文に出さなかった量を足した別の物に
        # 替わる（_with_left_out）。数える物は前と同じ（注文した量と約定した量）なので、そのまま引き継ぐ
        late = getattr(market, "_with_left_out", None)
        if late is None:
            return

        def with_left_out(island, good, groups, *keys):
            res = late(island, good, groups, *keys)
            found = side.get(id(groups))
            if found is not None and found[0] is groups:
                side[id(res)] = (res, found[1])
            return res

        market._with_left_out = with_left_out

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        add(out["unmet_islands"], key, 1)
        vals: dict[str, list[float]] = {}
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price0 = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                if cat == "hh":
                    cat = "food" if m.good in food_goods else "hh_other"
                for c in (cat, *UNMET_TOP.get(cat, ())):
                    row = vals.setdefault(c, [0.0, 0.0])
                    row[0] += want * price0
                    row[1] += bought * price0
        for c, (want_v, got_v) in vals.items():
            if want_v <= 0:
                continue
            share = max(0.0, want_v - got_v) / want_v
            k2 = f"{c}|{key}"
            add(out["unmet_sum"], k2, share)
            add(out["unmet_n"], k2, 1)
            add(out["unmet_want_real"], k2, want_v)
            add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    add(out[f"unmet_tail{tail}"], k2, 1)


# --- 数え ---------------------------------------------------------------------------------------


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無い・型が違えば止める（書き間違いで切のまま回さないように）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    if not isinstance(d[keys[-1]], type(value)):
        raise TypeError(f"{path}: {d[keys[-1]]!r} → {value!r}")
    d[keys[-1]] = value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|mk63|both と --name が要る")
    values = dict(zip(SWITCHES, ARMS[arm], strict=True))
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": values,
        "turns": 0,
        "high": {},  # "倍|good|grp|period" → 初めの値段のこの倍を超えた島×ターン
        "stuck": {},  # "good|period" → 同じ値札で 2 か月以上 1 つも売れない月（計画経済でない島）
        "lack": {},  # "good|grp|period" → 足りない割合の和
        "wanted": {},  # 同じ鍵 → 欲しい人のいた島×ターン
        "stop": {},  # "財|kind|grp|period" → 原料が切れて止まった施設×ターン
        "recipes": {},  # "kind|作り方|grp|period" → 施設×ターン
        "makers": {},  # "kind|grp|period" → 化学品を作る施設の施設×ターン
        "makers_rate": {},  # 同じ鍵 → 稼働率の和
        "events": {},  # "出来事|kind|grp|period" → 数
        "volume": {},  # "good|period" → 島の市で売れた量の和
        "production": {},  # "good|period" → 産出の和
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "underfed_why": {},  # "grp|period|why" → そのわけの分け（lack・price・other）
        "underfed_by": {},  # 島の番号 → 食べられた割合 0.95 未満のターンの数
        "starved_by": {},  # "grp|period" → 飢えで亡くなった人
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "unemployment": {},  # "grp|period" → 失業率の和
        "islands": {},  # "grp|period" → 島×ターン
        "price_ratio_end": {},  # good → 最後のターンの値段 ÷ 初めの値段（島の中央値）
        "idle": {},  # "kind|grp|period" → 操業目標が 0 で止まっている、機械か肥料ありの畑×ターン
        "idle_hand": {},  # 同じ鍵 → そのうち、手作業（肥料なし）のほうが 1 単位を安く作れる物
        "idle_ready": {},  # 同じ鍵 → そのうち、手作業なら今の値段で費用が出るのに、機械の費用では出ない物（W-423 の形）
        "idle_ready_by": {},  # "側|kind|grp|period" → idle_ready の、燃料の側・肥料の側・両方の分け
        "idle_stuck": {},  # 同じ鍵 → idle_hand のうち、買い手がいるのに在庫が 1 つも売れなかった物
        "changing": {},  # 同じ鍵 → 動いていて、作物を替えている途中で、新しい作物をまだ収穫していない畑×ターン
        "changing_hand": {},  # 同じ鍵 → そのうち、新しい作物は手作業（肥料なし）のほうが安い物
        "restart": {},  # 同じ鍵 → 手作業のほうが安いのに止まっていた畑が、動き始めた数
        "rehalt": {},  # 同じ鍵 → そのうち、12 ターンの内にまた止まった数
        "rehalt_bought": {},  # 同じ鍵 → またその中で、間に燃料（肥料）を使った畑の数
        "log_kinds": {},
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    tags: dict[tuple, tuple] = {}  # (島, 施設, 財) → (値札, 1 つも売れないまま続いた月)
    waiting: dict[tuple, list] = {}  # (島, 施設) → 手作業のほうが安いのに止まっている畑の、安いほうを選ぶ鍵
    started: dict[tuple, list] = {}  # (島, 施設) → [動き始めたターン, その鍵, 間に燃料（肥料）を使ったか]
    ref = Unmet(mk)
    ref.install()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in values.items():
            set_switch(game.config.raw, key, value)
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def stuck_tags(island, recs, p):
            """買い手がいるのに、値札が約定価格や気配より高くて 1 つも売れない売り手が続いた月。"""
            for f in island.facilities:
                if not f.built:
                    continue
                for g, (offered, sold, priced_out) in f.economy.get("sales", {}).items():
                    key, m = (island.id, f.id, g), recs.get(g)
                    if m is None or offered <= 0 or sold or priced_out < offered or m.demand <= m.volume:
                        tags.pop(key, None)
                        continue
                    ask, before = f.economy.get("ask", {}).get(g), tags.get(key)
                    tags[key] = (ask, before[1] + 1 if before and before[0] == ask else 1)
                    if tags[key][1] >= 2:
                        add(out["stuck"], f"{g}|{p}", 1)

        def floor_of(island, f, good, shares, rate):
            """手元の割合を shares とみたときの、施設 f の 1 単位の費用（売り値の下限）。"""
            seen = replace(f, economy={**f.economy, **shares})
            return unit_floor(defs, config, seen, good, island.economy.prices, f.economy.get("wage", 0), rate)

        def halted_now(f, keys):
            """操業目標が 0（使う分が 0 になるほど小さい）か。偽なら、動いていて、作物を替えている途中の畑。"""
            need = fac.recipe_of(defs, fac.steady(f), fuelled=False)["inputs"]
            target = f.economy.get("target", fac.FULL)
            return any(fac.scale(need[GOOD_OF[key]], target) <= 0 for key in keys)

        def restarts(island, halted, by_hand, key, turn):
            """手作業のほうが安いのに止まっていた畑が動き始めたか、また止まったか。halted は止まっている施設の番号、
            by_hand はそのうち手作業のほうが安い施設の番号 → 選ぶ鍵。"""
            for f in island.facilities:
                me = (island.id, f.id)
                if me not in waiting and me not in started and f.id not in by_hand:
                    continue
                cell = f"{f.kind}|{key}"
                if not f.built or is_stopped(f):
                    waiting.pop(me, None)
                    started.pop(me, None)
                elif f.id in halted:
                    if me in started:
                        since, _, bought = started.pop(me)
                        if turn - since <= AGAIN:
                            add(out["rehalt"], cell, 1)
                            if bought:
                                add(out["rehalt_bought"], cell, 1)
                    if f.id in by_hand:
                        waiting[me] = by_hand[f.id]
                    else:
                        waiting.pop(me, None)
                else:
                    if me in waiting:
                        add(out["restart"], cell, 1)
                        started[me] = [turn, waiting.pop(me), False]
                    elif me in started:  # 動き始めた次の月から（手元の割合は雇用の段の初めに決まる）
                        now = fac.recipe_of(defs, f)["inputs"]
                        if any(now.get(GOOD_OF[k], 0) > 0 for k in started[me][1]):
                            started[me][2] = True

        def run_turn(world):
            ref.new_turn()
            report = run(world)
            p = period(world.turn)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i, s = island.id, island.stats
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                add(out["islands"], key, 1)
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                ref.island(island, key, start, food_goods)
                recs = {m.good: m for m in island.markets}
                for g, m in recs.items():
                    add(out["volume"], f"{g}|{p}", m.volume)
                    unmet = mk.unmet_demand(island, config, m)
                    if m.demand > 0:
                        add(out["wanted"], f"{g}|{key}", 1)
                        if unmet > 0:
                            add(out["lack"], f"{g}|{key}", unmet / m.demand)
                for g, now in island.economy.prices.items():
                    for times in HIGH:
                        if start.get(g) and now > times * start[g]:
                            add(out["high"], f"{times}|{g}|{key}", 1)
                if grp == "other":
                    stuck_tags(island, recs, p)
                halted = [(f, keys) for f in island.facilities if not is_stopped(f) and (keys := idle.idle_shares(defs, f))]
                rates = freight.rates_of(island, defs, config, [f for f, _ in halted]) if halted else {}
                still, by_hand = set(), {}
                for f, keys in halted:
                    cell = f"{f.kind}|{key}"
                    best = idle.cheaper_shares(island, defs, config, f, keys, rates[f.id])
                    chosen = [k for k in keys if best[k] < fac.FULL]
                    if not halted_now(f, keys):
                        add(out["changing"], cell, 1)
                        if chosen:
                            add(out["changing_hand"], cell, 1)
                        continue
                    still.add(f.id)
                    add(out["idle"], cell, 1)
                    if not chosen:
                        continue
                    by_hand[f.id] = chosen
                    add(out["idle_hand"], cell, 1)
                    good = next(iter(fac.outputs_of(defs, fac.steady(f))))
                    price = island.economy.prices.get(good, 0)
                    if floor_of(island, f, good, best, rates[f.id]) <= price < floor_of(island, f, good, dict.fromkeys(keys, fac.FULL), rates[f.id]):
                        add(out["idle_ready"], cell, 1)
                        side = "both" if len(chosen) > 1 else SIDE[chosen[0]]
                        add(out["idle_ready_by"], f"{side}|{cell}", 1)
                    for g, (offered, sold, _) in f.economy.get("sales", {}).items():
                        if offered > 0 and not sold and g in recs and recs[g].demand > 0:
                            add(out["idle_stuck"], cell, 1)
                            break
                restarts(island, still, by_hand, key, world.turn)
                for f in island.facilities:
                    if not f.built:
                        continue
                    status = f.status or ""
                    if status.startswith("input:"):
                        add(out["stop"], f"{status.split(':')[1]}|{f.kind}|{key}", 1)
                    if f.kind in KINDS:
                        add(out["recipes"], f"{f.kind}|{f.recipe}|{key}", 1)
                    if fac.outputs_of(defs, f).get(CHEM):
                        add(out["makers"], f"{f.kind}|{key}", 1)
                        add(out["makers_rate"], f"{f.kind}|{key}", f.operating_rate)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    if entry.kind in EVENTS:
                        add(out["events"], f"{entry.kind}|{(entry.args or {}).get('facility', '?')}|{key}", 1)
                for k, value in s.items():
                    if k.startswith("production.") and value:
                        add(out["production"], f"{k.removeprefix('production.')}|{p}", value)
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                    add(out["underfed_by"], str(i), 1)
                    asked = sum(recs[g].demand for g in food_goods if g in recs)
                    missed = sum(mk.unmet_demand(island, config, recs[g]) for g in food_goods if g in recs)
                    grain, base = island.economy.prices.get("grain", 0), start.get("grain", 0)
                    why = "lack" if asked and missed >= 0.1 * asked else "price" if base and grain > 2 * base else "other"
                    add(out["underfed_why"], f"{key}|{why}", 1)
                dead = int(s.get("population.starved", 0) or 0)
                out["starved"] += dead
                add(out["starved_by"], key, dead)
                add(out["unemployment"], key, s.get("unemployment", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            ratios: dict[str, list] = {}
            for i, start in prices0.items():
                island = world.islands.get(i)
                for g, now in island.economy.prices.items() if island is not None and island.has_economy else ():
                    if now and start.get(g):
                        ratios.setdefault(g, []).append(now / start[g])
            out["price_ratio_end"] = {g: round(statistics.median(v), 4) for g, v in sorted(ratios.items())}
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(ref.out)
    with open(f"{name}.w423.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w423.json"]
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("starved", "population")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
