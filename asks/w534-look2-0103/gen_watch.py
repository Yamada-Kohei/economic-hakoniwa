"""設備の世代（FM-90、台帳 W-534）を、読むだけで数える。計算は変えない。

    out = gen_watch.install(on)   # simulate を回す前に 1 回（on: equipment.generations.enabled）
    gen_watch.save(out, name)     # 終わった後に {name}.gen.json を書く

書く物:

- rows: 国×ターンごとの [ターン, 島, 計画経済か, 買いたい分が市場で買えた月か, 一人当たりの実質の所得（家計の
  所得の合計 ÷ 籠の値段）, 失業率, 平均の年式（段）, 水準（段）, 実質の所得（計画経済の国の籠だけ、家計が店で払う
  小売の値段で数えた物。ほかの国は 5 番目と同じ）, 一人当たりの所得（名目）, 物価指数]。籠が作れない月は 4・5・9 番目が
  0・null
- flow: "島|50 ターンの区切り" → お金の流れと量の和（島の通貨。下の FLOW の順）。国の施設・民営の施設の帳簿、
  家計が買った量（初めの値段で足した物）、賃金、値段の高さ、国庫、工事など。得がどこへ行くかを読むため
- filled: 国×ターンの、籠の品目ごとの「そろった」数（"組|50 ターンの区切り" → [月, 食料, 衣料, 燃料, 住まい]）
- works: "組|持ち主|種類|50 ターンの区切り" → 作り直しの [着工, 完成, 取りやめ, 完成した工事にかかった額]
- gdp: "組|50 ターンの区切り" → 名目 GDP の和（工事の額を並べるため）
- expo: "組|持ち主|遅れの組|50 ターンの区切り" → 設備を持つ施設の [施設×月, 稼働率の和（1000 分の 1）, 次の月に
  無くなっていた数]。遅れの組 = 水準 − 年式（0: 0.5 段まで・1: 1.5 段まで・2: 2.5 段まで・3: それより遅れ）、
  new: この 60 ターンに作り直した施設（遅れの組と重ねて数える）
- stock: 100 ターンごとの、"ターン|組|持ち主|種類" → [数, 大きさの和, 大きさ × 年式の和]
"""

from __future__ import annotations

import json
from typing import Any

import basket
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import books, equipment, generations
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import renewal
from hakoniwa_core.turn.engine import Engine

BLOCK, STOCK, NEW = 50, 100, 60
SIX = ("food", "clothing", "consumer_goods", "retail", "services", "fuel")
BOOK = ("sales", "purchases", "electricity", "freight", "wages", "interest")
FLOW = (
    "months", "planned", "population", "employed", "gdp", "treasury", "debt", "deposits", "income",
    "average_wage", "cpi", "price6", "price_all", "factor", "factor_wage", "made_real", "bought_real",
    "bought_food_real", "bought_paid", "build_materials", "build_wages", "state_goods", "exports", "imports",
    *(f"{who}.{item}" for who in ("state_kit", "state_plain", "private") for item in BOOK),
    "tax_income", "tax_consumption", "tax_corporate", "price_gap", "spent_construction", "spent_bonds",
)


def whole(b: dict | None) -> bool:
    """買いたい分が市場で買えた月か（値段が折り合わず買わなかった分は、足りないと数えない）。"""
    if not b or not b["cost"]:
        return False
    lack = b["lack"]
    return (
        b["filled"][0] >= 0.99
        and (lack.get("clothing") or 0) <= 0.01
        and (lack.get("fuel") or 0) <= 0.01
        and b["filled"][3] >= 0.90
    )


def flow_of(island, defs, config, first: dict, income: int, planned: bool) -> list:
    """FLOW の順の、この島のこの月の数（読むだけ）。"""
    s, e = island.stats, island.economy
    row = dict.fromkeys(FLOW, 0)
    row["months"], row["planned"] = 1, int(planned)
    for name, key in (
        ("population", "population"), ("employed", "employed"), ("gdp", "gdp"), ("treasury", "treasury"),
        ("debt", "debt"), ("deposits", "money.deposits"), ("tax_income", "fiscal.in.tax_income"),
        ("tax_consumption", "fiscal.in.tax_consumption"), ("tax_corporate", "fiscal.in.tax_corporate"),
        ("price_gap", "fiscal.out.price_gap_subsidy"), ("spent_construction", "spent.construction"), ("spent_bonds", "spent.bonds"),
    ):
        row[name] = s.get(key, 0) or 0
    row["income"], row["average_wage"] = income, e.average_wage or 0
    row["cpi"] = e.cpi_history[-1] if e.cpi_history else 0
    ratio = {g: e.prices[g] / p for g, p in first.items() if p > 0 and e.prices.get(g)}
    six = [ratio[g] for g in SIX if g in ratio]
    row["price6"] = sum(six) / len(six) if six else 0
    row["price_all"] = sum(ratio.values()) / len(ratio) if ratio else 0
    size = whole_size = staff = whole_staff = 0
    kinds = {}
    for f in island.facilities:
        kit = f.built and equipment.has_equipment(defs, config, f)
        kinds[f.id] = "private" if f.owner != "state" else "state_kit" if kit else "state_plain"
        if not f.built:
            continue
        gain = generations.factor(config, generations.vintage_of(f)) if kit else 1.0
        if kit:
            size += fac.size_of(f)
            whole_size += fac.size_of(f) * gain
        staff += f.workers
        whole_staff += f.workers * gain
    row["factor"] = whole_size / size if size else 1.0
    row["factor_wage"] = whole_staff / staff if staff else 1.0
    for fid, items in books.facility_items(island).items():
        who = kinds.get(fid, "private")
        for item in BOOK:
            row[f"{who}.{item}"] += items.get(item, 0)
    build = books.sector(island, books.CONSTRUCTION)
    row["build_materials"], row["build_wages"] = build.get("materials", 0), build.get("wages", 0)
    row["state_goods"] = books.sector(island, books.GOVERNMENT).get("goods", 0)
    trade = books.sector(island, books.TRADE)
    row["exports"], row["imports"] = trade.get("exports", 0), trade.get("imports", 0)
    for t in island.trades:
        if not t.buyer.startswith("hh:"):
            continue
        real = t.quantity * first.get(t.good, 0) / 1000
        row["bought_real"] += real
        row["bought_paid"] += t.amount
        if "food" in defs.goods[t.good]:
            row["bought_food_real"] += real
    for key, v in s.items():
        if key.startswith("production."):
            row["made_real"] += v * first.get(key[11:], 0)
    return [row[k] for k in FLOW]


def install(on: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"on": on, "rows": [], "filled": {}, "works": {}, "gdp": {}, "expo": {}}
    out["stock"], out["flow"], out["flow_names"] = {}, {}, list(FLOW)
    first: dict[int, dict] = {}  # 島 → 初めの値段
    known: dict[str, Any] = {}
    groups: dict[int, str] = {}  # 島 → 組（このターン）
    last: dict[tuple[int, int], list[str]] = {}  # (島, 施設) → 前のターンに数えた expo の鍵
    fresh: dict[tuple[int, int], int] = {}  # (島, 施設) → 作り直しの済んだターン
    now = [0]
    load, run = simulate.load_game, Engine.run_turn
    opened, completed, dropped = renewal._open_site, renewal.complete, renewal.drop
    ended = [False]  # complete の中で drop に替わったか

    def load_game(path=None):
        game = load(path)
        node = game.config.raw["equipment"]["generations"]
        node["enabled"] = on
        out["setting"] = dict(node)
        return game

    def add(table: str, key: str, values: list) -> None:
        row = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def work(island, site, values: list) -> None:
        block = (now[0] - 1) // BLOCK * BLOCK
        add("works", f"{groups.get(island.id, 'other')}|{site.owner}|{site.kind}|{block}", values)

    def open_site(island, ctx, target, private):
        site = opened(island, ctx, target, private)
        work(island, site, [1, 0, 0, 0])
        return site

    def complete(island, site, ctx):
        ended[0] = False
        target, cost = fac.expansion_of(site), site.economy.get("capital", 0)
        completed(island, site, ctx)
        if not ended[0]:
            work(island, site, [0, 1, 0, cost])
            fresh[(island.id, target)] = ctx.turn

    def drop(island, site, ctx):
        ended[0] = True
        work(island, site, [0, 0, 1, 0])
        dropped(island, site, ctx)

    def lag_of(level: float, f) -> str:
        gap = level - generations.vintage_of(f) / generations.FULL
        return "0" if gap <= 0.5 else "1" if gap <= 1.5 else "2" if gap <= 2.5 else "3"

    def record(world, defs, config) -> None:
        if not known:
            known.update(basket.prepare(defs, config))
        turn = world.turn
        block = (turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            planned = planning.is_planned(island, defs)
            group = groups[island.id] = "planned" if planned else "other"
            b = basket.read(island, defs, config, known)
            s, ok = island.stats, whole(b)
            real = b["income"] / b["cost"] if b and b["cost"] else None
            vintage, level = s.get("equipment.vintage"), int(island.ext.get(generations.LEVEL, 0))
            out["rows"].append(
                [
                    turn,
                    island.id,
                    int(planned),
                    int(ok),
                    None if real is None else float(f"{real:.5g}"),
                    round(s.get("unemployment", 0) or 0, 4),
                    None if vintage is None else round(vintage, 2),
                    level,
                    None if not (b and b["cost_paid"]) else float(f"{b['income'] / b['cost_paid']:.5g}"),
                    None if not b else float(f"{b['income'] / b['pop']:.5g}"),
                    round(island.economy.cpi_history[-1], 2) if island.economy.cpi_history else None,
                ]
            )
            start = first.setdefault(island.id, initial_prices(defs, config, island.resources))
            add("flow", f"{island.id}|{block}", flow_of(island, defs, config, start, b["income"] if b else 0, planned))
            if b:
                lack = b["lack"]
                add(
                    "filled",
                    f"{group}|{block}",
                    [
                        1,
                        int(b["filled"][0] >= 0.99),
                        int((lack.get("clothing") or 0) <= 0.01),
                        int((lack.get("fuel") or 0) <= 0.01),
                        int(b["filled"][3] >= 0.90),
                    ],
                )
            add("gdp", f"{group}|{block}", [int(s.get("gdp", 0) or 0)])
            alive: dict[int, list[str]] = {}
            for f in island.facilities:
                if not f.built or not equipment.has_equipment(defs, config, f):
                    continue
                keys = [f"{group}|{f.owner}|{lag_of(level, f)}|{block}"]
                done = fresh.get((island.id, f.id))
                if done is not None and turn - done <= NEW:
                    keys.append(f"{group}|{f.owner}|new|{block}")
                for key in keys:
                    add("expo", key, [1, f.operating_rate or 0, 0])
                alive[f.id] = keys
                if turn % STOCK == 0:
                    size = fac.size_of(f)
                    aged = size * generations.vintage_of(f)
                    add("stock", f"{turn}|{group}|{f.owner}|{f.kind}", [1, size, aged])
            for i, fid in [k for k in last if k[0] == island.id and k[1] not in alive]:
                for key in last.pop((i, fid)):
                    out["expo"][key][2] += 1
            for fid, keys in alive.items():
                last[(island.id, fid)] = keys

    def turned(self, world, *args, **kwargs):
        now[0] = world.turn + 1
        result = run(self, world, *args, **kwargs)
        record(world, self.defs, self.config)
        return result

    simulate.load_game = load_game
    renewal._open_site, renewal.complete, renewal.drop = open_site, complete, drop
    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    with open(f"{name}.gen.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
