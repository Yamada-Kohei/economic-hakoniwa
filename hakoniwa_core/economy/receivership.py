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
  だけ）: 利子は次の支払いを超えた預金（余り）から払い、払えない分は残高に足さず銀行の利益にも
  数えず未収の利子として覚える。余りで元金を先に返す。新しく貸すのは「預金 ＋ 在庫 ＋ 今の売り
  値」（返す元になる額。枠）から今の残高を引いた分まで。残高が枠を超えれば、超えた分を貸し手の損と
  して先に消し（部分直接償却）、消した額を覚える。差し押さえから firms.receiver_limits.loan_turns
  たっても返しきれないか、次の支払いに足りなければ、動かすのをやめて清算に移る（会社更生の廃止から
  破産へ）。動かさない施設は、取り壊す時（wind_up）までに売れなければ取り壊す。切なら前のまま。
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

    rate = freight_rates.facility_rates(island, ctx.defs, ctx.config).get(f.id, 0)
    wage = f.economy.get("wage", 0)
    profit = variable_profit(ctx.defs, ctx.config, f, island.economy.prices, wage, rate)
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


def cover(island: IslandState, config: GameConfig, f: Facility, turn: int) -> int:
    """管財人の運転資金を返す元になる額（BK-56 の枠）: 施設の預金と、在庫の島の値段と、今の売り
    値の和。売れたときは買い手が売り値と在庫の値打ちを払い、取り壊すときは国が在庫を島の値段で
    引き取るので、返せるのは多くてもこの和まで（取り壊すときは売り値の分が入らない）。"""
    entity = facility_entity(f.id)
    price = asking_price(config, f, turn) or 0
    return ledger.money(island, entity) + banks.inventory_value(island, f) + price


def spare(island: IslandState, ctx: Any, f: Facility) -> int:
    """差し押さえた施設の預金のうち、次のターンの支払いを超えた分（余り）。動かさない施設は全部。"""
    from hakoniwa_core.economy.start import next_payments

    money = ledger.money(island, facility_entity(f.id))
    need = next_payments(island, ctx.defs, ctx.config, f) if in_receivership(f) else 0
    return max(0, money - need)


def charge_interest(island: IslandState, ctx: Any, loan: Loan, interest: int) -> int:
    """管財人の運転資金の今月の利子（BK-56。歯止めが入のとき、銀行の段の利払いが呼ぶ）: 施設の
    余りから払い、払えない分は残高に足さず銀行の利益にも数えず、差し押さえの記録に未収の利子として
    覚える（売れたときか取り壊すときに、残っている元金の後に返してもらう）。運転資金で自分の利子は
    払わない（貸して利子に回すと、残高に足すのと同じになる）。払った額を返す。"""
    if interest <= 0:
        return 0
    f = banks.borrower_facility(island, loan.borrower)
    if f is None:
        return 0
    paid = min(interest, spare(island, ctx, f))
    if paid > 0:
        ledger.pay(island, loan.borrower, loan.lender, paid, "interest_loan")
        books.add(island, f.id, books.INTEREST, -paid)
        books.add(island, banks.bank_number(loan.lender), books.INTEREST, paid)
    left = interest - paid
    seized = f.economy.get(SEIZED)
    if left > 0 and isinstance(seized, dict):
        memo = seized.setdefault(UNPAID, {})
        memo[loan.lender] = memo.get(loan.lender, 0) + left
    stats = island.stats
    stats["receivership.interest_paid"] = stats.get("receivership.interest_paid", 0) + paid
    stats["receivership.interest_unpaid"] = stats.get("receivership.interest_unpaid", 0) + left
    return paid


def write_down(island: IslandState, ctx: Any, f: Facility) -> int:
    """管財人の運転資金の残高（政府の分を入れる）が枠（cover）を超えていれば、超えた分のうち銀行の分（残高の
    割合）を、貸し手の損として今月消す（部分直接償却。BK-56）。消した額は差し押さえの記録に覚え、売れた
    ときか取り壊すときに返ってきた分を貸し倒れの戻りに数える。消した額を返す。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    rows = [(x, banks.outstanding(island, x)) for x in loans_of(island, facility_entity(f.id))]
    lent = sum(v for _, v in rows)
    total = owed(island, f)
    excess = total - cover(island, ctx.config, f, ctx.turn)
    if excess <= 0 or lent <= 0:
        return 0
    cut = excess * lent // total
    memo = seized.setdefault(WRITTEN, {})
    done = 0
    for i, (loan, value) in enumerate(rows):
        share = cut - done if i == len(rows) - 1 else cut * value // lent
        share = min(share, value)
        if share <= 0:
            continue
        banks.write_off(island, loan, share)
        memo[loan.lender] = memo.get(loan.lender, 0) + share
        done += share
    banks.drop_settled(island)
    stats = island.stats
    stats["receivership.written_down"] = stats.get("receivership.written_down", 0) + done
    return done


def settle_memo(island: IslandState, f: Facility, budget: int) -> int:
    """売れたとき・取り壊すとき・国に移るとき（close_foreclosure）に、残っている元金を返した後の
    お金から budget まで、先に償却した元金（戻りは貸し倒れの戻り）、未収の利子（利子の収入）の順に、
    銀行ごとの額の割合で返す（BK-56）。返す先の銀行が破綻していれば政府に払う（倒産の分け方の
    貸し手と同じ）。返した額を返す。歯止めが切の世界では覚えた額がないので何もしない。"""
    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict):
        return 0
    entity = facility_entity(f.id)
    budget = min(budget, ledger.money(island, entity))
    paid = 0
    for key, item, sign in ((WRITTEN, books.WRITE_OFF, -1), (UNPAID, books.INTEREST, 1)):
        memo: dict[str, int] = seized.get(key) or {}
        total = sum(memo.values())
        use = min(budget - paid, total)
        if use <= 0:
            continue
        rows = sorted(memo.items())
        done = 0
        for i, (bank, value) in enumerate(rows):
            share = use - done if i == len(rows) - 1 else use * value // total
            share = min(share, value)
            if share <= 0:
                continue
            if banks.is_failed(island, bank):
                ledger.pay(island, entity, ledger.GOV, share, "receiver_repayment")
            else:
                kind = "interest_loan" if item == books.INTEREST else "receiver_repayment"
                ledger.pay(island, entity, bank, share, kind)
                books.add(island, banks.bank_number(bank), item, sign * share)
                if item == books.INTEREST:
                    books.add(island, f.id, books.INTEREST, -share)
            memo[bank] = value - share
            done += share
        seized[key] = {b: v for b, v in memo.items() if v > 0}
        paid += done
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
    売りに出したまま買い手を探し、売れなければ在庫を国に引き取らせて取り壊す（参入と撤退の段）。"""
    seized = f.economy[SEIZED]
    seized["run"] = False
    seized[WIND_UP] = ctx.turn + ctx.config.get("firms.sale_turns")
    f.economy["target"] = 0
    island.log.append(LogEntry("receivership_converted", fac.where(f)))
    stats = island.stats
    stats["firms.receiver_converted"] = stats.get("firms.receiver_converted", 0) + 1


def _fund_limited(island: IslandState, ctx: Any, f: Facility) -> int:
    """歯止めが入のときの管財人の運転資金（BK-56・FM-78）。毎ターン、差し押さえた施設ごとに:
    1. 余り（次の支払いを超えた預金。動かさない施設は全部）で元金を先に返す（キャッシュスイープ）。
    2. 残高が枠（預金 ＋ 在庫 ＋ 今の売り値）を超えていれば、超えた分を先に消す（部分直接償却）。
    3. 動かしている施設で、差し押さえから firms.receiver_limits.loan_turns たっていれば新しく
       貸さず、残高が残るか次の支払いに足りなければ清算に移す（期限）。
    4. 期限の前は、変動費の利益が出ている間だけ、枠から残高を引いた分まで足りない分を貸す（枠の
       分だけ借りられなければ、残りは前と同じく借りられないまま。清算には移さない）。
    借りきれなかった額を返す。"""
    from hakoniwa_core.economy.start import next_payments

    seized = f.economy.get(SEIZED)
    if not isinstance(seized, dict) or not f.built:
        return 0
    swept = repay(island, f, spare(island, ctx, f))
    if swept > 0:
        stats = island.stats
        stats["receivership.swept"] = stats.get("receivership.swept", 0) + swept
    write_down(island, ctx, f)
    if not in_receivership(f):
        return 0
    entity = facility_entity(f.id)
    short = next_payments(island, ctx.defs, ctx.config, f) - ledger.money(island, entity)
    term = ctx.config.get("firms.receiver_limits.loan_turns")
    if ctx.turn - int(seized.get("since", ctx.turn)) >= term:
        if short > 0 or owed(island, f) > 0:
            convert(island, ctx, f)
        return max(0, short)
    if short <= 0:
        return 0
    if not viable(island, ctx, f):
        return short
    room = max(0, cover(island, ctx.config, f, ctx.turn) - owed(island, f))
    piece = min(short, room)
    return short - piece + lend(island, ctx, f, piece)
