"""w393-form-1228: 取り分で止まった家計が買えた分だけの食料の売れ残りを、作る量（操業目標）の見直しでも売り切れとみて、
1 ターンに 1 段（全力の market.target_step 分）まで上げる切り替え MK-60 `market.food_share_sold_out`（台帳 W-393、既定は
切。2026-12-28 に形を変えた）を、入にする前に測る。game.yaml の値を替えるだけで、計算は変えない。読むだけ。

- 腕: --arm off（今の main と同じ）・on（MK-60 だけ入）
- 数える物（どちらの腕も同じ数え方。grp は計画経済 planned とほか other、期間は 1〜60・61〜120・121〜180・181〜300・
  301〜）:
  - 足りない食料の島×財×ターン（買えなかった量から売れ残りを引いても、売りの量の 2% を超える。値段が合わずに売りも買いも
    残っただけの物は入れない）と、その足りない割合（買えなかった量から売れ残りを引いた量 ÷ 欲しかった量）の和、売りが 1 つも
    ない島×財×ターン
  - 足りない市場で、売れ残りが取り分で止まった家計の買えた分だけだった作り手（MK-54 の見方。切でも数えるだけ）の施設×ターンと、
    そのうち次のターンの操業目標を上げなかった物（W-393 の形）、もう全力（稼働率か操業目標が 100%）の物、上げなかった
    物のうち売れ行きのほかのわけ（原料・電力・人手・お金など）で動けなかった物
  - 穀物が買いたい量の 15% 以上足りない島×ターン、食べられた割合が 0.95 未満の島×ターン、飢えで亡くなった人
  - 食料を作る施設の施設×ターンと稼働率の和、原料待ちと割高の施設×ターン、民営の参入・建て増し・倒産・閉鎖、設備を
    増やす合図（売り逃した割合）の和
  - 食料の財ごとの産出と、傷んで捨てた量、最後の値段の初めの値段に対する比、初めの値段の 4 倍・10 倍を超えた島×ターン
  - 実質の産出（measure の output.real と同じ）と実質 GDP（島の GDP ÷ 物価指数 × 100）、最後の 50 ターンの平均の実質
    GDP、最後のターンの人口・物価指数（島の平均）
  - 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）

  - 民営の食品工場の利益の和と赤字の施設×ターン（実質。ネオンの見直し #10057 で並べると決めた）、絞ったまま作っている作り手
    （操業目標が全力の 1 割以下で、停まってはいないのに、買いたい量が売れた量の 2 倍を超える。はじめの不具合の形）の施設×ターン
  - 食品工場（建った物）が 1 つも無い島×ターン・最後のターンの島の数と、そこでの加工食品の足りない割合の和（形を選んだ回しで、
    標準の計画の世界の加工食品の不足の増えの半分がここから出ていた。ネオンの見直し #10125 の立ち止まる条件の 1 つ）

    python w393_form_probe.py --arm off|on --scenario plan --seed 41 --turns 500 --name w393f-on-full-plan-s41
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate, stops
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as mk
from hakoniwa_core.state import OWNER_PRIVATE

SWITCH = "market.food_share_sold_out"
ARMS = {"off": False, "on": True}
SHORT = 0.02  # 買えなかった量が売りの量のこの割合を超えれば「足りない」
GRAIN = "grain"
GRAIN_SHORT = 0.15  # 穀物が買いたい量のこの割合以上足りない
HIGH = (4, 10)  # 初めの値段のこの倍を超えた食料
EVENTS = (
    "private_entry",  # 民営の参入
    "private_entry_small",  # 小さく建てる参入（FM-85）
    "private_growth",  # 小さく建てた施設の建て増し（FM-85）
    "grade_started",  # 段の工事（設備投資 FM-49 の建て増し・命令の拡張）
    "facility_bankrupt",
    "facility_closed",
    "facility_closing",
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


class ShareLeft:
    """売れ残りが、取り分で止まった家計が買えた分だけだったとみた財（MK-54 の held_back_buys_leftover の答え）を、
    島ごとに控える。どちらの腕も希望価格の見直しで同じ関数を呼ぶので、数えるだけ。"""

    def __init__(self) -> None:
        self.goods: dict[int, set[str]] = {}
        self._calls: list[bool] = []

    def install(self) -> None:
        judge, update = mk.held_back_buys_leftover, mk.Market._update_prices

        def held_back_buys_leftover(*args):
            answer = judge(*args)
            self._calls.append(answer)
            return answer

        def update_prices(market, island, ctx, books, results):
            self._calls.clear()
            done = update(market, island, ctx, books, results)
            # _update_prices は、約定の結果の財を名前の順に 1 度ずつ見る
            if len(self._calls) != len(results):
                raise RuntimeError(f"見方の数 {len(self._calls)} と財の数 {len(results)} が合わない")
            self.goods[island.id] = {g for g, yes in zip(sorted(results), self._calls, strict=True) if yes}
            return done

        mk.held_back_buys_leftover = held_back_buys_leftover
        mk.Market._update_prices = update_prices


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on と --name が要る")
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": [SWITCH, ARMS[arm]],
        "turns": 0,
        "short": {},  # "good|period|grp" → 足りない島×ターン
        "depth": {},  # 同じ島×ターンの、足りない割合の和
        "short_share": {},  # 同じうち、取り分で止まった家計が買えた分だけ残った物
        "no_offer": {},  # "good|period|grp" → 欲しい人がいるのに、売りが 1 つもない島×ターン
        "blind": {},  # "good|period|grp" → 足りない市場で、売れ残りが取り分で止まった家計の買えた分だけの作り手の施設×ターン
        "blind_still": {},  # 同じうち、次のターンの操業目標が上がらなかった物（W-393 の形）
        "blind_full": {},  # 同じうち、稼働率か次のターンの操業目標がもう全力の物（上げようがない）
        "blind_stuck": {},  # 上がらなかった物のうち、売れ行きのほかのわけ（原料・電力・人手など）で動けなかった物
        "grain_short": {},  # "period|grp" → 穀物が 15% 以上足りない島×ターン
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "fac_turns": {},  # "kind|grp|period" → 食料を作る施設の施設×ターン（建った物）
        "fac_rate": {},  # "kind|grp|period" → 稼働率の和
        "fac_input": {},  # "kind|grp|period|status" → 原料待ち・割高の施設×ターン
        "events": {},  # "event|kind|grp|period" → 参入・倒産・閉鎖・建て増し（全部の施設）
        "missed": {},  # "kind|grp|period" → 食料を作る施設の、売り逃した割合（建て増しの合図。全力の 1000 分の 1）の和
        "food_profit": {},  # "grp|period" → 民営の食品工場の利益の和（物価で割った実質）
        "food_months": {},  # "grp|period" → 同じ施設×ターン
        "food_loss": {},  # "grp|period" → 同じうち、赤字の施設×ターン
        "choked": {},  # "good|period|grp" → 絞ったまま作っている作り手（はじめの不具合の形）の施設×ターン
        "no_factory": {},  # "grp|period" → 食品工場（建った物）が 1 つも無い島×ターン
        "no_factory_lack": {},  # 同じ島×ターンの、加工食品の足りない割合の和（売りが 1 つも無いターンは 1）
        "no_factory_end": {},  # "grp" → 最後のターンに、食品工場（建った物）が 1 つも無い島の数
        "starved_by": {},  # "grp|period" → 飢えで亡くなった人
        "food_production": {},  # "good|period" → 産出の和
        "food_spoiled": {},  # "good|period" → 傷んで捨てた量の和
        "high": {},  # "倍|good|period" → 初めの値段のこの倍を超えた島×ターン
        "price_ratio_end": {},  # good → 最後のターンの値段 ÷ 初めの値段（島の中央値）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "log_kinds": {},  # ログの種類 → 数
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    ref = Unmet(mk)
    ref.install()
    share = ShareLeft()
    share.install()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        set_switch(game.config.raw, SWITCH, ARMS[arm])
        if not mk.food_unmet_signal_on(game.config):
            raise RuntimeError("market.food_unmet_signal が切では、MK-60 は効かない")
        defs, config = game.defs, game.config
        foods = sorted(g for g, d in defs.goods.items() if "food" in d)
        food_goods = set(foods)
        run = game.engine.run_turn

        def run_turn(world):
            ref.new_turn()
            share.goods.clear()
            report = run(world)
            p = period(world.turn)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            out["no_factory_end"] = {}  # 毎ターン数え直し、最後のターンの数が残る
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                ref.island(island, key, start, food_goods)
                s = island.stats
                recs = {r.good: r for r in island.markets if r.good in food_goods}
                level = float(s.get("cpi", 0) or 0)
                books = {b.facility: b.items for b in island.books}
                left = share.goods.get(i, set())
                short = set()
                none = not any(f.built and f.kind == "food_factory" for f in island.facilities)
                if none:
                    add(out["no_factory"], key, 1)
                    add(out["no_factory_end"], grp, 1)
                for g, r in recs.items():
                    unmet = mk.unmet_demand(island, config, r)
                    lack = unmet - max(0, r.supply - r.volume)
                    if none and g == "food" and unmet > 0:
                        part = 1.0 if r.supply <= 0 else lack / (unmet + r.volume) if lack > SHORT * r.supply else 0.0
                        add(out["no_factory_lack"], key, part)
                    if r.supply <= 0 < unmet:
                        add(out["no_offer"], f"{g}|{p}|{grp}", 1)
                    elif lack > SHORT * r.supply:
                        short.add(g)
                        add(out["short"], f"{g}|{p}|{grp}", 1)
                        add(out["depth"], f"{g}|{p}|{grp}", lack / (unmet + r.volume))
                        if g in left:
                            add(out["short_share"], f"{g}|{p}|{grp}", 1)
                    for times in HIGH:
                        if start.get(g) and r.price > times * start[g]:
                            add(out["high"], f"{times}|{g}|{p}", 1)
                    if g == GRAIN and lack >= max(1, GRAIN_SHORT * (unmet + r.volume)):
                        add(out["grain_short"], f"{p}|{grp}", 1)
                for f in island.facilities:
                    if not f.built:
                        continue
                    made = [x for x, q in fac.outputs_of(defs, f).items() if q and x in food_goods]
                    if not made:
                        continue
                    k3 = f"{f.kind}|{key}"
                    add(out["fac_turns"], k3, 1)
                    add(out["fac_rate"], k3, f.operating_rate)
                    if f.owner == OWNER_PRIVATE:
                        add(out["missed"], k3, (f.economy.get(mk.MISSED) or [0])[-1])
                        if f.kind == "food_factory" and level:
                            profit = books.get(f.id, {}).get("profit", 0)
                            add(out["food_profit"], key, profit * 100.0 / level)
                            add(out["food_months"], key, 1)
                            add(out["food_loss"], key, 1 if profit < 0 else 0)
                    status = f.status or ""
                    if status.startswith(("input:", "input_price:")):
                        add(out["fac_input"], f"{k3}|{status}", 1)
                    goal = f.economy.get("target", fac.FULL)
                    for g in made:
                        r = recs.get(g)
                        if r is not None and 0 < goal <= fac.FULL // 10 and r.demand > 2 * max(1, r.volume):
                            add(out["choked"], f"{g}|{p}|{grp}", 1)
                        offered, sold, priced_out = f.economy.get("sales", {}).get(g, (0, 0, 0))
                        if g in short and g in left and offered > sold and not priced_out:
                            kb = f"{g}|{p}|{grp}"
                            add(out["blind"], kb, 1)
                            if goal <= f.operating_rate < fac.FULL:
                                add(out["blind_still"], kb, 1)
                                if stops.split(status)[0] not in (stops.NONE, stops.TARGET):
                                    add(out["blind_stuck"], kb, 1)
                            if fac.FULL in (goal, f.operating_rate):
                                add(out["blind_full"], kb, 1)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    args = entry.args or {}
                    if entry.kind in EVENTS:
                        add(out["events"], f"{entry.kind}|{args.get('facility', '?')}|{key}", 1)
                    elif entry.kind == "goods_spoiled" and args.get("good") in food_goods:
                        add(out["food_spoiled"], f"{args['good']}|{p}", float(args.get("amount", 0)))
                ratio = s.get("food.ratio")
                if ratio is not None and ratio < 0.95:
                    add(out["underfed"], key, 1)
                for good in foods:
                    add(out["food_production"], f"{good}|{p}", s.get(f"production.{good}", 0) or 0)
                add(out["real_output"], key, gate.real_output(s, start))
                dead = int(s.get("population.starved", 0) or 0)
                out["starved"] += dead
                add(out["starved_by"], key, dead)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            ratios: dict[str, list] = {}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                start = prices0.get(island.id, {})
                for good in foods:
                    now = island.economy.prices.get(good)
                    if now and start.get(good):
                        ratios.setdefault(good, []).append(now / start[good])
            out["price_ratio_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items() if v}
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
    with open(f"{name}.w393f.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w393f.json"]
    print(
        "simulate の戻り値",
        code,
        arm,
        json.dumps({k: out[k] for k in ("starved", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
