"""w393-why-1227: MK-60 `market.food_share_sold_out`（台帳 W-393）を入にした測り w393-share-sold-out-1227 で、
食品工場と農場の倒産・計画経済の島の燃料待ちが増えたわけを見る、記録だけの回し。

同じ版・同じ差分・同じ種の世界を、記録を足して回し直す（計算は変えない。切と入の最後の指紋は、前の測りと同じに
なるはず）。腕は 4 つ:

- off（切）・on（入）: 前の測りと同じ
- fish / food: 売り切れの印を、魚だけ・加工食品だけに付ける（どちらの印が倒産を増やしたかを分ける）

記録（grp は計画経済 planned とほか other、期間は 1〜60・61〜120・121〜180・181〜300・301〜。お金は物価で割る）:

- fac: 食料を作る施設の種類 × 作る物 × 作り方 × 持ち主 × grp × 期間ごとの、施設×ターン・損益の項目・目標・稼働率・
  売りに出した量と売れた量・印・状態（売れない・原料待ち・人手など）
- mkt / buy / sell: 食料・嗜好作物・綿花・燃料・原油の値段・売り・約定・買えなかった量と、買い手と売り手の別
- isl: 島ごと × 20 ターンごとの、食品工場の数・動き・参入・倒産・家計の食べた物（計画経済の島は燃料と製油所）
- bank: 倒産した食品工場・農場・漁港・牧場の、倒産までの 24 か月の損益・状態・市場の混み具合
- entry / gone / closing: 建った物（作り方と番号）・無くなった物・閉鎖に入った物

    python w393_why_probe.py --arm off|on|fish|food --scenario plan --seed 13 --turns 500 --name why-on-full-plan-s13
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from collections import deque
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import banks, equipment, facility_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import failures, firms
from hakoniwa_core.modules import market as mk

ARMS = {"off": False, "on": True, "fish": True, "food": True}
KINDS = ("food_factory", "farm", "fishing_port", "ranch")
FOODS = ("grain", "fish", "meat", "food")
GOODS = (*FOODS, "luxury_crop", "cotton", "fuel", "crude_oil", "chemicals")
ITEMS = (
    "sales",
    "purchases",
    "wages",
    "electricity",
    "freight",
    "interest",
    "inventory_change",
    "depreciation",
    "subsidy",
    "profit",
)
ROW = (
    "t",
    *ITEMS,
    "target",
    "rate",
    "workers",
    "offered",
    "sold",
    "tag",
    "cash",
    "debt",
    "status",
    "recipe",
    "price",  # 作る物の値段 ÷ 初めの値段 ÷ 物価
    "supply",  # 作る物の市場の売り・約定・買えなかった量
    "volume",
    "unmet",
    "makers",  # 同じ種類の施設の数（島）
    "young",  # そのうち、建って 24 ターンの内の物
)
PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
HIST = 24
BIN = 20
ISL_OTHER = (
    "makers",
    "rate",
    "offered",
    "sold",
    "in",
    "out",
    "closed",
    "food_lack",
    "food_left",
    "hh_food",
    "hh_fish",
    "hh_meat",
    "hh_grain",
    "p_food",
    "p_grain",
    "p_fish",
    "grain_lack",
    "fish_lack",
    "farms",
    "farm_rate",
    "farm_out",
)
ISL_PLANNED = (
    "waits",
    "farms_ports",
    "ff_supply",
    "ff_volume",
    "ff_unmet",
    "p_fuel",
    "made_fuel",
    "crude_supply",
    "crude_volume",
    "crude_unmet",
    "refineries",
    "refinery_rate",
    "refinery_wait",
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def age_class(a: int) -> str:
    return "0-24" if a <= 24 else "25-60" if a <= 60 else "61-120" if a <= 120 else "121-"


def add(table: dict, key: str, values: dict[str, float]) -> None:
    row = table.setdefault(key, {})
    for k, v in values.items():
        if v:
            row[k] = row.get(k, 0) + v


def only_goods(allowed: set[str]) -> None:
    """売り切れの印（MK-60）を allowed の財だけに残す。"""
    update = mk.Market._update_prices

    def update_prices(market, island, ctx, books, results):
        done = update(market, island, ctx, books, results)
        for f in island.facilities:
            tag = f.economy.get(mk.SOLD_OUT)
            if tag:
                keep = [g for g in tag if g in allowed]
                if keep:
                    f.economy[mk.SOLD_OUT] = keep
                else:
                    del f.economy[mk.SOLD_OUT]
        left = island.scratch.get(mk.SOLD_OUT_LEFT)
        if left:
            island.scratch[mk.SOLD_OUT_LEFT] = {g: v for g, v in left.items() if g in allowed}
        return done

    mk.Market._update_prices = update_prices


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on|fish|food と --name が要る")
    if arm in FOODS:
        only_goods({arm})
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "row": ROW,
        "isl_other": ISL_OTHER,
        "isl_planned": ISL_PLANNED,
        "fac": {},
        "age": {},
        "mkt": {},
        "buy": {},
        "sell": {},
        "isl": {},
        "bank": [],
        "entry": [],
        "gone": [],
        "closing": [],
    }
    built: dict[tuple[int, int], int] = {}  # (島, 施設) → はじめて建った物として見たターン
    kinds: dict[tuple[int, int], str] = {}
    hist: dict[tuple[int, int], deque] = {}
    prices0: dict[int, dict] = {}
    price_level: dict[int, float] = {}
    crowd: dict[tuple[int, str], list[int]] = {}  # (島, 種類) → [数, 建って 24 ターンの内の数]
    clock = {"t": 0}

    def makes(defs, f) -> list[str]:
        return [g for g, q in fac.recipe_of(defs, f)["outputs"].items() if q]

    def snap(island, f, book, defs) -> list[Any]:
        cpi = float(island.stats.get("cpi", 0) or 0) or price_level.get(island.id, 100.0)
        items = book.items if book else {}
        offered = sold = 0
        for o, s, _ in f.economy.get("sales", {}).values():
            offered, sold = offered + o, sold + s
        good = next(iter(makes(defs, f)), "")
        market = next((m for m in island.markets if m.good == good), None)
        start = prices0.get(island.id, {}).get(good)
        price = island.economy.prices.get(good, 0) / start * 100.0 / cpi if start else 0.0
        entity = facility_entity(f.id)
        makers, young = crowd.get((island.id, f.kind), [0, 0])
        return [
            clock["t"],
            *(round(items.get(k, 0) * 100.0 / cpi) for k in ITEMS),
            f.economy.get("target", fac.FULL),
            f.operating_rate,
            f.workers,
            offered,
            sold,
            1 if f.economy.get(mk.SOLD_OUT) else 0,
            round(ledger.money(island, entity) * 100.0 / cpi),
            round(banks.debt_of(island, entity) * 100.0 / cpi),
            f.status,
            f.recipe,
            round(price, 4),
            market.supply if market else 0,
            market.volume if market else 0,
            mk.unmet_demand(island, CONFIG[0], market) if market else 0,
            makers,
            young,
        ]

    CONFIG: list[Any] = [None]
    original = failures.bankrupt

    def bankrupt(island, ctx, f, run=None):
        if f.kind in KINDS:
            key = (island.id, f.id)
            book = next((b for b in island.books if b.facility == f.id), None)
            running = "closing" not in f.economy if run is None else run
            rows = [r for r in hist.get(key, ()) if r[0] != clock["t"]]
            out["bank"].append(
                {
                    "t": clock["t"],
                    "i": island.id,
                    "id": f.id,
                    "kind": f.kind,
                    "recipe": f.recipe,
                    "makes": makes(ctx.defs, f),
                    "run": running,
                    "built": built.get(key, 0),
                    "owner": f.owner,
                    "condition": equipment.condition(f),
                    "rows": [*rows, snap(island, f, book, ctx.defs)],
                }
            )
        return original(island, ctx, f, run)

    failures.bankrupt = bankrupt
    firms.bankrupt = bankrupt
    load = simulate.load_game

    def load_game(path=None):
        game = load(path)
        section = game.config.raw["market"]
        if not isinstance(section.get("food_share_sold_out"), bool):
            raise KeyError("market.food_share_sold_out")
        section["food_share_sold_out"] = ARMS[arm]
        if not mk.food_unmet_signal_on(game.config):
            raise RuntimeError("market.food_unmet_signal が切では、MK-60 は効かない")
        defs, config = game.defs, game.config
        CONFIG[0] = config
        run = game.engine.run_turn

        def run_turn(world):
            clock["t"] = world.turn + 1
            for island in world.islands.values():
                if island.has_economy:
                    level = float(island.stats.get("cpi", 0) or 0)
                    price_level[island.id] = level or 100.0
                    if island.id not in prices0:
                        prices0[island.id] = initial_prices(defs, config, island.resources)
            report = run(world)
            t = clock["t"] = world.turn
            out["turns"] += 1
            p, slot = period(t), (t - 1) // BIN
            for island in world.islands.values():
                if island.has_economy:
                    look(island, defs, config, t, p, slot)
            return report

        game.engine.run_turn = run_turn
        return game

    def look(island, defs, config, t: int, p: str, slot: int) -> None:
        i = island.id
        planned = island.regime.get("economy") == "planned"
        grp = "planned" if planned else "other"
        cpi = float(island.stats.get("cpi", 0) or 0) or price_level.get(i, 100.0)
        start = prices0.setdefault(i, initial_prices(defs, config, island.resources))
        records = {m.good: m for m in island.markets}
        real: dict[str, float] = {}
        lack: dict[str, float] = {}
        for g in GOODS:
            price, first = island.economy.prices.get(g), start.get(g)
            real[g] = price / first * 100.0 / cpi if price and first else 0.0
            m = records.get(g)
            if m is None:
                continue
            unmet = mk.unmet_demand(island, config, m)
            want, left = unmet + m.volume, max(0, m.supply - m.volume)
            lack[g] = max(0, unmet - left) / want if want else 0.0
            add(
                out["mkt"],
                f"{g}|{grp}|{p}",
                {
                    "n": 1,
                    "real": real[g],
                    "supply": m.supply,
                    "volume": m.volume,
                    "unmet": unmet,
                    "lack": lack[g],
                    "left": left,
                    "short": 1 if unmet - left > 0.02 * m.supply else 0,
                },
            )
            for side, rows in (("buy", m.buyers), ("sell", m.sellers)):
                for who, row in rows.items():
                    add(out[side], f"{g}|{grp}|{p}|{who}", {"want": row[0], "got": row[1]})
        books = {b.facility: b for b in island.books}
        mine = [f for f in island.facilities if f.kind in KINDS and f.built]
        for kind in KINDS:
            same = [f for f in mine if f.kind == kind]
            young = sum(1 for f in same if t - built.setdefault((i, f.id), t) < HIST)
            crowd[(i, kind)] = [len(same), young]
        alive = set()
        sums = dict.fromkeys(("makers", "rate", "offered", "sold", "farms", "farm_rate"), 0)
        waits = 0
        for f in mine:
            key = (i, f.id)
            alive.add(key)
            row = snap(island, f, books.get(f.id), defs)
            if key not in hist:
                hist[key] = deque(maxlen=HIST)
                kinds[key] = f.kind
                if t > 1:
                    out["entry"].append([t, i, f.id, f.kind, f.recipe, f.owner])
            hist[key].append(row)
            v = dict(zip(ROW, row, strict=True))
            seized = "foreclosed" in f.economy
            who = "seized" if seized else f.owner if f.owner in ("private", "state") else "other"
            values = {k: v[k] for k in ROW if k not in ("t", "status", "recipe")}
            for k in ("price", "supply", "volume", "unmet"):
                values.pop(k)
            state = f.status.split(":")[0] or "full"
            values.update(
                n=1,
                loss=1 if v["profit"] < 0 else 0,
                closing=1 if "closing" in f.economy else 0,
                **{f"st_{state}": 1},
            )
            if state in ("input", "input_price"):
                values[f"st_{f.status}"] = 1
            made = "+".join(makes(defs, f)) or "-"
            add(out["fac"], f"{f.kind}|{made}|{f.recipe}|{who}|{grp}|{p}", values)
            slim = {
                k: values[k] for k in ("n", "sales", "profit", "rate", "offered", "sold", "loss")
            }
            add(out["age"], f"{f.kind}|{made}|{age_class(t - built[key])}|{who}|{grp}|{p}", slim)
            if f.economy.get("closing") == t:
                idle, loss = f.economy.get("idle_turns", 0), f.economy.get("loss_streak", 0)
                out["closing"].append(
                    [t, i, f.id, f.kind, made, t - built[key], idle, loss, v["debt"], v["cash"]]
                )
            if f.kind == "food_factory":
                sums["makers"] += 1
                sums["rate"] += f.operating_rate
                sums["offered"] += v["offered"]
                sums["sold"] += v["sold"]
            elif f.kind == "farm":
                sums["farms"] += 1
                sums["farm_rate"] += f.operating_rate
            if f.kind in ("farm", "fishing_port") and f.status.endswith(":fuel"):
                waits += 1
        for key in [k for k in hist if k[0] == i and k not in alive]:
            last = hist.pop(key)[-1]
            out["gone"].append(
                [t, i, key[1], kinds.pop(key), built.pop(key), last[ROW.index("status")]]
            )
        log: dict[tuple[str, str], int] = {}
        for e in island.log:
            k = (e.kind, (e.args or {}).get("facility", ""))
            log[k] = log.get(k, 0) + 1

        def bought(good: str) -> int:
            m = records.get(good)
            return m.buyers.get("household", [0, 0])[1] if m else 0

        cell = out["isl"].setdefault(f"{i}|{slot}|{grp}", [0])
        cell[0] += 1
        if planned:
            fuel, crude = records.get("fuel"), records.get("crude_oil")
            plants = [f for f in island.facilities if f.built and f.kind == "refinery"]
            values = [
                waits,
                crowd[(i, "farm")][0] + crowd[(i, "fishing_port")][0],
                fuel.supply if fuel else 0,
                fuel.volume if fuel else 0,
                mk.unmet_demand(island, config, fuel) if fuel else 0,
                real["fuel"],
                float(island.stats.get("production.fuel", 0) or 0),
                crude.supply if crude else 0,
                crude.volume if crude else 0,
                mk.unmet_demand(island, config, crude) if crude else 0,
                len(plants),
                sum(f.operating_rate for f in plants),
                sum(1 for f in plants if f.status.startswith("input")),
            ]
        else:
            food = records.get("food")
            values = [
                sums["makers"],
                sums["rate"],
                sums["offered"],
                sums["sold"],
                log.get(("private_entry", "food_factory"), 0),
                log.get(("facility_bankrupt", "food_factory"), 0),
                log.get(("facility_closed", "food_factory"), 0),
                lack.get("food", 0.0),
                max(0, food.supply - food.volume) if food else 0,
                bought("food"),
                bought("fish"),
                bought("meat"),
                bought("grain"),
                real["food"],
                real["grain"],
                real["fish"],
                lack.get("grain", 0.0),
                lack.get("fish", 0.0),
                sums["farms"],
                sums["farm_rate"],
                log.get(("facility_bankrupt", "farm"), 0),
            ]
        if len(cell) == 1:
            cell.extend([0] * len(values))
        for k, v in enumerate(values, start=1):
            cell[k] = round(cell[k] + v, 4)

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    with gzip.open(f"{name}.why.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    wanted = [f"{name}.json", f"{name}.why.json.gz"]
    print("simulate の戻り値", code, arm, "倒産の記録", len(out["bank"]), "ターン", out["turns"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
