"""鉄くずの回収の割合が下がったわけを分ける、記録だけの回し（e35-yard-why-1222）。

e35_probe.py（e35-elec-1222 の台本。同じ物）の --arm on をそのまま回し、横から読むだけの記録を足す。ゲームの計算は
変えない（同じ組の 1 ターンずつの指紋は、足す前と同じ）。

- --off 名前,名前: 台帳の 15 個の切り替え（e35_probe.SWITCHES）のうち、切に戻す物。all なら 15 個とも切
- --fx off: 商社の外貨の切り替え fx.import_due_bid（FX-102）も切に戻す（e35-mi70-1221 の土台に近い形）
- --free yard|furnace: 使い残しの力を見る参入（FM-91）を、回収業者だけ・くずを使う作り方（電炉と銅くずの精錬）だけ
  見ないようにする（計算を変えるのは、この腕と --off・--fx の腕だけ）

参入の段の初めに、市場経済・混合経済の島ごとに数える（<名前>.why.json）:
- gate: 回収業者（鉄くず）と電炉が、このターンに新しく建たないわけ（_try_enter と同じ順に見て、初めに止まる所）。
  「A=>B」は、使い残しの力を見る参入（firms.entry_spare、FM-91）が無ければ B になる物
- status: 回収業者・電炉・製鉄所の、止まったわけごとの、施設×ターン・全力の産出・使い残した力（全力の産出 ×
  （1 − 稼働率））。売れ行きに合わせた（target）は、前のターンに売り切れて値段が見合い、作る量を増やしている
  途中（target_growing）と、売れ残った物（target_unsold）に分ける
- flow: 続けて集められるくず S・業者の全力 C・電炉の全力の使う量 U・集めた量 got と、S − got のうち、業者が
  いない（no_yard）・業者の全力が S の 9 割に届かない（few_yards）・業者の全力は足りている（idle_yards）
- isl: 10 ターンごとの島ごとの数（ISL の並び）
- flow の furnace_steel・mill_steel・mill_scrap: 電炉と製鉄所の作った鋼鉄、製鉄所が混ぜた鉄くず（製鉄所が鉄くずを
  混ぜる形 mill_charge.diff の回し e35-mill-charge-1222 から足した。計算は変えない）

    python yard_why.py --off entry_spare --world std --arm on --scenario plan --seed 1 --turns 500 \\
        --name e35w-nospare-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import e35_probe as base  # noqa: E402

from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core import stops  # noqa: E402
from hakoniwa_core.defs.kinds import is_recycled  # noqa: E402
from hakoniwa_core.economy import recycling  # noqa: E402
from hakoniwa_core.modules import firms as fm  # noqa: E402

SCRAP = "iron_scrap"
OFF_VALUE = {"founding.carried_inputs.chemicals": 0}  # 切の値（ほかは False）
ENDS = ((60, "t1_60"), (120, "t61_120"), (200, "t121_200"), (300, "t201_300"), (400, "t301_400"))
WATCHED = ("scrap_yard", "electric_furnace", "steel_mill")
ISL = (
    "turn",
    "island",
    "S",  # 続けて集められるくず（1 ターン）
    "C",  # 業者の全力
    "U",  # 電炉の全力の使う量
    "got",  # 集めた量
    "mine",  # 都市鉱山
    "yards",
    "furnaces",
    "mills",
    "demand",  # 鉄くずの買いたい量
    "supply",  # 売りに出た量
    "volume",  # 売買の量
    "scrap_price",
    "steel_price",
    "steel_demand",
    "steel_supply",
    "steel_volume",
    "yard_gate",
    "furnace_gate",
    "furnace_steel",  # 電炉の作った鋼鉄
    "mill_steel",  # 製鉄所の作った鋼鉄
    "mill_scrap",  # 製鉄所が混ぜた鉄くず
)
OUT: dict = {"isl_names": list(ISL), "gate": {}, "status": {}, "flow": {}, "isl": []}


def period(t: int) -> str:
    return next((name for end, name in ENDS if t <= end), "t401_end")


def add(d: dict, key: str, value: float) -> None:
    d[key] = d.get(key, 0) + value


def gate(stage, island, ctx, kind: str, rname: str) -> str:
    """kind がこのターンに建たないわけ（_try_enter と同じ順。読むだけ）。"""
    defs, config = ctx.defs, ctx.config
    settings = config.get("firms")
    recipe = defs.facilities[kind]["recipes"][rname]
    if not fm.private_allowed(defs, island, kind):
        return "not_private"
    if not recycling.entry_room(island, defs, config, kind, rname):
        return "entry_room"
    if stage._pipeline(island, ctx) & set(recipe["outputs"]):
        return "busy"
    prices = fm.average_prices(island, settings["price_turns"])
    wage = island.economy.average_wage
    finance = island.economy.finance
    shortages, demand = finance.get("shortages", {}), finance.get("demand", {})
    capacity = stage._capacity(island, ctx)
    cost = fm.unit_cost(defs, config, kind, recipe, prices, wage)
    args = (recipe, shortages, demand, capacity, prices, cost, settings)
    if defs.facilities[kind].get("urban_mine") and hasattr(stage, "_yard_fill"):
        # 直した版: 回収業者は、前の業者を待たずに、動いている業者と工事中の業者を引いた残りで見る
        with_spare = plain = stage._yard_fill(island, ctx, *args[:-1])
    else:
        spare = stage._spare(island, ctx)
        with_spare, plain = stage._fill(*args, spare), stage._fill(*args)
    threshold = stage._threshold(island, ctx)
    supplied = stage._supplied(island, ctx)
    on_sale = {g for g, h in finance.get("supply", {}).items() if any(h)}

    def rest(fill: float) -> str:
        if fill <= 0:
            good = next(iter(recipe["outputs"]))
            if prices.get(good, 0) <= settings["cost_ratio"] * cost:
                return "no_signal_cheap"  # 値段が原価の 1.2 倍までで、品切れも続いていない
            return "no_signal"
        needed = set(recipe.get("inputs", {})) - set(recipe.get("optional_inputs", ()))
        missing = needed - supplied - stage._coming(island, ctx)
        if missing:
            return "inputs_missing:" + "+".join(sorted(missing))
        short = stage._inputs_short(recipe, shortages, settings)
        if short:
            return f"inputs_short:{short}"
        uses = stage._capacity(island, ctx, "inputs")
        if stage._inputs_capped(island, ctx, recipe, capacity, uses, demand, {}):
            return "inputs_capped"
        estimate = ctx.formula("entry_return")
        rates = fm.freight_rates.facility_rates(island, defs, config)
        typical = sum(rates.values()) // len(rates) if rates else 0
        full = fm.round_money(fm.construction_cost(defs, kind, prices, wage))
        r = estimate(island, ctx, kind, rname, prices, typical, full)
        if r * fill <= threshold:
            return "unprofitable" if r <= threshold else "unprofitable_fill"
        materials = set(defs.facilities[kind]["construction"].get("materials", {}))
        if materials - supplied - on_sale:
            return "materials"
        site = stage._site(island, ctx, kind, rname, fac.FULL)
        if isinstance(site, str):
            return site
        pos, freight = site
        capital = full
        if fm.needs_site_work(island, defs, config, kind, pos):
            capital += fm.round_money(fm.site_cost(defs, config, kind, prices, wage))
        if estimate(island, ctx, kind, rname, prices, freight, capital, pos) * fill <= threshold:
            return "unprofitable_site"
        hookup = fm.grid_hookup(island, ctx, kind, rname, pos, supplied | on_sale)
        if isinstance(hookup, tuple):
            return f"hookup_{hookup[0]}"
        if hookup is not None:
            capital += fm.round_money(fm.hookup_cost(hookup, prices, wage))
            r = estimate(island, ctx, kind, rname, prices, freight, capital, pos)
            if r * fill <= threshold:
                return "hookup_cost"
        return "ok"

    now = rest(with_spare)
    if with_spare == plain:
        return now
    before = rest(plain)
    return now if before == now else f"{now}=>{before}"


def why(island, ctx, f) -> str:
    """施設 f の止まったわけ（status の頭と財）。"""
    if fm.is_stopped(f):
        return "stopped"
    head, tail = stops.split(f.status)
    if head == stops.TARGET:
        prices = island.economy.prices
        margin = 1 + ctx.config.get("market.expand_margin")
        for good, (offered, sold, _) in f.economy.get("sales", {}).items():
            floor = f.economy.get("cost_floor", {}).get(good, 0)  # 1 単位の変動費
            if offered > 0 and sold * 100 >= offered * 99 and prices.get(good, 0) > floor * margin:
                return "target_growing"
        return "target_unsold"
    return (f"{head}:{tail}" if tail else head) or "full"


def free(which: str) -> None:
    """試しの側だけ: which（yard = 回収業者、furnace = くずを使う作り方）の参入では、使い残しの力を見ない。"""
    fill = fm.EntryExit._fill

    def freed(recipe, shortages, demand, capacity, prices, cost, settings, spare=None):
        yard = bool({SCRAP, "copper_scrap"} & set(recipe["outputs"]))
        if yard if which == "yard" else is_recycled(recipe):
            spare = None
        return fill(recipe, shortages, demand, capacity, prices, cost, settings, spare)

    fm.EntryExit._fill = staticmethod(freed)


def install() -> None:
    original = fm.EntryExit._enter

    def enter(self, island, ctx, shops=None):
        if shops is False and "scrap_yard" in ctx.defs.facilities:
            look(self, island, ctx)
        return original(self, island, ctx, shops)

    fm.EntryExit._enter = enter


def look(stage, island, ctx) -> None:
    p = period(ctx.turn)
    sustained = recycling.sustained(island, ctx.config, SCRAP) / 1000
    full = recycling.capacity(island, ctx.defs, SCRAP) / 1000
    used = recycling.in_use(island, ctx.defs, SCRAP) / 1000
    got = float(island.stats.get(f"production.{SCRAP}", 0) or 0)
    gates = {}
    for kind in ("scrap_yard", "electric_furnace"):
        gates[kind] = gate(stage, island, ctx, kind, "default")
        add(OUT["gate"], f"{kind}|{p}|{gates[kind]}|n", 1)
        add(OUT["gate"], f"{kind}|{p}|{gates[kind]}|S", sustained)
    left = sustained - got
    if left <= 0:
        case = "over"
    elif full == 0:
        case = "no_yard"
    else:
        case = "few_yards" if full < sustained * 0.9 else "idle_yards"
    for key, value in (("S", sustained), ("C", full), ("U", used), ("got", got), ("n", 1)):
        add(OUT["flow"], f"{key}|{p}", value)
    add(OUT["flow"], f"left_{case}|{p}", max(0.0, left))
    add(OUT["flow"], f"n_{case}|{p}", 1)
    count = dict.fromkeys(WATCHED, 0)
    steel = dict.fromkeys(("electric_furnace", "steel_mill"), 0.0)
    mixed = 0.0
    for f in island.facilities:
        if f.kind not in WATCHED or not f.built:
            continue
        count[f.kind] += 1
        if f.kind in steel:
            running = f.operating_rate / 1_000_000
            steel[f.kind] += fac.outputs_of(ctx.defs, f).get("steel", 0) * running
            if f.kind == "steel_mill":
                mixed += fac.recipe_of(ctx.defs, f)["inputs"].get(SCRAP, 0) * running
        made = next(iter(fac.outputs_of(ctx.defs, f).values()), 0) / 1000
        key = f"{f.kind}|{p}|{why(island, ctx, f)}"
        add(OUT["status"], f"{key}|n", 1)
        add(OUT["status"], f"{key}|full", made)
        add(OUT["status"], f"{key}|idle", made * (1000 - f.operating_rate) / 1000)
    add(OUT["flow"], f"furnace_steel|{p}", steel["electric_furnace"])
    add(OUT["flow"], f"mill_steel|{p}", steel["steel_mill"])
    add(OUT["flow"], f"mill_scrap|{p}", mixed)
    add(OUT["flow"], f"n_mill|{p}", 1 if count["steel_mill"] else 0)
    if ctx.turn % 10 == 0:
        markets = {m.good: m for m in island.markets}
        scrap, metal = markets.get(SCRAP), markets.get("steel")

        def three(m) -> list[float]:
            return [m.demand / 1000, m.supply / 1000, m.volume / 1000] if m else [0, 0, 0]

        prices = island.economy.prices
        row = [ctx.turn, island.id, sustained, full, used, got]
        row += [recycling.pool(island).get(SCRAP, 0) / 1000]
        row += [count["scrap_yard"], count["electric_furnace"], count["steel_mill"]]
        row += [*three(scrap), prices.get(SCRAP, 0), prices.get("steel", 0), *three(metal)]
        row += [gates["scrap_yard"], gates["electric_furnace"]]
        row += [steel["electric_furnace"], steel["steel_mill"], mixed]
        OUT["isl"].append([round(v, 2) if isinstance(v, float) else v for v in row])


def main(argv: list[str]) -> int:
    off, argv = base.take(argv, "--off", "")
    fx, argv = base.take(argv, "--fx", "on")
    freed, argv = base.take(argv, "--free")
    names = [n for n in (off or "").split(",") if n]
    switches, turned = [], []
    for key, value in base.SWITCHES:
        if names == ["all"] or key in names:
            turned.append(key)
            value = OFF_VALUE.get(key, False)
        switches.append((key, value))
    if names != ["all"] and sorted(turned) != sorted(names):
        print("知らない切り替えの名前:", sorted(set(names) - set(turned)), file=sys.stderr)
        return 2
    if fx not in ("on", "off") or freed not in (None, "yard", "furnace"):
        return 2
    if freed:
        free(freed)
    base.SWITCHES = (*switches, ("fx.import_due_bid", fx == "on"))
    OUT["off"], OUT["fx"], OUT["free"] = turned, fx, freed
    install()
    name, _ = base.take(argv, "--name")
    code = base.main(argv)
    with open(f"{name}.why.json", "w", encoding="utf-8") as fh:
        json.dump(OUT, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
