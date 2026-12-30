"""次の版の候補で、魚が 1 年ほど売り切れる国が 30 → 78 件（32 組）に増えたわけを、既定を入にした変更を 1 つずつ切にして分ける。
計算は変えず、game.yaml の値を替えるだけ（w456 だけは、直しの 1 行を前の式に戻す）。合否は決めない。

腕（どれも今の main の既定から、書いた物だけを切にする）:
- base: 今の main のまま
- pay: 技術者の賃金の直し 3 つを切（W-435。labor.engineer_pay_cap・labor.engineer_pay_falls・firms.entry_engineer_pay）
- keep: お金が足りずに止まる商社の直し 2 つを切（W-449。trade.trader_keeps_capital・trade.trader_keeps_payments）
- food: 計画経済の国の食べ物の直し 2 つを切（W-444・W-445。trade.plan_import_hold・planning.food_queue）
- w456: 機械の傷んだ農場などの燃料の直しを、前の式（小さいほう）に戻す
- all4: 上の 4 つとも

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を書く。
足した数えは <名前>.fish.json（鍵は "体制|50 ターンごとの期間"）:
- food: "財|体制|期間" → [島×ターン, 実質の値段の和（値段 ÷ 物価の高さ）, 売りに出た量, 買いたい量, 約定, 売りが無くて買いたい人のいる島×ターン]
- wage: [島×ターン, 平均の賃金 ÷ 物価の高さ の和, 技術者の賃金の目安 ÷ 平均の賃金 の和]
- kinds: "種類|体制|期間" → [施設×ターン, 設備の残りの和, 稼働の和, 機械化した施設×ターン]
- closing: "種類|わけ|体制|期間" → 閉じると決めた数（worn = 直す採算が合わないまま傷みきった、idle = 動かない、loss = 赤字続き）
- ports: 漁港の数（0・1・2 以上）ごとの島×ターン

    python fish_run.py --arm pay --scenario plan --seed 1 --turns 500 --name fw-pay-full-plan-s1
"""

from __future__ import annotations

import inspect
import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate

OLD, NEW = "min(share, f.economy.get(FUEL_SHARE, FULL))", "scale(share, f.economy.get(FUEL_SHARE, FULL))"
OFF = {
    "base": (),
    "pay": ("labor.engineer_pay_cap", "labor.engineer_pay_falls", "firms.entry_engineer_pay"),
    "keep": ("trade.trader_keeps_capital", "trade.trader_keeps_payments"),
    "food": ("trade.plan_import_hold", "planning.food_queue"),
    "w456": (),
}
OFF["all4"] = OFF["pay"] + OFF["keep"] + OFF["food"]
FOODS = ("fish", "meat", "food", "grain")
KINDS = ("fishing_port", "ranch", "farm", "food_factory")


def before_w456() -> None:
    """W-456 の 1 行（機械の残り × 燃料の割合）を、前の式（小さいほう）に戻す。"""
    source = inspect.getsource(fac.recipe_of)
    if source.count(NEW) != 1:
        raise SystemExit("W-456 の行が見つからない版")
    exec(compile(source.replace(NEW, OLD), fac.__file__, "exec"), fac.__dict__)


def main(argv: list[str]) -> int:
    import w444_planned_probe as probe
    from hakoniwa_core.economy import engineer_pay, equipment
    from hakoniwa_core.economy.stats import price_level

    arm, argv = probe.take(argv, "--arm")
    if arm not in OFF:
        raise SystemExit("--arm " + "|".join(OFF) + " が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "off": list(OFF[arm]), "turns": 0}
    out |= {t: {} for t in ("food", "wage", "kinds", "closing", "ports")}
    original = simulate.load_game

    def bump(table: str, key: str, values: tuple[float, ...]) -> None:
        row = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def look(island: Any, turn: int, config: Any) -> None:
        when = f"{island.regime.get('economy')}|{(turn - 1) // 50 * 50 + 1}"
        level = max(1e-9, price_level(island.economy, config))
        wage = island.economy.average_wage
        bump("wage", when, (1, wage / level, engineer_pay.reference(island, config) / max(1, wage)))
        for r in island.markets:
            if r.good in FOODS:
                gap = int(r.supply <= 0 < r.demand)
                bump("food", f"{r.good}|{when}", (1, r.price / level, r.supply, r.demand, r.volume, gap))
        ports = 0
        for f in island.facilities:
            if f.kind not in KINDS or not f.built:
                continue
            ports += f.kind == "fishing_port"
            state = (1, equipment.condition(f) / 1000, f.operating_rate / 1000, int(fac.GRADE in f.ext))
            bump("kinds", f"{f.kind}|{when}", state)
            if f.economy.get("closing") == turn:
                rules = config.get("firms")
                if f.economy.get("idle_turns", 0) >= rules["exit_idle_turns"]:
                    why = "idle"
                elif f.economy.get("loss_streak", 0) >= rules["exit_loss_turns"]:
                    why = "loss"
                else:
                    why = "worn"
                bump("closing", f"{f.kind}|{why}|{when}", (1,))
        bump("ports", f"{min(ports, 2)}|{when}", (1,))

    def load_game(path=None):
        game = original(path)
        for path_ in OFF[arm]:
            if game.config.get(path_) is not True:
                raise SystemExit(f"{path_} の既定が入でない版")
            probe.set_switch(game.config.raw, path_, False)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.fish.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("腕", arm, "魚の売りが無い島×ターン", sum(v[5] for k, v in out["food"].items() if k.startswith("fish|")))
    return code or (0 if os.path.exists(f"{name}.fish.json") else 1)


if __name__ == "__main__":
    if "--arm" in sys.argv and sys.argv[sys.argv.index("--arm") + 1] in ("w456", "all4"):
        before_w456()  # ほかの部品が recipe_of を名前で取り込む前に
    sys.exit(main(sys.argv[1:]))
