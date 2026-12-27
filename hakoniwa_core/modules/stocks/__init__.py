"""株式市場の段（stocks。設計書 16 株式市場。段 1 の 1b: 上場と、月 1 回の株の売り買いの土台）。

全島の段で、集める（collect）→ 一度に決める（resolve）→ 各島に返す（apply）の形にします（タブ 1
OV-09）。段 1 では島ごとに閉じていますが、段 3 で外国の注文が同じ板に並ぶので、初めからこの形です。
置き場所は ``firms_funds``（配当）の後、``entry_exit``（参入）の前。その月の決算と配当が済んでから
売り買いし、集まったお金を同じ月の参入が使います。

- 切り替え ``stocks.enabled`` が切なら、何もしません（SM-25）。
- 取引所が動いていない月（建っていない・人手がない・閉鎖の途中・計画経済）は、上場も売り買いもなく、
  値段は前の月のままです（SM-05）。
- 上場（SM-06・07）: 条件を満たす企業のうち、お金が要る企業（出資を集める順の 1d が印を付ける）と、
  株主の資本家階級の預金が暮らしの分を割ったときの企業が、1 か月に
  ``stocks.listings_per_turn`` 社まで上場します。今の株主が持ち株の ``stocks.ipo_float`` を
  売り出し、初めの値段の基準は値踏み、値幅は初回だけ ``stocks.ipo_band``。1 株の値踏みが額面より
  大きければ、先に株を等しく分けます。
- 売り買い（SM-09・10）: 銘柄ごとに月 1 回の板寄せ（market/auction.py）。基準の値段は前の月の値段、
  約定しなければ気配を次の基準にします。代金は預金で動き、買い手と売り手が手数料を取引所に払います。
  注文は ``SOURCES`` に足した関数が作ります（1b は上場の売り出しだけ。家計の注文は 1c が足す）。
  買い注文は払える分だけを出す決まりで、払えない約定は作りません（念のため、払える株数までに切る）。
- 上場をやめる（SM-08）: 建った施設がなくなった・債務超過が ``stocks.delist_turns`` 続いた。
  その月の売り買いの前に外します。株と株主は残ります。国有化と企業が消えたときは、企業の記録ごとなくなります。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import OWNERS, Payer, funds, household, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.market import auction
from hakoniwa_core.registry import OrderFailed, OrderHandler, Registry, WorldStage
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, Facility, IslandState, LogEntry
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, part, to_basis


@dataclass(frozen=True)
class Quote:
    """株の注文。limit が None の注文は指値なし（買いは値幅の上端、売りは下端まで受ける）。"""

    holder: str
    quantity: int
    limit: int | None = None
    priority: int = 0
    quoted: bool = True  # 偽: 指値が決まった割引で付いた売り（公募など）。気配に数えない


@dataclass
class Book:
    """1 つの銘柄のこの月の板。"""

    number: int
    reference: int  # 基準の値段（前の月の値段。上場の月は値踏み）
    width: int  # 値幅（1 万分の 1）
    buys: list[Quote] = field(default_factory=list)
    sells: list[Quote] = field(default_factory=list)
    listing: bool = False  # この月に上場する
    times: int = 1  # 上場の前に株を分ける倍率（株式分割）
    offering: int = 0  # 企業がこの月に売り出す新しい株の数（公募増資。SM-15）
    # 層の中の入れ替わり（SM-36）: 持ち手 → (この月に層の中の人が手放す株数, 層の値踏み, 板に売りを
    # 出したか)
    turnover: dict[str, tuple[int, int, bool]] = field(default_factory=dict)


@dataclass
class Plan:
    """島のこの月の注文（collect の結果）。"""

    open: bool
    books: dict[int, Book] = field(default_factory=dict)


@dataclass
class Settled:
    """1 つの銘柄の、この月の受け渡しの結果（_settle）。"""

    volume: int = 0  # 動いた株数（同じ層の中で持ち主が替わった分も数える）
    fees: int = 0
    sold: dict[str, int] = field(default_factory=dict)  # 売り手 → ほかの持ち手へ売れた株数
    inner: dict[str, int] = field(default_factory=dict)  # 層 → 層の中で持ち主が替わった株数


@dataclass
class Outcome:
    """1 つの銘柄の板寄せの結果。"""

    price: int  # 約定の値段（約定がなければ気配。注文が片側だけなら基準の値段）
    volume: int
    demand: int
    supply: int
    fills: list[tuple[str, str, int]] = field(default_factory=list)  # (買い手, 売り手, 株数)


# 注文を作る関数（島・段の文脈・この月の板）。板の buys・sells に注文を足す。島の状態は書き換えない
Source = Callable[[IslandState, StageContext, dict[int, Book]], None]
SOURCES: list[Source] = []


def _selling(book: Book, holder: str) -> bool:
    return any(q.holder == holder and q.quantity > 0 for q in book.sells)


def _living_sales(
    island: IslandState,
    ctx: StageContext,
    books: dict[int, Book],
    layer: str,
    held: dict[int, int],
    values: dict[int, int],
) -> None:
    """暮らしのための売り（SM-14）: 次の月の支出の見込みに預金が足りない層は、足りない分の株を、
    値幅の下端まで受ける注文で売る。持っている銘柄に、下端の値段で数えた持ち高の割合で分ける。
    売りに出した分は held から引く。

    資本家階級は、前の月に新しい会社の出資に足りなかった額の分も売りに出す（SM-16）。こちらは
    投げ売りにしない: 指値は公募と同じ割引（基準の値段 × (1 − stocks.offering_discount)）で、自分の
    値踏み values を同じだけ割り引いた値段より安くは売らない。その値段で数えた持ち高の割合で
    分ける。出資が足りない月が続いても、値段が値踏みを大きく割って下がり続けることがない。"""
    holder = household(layer)
    need = stocks.shortfall(island, ctx.defs, ctx.config, layer)
    if need > 0 and held:
        lows = {n: auction.band(books[n].reference, books[n].width)[0] for n in held}
        _spread(books, holder, held, need, lows, None)
    if layer != OWNERS:
        return
    wanted = stocks.owners_raise(island, ctx.turn)
    rest = {n: count for n, count in held.items() if count > 0}
    if wanted > 0 and rest:
        limits = {}
        for n in rest:
            book = books[n]
            limit = stocks.offer_price(ctx.config, max(book.reference, values[n]))
            if limit <= auction.band(book.reference, book.width)[1]:  # 値幅の中で売れる銘柄だけ
                limits[n] = limit
        _spread(books, holder, held, wanted, limits, limits)


def _spread(
    books: dict[int, Book],
    holder: str,
    held: dict[int, int],
    need: int,
    prices: dict[int, int],
    limits: dict[int, int] | None,
) -> None:
    """need の額に届く株数を、prices の値段で数えた持ち高の割合で銘柄に分けて売りに出す（切り上げ。
    持ち株まで）。limits がなければ指値なし、あれば指値つき（気配に数えない）。出した分は held
    から引く。"""
    numbers = sorted(n for n in prices if held.get(n, 0) > 0)
    total = sum(held[n] * prices[n] for n in numbers)
    for number in numbers:
        if total <= need:
            count = held[number]
        else:
            count = min(held[number], -(-need * held[number] // total))  # 切り上げ
        if count > 0:
            if limits is None:
                books[number].sells.append(Quote(holder, count))  # 指値なし（下端まで受ける）
            else:
                books[number].sells.append(Quote(holder, count, limits[number], quoted=False))
            held[number] -= count


def household_orders(island: IslandState, ctx: StageContext, books: dict[int, Book]) -> None:
    """家計の層の注文（SM-11〜14）。層ごとに、暮らしのための売り、値踏みより高い値段での売り、
    回せるお金での段の買い注文を板に足す。

    - 値踏み（SM-12）は層ごとの上乗せで数える。上乗せの小さい層ほど高く値踏みするので、層の間で
      売り買いが起きる。
    - 買い: 値段 P で持ちたい額は「回せるお金 × 銘柄の重み × 割安の度合い」。銘柄の重みは割安な順
      （値踏み ÷ 基準の値段）で、1 銘柄は stocks.weight_cap まで。重みの合計は 1 以下で、手数料の
      分を先に引くので、約定を合わせても回せるお金を超えない（SM-10）。
    - 売り: 自分の値踏みより高い値段でだけ、値段が上がるほど多く手放す。
    - 同じ板に売りを出している層（上場の月の売り出し・暮らしのための売り）は、その板に買いを
      出さない。
    """
    config, defs = ctx.config, ctx.defs
    if not books:
        return
    worths = co.net_worths(island)
    cheap_from = config.get("stocks.cheap_from")
    cap = config.get("stocks.weight_cap")
    steps = config.get("stocks.order_steps")
    fee = to_basis(config.get("stocks.fee"))
    turnover = to_basis(config.get("stocks.turnover"))
    layers = sorted(island.economy.households)
    worth_of = {
        layer: {
            n: max(  # 上場の月は株を分けた後の 1 株で数える
                1,
                stocks.fair_value(
                    island, config, n, stocks.premium_of(config, layer), worths.get(n, 0)
                )
                // book.times,
            )
            for n, book in books.items()
        }
        for layer in layers
    }
    prices: dict[int, list[int]] = {}
    for number, book in books.items():
        low, high = auction.band(book.reference, book.width)
        found = set(stocks.price_steps(book.reference, low, high, steps))
        if book.listing or book.offering:
            # 上場の月と公募の月は、売り出しの指値でも買いを出す（売り出しの値段を見て買う）
            found |= {q.limit for q in book.sells if q.limit is not None and low <= q.limit <= high}
        # 層の中の入れ替わりの売りの指値（層の値踏み。SM-36）でも買いを出す（段のすき間に落ちて
        # すれ違わないように）
        found |= {v for layer in layers if low <= (v := worth_of[layer][number]) <= high}
        prices[number] = sorted(found)
    # 資本家階級が出資のお金を作るために株を売る月（SM-16）は、その銘柄の板に入れ替わりの売りを
    # 並べない（同じ買い手を先に取らない。公募の月も同じ）
    raising = stocks.owners_raise(island, ctx.turn) > 0
    for layer in layers:
        holder = household(layer)
        values = worth_of[layer]
        held: dict[int, int] = {}
        for number, book in books.items():
            rec = co.record(island, number)
            assert rec is not None
            count = shares.held(rec, holder) * book.times
            if count > 0 and not _selling(book, holder):
                held[number] = count
        _living_sales(island, ctx, books, layer, held, values)
        # 売り出し・暮らしのための売りを出している板には買いを出さない（値踏みより高い段の売りは別）
        open_books = [n for n in sorted(books) if not _selling(books[n], holder)]
        # 層の中の入れ替わり（SM-36）: 働いている層の持ち株の決めた割合は、層の中の人が自分の都合で
        # 手放す。板には「前の月の値段と層の値踏みの低いほう」の指値で出す（前の月の値段より安くは
        # 出さないので、この売りだけで値段は下がらない。値段が層の値踏みより高い銘柄は、値踏みまで
        # 下げて出す）。売れ残りは、その月の値段で同じ層のほかの人が引き受ける（_turnover）
        if layer != OWNERS and not island.economy.households[layer].get("jobless"):
            for number in open_books:
                count = part(held.get(number, 0), turnover)
                if count <= 0:
                    continue
                book = books[number]
                rec = co.record(island, number)
                assert rec is not None
                crowded = raising and shares.held(rec, household(OWNERS)) > 0
                listed = not (book.listing or book.offering or crowded)
                book.turnover[holder] = (count, values[number], listed)
                if listed:
                    held[number] -= count
                    limit = min(book.reference, values[number])
                    book.sells.append(Quote(holder, count, limit))
        for number in sorted(held):  # 値踏みより高い値段で手放す
            for price, count in stocks.sell_steps(
                values[number], held[number], prices[number], cheap_from
            ):
                books[number].sells.append(Quote(holder, count, price))
        money = stocks.investable(island, defs, config, layer) * BASIS // (BASIS + fee)
        if layer == OWNERS and raising:
            money = 0  # 出資のお金を作るために株を売る月は、預金で株を買わない（SM-16）
        if money <= 0 or not open_books:
            continue
        ratios = {n: values[n] / max(1, books[n].reference) for n in open_books}
        whole = sum(ratios.values())
        for number in open_books:
            budget = int(money * min(cap, ratios[number] / whole))
            rec = co.record(island, number)
            have = shares.held(rec, holder) * books[number].times
            # 出ている株（と、この月に売り出される新しい株）より多くは買えない
            out = shares.issued(rec) * books[number].times + books[number].offering
            # 板の買いは層の純増分だけ（今の持ち株を超える分）。層の中の入れ替わりで手放された
            # 株の引き受けは、板の後の _turnover（買いに入れると、ほかの売り手から買ったうえに
            # 引き受けもして、持ちたい株数を超える）
            for price, count in stocks.buy_steps(
                budget, values[number], have, prices[number], cheap_from, out
            ):
                books[number].buys.append(Quote(holder, count, price))


SOURCES.append(household_orders)


def pick_listings(island: IslandState, ctx: StageContext) -> list[int]:
    """この月に上場する企業（SM-06）: 条件を満たし、お金が要る印のある企業（番号の順）と、株主の
    資本家階級の預金が暮らしの分を割っているときの、資本家階級が株を持つ企業（純資産の大きい順）。"""
    from hakoniwa_core.economy.households import owners_spare

    config = ctx.config
    limit = config.get("stocks.listings_per_turn")
    found = stocks.candidates(island, config, ctx.turn)
    if not found or limit <= 0:
        return []
    picked = sorted(n for n in found if stocks.WANTS in (co.record(island, n) or {}))
    name = household(OWNERS)
    if OWNERS in island.economy.households and owners_spare(island, ctx.defs, config) <= 0:
        for number in found:
            rec = co.record(island, number)
            if number not in picked and rec is not None and shares.held(rec, name) > 0:
                picked.append(number)
    worths = co.net_worths(island)
    ready = [n for n in picked if _can_pay_listing(island, ctx, n, worths.get(n, 0))]
    return ready[:limit]


def _can_pay_listing(island: IslandState, ctx: StageContext, number: int, worth: int) -> bool:
    """上場の料金を今の預金で払える企業か（払えない企業は上場しない。料金を払わずに上場させない）。"""
    book = listing_book(island, ctx, number, worth)
    rec = co.record(island, number)
    assert rec is not None
    fee = stocks.listing_fee(ctx.config, book.reference * shares.issued(rec) * book.times)
    return stocks.can_pay(island, co.entity(number), fee)


def listing_book(island: IslandState, ctx: StageContext, number: int, worth: int) -> Book:
    """上場する企業の初めの板: 基準の値段は値踏み（SM-12）、値幅は stocks.ipo_band、今の株主が
    持ち株の stocks.ipo_float を売り出す（SM-07）。1 株の値踏みが額面より大きければ、先に株を
    等しく分ける倍率も決める。

    売り出しは、基準の値段から stocks.ipo_discount だけ下までの間を段に分け、値段が高いほど多く出す
    （基準の値段でぜんぶ、下の端では出さない）。買い手が少ない月に、わずかな株のために値幅の下端まで
    値段を下げて売ることをしない（現実の上場でも、需要が弱ければ売り出しを減らす）。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    par = config.get("stocks.par")
    value = stocks.fair_value(island, config, number, stocks.base_premium(config), worth)
    times = -(-value // par) if value > par else 1
    reference = max(1, value // times)
    width = stocks.tick_width(reference, to_basis(config.get("stocks.ipo_band")))
    book = Book(number, reference, width, listing=True)
    book.times = times
    share = to_basis(config.get("stocks.ipo_float"))
    limits = stocks.offer_steps(reference, config.get("stocks.ipo_discount"), steps(config))
    for holder, count in sorted(shares.register(rec).items()):
        if holder.startswith(stocks.BANK):
            continue  # 銀行（担保で取った株）は売り出さず、全部を指値なしで売る（bank_quotes）
        offered = part(count * times, share)
        for k, limit in enumerate(limits):  # 段ごとに等しく（端数は高い段に寄せる）
            piece = offered * (k + 1) // len(limits) - offered * k // len(limits)
            if piece > 0:
                book.sells.append(Quote(holder, piece, limit))
    return book


def steps(config: Any) -> int:
    return max(1, config.get("stocks.order_steps"))


def make_plan(island: IslandState, ctx: StageContext) -> Plan | None:
    """島のこの月の板（島の状態は書き換えない）。切り替えが切の島・経済のない島は None。"""
    config = ctx.config
    if not stocks.enabled(config) or not island.has_economy:
        return None
    plan = Plan(stocks.exchange_open(island, ctx.defs, config, ctx.turn))
    if not plan.open:
        return plan
    raw = co.net_worths(island, floor=False)
    for number in stocks.listed(island):
        rec = co.record(island, number)
        assert rec is not None
        if stocks.delist_reason(island, config, number, raw.get(number, 0)) is not None:
            continue  # この月に上場をやめる企業は、売り買いの前に外す（SM-08）
        # 値段の付かない月をはさんだ銘柄（取引所が閉じていた後など）は、休んだ月の分だけ広い値幅
        price = max(1, rec.get(stocks.PRICE, 1))
        band = stocks.tick_width(price, stocks.band_width(config, rec, ctx.turn))
        plan.books[number] = Book(number, price, band)
    worths = co.net_worths(island)
    for number in pick_listings(island, ctx):
        plan.books[number] = listing_book(island, ctx, number, worths.get(number, 0))
    for number, book in plan.books.items():
        offering_quote(island, ctx, number, book)
        bank_quotes(island, number, book)
    for source in SOURCES:
        source(island, ctx, plan.books)
    return plan


def offering_quote(island: IslandState, ctx: StageContext, number: int, book: Book) -> None:
    """前の月までに予告した公募（SM-15）の新しい株を、企業の売り注文として板に足す。値段は基準の
    値段から stocks.offering_discount だけ割り引いた指値、株数は集める額に届く数（切り上げ）。
    上場の月は、株を分けた後の 1 株で数える。"""
    rec = co.record(island, number)
    assert rec is not None
    offer = rec.get(stocks.OFFERING)
    if offer is None or offer["turn"] >= ctx.turn:
        return
    price = stocks.offer_price(ctx.config, book.reference)
    count = -(-offer["amount"] // price)
    if count > 0:
        book.offering = count
        book.sells.append(Quote(co.entity(number), count, price, quoted=False))


def bank_quotes(island: IslandState, number: int, book: Book) -> None:
    """担保で取った株を持つ銀行は、全部を指値なしで売りに出す（値幅の下端まで受ける。SM-20。現実の
    担保の処分。売りが値段を下げ、ほかの借り手の担保も減る。歯止めは掛け目と値幅）。"""
    rec = co.record(island, number)
    assert rec is not None
    for holder, count in sorted(shares.register(rec).items()):
        if holder.startswith(stocks.BANK) and count > 0:
            book.sells.append(Quote(holder, count * book.times))


def clear_book(book: Book) -> Outcome:
    """1 つの銘柄を板寄せにかける（SM-09）。"""
    buys = [auction.Order(q.quantity, q.limit, q.priority) for q in book.buys if q.quantity > 0]
    sells = [auction.Order(q.quantity, q.limit, q.priority) for q in book.sells if q.quantity > 0]
    buyers = [q.holder for q in book.buys if q.quantity > 0]
    sellers = [q.holder for q in book.sells if q.quantity > 0]
    result = auction.clear(buys, sells, book.reference, width=book.width)
    fills = [
        (buyers[b], sellers[s], quantity)
        for b, s, quantity in auction.match(result.bought, result.sold)
    ]
    price = result.price if result.volume > 0 else quote(book, result.low, result.high)
    return Outcome(price, result.volume, result.demand, result.supply, fills)


def quote(book: Book, low: int, high: int) -> int:
    """約定しなかった月の気配（SM-09）: 前の月の値段（基準の値段）より高い買いの指値があれば、その
    いちばん高い値段（買い手はその値段まで払うと言っているのに、売る人がいない）。安い売りの指値が
    あれば、そのいちばん安い値段。どちらもなければ基準の値段のまま。値幅の中に収める。

    指値のない注文（暮らしのための売りなど、いくらでもよいから売りたい注文）は、値段の見立てを
    持たないので気配には数えない。買い手がいない月に、わずかな投げ売りだけで値段が毎月値幅
    いっぱい下がり続けることがない。財の市場の気配（売りと買いの指値の真ん中）と違い、売りと買いの
    指値が基準の値段をはさんでいる月は動かさない（値段が月ごとに上下に振れないように）。

    上場の月に初めの値段が付かなかったときは、基準の値段（値踏み）のまま（売り出しの段は基準の
    値段から下へ決まった形で並べたもので、売れなかったことのほかに値段の見立てを足さない）。"""
    middle = min(max(book.reference, low), high)
    if book.listing:
        return middle
    bids = [q.limit for q in book.buys if q.quantity > 0 and q.limit is not None]
    # 公募などの、基準の値段から決まった割引で付けた指値（quoted が偽）は見立てではないので除く
    asks = [q.limit for q in book.sells if q.quantity > 0 and q.limit is not None and q.quoted]
    if bids and min(max(bids), high) > middle:
        return min(max(bids), high)
    if asks and max(min(asks), low) < middle:
        return max(min(asks), low)
    return middle


class Stocks(WorldStage):
    name = "stocks"
    moves = True

    def collect(self, island: IslandState, ctx: StageContext) -> Plan | None:
        return make_plan(island, ctx)

    def resolve(self, requests: dict[int, Any], ctx: StageContext) -> dict[int, Any]:
        results: dict[int, Any] = {}
        for island_id in sorted(requests):
            plan = requests[island_id]
            if plan is None:
                continue
            outcomes = {n: clear_book(plan.books[n]) for n in sorted(plan.books)}
            results[island_id] = (plan, outcomes)
        return results

    def apply(self, island: IslandState, result: Any, ctx: StageContext) -> None:
        if result is None:
            return
        plan, outcomes = result
        config = ctx.config
        venue = stocks.exchange(island, config)
        _delist(island, ctx)  # 売り買いの前に（やめる企業の板は作っていない）
        value = volume = fees = raised = 0
        volumes: dict[int, int] = {}
        if plan.open and venue is not None:
            for number in sorted(plan.books):
                book, outcome = plan.books[number], outcomes[number]
                rec = co.record(island, number)
                if rec is None or rec[co.OWNER] != OWNER_PRIVATE:
                    continue
                if book.listing:
                    fees += _list(island, ctx, venue, number, book)
                elif not shares.is_listed(rec):
                    continue
                issued, paid = _issue(island, ctx, venue, number, book, outcome)
                raised += issued * outcome.price
                fees += paid
                done = _settle(island, ctx, venue, number, outcome)
                # 値段: 受け渡しがあればその値段。板寄せでかみ合わなかった月は気配（SM-09）。
                # 板寄せではかみ合ったのに 1 株も受け渡せなかった月は、成り立たなかった値段を
                # 残さず前のまま
                if done.volume > 0 or issued > 0 or outcome.volume <= 0:
                    rec[stocks.PRICE] = outcome.price
                value += done.volume * outcome.price
                fees += done.fees
                # 層の中の入れ替わりの残り（SM-36）。値段を決めた後に、その値段で数える
                inner, paid = _turnover(island, ctx, venue, number, book, done)
                value += inner * rec[stocks.PRICE]
                fees += paid
                volume += done.volume + inner
                volumes[number] = done.volume + inner
            # 取引所が動いた月は、売り買いのなかった銘柄もその月の値段として記録する（国有化の
            # 値段の平均。取引所が動かなかった月は数えない）
            # 上場企業は、上場を続ける料金（時価総額の年 stocks.annual_fee の 1 か月分）を毎月払う
            # （上場した月は上場の料金を払っているので次の月から。SM-04）
            for number in stocks.listed(island):
                rec = co.record(island, number)
                assert rec is not None
                stocks.record_price(config, rec)
                rec[stocks.QUOTED] = ctx.turn
                if rec.get(shares.LISTED) != ctx.turn:
                    due = stocks.upkeep_fee(config, stocks.market_cap(island, number))
                    due = min(due, co.spare(island, number))  # 未払いの税の分は残す
                    fees += stocks.charge(island, config, venue, co.entity(number), due)
        for number in stocks.listed(island):  # 銘柄ごとのこの月の受け渡した株数（画面の表）
            rec = co.record(island, number)
            assert rec is not None
            rec[stocks.VOLUME] = volumes.get(number, 0)
        _drop_offerings(island, ctx)  # 板に載った公募は _issue が片付けている
        if stocks.owners_raise(island, ctx.turn):  # 売りに出した（か、売れる株がなかった）ので消す
            island.economy.finance.pop(stocks.RAISE, None)
        if venue is not None:
            # 取引所が動かなかった月も、収入 0 の月として数える（職員の数は直近の収入に合わせる）
            stocks.record_fees(venue, fees)
        stats = island.stats
        stats["stocks.open"] = 1 if plan.open else 0
        stats["stocks.listed"] = len(stocks.listed(island))
        stats["stocks.market_cap"] = stocks.total_cap(island)
        stats["stocks.volume"] = volume
        stats["stocks.turnover"] = value
        stats["stocks.fees"] = fees
        stats["stocks.raised"] = raised
        # 指数と株主の内訳（SM-23）
        stats["stocks.index"] = round(stocks.update_index(island, config), 2)
        for group, held in stocks.holder_values(island).items():
            stats[f"stocks.held.{group}"] = held


def _list(island: IslandState, ctx: StageContext, venue: Facility, number: int, book: Book) -> int:
    """企業を上場させる（SM-07）。上場の料金（払えた額）を返す。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    shares.split_shares(rec, book.times)
    rec[shares.LISTED] = ctx.turn
    rec[stocks.PRICE] = book.reference
    rec.pop(stocks.WANTS, None)
    rec.pop(stocks.INSOLVENT, None)
    fee = stocks.listing_fee(config, book.reference * shares.issued(rec))
    paid = stocks.charge(island, config, venue, co.entity(number), fee)
    island.log.append(
        LogEntry(
            "stock_listed",
            {"firm": co.display_name(island, ctx.defs, number), "price": book.reference},
        )
    )
    return paid


def _affordable(island: IslandState, config: Any, buyer: str, price: int, quantity: int) -> int:
    """buyer が代金と手数料を払える株数（quantity まで）。"""
    have = funds.available(island, Payer(buyer))
    rate = to_basis(config.get("stocks.fee"))
    # 手数料は切り捨てなので、割り算の見積もり（必ず払える数）から 1 株ずつ足して確かめる
    count = min(quantity, have * BASIS // max(1, price * (BASIS + rate)))
    while count < quantity:
        cost = (count + 1) * price
        if cost + stocks.trade_fee(config, cost) > have:
            break
        count += 1
    return max(0, count)


def _settle(
    island: IslandState, ctx: StageContext, venue: Facility, number: int, outcome: Outcome
) -> Settled:
    """約定した売り買いの株・代金・手数料を動かす（SM-10）。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    done = Settled()
    issuer = co.entity(number)
    for buyer, seller, quantity in outcome.fills:
        # 動かす前に全部確かめる（途中で止まって、代金だけ・株だけが動いた状態を残さない）
        if seller == issuer:  # 企業が売り出す新しい株は _issue が出す
            continue
        if buyer == seller and not buyer.startswith(household("")):
            continue
        if buyer != seller and not (
            stocks.can_trade(number, buyer) and stocks.can_sell(number, seller)
        ):
            continue
        # 層の中で持ち主が替わった株は名簿に残っているので、同じ株を 2 回売らないように引く
        quantity = min(quantity, shares.held(rec, seller) - done.inner.get(seller, 0))
        quantity = _affordable(island, config, buyer, outcome.price, quantity)
        if quantity <= 0:
            continue
        amount = quantity * outcome.price
        fee = stocks.trade_fee(config, amount)
        if buyer == seller:
            # 同じ層の中の売り買い（入れ替わり。SM-36）: 株もお金も層の中で動くだけで、手数料を
            # 買い手と売り手の分だけ払う
            done.inner[seller] = done.inner.get(seller, 0) + quantity
        else:
            shares.transfer(island, number, seller, buyer, quantity, "equity_transfer")
            funds.pay(island, Payer(buyer), seller, amount, stocks.TRADE_JOURNAL)
            done.sold[seller] = done.sold.get(seller, 0) + quantity
        done.fees += stocks.charge(island, config, venue, buyer, fee)
        done.fees += stocks.charge(island, config, venue, seller, fee)
        if seller.startswith(stocks.BANK):  # 担保で取った株の代金は、貸し倒れの戻り
            stocks.book_recovery(island, seller, amount)
        done.volume += quantity
    return done


def _turnover(
    island: IslandState,
    ctx: StageContext,
    venue: Facility,
    number: int,
    book: Book,
    done: Settled,
) -> tuple[int, int]:
    """層の中の入れ替わり（SM-36）のうち、板で売れなかった分を、同じ層のほかの人がその月の値段で
    引き受ける。(持ち主が替わった株数, 手数料) を返す。

    手放す人と引き受ける人は同じ層なので、層の持ち株も預金も変わらない（名簿もお金も動かさない）。
    売り買いの株数に数え、手数料を買い手と売り手の分だけ払う。引き受けるのは、その月の値段が
    層の値踏み以下のときだけ（値踏みより高い値段では、同じ見立ての人は買わない）で、層の預金で
    代金を払える株数まで。

    板に売りを出した月は、板で売れた分（同じ層の買いとかみ合った分と、ほかの持ち手へ売れた分）を
    先に引く。板に出した売りは指値がいちばん安い（前の月の値段か値踏み）ので、その持ち手の売れた
    株は、まずこの分から売れたものとして数える。板の買いは層の純増分だけなので、ほかの売り手から
    買った株は、引き受けとは別（引かない）。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    price = rec.get(stocks.PRICE, 0)
    volume = fees = 0
    for holder in sorted(book.turnover):
        count, value, listed = book.turnover[holder]
        rest = count
        if listed:
            rest = count - min(count, done.inner.get(holder, 0) + done.sold.get(holder, 0))
        rest = min(rest, shares.held(rec, holder))
        if rest <= 0 or not 0 < price <= value:
            continue
        rest = _affordable(island, config, holder, price, rest)
        if rest <= 0:
            continue
        fee = stocks.trade_fee(config, rest * price)
        fees += stocks.charge(island, config, venue, holder, fee)
        fees += stocks.charge(island, config, venue, holder, fee)
        volume += rest
    return volume, fees


def _issue(
    island: IslandState,
    ctx: StageContext,
    venue: Facility,
    number: int,
    book: Book,
    outcome: Outcome,
) -> tuple[int, int]:
    """公募増資の払い込み（SM-15）。(出した株数, 手数料) を返す。

    売り出した新しい株のうち、板寄せで買い手が付き、買い手が代金と手数料を払える分だけ払い込んで
    株を出す（代金は企業に入り、買い手の出資の勘定になる）。その株数が売り出した数の
    stocks.offering_min に届かなければ取りやめ（お金も株も動かさない）。売れ残りがあったときと
    取りやめたときは、stocks.offering_retry_turns の間は出し直さない（残りは共同出資などの次の
    道で集める）。"""
    if book.offering <= 0:
        return 0, 0
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    issuer = co.entity(number)
    offer = rec.pop(stocks.OFFERING, None)
    name = co.display_name(island, ctx.defs, number)
    price = outcome.price
    wanted: dict[str, int] = {}
    for buyer, seller, quantity in outcome.fills:
        if seller == issuer and quantity > 0 and buyer != issuer:
            wanted[buyer] = wanted.get(buyer, 0) + quantity
    bought = {
        buyer: _affordable(island, config, buyer, price, quantity)
        for buyer, quantity in wanted.items()
        if stocks.can_trade(number, buyer)
    }
    sold = sum(bought.values())
    if sold <= 0 or sold < stocks.offering_floor(config, book.offering):
        rec[stocks.OFFER_STOP] = ctx.turn
        island.log.append(LogEntry("stock_offering_cancelled", {"firm": name}))
        return 0, 0
    fees = 0
    for buyer in sorted(bought):
        quantity = bought[buyer]
        if quantity <= 0:
            continue
        amount = quantity * price
        fee = stocks.trade_fee(config, amount)
        funds.pay(island, Payer(buyer), issuer, amount, "capital_injection")
        ledger.create(island, buyer, ledger.EQUITY, issuer, amount, "capital_injection")
        shares.issue(rec, buyer, quantity)
        fees += stocks.charge(island, config, venue, buyer, fee)
        fees += stocks.charge(island, config, venue, issuer, fee)
    args = {"firm": name, "shares": sold, "amount": sold * price}
    if offer is not None:
        args["facility"] = offer["kind"]
    if sold < book.offering:  # 売れ残り: 売れた分だけ出し、しばらく出し直さない
        rec[stocks.OFFER_STOP] = ctx.turn
        args["offered"] = book.offering
        island.log.append(LogEntry("stock_offered_part", args))
    else:
        island.log.append(LogEntry("stock_offered", args))
    return sold, fees


def _drop_offerings(island: IslandState, ctx: StageContext) -> None:
    """前の月までに予告したのに、この月の板に載らなかった公募を取りやめる: 取引所が動かなかった・
    上場をやめた・まだ上場していない企業がこの月に上場できなかった。どれも取りやめた月を残し、
    stocks.offering_retry_turns は出し直さない（上場できない企業が毎月予告し直して、ほかの企業の
    公募や共同出資をふさがない）。"""
    for key, rec in island.economy.firms.items():
        offer = rec.get(stocks.OFFERING)
        if offer is None or offer["turn"] >= ctx.turn:
            continue
        del rec[stocks.OFFERING]
        rec[stocks.OFFER_STOP] = ctx.turn
        if not shares.is_listed(rec):
            rec.pop(stocks.WANTS, None)
        name = co.display_name(island, ctx.defs, int(key))
        island.log.append(LogEntry("stock_offering_dropped", {"firm": name}))


def _delist(island: IslandState, ctx: StageContext) -> None:
    """上場をやめる決まり（SM-08）: 建った施設がなくなった企業と、債務超過が
    stocks.delist_turns 続いた企業。株と株主は残る。"""
    numbers = stocks.listed(island)
    if not numbers:
        return
    worths = co.net_worths(island, floor=False)
    for number in numbers:
        rec = co.record(island, number)
        assert rec is not None
        worth = worths.get(number, 0)
        reason = stocks.delist_reason(island, ctx.config, number, worth)
        if worth < 0:
            rec[stocks.INSOLVENT] = rec.get(stocks.INSOLVENT, 0) + 1
        else:
            rec.pop(stocks.INSOLVENT, None)
        if reason is None:
            continue
        stocks.delist(rec)
        name = co.display_name(island, ctx.defs, number)
        island.log.append(LogEntry("stock_delisted", {"firm": name, "reason": reason}))


def exchange_entry(island: IslandState, ctx: StageContext) -> Facility | None:
    """民間の証券取引所の参入（参入の段が呼ぶ。SM-04）: 条件がそろえば資本家階級の出資で開く。"""
    defs, config = ctx.defs, ctx.config
    if stocks.entry_block(island, defs, config, ctx.turn) is not None:
        return None
    pos = stocks.exchange_spot(island, defs, config)
    assert pos is not None
    return stocks.open_exchange(island, defs, config, pos, OWNER_PRIVATE)


# --- 遊ぶ人の命令（SM-04） ---------------------------------------------------------------


def check_open_exchange(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    reason = stocks.state_block(island, defs, config)
    if reason is not None:
        raise OrderFailed(reason)


def open_stock_exchange(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国が命令で証券取引所を開く（国営。遊ぶ人が早く市場を開きたいとき。SM-04）。場所は民間が
    開くときと同じ決まり（首都に近い空いたオフィス街。なければ区画のない平地を 1 つオフィス街に
    する）。建物の工事はなく、その月に開く（民間が開くときと同じ）。国が運転資金を出資する。"""
    defs, config = ctx.defs, ctx.config
    check_open_exchange(island, payload, defs, config)
    pos = stocks.exchange_spot(island, defs, config)
    assert pos is not None
    stocks.open_exchange(island, defs, config, pos, OWNER_STATE)


def check_exchange_license(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    reason = stocks.license_block(island, defs, config, bool(payload.get("revoke")))
    if reason is not None:
        raise OrderFailed(reason)


def grant_exchange_license(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """混合経済で、民間の証券取引所を許す（許した印を残す。条件がそろった月に、参入の段で資本家
    階級の出資で開く。開いたら印は消える。``revoke`` で取り消す。SM-04）。"""
    check_exchange_license(island, payload, ctx.defs, ctx.config)
    state = stocks.state_of(island)
    if payload.get("revoke"):
        state.pop(stocks.LICENSE, None)
        island.log.append(LogEntry("exchange_license_revoked", {}))
        return
    state[stocks.LICENSE] = True
    island.log.append(LogEntry("exchange_license_granted", {}))


def register(registry: Registry) -> None:
    registry.add_stage(Stocks())
    registry.add_order(
        OrderHandler(
            "open_stock_exchange", execute=open_stock_exchange, check_settings=check_open_exchange
        )
    )
    registry.add_order(
        OrderHandler(
            "grant_exchange_license",
            execute=grant_exchange_license,
            check_settings=check_exchange_license,
        )
    )
