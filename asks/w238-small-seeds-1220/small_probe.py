"""W-238 の残り（BK-58・MK-55）: 測り w238-keep-food-1220 の small（4 島）で入の物価が上がり実質 GDP が下がった
寄りが、種の揺れかを見る、読むだけの記録（計算は変えない）。切り替えと形は測りの台本 keep_food_probe.py と同じ
（切 = 両方切、入 = loans.pledge_keep_food と household.food_within_budget を両方入。建国の施設の表はそのまま）。

    python small_probe.py --arm on --scenario small --seed 5 --turns 500 --name ks-on-small-s5

書く物: <name>.json（simulate --gate --out）と <name>.small.json:
- 測りの台本と同じ物: 層ごとの食べきれなかった島×ターン（short）とそのうちお金のわけ（money）、層ごとの飢えで
  亡くなった人（starved_by）、飢えで亡くなった人（starved）、株担保の返済で残した額（pledge_food_kept）、
  貸し倒れの額（write_off）、最後の 50 ターンの平均の実質 GDP（real_gdp）、最後のターンの人口・物価指数（島の平均）
- cpi_last50: 最後の 50 ターンの物価指数（島の平均）の平均
- last50: 最後の 50 ターンの、島の和（物価指数・失業率・実質賃金は島の平均）の平均: 実質 GDP・名目 GDP・物価指数・
  預金（money.deposits）・融資の残高（loans）・層ごとの預金・家計の消費（gdp.spend.households）・失業率・
  実質賃金・資本家階級の株担保の借入の残高・人口
- agg: 6 ターンごとと最後のターンの、上の島の和（と、そのターンの残した額・貸し倒れの額）
- islands: 6 ターンごとと最後のターンの島ごとの、物価指数・実質 GDP・預金・融資の残高・資本家階級の預金と株担保の
  借入の残高・穀物・魚・肉・加工食品・衣料の値段（初めの値段との比）
- owners_money: 資本家階級がお金で食べきれなかった島×ターンの [ターン, 島]
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.economy import banks
from hakoniwa_core.economy.prices import initial_prices

LAYERS = ("owners", "general", "jobless", "engineers")
GOODS = ("grain", "fish", "meat", "food", "clothing")
OWNERS_ENTITY = "hh:owners"
STEP = 6
SUMS = ("real_gdp", "gdp", "deposits", "loans", "hh_spend", "pledge", "population") + tuple(
    f"dep_{layer}" for layer in LAYERS
)
MEANS = ("cpi", "unemployment", "wage_real")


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
    final = int(rest[rest.index("--turns") + 1]) if "--turns" in rest else 10  # simulate の既定と同じ
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "short": {},
        "money": {},
        "starved_by": {},
        "starved": 0,
        "pledge_food_kept": 0,
        "write_off": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "cpi_last50": 0.0,
        "last50": {},
        "agg": [],
        "islands": [],
        "owners_money": [],
    }
    gdp_history: list[float] = []
    cpi_history: list[float] = []
    agg_history: list[dict] = []
    prices0: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["loans"]["pledge_keep_food"] = on
        game.config.raw["household"]["food_within_budget"] = on
        defs, config = game.defs, game.config
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            out["turns"] += 1
            agg = {k: 0.0 for k in SUMS + MEANS}
            agg["kept"] = 0
            agg["write_off"] = 0
            n = ncpi = 0
            sample = t % STEP == 0 or t == final
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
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
                            if layer == "owners":
                                out["owners_money"].append([t, island.id])
                    add(out["starved_by"], layer, int(s.get(f"layer.{layer}.starved", 0) or 0))
                out["starved"] += int(s.get("population.starved", 0) or 0)
                kept = int(s.get("loans.pledge_food_kept", 0) or 0)
                write_off = int(s.get("loans.write_off", 0) or 0)
                out["pledge_food_kept"] += kept
                out["write_off"] += write_off
                agg["kept"] += kept
                agg["write_off"] += write_off
                cpi = float(s.get("cpi", 0) or 0)
                real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
                ncpi += 1 if cpi else 0
                pledge = sum(
                    banks.outstanding(island, loan)
                    for loan in banks.loans_by_borrower(island, OWNERS_ENTITY)
                    if loan.purpose == banks.PLEDGE
                )
                pop = sum(tile.population for tile in island.tiles)
                row = {
                    "real_gdp": real,
                    "gdp": float(s.get("gdp", 0) or 0),
                    "deposits": float(s.get("money.deposits", 0) or 0),
                    "loans": float(s.get("loans", 0) or 0),
                    "hh_spend": float(s.get("gdp.spend.households", 0) or 0),
                    "pledge": float(pledge),
                    "population": float(pop),
                    "cpi": cpi,
                    "unemployment": float(s.get("unemployment", 0) or 0),
                    "wage_real": float(s.get("wage.real", 0) or 0),
                }
                for layer in LAYERS:
                    row[f"dep_{layer}"] = float(s.get(f"layer.{layer}.deposits", 0) or 0)
                for k in SUMS + MEANS:
                    agg[k] += row[k]
                n += 1
                if sample:
                    start = prices0[island.id]
                    prices = island.economy.prices
                    out["islands"].append(
                        {
                            "t": t,
                            "i": island.id,
                            "cpi": round(cpi, 3),
                            "real_gdp": round(real),
                            "deposits": round(row["deposits"]),
                            "loans": round(row["loans"]),
                            "dep_owners": round(row["dep_owners"]),
                            "pledge": round(row["pledge"]),
                            "price": {
                                g: round(prices[g] / start[g], 4)
                                for g in GOODS
                                if prices.get(g) and start.get(g)
                            },
                        }
                    )
            # 物価指数は測りの台本と同じく物価指数のある島の平均、失業率と実質賃金は経済のある島の平均
            agg["cpi"] = agg["cpi"] / ncpi if ncpi else 0.0
            for k in ("unemployment", "wage_real"):
                agg[k] = agg[k] / n if n else 0.0
            gdp_history.append(agg["real_gdp"])
            cpi_history.append(agg["cpi"])
            agg_history.append(agg)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["cpi_last50"] = sum(cpi_history[-50:]) / len(cpi_history[-50:])
            out["population"] = int(agg["population"])
            out["cpi_mean"] = agg["cpi"]
            last = agg_history[-50:]
            out["last50"] = {k: sum(a[k] for a in last) / len(last) for k in SUMS + MEANS}
            if sample:
                out["agg"].append({"t": t} | {k: round(v, 4) for k, v in agg.items()})
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.small.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps({k: out[k] for k in ("money", "starved")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.small.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
