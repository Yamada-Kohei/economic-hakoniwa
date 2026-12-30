"""w440-site2: 民営の施設を建てる場所を、運賃の安さでなく見込みの利益率で選ぶ切り替え FM-100 `firms.site_by_return`
（台帳 W-440）と、参入の下見もその場所で見る切り替え FM-93 `firms.entry_at_site`（台帳 W-408）を、入にする前に測る。
どちらも既定は切。game.yaml の値を替えるだけで、計算は変えない。

- 腕: --arm off（今の main と同じ）・on（2 つとも入。判定する形）・site（FM-100 だけ入。記録だけ）
- 数える物（どちらの腕も同じ数え方。grp は計画経済 planned とほか other、期間は 1〜60・61〜120・121〜180・181〜300・301〜）:
  - blocks: 民営の参入が止まったわけ（場所の採算が合わない unprofitable_site など）の、施設の種類ごとの島×ターン
  - sites: 民営で新しく建った施設の、建ったマスの生産性・肥沃度・運賃の率の和と数（種類ごと）
  - short・depth・no_offer: 食料（魚・肉・加工食品・穀物など）が足りない島×財×ターンと、足りない割合の和、売りが 1 つもない物
    （足りない分は買えなかった量 − 売れ残り、売りの 2% を超える物だけ。w393-form-1228 と同じ）
  - goods_depth: 全部の財の、同じ見方の足りない割合の和（財ごと）
  - underfed: 食べられた割合が 0.95 未満の島×ターン、starved: 飢えで亡くなった人
  - power: 電気の買いたい量がある島×ターン・売りが買いたい量の 97% 未満の島×ターン（停電。w364 の測りと同じ）・農場と牧場と
    水力の施設×ターンと、その生産性の和
  - jobless: 失業率 20% 超えの島×ターンと失業率の和
  - events: 参入・建て増し・倒産・閉鎖（種類ごと）、fac_turns: 建った施設の施設×ターン（種類ごと）
  - leave: 倒産と閉鎖の始めの、数と生産性の和。施設の種類ごと・新旧ごと（young: 民営の参入で建ててから 48 ターンの内、grown: 参入で
    建ててから 48 ターンより後、given: 測りの初めからあるか、参入でなく建った物）。同じ町のマスに並ぶ店は、そのマスの一番新しい店で見る
  - 実質 GDP・人口・物価（最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数の島の平均）

    python w440_site_probe.py --arm off|on|site --scenario plan --seed 62 --turns 500 --name w440b-on-full-plan-s62
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature, simulate
from hakoniwa_core.economy import freight, productivity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import firms
from hakoniwa_core.modules import market as mk
from hakoniwa_core.state import OWNER_PRIVATE

SWITCHES = ("firms.site_by_return", "firms.entry_at_site")
ARMS = {"off": (False, False), "on": (True, True), "site": (True, False)}
SHORT = 0.02  # 買えなかった量が売りの量のこの割合を超えれば「足りない」
POWER_SHORT = 0.97  # 売りが買いたい量のこの割合を下回れば停電（w364 の測りと同じ）
QUALITY = ("farm", "ranch", "fishing_port", "lumber_camp", "hydro_power_plant", "food_factory")
EVENTS = (
    "private_entry",
    "private_entry_small",
    "private_growth",
    "grade_started",
    "facility_bankrupt",
    "facility_closed",
    "facility_closing",
)
YOUNG = 48  # 建ててからこのターン数の内の倒産は「すぐ倒れた」
PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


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


def group(island: Any) -> str:
    return "planned" if island.regime.get("economy") == "planned" else "other"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on|site と --name が要る")
    began = time.time()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": dict(zip(SWITCHES, ARMS[arm], strict=True)),
        "turns": 0,
        "blocks": {},  # "わけ|種類|grp|period" → 島×ターン
        "sites": {},  # "種類|grp|period" → [建った数, 生産性の和, 肥沃度の和, 運賃の率の和]
        "short": {},  # "good|grp|period" → 足りない島×ターン
        "depth": {},  # 同じ島×ターンの、足りない割合の和（売りが 1 つも無い物は 1）
        "no_offer": {},  # "good|grp|period" → 欲しい人がいるのに、売りが 1 つもない島×ターン
        "goods_depth": {},  # "good|grp" → 全部の財の、同じ見方の足りない割合の和（121 ターン目から）
        "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        "starved": 0,
        "power": {},  # "grp|period" → {cells, short}
        "quality": {},  # "種類|grp|period" → [施設×ターン, 生産性の和]
        "jobless": {},  # "grp|period" → [島×ターン, 失業率 20% 超え, 失業率の和]
        "events": {},  # "event|kind|grp|period"
        "fac_turns": {},  # "kind|grp|period" → 建った施設の施設×ターン
        "leave": {},  # "event|種類|grp|young・grown・given" → [倒産か閉鎖の始めの数, 生産性の和]
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "log_kinds": {},
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "seconds": 0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    born: dict[int, dict[tuple, int]] = {}  # 島 → (種類, x, y) → 民営の参入で工事を始めたターン
    before: dict[int, dict[tuple, int]] = {}  # 島 → (種類, x, y) → 前のターンの生産性

    original_try = firms.EntryExit._try_enter

    def try_enter(self, island, ctx, blocks, *more, **named):
        had = len(blocks)
        done = original_try(self, island, ctx, blocks, *more, **named)
        tail = f"{group(island)}|{period(ctx.turn)}"
        for _, kind, reason, _ in blocks[had:]:
            add(out["blocks"], f"{reason}|{kind}|{tail}", 1)
        return done

    firms.EntryExit._try_enter = try_enter
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for name_, value in zip(SWITCHES, ARMS[arm], strict=True):
            set_switch(game.config.raw, name_, value)
        defs, config = game.defs, game.config
        foods = {g for g, d in defs.goods.items() if "food" in d}
        power = config.get("power.good")
        run = game.engine.run_turn

        def look(island: Any, turn: int) -> tuple[float, int, float]:
            grp, p = group(island), period(turn)
            key = f"{grp}|{p}"
            if island.id not in prices0:
                prices0[island.id] = initial_prices(defs, config, island.resources)
            s = island.stats
            for r in island.markets:
                if r.good == power:
                    row = out["power"].setdefault(key, {"cells": 0, "short": 0})
                    if r.demand > 0:
                        row["cells"] += 1
                        row["short"] += r.supply < r.demand * POWER_SHORT
                    continue
                unmet = mk.unmet_demand(island, config, r)
                lack = unmet - max(0, r.supply - r.volume)
                if r.supply <= 0 < unmet:
                    part = 1.0
                elif lack > SHORT * r.supply:
                    part = lack / (unmet + r.volume)
                else:
                    continue
                if turn > 120:
                    add(out["goods_depth"], f"{r.good}|{grp}", part)
                if r.good in foods:
                    add(out["depth"], f"{r.good}|{key}", part)
                    add(out["short"] if r.supply > 0 else out["no_offer"], f"{r.good}|{key}", 1)
            for f in island.facilities:
                if not f.built:
                    continue
                add(out["fac_turns"], f"{f.kind}|{key}", 1)
                if f.kind in QUALITY and f.owner == OWNER_PRIVATE:
                    row = out["quality"].setdefault(f"{f.kind}|{key}", [0, 0])
                    row[0] += 1
                    row[1] += f.economy.get("productivity", fac.FULL)
            entered, was = born.setdefault(island.id, {}), before.get(island.id, {})
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
                args = entry.args or {}
                if entry.kind not in EVENTS:
                    continue
                kind = args.get("facility", "?")
                add(out["events"], f"{entry.kind}|{kind}|{key}", 1)
                spot = (kind, args.get("x"), args.get("y"))
                if entry.kind in ("private_entry", "private_entry_small"):
                    entered[spot] = turn
                elif entry.kind in ("facility_bankrupt", "facility_closing"):
                    age = "given" if spot not in entered else "young" if turn - entered[spot] <= YOUNG else "grown"
                    row = out["leave"].setdefault(f"{entry.kind}|{kind}|{grp}|{age}", [0, 0])
                    row[0] += 1
                    row[1] += was.get(spot, fac.FULL)
                if entry.kind == "private_entry" and "x" in args and kind in defs.facilities:
                    f = next((f for f in island.facilities if f.kind == kind and (f.x, f.y) == (args["x"], args["y"])), None)
                    if f is None:
                        continue
                    recipe = fac.recipe_of(defs, f)
                    row = out["sites"].setdefault(f"{kind}|{key}", [0, 0, 0, 0])
                    row[0] += 1
                    row[1] += productivity.productivity(island, defs, config, recipe, f.x, f.y)
                    row[2] += nature.fertility(island.tile(f.x, f.y))
                    row[3] += int(freight.candidate_rates(island, defs, config, kind, f.recipe, [(f.x, f.y)])[(f.x, f.y)])
            now = {(f.kind, *fac.position(f)): f.economy.get("productivity", fac.FULL) for f in island.facilities if fac.located(f)}
            before[island.id] = now
            for spot in [k for k in entered if k not in now]:  # 無くなった施設。同じマスに参入でない物が建つかもしれない
                del entered[spot]
            ratio = s.get("food.ratio")
            if ratio is not None and ratio < 0.95:
                add(out["underfed"], key, 1)
            out["starved"] += int(s.get("population.starved", 0) or 0)
            idle = float(s.get("unemployment", 0) or 0)
            row = out["jobless"].setdefault(key, [0, 0, 0.0])
            row[0] += 1
            row[1] += idle > 0.2
            row[2] += idle
            cpi = float(s.get("cpi", 0) or 0)
            real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            add(out["real_gdp_by"], key, real)
            return real, sum(tile.population for tile in island.tiles), cpi

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            seen = [look(i, world.turn) for i in world.islands.values() if i.has_economy]
            gdp_history.append(sum(r for r, _, _ in seen))
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(sum(n for _, n, _ in seen))
            cpis = [c for _, _, c in seen if c]
            out["cpi_mean"] = sum(cpis) / len(cpis) if cpis else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["seconds"] = round(time.time() - began)
    with open(f"{name}.w440.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w440.json"]
    print("simulate の戻り値", code, arm, out["turns"], "ターン", out["seconds"], "秒 人口", out["population"], "飢え", out["starved"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
