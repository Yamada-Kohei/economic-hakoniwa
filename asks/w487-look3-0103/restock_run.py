"""圏の値段が上がった時も商社が仕入れ直しの値から売る形（FX-139 `trade.ask_at_restock`、台帳 W-487）と、閉鎖に入った
施設の持ち主が取りやめる形（FM-109 `firms.reopen_closing`、台帳 W-488）を、2 つとも切と、2 つとも入で比べる。
計算は変えず、game.yaml の値を替えるだけ。

腕:
- off: 版の既定のまま（2 つとも切）
- set: 2 つとも入

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.set.json（"組" は planned / other、"期間" は w444 と同じ）:
- fuel: "組|期間" → [建った火力の施設×ターン, そのうち燃料が無いか高くて買えず、稼働が 5 割に届かない施設×ターン]
- dark: "組|期間" → [島×ターン, 電気の足りない割合（power.shortage）の和, 5% を超えた島×ターン, 20% を超えた島×ターン]
- closing: 採算で閉鎖に入った施設 [ターン, 島, 施設, 種類, わけ（idle 動かない・loss 赤字・worn 傷み）, 組]
- kept: 持ち主が閉鎖を取りやめた施設 [ターン, 島, 施設, 種類, 組]
- made: 島 → その島で作った事のある財
- prices: "財|組|期間" → [島×ターン, 実質の値段（値段 ÷ 物価の高さ）の和]（石炭・原油・燃料と家計の買う財）
- trader: "組|期間" → [商社×ターン, 在庫の帳簿の値 ÷ 島の年の GDP の和, 扱った重さの和,
  その月に手元に残ったお金（economy["ebitda"] の終わり）÷ 島の年の GDP の和, それがマイナスの商社×ターン]
- export: "財|組|期間" → [商社が圏へ売る向きの月, そのうち圏の買いが足りない月, 売った量]（石炭・原油）
- import: "財|組|期間" → [商社が圏から買う向きの月, 買った量]（石炭・原油・燃料・化学品）
- unfilled: "財|組|期間" → [買いたい人のいた島×ターン, 家計の買えなかった割合の和, 本当の品不足の割合の和,
  家計の本当の品不足の割合の和]。割合はどれも「買いたい量」に対する物。「本当の品不足」は、指値が約定の値段に
  届いていたのに物が無くて買えなかった分と、売りが無くて注文に出さなかった分（市場の記録の買い手の別の 3 つ目と
  4 つ目。W-346・W-374）。値段が高くて買わなかった分は入らない
- retail: "組|期間" → [小売りを買いたい人のいた島×ターン, 小売りの足りなかった割合の和]
- after: 持ち主が閉鎖を取りやめた施設の、その後 24 か月 [ターン, 島, 施設, 種類, 組, また閉鎖に入ったターン, 倒産したターン]

    python restock_run.py --arm set --scenario plan --seed 271 --turns 500 --name w487j-set-full-plan-s271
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
from hakoniwa_core.modules.market import GROUP_HOUSEHOLD
from hakoniwa_core.trade import traders

import w444_planned_probe as probe

SWITCHES = ("trade.ask_at_restock", "firms.reopen_closing")
ARMS = {"off": (False, False), "set": (True, True)}
HOME = ("fish", "meat", "food", "grain", "clothing", "consumer_goods", "automobile", "luxury_crop")
PRICED = ("coal", "crude_oil", "fuel", *HOME)
SOLD = ("coal", "crude_oil")
BOUGHT = ("coal", "crude_oil", "fuel", "chemicals")


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm " + "|".join(ARMS) + " が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0, "closing": [], "kept": []}
    out |= {k: {} for k in ("fuel", "dark", "made", "prices", "trader", "export", "import")}
    out |= {"unfilled": {}, "retail": {}, "after": []}
    made: dict[int, set[str]] = {}
    shut: dict[int, dict[int, str]] = {}  # 島 → 閉鎖に入っている施設（id → 持ち主）
    spots: dict[tuple[int, int], tuple[Any, Any]] = {}  # 取りやめた施設の（島, id）→ 場所
    original = simulate.load_game

    def row(table: str, key: str, values: tuple[Any, ...]) -> None:
        cells = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            cells[i] += v

    def look(island: Any, turn: int, defs: Any, config: Any) -> None:
        grp = probe.group(island)
        key = f"{grp}|{probe.period(turn)}"
        s = island.stats
        short = float(s.get("power.shortage", 0) or 0)
        row("dark", key, (1, short, int(short > 0.05), int(short > 0.2)))
        known = made.setdefault(island.id, set())
        known.update(k[11:] for k, v in s.items() if k.startswith("production.") and v)
        level = max(1e-9, price_level(island.economy, config))
        for good in PRICED:
            price = island.economy.prices.get(good)
            if price:
                row("prices", f"{good}|{key}", (1, price / level))
        for record in island.markets:
            groups = record.buyers or {}
            want = sum(g[0] + g[3] for g in groups.values())
            if want <= 0:
                continue
            lack = sum(g[2] + g[3] for g in groups.values())
            home = groups.get(GROUP_HOUSEHOLD) or [0, 0, 0, 0]
            asked = home[0] + home[3]
            missed = (asked - home[1]) / asked if asked > 0 else 0
            true = (home[2] + home[3]) / asked if asked > 0 else 0
            row("unfilled", f"{record.good}|{key}", (1, max(0, missed), lack / want, true))
        finance = island.economy.finance
        want = ((finance.get("demand") or {}).get("retail") or [0])[-1]
        if want > 0:
            lack = ((finance.get("shortages") or {}).get("retail") or [0])[-1]
            row("retail", key, (1, min(1, max(0, lack) / want)))
        for item in out["after"]:
            if item[1] != island.id or item[6] or turn - item[0] > 24 or turn <= item[0]:
                continue
            f = next((f for f in island.facilities if f.id == item[2]), None)
            if f is not None and "closing" in f.economy and item[5] is None:
                item[5] = turn
            spot = spots[island.id, item[2]]
            if any(
                e.kind == "facility_bankrupt"
                and e.args.get("facility") == item[3]
                and (e.args.get("x"), e.args.get("y")) == spot
                for e in island.log
            ):
                item[6] = turn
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
                    out["after"].append([turn, island.id, f.id, f.kind, grp, None, None])
                    spots[island.id, f.id] = (spot.get("x"), spot.get("y"))
        shut[island.id] = here
        year = 12 * float(s.get("gdp", 0) or 0)
        for f in traders.traders_of(island, config):
            goods = traders.goods_of(f)
            held = sum((item.get("held") or [0, 0])[1] for item in goods.values())
            weight = (f.economy["trade"].get("volume") or [0])[-1]
            left = (f.economy.get("ebitda") or [0])[-1]
            share = (held / year, left / year) if year > 0 else (0, 0)
            row("trader", key, (1, share[0], weight, share[1], int(left < 0)))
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
