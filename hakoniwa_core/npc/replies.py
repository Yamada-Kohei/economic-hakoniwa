"""NPC ユーザーの返事の係: 届いた申し込み（契約・条件の変更・条約）に返事をし、入札に札を入れ、
自分の不足から契約を申し込む（2026-12-05、会議「NPC ユーザーの国の動きを土台から設計する」の
2 本目）。

会議で決めた線（遊びの立場「無視が一番つまらない」、round1-play.md）:
- 届いた申し込みには必ず返事をする: 受ける・断る・条件を変えて返す。返事には、わけを 1 行添える
  （命令の添え書き note。相手のログと契約・条約の記録に残る）。
- 決め手は自国の帳簿と記憶だけ: その財が国内で足りないか・余っているか（前の月の市場の記録と国の
  倉庫）、値段は国内の相場と見合うか（前の約定価格）、払えるか（前の月の政府の支出と外貨の
  手持ち）、相手は前の約束を守ったか（契約の不足・途中の解約・条約の違反の記録）。
- 使う命令は遊ぶ人と同じ（accept_contract・cancel_contract・propose_contract・
  propose_contract_change・accept_contract_change・sign_treaty・refuse_treaty・bid_tender）。
  世界の状態は書き換えない（読むだけ。覚えは Context.memory の写しに書く）。
- 届いた自由な文（公電の本文・添え書き）は読まない。決まった型の申し込みだけで決める。

現実の手順に合わせた所:
- 条件を変えて返す（カウンターオファー）は、届いた申し込みを断り、こちらの条件で申し込み直す。
  ゲームは申し込み中の契約の条件の変更を認めない（有効な契約だけ。FX-70）ので、2 つの命令になる。
  同じ相手・同じ財に返し続けて行き来が止まらないよう、条件を変えて返すのは 1 年に 1 度まで。
- 自分から申し込むのは 3 か月ごとの見直しの月だけで、1 回に 1 件（政府の調達は毎月ではない）。
  電気の燃料（石炭・原油・石油燃料・ウラン鉱）は電気と燃料の見通しの係（power.py）が受け持つので、
  ここからは申し込まない（届いた申し込みへの返事と札はここが受け持つ）。
- 国の守りの物（軍事品）は売らない。食べ物が足りない月は食べ物を売らない。
- 売り手が船で運ぶ申し込み（SH-02。値段は運賃込み）は、値段から、こちらが船を手配する時の運賃の目安
  を引いて、運賃の入らない申し込みと同じ線で比べる（SH-06）。どちらが運ぶかは相手の選んだままにする。

数の線（定数）は、どれも「この国の政府ならこう決める」の線で、結果を合わせるための数ではない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.i18n import gettext
from hakoniwa_core.npc.mind import Context, Proposal
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import contracts as contract_rules
from hakoniwa_core.trade import freight as contract_freight
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of

MINISTRY = "replies"
MEMORY = "replies"  # 覚え ext["npc"]["replies"]

# --- 数の線 -------------------------------------------------------------------------------------
BUY_PREMIUM = 0.10  # 足りない財には、国内の相場の 1 割増しまで払う（届く確かさの分）
SELL_DISCOUNT = 0.05  # 余っている財は、国内の相場の 5% 引きまでなら売る（売れ残るよりよい）
SHORT_SHARE = 0.10  # 買い注文の 1 割以上が満たされなかった財を「足りない」と見る
QTY_SLACK = 1.25  # 足りない量の 1.25 倍までの量なら、そのまま受ける（来月の伸びの分）
# 1 つの契約の毎月の払いは、前の月の政府の支出（利払いを除く）の 2 割まで。届いた物は国内の市場で
# 売るので払いは売り上げで戻るが、届いて売れるまでの間は国庫が立て替える
BUDGET_SHARE = 0.20
BUDGET_SHARE_TIGHT = 0.10  # 財政再建の間は 1 割まで
FX_MONTHS = 3  # 外貨建ての払いは、政府と中央銀行の手持ちの外貨で 3 か月分払えること
SPARE_SPREAD = 12  # 国の倉庫の在庫は 1 年かけて売る勘定で、1 か月の売れる余りに数える
GRUDGE_TURNS = 24  # 相手の約束破り（契約の不足・途中の解約・条約の違反）を覚えておく月数
GRUDGE_LIMIT = 3  # 覚えている約束破りがこれだけあれば、新しい約束を結ばない
SHORT_GRUDGE_WAIT = 12  # 同じ契約の不足を約束破りに数えるのは 1 年に 1 度
COUNTER_WAIT = 12  # 同じ相手・同じ財に条件を変えて返すのは 1 年に 1 度まで
PROPOSE_WAIT = 12  # 同じ相手・同じ財に自分から申し込むのは 1 年に 1 度まで
PROPOSE_TURNS = 12  # 自分から申し込む契約の期間（1 年）
PROPOSE_PREMIUM = 0.05  # 自分から申し込むときは、相手の国内の相場に 5% 上乗せする（受けてもらう分）
PROPOSE_CEILING = 0.25  # 自国の相場の 25% 増しより高くつく相手からは買わない（国内で買う方がよい）
MIN_QTY = 100  # 申し込む・返す量の最小（1000 分の 1 単位。0.1 単位）。量は 0.1 単位に切り捨てる
# 電気の燃料。自分からの申し込みは電気と燃料の見通しの係（power.py）が受け持つ
POWER_GOODS = frozenset({"coal", "crude_oil", "fuel", "uranium_ore"})
# この係が出す命令の種類（Steam は繰り越した命令より先に並べる。二重に出さないことの試験にも使う）
REPLY_KINDS = frozenset(
    {
        "accept_contract",
        "cancel_contract",
        "propose_contract",
        "accept_contract_change",
        "propose_contract_change",
        "sign_treaty",
        "refuse_treaty",
        "bid_tender",
    }
)

ACCEPT = "accept"
DECLINE = "decline"
COUNTER = "counter"


@dataclass(frozen=True)
class Terms:
    """契約の条件を NPC ユーザーの側から見た物。side はこちらが buy（買う）か sell（売る）か。
    qty は 1 ターンの量（1000 分の 1 単位）、price は 1 単位の値段（currency の通貨）。carriage は
    船を手配して運賃を払う側（SH-02。seller なら値段は運賃込み）。"""

    partner: int
    side: str
    good: str
    qty: int
    price: int
    currency: int
    turns: int | None
    indefinite: bool = False
    carriage: str = contract_rules.BY_BUYER


@dataclass(frozen=True)
class Verdict:
    answer: str  # accept・decline・counter
    reason: str  # 相手に見せる 1 行
    counter: Terms | None = None


# --- 入口 ---------------------------------------------------------------------------------------


def replies_ministry(ctx: Context) -> dict[int, list[Proposal]]:
    """返事の係: NPC ユーザーの島ごとに、返事・札・自分からの申し込みの命令を並べる。"""
    out: dict[int, list[Proposal]] = {}
    for i in sorted(ctx.npc):
        island = ctx.world.islands[i]
        memory = ctx.memory[i].setdefault(
            MEMORY,
            {
                "grudges": {},
                "countered": {},
                "proposed": {},
                "answered": {},
                "seen": [],
                "shorts": {},
            },
        )
        _remember_broken(ctx.world, i, memory)
        proposals: list[Proposal] = []
        proposals += _contract_replies(ctx, island, memory, _admin_room(ctx, island))
        proposals += _change_replies(ctx, island, memory)
        proposals += _treaty_replies(ctx, island, memory)
        proposals += _tender_bids(ctx, island, memory)
        # 自分からの申し込みは 3 か月に 1 度。同じ月をもう一度決めても（保存して再開・やり直し）、
        # 2 件目を出さない
        # 前の月の答えが行政力の足りなさで残っている間は、新しく申し込まない（答えを先に）
        if (
            ctx.calendar.quarter_start
            and memory.get("own_turn") != ctx.calendar.turn
            and not _answers_waiting(island)
        ):
            memory["own_turn"] = ctx.calendar.turn
            proposals += _own_proposals(ctx, island, memory)
        _forget_old(ctx, memory)
        out[i] = _in_admin_order(ctx, proposals)
    return out


ANSWER_MONTHS = 2  # 受けた答えが届くまでの月の数の上限（行政力の何か月分まで受けるか）
# 届いた申し込みへの答え（自分から始める申し込み・申し込み直しより先に実行する）
ANSWERS = frozenset(
    {"accept_contract", "cancel_contract", "accept_contract_change", "sign_treaty", "refuse_treaty"}
)


def _admin_room(ctx: Context, island: IslandState) -> int:
    """これから受けられる数: 前の月の行政力（統計 admin_power）の 2 か月分から、列に残った答えの
    分を引いたもの。列は残った答えを先に実行するので、ここまでなら申し込みから 2 か月のうちに
    届く（今月の分を超えた答えは、次の月に回る）。"""
    from hakoniwa_core.state import ORDER_PENDING

    power = max(1, int(island.stats.get("admin_power", 1)))
    left = sum(
        ctx.defs.orders.get(o.kind, {}).get("admin_cost", 1)
        for o in island.orders
        if o.status == ORDER_PENDING and o.kind in ANSWERS
    )
    return ANSWER_MONTHS * power - left


def _answers_waiting(island: IslandState) -> bool:
    """届いた申し込みへの答えの命令が、行政力が足りず列に残っているか。"""
    from hakoniwa_core.state import ORDER_PENDING

    return any(o.status == ORDER_PENDING and o.kind in ANSWERS for o in island.orders)


def _in_admin_order(ctx: Context, proposals: list[Proposal]) -> list[Proposal]:
    """命令の列は行政力（1 ターンに 1〜5）の足りない所で止まり、後ろの命令はみな次の月へ回る。
    そこで、行政力を使わない命令（断る・札。2026-12-19 から受ける・変更を受けるも 0）を先に、次に
    届いた申し込みへの答えで行政力を使う物（署名）、最後に自分から始める申し込み（申し込み直し・
    自分の不足から・添え書きだけの変更の申し込み）の順に並べる。行政力の足りない月に遅れるのは、
    自分から始める物にする。列に入れる側（Steam の
    npc.py・測りの台本）は、前の月から残った答えを今月の命令より先に置く（2026-12-05 の測りで、
    行政力 1 の島で「受ける」が残り、次の月の新しい命令に毎月先を越されて 2〜3 か月遅れた）。"""

    def key(p: Proposal) -> tuple[bool, bool]:
        cost = ctx.defs.orders.get(p.kind, {}).get("admin_cost", 1)
        return (cost > 0, p.kind not in ANSWERS)

    return sorted(proposals, key=key)


# --- 届いた契約の申し込み -------------------------------------------------------------------------


def _contract_replies(ctx: Context, island: IslandState, memory: dict, room: int) -> list[Proposal]:
    """届いた契約の申し込みに返事をする（古い申し込みから）。受ける命令が行政力を使うときは、2 か月
    の行政力（room）を使い切ったら、残りは「事務の手が回らない」と断る（列で待たせ続けると、行政力
    1 の島に申し込みが重なった月に返事が 3 か月以上届かない。相手は申し込み直せる）。受ける命令の
    行政力は定義データのとおりに見る（2026-12-19 から 0。FX-99。0 なら行政力では断らない）。"""
    out: list[Proposal] = []
    cost = ctx.defs.orders.get("accept_contract", {}).get("admin_cost", 1)
    answered = memory["answered"]
    for c in _contracts(ctx.world):
        if c["state"] != "proposed" or island.id not in (c["seller"], c["buyer"]):
            continue
        if c["proposer"] == island.id:
            continue
        key = f"c{c['id']}"
        if key in answered:
            continue  # 返事は 1 つの申し込みに 1 度（命令が行政力で繰り越されても、出し直さない）
        answered[key] = ctx.calendar.turn
        terms = terms_of(c, island.id, ctx.config)
        verdict = _lost_currency(ctx, c) or judge(ctx, island, terms, memory)
        if verdict.answer == ACCEPT:
            if cost > 0 and room < cost:
                verdict = Verdict(
                    DECLINE,
                    gettext(
                        "今月は事務の手が回らず、お受けできません。来月以降に改めてお申し込み"
                        "ください"
                    ),
                )
            room -= cost
        note = {"note": verdict.reason}
        if verdict.answer == ACCEPT:
            payload: dict[str, Any] = {"contract": c["id"], **note}
            out.append(Proposal("accept_contract", payload, verdict.reason, MINISTRY))
        elif verdict.answer == DECLINE or verdict.counter is None:
            payload = {"contract": c["id"], **note}
            out.append(Proposal("cancel_contract", payload, verdict.reason, MINISTRY))
        else:
            out.append(
                Proposal("cancel_contract", {"contract": c["id"], **note}, verdict.reason, MINISTRY)
            )
            memory["countered"][_pair_key(terms.partner, terms.good)] = ctx.calendar.turn
            out.append(_propose(verdict.counter, verdict.reason))
    return out


def _lost_currency(ctx: Context, c: dict[str, Any]) -> Verdict | None:
    """契約（条約の契約の条項も）の通貨が、申し込みの後に選べなくなっていたら断る（圏を抜けた・
    決済通貨が替わった・切り替えが切に戻った。FX-112）。受けても条件を変えて返しても命令が失敗し、
    返事のないまま流れてしまうため。まだ選べるなら None。"""
    from hakoniwa_core.trade import contracts

    settled = contracts.settled_blocs(ctx.world, ctx.config)
    if contracts.currency_reason(c["currency"], c["seller"], c["buyer"], settled) is None:
        return None
    if settled is None:  # 切り替えが切
        reason = gettext("この契約の通貨は、今の決まりではもう選べないため、お受けできません")
    else:
        reason = gettext("この契約の通貨は、今の貿易圏の様子ではもう選べないため、お受けできません")
    return Verdict(DECLINE, reason)


def _change_replies(ctx: Context, island: IslandState, memory: dict) -> list[Proposal]:
    """有効な契約の条件の変更の申し込み（FX-70）に返事をする。受けないときは、添え書きだけの
    返事（自分の変更の申し込みが無い契約に、項目を書かない propose_contract_change を出すと、
    取り下げる物が無く添え書きだけが届く）。返事は 1 つの申し込みに 1 度。"""
    out: list[Proposal] = []
    world = ctx.world
    answered = memory["answered"]
    changes = world.ext.get("trade", {}).get("contract_changes", [])
    mine = {ch["contract"] for ch in changes if ch["proposer"] == island.id}
    for ch in changes:
        if ch.get("accepted") is not None or ch["proposer"] == island.id:
            continue
        c = _find_contract(world, ch["contract"])
        if c is None or c["state"] != "active" or island.id not in (c["seller"], c["buyer"]):
            continue
        key = f"ch{ch['id']}"
        if key in answered:
            continue
        answered[key] = ctx.calendar.turn
        terms = terms_of(c, island.id, ctx.config)
        changed = {**c, "carriage": ch.get("carriage") or c.get("carriage")}
        new = replace(
            terms,
            qty=ch["qty"] if ch.get("qty") is not None else terms.qty,
            price=ch["price"] if ch.get("price") is not None else terms.price,
            turns=ch["turns"] if ch.get("turns") is not None else terms.turns,
            indefinite=bool(ch.get("indefinite")) or terms.indefinite,
            carriage=contract_rules.carriage_of(changed, ctx.config),
        )
        verdict = judge(ctx, island, new, memory, counter=False)
        if verdict.answer == ACCEPT:
            payload = {"change": ch["id"], "note": verdict.reason}
            out.append(Proposal("accept_contract_change", payload, verdict.reason, MINISTRY))
        elif c["id"] not in mine:
            payload = {"contract": c["id"], "note": verdict.reason}
            out.append(Proposal("propose_contract_change", payload, verdict.reason, MINISTRY))
    return out


# --- 判断 ---------------------------------------------------------------------------------------


def judge(
    ctx: Context,
    island: IslandState,
    terms: Terms,
    memory: dict,
    counter: bool = True,
    caretaker: bool = False,
    budget: int | None = None,
) -> Verdict:
    """条件 terms の契約を受けるか、断るか、条件を変えて返すか。counter が偽なら条件を変えて返さない
    （条件の変更の申し込みへの返事）。caretaker が真なら留守を預かる政府の返事（FX-100）で、売り
    ながら買う約束の確かめに、このターンで終わる契約を数えない（_trading）。budget を渡すと、買いの
    払いの線を契約ごとの線（_budget_limit）の代わりにその額にする（留守の政府が結んでいる買いと
    合わせた残り。断るときに「量は予算に合わせて」と返す量が、後の確かめとずれないように）。"""
    world, defs = ctx.world, ctx.defs
    good_name = defs.name("goods", terms.good)
    blocked = _blocked(world, island, terms.partner, terms.good)
    if blocked is not None:
        return Verdict(DECLINE, blocked)
    if not _trusted(world, island, terms.partner, memory):
        return Verdict(
            DECLINE, gettext("貴国との前の約束が守られていないため、今は新しい約束を結べません")
        )
    if defs.goods.get(terms.good, {}).get("arms"):
        if terms.side == "sell":
            return Verdict(DECLINE, gettext("国の守りの物は売りません"))
        return Verdict(DECLINE, gettext("{good}は今は要りません").format(good=good_name))
    other_side = "sell" if terms.side == "buy" else "buy"
    after = ctx.calendar.turn if caretaker else None
    if _trading(world, island.id, terms.good, other_side, after):
        # 同じ財を売りながら買う（買いながら売る）約束はしない（国内の市場の売れ残りと買えなかった
        # 注文が同じ月にあっても、それは値段の合わない所で、国として出し入れする物ではない）
        text = (
            gettext("{good}は輸出しているため、買いません")
            if terms.side == "buy"
            else gettext("{good}は輸入しているため、売りません")
        )
        return Verdict(DECLINE, text.format(good=good_name))
    can_counter = counter and (
        ctx.calendar.turn - memory["countered"].get(_pair_key(terms.partner, terms.good), -999)
        >= COUNTER_WAIT
    )
    if terms.side == "buy":
        return _judge_buy(ctx, island, terms, can_counter, budget)
    return _judge_sell(ctx, island, terms, can_counter)


def _judge_buy(
    ctx: Context, island: IslandState, terms: Terms, can_counter: bool, budget: int | None = None
) -> Verdict:
    world, defs = ctx.world, ctx.defs
    good_name = defs.name("goods", terms.good)
    ref = island.economy.prices.get(terms.good)
    short, demand = shortfall(island, terms.good, ctx.config)
    if not ref or short <= 0 or short < demand * SHORT_SHARE:
        text = gettext("{good}は国内で足りているため、今は買いません")
        return Verdict(DECLINE, text.format(good=good_name))
    rate = rate_in_own(world, island, terms.currency)
    freight = freight_in(world, defs, ctx.config, island, terms)
    reasons: list[str] = []
    new = terms
    if own_price(terms.price, rate) - freight > ref * (1 + BUY_PREMIUM):
        new = replace(new, price=foreign_price(ref + freight, rate))
        reasons.append(_price_reason(terms))
    if terms.qty > short * QTY_SLACK:
        new = replace(new, qty=_floor_qty(short))
        reasons.append(gettext("量は国内で足りない分に合わせて"))
    if terms.currency != island.id and not _fx_enough(island, new):
        new = replace(new, currency=island.id, price=own_price(new.price, rate))
        rate = BASIS
        reasons.append(gettext("払いは自国の通貨で"))
    limit = _budget_limit(island, ctx) if budget is None else budget
    cost = money_of(own_price(new.price, rate), new.qty)
    if cost > limit:
        qty = _floor_qty(new.qty * limit // max(1, cost))
        if qty < MIN_QTY:
            return Verdict(DECLINE, gettext("国の予算に、この契約の払いの余裕がありません"))
        new = replace(new, qty=qty)
        reasons.append(gettext("量は予算に合わせて"))
    if new == terms:
        share = round(10 * short / max(1, demand))
        return Verdict(
            ACCEPT,
            gettext(
                "{good}は国内で買い注文の約{share}割が満たされず、値段も見合うため受けます"
            ).format(good=good_name, share=max(1, share)),
        )
    if new.qty < MIN_QTY or not can_counter:
        return Verdict(
            DECLINE,
            gettext("この条件では受けられません（{why}なら考えます）").format(
                why=gettext("・").join(reasons)
            ),
        )
    return Verdict(COUNTER, _counter_text(ctx, new, reasons), new)


def _judge_sell(ctx: Context, island: IslandState, terms: Terms, can_counter: bool) -> Verdict:
    world, defs = ctx.world, ctx.defs
    good_name = defs.name("goods", terms.good)
    if defs.goods.get(terms.good, {}).get("food") and island.stats.get("food.ratio", 1.0) < 1.0:
        return Verdict(DECLINE, gettext("国内の食べ物が足りないため、食べ物は売れません"))
    ref = island.economy.prices.get(terms.good)
    available = spare(island, terms.good)
    if not ref or available < MIN_QTY:
        text = gettext("{good}は国内で使う分しかなく、売れる余りがありません")
        return Verdict(DECLINE, text.format(good=good_name))
    rate = rate_in_own(world, island, terms.currency)
    freight = freight_in(world, defs, ctx.config, island, terms)
    reasons: list[str] = []
    new = terms
    if own_price(terms.price, rate) - freight < ref * (1 - SELL_DISCOUNT):
        new = replace(new, price=foreign_price(ref + freight, rate))
        reasons.append(_price_reason(terms))
    if terms.qty > available:
        new = replace(new, qty=_floor_qty(available))
        reasons.append(gettext("量は売れる余りに合わせて"))
    if new == terms:
        return Verdict(
            ACCEPT,
            gettext("{good}には売れる余りがあり、値段も国内の相場と見合うため受けます").format(
                good=good_name
            ),
        )
    if new.qty < MIN_QTY or not can_counter:
        return Verdict(
            DECLINE,
            gettext("この条件では受けられません（{why}なら考えます）").format(
                why=gettext("・").join(reasons)
            ),
        )
    return Verdict(COUNTER, _counter_text(ctx, new, reasons), new)


def freight_in(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    terms: Terms,
) -> int:
    """条件の値段 1 単位に入っている運賃を、こちらが船を手配する時の目安で見た額（自国の通貨。
    SH-06）。買い手が運ぶ契約の値段には入っていないので 0。留守を預かる政府の返事（FX-100）も
    使う。"""
    other = world.islands.get(terms.partner)
    if terms.carriage != contract_rules.BY_SELLER or other is None:
        return 0
    seller, buyer = (other, island) if terms.side == "buy" else (island, other)
    return contract_freight.per_unit(defs, config, terms.good, seller, buyer, arranger=island)


def _price_reason(terms: Terms) -> str:
    if terms.carriage == contract_rules.BY_SELLER:
        return gettext("値段は国内の相場と運賃に合わせて")
    return gettext("値段は国内の相場に合わせて")


def _counter_text(ctx: Context, new: Terms, reasons: list[str]) -> str:
    defs = ctx.defs
    unit = defs.unit_name(new.good)
    amount = defs.shown_amount(new.good, new.qty / QUANTITY_SCALE)
    price = defs.shown_price(new.good, new.price)
    text = gettext(
        "{why}、毎ターン {amount:g} {unit}・1{unit}あたり {price:,}（{currency}）で申し込み直します"
    )
    if new.carriage == contract_rules.BY_SELLER:
        text = gettext(
            "{why}、毎ターン {amount:g} {unit}・運賃込みで 1{unit}あたり {price:,}（{currency}）で"
            "申し込み直します"
        )
    return text.format(
        why=gettext("・").join(reasons),
        amount=round(amount, 1),
        unit=unit,
        price=price,
        currency=_currency_label(ctx.world, new.currency),
    )


# --- 条約 ---------------------------------------------------------------------------------------


def _treaty_replies(ctx: Context, island: IslandState, memory: dict) -> list[Proposal]:
    """届いた条約の提案に、署名か断りで返事をする（1 つの提案に 1 度）。戦争のあいだに結べる条項
    だけの条約（停戦・講和）は、標準の計画の戦争の手（plan_war）が署名するので、ここでは見ない。"""
    from hakoniwa_core.diplomacy import clauses as cl

    out: list[Proposal] = []
    answered = memory["answered"]
    for t in ctx.world.ext.get("diplomacy", {}).get("treaties", []):
        if t["state"] != "proposed" or island.id not in t["parties"] or t["proposer"] == island.id:
            continue
        if str(island.id) in t.get("signed", {}):
            continue
        kinds = [c["type"] for c in t["clauses"]]
        if set(kinds) <= set(cl.WARTIME):
            continue
        key = f"t{t['id']}"
        if key in answered:
            continue
        answered[key] = ctx.calendar.turn
        ok, reason = _judge_treaty(ctx, island, t, memory)
        kind = "sign_treaty" if ok else "refuse_treaty"
        out.append(Proposal(kind, {"treaty": t["id"], "note": reason}, reason, MINISTRY))
    return out


def _judge_treaty(ctx: Context, island: IslandState, t: dict, memory: dict) -> tuple[bool, str]:
    from hakoniwa_core.diplomacy import clauses as cl
    from hakoniwa_core.diplomacy import war

    world = ctx.world
    partner = t["proposer"]
    if not _trusted(world, island, partner, memory):
        return False, gettext("貴国との前の約束が守られていないため、今は新しい約束を結べません")
    for c in t["clauses"]:
        kind = c["type"]
        if kind == cl.NON_AGGRESSION or kind == cl.NO_NUCLEAR or kind == cl.SWAP:
            continue  # 互いに損のない約束。不可侵・核を持たない約束・融通は受ける
        if kind == cl.ALLIANCE:
            mine = {_enemy(w, island.id) for w in war.open_wars_of(world, island.id)}
            theirs = {_enemy(w, partner) for w in war.open_wars_of(world, partner)}
            if not (mine & theirs):
                return False, gettext("共通の脅威がないため、同盟は結びません")
            continue
        if kind == cl.CONTRACT:
            side = "buy" if c["buyer"] == island.id else "sell"
            terms = Terms(
                partner,
                side,
                c["good"],
                round(c["quantity"] * QUANTITY_SCALE),
                c["price"],
                c["currency"],
                c["turns"],
                carriage=contract_rules.carriage_of(c, ctx.config),
            )
            verdict = _lost_currency(ctx, c) or judge(ctx, island, terms, memory, counter=False)
            if verdict.answer != ACCEPT:
                return False, verdict.reason
            continue
        if kind == cl.AID:
            if c.get("payer") == island.id:
                return False, gettext("援助を約束する余裕がありません")
            continue
        if kind == cl.PEG:
            if c.get("pegger") == island.id:
                return False, gettext("自国の通貨は、相手の通貨に固定しません")
            continue
        if kind == cl.BLOC:
            return False, gettext("今の貿易圏の方針を変えないため、貿易圏の協定は結びません")
        if kind in (cl.FREE_MOVEMENT, cl.REFUGEES):
            return False, gettext("人の受け入れは、今の自国の決まりのままにします")
        return False, gettext("この条項は今は結びません")
    return True, gettext("条約の中身は自国にとっても益があるため、署名します")


def _enemy(w: dict, island_id: int) -> int:
    return w["defender"] if w["attacker"] == island_id else w["attacker"]


# --- 入札の札 -----------------------------------------------------------------------------------


def _tender_bids(ctx: Context, island: IslandState, memory: dict) -> list[Proposal]:
    """ほかの国の受付中の入札（W-268）に、売れる余りのある財なら札を入れる（1 つの入札に 1 度）。
    札の値段は、国内の相場の 5% 引き（売り手が運ぶ入札なら、運賃の目安を足す。SH-06）を出した国の
    通貨に直した額と、札の下限の高い方。上限を超えるなら入れない。札は伏せられるので、添え書きは
    ない。"""
    out: list[Proposal] = []
    world = ctx.world
    floor_rate = ctx.config.get("trade.tender.floor")
    answered = memory["answered"]
    for t in world.ext.get("trade", {}).get("tenders", []):
        if t["state"] != "open" or t["buyer"] == island.id or t["deadline"] < ctx.calendar.turn:
            continue
        key = f"b{t['id']}"
        if key in answered or str(island.id) in t.get("bids", {}):
            continue
        terms = Terms(
            t["buyer"],
            "sell",
            t["good"],
            t["qty"],
            t["cap"],
            t["buyer"],
            t["turns"],
            carriage=contract_rules.carriage_of(t, ctx.config),
        )
        if _blocked(world, island, t["buyer"], t["good"]) is not None:
            continue
        if not _trusted(world, island, t["buyer"], memory):
            continue
        defs = ctx.defs
        if defs.goods.get(t["good"], {}).get("arms"):
            continue
        if defs.goods.get(t["good"], {}).get("food") and island.stats.get("food.ratio", 1.0) < 1.0:
            continue
        ref = island.economy.prices.get(t["good"])
        if not ref or spare(island, t["good"]) < terms.qty:
            continue
        rate = rate_in_own(world, island, t["buyer"])
        freight = freight_in(world, defs, ctx.config, island, terms)
        price = max(
            math.ceil(t["cap"] * floor_rate),
            foreign_price(math.ceil(ref * (1 - SELL_DISCOUNT)) + freight, rate),
        )
        if price > t["cap"]:
            continue
        answered[key] = ctx.calendar.turn
        reason = gettext("{good}の売れる余りで入札に札を入れる").format(
            good=defs.name("goods", t["good"])
        )
        payload = {"tender": t["id"], "good": t["good"], "price": price}
        out.append(Proposal("bid_tender", payload, reason, MINISTRY))
    return out


# --- 自分の不足からの申し込み -------------------------------------------------------------------


def _own_proposals(ctx: Context, island: IslandState, memory: dict) -> list[Proposal]:
    """国内で足りない財を、売れる余りのある国に 1 年の契約で申し込む（3 か月ごと、1 回に 1 件）。
    足りない額（足りない量 × 国内の相場）の大きい財から見る。"""
    world, defs = ctx.world, ctx.defs
    from hakoniwa_core.trade import tradable

    buying = {
        c["good"]
        for c in _contracts(world)
        if island.id in (c["buyer"], c["seller"]) and c["state"] in ("proposed", "active")
    }  # 買っている財も売っている財も、自分からは申し込まない
    wants = []
    for good, ref in island.economy.prices.items():
        if good in POWER_GOODS or good in buying or not tradable(defs, good):
            continue
        if defs.goods.get(good, {}).get("arms") or not ref:
            continue
        short, demand = shortfall(island, good, ctx.config)
        if short >= MIN_QTY and short >= demand * SHORT_SHARE:
            wants.append((-money_of(ref, short), good, short, demand, ref))
    for _, good, short, demand, ref in sorted(wants):
        best = None
        for j in sorted(world.islands):
            other = world.islands[j]
            if j == island.id or not other.has_economy or other.ext.get("inactive"):
                continue
            key = _pair_key(j, good)
            if ctx.calendar.turn - memory["proposed"].get(key, -999) < PROPOSE_WAIT:
                continue
            if _blocked(world, island, j, good) is not None:
                continue
            if not _trusted(world, island, j, memory):
                continue
            theirs = other.economy.prices.get(good)
            room = spare(other, good)
            if not theirs or room < MIN_QTY:
                continue
            rate = rate_in_own(world, island, j)
            price = math.ceil(own_price(theirs, rate) * (1 + PROPOSE_PREMIUM))
            if price > ref * (1 + PROPOSE_CEILING):
                continue
            if best is None or room > best[0]:
                best = (room, j, price)
        if best is None:
            continue
        room, partner, price = best
        qty = _floor_qty(min(short, room))
        limit = _budget_limit(island, ctx)
        if money_of(price, qty) > limit:
            qty = _floor_qty(qty * limit // max(1, money_of(price, qty)))
        if qty < MIN_QTY:
            continue
        memory["proposed"][_pair_key(partner, good)] = ctx.calendar.turn
        share = max(1, round(10 * short / max(1, demand)))
        reason = gettext(
            "{good}が国内で足りず（買い注文の約{share}割が満たされない）、1 年の契約をお願いしたい"
        ).format(good=defs.name("goods", good), share=share)
        terms = Terms(partner, "buy", good, qty, price, island.id, PROPOSE_TURNS)
        return [_propose(terms, reason)]
    return []


def _propose(terms: Terms, reason: str) -> Proposal:
    payload: dict[str, Any] = {
        "partner": terms.partner,
        "side": terms.side,
        "good": terms.good,
        "quantity": terms.qty / QUANTITY_SCALE,
        "price": terms.price,
        "currency": terms.currency,
        "note": reason,
    }
    if terms.indefinite:
        payload["indefinite"] = True
    else:
        payload["turns"] = terms.turns or PROPOSE_TURNS
    if terms.carriage == contract_rules.BY_SELLER:
        payload["carriage"] = terms.carriage
    return Proposal("propose_contract", payload, reason, MINISTRY)


# --- 帳簿を読む（どれも読むだけ。世界の状態に setdefault しない） ------------------------------


def shortfall(island: IslandState, good: str, config: GameConfig) -> tuple[int, int]:
    """前の月の島の市場で満たされなかった買い注文の量（traders.unmet_of）と、買い注文の量
    （1000 分の 1 単位）。"""
    from hakoniwa_core.trade.traders import unmet_of

    for r in island.markets:
        if r.good == good:
            return unmet_of(config, r), r.demand
    return 0, 0


def spare(island: IslandState, good: str) -> int:
    """1 か月に売れる余り（1000 分の 1 単位）: 前の月の島の市場の売れ残りと、国の倉庫の在庫を 1 年で
    割った分。"""
    unsold = 0
    for r in island.markets:
        if r.good == good:
            unsold = max(0, r.supply - r.volume)
            break
    from hakoniwa_core import stock

    return unsold + stock.total(island.warehouse, good) // SPARE_SPREAD


def rate_in_own(world: WorldState, island: IslandState, currency: int) -> int:
    """通貨 currency の 1 単位が自国の通貨でいくらか（× BASIS）。まだ使っていない通貨は、相手の島に
    この島の通貨のレートがあればその逆数、なければ使い始めるときに置く初めのレート（賃金の比）。"""
    from hakoniwa_core.trade import fx

    if currency == island.id:
        return BASIS
    mine = island.ext.get("trade", {}).get("rates", {})
    if str(currency) in mine:
        return mine[str(currency)]
    other = world.islands.get(currency)
    if other is None:
        return BASIS
    theirs = other.ext.get("trade", {}).get("rates", {})
    if str(island.id) in theirs:
        return fx.inverse(theirs[str(island.id)])
    return fx.initial_rate(island, other)


def own_price(price: int, rate: int) -> int:
    return price * rate // BASIS


def foreign_price(own: float, rate: int) -> int:
    """自国の通貨の値段 own を、レート rate の通貨の値段に（切り上げ。安く言いすぎない）。"""
    return max(1, math.ceil(own * BASIS / max(1, rate)))


def _fx_enough(island: IslandState, terms: Terms) -> bool:
    from hakoniwa_core.economy import export_plan

    held = island.ext.get("trade", {}).get("fx", {})
    have = sum(held.get(entity, {}).get(str(terms.currency), [0, 0])[0] for entity in ("gov", "cb"))
    # 国営の商社が中央銀行に預けている分（FX-83）は、契約の払いに使えない
    have -= export_plan.deposits_held(island, terms.currency)
    return have >= money_of(terms.price, terms.qty) * FX_MONTHS


def _budget_limit(island: IslandState, ctx: Context) -> int:
    from hakoniwa_core import autoplan

    spending = sum(v for k, v in island.economy.spending.items() if k != "bonds")
    share = BUDGET_SHARE_TIGHT if autoplan._consolidating(island, ctx.config) else BUDGET_SHARE
    return int(spending * share)


def _blocked(world: WorldState, island: IslandState, partner: int, good: str) -> str | None:
    """戦争・禁輸で結べないなら、そのわけ。"""
    from hakoniwa_core.diplomacy import war

    if war.open_war(world, island.id, partner) is not None:
        return gettext("戦争の相手とは結べません")
    other = world.islands.get(partner)
    for a, b in ((island, partner), (other, island.id)):
        if a is None:
            continue
        goods = a.policy.embargoes.get(str(b))
        if goods is not None and (not goods or good in goods):
            return gettext("禁輸の間は結べません")
    return None


def _trusted(world: WorldState, island: IslandState, partner: int, memory: dict) -> bool:
    """相手が前の約束を守ってきたか: 覚えている契約の約束破りと、相手の条約の違反の記録（公開の
    信用の傷）の重みの合計が GRUDGE_LIMIT より小さいか。"""
    turn = world.turn
    broken = len(memory["grudges"].get(str(partner), []))
    other = world.islands.get(partner)
    if other is not None:
        for v in other.ext.get("diplomacy", {}).get("violations", []):
            if turn - v["turn"] < GRUDGE_TURNS:
                broken += v.get("weight", 1)
    return broken < GRUDGE_LIMIT


def _remember_broken(world: WorldState, island_id: int, memory: dict) -> None:
    """前の月に相手が契約を守らなかったこと（相手のせいの不足・期間の途中の解約）を覚える。どちらの
    国のせいかは contracts.fault_of（封鎖・禁輸は数えない）。"""
    turn = world.turn
    grudges = memory["grudges"]
    seen = memory["seen"]
    for c in _contracts(world):
        if island_id not in (c["seller"], c["buyer"]):
            continue
        partner = c["buyer"] if c["seller"] == island_id else c["seller"]
        if c.get("short_turn") == turn and c.get("short", 0) > 0:
            at_fault = contract_rules.fault_of(c)
            # 同じ契約の不足は 1 年に 1 度だけ数える（続けて届かない月を 1 つずつ数えると、1 つの
            # 契約のつまずきだけで取引をやめてしまう）
            key = str(c["id"])
            if at_fault == partner and turn - memory["shorts"].get(key, -999) >= SHORT_GRUDGE_WAIT:
                memory["shorts"][key] = turn
                grudges.setdefault(str(partner), []).append(turn)
        if c.get("cancelled_by") == partner and c["id"] not in seen:
            seen.append(c["id"])
            grudges.setdefault(str(partner), []).append(turn)


def _forget_old(ctx: Context, memory: dict) -> None:
    """覚えを小さく保つ: 古い約束破り・済んだ申し込みへの返事の印・古い申し込みの印を捨てる。"""
    turn = ctx.calendar.turn
    world = ctx.world
    for key, turns in list(memory["grudges"].items()):
        kept = [t for t in turns if turn - t < GRUDGE_TURNS]
        if kept:
            memory["grudges"][key] = kept
        else:
            del memory["grudges"][key]
    for table, wait in ((memory["countered"], COUNTER_WAIT), (memory["proposed"], PROPOSE_WAIT)):
        for key in [k for k, t in table.items() if turn - t >= wait]:
            del table[key]
    contracts = {c["id"] for c in _contracts(world)}
    memory["seen"] = [i for i in memory["seen"] if i in contracts]
    memory["shorts"] = {k: t for k, t in memory["shorts"].items() if int(k) in contracts}
    live = {f"c{c['id']}" for c in _contracts(world) if c["state"] == "proposed"}
    live |= {f"ch{ch['id']}" for ch in world.ext.get("trade", {}).get("contract_changes", [])}
    live |= {
        f"t{t['id']}"
        for t in world.ext.get("diplomacy", {}).get("treaties", [])
        if t["state"] == "proposed"
    }
    live |= {
        f"b{t['id']}" for t in world.ext.get("trade", {}).get("tenders", []) if t["state"] == "open"
    }
    memory["answered"] = {k: t for k, t in memory["answered"].items() if k in live}


# --- 小さな部品 ---------------------------------------------------------------------------------


def _contracts(world: WorldState) -> list[dict[str, Any]]:
    return world.ext.get("trade", {}).get("contracts", [])


def _trading(
    world: WorldState, island_id: int, good: str, side: str, after: int | None = None
) -> bool:
    """島が財 good を side（buy・sell）の側で、効いているか申し込み中の契約で扱っているか。物の援助
    （値段 0 の片道の契約。相手の承諾なしに効く）は数えない（相手が小さな援助を送るだけで、その品の
    売り・買いを止められないように。ネオンの見直し #9497）。

    after（ターン）を渡すのは留守を預かる政府の返事（FX-100）で、効いている契約は次のターン
    after + 1 にも効く物だけを数える（このターンに受けた条件の変更で延びる物は数え、このターンで
    終わる物は数えない。受けた契約は次のターンから効くので、終わる契約とは重ならない）。"""
    key = "buyer" if side == "buy" else "seller"
    for c in _contracts(world):
        if c[key] != island_id or c["good"] != good or c.get("aid"):
            continue
        if c["state"] == "proposed":
            return True
        if c["state"] == "active" and (
            after is None or contract_rules.next_turn_terms(world, c, after) is not None
        ):
            return True
    return False


def _find_contract(world: WorldState, contract_id: int) -> dict[str, Any] | None:
    return next((c for c in _contracts(world) if c["id"] == contract_id), None)


def terms_of(c: dict[str, Any], island_id: int, config: GameConfig) -> Terms:
    """契約 c の条件を、島 island_id の側から見た物（留守を預かる政府の返事 FX-100 も使う）。"""
    side = "buy" if c["buyer"] == island_id else "sell"
    partner = c["seller"] if side == "buy" else c["buyer"]
    return Terms(
        partner,
        side,
        c["good"],
        c["qty"],
        c["price"],
        c["currency"],
        c.get("turns"),
        bool(c.get("indefinite")),
        contract_rules.carriage_of(c, config),
    )


def _floor_qty(qty: float) -> int:
    """量を 0.1 単位に切り捨てる（1000 分の 1 単位）。"""
    return int(qty) // MIN_QTY * MIN_QTY


def _pair_key(partner: int, good: str) -> str:
    return f"{partner}:{good}"


def _currency_label(world: WorldState, island_id: int) -> str:
    from hakoniwa_core.trade import currency_label

    return currency_label(world, island_id)
