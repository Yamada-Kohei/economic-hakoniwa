"""船の前注文（FX-60。2026-11-10、W-244）。

島に造船所（輸送船を作る作り方で動いている、差し押さえや閉鎖の途中でない造船所）があれば、海運業は
船を市場で買う代わりに、島の造船所に前もって注文します。島に造船所がなければ今どおり市場で買います
（trade/ships.py の ships_wanted）。

注文する隻数（order_wanted）: 直近 trade.cost_turns ターンの半分以上で船が足りずに荷を残していたら、
載せられなかった荷を運ぶのに要った船（``economy["ships_short_load"]``。荷の重さ × 往復の区画 ÷ 船の
速さ。1ターンの船出の分が往復の間ずっと船をふさぐので、毎ターン同じだけ荷が残るなら、これだけの船が
足りない）の平均を隻数に直した分（1隻に切り上げ。少なくとも1隻）と、寿命の来る船の買い替え（FX-11）の
大きいほうから、手元の船と注文済みで届いていない船を引いた分。注文は1隻単位です。

代金（1隻の値段は注文のときの島の値段。船の値段の上げ止め FX-110 が働く島では、外国の船を借りるのと
同じ費用になる値段まで。造る費用がそれに収まる造船所だけが受ける）は、注文のときに
trade.order_deposit、造船所が作り上げた割合に合わせて trade.order_progress、引き渡しで残りを払います
（現実の新造船の契約の、契約・起工・進水・引き渡しの分割払い）。払えない分は次のターンに持ち越し、次の支払いの見込み
（economy/start.py の next_payments）に入れて、運転資金を借りるか持ち主が出します。

造船所は、手元の輸送船（作った船と売れ残りの船）を古い注文から順に取り置き（取り置いた船は市場に
出さない）、注文の残りの分を操業目標に足して先に作ります（production_goal）。作り上げて残りの代金が
払われたら引き渡し、海運業はそれを次の貿易の段で船団に入れます（ships.commission）。

資金繰り（FX-103。W-354。trade.order_funding）: 入なら、民営の海運業は、代金の全額を
手元の余り（次の支払いの firms.operating_turns ターン分・借りの返済・未払いの賃金と税・このターンに
買う燃料を残した分。_keep）と持ち主の出せるお金（_room）で払える隻数だけ注文し、手付けしか払えない
分の手付けを次の支払いに足さない。注文のときに今払う手付けも、残した分を削らない額までにし、足りない
分はこのターンの銀行の段で持ち主が出して、次のターンの初めに払う。船の代金は運転資金で借りず、持ち主
の出資で賄う（modules/banking の運転資金）。
入なら、どの海運業の注文も、買い手が払えずに取り消したときに足りない船の記録を数え直し（引き渡しと
同じ）、届く見込みと次のターンに払う額の見込みは、造船所の手元の船（作り上げて注文に回していない分）
を先に数える（_due_turn・_next_due）。

注文の値段と造船所の採算（FX-117。W-389。trade.order_price、既定は切）: 造船所のある島の海運業は市
場で船を買わないので、島の船の値段は、頼まれた値段と離れて安いまま動かない。切なら、造船所はその値
段で材料を買うかを決めるので、頼まれた船を造らずに期日を過ぎることがある。入なら、作り終えていない
注文のある造船所は、動かし続けるかを頼まれた値段で決め（prices_for）、注文の値段は、造る費用にもう
け（trade.order_price.markup）を足した見積もりより安くしない（quote）。民営の造船所は、注文の船を造
り終えるまで作り方を見直さない（modules/firms の _recipe_choices）。
入なら、海運業は、造れる見込みのない造船所には頼まず、市場で買う（_can_build）: 期日に届けられずに注
文を取り消した造船所（取り消した月から trade.order_late_turns ターンの間）と、1 隻を造る原料が、手元
の分に、造る間に島の市場で買える分を足しても足りない造船所。切なら、取り消したその月に、同じ造船所へ
また頼む。

取り消し:
- 届く見込みのターン（注文のときの造船所の全力で、前の注文を作り終えてから作る見込み）を
  trade.order_late_turns 過ぎても作り上がらない注文は取り消し、前払いを造船所の預金から返す。返し
  きれない分は造船所の借り（``economy["order_refunds"]``）に残して、後のターンに返す。造船所が倒産
  すると、その借りは差し押さえの記録の請求（貸し手と同じ順のふつうの請求。arrears.ORDERS）になる。
  差し押さえの間に取り消した注文の返しきれない分も、同じ請求に足す。
- 注文した海運業が倒産した（差し押さえられた）か、なくなったら、注文を取り消し、前払いは返さない
  （買い手の不履行）。作りかけの船と取り置いた船は造船所の在庫に戻り、市場で売る。
- 作り上げたのに残りの代金が払われないまま、届く見込みから trade.order_late_turns 過ぎた注文も、
  買い手の不履行として同じく取り消す。
- 造船所を取り壊す・たたむときは、残った注文をみな取り消して前払いを返す（cancel_all。差し押さえた
  造船所の取り壊しでは、返しきれない分を請求に足してから分ける）。
造船所が倒産しても、管財人のもとで動き続けて注文の船を作り続け、居抜きで買った会社が注文を引き継ぐ
（施設はそのままなので、注文もそのまま残る）。

船を頼めない国（SH-24。trade.contract_carriage が入のときだけ。cannot_order）: 船が足りないのに船の
当てがない海運業。契約の荷を手配する国がこれに当たる間は、足りない船を、船を貸している国の 1 つに
数える（modules/trade/carriage.py）。期日に届かないか、代金を払えずに取り消した注文があれば、その
ターンを海運業に残し（FAILED）、船が船団に入ったら消す。取り消しの後に頼み直した注文があれば、届く
まで残す。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, lots, stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    SEIZED,
    STATE_FACILITIES,
    Payer,
    books,
    entity_of,
    funds,
    is_seized,
    is_shut,
    is_stopped,
    payer_of,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.prices import subsidized_floor
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState, LogEntry
from hakoniwa_core.trade import closed, shipping_of, ships
from hakoniwa_core.units import QUANTITY_SCALE, from_milli, money_of, part, round_money, to_basis

MILLI = QUANTITY_SCALE
ORDERS = "ship_orders"  # 造船所の economy: 受けた前注文（古い順）
REFUNDS = "order_refunds"  # 造船所の economy: 返しきれなかった前払い（払い先 → 額）
DUE = "ship_order_due"  # 海運業の economy: 次のターンに払う前注文の代金の見込み
SHORT_LOAD = "ships_short_load"  # 海運業の economy: 載せられなかった荷を運ぶのに要った船の重さ
FAILED = ships.FAILED  # 海運業の economy: 届かないか払えない注文を取り消したターン（SH-24）
LATE = "order_late"  # 造船所の economy: 期日に届けられずに注文を取り消したターン（FX-117）
PAYMENT = "ship_order"  # 仕訳の種類: 前注文の代金
REFUND = "ship_order_refund"  # 仕訳の種類: 前払いの返金


# --- 造船所と注文 ------------------------------------------------------------------


def funding(config: GameConfig) -> bool:
    """船の前注文の資金繰り（FX-103。trade.order_funding）が入か。"""
    return bool(config.get("trade.order_funding"))


def owner_funded(config: GameConfig, f: Facility) -> bool:
    """f が、船の代金を運転資金で借りずに手元と持ち主のお金で払う海運業か（FX-103 が入で、民営の
    海運業）。"""
    return (
        funding(config)
        and f.owner == OWNER_PRIVATE
        and f.kind == config.get("trade.shipping_facility")
    )


def builds_ships(defs: Defs, config: GameConfig, f: Facility) -> bool:
    """f が今の作り方で輸送船を作る、動いている造船所か（差し押さえや閉鎖の途中も含む）。"""
    if not f.built or not fac.located(f):
        return False
    return fac.outputs_of(defs, f).get(config.get("trade.ship_good"), 0) > 0


def yards(island: IslandState, defs: Defs, config: GameConfig) -> list[Facility]:
    """新しい注文を受けられる造船所（差し押さえ・閉鎖の途中・止めた・休止にした造船所は
    受けない）。"""
    return [
        f
        for f in sorted(island.facilities, key=lambda f: f.id)
        if builds_ships(defs, config, f)
        and SEIZED not in f.economy
        and "closing" not in f.economy
        and not is_shut(f)
    ]


def orders_of(f: Facility) -> list[dict[str, Any]]:
    return f.economy.get(ORDERS, [])


def backlog(f: Facility) -> int:
    """造船所の注文で、まだ作っていない船（1000 分の 1 隻）。"""
    return sum(o["qty"] - o["built"] for o in orders_of(f))


def reserved(config: GameConfig, f: Facility, good: str) -> int:
    """造船所が注文のために取り置いた good（輸送船）の在庫の量。市場には出さない。作りかけ
    （MK-52）で作り上げた分は在庫にないので除く。"""
    if good != config.get("trade.ship_good"):
        return 0
    return max(0, sum(o["built"] for o in orders_of(f)) - lots.wip(f, good))


def on_order(island: IslandState, buyer: Facility) -> int:
    """海運業 buyer が注文して、まだ届いていない船（1000 分の 1 隻）。"""
    return sum(o["qty"] for f in island.facilities for o in orders_of(f) if o["buyer"] == buyer.id)


def _value(o: dict[str, Any]) -> int:
    return money_of(o["price"], o["qty"])


def _scheduled(config: GameConfig, o: dict[str, Any], built: int) -> int:
    """作り上げた量が built のときまでに払う代金（引き渡しの残りは含まない）。"""
    value = _value(o)
    share = config.get("trade.order_deposit") + config.get("trade.order_progress") * built / max(
        1, o["qty"]
    )
    return min(value, round_money(value * share))


def _out(defs: Defs, config: GameConfig, f: Facility) -> int:
    return fac.outputs_of(defs, f).get(config.get("trade.ship_good"), 0)


def _free(config: GameConfig, f: Facility) -> int:
    """造船所 f の手元の船のうち、注文に回していない分（作りかけで作り上げた分を含む。MK-52）。次の
    ターンの市場の段の初めに、古い注文から順に回る（run）。"""
    good = config.get("trade.ship_good")
    made = stock.total(f.stock, good) + lots.wip(f, good)
    return max(0, made - sum(o["built"] for o in orders_of(f)))


def _due_turn(defs: Defs, config: GameConfig, f: Facility, qty: int, turn: int) -> int:
    """造船所 f に qty を注文したときに届く見込みのターン（前の注文を作り終えてから全力で作る）。

    FX-103 が入なら、造船所の手元の船（_free）を先に数え、足りない分だけを作る見込みにする（手元の
    船で足りれば次のターン）。"""
    out = max(1, _out(defs, config, f))
    if funding(config):
        left = max(0, backlog(f) + qty - _free(config, f))
        return turn + max(1, -(-left // out))
    return turn + -(-(backlog(f) + qty) // out)


def _cost(island: IslandState, defs: Defs, config: GameConfig, yard: Facility, turn: int) -> int:
    """造船所 yard が船 1 隻を造る費用（変動費と設備の傷み。市場で売る一番安い値段と同じ）。"""
    good = config.get("trade.ship_good")
    rate = freight_rates.facility_rates(island, defs, config).get(yard.id, 0)
    wage = yard.economy.get("wage") or island.economy.average_wage  # 人を雇う前の造船所
    prices = island.economy.prices
    return subsidized_floor(island, defs, config, yard, good, prices, wage, rate, turn)


def takers(
    island: IslandState, defs: Defs, config: GameConfig, turn: int
) -> tuple[list[Facility], dict[int, int]]:
    """新しい注文を受ける造船所と、造船所 → 船 1 隻の見積もり（quote）。

    船の値段の上げ止め（FX-110）の働く島では、海運業は上限より高くは払わず、造船所は造る費用より安く
    は受けない（市場の売りと同じ）ので、費用が上限より高い造船所は受けない。働かない島（船が公定価格
    の計画経済など）では、どの造船所も受け、費用も見積もりも見ない（空の表。注文の値段は島の値段）。
    FX-117 が入なら、どの島でも、造れる見込みのない造船所（_can_build）には頼まない。"""
    open_ = yards(island, defs, config)
    if priced(config):
        open_ = [y for y in open_ if _can_build(island, defs, config, y)]
    top = ships.most_to_pay(island, defs, config)
    if top is None:
        return open_, {}
    costs = {y.id: _cost(island, defs, config, y, turn) for y in open_}
    open_ = [y for y in open_ if costs[y.id] <= top]
    return open_, {y.id: quote(config, costs[y.id], top) for y in open_}


# --- 注文の値段と造船所の採算（FX-117） -----------------------------------------------------


def priced(config: GameConfig) -> bool:
    """造船所が、受けた注文の値段で採算を見るか（FX-117。trade.order_price）。"""
    return bool(config.get("trade.order_price.enabled"))


def quote(config: GameConfig, cost: int, top: int) -> int:
    """注文を受ける造船所が船 1 隻に付ける見積もり。造る費用 cost に、FX-117 が入なら
    trade.order_price.markup の割合のもうけを足す。海運業の払う一番高い値段 top は超えない（cost が
    top を超える造船所は注文を受けない。takers）。"""
    if not priced(config):
        return cost
    return min(round_money(cost * (1 + config.get("trade.order_price.markup"))), top)


def _can_build(island: IslandState, defs: Defs, config: GameConfig, yard: Facility) -> bool:
    """造船所 yard に、船を 1 隻造れる見込みがあるか（FX-117）。渡せる船が手元にあれば真。なけれ
    ば、次のどちらかのとき偽:

    - 期日に届けられずに注文を取り消したばかり（LATE。run が trade.order_late_turns ターンで消す）。
      取り消したその月に頼み直しても、人や材料が足りないわけは変わっていない。
    - 1 隻を造る原料（電気を除く）のどれかが、手元の分に、全力で造る間に島の市場で買える分（前の
      ターンの売りが続くと見る）を足しても足りない。市場の記録がまだない島では見ない。"""
    left = MILLI - _free(config, yard)  # 作りかけがあれば、その残りだけ
    if left <= 0:
        return True
    if LATE in yard.economy:
        return False
    offered = island.economy.finance.get("supply")
    if not offered:
        return True
    made = max(1, _out(defs, config, yard))
    turns = -(-left // made)
    return all(
        stock.total(yard.stock, good) + turns * (offered.get(good) or [0])[-1]
        >= -(-qty * left // made)
        for good, qty in fac.recipe_of(defs, yard)["inputs"].items()
        if good != config.get("power.good")
    )


def prices_for(
    defs: Defs, config: GameConfig, f: Facility, prices: dict[str, int]
) -> dict[str, int]:
    """施設 f の採算を見る値段の表（FX-117）。作り終えていない注文のある造船所には、輸送船の値段を、
    島の値段と、いま作っている一番古い注文の値段の高いほうにした表を返す。ほかの施設には prices を
    そのまま返す。

    海運業は、造船所のある島では市場で船を買わない（FX-60）。市場には売れ残りだけが並んで値段が下
    がり続けるか、売り買いがなく古い値段のまま動かないので、島の値段で見ると、頼まれた船を造れば採
    算が合うのに材料を買わない。今ある造船所を動かし続けるかを決める所だけに使う。新しく建てるか、
    大きくするか、買い取るかは、注文が済んだ後の売れ行きで決まるので、島の値段で見る。"""
    left = next((o for o in orders_of(f) if o["built"] < o["qty"]), None)
    if left is None or not priced(config) or not builds_ships(defs, config, f):
        return prices
    good = config.get("trade.ship_good")
    if left["price"] <= prices.get(good, 0):
        return prices
    return {**prices, good: left["price"]}


# --- 注文する隻数 ------------------------------------------------------------------


def whole(qty: int) -> int:
    """1隻単位に切り上げる。"""
    return -(-qty // MILLI) * MILLI if qty > 0 else 0


def short_ships(config: GameConfig, f: Facility) -> int:
    """直近 trade.cost_turns ターンの船が足りなかったターンの割合と載せられなかった荷から見込んだ、
    足りない船（1000 分の 1 隻。1隻単位。半分より少ないターンしか足りなかったなら 0）。"""
    history = f.economy.get("ships_short", [])
    turns = config.get("trade.cost_turns")
    if len(history) < turns or sum(history) * 2 < len(history):
        return 0
    loads = f.economy.get(SHORT_LOAD, [])
    average = sum(loads) // max(1, len(loads))
    ships = average // max(1, config.get("trade.ship_capacity"))
    return max(MILLI, whole(ships))


def order_wanted(island: IslandState, config: GameConfig, f: Facility, turn: int) -> int:
    """海運業 f が造船所に注文する船（1000 分の 1 隻。1隻単位）。"""
    life = config.get("trade.ship_life")
    ahead = config.get("trade.ship_order_turns")
    retiring = sum(q for since, q in f.economy.get("fleet", []) if turn + ahead - since >= life)
    renew = 0
    if retiring > 0:
        used = ships.ships_of_load(config, max(f.economy.get("used", []), default=0))
        renew = whole(min(retiring, used - (ships.fleet(f) - retiring)))
    want = max(short_ships(config, f), renew)
    have = stock.total(f.stock, config.get("trade.ship_good")) + on_order(island, f)
    return whole(max(0, want - have))


def _keep(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, payer: Payer, turn: int
) -> int:
    """民営の海運業 f が船の代金に回す前に手元に残すお金（FX-103）: 次の支払い（船の代金を除く）と
    借りの返済（banks.payments_due）の firms.operating_turns ターン分・未払いの賃金と税・この
    ターンに買う燃料（値幅の上端で）。重機・トラックを買う前に残すお金（C1）と、燃料の備えの前に
    残すお金（FM-63）にならう。"""
    from hakoniwa_core.economy import arrears, banks
    from hakoniwa_core.economy.start import fuel_to_buy, next_payments, ships_to_buy
    from hakoniwa_core.trade import ships

    entity = payer.entity
    operating = next_payments(island, defs, config, f) - ships_to_buy(island, config, f)
    operating -= fuel_to_buy(island, defs, config, f)  # 燃料は下で 1 回だけ足す
    keep = config.get("firms.operating_turns") * (
        operating + banks.payments_due(island, entity, turn)
    )
    keep += arrears.total(island, entity) + arrears.total(island, entity, arrears.TAX_ARREARS)
    band = to_basis(config.get("market.band"))
    for good, qty in sorted(ships.fuel_wanted(island, config, f).items()):
        price = island.economy.prices.get(good, 0)
        keep += money_of(price + part(price, band), qty)
    return keep


def _room(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, payer: Payer, keep: int
) -> int:
    """民営の海運業 f が新しい注文の代金に回せるお金（FX-103）: 手元の使えるお金から残すお金 keep
    （_keep）を引いた余りに、持ち主の出せるお金を足し、注文済みの船の払い残しを引いた額。

    持ち主の出せるお金は、企業の施設は企業の預金（companies.spare）、ほかは資産を持つ層の預金から
    暮らしの分（living_keep）を 2 ターン分残した額。注文は家計の買い物より前の市場の段で決め、出資は
    同じターンの銀行の段で、家計がこのターンの暮らしの分を使った後の預金から、次のターンの暮らしの
    分を残して出すため（1 ターン分だけ残すと、出せると見て注文した分をその銀行の段で出せなかった。
    ネオンの見直し #9569）。"""
    from hakoniwa_core.economy import companies, households

    number = companies.private_firm_of(island, f)
    if number is not None:
        owners = companies.spare(island, number)
    else:
        owners = max(
            0,
            households.owners_spare(island, defs, config)
            - households.living_keep(island, defs, config),
        )
    left = sum(
        _value(o) - o["paid"] for y in island.facilities for o in orders_of(y) if o["buyer"] == f.id
    )
    return max(0, funds.available(island, payer) - keep) + owners - left


def _set_due(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> None:
    """海運業 f の次の支払いの見込み（DUE）を、今の注文から決め直す（FX-103。注文した次のターンの
    払いを、このターンの銀行の段で持ち主が出せるように）。"""
    due = sum(
        _next_due(defs, config, y, f.id)
        for y in sorted(island.facilities, key=lambda y: y.id)
        if orders_of(y)
    )
    if due > 0:
        f.economy[DUE] = due
    else:
        f.economy.pop(DUE, None)


def place(island: IslandState, defs: Defs, config: GameConfig, f: Facility, turn: int) -> int:
    """海運業 f が島の造船所に船を注文し、手付けを払う。注文した量を返す。造船所がなければ -1
    （市場で買う）。手付けが払えずに注文できなかった分の手付けは、次の支払いの見込みに足す。

    FX-103 が入なら、民営の海運業は代金の全額を払える隻数（_room）だけ注文し、注文しなかった分の
    手付けは次の支払いに足さない。"""
    if not yards(island, defs, config):
        return -1
    want = order_wanted(island, config, f, turn)
    if want <= 0:
        return 0
    price = ships.ship_value(island, defs, config)
    candidates, quotes = takers(island, defs, config, turn)
    if not candidates:  # どこも受けなければ市場で買う（輸入の船を待つ。FX-110・FX-117）
        return -1
    yard = min(candidates, key=lambda y: (_due_turn(defs, config, y, want, turn), y.id))
    price = max(price, quotes.get(yard.id, 0))
    payer = payer_of(defs, config, f)
    payee = entity_of(config, yard)
    deposit = config.get("trade.order_deposit")
    per_ship = round_money(money_of(price, MILLI) * deposit)
    qty = want
    funded = owner_funded(config, f)
    keep = _keep(island, defs, config, f, payer, turn) if funded else 0
    if payer.entity != payee:
        if funded:  # 代金の全額を払える隻数だけ（FX-103。手付けの割合によらず全額で見る）
            unit = money_of(price, MILLI)
            if unit > 0:
                room = _room(island, defs, config, f, payer, keep)
                qty = min(want, max(0, room) // unit * MILLI)
        elif per_ship > 0:
            qty = min(want, funds.available(island, payer) // per_ship * MILLI)
    if qty < want and not funded:
        f.economy[DUE] = f.economy.get(DUE, 0) + per_ship * (want - qty) // MILLI
    if qty <= 0:
        return 0
    order = {
        "buyer": f.id,
        "payer": payer.entity,
        "item": payer.item or "",
        "qty": qty,
        "built": 0,
        "price": price,
        "paid": 0,
        "placed": turn,
        "due": _due_turn(defs, config, yard, qty, turn),
    }
    yard.economy.setdefault(ORDERS, []).append(order)
    # FX-103 が入なら、今払う手付けは残すお金（_keep。このターンの燃料と、同じターンの銀行の段で
    # 返す借りの分も入る）を削らない額まで。足りない分は次の支払いの見込み（_set_due）に入り、この
    # ターンの銀行の段で持ち主が出して、次のターンの初めに払う
    limit = max(0, funds.available(island, payer) - keep) if funded else None
    _collect(island, config, yard, order, _scheduled(config, order, 0), limit)
    if funded:
        _set_due(island, defs, config, f)
    island.log.append(
        LogEntry(
            "ship_order_placed",
            {"count": from_milli(qty), "x": yard.x, "y": yard.y, "turns": order["due"] - turn},
        )
    )
    return qty


# --- 船を頼めない国と、代わりに頼める国（SH-24） -------------------------------------------


def cannot_order(island: IslandState, config: GameConfig, turn: int) -> bool:
    """島の海運業が、船を頼めないままか（SH-24）。注文と買い物をする市場の段より後に見る。わけは問わ
    ず、次のどれかなら真。

    1. 海運業がないか、閉鎖の途中か、止まった差し押さえ。
    2. 注文する決まり（short_ships）どおりに船が足りないのに、期日を過ぎていない注文も、このターンに
       船団に入った船もない。
    3. 期日に届かないか、代金を払えずに注文を取り消した後、まだ船が入っていない（FAILED）。取り消し
       てすぐ頼み直した注文は期日前なので、2 だけでは頼めているように見える。"""
    f = shipping_of(island, config)
    if f is None or not f.built or is_stopped(f) or FAILED in f.economy:
        return True
    if short_ships(config, f) <= 0:
        return False
    if any(since == turn for since, _ in f.economy.get("fleet", [])):
        return False
    return not any(
        o["buyer"] == f.id and o["due"] >= turn for y in island.facilities for o in orders_of(y)
    )


def can_add_ships(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> bool:
    """島の海運業が、自分の島の造船所に船を頼んで増やせるか（SH-24 で、足りない船を数える先の国）。
    注文を受ける造船所があり、海運業が cannot_order でも差し押さえ中でもなく、船を持っている。船を 1
    隻も持たない海運業は、貸せる船が出払っているのではないので除く（運賃の見積もりにも船の傷みが入ら
    ず、船を持つ国より安く見える。_estimate）。"""
    f = shipping_of(island, config)
    if f is None or is_seized(f) or ships.fleet(f) <= 0 or cannot_order(island, config, turn):
        return False
    return bool(takers(island, defs, config, turn)[0])


def ready_to_add(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> bool:
    """can_add_ships の島の海運業が、すぐ船を増やせそうか（SH-24 で、数える先の国を選ぶ順に使う）:
    このターンに動いたか、渡せる船を持つ造船所が注文を受け、海運業が船 1 隻の代金の全額を払える（民
    営はFX-103 と同じ数え方）。"""
    f = shipping_of(island, config)
    assert f is not None
    open_, quotes = takers(island, defs, config, turn)
    open_ = [y for y in open_ if y.operating_rate > 0 or _free(config, y) >= MILLI]
    if not open_:
        return False
    payer = payer_of(defs, config, f)
    if any(entity_of(config, y) == payer.entity for y in open_):
        return True  # 同じ財布の中の注文（国庫直轄どうし）にお金はいらない
    cheapest = min(quotes.get(y.id, 0) for y in open_)
    price = max(ships.ship_value(island, defs, config), cheapest)
    if owner_funded(config, f):
        keep = _keep(island, defs, config, f, payer, turn)
        return _room(island, defs, config, f, payer, keep) >= money_of(price, MILLI)
    return funds.available(island, payer) >= money_of(price, MILLI)


def _keep_failure(config: GameConfig, f: Facility, turn: int) -> None:
    """海運業 f の注文を、期日に届かないか代金を払えずに取り消したターンを残す（SH-24）。"""
    if ships.contract_carriage_on(config):
        f.economy[FAILED] = turn


def _forget_failure(island: IslandState, config: GameConfig, f: Facility, turn: int) -> None:
    """取り消しから trade.cost_turns ターンのうちに頼み直さなかったら、取り消しの記録を消す（代金を
    払えずに取り消した注文は、足りない船の記録を数え直すので、同じだけ足りなければ、ちょうどそのター
    ンに頼み直す）。頼み直した注文があれば、船が入るまで残す（ships.commission が消す）。"""
    since = f.economy.get(FAILED)
    if since is None or turn - since <= config.get("trade.cost_turns"):
        return
    if on_order(island, f) <= 0:
        f.economy.pop(FAILED)


# --- 毎ターンの進み ----------------------------------------------------------------


def _buyer_payer(o: dict[str, Any]) -> Payer:
    return Payer(o["payer"], o.get("item") or None)


def _collect(
    island: IslandState,
    config: GameConfig,
    yard: Facility,
    o: dict[str, Any],
    due: int,
    limit: int | None = None,
) -> None:
    """注文 o の払うべき額 due まで、買い手が払える分（limit があれば limit まで）を払う。"""
    owed = due - o["paid"]
    if owed <= 0:
        return
    payer = _buyer_payer(o)
    payee = entity_of(config, yard)
    if payer.entity != payee:
        owed = min(owed, funds.available(island, payer))
        if limit is not None:
            owed = min(owed, limit)
        funds.pay(island, payer, payee, owed, PAYMENT)
    o["paid"] += max(0, owed)


def _yard_payer(config: GameConfig, yard: Facility) -> Payer:
    entity = entity_of(config, yard)
    return Payer(entity, STATE_FACILITIES if entity == ledger.GOV else None)


def _refund(
    island: IslandState,
    config: GameConfig,
    yard: Facility,
    payee: str,
    amount: int,
    claims: dict[str, Any] | None,
) -> None:
    """前払い amount を造船所の預金から返す。返しきれない分は claims（差し押さえの請求）か、造船所の
    借りに残す。注文した海運業が口座を持たなくなっていれば、国庫に返す（closed.payee。FX-116）。"""
    from hakoniwa_core.economy import arrears

    payer = _yard_payer(config, yard)
    payee = closed.payee(island, payee)
    if amount <= 0 or payer.entity == payee:
        return
    paid = min(amount, funds.available(island, payer))
    funds.pay(island, payer, payee, paid, REFUND)
    left = amount - paid
    if left <= 0:
        return
    table = claims.setdefault(arrears.ORDERS, {}) if claims is not None else None
    if table is None:
        table = yard.economy.setdefault(REFUNDS, {})
    table[payee] = table.get(payee, 0) + left


def _claims_of(yard: Facility) -> dict[str, Any] | None:
    seized = yard.economy.get(SEIZED)
    if isinstance(seized, dict) and isinstance(seized.get("claims"), dict):
        return seized["claims"]
    return None


def _cancel(
    island: IslandState,
    config: GameConfig,
    yard: Facility,
    o: dict[str, Any],
    refund: bool,
    claims: dict[str, Any] | None = None,
) -> None:
    """注文 o を取り消す（取り置いた船は造船所の在庫に戻り、市場で売る）。refund なら前払いを
    返す。"""
    yard.economy[ORDERS] = [x for x in orders_of(yard) if x is not o]
    if not yard.economy[ORDERS]:
        yard.economy.pop(ORDERS)
    if refund:
        _refund(island, config, yard, o["payer"], o["paid"], claims)
    island.log.append(
        LogEntry(
            "ship_order_cancelled" if refund else "ship_order_defaulted",
            {"count": from_milli(o["qty"]), "x": yard.x, "y": yard.y},
        )
    )


def cancel_all(island: IslandState, config: GameConfig, yard: Facility) -> None:
    """取り壊す・たたむ造船所の注文をみな取り消し、前払いを返す（差し押さえた造船所は、返しきれない
    分を請求に足す。そうでなければ、返しきれない分は返らない）。"""
    from hakoniwa_core.economy import arrears

    claims = _claims_of(yard)
    lost: dict[str, Any] = {}  # 差し押さえていない造船所の返しきれない分（返らない）
    for o in list(orders_of(yard)):
        _cancel(island, config, yard, o, True, claims if claims is not None else lost)
    owed = yard.economy.pop(REFUNDS, {})
    if claims is not None:
        table = claims.setdefault(arrears.ORDERS, {})
        for payee, value in sorted(owed.items()):
            table[payee] = table.get(payee, 0) + value


def claims_on_bankruptcy(yard: Facility) -> dict[str, int]:
    """倒産した造船所の返しきれていない前払い（差し押さえの請求に入れる）。"""
    return {p: v for p, v in sorted(yard.economy.pop(REFUNDS, {}).items()) if v > 0}


def run(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> None:
    """市場の段の初め: 前注文の取り消し・船の取り置き・代金の支払い・引き渡し（作った船は生産の段で
    造船所の在庫に入っている）。海運業の次の支払いの見込み（DUE）も決め直す。"""
    good = config.get("trade.ship_good")
    late = config.get("trade.order_late_turns")
    shipping = shipping_of(island, config)
    if shipping is not None:
        shipping.economy.pop(DUE, None)
    for yard in sorted(island.facilities, key=lambda f: f.id):
        _pay_refunds(island, config, yard)
        if turn - yard.economy.get(LATE, turn) >= late:
            yard.economy.pop(LATE, None)
        if not orders_of(yard):
            continue
        if not yard.built:  # 念のため（工事に戻った施設は注文を受けていられない）
            cancel_all(island, config, yard)
            continue
        claims = _claims_of(yard)
        for o in list(orders_of(yard)):
            buyer = island.facility(o["buyer"])
            if buyer is not None and closed.has_account(buyer) == (o["payer"] == ledger.GOV):
                # 注文した後に海運業の会計が替わった: 残りの代金は、いまの会計で払う。国庫直轄に
                # 替えた後は国の費目から（閉じた口座からは払えず、買い手の不履行になっていた。
                # FX-116）、独立採算か民営に替えた後は海運業の口座から（国が払い続けていた。W-422）
                o["payer"] = entity_of(config, buyer)
                o["item"] = STATE_FACILITIES if o["payer"] == ledger.GOV else ""
            if buyer is None or SEIZED in buyer.economy:
                _cancel(island, config, yard, o, False)
            elif o["built"] < o["qty"] and turn > o["due"] + late:
                _cancel(island, config, yard, o, True, claims)
                _keep_failure(config, buyer, turn)
                if priced(config):
                    yard.economy[LATE] = turn
            elif turn > o["due"] + late:  # 作り上げたのに残りの代金が払われない
                _cancel(island, config, yard, o, False)
                _keep_failure(config, buyer, turn)
                if funding(config):
                    # 払えずに取り消したので、足りない船の記録を数え直す（引き渡しと同じ。数えた
                    # ままだと、同じターンにまた注文する。FX-103）
                    buyer.economy.pop("ships_short", None)
                    buyer.economy.pop(SHORT_LOAD, None)
        # 作りかけ（MK-52。1 隻に仕上がるまで在庫に入らない）も作り上げた割合に数える
        free = (
            stock.total(yard.stock, good)
            + lots.wip(yard, good)
            - sum(o["built"] for o in orders_of(yard))
        )
        for o in orders_of(yard):
            take = max(0, min(free, o["qty"] - o["built"]))
            o["built"] += take
            free -= take
        for o in list(orders_of(yard)):
            if o["built"] < o["qty"]:
                _collect(island, config, yard, o, _scheduled(config, o, o["built"]))
                continue
            _collect(island, config, yard, o, _value(o))
            if o["paid"] >= _value(o):
                _deliver(island, defs, config, yard, o)
        if shipping is not None:
            shipping.economy[DUE] = shipping.economy.get(DUE, 0) + _next_due(
                defs, config, yard, shipping.id
            )
    if shipping is not None and not shipping.economy.get(DUE):
        shipping.economy.pop(DUE, None)
    if shipping is not None:
        _forget_failure(island, config, shipping, turn)


def _pay_refunds(island: IslandState, config: GameConfig, yard: Facility) -> None:
    """造船所の返しきれていない前払いを、払える分だけ返す。"""
    owed = yard.economy.get(REFUNDS)
    if not owed:
        return
    payer = _yard_payer(config, yard)
    for name in sorted(owed):
        payee = closed.payee(island, name)
        paid = owed[name]
        if payee != payer.entity:  # 国が国に返す分は、払わずに消す
            paid = min(paid, funds.available(island, payer))
            funds.pay(island, payer, payee, paid, REFUND)
        owed[name] -= paid
    left = {p: v for p, v in owed.items() if v > 0}
    if left:
        yard.economy[REFUNDS] = left
    else:
        yard.economy.pop(REFUNDS)


def _next_due(defs: Defs, config: GameConfig, yard: Facility, buyer: int) -> int:
    """造船所が次のターンに全力で作ったときに、海運業 buyer が払う代金の見込み（今の払い残しを
    含む）。

    FX-103 が入なら、造船所の手元の船（_free）も先に回す（届く見込みの _due_turn とそろえる。手元の
    船で作り上がる注文は、次のターンに代金の全額が払う額になる）。効くのは注文した直後の見込み
    （_set_due）だけで、市場の段の初めの run の後は手元の船をもう注文に回してある。"""
    room = _out(defs, config, yard)
    if funding(config):
        room += _free(config, yard)
    total = 0
    for o in orders_of(yard):
        add = max(0, min(room, o["qty"] - o["built"]))
        room -= add
        built = o["built"] + add
        due = _value(o) if built >= o["qty"] else _scheduled(config, o, built)
        if o["buyer"] == buyer:
            total += max(0, due - o["paid"])
    return total


def _deliver(
    island: IslandState, defs: Defs, config: GameConfig, yard: Facility, o: dict[str, Any]
) -> None:
    """作り上げて代金を払い終えた注文の船を海運業に渡す（次の貿易の段で船団に入る）。帳簿には、
    渡したときに注文の値段で売り買いしたとして付ける。"""
    good = config.get("trade.ship_good")
    buyer = island.facility(o["buyer"])
    assert buyer is not None
    yard.economy[ORDERS] = [x for x in orders_of(yard) if x is not o]
    if not yard.economy[ORDERS]:
        yard.economy.pop(ORDERS)
    qty = o["qty"]
    batches = stock.take_batches(yard.stock, good, qty, None)
    stock.put_batches(buyer.stock, good, batches)
    value = _value(o)
    books.stock_moved(island, yard.id, good, -qty)
    books.add(island, yard.id, books.SALES, value)
    books.stock_moved(island, buyer.id, good, qty)
    books.add(island, buyer.id, books.PURCHASES, value)
    # 届いた船で様子が変わるので、船が足りなかった記録は数え直す（数えたままだと、同じ不足で
    # また注文する）
    buyer.economy.pop("ships_short", None)
    buyer.economy.pop(SHORT_LOAD, None)
    island.log.append(
        LogEntry("ship_order_delivered", {"count": from_milli(qty), "x": yard.x, "y": yard.y})
    )


def production_goal(defs: Defs, config: GameConfig, f: Facility, goal: int, before: int) -> int:
    """造船所の操業目標 goal に、注文の残り（全力の1ターン分まで）を足す（1ターンに変えるのは全力の
    market.max_target_change まで）。"""
    left = backlog(f)
    if left <= 0 or not builds_ships(defs, config, f):
        return goal
    full = _out(defs, config, f)
    extra = fac.ratio(min(left, full), full)
    limit = round_money(config.get("market.max_target_change") * fac.FULL + 0.5)
    return max(goal, min(fac.FULL, goal + extra, before + limit))
