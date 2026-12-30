"""海外の商人・物がないときの食料・外国の船・新しい財の値段の目安に、家計が払った代金で上限を付ける切り替え
（FX-118 `records.paid_level_turns`、台帳 W-426）を入にする前の測り直し。計算は変えない（読むだけ）。
price-level-1228 の台本を、上限の形（price_level_cap.diff）に合わせた物。

腕: --arm off（0 = 切。main の既定）、on（初めから 3）。

数える物（どの腕も同じ。額はどれも、その島の物価指数で割って建国のころの値段にそろえた物）:
- world: 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人。
  崩れは simulate の出力（<名前>.json）を読む
- track: ターンごとの数の並び（TRACK の順）。merchant_in・merchant_out は海外の商人から買った額・商人へ売った額、
  foreign_freight は外国の船に払った運賃、foreign_load はその荷（トン）、foreign_ships は外国の船を使った島の数、
  food_merchant は物がないときの食料の商人が来ている島の数、capped は上限に届いている島の数。planned_ の付く物は、
  計画経済の島だけの和
- gap: ターンごとの、払った代金の比 ÷（物価指数 ÷ 100）の分布 [島の数, 最小, 1 割, 真ん中, 9 割, 最大]。初めの 6 つは
  全部の島、後の 6 つは計画経済の島だけ。1 ÷ 1.1 を下回る島が上限に届く。切の腕でも台本が同じ式で出す
- islands: 決めたターン（60 ターンごと・最後）の、島ごとの [島, 計画経済か, 上の比, 物価指数]
- mismatch: 入のとき、台本の物価の高さと、計算が使う物価の高さ（stats.price_level）が違った 島×ターン（0 のはず）
- short: ターンごとの [買い手のいた 島×財, うち売りが 0 だった数（品切れ）, 買いたい量のうち買えなかった割合の和, 純輸入の財の
  同じ 3 つ]。小売りは入れない。初めの 3 つは島で作ったことのある財だけ。純輸入の財 = 島で作ったことが無く、島の市場で
  売り買いされたことのある財（min-shipment-1227 と同じ数え方）
- short_goods: 上の 2 つの分け（made・import）ごとに、財 → [買い手のいた 島×ターン, うち品切れ, 買えなかった割合の和, 後半の
  同じ 3 つ]
- log_kinds: ログの種類ごとの数

    python price_level_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name plc-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import gate, simulate
from hakoniwa_core.economy import stats
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules.records import Records
from hakoniwa_core.trade import food_merchant, is_shipping
from hakoniwa_core.units import QUANTITY_SCALE

ARMS = ("off", "on")
TURNS = 3  # 入にするときの records.paid_level_turns
FLIP = {500: 301, 300: 151, 1200: 601}  # short_goods の後半が始まるターン（前の測りとそろえる）
EVERY = 60  # 島ごとの値を書き残すターンの間
TRACK = (
    "gdp",
    "cpi",
    "population",
    "starved",
    "imports",
    "exports",
    "merchant_in",
    "merchant_out",
    "foreign_freight",
    "foreign_load",
    "foreign_ships",
    "food_merchant",
    "shipping",
    "ships",
    "unemployment",
    "planned",
    "planned_gdp",
    "planned_merchant_in",
    "planned_merchant_out",
    "capped",
    "planned_capped",
)
MONEY = {  # track の名前 → 島の統計の名前（どれも物価指数で割る）
    "gdp": "gdp",
    "imports": "trade.imports",
    "exports": "trade.exports",
    "merchant_in": "trade.merchant",
    "merchant_out": "trade.merchant_sold",
    "foreign_freight": "trade.foreign_freight",
}


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def spread(values: list[float]) -> list[float]:
    """[数, 最小, 1 割, 真ん中, 9 割, 最大]。"""
    if not values:
        return [0, 0.0, 0.0, 0.0, 0.0, 0.0]
    x = sorted(values)
    n = len(x)
    picked = (x[0], x[n // 10], x[n // 2], x[n - 1 - n // 10], x[-1])
    return [n, *(round(v, 4) for v in picked)]


class Record:
    def __init__(self, start: int) -> None:
        self.turn = 0
        self.start = start
        self.gdps: list[float] = []
        # 島 → 直近 TURNS ターンの [払った代金, 初めの値段での代金]
        self.rows: dict[int, list[list[float]]] = {}
        self.gap: dict[int, float] = {}  # 島 → このターンの、払った代金の比 ÷（物価指数 ÷ 100）
        self.cap = 0.0  # records.paid_level_cap（読み込んだ設定から）
        self.short: dict[int, list[float]] = {}
        self.out: dict[str, Any] = {
            "start": start,
            "columns": list(TRACK),
            "turns": 0,
            "track": [],
            "gap": [],
            "islands": {},
            "mismatch": 0,
            "checked": 0,
            "starved": 0,
            "real_gdp": 0.0,
            "population": 0,
            "cpi_mean": 0.0,
            "short_goods": {"made": {}, "import": {}},
            "log_kinds": {},
        }

    def install(self) -> None:
        me = self
        economy = Records._economy

        def after_economy(this: Any, island: Any, ctx: Any) -> Any:
            result = economy(this, island, ctx)
            me.level(island, ctx)
            return result

        Records._economy = after_economy
        watch = gate.Recorder._watch

        def watched(gatekeeper: Any, island: Any, turn: int, rec: Any, w: Any) -> None:
            watch(gatekeeper, island, turn, rec, w)
            row = me.short.setdefault(turn, [0, 0, 0.0, 0, 0, 0.0])
            for m in island.markets:
                known = m.good in w.made or m.good in w.traded
                if m.good == gatekeeper.retail or m.demand <= 0 or not known:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                side, at = ("made", 0) if m.good in w.made else ("import", 3)
                cell = me.out["short_goods"][side].setdefault(m.good, [0, 0, 0.0, 0, 0, 0.0])
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    row[at + k] += n
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= me.start)

        gate.Recorder._watch = watched

    def level(self, island: Any, ctx: Any) -> None:
        """記録の段の後に、物価の高さを計算（stats.keep_spending・price_level）と同じ式で出す。"""
        eco = island.economy
        first = initial_prices(ctx.defs, ctx.config, base_resources(island))
        bought = island.scratch.get("household_bought", {})
        traded = eco.ext.get(stats.PAID, {})
        paid = at_first = 0
        for good in stats.basket(ctx.defs):
            amount, price = bought.get(good, 0), eco.prices.get(good, 0)
            paid += amount * min(price, traded.get(good, price))
            at_first += amount * first.get(good, price)
        rows = self.rows.setdefault(island.id, [])
        if paid > 0 and at_first > 0:
            rows.append([paid, at_first])
            del rows[:-TURNS]
        cpi = eco.cpi_history[-1] / 100 if eco.cpi_history else 0.0
        if not rows or cpi <= 0:
            return
        ratio = sum(a for a, _ in rows) / sum(b for _, b in rows)
        self.gap[island.id] = ratio / cpi
        level = min(cpi, ratio * self.cap)
        kept = eco.ext.get(stats.SPENDING)
        if kept is not None and len(kept) == len(rows):  # 入の島: 計算の使う物と同じか
            self.out["checked"] += 1
            self.out["mismatch"] += int(abs(stats.price_level(eco, ctx.config) - level) > 1e-9)

    def after(self, world: Any, config: Any) -> None:
        out = self.out
        row = dict.fromkeys(TRACK, 0.0)
        cpis: list[float] = []
        jobless: list[float] = []
        islands, plans, lines = [], [], []
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            planned = island.regime.get("economy") == "planned"
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
            row["starved"] += int(s.get("population.starved", 0) or 0)
            row["population"] += sum(tile.population for tile in island.tiles)
            row["ships"] += float(s.get("ships", 0) or 0)
            built = [f for f in island.facilities if f.built]
            row["shipping"] += sum(1 for f in built if is_shipping(config, f))
            load = float(s.get("trade.foreign_load", 0) or 0) / QUANTITY_SCALE
            row["foreign_load"] += load
            row["foreign_ships"] += int(load > 0)
            row["food_merchant"] += int(food_merchant.active(island))
            row["planned"] += int(planned)
            jobless.append(float(s.get("unemployment", 0) or 0))
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                cpis.append(cpi)
                for name, key in MONEY.items():
                    value = float(s.get(key, 0) or 0) * 100.0 / cpi
                    row[name] += value
                    if planned and f"planned_{name}" in row:
                        row[f"planned_{name}"] += value
            gap = self.gap.get(island.id)
            if gap is not None:
                islands.append(gap)
                capped = int(gap * self.cap < 1)
                row["capped"] += capped
                if planned:
                    plans.append(gap)
                    row["planned_capped"] += capped
                lines.append([island.id, int(planned), round(gap, 4), round(cpi, 2)])
        row["cpi"] = sum(cpis) / len(cpis) if cpis else 0.0
        row["unemployment"] = sum(jobless) / len(jobless) if jobless else 0.0
        self.gdps.append(row["gdp"])
        out["turns"] += 1
        out["starved"] += int(row["starved"])
        out["real_gdp"] = sum(self.gdps[-50:]) / len(self.gdps[-50:])
        out["population"] = int(row["population"])
        out["cpi_mean"] = row["cpi"]
        out["track"].append([round(row[name], 5) for name in TRACK])
        out["gap"].append([*spread(islands), *spread(plans)])
        if world.turn % EVERY == 0 or world.turn == self.start - 1:
            out["islands"][str(world.turn)] = lines
        self.last = (world.turn, lines)

    def finish(self) -> None:
        turn, lines = self.last
        self.out["islands"][str(turn)] = lines
        turns = range(1, self.out["turns"] + 1)
        self.out["short"] = [
            [round(x, 3) for x in self.short.get(t, [0, 0, 0.0, 0, 0, 0.0])] for t in turns
        ]
        for goods in self.out["short_goods"].values():
            for good, cell in goods.items():
                goods[good] = [round(x, 3) for x in cell]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")
    turns, _ = take(rest, "--turns")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit(f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）")
    cap, rest = take(rest, "--cap")  # 手元の確かめだけで使う（上限の大きさを変える）
    if not hasattr(stats, "price_level"):
        raise SystemExit("切り替えの入っていない版（stats.price_level が無い）")
    record = Record(start)
    record.install()
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        settings = game.config.raw["records"]
        if settings.get("paid_level_turns") != 0:
            raise SystemExit("records.paid_level_turns が初めから入（切の腕が切にならない）")
        if "paid_level_cap" not in settings:
            raise SystemExit("上限の形の入っていない版（records.paid_level_cap が無い）")
        settings["paid_level_cap"] = record.cap = float(cap or settings["paid_level_cap"])
        settings["paid_level_turns"] = TURNS if arm == "on" else 0
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            record.turn = world.turn + 1
            report = run(world)
            record.after(world, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    if record.out["turns"]:
        record.finish()
    out = {"arm": arm, "args": rest, **record.out}
    with open(f"{name}.pl.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    keys = ("real_gdp", "population", "mismatch", "checked")
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in keys}))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".pl.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
