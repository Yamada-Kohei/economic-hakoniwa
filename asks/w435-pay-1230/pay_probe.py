"""技術者の賃金の直し（台帳 W-435・W-379）の長い測り。切り替えは 3 つで、どれも既定は切:
LB-52 の `labor.engineer_pay_cap`（①）・`labor.engineer_pay_falls`（②）と、FM-101 の `firms.entry_engineer_pay`（③）。
game.yaml の値を替えるだけで、計算は変えない（数えるのは読むだけ）。

- 腕: --arm off（今の main と同じ）・cap（①②。わけを見分けるため）・all（①②③。判定する形）
- --start T: T ターン目が済んだ所で入にする（もう賃金の上がった世界で、途中から入にする形。それまでは切）

書く物: <名前>.json（simulate の --gate --out。崩れはここから読む）と <名前>.pay.json。「体制|期間」は
体制が market・mixed・planned、期間が 1〜60・61〜120・121〜180・181〜300・301〜 の足し上げ:
- pay: 席に就いた技術者のいる島×ターン・賃金の比（技術者 ÷ 平均の賃金）の対数の和・比が 2・3・5・10・20 倍を超えた島×ターン
- seats: 技術者の席・就いた人・席のある島×ターン・空きのない島×ターン・一般の仕事をしている技術者・仕事のない技術者
- layers: 層ごとの [20 人以上いる島×ターン, 食べた割合が 95% 未満の島×ターン]
- home: 技術者の層の [島×ターン, 人数, 預金（食べ物の月数）, 幸福度, 食事の質・消費財・衣料・し好品の足りた割合,
  1 人あたりの実質の所得]（人数のほかは島×ターンの和）
- power: [電気の買いたい量がある島×ターン, 停電の島×ターン]、plants: 発電所の「種類|止まっているわけ」の施設×ターン
- jobless: [島×ターン, 失業率 20% 超, 失業率の和]、starved: 飢えで亡くなった人
- state_loss: 技術者の席のある国営の施設の赤字（営業収支のマイナス）の実質の額の和
- events: 参入・倒産などの「種類|施設」、built・young: 技術者の席のある施設の「施設」ごとの、建った数と 36 ターン以内の倒産
- pool: 技術者の人数・育った人・引退した人の和（移民はこの差で見る）
- by_turn: 毎ターンの COLUMNS の順の数、last: 終わりのターンの島ごとの [島, 体制, 賃金の比, 席, 就いた人]

    python pay_probe.py --arm all --scenario plan --seed 115 --turns 500 --name w435-all-full-plan-s115
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import books, engineer_pay, household
from hakoniwa_core.economy import households as homes
from hakoniwa_core.modules import population
from hakoniwa_core.state import OWNER_STATE

CAP, FALLS, ENTRY = (
    "labor.engineer_pay_cap",
    "labor.engineer_pay_falls",
    "firms.entry_engineer_pay",
)
ARMS = {"off": (), "cap": (CAP, FALLS), "all": (CAP, FALLS, ENTRY)}
# 土台の値。違う版に当てたら止める
BASE: dict[str, Any] = {
    CAP: False,
    FALLS: False,
    ENTRY: False,
    "trade.steady_import": True,
    "power.staffing.enabled": True,
    "labor.pay_finishing_crew": True,
    "firms.site_by_return": True,
}
OVER = (2, 3, 5, 10, 20)
FEW = 20  # この人数より少ない層は数えない
POWER_SHORT = 0.97  # 売りが買いたい量のこの割合を下回れば停電（w364・w444 の測りと同じ）
YOUNG = 36
PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))
EVENTS = (
    "private_entry", "private_entry_small", "private_growth", "facility_bankrupt",
    "facility_closed", "facility_closing",
)  # fmt: skip
COLUMNS = (
    "turn", "islands", "real_gdp", "population", "cpi", "free", "free_paid", "free_mid", "free_max",
    "free_seats", "free_seated", "free_over20", "free_dark", "starved", "engineers", "underfed",
)  # fmt: skip  # free は計画経済でない島、mid は賃金の比の中央値、engineers・underfed は技術者の層の島の数


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


def set_switch(raw: dict, name: str, value: bool) -> None:
    *path, last = name.split(".")
    for key in path:
        raw = raw[key]
    if not isinstance(raw[last], bool):  # 名前の無い版は KeyError で止まる
        raise SystemExit(f"切り替え {name} の値が真偽でない版")
    raw[last] = value


class Watch:
    def __init__(self, game: Any) -> None:
        self.defs, self.config = game.defs, game.config
        self.power = game.config.get("power.good")
        self.seen: dict[tuple[int, int], int] = {}  # 施設 → 初めて建って見えたターン
        self.at: dict[tuple[int, int, int], tuple[int, int]] = {}  # 島とマス → 施設
        names = (
            "pay", "seats", "layers", "home", "power", "plants", "jobless", "starved",
            "state_loss", "events", "built", "young", "pool",
        )  # fmt: skip
        self.out: dict[str, Any] = {name: {} for name in names}
        self.out |= {"columns": COLUMNS, "by_turn": [], "last": []}

    def add(self, table: str, key: str, *values: float) -> None:
        cell = self.out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            cell[i] += v

    def after(self, world: Any) -> None:
        turn = world.turn
        row = dict.fromkeys(COLUMNS, 0.0) | {"turn": turn}
        ratios, last = [], []
        for island in world.islands.values():
            if not island.has_economy:
                continue
            regime = island.regime.get("economy")
            free, key = regime != "planned", f"{regime}|{period(turn)}"
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            row["islands"] += 1
            row["real_gdp"] += float(s.get("gdp", 0) or 0) * 100 / cpi if cpi else 0.0
            row["cpi"] += cpi
            row["population"] += sum(t.population for t in island.tiles)
            starved = int(s.get("population.starved", 0) or 0)
            row["starved"] += starved
            self.add("starved", key, starved)
            idle = float(s.get("unemployment", 0) or 0)
            self.add("jobless", key, 1, idle > 0.2, idle)
            seats = empty = 0
            for _, n, missing in engineer_pay.vacancies(island):
                seats += n
                empty += missing
            dark = self.outage(island, key)
            ratio = self.wages(island, key, seats, empty)
            hungry = self.homes(island, key, cpi)
            self.firms(island, key, turn, cpi)
            row["engineers"] += hungry is not None
            row["underfed"] += bool(hungry)
            last.append([island.id, regime, ratio and round(ratio, 3), seats, seats - empty])
            if free:
                row["free"] += 1
                row["free_seats"] += seats
                row["free_seated"] += seats - empty
                row["free_over20"] += idle > 0.2
                row["free_dark"] += dark
                if ratio:
                    ratios.append(ratio)
        row["cpi"] /= max(1, row["islands"])
        row["free_paid"] = len(ratios)
        row["free_mid"] = statistics.median(ratios) if ratios else 0.0
        row["free_max"] = max(ratios, default=0.0)
        self.out["by_turn"].append([round(row[c], 3) for c in COLUMNS])
        self.out["last"] = last

    def wages(self, island: Any, key: str, seats: int, empty: int) -> float | None:
        s = island.stats
        if seats:
            pool = s.get("engineers", 0)
            employed, seated = s.get("engineers.employed", 0), s.get("engineers.seated", 0)
            self.add(
                "seats", key, seats, seats - empty, 1, not empty, max(0, employed - seated),
                max(0, pool - employed),
            )  # fmt: skip
        self.add(
            "pool", key, s.get("engineers", 0), s.get("engineers.trained", 0),
            s.get("engineers.retired", 0),
        )  # fmt: skip
        wage, average = s.get("engineers.wage"), island.economy.average_wage
        if not wage or not average:
            return None
        ratio = wage / average
        self.add("pay", key, 1, math.log(ratio), *(ratio > n for n in OVER))
        return ratio

    def outage(self, island: Any, key: str) -> bool:
        dark = False
        for r in island.markets:
            if r.good == self.power and r.demand > 0:
                dark = r.supply < r.demand * POWER_SHORT
                self.add("power", key, 1, dark)
        return dark

    def homes(self, island: Any, key: str, cpi: float) -> bool | None:
        """技術者の層が食べた割合が 95% 未満か（20 人未満なら None）。"""
        hungry = None
        for layer, h in sorted(island.economy.households.items()):
            persons = h.get("persons", 0)
            if persons < FEW:
                continue
            short = h.get(population.FED, 1000) < 950
            self.add("layers", f"{layer}|{key}", 1, short)
            if layer != "engineers":
                continue
            hungry = short
            cost = homes.food_cost(island, self.defs, self.config, persons)
            months = ledger.money(island, household(layer)) / cost if cost else 0.0
            facts = (island.scratch.get("layer_facts") or {}).get(layer) or {}
            income = (island.scratch.get("income") or {}).get(layer, 0)
            self.add(
                "home", key, 1, persons, months,
                float(island.stats.get("layer.engineers.happiness", 0) or 0),
                facts.get("quality", 0), facts.get("consumer_goods", 0) / 1000,
                facts.get("clothing", 0) / 1000, facts.get("luxury", 0) / 1000,
                income / persons * 100 / cpi if cpi else 0.0,
            )  # fmt: skip
        return hungry

    def firms(self, island: Any, key: str, turn: int, cpi: float) -> None:
        items = books.facility_items(island)
        at = {}
        for f in island.facilities:
            if not f.built:
                continue
            if self.power in fac.recipe_of(self.defs, f)["outputs"]:
                self.add("plants", f"{f.kind}|{f.status or 'full'}|{key}", 1)
            if not fac.engineers_needed(self.defs, f.kind):
                continue
            at[island.id, f.x, f.y] = (island.id, f.id)
            if (island.id, f.id) not in self.seen:
                self.seen[island.id, f.id] = turn
                if turn > 1:
                    self.add("built", f"{f.kind}|{key}", 1)
            if f.owner == OWNER_STATE and cpi:
                loss = -books.operating_margin(items.get(f.id, {}))
                if loss > 0:
                    self.add("state_loss", key, loss * 100 / cpi)
        for entry in island.log:
            if entry.kind not in EVENTS:
                continue
            args = entry.args or {}
            self.add("events", f"{entry.kind}|{args.get('facility', '?')}|{key}", 1)
            if entry.kind == "facility_bankrupt":
                spot = (island.id, args.get("x"), args.get("y"))
                born = self.seen.get(at.get(spot) or self.at.get(spot) or (0, 0))
                if born and 1 < born and turn - born <= YOUNG:
                    self.add("young", f"{args.get('facility')}|{key}", 1)
        for spot in [k for k in self.at if k[0] == island.id]:
            del self.at[spot]
        self.at |= at


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=sorted(ARMS), required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--turns", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--islands", type=int, default=0, help="既定は場面ごとの数")
    ap.add_argument("--start", type=int, default=0, help="このターンが済んだ所で入にする")
    a, more = ap.parse_known_args()  # 知らない指定は simulate へ渡す（写しから続ける試し --load など）
    began, box, original = time.time(), [], simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in BASE.items():
            if game.config.get(key) != value:
                raise SystemExit(f"土台が違う: {key} = {game.config.get(key)!r}（{value!r} のはず）")

        def switch_on() -> None:
            for name in ARMS[a.arm]:
                set_switch(game.config.raw, name, True)

        if not a.start:
            switch_on()
        watch = Watch(game)
        box.append((game, watch))
        run = game.engine.run_turn

        def run_turn(world):
            if a.start and world.turn == a.start:
                switch_on()
            report = run(world)
            watch.after(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    argv = ["--scenario", a.scenario, "--seed", str(a.seed), "--turns", str(a.turns)]
    argv += ["--islands", str(a.islands)] if a.islands else []
    code = simulate.main([*argv, *more, "--gate", "--out", f"{a.name}.json"])
    game, watch = box[0]
    out = watch.out | vars(a) | {
        "switches": {key: game.config.get(key) for key in BASE},
        "seconds": round(time.time() - began),
    }  # fmt: skip
    with open(f"{a.name}.pay.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    print("simulate の戻り値", code, a.arm, a.scenario, "種", a.seed, out["seconds"], "秒")
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{a.name}{x}") for x in (".json", ".pay.json")) else 1


if __name__ == "__main__":
    sys.exit(main())
