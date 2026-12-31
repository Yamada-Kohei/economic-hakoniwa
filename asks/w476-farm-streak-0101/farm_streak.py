"""w476-farm-why-1231 と同じ走りを、同じ種でもう一度回し、赤字の続いた月の中身を月ごとに残す（記録だけ。計算は変えない）。

w476-farm-why-1231 で、赤字の続きが 12 か月に届いた民営の畑は、201 ターン目から後で 114 → 190 回に増えた。赤字の月の数は
同じなのに、続きだけが長くなっている。そのわけを見る。farm_why.py をそのまま使い、<名前>.streak.json に次を足して書く
（値段の付いた数は、どれも物価の高さで割る）:

- counts: "種類|体制|期間" → COUNTS の欄（期間は 50 ターンごと）
- ends: "種類|体制|期間|続いた月|終わり方" → 回数。終わり方は、休み（動かず売り上げも無く、費用も無い月）・在庫売り（動かず、
  在庫を売って黒字か 0 の月）・育ち（蒔き直しの間）・黒字（動いて黒字か 0 の月）
- cases: 赤字の続きで閉じると決めた時・続きが 12 か月に届いた時・動かなくて閉じると決めた時の、終わりの 24 か月の帳簿
  [種類, 体制, 段階, ターン, 島, 施設, わけ（loss・loss12・idle）, 動かない月, 赤字の続き, 24 か月の列（TRACE の欄）]

    python farm_streak.py --arm fix --scenario plan --seed 251 --turns 500 --name w476s-fix-full-plan-s251
"""

from __future__ import annotations

import collections
import json
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import books, equipment, producer_services
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.modules import firms

import farm_why

COUNTS = (
    "施設×月",
    "赤字の月",
    "赤字の月のうち、動かず売り上げも無い月",
    "赤字の月のうち、動かず在庫を売った月",
    "赤字の月のうち、保守の料金が無ければ赤字でない月",
    "赤字の月のうち、動かず売り上げも無く、保守の料金が無ければ赤字でない月",
    "動かず売り上げも無く、赤字でもない月",
    "赤字の続きが 12 か月に届いた回数",
    "保守の料金を費用に数えない時に、続きが 12 か月に届く回数",
    "動かず売り上げも無い月を数えず、続きも切らない時に、12 か月に届く回数",
    "動かず売り上げも無い月で、続きが切れる時に、12 か月に届く回数",
    "赤字の続きで閉じると決めた数",
    "動かなくて閉じると決めた数",
)
TRACE = (
    "売上",
    "営業収支",
    "保守の料金",
    "直す代金",
    "賃金",
    "仕入れ（保守も含む）",
    "在庫の増減",
    "電気と運賃",
    "稼働",
    "働き手",
    "設備の残り",
    "機械の残り",
    "作った物の在庫（全力の何か月分か）",
    "実質の値段",
    "目標の割合",
    "預金",
)


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    counts: dict[str, list[int]] = {}
    ends: collections.Counter[str] = collections.Counter()
    cases: list[list[Any]] = []
    fee: collections.Counter[int] = collections.Counter()
    mend: collections.Counter[int] = collections.Counter()
    past: dict[tuple[int, int], collections.deque[list[float]]] = {}
    # 施設ごとの、3 通りの数え方の続き [保守を数えない, 休みを飛ばす, 休みで切れる]
    other: dict[tuple[int, int], list[int]] = {}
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
        if f.kind not in farm_why.KINDS or actual_books is None:
            return signal(island, ctx, f, rate, waiting, actual_books=actual_books)
        config = ctx.config
        items = actual_books.get(f.id) or {}
        level = max(1e-9, price_level(island.economy, config))
        paid, spent = fee.pop(id(f), 0), mend.pop(id(f), 0)
        sales, margin = items.get(books.SALES, 0), books.operating_margin(items) if items else 0
        line = -firms.part(sales, firms.to_basis(config.get("firms.exit_loss_margin")))
        before = f.economy.get("loss_streak", 0)
        growing = bool(f.economy.get(fac.SOWN))
        got = signal(island, ctx, f, rate, waiting, actual_books=actual_books)
        streak, idle = f.economy.get("loss_streak", 0), f.economy.get("idle_turns", 0)
        lose = streak > 0
        rest = f.operating_rate <= 0 and sales <= 0
        only_fee = lose and margin + paid >= line
        key = (island.id, f.id)
        outputs = fac.recipe_of(ctx.defs, fac.steady(f))["outputs"]
        good = next(iter(outputs), None)
        full = max(1, outputs.get(good, 0)) if good else 1
        trace = past.setdefault(key, collections.deque(maxlen=24))
        trace.append(
            [
                round(sales / level),
                round(margin / level),
                round(paid / level),
                round(spent / level),
                round(items.get(books.WAGES, 0) / level),
                round(items.get(books.PURCHASES, 0) / level),
                round(items.get(books.INVENTORY, 0) / level),
                round((items.get(books.ELECTRICITY, 0) + items.get(books.FREIGHT, 0)) / level),
                f.operating_rate,
                f.workers,
                equipment.condition(f),
                fac.machine_ratio(f) if fac.GRADE in f.ext else 0,
                round(stock.total(f.stock, good) / full, 2) if good else 0,
                round(island.economy.prices.get(good, 0) / level, 1) if good else 0,
                f.economy.get("target", fac.FULL),
                round(ledger.money(island, firms.facility_entity(f.id)) / level),
            ]
        )
        need = config.get("firms.exit_loss_turns")
        eco = island.regime.get("economy")
        when = (ctx.turn - 1) // 50 * 50 + 1
        sort = farm_why.sort_of(f)
        row = counts.setdefault(f"{sort}|{eco}|{when}", [0] * len(COUNTS))
        runs = other.setdefault(key, [0, 0, 0])
        was = list(runs)
        runs[0] = runs[0] + 1 if lose and not only_fee else 0
        runs[1] = runs[1] if rest and not waiting else (runs[1] + 1 if lose else 0)
        runs[2] = runs[2] + 1 if lose and not rest else 0
        row[0] += 1
        row[1] += lose
        row[2] += lose and rest
        row[3] += lose and f.operating_rate <= 0 and sales > 0
        row[4] += only_fee
        row[5] += only_fee and rest
        row[6] += rest and not lose
        row[7] += streak == need
        for i in range(3):
            row[8 + i] += runs[i] == need and was[i] == need - 1
        by_idle = got and idle >= config.get("firms.exit_idle_turns")
        by_loss = got and not by_idle and streak >= need
        row[11] += by_loss
        row[12] += by_idle
        if before > 0 and not lose:
            how = "育ち" if growing else "休み" if rest else "在庫売り" if f.operating_rate <= 0 else "黒字"
            ends[f"{sort}|{eco}|{when}|{min(before, 24)}|{how}"] += 1
        if by_loss or by_idle or streak == need:
            why = "loss" if by_loss else "idle" if by_idle else "loss12"
            grade = int(f.ext.get(fac.GRADE, 0))
            cases.append(
                [sort, eco, grade, ctx.turn, island.id, f.id, why, idle, streak, [list(m) for m in trace]]
            )
        return got

    firms.EntryExit._exit_signal = staticmethod(watched)
    code = farm_why.main(argv)
    out = {"欄": {"counts": COUNTS, "trace": TRACE}, "counts": counts, "ends": ends, "cases": cases}
    with open(f"{name}.streak.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("赤字の続き", len(counts), "欄・帳簿を残した施設", len(cases))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
