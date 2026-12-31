"""w476-repair-0102 と同じ走りを、同じ種でもう一度回し、畑などの月の帳簿を残す（記録だけ。計算は変えない）。

w476-repair-0102 で、赤字が続いて閉じると決めた民営の畑が 333 → 404 に増えた（増えた分は全部、201 ターン目より後）。その
わけを見る。repair_run.py をそのまま使い、<名前>.farm.json に次を足して書く（値段の付いた数は、どれも物価の高さで割る）:

- months: "種類|体制|段階|期間" → MONTHS の欄の和（種類は farm:穀物・farm:綿花・farm:嗜好・fishing_port・ranch・
  lumber_camp、段階は 0 手作業・1 機械化・2 近代化、期間は 50 ターンごと）
- cases: 赤字が 12 か月続いた時（続くと決めた物も）と、赤字が続いて閉じると決めた時の、施設ごとの記録（CASE の欄）

    python farm_why.py --arm fix --scenario plan --seed 251 --turns 500 --name w476b-fix-full-plan-s251
"""

from __future__ import annotations

import collections
import json
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.economy import books, equipment, producer_services
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.modules import firms

import repair_run

KINDS = ("farm", "fishing_port", "ranch", "lumber_camp")
MONTHS = (
    "施設×月",
    "赤字の月",
    "赤字の月のうち、保守の料金が無ければ赤字でない月",
    "赤字が 12 か月以上続いている月",
    "売上",
    "営業収支",
    "保守の料金",
    "直す代金",
    "賃金",
    "仕入れ（保守も含む）",
    "電気",
    "運賃",
    "預金",
    "働き手",
    "設備の残り",
    "機械の残り",
    "稼働",
    "燃料の手元が 0 の月",
)
CASE = (
    "ターン",
    "島",
    "施設",
    "種類",
    "作り方",
    "体制",
    "段階",
    "大きさ",
    "参入したターン",
    "赤字の続いた月",
    "閉じるか",
    "この月の値段の見通しも赤字か",
    "預金",
    "次の支払い",
    "借り",
    "12 か月の売上",
    "12 か月の営業収支",
    "12 か月の保守の料金",
    "12 か月の直す代金",
    "12 か月の賃金",
    "12 か月の仕入れ",
    "設備の残り",
    "機械の残り",
    "働き手",
    "稼働",
    "実質の値段",
    "この月の全力の利益 ÷ 全力の売上",
)


def sort_of(f: Any) -> str:
    if f.kind != "farm":
        return f.kind
    r = f.recipe
    crop = "綿花" if r.startswith("cotton") else "嗜好" if r.startswith("luxury") else "穀物"
    return f"farm:{crop}"


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    months: dict[str, list[float]] = {}
    cases: list[list[Any]] = []
    fee: collections.Counter[int] = collections.Counter()  # この月の保守の料金（施設の id）
    mend: collections.Counter[int] = collections.Counter()  # この月の直す代金
    past: dict[tuple[int, int], collections.deque[tuple[float, ...]]] = {}
    record, install = producer_services.record, equipment.install

    def recorded(island, f, qty, amount):
        fee[id(f)] += amount
        return record(island, f, qty, amount)

    def installed(defs, f, good, qty, cost):
        if qty > 0:
            mend[id(f)] += cost
        return install(defs, f, good, qty, cost)

    producer_services.record, equipment.install = recorded, installed
    signal = firms.EntryExit._exit_signal

    def watched(island, ctx, f, rate, waiting=False, *, actual_books=None):
        if f.kind not in KINDS or actual_books is None:
            return signal(island, ctx, f, rate, waiting, actual_books=actual_books)
        config = ctx.config
        items = actual_books.get(f.id) or {}
        level = max(1e-9, price_level(island.economy, config))
        paid, spent = fee.pop(id(f), 0), mend.pop(id(f), 0)
        sales, margin = items.get(books.SALES, 0), books.operating_margin(items) if items else 0
        cash = ledger.money(island, firms.facility_entity(f.id))
        machines = fac.machine_ratio(f) if fac.GRADE in f.ext else 0
        # 帳簿の欄: 売上・営業収支・保守・直し・賃金・仕入れ
        money = tuple(
            v / level
            for v in (
                sales,
                margin,
                paid,
                spent,
                items.get(books.WAGES, 0),
                items.get(books.PURCHASES, 0),
            )
        )
        key = (island.id, f.id)
        past.setdefault(key, collections.deque(maxlen=12)).append(money)
        got = signal(island, ctx, f, rate, waiting, actual_books=actual_books)
        streak = f.economy.get("loss_streak", 0)
        line = -firms.part(sales, firms.to_basis(config.get("firms.exit_loss_margin")))
        lose = streak > 0
        eco, grade = island.regime.get("economy"), int(f.ext.get(fac.GRADE, 0))
        when = (ctx.turn - 1) // 50 * 50 + 1
        row = months.setdefault(f"{sort_of(f)}|{eco}|{grade}|{when}", [0] * len(MONTHS))
        values = (
            1,
            int(lose),
            int(lose and margin + paid >= line),
            int(streak >= 12),
            money[0],
            money[1],
            money[2],
            money[3],
            money[4],
            money[5],
            items.get(books.ELECTRICITY, 0) / level,
            items.get(books.FREIGHT, 0) / level,
            cash / level,
            f.workers,
            equipment.condition(f) / 1000,
            machines / 1000,
            f.operating_rate / 1000,
            int(f.economy.get(fac.FUEL_SHARE, fac.FULL) <= 0),
        )
        for i, v in enumerate(values):
            row[i] += v
        rules = config.get("firms")
        closing = got and f.economy.get("idle_turns", 0) < rules["exit_idle_turns"]
        if streak == rules["exit_loss_turns"] or (closing and streak >= rules["exit_loss_turns"]):
            seen = firms.ship_orders.prices_for(ctx.defs, config, f, island.economy.prices)
            outputs = fac.recipe_of(ctx.defs, fac.steady(f))["outputs"]
            look = firms.variable_profit(ctx.defs, config, f, seen, f.economy.get("wage", 0), rate)
            look = firms.dismissal.actual_profit(f, look)
            full = sum(firms.money_of(seen.get(g, 0), q) for g, q in outputs.items())
            poor = look < -firms.part(full, firms.to_basis(rules["exit_loss_margin"]))
            loans = firms.banks.loans_by_borrower(island, firms.facility_entity(f.id))
            debt = sum(firms.banks.outstanding(island, x) for x in loans)
            sums = [round(sum(m[i] for m in past[key])) for i in range(6)]
            main_good = next(iter(outputs), None)
            cases.append(
                [
                    ctx.turn,
                    island.id,
                    f.id,
                    sort_of(f),
                    f.recipe,
                    eco,
                    grade,
                    fac.part_of(f),
                    f.economy.get("entered"),
                    streak,
                    int(bool(got)),
                    int(poor),
                    round(cash / level),
                    round(firms.next_payments(island, ctx.defs, config, f) / level),
                    round(debt / level),
                    *sums,
                    equipment.condition(f),
                    machines,
                    f.workers,
                    f.operating_rate,
                    round(seen.get(main_good, 0) / level, 1),
                    round(look / full, 4) if full else None,
                ]
            )
        return got

    firms.EntryExit._exit_signal = staticmethod(watched)
    code = repair_run.main(argv)
    out = {"欄": {"months": MONTHS, "cases": CASE}, "months": months, "cases": cases}
    with open(f"{name}.farm.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("畑などの帳簿", len(months), "欄・赤字が 12 か月続いた記録", len(cases))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
