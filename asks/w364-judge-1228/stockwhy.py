"""品切れ（関門の stockout と同じ見方）と「売りも買いもあるのに取引なし」（関門の no_trade と同じ見方）の
島×ターンごとに、わけを数える（計算は変えない。読むだけ）。

cells: "体制|50 ターンの区切り|財|島の施設|わけ" → 島×ターン。島で作ったことのある財が、買いたい人がいるのに
売りに出ていない島×ターンを全部数え、関門の件数に入る続き方（直近 12 のうち 10 以上）の分は counted に数える。

- 島の施設: none（作る施設がない）・stop（あるが、このターンに 1 つも作っていない）・run（作っている）
- わけ: no_trader（動いている商社がない）・no_view（港か圏がない）・no_price（圏に値段がない）・no_sale（圏に
  売りがない）・capped（計画経済の値段の上限を超えた）・transit（運ぶ途中）・price（島の値段では引き合わない）・
  export（商社が輸出の荷を持っている）・why:…（注文を出したが買えなかった。商社の item["why"]）・aim0（引き合うが、
  狙う量がまだ 0）・other

gap: 同じ鍵（わけが price の分だけ）→ [数, 島の値段 ÷ 輸入の原価（取り分こみ）の和]
made: "体制|区切り|財" → その財を作ったことのある島×ターン（区切りの最後のターンだけ数える）
stuck: "体制|区切り|財" → [島×ターン, うち売りに出た量が 1 単位に届かない数, 売り手が商社の数, 端数で売り手が商社の数]
spells: 取引なしが 6 ターン以上続いたとき、終わったときに 1 行
  [島, 体制, 財, 始まり, 続いたターン, うち端数のターン, うち商社が売り手のターン, 一番安い売りの指値 ÷ 一番高い
  買いの指値の中央の値（買いの指値がないターンは 0）, 売りに出た量の中央の値]
no_trade: "体制|区切り|財|板" → 取引なしが gate.NO_TRADE_TURNS ターン続いた回数（関門の no_trade の件数と同じ見方）。
  板は、続いたターンの半分を超えて、売り手が海外の商人だけなら merchant・売りが 1 単位に届かなければ dust・ほかは other
episodes: 関門の件数に入る続き方になった品切れごとに、始まりの 14 ターン前からの、その島×財の毎ターンの様子
opened: 商社が新しく現れたとき [島, 体制, 番号, ターン, 前からいた商社の数]
failed: 商社が倒産したとき [島, 体制, 番号, ターン, 現れたターン, 前からいた商社の数, 前の 18 ターンの帳簿]
  帳簿は [ターン, TRADER_ITEMS の順の額, 預金, 借入, 在庫の値打ち, 荷の仕入れ値の大きい財 3 つの
  [財, 向き, 仕入れ値, 1 単位の仕入れ値, 島の値段, 狙う量], 商社の規模]
"""

import collections
import statistics

import hakoniwa_core.modules.market as market_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import gate
from hakoniwa_core.economy import books as B
from hakoniwa_core.trade import traders as T
from hakoniwa_core.units import QUANTITY_SCALE

KEEP = 26
SPELL = 6
BLOCK = 50
TRADER_KEEP = 18
TRADER_ITEMS = (
    B.SALES,
    B.PURCHASES,
    B.WAGES,
    B.FREIGHT,
    B.INVENTORY,
    B.INTEREST,
    B.TARIFF,
    B.PROFIT,
)


def install(out, game_box):
    cells, counted = out.setdefault("cells", {}), out.setdefault("counted", {})
    gap, stuck = out.setdefault("gap", {}), out.setdefault("stuck", {})
    made = out.setdefault("made", {})
    no_trade = out.setdefault("no_trade", {})
    episodes, spells = out.setdefault("episodes", []), out.setdefault("spells", [])
    opened, failed = out.setdefault("opened", []), out.setdefault("failed", [])
    born, trader_ring = {}, {}
    ring, makers, open_ = {}, {}, {}
    # (島, 財) → このターンの (一番安い売り, 一番高い買い, 売り手が海外の商人だけか)。取引のなかった板だけ
    book_of = {}
    orig = gate.Recorder._watch
    clear_book = market_mod.Market._clear_book

    def cleared(self, island, ctx, good, books, official, persons, results, stale):
        clear_book(self, island, ctx, good, books, official, persons, results, stale)
        r = results.get(good)
        if r is None or r.volume > 0 or r.supply <= 0 or r.demand <= 0:
            return
        book = books[good]
        ask = min((o.limit or 0 for o, _ in book.sells), default=0)
        bid = max((o.limit or 0 for o, _ in book.buys), default=0)
        only = all(p.kind == "merchant" for _, p in book.sells)
        book_of[(island.id, good)] = (ctx.turn, ask, bid, only)

    market_mod.Market._clear_book = cleared

    def add(d, k, v=1):
        d[k] = d.get(k, 0) + v

    def makers_of(defs, good):
        if good not in makers:
            makers[good] = {
                (k, r)
                for k, fd in defs.facilities.items()
                for r, rec in fd["recipes"].items()
                if good in rec.get("outputs", {})
            }
        return makers[good]

    def home_side(island, defs, good):
        want = makers_of(defs, good)
        n = run = 0
        for f in island.facilities:
            if f.built and (f.kind, f.recipe) in want:
                n += 1
                run += f.operating_rate > 0
        return ("run" if run else "stop" if n else "none"), n, run

    def why(island, defs, config, found, good, turn):
        ts = [f for f in T.traders_of(island, config, turn) if not T.awaiting_cargo(f)]
        if not ts:
            return "no_trader", None
        p = found.get(good)
        if p is None:
            return "no_view", None
        items = [it for f in ts if (it := T.goods_of(f).get(good))]
        if any(it.get("transit", 0) > 0 for it in items):
            return "transit", None
        planned = T.is_planned(island)
        if p.import_bloc is None:
            return ("capped" if p.import_price_capped else "no_price"), None
        view = T.view_for(island, p.import_bloc) or {}
        if good not in view.get("supply", ()):
            return "no_sale", None
        if not planned and p.import_start <= p.import_price and not p.steady:
            return "price", (p.import_start / p.import_price if p.import_price else 0)
        if any(it.get("dir") == T.EXPORT and it["held"][0] > 0 for it in items):
            return "export", None
        reasons = sorted({str(it.get("why")) for it in items if it.get("why")})
        if reasons:
            return "why:" + "+".join(reasons), None
        if not any(it.get("m", 0) > 0 for it in items):
            return "aim0", None
        return "other", None

    def close(key, regime):
        rows = open_.pop(key, [])
        if len(rows) >= SPELL:
            spells.append(
                [
                    key[0],
                    regime,
                    key[1],
                    rows[0][0],
                    len(rows),
                    sum(x[1] < QUANTITY_SCALE for x in rows),
                    sum(x[2] for x in rows),
                    round(statistics.median(x[3] for x in rows), 3),
                    int(statistics.median(x[1] for x in rows)),
                ]
            )

    def traders_seen(island, turn, regime, config):
        now = T.traders_of(island, config)
        books = {b.facility: b for b in island.books}
        where = {}
        for f in now:
            key = (island.id, f.id)
            where[(f.x, f.y)] = key
            if key not in born:
                born[key] = (
                    turn,
                    sum(1 for g in now if g.id != f.id and (island.id, g.id) in born),
                )
                opened.append([island.id, regime, f.id, *born[key]])
            goods = sorted(
                (
                    [g, it.get("dir"), it["held"][1], T.unit_cost(f, g), it.get("m", 0)]
                    for g, it in T.goods_of(f).items()
                    if it["held"][1] > 0
                ),
                key=lambda x: -x[2],
            )[:3]
            b = books.get(f.id)
            row = [turn, *(b.items.get(k, 0) if b else 0 for k in TRADER_ITEMS)]
            row += [b.deposit, b.debt, b.inventory] if b else [0, 0, 0]
            row.append([[*x[:4], island.economy.prices.get(x[0], 0), x[4]] for x in goods])
            row.append(fac.size_of(f))
            trader_ring.setdefault(key, collections.deque(maxlen=TRADER_KEEP)).append(row)
        for e in island.log:
            args = e.args or {}
            if e.kind != "facility_bankrupt" or args.get("facility") != T_KIND[0]:
                continue
            spot = (args.get("x"), args.get("y"))
            key = where.get(spot) or last_at.get((island.id, spot))
            if key in trader_ring:
                failed.append(
                    [
                        island.id,
                        regime,
                        key[1],
                        turn,
                        *born[key],
                        [list(x) for x in trader_ring[key]],
                    ]
                )
        for spot, key in where.items():
            last_at[(island.id, spot)] = key

    T_KIND = [""]
    last_at = {}

    def watch(self, island, turn, rec, w):
        orig(self, island, turn, rec, w)
        config, defs = game_box["config"], self.defs
        T_KIND[0] = config.get("trade.trader_facility")
        regime = "planned" if T.is_planned(island) else island.regime.get("economy")
        traders_seen(island, turn, regime, config)
        block = (turn - 1) // BLOCK * BLOCK + 1
        if turn % BLOCK == 0:
            for good in w.made:
                add(made, f"{regime}|{block}|{good}")
        found = None
        for m in island.markets:
            good = m.good
            key = (island.id, good)
            if good in w.traded and m.demand > 0 and m.supply > 0 and m.volume <= 0:
                row = stuck.setdefault(f"{regime}|{block}|{good}", [0, 0, 0, 0])
                small = m.supply < QUANTITY_SCALE
                trader = (m.sellers or {}).get("trader", (0, 0))[0] > 0
                row[0] += 1
                row[1] += small
                row[2] += trader
                row[3] += small and trader
                t, ask, bid, only = book_of.get(key, (0, 0, 0, False))
                ratio = ask / bid if t == turn and bid > 0 else 0
                rows = open_.setdefault(key, [])
                rows.append((turn, m.supply, trader, ratio, only and t == turn))
                stalls = good == self.retail and island.stats.get("retail.direct", 0) > 0
                if len(rows) == gate.NO_TRADE_TURNS and not stalls:
                    alone = sum(x[4] for x in rows)
                    dust = sum(x[1] < QUANTITY_SCALE for x in rows)
                    board = "merchant" if alone * 2 > len(rows) else "other"
                    if board == "other" and dust * 2 > len(rows):
                        board = "dust"
                    add(no_trade, f"{regime}|{block}|{good}|{board}")
            elif key in open_:
                close(key, regime)
            if good not in w.made or good == self.retail:
                continue
            gone = m.demand > 0 and m.supply <= 0
            line = None
            tradable = good in game_box["tradable"]
            if (gone or tradable) and found is None:
                found = T.prospects(island, defs, config)
            if tradable:
                p = found.get(good)
                items = [
                    it
                    for f in T.traders_of(island, config, turn)
                    if (it := T.goods_of(f).get(good))
                ]
                line = [
                    turn,
                    m.price,
                    m.demand,
                    m.supply,
                    m.volume,
                    None
                    if p is None
                    else [
                        p.import_bloc,
                        p.import_price,
                        p.import_start,
                        p.import_limit,
                        int(p.steady),
                    ],
                    [
                        [
                            it.get("dir"),
                            it.get("m", 0),
                            it.get("hold"),
                            it["held"][0],
                            it.get("transit", 0),
                            it.get("steady"),
                            it.get("why"),
                        ]
                        for it in items
                    ],
                ]
            if gone:
                reason, ratio = (
                    why(island, defs, config, found, good, turn)
                    if tradable
                    else ("untradable", None)
                )
                side, n, run = home_side(island, defs, good)
                k = f"{regime}|{block}|{good}|{side}|{reason}"
                add(cells, k)
                if ratio is not None:
                    g = gap.setdefault(k, [0, 0.0])
                    g[0] += 1
                    g[1] += ratio
                if sum(w.missing.get(good, [])) >= gate.STOCKOUT_MISSING:
                    add(counted, k)
                if line is not None:
                    line += [side, n, run, reason, None if ratio is None else round(ratio, 3)]
            if line is not None:
                r = ring.setdefault(key, collections.deque(maxlen=KEEP))
                r.append(line)
                if gone and sum(w.missing.get(good, [])) == gate.STOCKOUT_MISSING:
                    episodes.append([island.id, regime, good, turn, [list(x) for x in r]])
        for key in [k for k in open_ if k[0] == island.id and open_[k][-1][0] < turn]:
            close(key, regime)

    gate.Recorder._watch = watch
