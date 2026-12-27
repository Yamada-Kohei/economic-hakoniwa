"""体制ごとの輸入の注文・荷の行き先・圏の値段・外貨を数える（読むだけ。計算は変えない）。

計画経済の島の長い品切れが、市場経済の島の商社だけを替える決まり（FX-111）で増えるわけを分ける
ための記録。

orders: "体制|50 ターンの区切り|財" → [輸入の注文を出そうとした回数, 買いたい量, 注文に出た量]
why: "体制|区切り|財|わけ" → [回数, 注文に出なかった量]（わけは注文を作った所の item["why"]。
  圏の値段が上限を超えた・引き合わないは price、外貨は money・fx_priority、扱える重さは
  capacity など）
ended: "体制|区切り|財|わけ" → 貿易の段の終わりに、輸入の向きで狙う量のある商社×ターン
  （わけは圏の約定まで見た後の物。sellers は圏の売りが足りない）
shipped: "区切り|財|売り手の体制>買い手の体制|種類" → 船に積んだ量（種類は bloc か contract）
prices: "区切り|財" → [圏×ターン, 値段の比の和（初めの値段に対する比を、その圏の全部の財の比の
  平均で割った物）, 売りに出た量, 買いたい量, 約定した量]
money: "体制|区切り" → [島×ターン, 輸出 ÷ GDP の和, 輸入 ÷ GDP の和, 外貨の持ち高 ÷ GDP の和,
  輸出の計画の額 ÷ GDP の和, 融通で借りたい額・借りた額・借りきれなかった額 ÷ GDP の和,
  融通の返済に回した額 ÷ GDP の和, 融通の借りの残り ÷ GDP の和, 輸出の計画の財の数の和,
  実質 GDP の和, 人口の和, 計画経済の行列の長さ plan.queue の和]
idle: 計画経済の島で、売りも買いもあるのに約定のない板（どちらかが海外の商人だけの板は除く）が
  6・24・96 ターン続いたときの板の中身
  [島, 財, ターン, 続いたターン, 値段, [買い手の種類, 指値, 量] の多い順 5 つ, [売り手の種類,
  指値, 量] の多い順 3 つ, 商社の財の状態 [向き, 狙う量, 手元, 運ぶ途中, 売れ残ったターン, わけ]]
"""

from __future__ import annotations

import hakoniwa_core.modules.market as market_mod
from hakoniwa_core import gate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import swap, traders_of
from hakoniwa_core.trade import traders as T

BLOCK = 50


def install(out, box):
    import hakoniwa_core.modules.trade as tm

    orders, why = out.setdefault("orders", {}), out.setdefault("why", {})
    ended, shipped = out.setdefault("ended", {}), out.setdefault("shipped", {})
    prices, money = out.setdefault("prices", {}), out.setdefault("money", {})
    idle, stuck = out.setdefault("idle", []), {}
    start = {}
    clear_book = market_mod.Market._clear_book

    def cleared(self, island, ctx, good, books, official, persons, results, stale):
        clear_book(self, island, ctx, good, books, official, persons, results, stale)
        r, key = results.get(good), (island.id, good)
        if r is None or r.volume > 0 or r.supply <= 0 or r.demand <= 0 or not T.is_planned(island):
            stuck.pop(key, None)
            return
        stuck[key] = stuck.get(key, 0) + 1
        sides = (books[good].buys, books[good].sells)
        if stuck[key] not in (6, 24, 96) or any(
            all(p.kind == "merchant" for _, p in rows) for rows in sides
        ):
            return
        shown = [
            sorted(([p.kind, o.limit, o.quantity] for o, p in rows), key=lambda x: -x[2])[:n]
            for rows, n in zip(sides, (5, 3), strict=True)
        ]
        items = [
            [it.get(k, 0) for k in ("dir", "m", "held", "transit", "age", "why")]
            for f in traders_of(island, ctx.config)
            if (it := T.goods_of(f).get(good))
        ]
        idle.append([island.id, good, ctx.turn, stuck[key], r.price, *shown, items])

    market_mod.Market._clear_book = cleared
    stage = tm._Round
    order0, ship0, bloc0 = stage._import_order, stage._ship, stage._record_bloc

    def block(turn):
        return (turn - 1) // BLOCK * BLOCK + 1

    def regime(island):
        return "planned" if T.is_planned(island) else island.regime.get("economy")

    def add(table, key, values):
        row = table.setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def import_order(self, island, f, entity, item, good, bloc, left, money_left):
        split = self.splits.get((island.id, f.id, good))
        if split is None:
            want = T.import_want(self.config, item, T.is_planned(island))
        else:
            want = split.parts[bloc["id"]][0]
        order = order0(self, island, f, entity, item, good, bloc, left, money_left)
        if want > 0:
            got = order.quantity if order is not None else 0
            key = f"{regime(island)}|{block(self.turn)}|{good}"
            add(orders, key, [1, want, got])
            if got < want:
                add(why, f"{key}|{item.get('why')}", [1, want - got])
        return order

    def ship(self, seller, buyer, good, batches, f, entity, kind, *args, **kwargs):
        key = f"{block(self.turn)}|{good}|{regime(seller)}>{regime(buyer)}|{kind}"
        shipped[key] = shipped.get(key, 0) + sum(q for _, q in batches)
        return ship0(self, seller, buyer, good, batches, f, entity, kind, *args, **kwargs)

    def record_bloc(self, bloc, good, price, result, volume):
        bloc0(self, bloc, good, price, result, volume)
        if not start:
            start.update(initial_prices(self.defs, self.config))
        ratios = [p / start[g] for g, p in bloc["prices"].items() if start.get(g)]
        if start.get(good) and ratios:
            mean = sum(ratios) / len(ratios)
            values = [1, price / start[good] / mean, result.supply, result.demand, volume]
            add(prices, f"{block(self.turn)}|{good}", values)

    stage._import_order, stage._ship, stage._record_bloc = import_order, ship, record_bloc
    watch0 = gate.Recorder._watch

    def watch(self, island, turn, rec, w):
        watch0(self, island, turn, rec, w)
        config = box["config"]
        r, b = regime(island), block(turn)
        for f in traders_of(island, config, turn):
            for good, item in T.goods_of(f).items():
                if item.get("dir") == T.IMPORT and item.get("m", 0) > 0:
                    key = f"{r}|{b}|{good}|{item.get('why')}"
                    ended[key] = ended.get(key, 0) + 1
        s = island.stats
        gdp = max(1, s.get("gdp", 0))
        loans = [
            sum(v for k, v in s.items() if k.startswith(f"fx.plan_borrow.{name}."))
            for name in ("want", "got", "short")
        ]
        owed = sum(
            fxrates.to_own(island, int(currency), sum(rows.values()))
            for currency, rows in (island.ext.get("trade") or {}).get(swap.OWED, {}).items()
        )
        values = [
            s.get("trade.exports", 0),
            s.get("trade.imports", 0),
            s.get("fx.holdings", 0),
            s.get("plan.export_earn", 0),
            *loans,
            s.get("fx.plan_borrow.service", 0),
            owed,
        ]
        row = [1, *(v / gdp for v in values), s.get("plan.export_goods", 0)]
        cpi = float(s.get("cpi", 0) or 0)
        row.append(gdp * 100 / cpi if cpi else 0.0)
        row += [sum(t.population for t in island.tiles), s.get("plan.queue", 0.0)]
        add(money, f"{r}|{b}", row)

    gate.Recorder._watch = watch


def finish(out):
    """小数を丸める（出力を小さくする）。"""
    for name in ("prices", "money"):
        out[name] = {k: [round(x, 4) for x in v] for k, v in out[name].items()}
