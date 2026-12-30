"""管財人と居抜きの売り（FM-59・FM-60・BK-50。2026-11-10）の部品。

倒産した施設は、差し押さえた銀行が管財人として働き手と操業目標をそのまま引き継いで動かし続け、売り値を
下げながら売りに出す（現実の会社更生・民事再生・米国の Chapter 11）。閉鎖に入った施設も居抜きで
売りに出す。ここには、売り値の下げ方と、管財人の運転資金（共益債権。DIP ファイナンス）の貸し方・
返し方を置く。
買い手を探すのは参入と撤退の段（modules/firms）、倒産させるのは破綻の段（modules/failures）。

- 売り値: 差し押さえたとき（閉鎖に入ったとき）の帳簿の設備の値打ち（book）の firms.foreclosure_price
  から始め、firms.sale_cut_turns ごとに初めの売り値の firms.sale_cut ずつ下げ、book の
  firms.sale_floor で止める（競売の二度目・三度目の入札）。
- 管財人の運転資金: 次のターンの支払いに施設の預金が足りなければ、変動費の利益が出ている間だけ、差し
  押さえた銀行（自己資本比率の規制か準備の最低限で貸せなければ、島のほかの銀行の預金の多い順）が足りない
  分を貸す。分割で返さず、利子は残高に足す（遅れにならない）。施設が売れたとき・取り壊すとき・国に移る
  ときに、施設のお金から未払い賃金・税・前からの貸し手より先に一度に返す。島に動いている銀行が1つも
  なければ、政府が出す（差し押さえの記録の advance。同じ順で返してもらう）。
- 歯止めと期限（BK-56・FM-78。W-338。2026-12-17。firms.receiver_limits.enabled が入のとき
  だけ）: 利子は、次の支払いとこの月の決算で払う法人税の見込みを超えた預金（余り）から貸し手ごとの
  割合で払い、払えない分は残高に足さず銀行の利益にも数えず未収の利子として覚える。余りで元金、未収の
  利子の順に返す。新しく貸すのは「預金 ＋ 在庫 ＋ 今の売り値」（返す元になる額。枠）から法律の上の
  元金（残高 ＋ 先に償却した額）を引いた分まで。法律の上の元金が枠を超えれば、銀行ごとに返ってくる
  見込みを超えた残高を貸し手の損として先に消し（部分直接償却）、消した額を覚える（請求は残る）。
  返すときは貸し手ごとの法律の上の元金の割合で分ける。差し押さえから
  firms.receiver_limits.loan_turns たっても返しきれないか、次の支払いに足りなければ、動かすのを
  やめて清算に移る（会社更生の廃止から破産へ）。動かさない施設は、取り壊す時（wind_up）までに
  売れなければ取り壊す。切から入に替えた世界の、前から差し押さえている施設は、入に替えた月に差し
  押さえたのと同じに扱う（経過措置）: 期限は入に替えたターンから数え、入に替えたときに残っていた
  元金とその利子は、請求としては残すが枠と期限には数えず、返ってくる見込みを超えた残高は期限までの
  月に割って消す。切なら前のまま。
- 資金計画と、賃金を払えない管財の清算（BK-57・FM-79・FM-80。W-339。2026-12-19。歯止めが入で
  firms.receiver_limits.budget も入のときだけ）: 作り方に産出のある施設は、次の雇用の段の初めに
  何より先に払う差し押さえの後の未払いの賃金と税も、次の支払いとこの月の決算で払う法人税の見込みに
  足した額（来月の資金計画）で見る。足りない分は、期限の内で、審査に通り、枠に収まり、貸し手が
  全部を貸せるときだけ一度に貸し、一部なら貸さない（一部だけ貸すと未払い賃金に消え、原料を
  買えない）。動かしている施設の余り（利子と返済の元）と期限の判定も資金計画で見る。差し押さえの
  後の賃金か税を払えずに残し、全額を借りられない月が firms.receiver_limits.unpaid_turns 続けば
  清算に移る。清算に移した月（期限でも）は、預金の全部で運転資金を返し、働き手を全員解雇して、
  差し押さえの後の請求を記録に移す。海運業はその月に取り壊す。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.economy import (
    SEIZED,
    STATE_FACILITIES,
    Payer,
    arrears,
    banks,
    books,
    facility_entity,
    funds,
    in_receivership,
)
from hakoniwa_core.state import Facility, IslandState, Loan, LogEntry
from hakoniwa_core.units import part, to_basis

ADVANCE = "advance"  # 差し押さえの記録: 政府が出した管財人の運転資金（銀行がないとき）
SALE_BOOK = "sale_book"  # f.economy: 閉鎖に入ったときの帳簿の設備の値打ち（売り値のもと）
# 差し押さえの記録（BK-56・FM-78。歯止めが入のときだけ書く）
UNPAID = "dip_interest"  # 銀行ごとの、払えずに残高に足さなかった利子（未収の利子）
WRITTEN = "dip_written"  # 銀行ごとの、枠を超えて先に償却した元金（法律の上の請求は残る）
WIND_UP = "wind_up"  # 動かさない施設を取り壊すターン（売れなければ）
LIMITS_FROM = "limits_from"  # 歯止めが初めて当たったターン（期限を数え始める）
# 歯止めが初めて当たったときに残っていた元金（切から入に替えた世界の、前から差し押さえている
# 施設だけ。枠と期限に数えない）
BEFORE = "dip_before"
# 差し押さえの記録（BK-57・FM-79。資金計画が入のときだけ書く）
# 差し押さえの後の賃金か税を払えずに残し、資金計画の全額を借りられなかった月が続いた数（FM-79）
UNPAID_MONTHS = "unpaid_months"
# 資金計画の全額が預金か借入でそろったターン（次の月にまた未払いが出たかを数える。BK-57 の⑥）
COVERED = "plan_covered"


# --- 売り値 -------------------------------------------------------------------------


def first_price(config: GameConfig, book: int) -> int:
    """初めの売り値（帳簿の設備の値打ち × firms.foreclosure_price）。"""
    return part(book, to_basis(config.get("firms.foreclosure_price")))


def floor_price(config: GameConfig, book: int) -> int:
    return min(first_price(config, book), part(book, to_basis(config.get("firms.sale_floor"))))


def price_at(config: GameConfig, book: int, since: int, turn: int) -> int:
    """since に売りに出した施設の、turn の売り値。"""
    start = first_price(config, book)
    cut = part(start, to_basis(config.get("firms.sale_cut")))
    steps = max(0, turn - since) // max(1, config.get("firms.sale_cut_turns"))
    return max(floor_price(config, book), start - cut * steps)


def next_cut(config: GameConfig, book: int, since: int, turn: int) -> int | None:
    """次に売り値を下げるターン（下限に着いていれば None）。"""
    if price_at(config, book, since, turn) <= floor_price(config, book):
        return None
    every = max(1, config.get("firms.sale_cut_turns"))
    return since + (max(0, turn - since) // every + 1) * every


def sale_terms(f: Facility, config: GameConfig | None = None) -> tuple[int, int] | None:
    """売りに出している施設の (帳簿の値打ち, 売りに出したターン)。売りに出していなければ None。
    管財人の前の差し押さえ（帳簿の値打ちを持たない）は、売り値から戻す（config が要る）。"""
    seized = f.economy.get(SEIZED)
    if isinstance(seized, dict):
        book = seized.get("book")
        if book is None and config is not None:
            share = config.get("firms.foreclosure_price")
            book = round(seized.get("price", 0) / share) if share else 0
        return int(book or 0), int(seized.get("since", 0))
    if "closing" in f.economy:
        return int(f.economy.get(SALE_BOOK, banks.book_capital(f))), int(f.economy["closing"])
    return None


def asking_price(config: GameConfig, f: Facility, turn: int) -> int | None:
    """売りに出している施設の今の売り値（売りに出していなければ None）。"""
    terms = sale_terms(f, config)
    if terms is None:
        return None
    return max(1, price_at(config, terms[0], terms[1], turn))


# --- 管財人の運転資金 -----------------------------------------------------------------


def loans_of(island: IslandState, entity: str) -> list[Any]:
    return sorted(
        (x for x in banks.loans_by_borrower(island, entity) if x.purpose == banks.RECEIVER),
        key=lambda x: x.id,
    )


def owed(island: IslandState, f: Facility) -> int:
    """施設の管財人の運転資金の残り（銀行と政府の分）。"""
    seized = f.economy.get(SEIZED)
    advance = int(seized.get(ADVANCE, 0)) if isinstance(seized, dict) else 0
    entity = facility_entity(f.id)
    return advance + sum(banks.outstanding(island, x) for x in loans_of(island, entity))


def _lenders(
    island: IslandState, config: GameConfig, seized: dict[str, Any], turn: int
) -> list[str]:
    """貸す銀行の順: 差し押さえた銀行、次に島のほかの銀行の預金の多い順（破綻した銀行は
    貸さない）。"""
    active = [b for b in banks.active_banks(island) if not banks.lending_stopped(island, b, turn)]
    others = sorted(
        (b for b in active if b != seized.get("bank")),
        key=lambda b: (-banks.deposits_of(island, b), b),
    )
    first = [seized["bank"]] if seized.get("bank") in active else []
    return first + others


def _room(island: IslandState, config: GameConfig, bank: str, turn: int) -> int:
    """bank が管財人の運転資金を貸せる額: 自己資本比率の規制の残りと、準備の最低限を超えた分の
    小さい方。大口融資の規制にはかけない（先に返る。BK-50）。"""
    return max(
        0,
        min(
            banks.capital_room(island, config, bank, turn),
            banks.excess_reserves(island, config, bank),
        ),
    )


def lend(island: IslandState, ctx: Any, f: Facility, short: int) -> int:
    """管財人の施設 f の支払いの足りない分 short を貸す（呼ぶ側が変動費の利益を見る）。貸せなかった
    額を返す。島に動いている銀行がなければ、政府が出せる分を出す。"""
    seized = f.economy.get(SEIZED)
    if short <= 0 or not in_receivership(f):
        return max(0, short)
    entity = facility_entity(f.id)
    config = ctx.config
    if not banks.active_banks(island):
        payer = Payer(ledger.GOV, STATE_FACILITIES)
        amount = min(short, funds.available(island, payer))
        if amount > 0:
            funds.pay(island, payer, entity, amount, "receiver_advance")
            seized[ADVANCE] = int(seized.get(ADVANCE, 0)) + amount
        return short - amount
    left = short
    rate_of = ctx.formula("loan_rate")
    for bank in _lenders(island, config, seized, ctx.turn):
        piece = min(left, _room(island, config, bank, ctx.turn))
        if piece <= 0:
            continue
        rate = rate_of(island, ctx, bank, entity, piece)
        loan = next((x for x in loans_of(island, entity) if x.lender == bank), None)
        if loan is None:
            # 分割で返さないので、返す時期は来ない（売れたとき・取り壊すときに一度に返す）
            banks.lend(island, bank, entity, piece, banks.RECEIVER, 1, ctx.turn, rate, 10**9)
        else:
            ledger.create(island, bank, ledger.loan_item(loan.id), entity, piece, "loan")
            ledger.pay(island, bank, entity, piece, "loan")
            loan.principal = banks.outstanding(island, loan)
        left -= piece
        if left <= 0:
            break
    return left


def repay(island: IslandState, f: Facility, budget: int) -> int:
    """管財人の運転資金を、施設のお金から budget まで先に返す（政府の分と銀行の分を残りの割合で）。
    返した額を返す。"""
    entity = facility_entity(f.id)
    budget = min(budget, ledger.money(island, entity))
    seized = f.economy.get(SEIZED)
    rows: list[tuple[str, Any, int]] = [
        ("loan", x, banks.outstanding(island, x)) for x in loans_of(island, entity)
    ]
    if isinstance(seized, dict) and seized.get(ADVANCE, 0) > 0:
        rows.append(("gov", None, int(seized[ADVANCE])))
    total = sum(v for _, _, v in rows)
    if budget <= 0 or total <= 0:
        return 0
    use = min(budget, total)
    paid = 0
    for i, (who, loan, value) in enumerate(rows):
        share = use - paid if i == len(rows) - 1 else use * value // total
        share = min(share, value)
        if share <= 0:
            continue
        if who == "loan":
            banks.repay(island, loan, share, "receiver_repayment")
        else:
            ledger.pay(island, entity, ledger.GOV, share, "receiver_repayment")
            seized[ADVANCE] = int(seized[ADVANCE]) - share
        paid += share
    banks.drop_settled(island)
    return paid


def write_off(island: IslandState, f: Facility) -> int:
    """返しきれなかった管財人の運転資金を貸し手の損として消す。消した額を返す。"""
    entity = facility_entity(f.id)
    lost = 0
    for loan in loans_of(island, entity):
        left = banks.outstanding(island, loan)
        banks.write_off(island, loan, left)
        lost += left
    banks.drop_settled(island)
    seized = f.economy.get(SEIZED)
    if isinstance(seized, dict):
        lost += int(seized.pop(ADVANCE, 0))
    return lost


def claims_since(island: IslandState, f: Facility, seized: dict[str, Any]) -> None:
    """差し押さえの後にたまった未払い賃金と未払いの税を、差し押さえの記録の請求に足す（後で同じ順で分け
    る）。"""
    entity = facility_entity(f.id)
    later = arrears.write_off(island, entity)
    claims = seized.get("claims")
    if claims is None:  # 回3 より前の差し押さえ: 請求を持たず、残りは差し押さえた銀行に払う
        return
    wages = claims.setdefault(arrears.WAGES, {})
    for holder, value in later.get(arrears.WAGES, {}).items():
        wages[holder] = wages.get(holder, 0) + value
    claims[arrears.TAXES] = claims.get(arrears.TAXES, 0) + later.get(arrears.TAXES, 0)


def viable(island: IslandState, ctx: Any, f: Facility) -> bool:
    """今の値段で変動費の利益が出ているか（出ていなければ管財人は運転資金を借りない）。"""
    from hakoniwa_core.economy import dismissal
    from hakoniwa_core.economy import freight as freight_rates
    from hakoniwa_core.economy.prices import variable_profit
    from hakoniwa_core.trade import orders as ship_orders

    rate = freight_rates.facility_rates(island, ctx.defs, ctx.config).get(f.id, 0)
    wage = f.economy.get("wage", 0)
    prices = ship_orders.prices_for(ctx.defs, ctx.config, f, island.economy.prices)  # FX-117
    profit = variable_profit(ctx.defs, ctx.config, f, prices, wage, rate)
    return dismissal.actual_profit(f, profit) > 0  # 抱えた人の賃金も入れて見る（LB-43）


def fund(island: IslandState, ctx: Any, f: Facility) -> int:
    """管財人の施設の次のターンの支払いに預金が足りなければ、変動費の利益が出ている間だけ管財人の運転
    資金を借りる。借りきれなかった額を返す（変動費の利益が出ていなければ借りずに足りない額）。
    歯止めが入（BK-56・FM-78）なら _fund_limited（動かさない差し押さえの施設も、余りで返し、枠を
    超えた分を消すために呼ぶ）。"""
    from hakoniwa_core.economy.start import next_payments

    if limits_on(ctx.config):
        return _fund_limited(island, ctx, f)
    if not in_receivership(f) or not f.built:
        return 0
    entity = facility_entity(f.id)
    short = next_payments(island, ctx.defs, ctx.config, f) - ledger.money(island, entity)
    if short <= 0:
        return 0
    if not viable(island, ctx, f):
        return short
    return lend(island, ctx, f, short)


# --- 歯止めと期限（BK-56・FM-78。W-338。2026-12-17） ------------------------------------


def limits_on(config: GameConfig) -> bool:
    """管財人の運転資金の歯止めと管財人の期限（BK-56・FM-78）が入か（既定は切）。"""
    return bool(config.get("firms.receiver_limits.enabled"))


def budget_on(config: GameConfig) -> bool:
    """管財人の資金計画と賃金を払えない管財の清算（BK-57・FM-79・FM-80）が入か（既定は切。歯止めが
    入のときだけ効く）。"""
    return limits_on(config) and bool(config.get("firms.receiver_limits.budget"))


def term_end(config: GameConfig, seized: dict[str, Any]) -> int | None:
    """管財人の期限（FM-78）のターン: 歯止めが初めて当たったターンから
    firms.receiver_limits.loan_turns 後。歯止めが切か、まだ一度も当たっていなければ None。"""
    start = seized.get(LIMITS_FROM)
    if start is None or not limits_on(config):
        return None
    return int(start) + config.get("firms.receiver_limits.loan_turns")


def budgeted(ctx: Any, f: Facility) -> bool:
    """資金計画（BK-57）と賃金を払えない管財の清算（FM-79）が当たる施設か: 入のときの、作り方に産出
    のある施設（管財人の運転資金の審査 viable を、全力の変動費の利益で見られる施設）。海運業・商社・
    港・土木業者・運送業・証券取引所のように作り方に産出のない施設は、変動費の利益が賃金の分だけ負に
    なって審査（BK-50）にいつも通らず、管財人は前から貸さない。この施設は前のまま（資金計画に未払いを
    足さず、清算までの月も数えない。審査の見直しは別の項目。ネオンの見直し #9128 の 3-c）。"""
    return budget_on(ctx.config) and bool(fac.recipe_of(ctx.defs, fac.steady(f))["outputs"])


def arrears_due(island: IslandState, f: Facility) -> int:
    """施設が残している未払い賃金と未払いの税（差し押さえの後の分。前の分は差し押さえのときに請求の
    記録へ移る）。次の雇用の段の初めに何より先に払う（回3）。"""
    entity = facility_entity(f.id)
    return arrears.total(island, entity) + arrears.total(island, entity, arrears.TAX_ARREARS)


def tax_ahead(island: IslandState, ctx: Any, f: Facility, gain: int = 0) -> int:
    """この月の決算の段で払う法人税の見込み（銀行の段は決算の前なので、まだ預金から出ていない）:
    この月の売上から仕入れ・賃金・電気代・運賃・利子などを引き、まだ使える繰り越した赤字
    （firms.loss_carry_turns）を引いた利益 × 法人税率。決算で決まる在庫の増減と減価償却は入れない
    （減価償却の分だけ多めに見る。在庫が減価償却より大きく増えた月だけは、払う税が見込みを上回る）。
    この月の決算が済んでいれば 0（倒産の段で差し押さえた月。税はもう払った）。

    gain は、在庫の増減のうち銀行の段で分かる分（計画経済の国営の商社の荷。FX-127）。管財人の施設は
    渡さない。"""
    if any(book.facility == f.id for book in island.books):
        return 0
    items = books.facility_items(island).get(f.id, {})
    profit = (
        books.operating_margin(items)
        + gain
        + items.get(books.INTEREST, 0)
        + items.get(books.FX_REALIZED, 0)
    )
    carry = ctx.config.get("firms.loss_carry_turns")
    losses = sum(loss for since, loss in f.economy.get("losses", []) if ctx.turn - since < carry)
    return part(max(0, profit - losses), island.policy.corporate_tax)


def plan(island: IslandState, ctx: Any, f: Facility) -> int:
    """管財人の施設が次の銀行の段までに払う見込み: 次の支払い（start.next_payments）と、この月の決算
    で払う法人税（tax_ahead）。資金計画の当たる施設（BK-57。budgeted）なら、先に払う未払いの賃金と
    税を足す。法人税を入れないと、余りを全部返した後に決算の段で税が預金を削り、賃金を先に払う次の
    月に電気と原料を買えず、もうかっている施設ほど動けなくなる。"""
    from hakoniwa_core.economy.start import next_payments

    need = next_payments(island, ctx.defs, ctx.config, f) + tax_ahead(island, ctx, f)
    if budgeted(ctx, f):
        need += arrears_due(island, f)
    return need


def capacity(island: IslandState, ctx: Any, f: Facility) -> int:
    """管財人の運転資金を今貸せる額の見込み（lend と同じ順の貸し手の、自己資本比率の規制と準備の
    最低限の残りの和。島に銀行がなければ政府の出せる額）。先に貸した銀行の分で、施設の預金のある
    銀行の準備は増えるだけなので、この額までは lend が全部貸せる。島の銀行がみな破綻して処理を待つ
    間（破綻から処理までのターン）は 0: BK-50 のとおり新しく貸さず、政府も立て替えない（立て替え
    ると、処理で切り捨てる破綻した銀行の預金に入る。ネオンの見直し #9128 の 3-a）。"""
    if not banks.active_banks(island):
        if banks.bank_list(island):
            return 0
        return max(0, funds.available(island, Payer(ledger.GOV, STATE_FACILITIES)))
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    config = ctx.config
    return sum(
        _room(island, config, bank, ctx.turn) for bank in _lenders(island, config, seized, ctx.turn)
    )


def cover(island: IslandState, config: GameConfig, f: Facility, turn: int) -> int:
    """管財人の運転資金を返す元になる額（BK-56 の枠）: 施設の預金と、在庫の島の値段と、今の売り
    値の和。売れたときは買い手が売り値と在庫の値打ちを払い、取り壊すときは国が在庫を島の値段で
    引き取るので、返せるのは多くてもこの和まで（取り壊すときは売り値の分が入らない）。"""
    entity = facility_entity(f.id)
    price = asking_price(config, f, turn) or 0
    return ledger.money(island, entity) + banks.inventory_value(island, f) + price


def spare(island: IslandState, ctx: Any, f: Facility) -> int:
    """差し押さえた施設の預金のうち、次の銀行の段までに払う見込み（plan。次のターンの支払いと、この月
    の決算で払う法人税。資金計画の当たる施設は、先に払う未払いの賃金と税も。BK-57 の③）を超えた分
    （余り）。動かさない施設は全部（未払いの賃金と税より運転資金を先に返す。ネオンの見直し #9128 の
    1-a）。"""
    money = ledger.money(island, facility_entity(f.id))
    need = plan(island, ctx, f) if in_receivership(f) else 0
    return max(0, money - need)


def legal_owed(island: IslandState, f: Facility) -> int:
    """管財人の運転資金の法律の上の元金（BK-56）: 帳簿の残高（政府の立替を入れる。owed）に、先に
    償却した元金（WRITTEN）を足した額。部分直接償却は銀行の帳簿の切り下げで、請求を捨てることでも
    後回しにすることでもない。"""
    seized = f.economy.get(SEIZED)
    written = sum((seized.get(WRITTEN) or {}).values()) if isinstance(seized, dict) else 0
    return owed(island, f) + written


def seized_before(seized: dict[str, Any]) -> bool:
    """歯止めが当たる前から差し押さえている施設か（切から入に替えた世界だけにある。歯止めの下で差し
    押さえた施設は、差し押さえた月に歯止めが当たる）。"""
    start = seized.get(LIMITS_FROM)
    return start is not None and start > seized.get("since", start)


def limited_owed(island: IslandState, f: Facility) -> int:
    """歯止めの枠（BK-56 の③）と期限（FM-78）で数える元金: 法律の上の元金のうち、歯止めが入になって
    から貸した分。切から入に替えた世界の、前から差し押さえている施設の、入に替えたときに残っていた
    元金（BEFORE）は、請求としては残るが数えない（前の決まりで枠なしに貸し、利子で膨らんだ分なので、
    数えると、その施設だけ新しく 1 円も借りられず、期限の月にまとめて清算に移る）。"""
    seized = f.economy.get(SEIZED)
    before = int(seized.get(BEFORE, 0)) if isinstance(seized, dict) else 0
    return max(0, legal_owed(island, f) - before)


def _shares(use: int, values: list[int]) -> list[int]:
    """use を values の額の割合で分ける（端数は最後。どれも自分の額まで）。"""
    total = sum(values)
    if use <= 0 or total <= 0:
        return [0] * len(values)
    out: list[int] = []
    done = 0
    for i, value in enumerate(values):
        share = use - done if i == len(values) - 1 else use * value // total
        share = max(0, min(share, value))
        out.append(share)
        done += share
    return out


def _principal_rows(island: IslandState, f: Facility) -> list[tuple[str, int, int, list[Loan]]]:
    """貸し手ごとの元金の請求 [(貸し手, 法律の上の元金, 帳簿の残高, 融資)]（BK-56）。銀行は帳簿の
    残高 ＋ 先に償却した額、政府は立替（ADVANCE。帳簿の残高と同じ）。銀行の順、政府は最後。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return []
    by_bank: dict[str, list[Loan]] = {}
    for loan in loans_of(island, facility_entity(f.id)):
        by_bank.setdefault(loan.lender, []).append(loan)
    written = seized.get(WRITTEN) or {}
    rows: list[tuple[str, int, int, list[Loan]]] = []
    for bank in sorted(set(by_bank) | set(written)):
        book = sum(banks.outstanding(island, x) for x in by_bank.get(bank, []))
        legal = book + int(written.get(bank, 0))
        if legal > 0:
            rows.append((bank, legal, book, by_bank.get(bank, [])))
    advance = int(seized.get(ADVANCE, 0))
    if advance > 0:
        rows.append((ledger.GOV, advance, advance, []))
    return rows


def _book_bank(island: IslandState, bank: str, item: str, amount: int, late: bool) -> None:
    """銀行の損益の項目 item に amount を足す。late（決算の後の段）なら次の月の決算に入れる
    （books.LATE。株の担保の売りの戻り stocks.book_recovery と同じ）。"""
    if not late:
        books.add(island, banks.bank_number(bank), item, amount)
        return
    f = banks.facility_of(island, bank)
    if f is not None:
        box = f.economy.setdefault(books.LATE, {})
        box[item] = box.get(item, 0) + amount


def _to_lender(
    island: IslandState, entity: str, bank: str, amount: int, item: str, sign: int, late: bool
) -> None:
    """先に償却した元金の戻りか未収の利子を bank に払い、銀行の損益に入れる。破綻した銀行の分は
    政府に払う（倒産の分け方の貸し手と同じ）。"""
    kind = "interest_loan" if item == books.INTEREST else "receiver_repayment"
    if banks.is_failed(island, bank):
        ledger.pay(island, entity, ledger.GOV, amount, kind)
        return
    ledger.pay(island, entity, bank, amount, kind)
    _book_bank(island, bank, item, sign * amount, late)


def charge_interest(island: IslandState, ctx: Any, rows: list[tuple[Loan, int]]) -> int:
    """1 つの施設の管財人の運転資金の今月の利子（BK-56 の①。歯止めが入のとき、銀行の段の利払いが
    施設ごとに呼ぶ。rows は [(融資, 利子)]）: 施設の余りから、貸し手ごとの利子の割合で払う。払えない
    分は残高に足さず銀行の利益にも数えず、差し押さえの記録に未収の利子として覚える（売れたときか
    取り壊すとき、または余りで、元金を返しきった後に返してもらう）。運転資金で自分の利子は払わない
    （貸して利子に回すと、残高に足すのと同じになる）。払った額を返す。"""
    rows = [(loan, interest) for loan, interest in rows if interest > 0]
    if not rows:
        return 0
    f = banks.borrower_facility(island, rows[0][0].borrower)
    if f is None:
        return 0
    due = sum(interest for _, interest in rows)
    use = min(due, spare(island, ctx, f))
    seized = f.economy.get(SEIZED)
    paid = 0
    for (loan, interest), share in zip(rows, _shares(use, [i for _, i in rows]), strict=True):
        if share > 0:
            ledger.pay(island, loan.borrower, loan.lender, share, "interest_loan")
            books.add(island, f.id, books.INTEREST, -share)
            books.add(island, banks.bank_number(loan.lender), books.INTEREST, share)
            paid += share
        left = interest - share
        if left > 0 and isinstance(seized, dict):
            memo = seized.setdefault(UNPAID, {})
            memo[loan.lender] = memo.get(loan.lender, 0) + left
    stats = island.stats
    stats["receivership.interest_paid"] = stats.get("receivership.interest_paid", 0) + paid
    stats["receivership.interest_unpaid"] = (
        stats.get("receivership.interest_unpaid", 0) + due - paid
    )
    return paid


def _carry_months(config: GameConfig, seized: dict[str, Any], turn: int) -> int:
    """返ってくる見込みを超えた残高を、何か月に割って消すか（BK-56 の④の経過措置）。歯止めの下で差し
    押さえた施設は 1（その月に全部）。切から入に替えた世界の、前から差し押さえている施設は、期限まで
    の残りの月（前からの利子で膨らんだ残高が、替えた月に一度に銀行の損にならないように）。期限の前に
    清算に移れば、取り壊すまでの月（残した分が、取り壊す月に一度に貸し倒れにならないように。ネオンの
    見直し #9892）。"""
    if not seized_before(seized):
        return 1
    end = seized[LIMITS_FROM] + config.get("firms.receiver_limits.loan_turns")
    return max(1, min(end, int(seized.get(WIND_UP, end))) - turn)


def write_down(island: IslandState, ctx: Any, f: Facility) -> int:
    """管財人の運転資金の法律の上の元金（政府の立替を入れる）が枠（cover）を超えていれば、銀行ごとに、
    枠のうち自分の法律の上の元金の割合の分（返ってくる見込み）を超えた帳簿の残高を、貸し手の損と
    して今月消す（部分直接償却。BK-56 の④）。政府の立替は消さない。消した額は差し押さえの記録に
    銀行ごとに覚え、法律の上の元金には残す（枠が変わらなければ次の月は何も消さない）。歯止めより
    前から差し押さえている施設は、期限までの月に割って消す（_carry_months）。消した額を返す。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    rows = _principal_rows(island, f)
    total = sum(legal for _, legal, _, _ in rows)
    value = cover(island, ctx.config, f, ctx.turn)
    if total <= value:
        return 0
    months = _carry_months(ctx.config, seized, ctx.turn)
    done = 0
    for who, legal, book, loans in rows:
        if who == ledger.GOV or book <= 0:
            continue
        cut = (book - value * legal // total) // months
        if cut <= 0:
            continue
        pieces = _shares(cut, [banks.outstanding(island, x) for x in loans])
        for loan, piece in zip(loans, pieces, strict=True):
            banks.write_off(island, loan, piece)
        cut = sum(pieces)
        if cut <= 0:
            continue
        memo = seized.setdefault(WRITTEN, {})
        memo[who] = memo.get(who, 0) + cut
        done += cut
    banks.drop_settled(island)
    stats = island.stats
    stats["receivership.written_down"] = stats.get("receivership.written_down", 0) + done
    return done


def settle(island: IslandState, f: Facility, budget: int, late: bool) -> int:
    """管財人の運転資金を、施設のお金から budget まで返す（BK-56 の②と⑤。毎月の余りと、売れたとき・
    取り壊すとき・国に移るとき）。先に償却した元金も未収の利子もなければ repay（前のまま）。あれば:
    1. 元金: 貸し手ごとの法律の上の元金（銀行は帳簿の残高 ＋ 先に償却した額、政府は立替）の割合で
       分ける。銀行の分は帳簿の残高を先に返し、残りを先に償却した元金の戻り（貸し倒れの戻り）にする。
    2. 未収の利子: 元金を返しきった残りから、銀行ごとの額の割合で（利子の収入）。
    返す先の銀行が破綻していれば、償却した元金の戻りと利子は政府に払う。late（決算の後の段）なら、
    戻りと利子は銀行の次の月の決算の損益に入れ、閉じる施設の費用には付けない。返した額を返す。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    if not seized.get(WRITTEN) and not seized.get(UNPAID):
        return repay(island, f, budget)
    entity = facility_entity(f.id)
    budget = min(budget, ledger.money(island, entity))
    if budget <= 0:
        return 0
    rows = _principal_rows(island, f)
    principal = sum(legal for _, legal, _, _ in rows)
    written = seized.get(WRITTEN) or {}
    paid = 0
    use = min(budget, principal)
    for (who, _, book, loans), share in zip(
        rows, _shares(use, [legal for _, legal, _, _ in rows]), strict=True
    ):
        if share <= 0:
            continue
        if who == ledger.GOV:
            ledger.pay(island, entity, ledger.GOV, share, "receiver_repayment")
            seized[ADVANCE] = int(seized[ADVANCE]) - share
            paid += share
            continue
        pieces = _shares(min(share, book), [banks.outstanding(island, x) for x in loans])
        for loan, piece in zip(loans, pieces, strict=True):
            banks.repay(island, loan, piece, "receiver_repayment")
        back = min(share - sum(pieces), int(written.get(who, 0)))
        if back > 0:
            _to_lender(island, entity, who, back, books.WRITE_OFF, -1, late)
            written[who] = int(written[who]) - back
        paid += sum(pieces) + back
    if written:
        seized[WRITTEN] = {b: v for b, v in written.items() if v > 0}
    unpaid = seized.get(UNPAID) or {}
    if budget > principal and unpaid:
        items = sorted(unpaid.items())
        use = min(budget - principal, sum(v for _, v in items))
        for (bank, value), share in zip(items, _shares(use, [v for _, v in items]), strict=True):
            if share <= 0:
                continue
            _to_lender(island, entity, bank, share, books.INTEREST, 1, late)
            if not late:
                books.add(island, f.id, books.INTEREST, -share)
            unpaid[bank] = value - share
            paid += share
        seized[UNPAID] = {b: v for b, v in unpaid.items() if v > 0}
    banks.drop_settled(island)
    return paid


def wound_up(config: GameConfig, seized: dict[str, Any], turn: int) -> bool:
    """動かさない差し押さえの施設が、取り壊す時（売れなければ。FM-78）に着いたか。まだ決まって
    いなければ今から firms.sale_turns 後に決める（閉鎖の途中で倒産した施設と、切から入に替えた
    世界の施設）。"""
    end = seized.get(WIND_UP)
    if end is None:
        end = seized[WIND_UP] = turn + config.get("firms.sale_turns")
    return turn >= int(end)


def convert(island: IslandState, ctx: Any, f: Facility) -> None:
    """管財人の施設を清算に移す（FM-78。会社更生・民事再生の廃止から破産へ、米国の Chapter 11
    から Chapter 7 へ）: 動かすのをやめ（次の雇用の段で全員を解雇する）、firms.sale_turns の間は
    売りに出したまま買い手を探し、売れなければ在庫を国に引き取らせて取り壊す（参入と撤退の段）。
    資金計画が入なら、その月のうちに清算の始めの始末をする（FM-80。_wind_down）。"""
    seized = f.economy[SEIZED]
    seized["run"] = False
    seized[WIND_UP] = ctx.turn + ctx.config.get("firms.sale_turns")
    f.economy["target"] = 0
    island.log.append(LogEntry("receivership_converted", fac.where(f)))
    stats = island.stats
    stats["firms.receiver_converted"] = stats.get("firms.receiver_converted", 0) + 1
    if budget_on(ctx.config):
        _wind_down(island, ctx, f, seized)


def _wind_down(island: IslandState, ctx: Any, f: Facility, seized: dict[str, Any]) -> None:
    """清算に移した月の始末（FM-80。資金計画が入のとき。期限 FM-78 で移したときも。ネオンの見直し
    #9128 の 1-b・2-b・3-c）:
    1. 預金の全部で管財人の運転資金を返す（動かさない施設の余りは預金の全部。BK-56 の①②の順）。
       残すと、次のターンの雇用の段の未払いの支払いと賃金の段の解雇手当が、運転資金より先に使う。
    2. 働き手を全員解雇し、手当は残った預金から払う（足りない分は未払い賃金）。差し押さえの後の
       未払いの賃金と税は請求の記録に移し、売れたとき・取り壊すときに運転資金の後に分ける。次の雇用
       の段の前に売れたり国有化されたりしても、買い手が前の働き手と手当を背負わない。
    3. 海運業（W-308 の再参入が入）は、止まると居抜きの売りの輪にも国の引き取りにも入らず、後継の
       会社も置けないので、売りに出す月を待たずに、その月の参入と撤退の段で取り壊す（船団は組のまま
       国の倉庫へ）。"""
    from hakoniwa_core.economy import dismissal
    from hakoniwa_core.trade import is_shipping
    from hakoniwa_core.trade import reentry as trade_reentry

    for key in (UNPAID_MONTHS, COVERED):
        seized.pop(key, None)
    swept = settle(island, f, spare(island, ctx, f), late=False)
    if swept > 0:
        stats = island.stats
        stats["receivership.swept"] = stats.get("receivership.swept", 0) + swept
    if _carry_months(ctx.config, seized, ctx.turn) == 1:  # 割って消す分は、今月の分を消した後
        write_down(island, ctx, f)
    # 雇用の段が止まった施設にするのと同じ始末を、手当を今払って先にする
    dismissal.on_removal(island, ctx.defs, ctx.config, f, ctx.turn)
    for key in (dismissal.HELD, dismissal.CARRY, dismissal.NEEDS, dismissal.FIXED_TERM):
        f.economy.pop(key, None)
    f.workers = 0
    f.ext.pop("short_wages", None)
    claims_since(island, f, seized)
    if trade_reentry.enabled(ctx.config) and is_shipping(ctx.config, f):
        seized[WIND_UP] = ctx.turn


def _fund_limited(island: IslandState, ctx: Any, f: Facility) -> int:
    """歯止めが入のときの管財人の運転資金（BK-56・FM-78）。毎ターン、差し押さえた施設ごとに:
    1. 余り（次の支払いとこの月の法人税の見込みを超えた預金。動かさない施設は全部）で、元金（先に
       償却した分を入れる）、未収の利子の順に返す（キャッシュスイープ。settle）。
    2. 法律の上の元金が枠（預金 ＋ 在庫 ＋ 今の売り値）を超えていれば、銀行ごとに返ってくる見込みを
       超えた帳簿の残高を消す（部分直接償却。write_down）。
    3. 動かしている施設で、差し押さえから firms.receiver_limits.loan_turns たっていれば新しく
       貸さず、元金（先に償却した分を入れる）か未収の利子が残るか、次の支払いに足りなければ清算に
       移す（期限）。差し押さえた月にもここを通るので、数え始め（LIMITS_FROM）は差し押さえの
       ターンになる。切から入に替えた世界の、前から差し押さえている施設は、入に替えたターンから
       数え、入に替えたときに残っていた元金（BEFORE）とその利子は数えない（前からの分が、替えた月か
       期限の月に一度に清算へ移って全員を解雇しないように）。
    4. 期限の前は、変動費の利益が出ている間だけ、枠から数える元金（limited_owed。前からの元金を
       除いた法律の上の元金）を引いた分まで足りない分を貸す（枠の分だけ借りられなければ、残りは前と
       同じく借りられないまま。清算には移さない）。
       資金計画の当たる施設（BK-57・FM-79。budgeted）は、次の支払いに先に払う未払いの賃金と税を
       足して見て（余りと期限の判定も）、全部を貸せるときだけ貸す（_fund_plan）。期限は先に見るので、
       期限に着いた月は貸さず、清算までの月も数えない（同じ月に二度は清算に移さない）。
    借りきれなかった額を返す。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    if in_receivership(f) and LIMITS_FROM not in seized:
        seized[LIMITS_FROM] = ctx.turn
        if seized_before(seized):
            seized[BEFORE] = legal_owed(island, f)
    if not f.built:
        return 0
    swept = settle(island, f, spare(island, ctx, f), late=False)
    if swept > 0:
        stats = island.stats
        stats["receivership.swept"] = stats.get("receivership.swept", 0) + swept
    if BEFORE in seized:  # 返した分は、歯止めが入になってから貸した分から先に減らす
        seized[BEFORE] = min(int(seized[BEFORE]), legal_owed(island, f))
    write_down(island, ctx, f)
    if not in_receivership(f):
        return 0
    entity = facility_entity(f.id)
    short = plan(island, ctx, f) - ledger.money(island, entity)
    term = ctx.config.get("firms.receiver_limits.loan_turns")
    if ctx.turn - int(seized[LIMITS_FROM]) >= term:
        # 前からの元金の利子は、前からの元金と同じく期限に数えない
        unpaid = bool(seized.get(UNPAID)) and not seized_before(seized)
        if short > 0 or limited_owed(island, f) > 0 or unpaid:
            convert(island, ctx, f)
        return max(0, short)
    if budgeted(ctx, f):
        return _fund_plan(island, ctx, f, short)
    if short <= 0:
        return 0
    if not viable(island, ctx, f):
        return short
    room = max(0, cover(island, ctx.config, f, ctx.turn) - limited_owed(island, f))
    piece = min(short, room)
    return short - piece + lend(island, ctx, f, piece)


def _fund_plan(island: IslandState, ctx: Any, f: Facility, short: int) -> int:
    """資金計画の当たる施設（BK-57・FM-79）の、期限の前の貸し方。来月の資金計画（先に払う未払いの
    賃金と税 ＋ この月の法人税の見込み ＋ 次の支払い）の足りない分 short を、変動費の利益が出て
    いて、枠から数える元金（limited_owed）を引いた残りに収まり、貸し手が全部を貸せるときだけ一度に
    貸す（一部だけ貸すと、翌月の初めに未払い賃金を払って消え、原料と電気を買えない）。貸さなかった
    月に差し押さえの後の未払いの賃金か税が残っていれば数え、firms.receiver_limits.unpaid_turns
    続けば清算に移す（FM-79。会社更生の廃止から破産へ）。資金計画の全額が預金か借入でそろった月と、
    払えずに残した分のない月で数え直す。そろった次の月にまた未払いがあれば receivership.relapsed に
    数える（解雇手当や見込みを超えた支払いが資金計画を削った分。ネオンの見直し #9128 の観察点）。
    借りきれなかった額を返す。"""
    seized = f.economy[SEIZED]
    stats = island.stats
    due = arrears_due(island, f)
    if due > 0 and seized.get(COVERED) == ctx.turn - 1:
        stats["receivership.relapsed"] = stats.get("receivership.relapsed", 0) + 1
    if short <= 0:
        _covered(seized, ctx.turn)
        return 0
    room = max(0, cover(island, ctx.config, f, ctx.turn) - limited_owed(island, f))
    left = short
    if viable(island, ctx, f) and short <= min(room, capacity(island, ctx, f)):
        left = lend(island, ctx, f, short)
        if left <= 0:
            _covered(seized, ctx.turn)
            return 0
    seized.pop(COVERED, None)
    stats["receivership.unfunded"] = stats.get("receivership.unfunded", 0) + 1
    if due <= 0:
        seized.pop(UNPAID_MONTHS, None)
        return left
    months = int(seized.get(UNPAID_MONTHS, 0)) + 1
    if months < ctx.config.get("firms.receiver_limits.unpaid_turns"):
        seized[UNPAID_MONTHS] = months
        return left
    seized.pop(UNPAID_MONTHS, None)
    convert(island, ctx, f)
    stats["firms.receiver_unpaid"] = stats.get("firms.receiver_unpaid", 0) + 1
    return left


def _covered(seized: dict[str, Any], turn: int) -> None:
    """資金計画の全額が預金か借入でそろった月: 清算までの月を数え直し、そろったターンを覚える。"""
    seized.pop(UNPAID_MONTHS, None)
    seized[COVERED] = turn
