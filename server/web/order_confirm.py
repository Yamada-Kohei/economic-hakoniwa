"""命令の打ち間違いの確かめ（UI-75・W-264）。

命令を足すとき、打ち間違いに見えるもの（相場から大きく離れた指値、1 ターンの生産より多い量など）
と、取り壊しのように戻せない命令にだけ、確かめの文を返す。画面・JSON API・MCP の道具は、みな命令の
列を置き換える API（PUT .../orders）を通るので、そこで新しく足した命令にこの文があれば、
`confirm: true` の付いていない送りは並べずに文を返す（server/web/api.py の orders）。命令の確かめ
（POST .../orders/check）も同じ文を返す。

目安は命令の種類ごとの表 RULES に書く。値段の目安は、買う指値が相場の PRICE_HIGH 倍以上、売る
指値が相場の PRICE_LOW 倍以下。相場は直近のターンの市場の記録の値段で、値段の種類（約定・気配・
持ち越し）を文に添え、記録のない財（未観測）は値段を確かめない。契約の値段は契約の通貨で書くので、自国通貨に
直してから自国の相場と比べる（レートのない通貨は確かめない）。量の目安は、市場から買う・市場へ売る
命令は「1 ターンの生産と、市場の 1 ターンの売買の量の多いほう」、国の倉庫から売る命令は「倉庫の今の
在庫」。毎ターン続く命令（決まった売り買い・契約）は、文にそのことを添える。

ターンの計算は変えない（市場の記録・統計・島の状態を読むだけ。UI-02）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core import stock
from hakoniwa_core.naming import facility_name
from hakoniwa_core.state import IslandState
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, from_milli
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import display
from server.world import models as m

PRICE_HIGH = 2  # 買う指値がこの倍以上なら確かめる
PRICE_LOW = 0.5  # 売る指値がこの倍以下なら確かめる

# 打ち間違いに見える命令と戻せない命令を、確かめずに並べようとしたときの答え（UI-75）。428 は
# 「条件（ここでは confirm: true）を付けて送り直す」という意味の状態。並べずに確かめの文を返す
CONFIRM_STATUS = 428
CONFIRM_TEXT = gettext_lazy(
    "打ち間違いに見える命令か、戻せない命令があります。confirm の文を読み、このままでよければ "
    "confirm: true を付けて同じ列を送り直してください（まだ並べていません）"
)

# 相場の値段の種類ごとの、文に添える説明。持ち越し（直近のターンに売り買いがなかった）は、最後に
# 約定した値段を相場にし、一度も約定していなければ未観測と同じに値段を確かめない
PRICE_LABELS = {
    "trade": gettext_lazy("直近のターンに約定した値段"),
    "quote": gettext_lazy("直近のターンの気配。売り買いが折り合わず、約定していない値段"),
    "carry": gettext_lazy("持ち越し。直近のターンは売り買いがなく、最後に約定した{date}の値段"),
}


@dataclass
class Market:
    """財の相場。price は計算の単位、volume は直近のターンの売買の量（1 単位で数えた量）、label は
    値段の種類の説明（PRICE_LABELS）。"""

    price: int
    kind: str
    volume: float
    label: str


@dataclass
class Context:
    """確かめに読む島の値（市場の記録と統計は、初めて要るときに読む）。"""

    island: m.Island
    state: IslandState
    _markets: dict[str, Market | None] | None = None
    _records: dict[str, MarketRecord] | None = None
    _before: dict[str, MarketRecord] = field(default_factory=dict)
    _stats: dict[str, float] | None = None
    _currency: str | None = None

    @property
    def currency(self) -> str:
        if self._currency is None:
            self._currency = (self.island.names or {}).get("currency_symbol", "")
        return self._currency

    @property
    def stats(self) -> dict[str, float]:
        if self._stats is None:
            self._stats = display.latest_stats(self.island)[1]
        return self._stats

    def market(self, good: str) -> Market | None:
        """財の相場（直近のターンの市場の記録から）。値段を確かめられなければ None。"""
        if self._markets is None:
            self._markets = {}
            self._records = {}
            last = (
                MarketRecord.objects.filter(island=self.island)
                .order_by("-turn")
                .values_list("turn", flat=True)
                .first()
            )
            if last is not None:
                before = {}
                for r in MarketRecord.objects.filter(island=self.island, turn__in=[last, last - 1]):
                    (self._records if r.turn == last else before)[r.good] = r
                self._before = before
        if good not in self._markets:
            self._markets[good] = self._read(good)
        return self._markets[good]

    def _read(self, good: str) -> Market | None:
        assert self._records is not None
        record = self._records.get(good)
        if record is None:  # 未観測
            return None
        kind = display.price_kind(record, self._before.get(good))
        volume = from_milli(record.volume)
        if kind == "carry":
            traded = (
                MarketRecord.objects.filter(
                    island=self.island, good=good, volume__gt=0, turn__lt=record.turn
                )
                .order_by("-turn")
                .first()
            )
            if traded is None or traded.price <= 0:
                return None
            label = str(PRICE_LABELS["carry"]).format(date=display.turn_text(traded.turn))
            return Market(traded.price, kind, volume, label)
        if kind not in PRICE_LABELS or record.price <= 0:
            return None
        return Market(record.price, kind, volume, str(PRICE_LABELS[kind]))

    def production(self, good: str) -> float:
        return self.stats.get(f"production.{good}", 0.0)

    def stock(self, good: str) -> float:
        return from_milli(stock.total(self.state.warehouse, good))


# --- 文の部品 -----------------------------------------------------------------------------


def _goods_name(good: str) -> str:
    return get_game().defs.name("goods", good, display.defs_lang(get_game().defs))


def _qty(good: str, units: float) -> str:
    """1 単位で数えた量を、見せる単位の文に（例「1,200 トン」。書き方は UI-116 の量の決まり）。"""
    defs = get_game().defs
    text = display.quantity_text(defs.shown_amount(good, units))
    unit = defs.unit_name(good, display.defs_lang(defs))
    return f"{text} {unit}" if unit else text


def _price(ctx: Context, good: str, price: float, currency: str | None = None) -> str:
    return display.price_text(good, price, ctx.currency if currency is None else currency)


def _how_long(turns: Any) -> str:
    """毎ターン続く命令の長さの文。"""
    if isinstance(turns, int) and turns > 0:
        return gettext("{turns} ターンのあいだ毎ターン続きます").format(turns=turns)
    return gettext("止めるまで毎ターン続きます")


def price_note(
    ctx: Context, good: str, side: str, price: Any, shown: str | None = None, what: str = ""
) -> str | None:
    """値段（自国通貨・計算の単位）が相場から離れているときの文。shown は値段の見せ方（契約の通貨の
    値段など。省くと自国通貨で書く）。相場が未観測なら None。"""
    if not isinstance(price, int | float) or isinstance(price, bool) or price <= 0:
        return None
    market = ctx.market(good)
    if market is None:
        return None
    shown = shown or _price(ctx, good, price)
    name = what or (gettext("買う指値") if side == "buy" else gettext("売る指値"))
    rate = display.with_note(_price(ctx, good, market.price), market.label)
    if side == "buy" and price >= PRICE_HIGH * market.price:
        return gettext("{good}の{name} {shown} は、相場 {rate}の {multiple} 倍以上です。").format(
            good=_goods_name(good), name=name, shown=shown, rate=rate, multiple=PRICE_HIGH
        )
    if side == "sell" and price <= PRICE_LOW * market.price:
        return gettext("{good}の{name} {shown} は、相場 {rate}の半分以下です。").format(
            good=_goods_name(good), name=name, shown=shown, rate=rate
        )
    return None


def market_quantity_note(ctx: Context, good: str, quantity: Any, what: str) -> str | None:
    """市場から買う・市場へ売る量が、1 ターンの生産と売買の量の多いほうを超えるときの文。どちらも
    0 なら（作っておらず、売り買いもない財）確かめない。"""
    if not isinstance(quantity, int | float) or isinstance(quantity, bool) or quantity <= 0:
        return None
    made = ctx.production(good)
    market = ctx.market(good)
    traded = market.volume if market is not None else 0.0
    base = max(made, traded)
    if base <= 0 or quantity <= base:
        return None
    return gettext(
        "{good}の{what} {quantity} は、島の 1 ターンの生産 {made}・市場の 1 ターンの売買の量 "
        "{traded} より多いです。"
    ).format(
        good=_goods_name(good),
        what=what,
        quantity=_qty(good, quantity),
        made=_qty(good, made),
        traded=_qty(good, traded),
    )


def stock_note(ctx: Context, good: str, quantity: Any, what: str) -> str | None:
    """国の倉庫から出す量が、倉庫の今の在庫を超えるときの文。"""
    if not isinstance(quantity, int | float) or isinstance(quantity, bool) or quantity <= 0:
        return None
    have = ctx.stock(good)
    if quantity <= have:
        return None
    return gettext(
        "{good}の{what} {quantity} は、国の倉庫の今の在庫 {have} より多いです"
        "（在庫の分しか出せません）。"
    ).format(
        good=_goods_name(good), what=what, quantity=_qty(good, quantity), have=_qty(good, have)
    )


def _keep(*notes: str | None) -> list[str]:
    return [n for n in notes if n]


# --- 命令の種類ごとの目安 -------------------------------------------------------------------


def _warehouse_trade(ctx: Context, p: dict[str, Any]) -> list[str]:
    """国の倉庫の売り買い（このターンだけ）。"""
    good, side = p.get("good"), p.get("side")
    if side == "buy":
        return _keep(
            price_note(ctx, good, "buy", p.get("limit")),
            market_quantity_note(ctx, good, p.get("quantity"), gettext("買う量")),
        )
    return _keep(
        price_note(ctx, good, "sell", p.get("limit")),
        stock_note(ctx, good, p.get("quantity"), gettext("売る量")),
    )


def _warehouse_standing(ctx: Context, p: dict[str, Any]) -> list[str]:
    """国の倉庫の決まった売り買い（毎ターン続く）。"""
    good, kind = p.get("good"), p.get("kind")
    if kind == "buy":
        notes = _keep(
            price_note(ctx, good, "buy", p.get("limit")),
            market_quantity_note(ctx, good, p.get("quantity"), gettext("1 ターンに買う量")),
        )
    elif kind == "sell":
        notes = _keep(
            price_note(ctx, good, "sell", p.get("limit")),
            stock_note(ctx, good, p.get("quantity"), gettext("1 ターンに売る量")),
        )
    elif kind == "reserve":
        notes = _keep(
            price_note(ctx, good, "buy", p.get("limit"), what=gettext("買い入れの上限の値段")),
            price_note(ctx, good, "sell", p.get("release"), what=gettext("放出の値段")),
        )
    else:
        return []
    return (
        [
            *notes,
            gettext("この決まった売り買いは、{how_long}。").format(
                how_long=_how_long(p.get("turns"))
            ),
        ]
        if notes
        else []
    )


def _contract_notes(
    ctx: Context, p: dict[str, Any], side: str, currency: int, what: str
) -> list[str]:
    """二国間契約（命令の契約と、条約の契約の条項）。値段は契約の通貨で、毎ターン続く。"""
    good = p.get("good")
    if not isinstance(good, str) or good not in get_game().defs.goods:
        return []
    price = p.get("price")
    note = None
    if isinstance(price, int | float) and not isinstance(price, bool) and price > 0:
        if currency == ctx.state.id:
            note = price_note(
                ctx, good, side, price, what=gettext("{what}の値段").format(what=what)
            )
        elif fxrates.has_rate(ctx.state, currency):
            own = price * fxrates.rate(ctx.state, currency) / BASIS
            foreign = _price(ctx, good, price, display.currency_symbol(currency))
            name = display.currency_name(currency)
            shown = gettext("{foreign}（{name}建て。自国通貨で約 {own}）").format(
                foreign=foreign, name=name, own=_price(ctx, good, own)
            )
            note = price_note(
                ctx,
                good,
                side,
                own,
                shown=shown,
                what=gettext("{what}の値段").format(what=what),
            )
    qty = market_quantity_note(
        ctx,
        good,
        p.get("quantity"),
        gettext("{what}の 1 ターンの量（{side}）").format(
            what=what, side=display.SIDES.get(side, "")
        ),
    )
    notes = _keep(note, qty)
    return (
        [*notes, gettext("この契約は、{how_long}。").format(how_long=_how_long(p.get("turns")))]
        if notes
        else []
    )


def _propose_contract(ctx: Context, p: dict[str, Any]) -> list[str]:
    currency = p.get("currency") or ctx.state.id
    return _contract_notes(ctx, p, p.get("side", ""), currency, gettext("契約"))


def _propose_treaty(ctx: Context, p: dict[str, Any]) -> list[str]:
    """条約の契約の条項（売る国 seller がこちらなら売り、相手なら買い。通貨を省くと売る国の
    通貨）。"""
    notes: list[str] = []
    for clause in p.get("clauses") or []:
        if not isinstance(clause, dict) or clause.get("type") != "contract":
            continue
        seller = clause.get("seller")
        side = "sell" if seller == ctx.state.id else "buy"
        currency = clause.get("currency") or seller or ctx.state.id
        notes += _contract_notes(ctx, clause, side, currency, gettext("条約の契約"))
    return notes


def _send_aid(ctx: Context, p: dict[str, Any]) -> list[str]:
    good = p.get("good")
    if not isinstance(good, str) or good not in get_game().defs.goods:
        return []
    note = market_quantity_note(ctx, good, p.get("quantity"), gettext("1 ターンに送る量"))
    return (
        [note, gettext("この援助は、{how_long}。").format(how_long=_how_long(p.get("turns")))]
        if note
        else []
    )


def _price_cap(ctx: Context, p: dict[str, Any]) -> list[str]:
    return _keep(price_note(ctx, p.get("good"), "sell", p.get("price"), what=gettext("値段の上限")))


def _price_floor(ctx: Context, p: dict[str, Any]) -> list[str]:
    return _keep(price_note(ctx, p.get("good"), "buy", p.get("price"), what=gettext("値段の下限")))


def _official_price(ctx: Context, p: dict[str, Any]) -> list[str]:
    good, price = p.get("good"), p.get("price")
    return _keep(
        price_note(ctx, good, "buy", price, what=gettext("公定価格"))
        or price_note(ctx, good, "sell", price, what=gettext("公定価格"))
    )


def _retail_price(ctx: Context, p: dict[str, Any]) -> list[str]:
    good, price = p.get("good"), p.get("price")
    return _keep(
        price_note(ctx, good, "buy", price, what=gettext("小売の値段"))
        or price_note(ctx, good, "sell", price, what=gettext("小売の値段"))
    )


def _export_subsidy(ctx: Context, p: dict[str, Any]) -> list[str]:
    good, amount = p.get("good"), p.get("amount")
    market = ctx.market(good) if isinstance(good, str) else None
    if market is None or not isinstance(amount, int | float) or amount < market.price:
        return []
    return [
        gettext(
            "{good}の 1 単位あたりの輸出補助 {amount} は、"
            "相場 {market}（{label}）と同じか高いです。"
        ).format(
            good=_goods_name(good),
            amount=_price(ctx, good, amount),
            market=_price(ctx, good, market.price),
            label=market.label,
        )
    ]


# --- 戻せない命令 -----------------------------------------------------------------------------


def _demolish(ctx: Context, p: dict[str, Any]) -> list[str]:
    x, y = p.get("x"), p.get("y")
    if not isinstance(x, int) or not isinstance(y, int):
        return []
    f = ctx.state.facility_at(x, y)
    if f is None:
        return [
            gettext(
                "({x}, {y}) の送電網・道路などのインフラと、並んでいる工事を外します。戻せません。"
            ).format(x=x, y=y)
        ]
    game = get_game()
    name = facility_name(game.defs, game.config, ctx.state, f)
    return [
        gettext(
            "({x}, {y}) の{name}を取り壊します。働いている人は解雇され、建て直すには建設費と工期が"
            "かかります。戻せません。"
        ).format(x=x, y=y, name=name)
    ]


def _pause_facility(ctx: Context, p: dict[str, Any]) -> list[str]:
    """国営の施設の休止（FM-102）: 離れた人は再開してもすぐには戻らないので、人数と手当の見込みを
    見せて確かめる。再開（resume）は確かめない。"""
    x, y = p.get("x"), p.get("y")
    if p.get("resume") or not isinstance(x, int) or not isinstance(y, int):
        return []
    f = ctx.state.facility_at(x, y)
    if f is None:
        return []
    info = display.pause_info(ctx.state, f, ctx.island.world.turn + 1)
    if info is None or info["resume"]:
        return []
    game = get_game()
    name = facility_name(game.defs, game.config, ctx.state, f)
    head = gettext("({x}, {y}) の{name}を休止します。").format(x=x, y=y, name=name)
    return [display.run_on([head, info["text"]])]


def _clear_forest(ctx: Context, p: dict[str, Any]) -> list[str]:
    """森の伐採（IN-44）: 平地になった森は戻らない。工期と払い先も添える。"""
    x, y = p.get("x"), p.get("y")
    if not isinstance(x, int) or not isinstance(y, int):
        return []
    game = get_game()
    turns = game.defs.facilities[game.config.get("clearing.facility")]["construction"]["turns"]
    return [
        gettext(
            "({x}, {y}) の森を伐って平地にします。工期は全力で {turns} ターンで、賃金と燃料・機械は"
            "公共事業費から払います。平地になった森は戻りません（林業場は建てられなくなり、近くの"
            "水力発電所に集まる水も減ります）。"
        ).format(x=x, y=y, turns=turns)
    ]


def _reclaim(ctx: Context, p: dict[str, Any]) -> list[str]:
    """浅瀬の埋め立て（IN-45）: 平地になった浅瀬は戻らない。工期・人手と、今の値段と平均賃金で
    数えた費用（島の年の GDP に対する割合）も添える。"""
    from hakoniwa_core.modules import reclamation

    x, y = p.get("x"), p.get("y")
    if not isinstance(x, int) or not isinstance(y, int):
        return []
    game = get_game()
    if reclamation.problem(ctx.state, game.defs, game.config, x, y) is not None:
        return []  # 断るわけは命令の確かめ（check_order）と実行のときに出る
    est = reclamation.estimate(ctx.state, game.defs, game.config)
    share = (
        gettext("（島の 1 年の GDP の {share} 倍）").format(share=f"{est.cost / est.gdp:.2f}")
        if est.gdp > 0
        else ""
    )
    return [
        gettext(
            "({x}, {y}) の浅瀬を埋め立てて平地にします（国の大工事）。工期は全力で {turns} ターン、"
            "作業員は {labor} 人で、今の値段と賃金では {cost}{share}を公共事業費から払います。"
            "人手や物が足りない月は遅れます。払ったお金は戻らず、平地になった浅瀬は海に戻りません"
            "（埋め立てた土地は塩気があり、畑には向きません）。"
        ).format(
            x=x,
            y=y,
            turns=round(est.turns),
            labor=f"{est.labor:,}",
            cost=display.money_text(est.cost, ctx.currency),
            share=share,
        )
    ]


def _force_relocate(ctx: Context, p: dict[str, Any]) -> list[str]:
    """強制移住（W-286）: 出る所と着く所の人口・住める数・過密の度合いの変わりと、運ぶ費用と
    政情の下がり。"""
    from hakoniwa_core.modules.population import crowding, relocation
    from hakoniwa_core.registry import OrderFailed

    game = get_game()
    try:
        plan = relocation.plan(game.defs, game.config, ctx.state, p)
    except OrderFailed:
        return []  # 断るわけは命令の確かめ（check_order）と実行のときに出る
    src_pop, src_cap, dst_pop, dst_cap = plan.before
    n = plan.count

    def side(pos: tuple[int, int], before: int, after: int, cap: int) -> str:
        return gettext(
            "({x}, {y}) 人口 {before} → {after}"
            "（住める数 {cap}、過密の度合い {before_c} → {after_c}）"
        ).format(
            x=pos[0],
            y=pos[1],
            before=f"{before:,}",
            after=f"{after:,}",
            cap=f"{cap:,}",
            before_c=f"{crowding(before, cap):.2f}",
            after_c=f"{crowding(after, cap):.2f}",
        )

    m = game.config.get("migration")
    people = sum(t.population for t in ctx.state.tiles if t.population > 0)
    drop = min(m["trapped_max"], m["trapped"] * n * 100 / max(1, people))
    asked = p.get("count")
    clipped = (
        gettext("（頼んだ {asked} 人のうち）").format(asked=f"{asked:,}")
        if isinstance(asked, int) and asked > n
        else ""
    )
    leave = side(plan.source, src_pop, src_pop - n, src_cap)
    reach = side(plan.target, dst_pop, dst_pop + n, dst_cap)
    cost = display.money_text(plan.cost, ctx.currency)
    return [
        gettext("{count} 人{clipped}を強制的に移します。出発地:{leave} / 到着地:{reach}。").format(
            count=f"{n:,}", clipped=clipped, leave=leave, reach=reach
        ),
        gettext(
            "運ぶ費用は国庫から {cost}（道のり {steps} マス）。"
            "移る月は働かず、政情の目標は 1 年のあいだ最大 {drop} 下がります（出国を止められて"
            "出られない人と合わせて上限まで）。着いた先の過密には今の決まりが効きます。戻せません。"
        ).format(cost=cost, steps=f"{plan.steps:g}", drop=f"{drop:.1f}"),
    ]


def _evict(ctx: Context, p: dict[str, Any]) -> list[str]:
    """補償つきの立ち退き（W-287、PO-74）: 立ち退く人と、補償の内わけ（家・店・引っ越し）と議会。"""
    from hakoniwa_core import politics
    from hakoniwa_core.modules.population import eviction
    from hakoniwa_core.registry import OrderFailed

    game = get_game()
    try:
        plan = eviction.plan(game.defs, game.config, ctx.state, p)
    except OrderFailed:
        return []  # 断るわけは命令の確かめ（check_order）と実行のときに出る

    def money(value: int) -> str:
        return display.money_text(value, ctx.currency)

    way = (
        gettext("いちばん近いほかの町まで道のり {steps} マス").format(steps=f"{plan.steps:g}")
        if plan.steps is not None
        else gettext("陸でつながる町がないので上限の率")
    )
    lines = [
        gettext(
            "({x}, {y}) の町の {count} 人に立ち退いてもらい、町と中の店を取り壊します。"
            "住んでいた人は空きのある町へ移り、入れなければ近い町に詰めて住みます。"
        ).format(x=plan.pos[0], y=plan.pos[1], count=f"{plan.residents:,}"),
        gettext(
            "補償は国庫から {total}: 家（家計の床 {own} 人分の値打ち）{homes}・"
            "民営の店の設備 {shops}・引っ越しの運賃（{way}）{freight}。"
            "国の床 {public} 人分は国の物なので払いません。"
        ).format(
            total=money(plan.total),
            own=f"{plan.own_floor:,}",
            homes=money(sum(plan.homes.values())),
            shops=money(sum(plan.shops.values())),
            way=way,
            freight=money(plan.freight),
            public=f"{plan.public_floor:,}",
        ),
    ]
    if politics.has_parliament(ctx.state, game.defs):
        lines.append(
            gettext("議会の過半数の賛成が要ります（否決されても行政力は使います）。戻せません。")
        )
    else:
        lines.append(gettext("戻せません。"))
    return lines


def _disband_unit(ctx: Context, p: dict[str, Any]) -> list[str]:
    return [
        gettext("部隊（{unit} 番）を解散します。兵は未配属に、装備は国の倉庫に戻ります。").format(
            unit=p.get("unit")
        )
    ]


def _declare_war(ctx: Context, p: dict[str, Any]) -> list[str]:
    target = display.island_name(p.get("target"))
    return [
        gettext("{target}に宣戦します。実行すると次のターンから戦争になります。").format(
            target=target
        )
    ]


def _cancel_contract(ctx: Context, p: dict[str, Any]) -> list[str]:
    turns = get_game().config.get("trade.contract_cancel_turns")
    return [
        gettext(
            "契約（{contract} 番）をやめます。結ばれている契約は {turns} ターン後に終わり、"
            "申し込み中の契約は取り下げ（断り）になります。"
        ).format(contract=p.get("contract"), turns=turns)
    ]


def _leave_bloc(ctx: Context, p: dict[str, Any]) -> list[str]:
    return [
        gettext("{bloc}から抜けます（命令を実行した次のターン）。").format(
            bloc=display._bloc_name(p.get("bloc"))
        )
    ]


def _fire_missile(ctx: Context, p: dict[str, Any]) -> list[str]:
    if p.get("nuclear") is not True:
        return []
    return [
        gettext(
            "核を使うと、周りの住民の多くが亡くなり、汚染が長く残り、大きな違反として記録されます。"
        )
    ]


def _bond_payment(ctx: Context, p: dict[str, Any]) -> list[str]:
    if p.get("stop") is not True:
        return []
    return [
        gettext("国債の利払いと償還を止めると、そのターンにすべての国債が債務不履行になります。")
    ]


def _fixed(text: str):
    return lambda ctx, p: [str(text)]


# 命令の種類 → 確かめの文を返す関数（中身は計算の単位）
RULES = {
    "warehouse_trade": _warehouse_trade,
    "set_warehouse_standing": _warehouse_standing,
    "propose_contract": _propose_contract,
    "propose_treaty": _propose_treaty,
    "send_aid": _send_aid,
    "set_price_cap": _price_cap,
    "set_price_floor": _price_floor,
    "set_official_price": _official_price,
    "set_retail_price": _retail_price,
    "set_export_subsidy": _export_subsidy,
    "demolish": _demolish,
    "pause_facility": _pause_facility,
    "clear_forest": _clear_forest,
    "reclaim": _reclaim,
    "force_relocate": _force_relocate,
    "evict": _evict,
    "disband_unit": _disband_unit,
    "declare_war": _declare_war,
    "cancel_contract": _cancel_contract,
    "leave_bloc": _leave_bloc,
    "fire_missile": _fire_missile,
    "set_bond_payment": _bond_payment,
    "denounce_treaty": _fixed(
        gettext_lazy("条約の破棄を予告します。条約に定めた予告期間の後に終わります。")
    ),
    "dissolve_parliament": _fixed(gettext_lazy("議会を解散して、今の支持率で選挙をします。")),
    "amend_constitution": _fixed(gettext_lazy("憲法を改正します。混乱期間に入ります。")),
    "change_economy": _fixed(gettext_lazy("経済体制を変えます。混乱期間に入ります。")),
    "review_official_prices": _fixed(
        gettext_lazy(
            "選んだ財（選ばなければ、命令で決めた値段のない財すべて）の公定価格を今の原価に改めます。"
            "選んだ据え置く財は小売の値段も改めます。値上げは支持率と政情に響きます。"
        )
    ),
}


def confirmations(ctx: Context, kind: Any, payload: Any) -> list[str]:
    """命令 1 つの確かめの文（なければ空）。payload は計算の単位の中身。形の違う中身は確かめない
    （命令の確かめ check_order が断る）。"""
    rule = RULES.get(kind) if isinstance(kind, str) else None
    if rule is None or not isinstance(payload, dict):
        return []
    try:
        return rule(ctx, payload)
    except (TypeError, ValueError, KeyError):
        return []
