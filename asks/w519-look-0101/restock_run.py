"""商社が仕入れ直しの値から売る形（FX-139）と閉鎖の取りやめ（FM-109）の組に、足りない元手の値打ち
より安く売らない形（FX-144）を足して比べる。計算は変えず、game.yaml の値を替えるだけ。数えは
w487-look-0101 の restock_run.py と同じ形で、<名前>.json・<名前>.w444.json・<名前>.set.json を書く
（その下見の切と組の腕と、同じ種で組にして読む）。

腕:
- scar: 組（FX-139 `trade.ask_at_restock` と FM-109 `firms.reopen_closing`）＋ FX-144
  `trade.ask_at_scarcity`（台帳 W-519）
（off と set も選べる。w487-look-0101 と同じ計算になる）

足した数え（<名前>.set.json）:
- scarce: "財|組|期間" → [元手の足りない印の付いた商社×月, その元手の儲けの割合の和]
- want: "財|わけ|組|期間" → 商社が輸入しようとした月（わけは ok か、注文が止まったわけ）
- blackout: 計画経済でない島の、電気が 3% より多く足りない月ごとに、[ターン, 島, 足りない割合,
  [発電所ごとの [種類, 全力の量, 設備の状態, 動かした割合, わけ, 閉鎖中か]]]

    python restock_run.py --arm scar --scenario plan --seed 321 --turns 500 --name w519k-scar-s321
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import equipment, power_fuel
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.trade import traders

import w444_planned_probe as probe

SWITCHES = ("trade.ask_at_restock", "firms.reopen_closing", "trade.ask_at_scarcity")
ARMS = {"off": (False, False, False), "set": (True, True, False), "scar": (True, True, True)}
HOME = ("fish", "meat", "food", "grain", "clothing", "consumer_goods", "automobile", "luxury_crop")
PRICED = ("coal", "crude_oil", "fuel", *HOME)
SOLD = ("coal", "crude_oil")
BOUGHT = ("coal", "crude_oil", "fuel", "chemicals")


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm " + "|".join(ARMS) + " が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0}
    out |= {"closing": [], "kept": [], "blackout": []}
    tables = ("fuel", "dark", "made", "prices", "trader", "export", "import", "scarce", "want")
    out |= {k: {} for k in tables}
    made: dict[int, set[str]] = {}
    shut: dict[int, dict[int, str]] = {}  # 島 → 閉鎖に入っている施設（id → 持ち主）
    original = simulate.load_game

    def row(table: str, key: str, values: tuple[Any, ...]) -> None:
        cells = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            cells[i] += v

    def plants(island: Any, defs: Any, config: Any) -> list[list[Any]]:
        power = config.get("power.good")
        found = []
        for f in island.facilities:
            made_ = fac.recipe_of(defs, f)["outputs"].get(power) if f.built else None
            if made_:
                shut_ = "closing" in f.economy or "foreclosed" in f.economy
                state = (f.status or "").split(":")[0]
                full = fac.scaled(f, made_)
                rate = f.operating_rate
                found.append([f.kind, full, equipment.condition(f), rate, state, int(shut_)])
        return found

    def look(island: Any, turn: int, defs: Any, config: Any) -> None:
        grp = probe.group(island)
        key = f"{grp}|{probe.period(turn)}"
        s = island.stats
        short = float(s.get("power.shortage", 0) or 0)
        row("dark", key, (1, short, int(short > 0.05), int(short > 0.2)))
        if short > 0.03 and grp == "other":
            out["blackout"].append([turn, island.id, round(short, 3), plants(island, defs, config)])
        known = made.setdefault(island.id, set())
        known.update(k[11:] for k, v in s.items() if k.startswith("production.") and v)
        level = max(1e-9, price_level(island.economy, config))
        for good in PRICED:
            price = island.economy.prices.get(good)
            if price:
                row("prices", f"{good}|{key}", (1, price / level))
        here: dict[int, str] = {}
        was = shut.get(island.id, {})
        rules = config.get("firms")
        for f in island.facilities:
            if not f.built:
                continue
            if power_fuel.is_thermal(defs, f):
                stop = (f.status or "").split(":")[0] in ("input", "input_price")
                row("fuel", key, (1, int(stop and f.operating_rate < fac.FULL // 2)))
            if "closing" in f.economy:
                here[f.id] = f.owner
                if f.economy["closing"] == turn and f.id not in was:
                    if equipment.condition(f) < round(config.get("equipment.scrap") * fac.FULL):
                        why = "worn"
                    elif f.economy.get("idle_turns", 0) >= rules["exit_idle_turns"]:
                        why = "idle"
                    else:
                        why = "loss"
                    out["closing"].append([turn, island.id, f.id, f.kind, why, grp])
            elif f.id in was and f.owner == was[f.id]:
                spot = fac.where(f)
                if any(
                    e.kind == "facility_kept_open"
                    and (e.args.get("x"), e.args.get("y")) == (spot.get("x"), spot.get("y"))
                    for e in island.log
                ):
                    out["kept"].append([turn, island.id, f.id, f.kind, grp])
        shut[island.id] = here
        year = 12 * float(s.get("gdp", 0) or 0)
        for f in traders.traders_of(island, config):
            goods = traders.goods_of(f)
            held = sum((item.get("held") or [0, 0])[1] for item in goods.values())
            weight = (f.economy["trade"].get("volume") or [0])[-1]
            left = (f.economy.get("ebitda") or [0])[-1]
            share = (held / year, left / year) if year > 0 else (0, 0)
            row("trader", key, (1, share[0], weight, share[1], int(left < 0)))
            for good, item in goods.items():
                if item.get("dir") == traders.IMPORT and item.get("m", 0) > 0:
                    row("want", f"{good}|{item.get('why') or 'ok'}|{key}", (1,))
                if item.get("scarce"):
                    row("scarce", f"{good}|{key}", (1, item["scarce"] / 10_000))
            for good in SOLD:
                item = goods.get(good) or {}
                if item.get("dir") == traders.EXPORT:
                    few = int(item.get("why") == traders.WHY_BUYERS)
                    row("export", f"{good}|{key}", (1, few, item.get("x", 0)))
            for good in BOUGHT:
                item = goods.get(good) or {}
                if item.get("dir") == traders.IMPORT:
                    row("import", f"{good}|{key}", (1, item.get("m", 0)))

    def load_game(path=None):
        game = original(path)
        for path_, value in zip(SWITCHES, ARMS[arm], strict=True):
            if game.config.get(path_) is not False:  # 名前の無い版も、ここで止まる
                raise SystemExit(f"{path_} の既定が切でない版")
            probe.set_switch(game.config.raw, path_, value)
        out["switch"] = [bool(game.config.get(p)) for p in SWITCHES]
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.defs, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.set.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("腕", arm, "閉鎖", len(out["closing"]), "取りやめ", len(out["kept"]))
    return code or (0 if os.path.exists(f"{name}.set.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
