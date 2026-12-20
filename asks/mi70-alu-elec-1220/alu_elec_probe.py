"""造船所と自動車部品工場のアルミ版の自動化（automation.aluminium_versions、MI-70。公開世界の掲示板 t/25 #154）の
切／入の測りの 2 回目: 電子機器が手に入る測りの世界。

1 回目（mi70-alu-auto-1220）は、32 本とも電子機器が一度も作られず（標準の計画と NPC ユーザーだけの世界では、
電子機器を使うのは軍の物と追加の作り方だけで、買い手も工場も現れない）、自動化はどちらの作り方も使われず、切と入が
どの数も同じだった。この 2 回目は、試しの側だけで電子機器が手に入る世界にする（切と入に同じ。ゲームの計算は変えない）:

- 電子機器だけは、海外の商人と同じ値段（初めの値段 × foreign_merchant.multiplier × 島の物価）で、1 ターンに商人の
  上限と同じ量（電子機器を作る作り方の一番多い全力の産出。封鎖の分は減らす）まで、減らさず去らずに売りに来る
  （trade.merchant.offers に足す。商人のほかの品目は今のまま 120 ターンから減って 240 で去る）
- 民営の作り方の見直しと参入の「島で手に入る財」（EntryExit._supplied）に電子機器を足す（商人の財は減らし
  始めた後は数えない決まりなので、足さないと 121 ターンからの見直しで電子機器を選べない）

切 = 今のまま（電子機器で自動化する作り方は鋼鉄版の automated だけ）、入 = 造船所と部品工場に、アルミ版を
電子機器で自動化した作り方 aluminium_automated を足す。作り方は定義を読み込むときに入る（requires_setting）
ので、台本が game.yaml の値を読み込みの前に切り替える（版は同じ）。simulate を --gate --out つきで回し、毎ターン
数える（読むだけで、計算は変えない）:
- 2 施設（造船所のうち輸送船を作る作り方と、部品工場）の作り方 × 持ち主 × 計画経済／ほか × 期間ごとの施設×ターン、
  雇った働き手、電子機器のわけで全力で動けない施設×ターン（状態に electronics を含む）
- 2 施設の作り方の替え（前のターンの作り方 → このターンの作り方、持ち主・期間ごと）
- 電子機器で自動化した作り方（automated・aluminium_automated）の施設×ターンを、自動化のある全部の施設で
  （施設の種類 × 作り方 × 持ち主 × 計画経済／ほか × 期間）
- 輸送船と自動車部品と電子機器の産出を島の初めの値段で数えた額（計画経済／ほか・期間ごと）
- 電子機器の市場: 買いたかった量・売買の量、買いたい量の 9 割に売買が届かなかった島×ターン
- 失業率（島×ターンの平均）、倒産と撤退の数（2 施設と全部、計画経済／ほか・期間ごと）
- 実質の産出（measure の output.real と同じ）を計画経済／ほか・期間ごとと財ごと・期間ごと、実質 GDP（島の GDP ÷
  物価指数 × 100 の合計）を期間ごと、最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）
- 最後のターンの電子機器・アルミ・鋼鉄・輸送船・自動車部品の値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）

    python alu_elec_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name ae-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.trade import merchant
from hakoniwa_core.turn import Engine

NEW = "aluminium_automated"
KINDS = ("shipyard", "auto_parts_plant")
MADE = ("transport_ship", "auto_parts")  # 2 施設の作る物（造船所の軍艦などの作り方は数えない）
ELECTRONICS = "electronics"
VALUED = (*MADE, ELECTRONICS)
PRICED = (ELECTRONICS, "aluminium", "steel", *MADE)
LOGS = ("facility_closing", "facility_bankrupt")
SHORT = 0.9  # 電子機器の売買が買いたい量のこの割合に届かなかった島×ターンを数える
AUTOMATED = ("automated", NEW)  # 電子機器で自動化した作り方


def install_supply() -> None:
    """試しの側だけ: 電子機器を、海外の商人と同じ値段で、商人の上限の量まで、減らさず去らずに売りに来させ、
    民営の見直しと参入の「島で手に入る財」に数える（切と入に同じ）。"""
    original = merchant.offers

    def offers(island, defs, config, turn):
        out = [o for o in original(island, defs, config, turn) if o[0] != ELECTRONICS]
        if island.has_economy and ELECTRONICS in defs.goods:
            base = initial_prices(defs, config, merchant.base_resources(island))
            qty = merchant.reach(island, merchant.cap_of(defs, ELECTRONICS))
            price = merchant.scale_price(
                base.get(ELECTRONICS, 1), merchant.multiplier(island, config, turn)
            )
            if qty > 0:
                out.append((ELECTRONICS, qty, price))
        return sorted(out)

    merchant.offers = offers
    supplied = firms_mod.EntryExit._supplied

    def with_electronics(island, ctx):
        return supplied(island, ctx) | {ELECTRONICS}

    firms_mod.EntryExit._supplied = staticmethod(with_electronics)


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str, default: str | None = None) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "recipes": {},  # "kind|recipe|owner|grp|period" → 施設×ターン
        "auto_all": {},  # "kind|recipe|owner|grp|period" → 電子機器で自動化した作り方の施設×ターン（全部の施設）
        "workers": {},  # "kind|recipe|grp|period" → 雇った働き手の和
        "elec_status": {},  # "kind|recipe|grp|period" → 電子機器のわけで全力で動けない施設×ターン
        "switches": {},  # "kind|old>new|owner|period" → 作り方の替え
        "output_value": {},  # "good|grp|period" → 産出 × 初めの値段
        "elec_market": {},  # "demand|grp|period"・"volume|grp|period"・"short|grp|period"
        "unemployment": {},  # "grp|period" → 失業率の和（島×ターン）
        "island_turns": {},  # "grp|period" → 島×ターン
        "failures": {},  # "log|kind|grp|period" → 倒産・撤退の数（kind は施設の種類か all）
        "real_output": {},  # "grp|period" → 実質の産出の和
        "real_output_goods": {},  # "period|good" → 実質の産出の和
        "real_gdp_by": {},  # "grp|period" → 実質 GDP の和
        "price_end": {},  # 財 → 最後のターンの値段 ÷ 初めの値段（市場経済・混合経済の島の中央値）
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    before: dict[tuple[int, int], str] = {}

    def load_game(path=None):
        # 作り方は読み込みで定義に入る（requires_setting）ので、定義を読む前に切り替える
        config = load_config(path or default_config_path())
        config.raw["automation"]["aluminium_versions"] = on
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        assert all((NEW in defs.facilities[k]["recipes"]) == on for k in KINDS)
        run = game.engine.run_turn

        def counted(f) -> bool:
            if f.kind not in KINDS or not f.built or not fac.on_map(f):
                return False
            outputs = defs.facilities[f.kind]["recipes"].get(f.recipe, {}).get("outputs", {})
            return any(g in outputs for g in MADE)

        def run_turn(world):
            report = run(world)
            t = world.turn
            p = period(t)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            ratios: dict[str, list[float]] = {g: [] for g in PRICED}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                start = prices0[i]
                s = island.stats
                add(out["island_turns"], key, 1)
                add(out["unemployment"], key, float(s.get("unemployment", 0) or 0))
                for f in island.facilities:
                    if f.recipe in AUTOMATED and f.built and fac.on_map(f):
                        add(out["auto_all"], f"{f.kind}|{f.recipe}|{f.owner}|{key}", 1)
                    if not counted(f):
                        continue
                    add(out["recipes"], f"{f.kind}|{f.recipe}|{f.owner}|{key}", 1)
                    add(out["workers"], f"{f.kind}|{f.recipe}|{key}", f.workers)
                    if ELECTRONICS in (f.status or ""):
                        add(out["elec_status"], f"{f.kind}|{f.recipe}|{key}", 1)
                    old = before.get((i, f.id))
                    if old is not None and old != f.recipe:
                        add(out["switches"], f"{f.kind}|{old}>{f.recipe}|{f.owner}|{p}", 1)
                    before[(i, f.id)] = f.recipe
                for good in VALUED:
                    made = float(s.get(f"production.{good}", 0) or 0)
                    add(out["output_value"], f"{good}|{key}", made * start.get(good, 0))
                for m in island.markets:
                    if m.good == ELECTRONICS and m.demand > 0:
                        add(out["elec_market"], f"demand|{key}", m.demand)
                        add(out["elec_market"], f"volume|{key}", m.volume)
                        if m.volume < SHORT * m.demand:
                            add(out["elec_market"], f"short|{key}", 1)
                for e in island.log:
                    if e.kind not in LOGS:
                        continue
                    kind = e.args.get("facility", "")
                    add(out["failures"], f"{e.kind}|all|{key}", 1)
                    if kind in KINDS:
                        add(out["failures"], f"{e.kind}|{kind}|{key}", 1)
                add(out["real_output"], key, gate.real_output(s, start))
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        good = k.removeprefix("production.")
                        add(out["real_output_goods"], f"{p}|{good}", v * start.get(good, 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    real = float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    gdp += real
                    add(out["real_gdp_by"], key, real)
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                if grp == "other":
                    for g in PRICED:
                        now = island.economy.prices.get(g)
                        if now and start.get(g):
                            ratios[g].append(now / start[g])
            out["price_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items() if v}
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    install_supply()
    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.alu.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps({k: out[k] for k in ("real_gdp", "population")}, ensure_ascii=False),
    )
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.alu.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
