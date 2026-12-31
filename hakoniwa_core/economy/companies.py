"""企業（バランス調整の回7。設計書 5 施設と企業「企業の仕組み」）。

企業は施設の束で、主体 ``firm:<番号>`` として預金と株主を持ちます。工場ごとの採算ではなく、企業が
お金をまとめて持ち、投資と閉鎖を決めます（工場どうしの内部補助、産業をまたぐ財閥も許す）。

- 株: 株主が企業の株（equity/firm:n）を持ち、企業が施設の株（equity/fac:m）を持ちます（持株会社の
  形）。施設の配当は企業に入り、企業が株主に配当します。民営の企業の株主は株主の名簿
  （economy/shares.py。株主 → 株数）で持ち、配当や残った財産は株数の割合で分けます（SM-01）。
  名簿のない企業は、今までどおり資本家階級 ``hh:owners`` が 1 人で持つとみます。
- 施設のお金: 施設は今までどおり自分の預金（``fac:<番号>``）と借入を持ち、借入は施設ごとに付けた
  まま（担保の単位。現実では借りるのは会社で、ここは現実と違う形）です。施設は次の支払いの分を手元に
  残し、超えた分を企業に上げ、足りない施設には企業の預金から回します（資金の一本化。段
  ``firms_funds``）。運転資金や設備の直しも、銀行から借りる前に企業の預金から回します（draw）。
- 法人税は企業でまとめて払います（施設の利益を足し、赤字は企業で繰り越す。1つの会社の中の工場どうし
  の損益の通算）。
- 国営企業: 国の施設は島×業種の分類（facilities.yaml の category）ごとに1つの国営企業にまとめます。
  国営企業は名簿で、お金は今までどおり施設ごと（持ち主は政府。政府が直接支える）です。ここも現実
  （国営企業も1つの会社としてお金を持つ）と違う形です。

企業に入る施設（eligible）は、地図の上の物を作る施設と、百貨店・サービス事業所・土木業者・証券取引所
です。銀行・運送業・商社・海運業・商業とサービス業・住宅・役所・学校・軍の施設・港・記念碑は企業に
入れません。商店（マスを持たない店）は自動では入れず、企業が出資した店だけが入ります（invested）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.i18n import get_language, gettext
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, Facility, IslandState

FIRM = "firm"  # 施設の economy: 属する企業の番号
PREFIX = "firm:"

# 企業の記録（economy.firms[番号]）の欄
NAME = "name"
OWNER = "owner"  # private（民営）か state（国営）
FOUNDED = "founded"  # 作ったターン
SECTOR = "sector"  # 国営企業の業種の分類（民営は空）
LOSSES = "losses"  # 繰り越した赤字 [[ターン, 額], ...]
AUTO = "auto_name"  # 生まれたときに決めた自動の名前（民営。hakoniwa_core/naming.py）
BRAND = "brand"  # 企業の頭の名前（創業者の姓か生まれた地名）。工場の名前の頭になる
INVESTED = "invested"  # 最後に施設を建てた・買ったターン
RED = "red_turns"  # 連結の現金収支がマイナスの続いたターン数
SUPPORTED = "supported"  # このターンに施設へ回した額
# 施設の economy: ほかの施設の手元から回してもらったターンの続いた数（回7 後半）
POOLED = "pooled_turns"
POOLED_AT = "pooled_at"  # 施設の economy: 最後にほかの施設の手元から回してもらったターン
# 担保割れの不足（FM-65）: 差し押さえた施設が売れた・取り壊した後も返しきれなかった借入を、企業への
# 担保のない債権として残す {銀行: 額}。企業は配当と新しい出資より先に預金から返す
DEFICIENCY = "deficiency"
DEFAULTED = "defaulted"  # 施設の倒産を出した最後のターン（融資の実績を数え直す。FM-65）


def entity(number: int) -> str:
    return f"{PREFIX}{number}"


def is_firm(name: str) -> bool:
    return name.startswith(PREFIX)


def number_of(name: str) -> int:
    return int(name[len(PREFIX) :])


def firm_of(f: Facility) -> int | None:
    """施設の属する企業の番号（なければ None）。"""
    number = f.economy.get(FIRM)
    return int(number) if number is not None else None


def record(island: IslandState, number: int) -> dict[str, Any] | None:
    return island.economy.firms.get(str(number))


def private_firm_of(island: IslandState, f: Facility) -> int | None:
    """民営の施設の属する民営の企業の番号（お金を企業で持つ企業だけ）。"""
    if f.owner != OWNER_PRIVATE:
        return None
    number = firm_of(f)
    if number is None:
        return None
    rec = record(island, number)
    if rec is None or rec[OWNER] != OWNER_PRIVATE:
        return None
    return number


def members(island: IslandState, number: int) -> list[Facility]:
    """企業の施設（番号の順）。"""
    return [f for f in island.facilities if firm_of(f) == number]


def eligible_kind(defs: Defs, config: GameConfig, kind: str) -> bool:
    """企業に入る種類の施設か（分類で決まる分。地図の上にあるかは eligible が見る）。"""
    fdef = defs.facilities[kind]
    category = fdef.get("category")
    if category in (
        "finance",
        "housing",
        "transport",
        "trade",
        "admin",
        "education",
        "health",
        "security",
        "monument",
    ):
        return False
    if fdef.get("public_service"):
        return False
    if fdef.get("tileless") and not fdef.get("shop"):
        return False  # マスを持たない施設（運送業・海運業など）は、店のほかは企業に入らない
    return kind != config.get("services.facility")


def eligible(defs: Defs, config: GameConfig, f: Facility) -> bool:
    """企業に入る施設か（地図の上の物を作る施設と店）。"""
    if not eligible_kind(defs, config, f.kind):
        return False
    return fac.on_map(f) or bool(defs.facilities[f.kind].get("shop"))


def sector_of(defs: Defs, kind: str) -> str:
    return defs.facilities[kind].get("category", "")


def new_firm(island: IslandState, owner: str, turn: int, sector: str = "") -> int:
    """企業を作る（お金はまだ持たない）。番号を返す。"""
    economy = island.economy
    economy.firm_seq += 1
    number = economy.firm_seq
    economy.firms[str(number)] = {
        NAME: "",
        OWNER: owner,
        FOUNDED: turn,
        SECTOR: sector,
        INVESTED: turn,
    }
    return number


def shareholders(island: IslandState, number: int) -> dict[str, int]:
    """企業の株主と株数（株主の名簿。economy/shares.py、SM-01）。名簿のない企業（国営企業と、
    移し替えの前の民営の企業）は、決まった株主（国営は政府、民営は資本家階級）が 1 株を持つ形。"""
    from hakoniwa_core.economy import shares

    return shares.holders(island, number)


def join(island: IslandState, f: Facility, number: int, par: int) -> None:
    """施設を企業に入れる。民営の企業なら、今の持ち主が持つ施設の株を企業に移し、持ち主は同じ額の
    企業の株を持つ（株の交換）。持ち主には、その額の分の新しい株を名簿に付ける（額面 par は
    stocks.par。出す株数の決め方は economy/shares.py の issue_terms。SM-01）。施設の株を持つのが
    ほかの企業なら、その企業が入る先の企業の株主になる（入る先の企業そのものが持つ分はそのまま）。"""
    from hakoniwa_core.economy import facility_entity, shares

    rec = record(island, number)
    if rec is None or rec[OWNER] != OWNER_PRIVATE:
        f.economy[FIRM] = number
        return
    target = entity(number)
    fac_entity = facility_entity(f.id)
    suffix = f"/{ledger.EQUITY}/{fac_entity}"
    moving = []
    for name, value in sorted(island.accounts.items()):
        if not name.endswith(suffix) or ledger.is_issued(name) or value <= 0:
            continue
        holder = ledger.parse(name)[0]
        if holder == target:  # 入る先の企業が出資した施設の株は、その企業が持ったまま
            continue
        if is_firm(holder) and record(island, number_of(holder)) is None:
            continue  # もうない企業の名前で残った株は動かさない（今までどおり）
        shares.check_holder(number, holder)  # 帳簿を動かす前に確かめる
        moving.append((holder, value))
    # 新しい株の数は、施設が企業に入る前の企業の値打ちで決める（入る施設の分を数えない）
    terms = shares.prepare_issue(island, number, par, [h for h, _ in moving]) if moving else None
    f.economy[FIRM] = number
    for holder, value in moving:
        ledger.transfer(island, ledger.EQUITY, fac_entity, holder, target, value, "equity_transfer")
        ledger.create(island, holder, ledger.EQUITY, target, value, "equity_transfer")
        shares.allot(island, number, holder, value, terms)


def leave(island: IslandState, f: Facility) -> None:
    """施設を企業から外す（株はそのまま。国有化・民営化・取り壊しのとき、呼ぶ側が株を動かす）。"""
    f.economy.pop(FIRM, None)


def state_firm(island: IslandState, defs: Defs, kind: str, turn: int) -> int:
    """業種の分類の国営企業（なければ作る）。"""
    sector = sector_of(defs, kind)
    for key, rec in sorted(island.economy.firms.items(), key=lambda kv: int(kv[0])):
        if rec[OWNER] == OWNER_STATE and rec.get(SECTOR) == sector:
            return int(key)
    return new_firm(island, OWNER_STATE, turn, sector)


def spare(island: IslandState, number: int) -> int:
    """企業が施設に回せるお金（企業の預金。未払いの税の分は残す）。

    取り置き（economy/funds の commit）は引かない。賃金や注文の取り置きは施設の勘定に付き、
    企業の勘定を払い手にする取り置きはないため。企業が自分で取り置くようにするときは、ここで
    funds.available を使うこと。"""
    from hakoniwa_core.economy import arrears

    name = entity(number)
    owed = arrears.total(island, name, arrears.TAX_ARREARS)
    return max(0, ledger.money(island, name) - owed)


def draw(island: IslandState, f: Facility, amount: int, ctx: Any = None) -> int:
    """民営の企業の預金から施設 f へ amount まで回す（内部補助）。回した額を返す。

    ctx（段の文脈）を渡すと（返済と未払いの賃金・税の分だけ。運転資金と設備の直しには渡さない）、
    企業の預金で足りない分を、同じ企業のほかの施設の手元のうち次の支払いの
    firms.pool_floor_turns ターン分と返済の見込みを超えた分から、多く持つ施設の順に回す
    （資金の一本化。現実の会社のキャッシュ・マネジメント。回7 後半）。施設の手元は次の支払いの
    firms.operating_turns ターン分を残して企業に上げるので、企業の預金が 0 でも、儲かる工場が
    手元を持ったまま兄弟の施設が返済に遅れ、企業ごと倒れていた。"""
    from hakoniwa_core.economy import facility_entity

    number = private_firm_of(island, f)
    if number is None or amount <= 0:
        return 0
    target = facility_entity(f.id)
    moved = min(amount, spare(island, number))
    if moved > 0:
        ledger.pay(island, entity(number), target, moved, "firm_support")
    if ctx is not None and moved < amount:
        moved += _pool(island, ctx, number, f, amount - moved)
    if moved > 0:
        rec = record(island, number)
        assert rec is not None
        rec[SUPPORTED] = rec.get(SUPPORTED, 0) + moved
    return moved


def _pool(island: IslandState, ctx: Any, number: int, f: Facility, amount: int) -> int:
    """同じ企業のほかの施設の手元の余り（次の支払いの firms.pool_floor_turns ターン分と、この
    ターンの返済の見込みを超えた分）から、施設 f へ amount まで回す。賃金・税・返済が遅れている
    施設と閉鎖の途中の施設からは回さない。回した額を返す。"""
    from hakoniwa_core.economy import Payer, arrears, banks, facility_entity, funds
    from hakoniwa_core.economy.start import next_payments

    floor_turns = ctx.config.get("firms.pool_floor_turns")
    target = facility_entity(f.id)
    rows = []
    for m in members(island, number):
        if m.id == f.id or not m.built or "foreclosed" in m.economy or "closing" in m.economy:
            continue
        name = facility_entity(m.id)
        if arrears.total(island, name) or arrears.total(island, name, arrears.TAX_ARREARS):
            continue
        if any(x.arrears > 0 for x in banks.loans_by_borrower(island, name)):
            continue
        keep = next_payments(island, ctx.defs, ctx.config, m) * floor_turns
        keep += banks.debt_service(island, name, ctx.turn)
        extra = funds.available(island, Payer(name)) - keep  # 取り置いた分は回さない
        if extra > 0:
            rows.append((-extra, m.id, name, extra))
    moved = 0
    for _, _, name, extra in sorted(rows):
        if moved >= amount:
            break
        give = min(extra, amount - moved)
        ledger.pay(island, name, target, give, "firm_support")
        moved += give
    if moved > 0 and f.economy.get(POOLED_AT) != ctx.turn:
        f.economy[POOLED] = f.economy.get(POOLED, 0) + 1
        f.economy[POOLED_AT] = ctx.turn
        island.stats["firms.pooled"] = island.stats.get("firms.pooled", 0) + moved
    return moved


def owe(island: IslandState, number: int, loans: dict[str, int]) -> None:
    """企業 number に担保割れの不足 loans（{銀行: 額}）を足す（FM-65）。企業がなければ何もしない
    （貸し倒れは施設の倒産のターンに済んでいる）。"""
    rec = record(island, number)
    if rec is None:
        return
    owed = rec.setdefault(DEFICIENCY, {})
    for bank, value in sorted(loans.items()):
        if value > 0:
            owed[bank] = owed.get(bank, 0) + value


def pay_deficiency(island: IslandState, number: int, limit: int) -> int:
    """企業 number の預金から担保割れの不足を limit まで、銀行ごとの残りの割合で返す（FM-65）。
    返った分は貸し手の貸し倒れの戻り（破綻した銀行の分は政府へ）。返した額を返す。"""
    from hakoniwa_core.economy import arrears, banks, books

    rec = record(island, number)
    owed: dict[str, int] = (rec or {}).get(DEFICIENCY, {})
    amount = min(limit, ledger.money(island, entity(number)), sum(owed.values()))
    if amount <= 0:
        return 0
    name = entity(number)

    def to_lender(bank: str, value: int) -> None:
        if banks.is_failed(island, bank):
            ledger.pay(island, name, ledger.GOV, value, "foreclosure_recovery")
            return
        ledger.pay(island, name, bank, value, "foreclosure_recovery")
        books.add(island, banks.bank_number(bank), books.WRITE_OFF, -value)

    claims = {arrears.LOANS: dict(owed)}
    left = arrears.pay_claims(island, name, amount, claims, to_lender)
    assert rec is not None
    if claims[arrears.LOANS]:
        rec[DEFICIENCY] = claims[arrears.LOANS]
    else:
        rec.pop(DEFICIENCY, None)
    return amount - left


def group_borrowers(island: IslandState, borrower: str) -> set[str]:
    """大口融資の規制で1つの借り手と見る主体（民営の企業の施設なら、その企業の施設すべて）。"""
    from hakoniwa_core.economy import facility_entity

    if not borrower.startswith("fac:"):
        return {borrower}
    f = island.facility(int(borrower[4:]))
    if f is None:
        return {borrower}
    number = private_firm_of(island, f)
    if number is None:
        return {borrower}
    return {facility_entity(m.id) for m in members(island, number)} | {borrower}


def display_name(island: IslandState, defs: Any, number: int) -> str:
    """企業の名前（決めていなければ、国名と業種・番号から、今の言語で作る）。"""
    rec = record(island, number)
    if rec is None:
        return ""
    if rec.get(NAME):
        return rec[NAME]
    if rec.get(AUTO):
        return rec[AUTO]
    if rec[OWNER] == OWNER_STATE:  # 業種の名前は messages の state_firm_<業種>（なければ番号）
        key = f"state_firm_{rec.get(SECTOR, '')}"
        name = defs.name("messages", key, (get_language() or "ja").split("-")[0])
        if name == key:
            return gettext("{island}国営企業{number}").format(island=island.name, number=number)
        return name.format(island=island.name)
    return gettext("{island}企業{number}").format(island=island.name, number=number)


def relation(defs: Defs, kinds: set[str], kind: str) -> int:
    """kinds の施設と kind のつながり: 1 は kind の作る物を原料に使う（売り先。系列の下請けに
    出資する組み立ての会社）、2 は kind の原料を作る（垂直統合）、3 はつながりなし。"""
    new_in: set[str] = set()
    new_out: set[str] = set()
    for recipe in defs.facilities[kind]["recipes"].values():
        new_in |= set(recipe["inputs"])
        new_out |= set(recipe["outputs"])
    rank = 3
    for other in kinds:
        for recipe in defs.facilities[other]["recipes"].values():
            if set(recipe["inputs"]) & new_out:
                return 1
            if set(recipe["outputs"]) & new_in:
                rank = 2
    return rank


_relation = relation  # 前の名前（試験から使う）


def established(island: IslandState, config: GameConfig, number: int, turn: int) -> bool:
    """企業に融資の実績があるか（創業融資の見方。2026-11-03）: 建国のときからある企業（島を建国した
    ターンの次のターンまでにできた企業。建国の前から続く会社とみる）と、できて
    firms.track_record_turns ターン以上たった企業。現実の銀行は決算書が2〜3期そろうまで、新しい
    会社に担保と自己資金を多く求める。"""
    rec = record(island, number)
    if rec is None:
        return False
    track = config.get("firms.track_record_turns")
    # 施設の倒産を出した企業は、そのターンから track_record_turns の間は実績がないとみる（FM-65。
    # 銀行は延滞を出した会社に担保と自己資金を多く求める）
    if DEFAULTED in rec and turn - rec[DEFAULTED] < track:
        return False
    founded = rec.get(FOUNDED, 0)
    start = island.ext.get("founded_turn")
    first = int(start) + 1 if start else 1  # サーバーの世界は途中のターンで建国する
    return founded <= first or turn - founded >= track


def net_worths(island: IslandState, floor: bool = True) -> dict[int, int]:
    """民営の企業ごとの純資産（非上場の株の値打ち。2026-11-03、SM-03）。

    株の市場がないので、非上場の会社の株と同じく純資産で値をつける: 企業ごとに、企業の預金（未払い
    の税を引く）と施設の純資産（設備の帳簿の値打ち + 預金 + 在庫 − 借入 − 未払いの賃金と税。債務
    超過の施設はマイナスのまま足す）の和で、企業ごとに 0 で止める。施設と融資は一度だけなめる。
    floor を偽にすると 0 で止めない（上場企業の債務超過を見る。設計書 16 SM-08）。"""
    raw = _own_worths(island)
    # ほかの企業の株を持つ企業は、その株の値打ちも純資産に入る（共同出資で出した企業。SM-17）
    for number, value in stake_values(island, raw).items():
        raw[number] += value
    if not floor:
        return raw
    return {number: max(0, value) for number, value in raw.items()}


def _own_worths(island: IslandState) -> dict[int, int]:
    """民営の企業ごとの、ほかの企業の株を入れない純資産（0 で止めない。net_worths の土台）。"""
    from hakoniwa_core.economy import arrears, banks, facility_entity

    debt: dict[str, int] = {}
    for loan in island.loans:
        debt[loan.borrower] = debt.get(loan.borrower, 0) + banks.outstanding(island, loan)
    worth: dict[int, int] = {}
    for f in island.facilities:
        number = firm_of(f)
        if number is None:
            continue
        name = facility_entity(f.id)
        unpaid = arrears.total(island, name) + arrears.total(island, name, arrears.TAX_ARREARS)
        value = banks.assets_of(island, f, name) - debt.get(name, 0) - unpaid
        worth[number] = worth.get(number, 0) + value
    raw: dict[int, int] = {}
    for key, rec in island.economy.firms.items():
        if rec[OWNER] == OWNER_PRIVATE:
            number = int(key)
            raw[number] = spare(island, number) + worth.get(number, 0)
    return raw


def stake_values(island: IslandState, own: dict[int, int] | None = None) -> dict[int, int]:
    """民営の企業が持つ、ほかの民営の企業の株の値打ち（持つ企業の番号 → 額。持たない企業は入れ
    ない）。上場株は市場の値段、非上場株は純資産（その企業が持つ株の値打ちも入れ、0 で止める）を
    株数の割合で数える（設計書 16 SM-03・17）。own は企業ごとの「持ち株を入れない純資産」（省くと
    net_worths と同じ数え方で作る）。

    輪になった持ち合い（非上場株をたどると自分に戻る組）は、輪の中の企業どうしの持ち株を 0 と
    数える（輪の外の企業の株と、輪の外から輪の中の企業を持つ分はふつうに数える）。同じ財産を
    二重に数えず、企業の番号の順で結果が変わらない（連結の決算で、持ち合いの分を消すのと同じ）。"""
    from hakoniwa_core.economy import shares, stocks

    firms = island.economy.firms
    held: dict[int, list[tuple[int, int]]] = {}
    for key, rec in firms.items():
        if rec[OWNER] != OWNER_PRIVATE:
            continue
        for holder, count in shares.register(rec).items():
            if is_firm(holder) and count > 0:
                held.setdefault(number_of(holder), []).append((int(key), count))
    if not held:
        return {}
    if own is None:
        own = _own_worths(island)

    def priced(target: int) -> bool:
        rec = firms[str(target)]
        return shares.is_listed(rec) and bool(rec.get(stocks.PRICE))

    # 非上場株の持ち方の向き（持つ企業 → 持たれる企業）で、互いにたどり着ける組（輪）を分ける
    links = {
        number: sorted({target for target, _ in rows if not priced(target)})
        for number, rows in held.items()
    }
    ring = _rings(links)
    done: dict[int, int] = {}

    def stake(number: int) -> int:
        if number in done:
            return done[number]
        total = 0
        for target, count in sorted(held.get(number, [])):
            rec = firms[str(target)]
            issued = shares.issued(rec)
            if issued <= 0:
                continue
            if priced(target):
                total += rec[stocks.PRICE] * count
            elif ring.get(number) is None or ring.get(number) != ring.get(target):
                total += max(0, own.get(target, 0) + stake(target)) * count // issued
        done[number] = total
        return total

    return {number: stake(number) for number in sorted(held) if number in own}


def _rings(links: dict[int, list[int]]) -> dict[int, int]:
    """向きのあるつながり links（番号 → 行き先の番号）で、輪に入っている番号に輪の印（輪の中の
    いちばん小さい番号）を付けて返す。輪に入っていない番号は入れない。自分を持つ形（自分への
    つながり）も輪と数える。"""
    reach: dict[int, set[int]] = {}

    def reachable(start: int) -> set[int]:
        if start not in reach:
            seen: set[int] = set()
            stack = list(links.get(start, []))
            while stack:
                node = stack.pop()
                if node not in seen:
                    seen.add(node)
                    stack.extend(links.get(node, []))
            reach[start] = seen
        return reach[start]

    ring: dict[int, int] = {}
    for number in sorted(links):
        if number not in reachable(number):
            continue
        group = [n for n in reachable(number) if number in reachable(n)]
        ring[number] = min([number, *group])
    return ring


def owners_collateral(island: IslandState, market: bool = False) -> int:
    """資本家階級が持つ民営の企業の株の値打ちの合計（株を担保にした借入の担保。2026-11-03）。

    企業ごとの純資産（net_worths）を、株主の名簿の持ち株の割合で数える（economy/shares.py の
    holding_worth。SM-01）。どの企業も資本家階級が 1 人で持つ島では、企業の純資産の合計と同じ。
    market が真なら、上場株は市場の値段で数える（担保の値打ちを見るとき。設計書 16 SM-20）。"""
    from hakoniwa_core.economy import OWNERS, household, shares

    return shares.holding_worth(island, household(OWNERS), market)


def choose_investor(
    island: IslandState,
    defs: Defs,
    kind: str,
    equity_of: int | Callable[[int | None], int],
    pledge: Callable[[], int] | None = None,
    exclude: int | None = None,
    prefer: int | None = None,
    config: GameConfig | None = None,
) -> tuple[str, int | None] | None:
    """新しい施設（kind）の出資を出す者。equity_of(企業の番号) はその企業が出すときの出資の額、
    equity_of(None) は資本家階級が新しい企業を起こすときの出資の額（創業融資で多め。2026-11-03）。
    数を渡すと、誰が出すときも同じ額。
    pledge() は資本家階級が株を担保に借りられる額（呼ぶのは預金で足りないときだけ）。
    exclude の企業は出さない（居抜きの売りで、倒産・閉鎖した施設の元の企業。わざと倒産させて安く
    買い戻せないように。FM-60）。
    config を渡すと、資本家階級は暮らしの分（次のターンの消費の見込みと人数分の食べ物の額。
    households.living_keep）を残した預金だけを出資に使える（2026-11-15）。渡さない呼び方（試験）は
    使えるお金を全部数える。

    1. 同じ種類の施設を持つ民営の企業（チェーンの出店・同じ業種の増設。作り方を知っている会社）と、
       新しい企業を起こす資本家階級のうち、出資に使える預金の多い方（同じなら企業）。お金を多く
       持つ方が投資の機会をつかむ: 儲けをためた大手は工場を増やし、大手の手元が薄くて資本家の
       預金が多ければ、同業の新しい会社が生まれる（現実の会社の拡大と起業）。
    2. どちらも出せなければ、資本家階級が持っている会社の株を担保に借りて足せるなら、資本家階級が
       新しい企業を起こす（現実の起業家が自分の会社の株を担保に次の事業の資金を借りる）。
    3. それもできなければ、企業の預金で出せる企業のうち、売り先の施設を持つ企業（系列）→
       原料の施設を持つ企業（垂直統合）→ ほかの企業（産業をまたぐ財閥）の順。

    企業の中では預金の多い順・番号の順。(払う主体, 企業の番号か None) を返し、誰も出せなければ
    None。

    prefer の企業（組で建てた原料の工場の企業。FM-72）は、預金で出せれば 1 より先に出す。出せな
    ければいつもの順で選び、資本家階級が出すなら、呼ぶ側が建てた施設をその企業に入れる（増資）。

    前は預金で出せる企業があれば、業種がつながらなくても（3 の財閥）その企業が出し、資本家階級が
    新しい企業を起こすのはどの企業も出せないときだけだったので、建国の後に新しい企業がほとんど
    生まれなかった（公開の世界のターン 34 で 0 社。2026-11-02 の調べ）。"""
    from hakoniwa_core.economy import OWNERS, Payer, funds, household

    if isinstance(equity_of, int):
        fixed = equity_of
        equity_of = lambda _number: fixed  # noqa: E731
    if prefer is not None and prefer != exclude:
        rec = record(island, prefer)
        if rec is not None and rec[OWNER] == OWNER_PRIVATE:
            if spare(island, prefer) >= max(1, equity_of(prefer)):
                return entity(prefer), prefer
    best: tuple[tuple[int, int, int], int] | None = None
    for key, rec in island.economy.firms.items():
        if rec[OWNER] != OWNER_PRIVATE:
            continue
        number = int(key)
        if number == exclude:
            continue
        cash = spare(island, number)
        if cash < max(1, equity_of(number)):
            continue
        kinds = {f.kind for f in members(island, number)}
        if not kinds:
            continue
        rank = 0 if kind in kinds else relation(defs, kinds, kind)
        score = (rank, -cash, number)
        if best is None or score < best[0]:
            best = (score, number)
    has_owners = OWNERS in island.economy.households
    if not has_owners:
        owners = 0
    elif config is not None:
        from hakoniwa_core.economy.households import owners_spare

        owners = owners_spare(island, defs, config)
    else:
        owners = funds.available(island, Payer(household(OWNERS)))
    equity = equity_of(None)
    if best is not None and best[0][0] == 0 and (owners < equity or -best[0][1] >= owners):
        return entity(best[1]), best[1]
    if has_owners and owners >= equity:
        return household(OWNERS), None
    if has_owners and pledge is not None and owners + pledge() >= equity:
        return household(OWNERS), None
    if best is not None:
        return entity(best[1]), best[1]
    # 4. 誰も出せなければ、一般の層の預金から出す人が資本家階級へ移って新しい企業を起こす
    #    （働く人の貯蓄からの起業。資本家階級が住民の割合より少ない島だけ。FM-58）
    if has_owners:
        from hakoniwa_core.economy.households import founders_room

        if owners + founders_room(island, defs, config) >= equity:
            return household(OWNERS), None
    return None


def invested(island: IslandState, number: int | None, f: Facility, turn: int) -> None:
    """企業 number が施設 f に出資したあとに、施設を企業に入れ、投資したターンを残す。"""
    if number is None:
        return
    f.economy[FIRM] = number
    rec = record(island, number)
    if rec is not None:
        rec[INVESTED] = turn
