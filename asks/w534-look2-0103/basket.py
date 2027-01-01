"""暮らしの籠と家計の所得（会議「価値の創造」#6841・#6844・#7099 の物差し。asks/value-basket-probe-1129 と同じ作り）

cost は前からの数え方で、家計の買い物の記録（trades の amount）をそのまま使う。計画経済の島では、この記録は国の卸の値段で、
家計が店で払うのは小売の値段（PL-60。穀物・魚・肉・食品は据え置き）なので、家計の払う額とずれる。cost_paid は、計画経済の
島だけ小売の値段に直して数えた額（ほかの島は cost と同じ）。"""
from __future__ import annotations

from collections import Counter

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import books, needs
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules.population import subsistence_persons
from hakoniwa_core.units import part, to_milli

EPS = 1e-6


def prepare(defs, config):
    foods = sorted(g for g, d in defs.goods.items() if "food" in d)
    return {
        "foods": foods,
        "nutrition": {g: defs.goods[g]["food"]["nutrition"] for g in foods},
        "clothing": needs.clothing_goods(defs, config),
        "fuel": sorted(config.get("household.cars.fuel")),
        "per_person": config.get("population.food_per_person"),
    }


def read(island, defs, config, known) -> dict | None:
    """この月の、家計の所得の合計・籠の値段・そろっているか（値段の付かない品目があれば籠は None）"""
    s, hh = island.stats, island.economy.households
    pop = s.get("population", 0)
    if pop <= 0:
        return None
    price = {r.good: r.price for r in island.markets}
    lack = {}  # 市場で、買いたい人が手に入れられなかった割合（値段が折り合わなかった分は除く）
    for r in island.markets:
        raw = r.unmet if r.unmet is not None else max(0, r.demand - r.volume)
        short = max(0, raw - max(0, r.supply - r.volume))
        lack[r.good] = round(short / (raw + r.volume), 4) if raw + r.volume else 0.0
    of = lambda g: price.get(g, island.economy.prices.get(g))  # noqa: E731
    income = sum(h["income"][-1] if h.get("income") else 0 for h in hh.values())
    bought, spent = Counter(), Counter()
    dual = planning.is_dual(island)  # 二重の値段の島（計画経済）。家計は小売の値段で払う
    rate = lambda g: planning.rate_of(island, config, g) if dual else 0  # noqa: E731
    for t in island.trades:
        if t.buyer.startswith("hh:"):
            bought[t.good] += t.quantity
            spent[t.good] += t.amount
    share = fac.labor_share(defs, island)
    persons = sum(
        t.population - subsistence_persons(defs, island, t, share) for t in island.tiles if t.population
    )
    food_need = to_milli(persons * known["per_person"])
    food_got = sum(bought[g] * known["nutrition"][g] for g in known["foods"])
    food_paid = sum(spent[g] for g in known["foods"])
    if food_got > 0 and food_paid > 0:
        per = food_paid / food_got
        per_paid = sum(spent[g] + part(spent[g], rate(g)) for g in known["foods"]) / food_got
    else:
        asks = [of(g) / known["nutrition"][g] / 1000 for g in known["foods"] if of(g)]
        per = min(asks) if asks else None
        shop = [(of(g) + part(of(g), rate(g))) / known["nutrition"][g] / 1000 for g in known["foods"] if of(g)]
        per_paid = min(shop) if shop else None
    cloth_need = sum(needs.clothes_wanted(config, h, g)[1] for h in hh.values() for g in known["clothing"])
    cloth_got = sum(bought[g] for g in known["clothing"])
    held = sum(needs.clothes_held(config, h, g) for h in hh.values() for g in known["clothing"])
    target = sum(to_milli(h["persons"] * needs.target_of(config, g)) for h in hh.values() for g in known["clothing"])
    fuel_need = sum(q for layer in hh for q in needs.car_fuel(config, needs.cars_owned(island, layer)).values())
    fuel_got = sum(bought[g] for g in known["fuel"])
    want, space = s.get("housing.want"), s.get("housing.space")
    rent = books.sector(island, books.HOUSEHOLDS).get("housing", 0)
    parts = {
        "food": food_need * per if per is not None else None,
        "cloth": cloth_need / 1000 * of("clothing") if of("clothing") else None,
        "fuel": fuel_need / 1000 * of("fuel") if of("fuel") else None,
        "housing": None if want is None or space is None else (want * rent / space if space > 0 else float(rent)),
    }
    cost = sum(parts.values()) if all(v is not None for v in parts.values()) else None
    cost_paid = cost
    if cost is not None and dual:
        cost_paid = (
            food_need * per_paid
            + parts["cloth"] + part(round(parts["cloth"]), rate("clothing"))
            + parts["fuel"] + part(round(parts["fuel"]), rate("fuel"))
            + parts["housing"]
        )
    whole = (
        food_got >= food_need * (1 - EPS) - 1
        and (cloth_got >= cloth_need * (1 - EPS) - 1 or (target > 0 and held >= target * 0.99) or cloth_need <= 0)
        and fuel_got >= fuel_need * (1 - EPS) - 1
        and (want is not None and space is not None and space >= want * (1 - EPS))
    )
    return {
        "pop": pop,
        "income": income,
        "cost": cost,
        "cost_paid": cost_paid,
        "whole": whole,
        "held": round(held / target, 4) if target else 1.0,
        "lack": {g: lack.get(g) for g in [*known["clothing"], *known["fuel"]]},
        "parts": {k: (round(v) if v is not None else None) for k, v in parts.items()},
        "filled": [
            round(min(1.0, food_got / food_need), 4) if food_need else 1.0,
            round(min(1.0, cloth_got / cloth_need), 4) if cloth_need else 1.0,
            round(min(1.0, fuel_got / fuel_need), 4) if fuel_need else 1.0,
            round(min(1.0, space / want), 4) if want and space is not None else 1.0,
        ],
    }
