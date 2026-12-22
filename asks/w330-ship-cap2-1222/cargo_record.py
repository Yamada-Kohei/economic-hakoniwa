"""商社の荷の数え方（FX-106、trade.cargo_at_cost）の記録の部品。測りの台本から呼ぶ。読むだけで、計算は
変えない。

どの腕でも、商社の荷の在庫の増減を「島の値段」と「買った値段」の両方で数え、その差を島×ターンごとに残す。
差が分かれば、どの腕の GDP も、両方の数え方に直せる（gdp_price・gdp_cost）。

使い方（台本の中で）:

    from cargo_record import CargoRecord
    record = CargoRecord()
    record.install()                       # load_game の前でも後でもよい（段の関数を包む）
    ...
    report = run(world)                    # いつもの run_turn
    record.turn(world, game.config, game.defs)
    ...
    record.save(f"{name}.cargo.json", f"{name}.cargo.jsonl.gz")   # 前が summary、後ろが large
"""

from __future__ import annotations

import gzip
import json
import statistics
from typing import Any

from hakoniwa_core import gate, stock
from hakoniwa_core.economy import arrears, books, facility_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import accounts as acc
from hakoniwa_core.modules import market as mk
from hakoniwa_core.trade import is_trader, ships
from hakoniwa_core.units import money_of

WARMUP = 24  # 建国の後のこのターンまでは、跳ねを数えない
BEFORE = 6  # 跳ねは、前のこのターン数の GDP の中央値と比べる
JUMPS = (1.3, 1.5, 2.0)  # 中央値のこの倍を超えたら跳ね
SHARES = (1, 5, 10, 50)  # 数え方の差が GDP のこの % 以上
ROW = ["turn", "island", "gdp", "diff", "diff_ship", "ships_made", "cpi", "people", "unemployment"]  # 生の記録の列


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def books_by_good(f: Any) -> dict[str, int]:
    """商社の荷（運ぶ途中を含む）の仕入れ値を財ごとに。trade/traders.py の cargo_book と同じ数え方。"""
    out = {}
    for good, item in f.economy.get("trade", {}).get("goods", {}).items():
        qty, value = item.get("held", (0, 0))
        if qty <= 0:
            continue
        left = stock.total(f.stock, good) + item.get("transit", 0)
        out[good] = value - value * (qty - left) // qty if qty > left else value
    return out


def island_prices(island: Any, defs: Any, config: Any) -> dict[str, int]:
    """在庫の値打ちを数える島の値段の表。上げ止め（FX-110）の入った版では、輸送船だけ海運業の払う一番高い
    値段まで（切の腕では島の値段のまま）。上げ止めのない版では島の値段。"""
    if hasattr(ships, "stock_prices"):
        return ships.stock_prices(island, defs, config)
    return island.economy.prices


def add(d: dict, key: str, value: float = 1) -> None:
    d[key] = d.get(key, 0) + value


class CargoRecord:
    def __init__(self) -> None:
        self.opening: dict[int, dict[int, dict[str, int]]] = {}
        self.diff: dict[int, tuple[int, int]] = {}  # 島 → (差の合計, うち輸送船)。島の値段 − 買った値段
        self.past: dict[int, dict[str, list[tuple[float, float]]]] = {}  # 島 → 数え方 → [(GDP, うち輸送船)]
        self.start: dict[int, dict[str, int]] = {}
        self.rows: list[list] = []
        self.out: dict[str, Any] = {
            "turns": 0,
            "island_turns": {},  # 期間 → 島×ターン
            "diff_share": {},  # "割合|期間" → |差| が GDP のその % 以上の島×ターン
            "diff_ship_share": {},  # 同じ、輸送船の分だけ
            "jumps": {},  # "数え方|倍" → 月の GDP が前の 6 か月の中央値のその倍を超えた島×ターン
            "jumps_ship": {},  # 同じうち、はみ出した分の半分以上が輸送船（島で造った分の額と、商社の船の値差）の物
            "drops": {},  # "数え方|倍" → 前の 6 か月の中央値をその倍で割った額を下回った島×ターン
            "largest": {"price": 0.0, "cost": 0.0},  # いちばん大きい跳ね（倍）
            "rank_moved": 0,  # GDP の順位が数え方で変わった島×ターン
            "rank_moved3": 0,  # 同じ、3 位以上
            "gap_max": 0.0,  # GDP の 2 つの側の食い違い
            "negative": {},  # "reported|price|cost" → GDP がマイナスの島×ターン
            "trader": {},  # "項目|期間" → 商社の合計（物価指数 100 に直した額か、島×ターン）
            "sums": {},  # "項目|期間" → 島の合計（税収・輸入・輸出は物価指数 100 に直した額、失業率は和）
            "real_output": {},  # ターン → 実質の産出（作った量 × 島の初めの値段）の世界の合計
            "population": 0,
            "cpi_mean": 0.0,
        }

    # --- 段を包む（読むだけ） --------------------------------------------------------------------

    def install(self) -> None:
        market, close = mk.Market.run_island, acc.Accounts.run_island

        def market_stage(stage: Any, island: Any, ctx: Any) -> Any:
            self.opening[island.id] = {f.id: books_by_good(f) for f in island.facilities if is_trader(ctx.config, f)}
            return market(stage, island, ctx)

        def accounts_stage(stage: Any, island: Any, ctx: Any) -> Any:
            if island.has_economy:
                self._compare(island, ctx.defs, ctx.config)
            return close(stage, island, ctx)

        mk.Market.run_island = market_stage
        acc.Accounts.run_island = accounts_stage

    def _compare(self, island: Any, defs: Any, config: Any) -> None:
        """商社の荷の在庫の増減の、島の値段と買った値段の差（決算の段の初めの記録から）。"""
        ship = config.get("trade.ship_good")
        prices, flows = island_prices(island, defs, config), books.stock_flows(island)
        opening = self.opening.get(island.id, {})
        total = vessels = 0
        for f in island.facilities:
            if not is_trader(config, f):
                continue
            before, now, moved = opening.get(f.id, {}), books_by_good(f), flows.get(f.id, {})
            for good in {*before, *now, *moved}:
                at_price = money_of(prices.get(good, 0), moved.get(good, 0))
                gap = at_price - (now.get(good, 0) - before.get(good, 0))
                total += gap
                if good == ship:
                    vessels += gap
        self.diff[island.id] = (total, vessels)

    # --- 1 ターンの終わりに数える ------------------------------------------------------------------

    def turn(self, world: Any, config: Any, defs: Any) -> None:
        out, t = self.out, world.turn
        p = period(t)
        out["turns"] += 1
        at_cost = bool(config.get("trade.cargo_at_cost.gdp"))
        ship = config.get("trade.ship_good")
        ranks: list[tuple[int, float, float]] = []
        output = population = cpi_sum = 0.0
        count = 0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s, i = island.stats, island.id
            total, vessels = self.diff.pop(i, (0, 0))
            gdp = float(s.get("gdp", 0) or 0)
            price, cost = (gdp + total, gdp) if at_cost else (gdp, gdp - total)
            add(out["island_turns"], p)
            for name, value in (("reported", gdp), ("price", price), ("cost", cost)):
                if value < 0:
                    add(out["negative"], name)
            base = max(abs(gdp), 1.0)
            for share in SHARES:
                if abs(total) * 100 >= share * base:
                    add(out["diff_share"], f"{share}|{p}")
                if abs(vessels) * 100 >= share * base:
                    add(out["diff_ship_share"], f"{share}|{p}")
            made = float(s.get(f"production.{ship}", 0) or 0)
            made *= island_prices(island, defs, config).get(ship, 0)
            self._jumps(i, t, {"price": price, "cost": cost}, made, vessels)
            ranks.append((i, price, cost))
            out["gap_max"] = max(out["gap_max"], abs(float(s.get("gdp.gap", 0) or 0)))
            cpi = float(s.get("cpi", 0) or 0)
            real = 100.0 / cpi if cpi else 0.0
            self._traders(island, config, p, real)
            taxes = sum(v for k, v in s.items() if k.startswith("fiscal.in.tax"))
            add(out["sums"], f"taxes|{p}", taxes * real)
            add(out["sums"], f"imports|{p}", float(s.get("trade.imports", 0) or 0) * real)
            add(out["sums"], f"exports|{p}", float(s.get("trade.exports", 0) or 0) * real)
            add(out["sums"], f"unemployment|{p}", float(s.get("unemployment", 0) or 0))
            if i not in self.start:
                self.start[i] = initial_prices(defs, config, island.resources)
            output += gate.real_output(s, self.start[i])
            people = sum(tile.population for tile in island.tiles)
            population += people
            if cpi:
                cpi_sum += cpi
                count += 1
            self.rows.append(
                [t, i, round(gdp), total, vessels, round(made), round(cpi, 3), people]
                + [round(s.get("unemployment", 0) or 0, 5)]
            )
        by_price = {r[0]: k for k, r in enumerate(sorted(ranks, key=lambda r: (-r[1], r[0])))}
        by_cost = {r[0]: k for k, r in enumerate(sorted(ranks, key=lambda r: (-r[2], r[0])))}
        moved = [abs(by_price[i] - by_cost[i]) for i in by_price]
        out["rank_moved"] += sum(m >= 1 for m in moved)
        out["rank_moved3"] += sum(m >= 3 for m in moved)
        out["real_output"][str(t)] = round(output, 3)
        out["population"] = int(population)
        out["cpi_mean"] = cpi_sum / count if count else 0.0

    def _jumps(self, i: int, t: int, now: dict[str, float], made: float, vessels: int) -> None:
        past = self.past.setdefault(i, {"price": [], "cost": []})
        # 輸送船の分: 島で造った船の額と、商社の船の値差。値差は、島の値段の数え方では買った月に入り（差がプラス）、
        # 買った値段の数え方では売れた月に入る（差がマイナス）
        ships = {"price": made + max(0, vessels), "cost": made + max(0, -vessels)}
        for name, value in now.items():
            before = past[name]
            if t > WARMUP and len(before) == BEFORE:
                base = statistics.median(v for v, _ in before)
                if base > 0:
                    ratio = value / base
                    extra = ships[name] - statistics.median(v for _, v in before)
                    self.out["largest"][name] = max(self.out["largest"][name], round(ratio, 3))
                    for line in JUMPS:
                        if ratio > line:
                            add(self.out["jumps"], f"{name}|{line}")
                            if extra * 2 >= value - base:
                                add(self.out["jumps_ship"], f"{name}|{line}")
                        if ratio < 1 / line:
                            add(self.out["drops"], f"{name}|{line}")
            past[name] = [*before, (value, ships[name])][-BEFORE:]

    def _traders(self, island: Any, config: Any, p: str, real: float) -> None:
        out = self.out["trader"]
        ids = {f.id for f in island.facilities if is_trader(config, f)}
        if not ids:
            return
        rows = [b for b in island.books if b.facility in ids]
        profit = sum(b.items.get(books.PROFIT, 0) for b in rows)
        for name, item in (("tax", books.TAX), ("dividend", books.DIVIDEND), ("sales", books.SALES)):
            add(out, f"{name}|{p}", sum(b.items.get(item, 0) for b in rows) * real)
        add(out, f"profit|{p}", profit * real)
        add(out, f"debt|{p}", sum(b.debt for b in rows) * real)
        add(out, f"loss_turns|{p}", int(profit < 0))
        add(out, f"stopped_turns|{p}", sum(1 for f in island.facilities if f.id in ids and not f.workers))
        unpaid = sum(arrears.total(island, facility_entity(i), arrears.TAX_ARREARS) for i in ids)
        add(out, f"arrears_turns|{p}", int(unpaid > 0))
        add(out, f"arrears|{p}", unpaid * real)

    # --- 書き出し ---------------------------------------------------------------------------------

    def save(self, summary: str, raw: str | None = None) -> None:
        with open(summary, "w", encoding="utf-8") as fh:
            json.dump(self.out, fh, ensure_ascii=False)
        if raw:
            with gzip.open(raw, "wt", encoding="utf-8") as fh:
                fh.write(json.dumps(ROW) + "\n")
                for row in self.rows:
                    fh.write(json.dumps(row) + "\n")
