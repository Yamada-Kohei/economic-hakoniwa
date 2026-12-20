"""MI-70 の切／入の測りの 2 回目（mi70-alu-elec-1220）で、入の輸送船の産出の額が 0.934 倍だったわけを見る、
記録だけの回し。

版・試しの側の形（電子機器だけを海外の商人と同じ値段・同じ上限の量で、減らさず去らずに売りに来させ、民営の見直しと
参入の「島で手に入る財」に数える）・組の引数は 2 回目と同じで、計算は変えない（読むだけ）。最後のターンの状態の
指紋（simulate のまとめの digest）が 2 回目の同じ組と同じかで、同じ世界を回したかを確かめる。

数える物（50 ターンごと × 計画経済の島／ほか。和）:
- 輸送船: 産出、市場の買いたかった量・売りたかった量・売買の量（買い手と売り手の別ごと）、値段 ÷ 初めの値段
- 海運業: 船団の船の数・航海に出ている船の数・市場で買いたい船の数（ships_wanted）、船が足りずに荷を残したターン
- 輸入の額（全部の財の和と、鋼鉄・アルミ・鉄鉱石・ボーキサイト・自動車部品。import.<財> の統計）、運賃の率
- 造船所（輸送船を作る作り方）: 持ち主 × 作り方ごとの施設×ターン・雇った働き手・状態（全力で動けないわけ）
- 部品工場: 持ち主 × 作り方ごとの施設×ターン
- 鋼鉄とアルミの市場: 買いたかった量・売買の量

    python ship_dig_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name sd-on-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, trade
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.trade import merchant
from hakoniwa_core.trade import ships as trade_ships

NEW = "aluminium_automated"
ELECTRONICS = "electronics"
SHIP = "transport_ship"
IMPORTS = ("steel", "aluminium", "iron_ore", "bauxite", "auto_parts")
MARKETS = ("steel", "aluminium")
BIN = 50


def install_supply() -> None:
    """2 回目と同じ試しの側の形（alu_elec_probe.py の install_supply と同じ中身）。"""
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


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    out: dict = {"arm": arm, "args": rest, "turns": 0, "bin": BIN, "v": {}}
    v = out["v"]  # "what|grp|bin" → 和
    prices0: dict[int, dict] = {}

    def load_game(path=None):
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
        run = game.engine.run_turn

        def makes_ships(f) -> bool:
            outputs = defs.facilities[f.kind]["recipes"].get(f.recipe, {}).get("outputs", {})
            return SHIP in outputs

        def run_turn(world):
            report = run(world)
            t = world.turn
            b = f"{(t - 1) // BIN * BIN + 1:03d}"
            out["turns"] += 1
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                k = f"{grp}|{b}"
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                s = island.stats
                add(v, f"island_turns|{k}", 1)
                add(v, f"ship_prod|{k}", float(s.get(f"production.{SHIP}", 0) or 0))
                add(v, f"rate|{k}", float(s.get("freight.ship_rate", 0) or 0))
                total = 0.0
                for key, val in s.items():
                    if key.startswith("import.") and val:
                        total += float(val)
                add(v, f"imports|{k}", total)
                for g in IMPORTS:
                    add(v, f"import.{g}|{k}", float(s.get(f"import.{g}", 0) or 0))
                for m in island.markets:
                    if m.good == SHIP:
                        add(v, f"ship_demand|{k}", m.demand)
                        add(v, f"ship_supply|{k}", m.supply)
                        add(v, f"ship_volume|{k}", m.volume)
                        start = prices0[i].get(SHIP)
                        if start and m.price:
                            add(v, f"ship_price_ratio|{k}", m.price / start)
                            add(v, f"ship_price_n|{k}", 1)
                        for side, groups in (("buy", m.buyers), ("sell", m.sellers)):
                            for gname, (asked, done) in (groups or {}).items():
                                add(v, f"ship_{side}_asked.{gname}|{k}", asked)
                                add(v, f"ship_{side}_done.{gname}|{k}", done)
                    elif m.good in MARKETS:
                        add(v, f"{m.good}_demand|{k}", m.demand)
                        add(v, f"{m.good}_volume|{k}", m.volume)
                f = trade.shipping_of(island, config)
                if f is not None:
                    add(v, f"fleet|{k}", trade_ships.fleet(f))
                    add(v, f"busy|{k}", trade_ships.busy(f))
                    add(v, f"wanted|{k}", trade_ships.ships_wanted(config, f, t))
                    short = f.economy.get("ships_short", [])
                    if short and short[-1]:
                        add(v, f"ships_short_turns|{k}", 1)
                for x in island.facilities:
                    if not x.built or not fac.on_map(x):
                        continue
                    if x.kind == "shipyard" and makes_ships(x):
                        add(v, f"yard|{x.owner}|{x.recipe}|{k}", 1)
                        add(v, f"yard_workers|{x.owner}|{x.recipe}|{k}", x.workers)
                        why = (x.status or "full").split(":")[0]
                        add(v, f"yard_status|{x.owner}|{why}|{k}", 1)
                    elif x.kind == "auto_parts_plant":
                        add(v, f"parts|{x.owner}|{x.recipe}|{k}", 1)
            return report

        game.engine.run_turn = run_turn
        return game

    install_supply()
    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.ship.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, "ターン", out["turns"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.ship.json") else 1


from hakoniwa_core.turn import Engine  # noqa: E402  （alu_elec_probe.py と同じ読み込み）

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
