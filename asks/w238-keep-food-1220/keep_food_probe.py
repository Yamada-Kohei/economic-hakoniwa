"""株担保の返済で食べ物の額を残す（BK-58、loans.pledge_keep_food）と、お金が足りなければ安い食料へ替える（MK-55、
household.food_within_budget）の切／入の測り。台本が game.yaml の 2 つの値を切り替える（版は同じ。入は両方を入）。
simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は変えない）:
- 層ごと（資本家階級 owners・一般 general・失業 jobless・技術者 engineers）の、食べきれなかった島×ターン
  （layer.<層>.food < 0.99）と、そのうち買えなかったわけが「お金」（food_short == money）の物、飢えで亡くなった人
- 飢えで亡くなった人の合計、株担保の返済で残した額（loans.pledge_food_kept）、貸し倒れの額（loans.write_off）
- 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数（島の平均）

    python keep_food_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name kf-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

LAYERS = ("owners", "general", "jobless", "engineers")


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "short": {},  # 層 → 食べきれなかった島×ターン
        "money": {},  # 層 → そのうち買えなかったわけがお金
        "starved_by": {},  # 層 → 飢えで亡くなった人
        "starved": 0,
        "pledge_food_kept": 0,
        "write_off": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["loans"]["pledge_keep_food"] = on
        game.config.raw["household"]["food_within_budget"] = on
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                households = island.economy.households
                for layer in LAYERS:
                    h = households.get(layer)
                    if h is None or h.get("persons", 0) <= 0:
                        continue
                    fed = s.get(f"layer.{layer}.food")
                    if fed is not None and fed < 0.99:
                        add(out["short"], layer, 1)
                        if h.get("food_short") == "money":
                            add(out["money"], layer, 1)
                    add(out["starved_by"], layer, int(s.get(f"layer.{layer}.starved", 0) or 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                out["pledge_food_kept"] += int(s.get("loans.pledge_food_kept", 0) or 0)
                out["write_off"] += int(s.get("loans.write_off", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.keep.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps({k: out[k] for k in ("money", "starved")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.keep.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
