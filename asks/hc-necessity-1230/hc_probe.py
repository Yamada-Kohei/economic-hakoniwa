"""家計の電気の段の注文（LB-47 `power.household_curve`。電気に使える額は、必需品の予算の
`power.household_necessity_share` まで。台帳 W-434）を入にする前の測り。計算は変えない（読むだけ）。

腕: --arm off（切。main の既定）、on（初めから入）、mid（切で回した世界を、途中のターンから入にする。--turns 500 なら 301、
300 なら 151 ターン目から。もう動いている公開の世界で入にするのと同じ形）。

数える物（どの腕も同じ。額はどれも、その島の物価指数で割って建国のころの値段にそろえた物）:
- world: 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）。崩れは simulate の出力（<名前>.json）を読む
- track: ターンごとの数の並び（TRACK の順）。short_supply は本当の停電（要る量のうち、売りに出た発電では足りない割合。島の
  平均、%）、short_islands はそれが 5% を超えた島の数、home は一般の家庭に届いた電気の割合（島の平均、%）、unpaid は電気が
  余っているのに払えずに使えなかった割合（同）、bill は家計の電気代 ÷ 家計の使う額の見込み（世界の合計の比、%）、plants と
  plant_size は建っている発電所の数と大きさ（1 社分を 1 として、動かせる分）、power_entries は始まった民営の発電所の工事、
  death_rate は亡くなる人（飢えを除く。1 年に 1,000 人あたり、島の平均）、quality は食事の質（島の平均）、jobless_市場 などは
  経済体制ごとの失業率（島の平均）、islands_市場 などはその体制の島の数
- short_goods: 島で作ったことのある財（小売りは入れない）→ [買い手のいた 島×ターン, うち売りが 0 だった数（品切れ）, 買いたい量の
  うち買えなかった割合の和, 入にするターンから後の同じ 3 つ]
- power: 家計の電気（島×層×ターン。[入にするターンより前, 後]）。cells = 発電が売れ残った数、priced_out = そのうち、電気の値段が
  切の形の指値を超えていて、要る量の 5% も届かなかった数（min-shipment-1227 の目当てと同じ数え方）
- spans: 島ごとに 12 ターンずつの平均（SPAN の順）と、島の気候帯（climate）。入にする前に電気の足りなかった島・電気代の重かった
  島と、寒い島の、その後の暮らしを見る。unpaid は電気が余っているのに払えずに使えなかった割合（%）、bill は家計の電気代 ÷
  使う額の見込み（%）、real_price と fuel_price は電気と燃料の値段（千。物価指数で割った物）、tax は消費税（%）、lit_part と
  jobs_part は幸福度のうち電気の点と仕事の点（幸福度が下がった時に、どの分かを見る）

    python hc_probe.py --arm off|on|mid --scenario plan --seed 1 --turns 500 --name hc-off-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, nature, simulate
from hakoniwa_core.modules.production import Production

ARMS = ("off", "on", "mid")
CURVE = "household_curve"  # power の下
FLIP = {500: 301, 300: 151}  # mid が入になるターン（--turns → このターンの計算から入）
# この形で測る（違えば止める）。power の下
FORM = {CURVE: False, "household_necessity_share": 0.15, "household_share": 0.3}
REGIMES = ("market", "mixed", "planned")
ENTRIES = ("private_entry", "private_entry_small", "private_growth")
WIDTH, DARK, SHORT = 12, 0.05, 0.05
TRACK = (
    "gdp",
    "cpi",
    "population",
    "starved",
    "unemployment",
    "short_supply",
    "short_islands",
    "home",
    "unpaid",
    "bill",
    "price",
    "plants",
    "plant_size",
    "power_entries",
    "death_rate",
    "quality",
    "food_ratio",
    "imports",
    "exports",
    *(f"jobless_{name}" for name in REGIMES),
    *(f"islands_{name}" for name in REGIMES),
)
# 島ごとの 12 ターンの平均に取る統計（名前, 統計の名前, 掛ける数）
SPAN = (
    ("short_supply", "power.short_supply", 100),
    ("home", "power.household.general", 100),
    ("jobless_home", "power.household.jobless", 100),
    ("quality", "happiness_part.food_quality", 1),
    ("food_ratio", "food.ratio", 100),
    ("unemployment", "unemployment", 100),
    ("happiness", "happiness", 1),
    ("lit_part", "happiness_part.power", 1),
    ("jobs_part", "happiness_part.jobs", 1),
    ("price", "price.electricity", 0.001),
    ("unpaid", "power.household_unaffordable", 100),
    ("bill", "probe.bill", 100),
    ("real_price", "probe.electricity", 0.001),
    ("fuel_price", "probe.fuel", 0.001),
    ("tax", "probe.tax", 0.01),
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Power:
    """値段が高くて電気が届かなかった家計の層を、統計（UI-89 の _note_homes）と同じ所で数える。"""

    def __init__(self, start: int) -> None:
        self.start = start
        self.limits: dict[int, int] = {}  # 買い手の id → 切の形（1 本の注文）の指値
        self.cells: dict[str, list] = {}  # 層 → [要る量, 届いた量, 値段が切の形の指値を超えたか]
        self.out: dict[str, list[int]] = {"cells": [0, 0], "priced_out": [0, 0]}

    def install(self) -> None:
        me = self
        market, steps, note = (
            Production._power_market,
            Production._household_steps,
            Production._note_homes,
        )
        limit_of = Production._power_limit

        def power_limit(island, ctx, b, reference, power):
            limit = limit_of(island, ctx, b, reference, power)
            if b.layer:
                me.limits[id(b)] = limit
            return limit

        def household_steps(island, ctx, b, budget, band, power, keep=0):
            me.limits[id(b)] = limit_of(island, ctx, b, 0, power)  # 切の形の指値（注文の前に見る）
            return steps(island, ctx, b, budget, band, power, keep)

        def note_homes(notice, layer_got, buyers, owners, orders, got_of, result):
            if result.supply > result.volume:
                for i, b in enumerate(buyers):
                    if b.layer and b.need > 0:
                        cell = me.cells.setdefault(b.layer, [0, 0, False])
                        cell[0] += b.need
                        cell[1] += got_of[i]
                        cell[2] |= me.limits.get(id(b), result.price) < result.price
            return note(notice, layer_got, buyers, owners, orders, got_of, result)

        def power_market(this, island, runs, ctx, *args, **kwargs):
            me.limits.clear()
            me.cells = {}
            rates = market(this, island, runs, ctx, *args, **kwargs)
            side = int(ctx.turn >= me.start)
            for need, got, over in me.cells.values():
                me.out["cells"][side] += 1
                me.out["priced_out"][side] += int(over and got < DARK * need)
            return rates

        Production._power_limit = staticmethod(power_limit)
        Production._household_steps = staticmethod(household_steps)
        Production._note_homes = staticmethod(note_homes)
        Production._power_market = power_market


class Record:
    def __init__(self, start: int) -> None:
        self.start = start
        self.gdps: list[float] = []
        self.sums: dict[int, dict[int, list]] = {}  # 島 → 12 ターンの番号 → 足し上げ
        self.climate: dict[int, str | None] = {}
        self.out: dict[str, Any] = {
            "start": start,
            "columns": list(TRACK),
            "turns": 0,
            "track": [],
            "starved": 0,
            "real_gdp": 0.0,
            "population": 0,
            "cpi_mean": 0.0,
            "short_goods": {},
        }

    def install(self) -> None:
        goods, start = self.out["short_goods"], self.start
        watch = gate.Recorder._watch

        def watched(gatekeeper: Any, island: Any, turn: int, rec: Any, w: Any) -> None:
            watch(gatekeeper, island, turn, rec, w)
            for m in island.markets:
                if m.good == gatekeeper.retail or m.demand <= 0 or m.good not in w.made:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                cell = goods.setdefault(m.good, [0, 0, 0.0, 0, 0, 0.0])
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= start)

        gate.Recorder._watch = watched

    def after(self, world: Any) -> None:
        out = self.out
        row = dict.fromkeys(TRACK, 0.0)
        lists: dict[str, list[float]] = {k: [] for k in ("cpi", "price")}
        n, paid, planned = 0, 0.0, 0.0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s, n = island.stats, n + 1
            cpi = float(s.get("cpi", 0) or 0)
            people = sum(tile.population for tile in island.tiles)
            deaths = float(s.get("population.deaths", 0) or 0)
            regime = str(island.regime.get("economy"))
            plants = [f for f in island.facilities if f.built and f.kind.endswith("power_plant")]
            short = float(s.get("power.short_supply", 0) or 0)
            row["population"] += people
            row["starved"] += int(s.get("population.starved", 0) or 0)
            row["unemployment"] += 100 * float(s.get("unemployment", 0) or 0)
            row["short_supply"] += 100 * short
            row["short_islands"] += int(short > SHORT)
            row["home"] += 100 * float(s.get("power.household.general", 0) or 0)
            row["unpaid"] += 100 * float(s.get("power.household_unaffordable", 0) or 0)
            row["quality"] += float(s.get("happiness_part.food_quality", 0) or 0)
            row["food_ratio"] += 100 * float(s.get("food.ratio", 0) or 0)
            row["death_rate"] += 12_000 * deaths / people if people else 0.0
            row["plants"] += len(plants)
            row["plant_size"] += sum(fac.size_of(f) * fac.part_of(f) / 1000 for f in plants)
            for entry in island.log:
                if entry.kind in ENTRIES and "power_plant" in json.dumps(entry.args, default=str):
                    row["power_entries"] += 1
            if regime in REGIMES:
                row[f"jobless_{regime}"] += 100 * float(s.get("unemployment", 0) or 0)
                row[f"islands_{regime}"] += 1
            if s.get("price.electricity"):
                lists["price"].append(float(s["price.electricity"]) / 1000)
            paid += float(s.get("households.power", 0) or 0) * (100 / cpi if cpi else 0)
            planned += float(s.get("households.planned", 0) or 0) * (100 / cpi if cpi else 0)
            if cpi:
                lists["cpi"].append(cpi)
                for key, name in (
                    ("gdp", "gdp"),
                    ("imports", "trade.imports"),
                    ("exports", "trade.exports"),
                ):
                    row[key] += float(s.get(name, 0) or 0) * 100 / cpi
            self.climate[island.id] = nature.climate_of(island)
            facts = {**s, "probe.tax": island.policy.consumption_tax}
            if s.get("households.planned"):
                facts["probe.bill"] = float(s.get("households.power", 0) or 0) / float(s["households.planned"])
            for good in ("electricity", "fuel"):
                if cpi and s.get(f"price.{good}"):
                    facts[f"probe.{good}"] = float(s[f"price.{good}"]) * 100 / cpi
            self.span(island.id, regime, world.turn, facts, people, deaths)
        for key in ("unemployment", "short_supply", "home", "unpaid", "quality", "food_ratio"):
            row[key] /= max(1, n)
        row["death_rate"] /= max(1, n)
        for name in REGIMES:
            row[f"jobless_{name}"] /= max(1, row[f"islands_{name}"])
        for key, values in lists.items():
            row[key] = sum(values) / len(values) if values else 0.0
        row["bill"] = 100 * paid / planned if planned else 0.0
        self.gdps.append(row["gdp"])
        out["turns"] += 1
        out["starved"] += int(row["starved"])
        out["real_gdp"] = sum(self.gdps[-50:]) / len(self.gdps[-50:])
        out["population"] = int(row["population"])
        out["cpi_mean"] = row["cpi"]
        out["track"].append([round(row[name], 5) for name in TRACK])

    def span(self, iid: int, regime: str, turn: int, s: Any, people: int, deaths: float) -> None:
        # 入にするターンが箱の始まりになるように、そこから前後に 12 ターンずつ数える
        k = (turn - self.start) // WIDTH
        cell = self.sums.setdefault(iid, {}).setdefault(k, [regime, 0, 0, 0.0, [0.0] * len(SPAN), [0] * len(SPAN)])
        cell[0] = regime
        cell[1] += 1
        cell[2] += people
        cell[3] += deaths
        for i, (_, name, times) in enumerate(SPAN):
            if s.get(name) is not None:
                cell[4][i] += float(s[name]) * times
                cell[5][i] += 1

    def finish(self) -> None:
        for good, cell in self.out["short_goods"].items():
            self.out["short_goods"][good] = [round(x, 3) for x in cell]
        spans = {}
        for iid, boxes in self.sums.items():
            spans[iid] = {
                k: [
                    regime,
                    turns,
                    round(people / turns),
                    round(12_000 * deaths / people, 4) if people else 0.0,
                    *(round(x / m, 4) if m else None for x, m in zip(sums, counts, strict=True)),
                ]
                for k, (regime, turns, people, deaths, sums, counts) in boxes.items()
            }
        self.out["spans"] = {
            "width": WIDTH,
            "columns": ["regime", "turns", "people", "death_rate", *(x[0] for x in SPAN)],
            "climate": self.climate,
            "islands": spans,
        }


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")  # 手元の短い試しだけ
    turns, _ = take(rest, "--turns")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit(f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）")
    record, homes = Record(start), Power(start)
    record.install()
    homes.install()
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        settings = game.config.raw["power"]
        for key, value in FORM.items():
            if settings.get(key) != value:
                raise SystemExit(f"power.{key} が {value!r} でない（{settings.get(key)!r}）")
        settings[CURVE] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            if arm == "mid" and world.turn + 1 == start:
                settings[CURVE] = True
                record.out["flipped"] = start
            report = run(world)
            record.after(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    if record.out["turns"]:
        record.finish()
    out = {"arm": arm, "args": rest, **record.out, "power": homes.out}
    with open(f"{name}.hc.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    keys = ("real_gdp", "population", "cpi_mean", "power")
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in keys}))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".hc.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
