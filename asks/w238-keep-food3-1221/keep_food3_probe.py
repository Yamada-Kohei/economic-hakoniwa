"""W-238 の残りの 3 回目の測り: 株担保の返済で食べ物の額を残す（BK-58、loans.pledge_keep_food）、お金が足りなければ
安い食料へ替える（MK-55 の 3 版、household.food_within_budget。飢えている層も）、資本家階級は食べ物の額を残して電気代を
払う（LB-50 の 3 版、power.owners_keep_food）の入。台本は 2 回目の keep_food2_probe.py と同じで、game.yaml の 3 つの値を
切り替える（切 = 3 つとも切、入 = 3 つとも入）。simulate を --gate --out つきで回し、毎ターン数える（読むだけで、計算は
変えない）:
- 層ごと（資本家階級 owners・一般 general・失業 jobless・技術者 engineers）の、食べきれなかった島×ターン
  （layer.<層>.food < 0.99）と、そのうち買えなかったわけが「お金」（food_short == money）の物、飢えで亡くなった人
- 飢えで亡くなった人の合計、株担保の返済で残したために払わなかった額（loans.pledge_food_kept。3 版から借り手ごとに
  1 回、配当の後の払いでも払えなかった分だけ）、食べ物の額を残したために電気代から削った額（power.owners_keep_food。
  3 版から削った額。2 版は残す基準の額だった）、貸し倒れの額（loans.write_off）
- 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの人口・物価指数（島の平均）
- 参考（LB-50 は家計の電気を減らす直しなので）: 家計に届いた電気の割合（power.household.<層>。層ごとの島×ターンの
  平均と、層の人数で重みづけた家計全体の平均）、届いた割合が 5 割未満の島×ターン（層ごとと家計全体）、発電が余って
  いるのに払えずに使えなかった割合（power.household_unaffordable）の島×ターンの平均、家計が買った電気の量（島×ターン
  の合計。生産の段の household_bought、1000 分の 1 の単位）

    python keep_food3_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name kf3-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

LAYERS = ("owners", "general", "jobless", "engineers")
DARK = 0.5  # 届いた電気の割合がこれ未満の島×ターンを数える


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
        "power_food_kept": 0,
        "write_off": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        # 参考: 家計の電気
        "power_sum": {},  # 層 → 届いた割合の和（島×ターン）
        "power_n": {},  # 層 → 数えた島×ターン
        "power_dark": {},  # 層 → 届いた割合が DARK 未満の島×ターン
        "power_all_sum": 0.0,  # 層の人数で重みづけた家計全体の届いた割合の和
        "power_all_n": 0,
        "power_all_dark": 0,
        "unaffordable_sum": 0.0,
        "unaffordable_n": 0,
        "power_bought": 0,  # 家計が買った電気の量（島×ターンの合計、1000 分の 1 の単位）
    }
    gdp_history: list[float] = []
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["loans"]["pledge_keep_food"] = on
        game.config.raw["household"]["food_within_budget"] = on
        game.config.raw["power"]["owners_keep_food"] = on
        power_good = game.config.raw["power"]["good"]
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
                weighted = persons_seen = 0.0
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
                    got = s.get(f"power.household.{layer}")
                    if got is not None:
                        got = float(got)
                        add(out["power_sum"], layer, got)
                        add(out["power_n"], layer, 1)
                        if got < DARK:
                            add(out["power_dark"], layer, 1)
                        weighted += got * h["persons"]
                        persons_seen += h["persons"]
                if persons_seen > 0:
                    share = weighted / persons_seen
                    out["power_all_sum"] += share
                    out["power_all_n"] += 1
                    if share < DARK:
                        out["power_all_dark"] += 1
                out["power_bought"] += int(island.scratch.get("household_bought", {}).get(power_good, 0) or 0)
                if "power.household_unaffordable" in s:
                    out["unaffordable_sum"] += float(s["power.household_unaffordable"])
                    out["unaffordable_n"] += 1
                out["starved"] += int(s.get("population.starved", 0) or 0)
                out["pledge_food_kept"] += int(s.get("loans.pledge_food_kept", 0) or 0)
                out["power_food_kept"] += int(s.get("power.owners_keep_food", 0) or 0)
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
