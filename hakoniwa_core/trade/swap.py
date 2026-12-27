"""中央銀行どうしの融通（スワップ。フェーズ3-3 の続き）。

為替の受け身の注文（fx.dealer_orders）を出すのは、その島の中央銀行だけです。中央銀行は、受け身の
売りに要る外貨 Z が手元に足りないとき、Z を借ります。

- 貸し手は、まず同じ貿易圏で Z を決済通貨にしている加盟国と、通貨融通の条約（外交の条項 swap。
  フェーズ4-1 の②）を結んだ国の中央銀行のうち、手元に置く分（自分の
  島の主体が Z で払い・受け取った額の平均の fx.swap_keep_turns ターン分）より多く Z を持ち、Z を
  借りていない国で、余りに比例して貸します。足りなければ、Z を発行した国の中央銀行が Z を新しく
  作って貸します（最後の手）。黒字の国に入った決済通貨が、赤字の国の輸入に回ります。
- 借りられるのは、借りている額の合計（自国通貨に直す）が年の GDP の fx.swap_quota までです。発行
  した国の中央銀行が新しく作って貸すのは、未返済の残りで、その通貨を決済通貨にする圏の加盟国（発行
  した国を含め、二重に数えない）の年の GDP の合計（今のレートで発行した国の通貨に直す。レートのない
  島は数えない）の fx.swap_issuer_share までです（FX-81。発行した国 1 島の大きさでなく、その通貨を
  使う国の大きさで決める）。使い切ると受け身の売りが止まり、その国の通貨は安くなります。
- 利子は、Z を発行した国の政策金利に fx.swap_spread を足した年率で毎ターン（ledger.interest）、
  借り手の中央銀行が持つ Z で貸し手に払います（仕訳の種類 swap_interest。所得収支）。払えない分は
  借りた額に足しますが、足すのは借り手の枠の残り（同じ時点の Z の値）までで、残りは免除します
  （FX-82。仮）。免除した利子は貸し手の利子の収入にしません（未収の利子は帳簿に載せていないので、
  資産を消す損でもない）。出回った Z は消さず、免除した額は貸し手の島に借り手ごとに記録します
  （``island.ext["trade"]["swap_waived"]``: 通貨 → 借り手の島 → 額の累計）。
- 借り手の中央銀行が手元に置く分（同じ平均の 1 ターン分）より多く Z を持ったら、発行した国から先に
  返し、残りを貸し手の国に貸した額に比例して返します。
- Z を発行した国が留守（休止中か持ち主のいない国。契約の返事 FX-100 と同じ caretaker.runs で
  見る）なら、fx.swap_repay_other のとき、Z で払いきれない利子と元本を、借り手の中央銀行が
  余らせているほかの外貨で払います（FX-104。帳消しにはしない）。換えるのはその時の貸し手の
  レートで、貸し手が損をしない額（切り上げ）。発行した国にほかの外貨で返した元本は、出回った Z が
  戻らないので、発行した国が留守のあいだは、作って貸せる枠（FX-81）を戻しません（持ち主が戻れば
  戻す）。

持ち方: 借りた側は ``island.ext["trade"]["swap_owed"]``（通貨 → 貸し手の島 → 額）、貸した側は
``island.ext["trade"]["swap_lent"]``（通貨 → 借り手の島 → 額）。発行した国が作って貸した分は、
貸し手の島が通貨と同じ番号になります。世界の確かめ（reconcile）は両方が合うかを見ます。貸している
外貨は外国の資産（abroad.foreign_assets）に入れ、受け身の買いの上限（abroad.reserve_room）は借りて
いる額を引いた正味で数えます。
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.diplomacy import treaties as diplomacy_treaties
from hakoniwa_core.economy import debt
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import KEY as KEY_TRADE
from hakoniwa_core.trade import balance, blocs, caretaker, island_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, MAX_NUMBER, part, to_basis

OWED = "swap_owed"  # island.ext["trade"]: 通貨 → 貸し手の島 → 借りている額
LENT = "swap_lent"  # island.ext["trade"]: 通貨 → 借り手の島 → 貸している額
# island.ext["trade"]: 通貨 → [[ターン, 額], ...]。計画経済の借り手が直近 1 年に元本に足した額
# （借りた額と、払えずに足した利子）。返済は古い元本から消えるとみなし、借りの残高からこの和を
# 引いた分を「1 年を超えた元本」とする（FX-86）
ADDED = "swap_added"
WAIVED = "swap_waived"  # island.ext["trade"]: 通貨 → 借り手の島 → 免除した利子の累計（FX-82）
# FX-92（借りの再編）: island.ext["trade"]: 通貨 → 直近 1 年の輸出の稼ぎ（ターンごと、その通貨で）
EARNED = "swap_earned"
# FX-92: island.ext["trade"]: 通貨 → 相手の島 → 帳消しにした額の累計（貸し手の側と借り手の側）
RELIEVED_LENT = "swap_relieved_lent"
RELIEVED_OWED = "swap_relieved_owed"
RELIEF_LEFT = "swap_relief_left"  # FX-92: island.ext["trade"]: 借りられる枠を絞る残りの年数
# FX-92: island.ext["trade"]: 基準日（前の年の区切り）の借り {"owed": 通貨 → 貸し手 → 額,
# "home": 通貨 → その日のレートで自国通貨に直した額}
RELIEF_BASE = "swap_relief_base"
CLAIMS_CUT = (
    "swap_relief_claims_cut"  # FX-92: 通貨 → 帳消しで減らした国営の商社の預かりの請求の累計
)
RELIEF_LAPSED = "swap_relief_lapsed"  # FX-92: 通貨 → 貸し手 → 返し終えていて消せなかった額の累計
KIND = "fx_swap"  # 貸し借りと返済の仕訳の種類（金融収支）
INTEREST = "swap_interest"  # 利子の仕訳の種類（所得収支）
# FX-104: island.ext["trade"]: 通貨 → 相手の島 → ほかの外貨で払った・受け取った額（その通貨の
# 額。利子と元本）の累計（借り手の側と貸し手の側）
REPAID_OTHER_OWED = "swap_repaid_other_owed"
REPAID_OTHER_LENT = "swap_repaid_other_lent"
# FX-104: island.ext["trade"]: 発行した国が自国の通貨で作って貸した元本のうち、ほかの外貨で返された
# 額の累計（利子は数えない）。出回った通貨は戻っていないので、留守のあいだは作って貸せる枠 FX-81 に
# 数える。持ち主が戻れば（留守の印が消えれば）消す
ISSUED_OUT = "swap_issued_out"
# island.scratch: このターンに、発行した国が自国の通貨を新しく作って貸した額（OV-31）
ISSUED_NOW = "swap_issued_now"


def owed(island: IslandState) -> dict[str, dict[str, int]]:
    return island_state(island).setdefault(OWED, {})


def lent(island: IslandState) -> dict[str, dict[str, int]]:
    return island_state(island).setdefault(LENT, {})


def waived(island: IslandState) -> dict[str, dict[str, int]]:
    """貸し手の島が免除した利子の累計（通貨 → 借り手の島 → 額。FX-82）。"""
    return island_state(island).setdefault(WAIVED, {})


def waived_value(island: IslandState) -> int:
    """免除した利子の累計（自国通貨に直す。発行国が自国の通貨で貸した分はそのまま）。"""
    return sum(
        fxrates.to_own(island, int(key), sum(rows.values())) for key, rows in waived(island).items()
    )


def debt_in(island: IslandState, currency: int) -> int:
    """通貨 currency で借りている額の合計。"""
    return sum(owed(island).get(str(currency), {}).values())


def debt_value(island: IslandState) -> int:
    """借りている額の合計（自国通貨に直す）。"""
    return sum(
        fxrates.to_own(island, int(key), sum(lenders.values()))
        for key, lenders in owed(island).items()
    )


def claims_value(island: IslandState, foreign_only: bool = True) -> int:
    """貸している額の合計（自国通貨に直す）。foreign_only なら外貨で貸している分だけ（発行した国が
    自国の通貨で貸した分は外国の資産でなく、外貨準備に入れない）。"""
    total = 0
    for key, borrowers in lent(island).items():
        if foreign_only and int(key) == island.id:
            continue
        total += fxrates.to_own(island, int(key), sum(borrowers.values()))
    return total


def issued(issuer: IslandState) -> int:
    """発行した国の中央銀行が、自国の通貨を新しく作って貸している額の合計。"""
    return sum(lent(issuer).get(str(issuer.id), {}).values())


def issued_out(issuer: IslandState) -> int:
    """FX-104: 発行した国が作って貸した元本のうち、ほかの外貨で返された額の累計（出回った通貨は
    戻っていないので、留守のあいだは作って貸せる枠に数える。留守でなければ 0）。"""
    if not caretaker.runs(issuer):
        return 0
    return int(issuer.ext.get(KEY_TRADE, {}).get(ISSUED_OUT, 0))


def repays_other(world: WorldState, config: GameConfig, currency: int) -> bool:
    """FX-104: 通貨 currency の借りを、ほかの外貨でも返すか（切り替えが入で、発行した国が留守。
    画面も同じ見方で出す）。"""
    issuer = world.islands.get(currency)
    return (
        bool(config.get("fx.swap_repay_other"))
        and issuer is not None
        and issuer.has_economy
        and caretaker.runs(issuer)
    )


def repaid_other_value(island: IslandState, as_lender: bool) -> int:
    """FX-104: ほかの外貨で払った（as_lender なら受け取った）融通の利子と元本の累計（自国通貨に
    直す。発行した国が自国の通貨で貸した分はそのまま）。"""
    table = island_state(island).get(REPAID_OTHER_LENT if as_lender else REPAID_OTHER_OWED, {})
    return sum(fxrates.to_own(island, int(key), sum(rows.values())) for key, rows in table.items())


def _planned(island: IslandState) -> bool:
    from hakoniwa_core.trade import traders  # traders は swap を読まないが、読む順を気にしないよう

    return traders.is_planned(island)


def overdue(world: WorldState, island: IslandState, currency: int) -> int:
    """FX-86: 計画経済の借り手が通貨 currency で借りている元本のうち、1 年（TURNS_PER_YEAR）を超えた
    分（返済は古い元本から消えるとみなす。借りの残高 − 直近 1 年に足した元本）。"""
    rows = island_state(island).get(ADDED, {}).get(str(currency), [])
    recent = sum(a for t, a in rows if t > world.turn - TURNS_PER_YEAR)
    return max(0, debt_in(island, currency) - recent)


def _note_added(world: WorldState, borrower: int, currency: int, amount: int) -> None:
    island = world.islands[borrower]
    if not _planned(island):
        return
    rows = island_state(island).setdefault(ADDED, {}).setdefault(str(currency), [])
    rows.append([world.turn, amount])
    rows[:] = [r for r in rows if r[0] > world.turn - TURNS_PER_YEAR]


def _book(world: WorldState, lender: int, borrower: int, currency: int, amount: int) -> None:
    """貸し借りの記録を両方の島で amount だけ増やす（マイナスで減らす。0 になったら消す）。"""
    if amount > 0:
        _note_added(world, borrower, currency, amount)
    for island_id, table, other in (
        (borrower, OWED, lender),
        (lender, LENT, borrower),
    ):
        mine = island_state(world.islands[island_id]).setdefault(table, {})
        row = mine.setdefault(str(currency), {})
        row[str(other)] = row.get(str(other), 0) + amount
        if row[str(other)] <= 0:
            del row[str(other)]
        if not row:
            del mine[str(currency)]
            if table == OWED:  # 返し終えたら、足した元本の記録も消す
                added = island_state(world.islands[island_id]).get(ADDED, {})
                added.pop(str(currency), None)
                if not added:
                    island_state(world.islands[island_id]).pop(ADDED, None)


def _record(
    world: WorldState, lender: int, borrower: int, currency: int, amount: int, sign: int
) -> None:
    """国際収支: 貸した国の資産と、借りた国の負債に、貸し借りの増減を足す（その島の通貨の値）。"""
    for island_id, item in ((lender, "assets.swaps"), (borrower, "liabilities.swaps")):
        island = world.islands[island_id]
        balance.add(island, item, sign * balance.value_of(world, island, currency, amount))


def quota_room(island: IslandState, config: GameConfig) -> int | None:
    """まだ借りられる額（自国通貨）。GDP の記録がなければ None（上限なし。建国の最初のターン）。
    借りの再編（FX-92）を受けた島は、決めた年数のあいだ枠を決めた割合に絞る。"""
    gdp = debt.annual_gdp(island.economy)
    if gdp <= 0:
        return None
    quota = part(gdp, to_basis(config.get("fx.swap_quota")))
    if island_state(island).get(RELIEF_LEFT, 0) > 0:
        quota = part(quota, to_basis(config.get("fx.swap_relief").get("guard_share", 1)))
    return max(0, quota - debt_value(island))


def keep_earned(island: IslandState, exports: int) -> None:
    """FX-92: このターンの輸出の稼ぎ exports（自国通貨、どの通貨の圏への輸出も合わせた額）を直近
    1 年分残す（借りの再編の線に使う）。切り替えが切でも残す（入にした年からすぐ使えるように）。"""
    rows = island_state(island).setdefault(EARNED, [])
    rows.append(max(0, exports))
    del rows[:-TURNS_PER_YEAR]


def relieve(world: WorldState, config: GameConfig, out: Collection[int] = frozenset()) -> None:
    """FX-92 融通の借りの再編（拡大 HIPC を参考にしたゲーム内の線）: 1 年に 1 度（12 ターンごと）、
    借り手ごとに、基準日（前の年の区切り）の借りの合計（その日のレートで自国通貨に直す）を、その後の
    1 年の輸出の稼ぎ（すべての圏への輸出の合計）の fx.swap_relief.ratio 倍と比べ、超えた分を帳消しに
    する。

    - 額は基準日の借りで決める。基準日の後に借りた分は数えず、基準日の後に返した分で減りもしない
      （区切りの前に借り増して帳消しを増やす使い方と、返したために帳消しが減って損をする形を防ぐ）。
    - 通貨ごとに分けて比べず、島全体の超えた分を一度だけ出して、基準日の借りの割合で通貨と貸し手に
      分ける（稼ぎのない通貨で借りて帳消しを引き出す使い方を防ぐ）。
    - 貸し手ごとの分が今の借りより多い（基準日の後に返した）ときは、今の借りまで消し、残りは消せ
      なかった額として残す。
    - 貸し手の債権と借り手の債務を同じ額減らす（貸し手の中央銀行の損。発行国が作って貸した分は、
      出回った通貨が戻らないまま発行国の損）。国際収支の貸し借りの残高も同じ額減らす。
    - 歯止め: 帳消しを受けた島は、fx.swap_relief.guard_years 年のあいだ次の帳消しを受けず（毎年
      「枠まで借りる→帳消し→また借りる」の回り方を防ぐ）、借りられる枠を guard_share に絞る（IMF の
      条件付きの代わり。1 なら絞らない）。
    - 1 年分の稼ぎの記録と基準日の記録がそろわない島は見ない。基準日は、切り替えが切でも毎年
      残す。"""
    if world.turn % TURNS_PER_YEAR:
        return
    rule = config.get("fx.swap_relief") or {}
    for borrower in sorted(set(world.islands) - set(out)):
        island = world.islands[borrower]
        state = island_state(island)
        if rule.get("enabled"):
            _relieve_one(world, island, rule, out)
        debts = owed(island)
        if debts:
            state[RELIEF_BASE] = {
                "owed": {key: dict(row) for key, row in debts.items()},
                "home": {
                    key: fxrates.to_own(island, int(key), sum(row.values()))
                    for key, row in debts.items()
                },
            }
        else:
            state.pop(RELIEF_BASE, None)


def _relieve_one(
    world: WorldState, island: IslandState, rule: dict, out: Collection[int] = frozenset()
) -> None:
    state = island_state(island)
    if state.get(RELIEF_LEFT, 0) > 0:
        state[RELIEF_LEFT] -= 1
        if state[RELIEF_LEFT] > 0:
            return  # 歯止めの年のうちは、次の帳消しをしない
        state.pop(RELIEF_LEFT)
    rows = state.get(EARNED, [])
    base = state.get(RELIEF_BASE)
    if len(rows) < TURNS_PER_YEAR or not base:
        return
    base_home = sum(base["home"].values())
    over_home = base_home - part(sum(rows), to_basis(rule.get("ratio", 1.5)))
    if over_home <= 0 or base_home <= 0:
        return
    relieved = False
    for key, lenders in sorted(base["owed"].items(), key=_by_id):
        total = sum(lenders.values())
        over = min(total, total * over_home // base_home)
        if over <= 0:
            continue
        now = owed(island).get(key, {})
        pool = sorted(lenders.items(), key=_by_id)
        left = over
        for n, (lender, amount) in enumerate(pool):
            share = left if n == len(pool) - 1 else min(left, over * amount // total)
            share = min(share, amount)
            left -= share
            if int(lender) in out:
                continue  # 計算し直しで外した国（GT-54）の分は消さず、消せなかった額にも数えない
            cut = min(share, now.get(lender, 0))
            if share > cut:
                row = state.setdefault(RELIEF_LAPSED, {}).setdefault(key, {})
                row[lender] = row.get(lender, 0) + share - cut
            if cut <= 0:
                continue
            if int(lender) in world.islands:
                _write_down_claims(world.islands[int(lender)], int(key), cut)
                # 国際収支: 貸し借りの残高を減らし、同じ額を移転に入れる（貸し手は払い、借り手は
                # 受け取る。現実の債務の帳消しは資本移転。経常収支 = 金融収支を保つ）
                _record(world, int(lender), island.id, int(key), cut, -1)
                for who, sign in ((world.islands[int(lender)], -1), (island, 1)):
                    value = balance.value_of(world, who, int(key), cut)
                    balance.add(who, "transfers", sign * value)
            _book(world, int(lender), island.id, int(key), -cut)
            for island_id, other, name in (
                (int(lender), island.id, RELIEVED_LENT),
                (island.id, int(lender), RELIEVED_OWED),
            ):
                if island_id in world.islands:
                    table = island_state(world.islands[island_id]).setdefault(name, {})
                    row = table.setdefault(key, {})
                    row[str(other)] = row.get(str(other), 0) + cut
            relieved = True
    if relieved:
        state[RELIEF_LEFT] = int(rule.get("guard_years", 0))
        if state[RELIEF_LEFT] <= 0:
            state.pop(RELIEF_LEFT)


def _write_down_claims(lender: IslandState, currency: int, cut: int) -> None:
    """FX-92: 帳消しで貸し手の中央銀行が失った分のうち、計画経済の国営の商社の預かり（FX-83）が
    占める割合だけ、商社の請求も減らす（帳消しの前の、その通貨の持ち高と貸しの合計に対する割合。
    貸しの記録を減らす前に呼ぶ）。"""
    from hakoniwa_core.economy import export_plan  # export_plan は swap を読むので、ここで読む

    if currency == lender.id:
        return  # 自国の通貨を貸した分（中央銀行は作れる。商社の預かりは外貨だけ）
    assets = fxmoney.holding(lender, ledger.CB, currency) + sum(
        lent(lender).get(str(currency), {}).values()
    )
    lost = export_plan.write_down_deposits(lender, currency, cut, assets)
    if lost > 0:
        row = island_state(lender).setdefault(CLAIMS_CUT, {})
        row[str(currency)] = row.get(str(currency), 0) + lost


def relieved_value(island: IslandState, as_lender: bool) -> int:
    """FX-92: 帳消しにした額の累計（自国通貨に直す）。as_lender なら貸し手として失った分、でなければ
    借り手として消えた借り。"""
    table = island_state(island).get(RELIEVED_LENT if as_lender else RELIEVED_OWED, {})
    return sum(fxrates.to_own(island, int(key), sum(rows.values())) for key, rows in table.items())


def users_gdp(world: WorldState, currency: int) -> int:
    """通貨 currency を決済通貨にする圏の加盟国（発行した国を含め、2 つの圏に入っていても 1 度だけ）
    の年の GDP の合計（発行した国の通貨に直す。FX-81）。加盟国の GDP は、その島の今の決済通貨の
    レートで直し、レートのない島（まだその通貨を取引していない加盟国）は数えない。"""
    members = {currency}
    for b in blocs.blocs(world):
        if b["currency"] == currency:
            members |= set(b["members"])
    total = 0
    for i in sorted(members):
        island = world.islands.get(i)
        if island is None or not island.has_economy:
            continue
        gdp = debt.annual_gdp(island.economy)
        if gdp <= 0:
            continue
        if i == currency:
            total += gdp
        elif fxrates.has_rate(island, currency):
            total += fxrates.to_foreign(island, currency, gdp)
    return total


def issuer_room(world: WorldState, issuer: IslandState, config: GameConfig) -> int | None:
    """発行した国の中央銀行が、まだ新しく作って貸せる額（自国通貨）。上限は、その通貨を使う国の
    年の GDP の合計（users_gdp）の fx.swap_issuer_share から、作って貸している未返済の残りを引いた
    額（返せば戻る。ほかの外貨で返された元本は、出回った通貨が戻らないので、発行した国が留守の
    あいだは戻らない。FX-104）。GDP の記録がどこにもなければ None。このターンに作れるのは、
    別に issue_left まで。"""
    gdp = users_gdp(world, issuer.id)
    if gdp <= 0:
        return None
    made = issued(issuer) + issued_out(issuer)
    return max(0, part(gdp, to_basis(config.get("fx.swap_issuer_share"))) - made)


def issue_left(issuer: IslandState) -> int:
    """発行した国の中央銀行が、このターンにまだ作って貸せる額（自国通貨）。1 ターンに作る額は、
    借りる国と段（為替の段と、計画経済の優先の輸入 FX-86）を全部合わせて MAX_NUMBER まで
    （OV-31）。"""
    return max(0, MAX_NUMBER - issuer.scratch.get(ISSUED_NOW, 0))


def _keep(island: IslandState, currency: int, turns: int) -> int:
    """手元に置く分: その島の主体が通貨 currency で払い・受け取った額の平均の turns ターン分（市場
    の厚みの下限は入れない。小さい島で下限が大きく、貸せる国がなくなったため）。"""
    return fxrates.turnover(island, currency) * turns


class LendingLimits:
    """為替の板寄せを始める時点の外貨準備と発行枠。使った分だけ減らす。"""

    def __init__(
        self, world: WorldState, config: GameConfig, out: Collection[int] = frozenset()
    ) -> None:
        self.out = out  # 計算し直しで貿易から外した国（GT-54）。貸さない
        self.reserves = {
            (island.id, int(key)): amount
            for island in world.islands.values()
            if island.has_economy and island.id not in out
            for key, (amount, _) in fxmoney.holdings(island).get(ledger.CB, {}).items()
        }
        self.issuers = {
            island.id: 0 if island.id in out else issuer_room(world, island, config)
            for island in world.islands.values()
            if island.has_economy
        }

    def use_reserves(self, island: int, currency: int, amount: int) -> None:
        key = (island, currency)
        if amount > 0 and key in self.reserves:
            self.reserves[key] = max(0, self.reserves[key] - amount)


def _left_out(limits: LendingLimits | None, out: Collection[int]) -> set[int]:
    """計算し直しで貿易から外した国（GT-54）。貸しも借りもしない。"""
    return set(out) if limits is None else {*out, *limits.out}


def lenders(
    world: WorldState,
    config: GameConfig,
    borrower: int,
    currency: int,
    *,
    limits: LendingLimits | None = None,
    out: Collection[int] = frozenset(),
) -> list[tuple[int, int]]:
    """通貨 currency を貸せる加盟国の中央銀行と、貸せる額（手元に置く分の余り）。同じ圏で currency
    を決済通貨にしている国と、通貨融通の条約を結んだ国だけ（発行した国と借り手、currency を借りて
    いる国を除く。番号の順）。"""
    members: set[int] = set()
    for b in blocs.member_of(world, borrower):
        if b["currency"] == currency:
            members |= set(b["members"])
    # 通貨融通の条約（フェーズ4-1 の②）を結んだ相手の中央銀行も、手元の余りを貸せる
    members |= diplomacy_treaties.partners_with(world, borrower, "swap")
    turns = config.get("fx.swap_keep_turns")
    found: list[tuple[int, int]] = []
    for i in sorted(members - {borrower, currency} - _left_out(limits, out)):
        island = world.islands.get(i)
        if island is None or not island.has_economy or debt_in(island, currency) > 0:
            continue
        have = fxmoney.holding(island, ledger.CB, currency)
        if limits is not None:
            have = min(have, limits.reserves.get((i, currency), 0))
        spare = have - _keep(island, currency, turns)
        if spare > 0:
            found.append((i, spare))
    return found


def available(
    world: WorldState,
    config: GameConfig,
    borrower: int,
    currency: int,
    *,
    limits: LendingLimits | None = None,
    out: Collection[int] = frozenset(),
) -> int:
    """借り手の中央銀行が、このターンにまだ借りられる通貨 currency の量。"""
    island = world.islands[borrower]
    issuer = world.islands.get(currency)
    left_out = _left_out(limits, out)
    if issuer is None or currency == borrower or borrower in left_out:
        return 0
    room = quota_room(island, config)
    quota = None if room is None else fxrates.to_foreign(island, currency, room)
    pool = lenders(world, config, borrower, currency, limits=limits, out=out)
    supply = sum(spare for _, spare in pool)
    made: int | None = 0
    if issuer.has_economy and currency not in left_out:
        made = issuer_room(world, issuer, config) if limits is None else limits.issuers[currency]
        left = issue_left(issuer)
        supply += left if made is None else min(made, left)
    if quota is None:
        return 0 if made is None else supply
    return min(quota, supply)


def draw(
    world: WorldState,
    config: GameConfig,
    borrower: int,
    currency: int,
    amount: int,
    *,
    limits: LendingLimits | None = None,
    out: Collection[int] = frozenset(),
) -> int:
    """借り手の中央銀行が通貨 currency を amount まで借りる（加盟国の余りに比例して、足りない分は
    発行した国から）。借りた量を返す。"""
    amount = min(amount, available(world, config, borrower, currency, limits=limits, out=out))
    if amount <= 0:
        return 0
    got = 0
    pool = lenders(world, config, borrower, currency, limits=limits, out=out)
    spare = sum(s for _, s in pool)
    from_pool = min(amount, spare)
    left = from_pool
    remaining = spare
    for lender, s in pool:
        remaining -= s
        # 切り捨てた端数が後の貸し手の余りに収まらなければ、ここで引き受ける。
        take = min(left, max(from_pool * s // spare, left - remaining))
        if take <= 0:
            continue
        _lend(world, lender, borrower, currency, take)
        if limits is not None:
            limits.use_reserves(lender, currency, take)
        left -= take
        got += take
    rest = amount - got
    issuer = world.islands[currency]
    if rest > 0 and issuer.has_economy:
        _lend(world, currency, borrower, currency, rest)
        issuer.scratch[ISSUED_NOW] = issuer.scratch.get(ISSUED_NOW, 0) + rest
        if limits is not None and (room := limits.issuers[currency]) is not None:
            limits.issuers[currency] = room - rest
        got += rest
    return got


def _lend(world: WorldState, lender: int, borrower: int, currency: int, amount: int) -> None:
    target = world.islands[borrower]
    fxmoney.transfer(
        world,
        currency,
        (lender, ledger.CB),
        (borrower, ledger.CB),
        amount,
        KIND,
        fxrates.to_own(target, currency, amount),
    )
    _book(world, lender, borrower, currency, amount)
    _record(world, lender, borrower, currency, amount, 1)


def rate(world: WorldState, config: GameConfig, currency: int) -> int:
    """融通の金利（年率、1万分の1）: 通貨を発行した国の政策金利 + fx.swap_spread。"""
    issuer = world.islands.get(currency)
    base = issuer.policy.policy_rate if issuer is not None else 0
    return max(0, base) + to_basis(config.get("fx.swap_spread"))


def service(world: WorldState, config: GameConfig, out: Collection[int] = frozenset()) -> None:
    """為替の後の利払いと返済。支払いには、この処理を始める前の持ち高を使う（国営の商社の預かりは
    除く。_payable）。out（計算し直しで貿易から外した国。GT-54）が借り手か貸し手の融通は、利払いも
    返済も再編も次の月へ延ばす（その月の利子は付かない）。"""
    opening = {
        (b, int(key)): _payable(world.islands[b], config, int(key))
        for b in sorted(world.islands)
        if b not in out
        for key in sorted(owed(world.islands[b]), key=int)
    }
    _forget_issued_out(world, out)  # FX-104: 持ち主が戻った発行した国の枠を戻す
    # FX-104: 留守の国の通貨の借りを、ほかの外貨でも払う（切り替えが切か、留守の国がなければ None）
    other = OtherCurrencies.start(world, config, out)
    # 決済の順もそろえる。受け取りと支払いは外貨の平均簿価に響く。
    for (b, currency), have in opening.items():
        island = world.islands[b]
        by_other = other if other is not None and currency in other.absent else None
        left = _interest(world, config, island, currency, have, by_other, out)
        _repay(world, config, island, currency, left, out)
        if by_other is not None:
            by_other.repay(island, currency)  # 通貨の余りで返した残りの元本を、ほかの外貨で
    if other is not None:
        other.place_first_rates()  # 留守の発行した国の初めのレートは、払い終えてからまとめて置く
    relieve(world, config, out)  # 1 年に 1 度の借りの再編（FX-92。切り替えが切なら何もしない）


def _payable(island: IslandState, config: GameConfig, currency: int) -> int:
    """借り手の中央銀行が、通貨 currency の利子と元本の支払いに使える量。国営の商社の預かり（FX-83）
    では払わない（計画経済でなくなった直後のターンは、預かりがまだ中央銀行にある）。計画経済の島の
    債務の支払い（planning.export.debt_service。FX-86 の案 2）を入れているときは、この直前に預かりを
    戻し、払う分を商社から受け取っているので、持ち高の全部で払う（預かりの一部が貸し出し中で請求が
    残っていても、商社が支払いに回した外貨を預かりと数えない）。"""
    from hakoniwa_core.economy import export_plan  # export_plan は swap を読むので、ここで読む

    if config.get("planning.export.debt_service") and _planned(island):
        return fxmoney.holding(island, ledger.CB, currency)
    return export_plan.own_reserves(island, currency)


def _forget_issued_out(world: WorldState, out: Collection[int] = frozenset()) -> None:
    """FX-104: 留守でなくなった発行した国の、ほかの外貨で返された元本の数え（ISSUED_OUT）を消す
    （作って貸せる枠を戻す。切り替えが切でも消す）。"""
    for i in sorted(set(world.islands) - set(out)):
        island = world.islands[i]
        state = island.ext.get(KEY_TRADE)
        if state and ISSUED_OUT in state and not caretaker.runs(island):
            del state[ISSUED_OUT]


def _interest(
    world: WorldState,
    config: GameConfig,
    island: IslandState,
    currency: int,
    have: int,
    other: OtherCurrencies | None = None,
    out: Collection[int] = frozenset(),
) -> int:
    annual = rate(world, config, currency)
    # 払えない利子を借りに足せるのは、借り手の枠の残りまで（同じ時点の通貨 currency の値。FX-82）
    room = quota_room(island, config)
    room_fx = None if room is None else fxrates.to_foreign(island, currency, room)
    for key, principal in sorted(owed(island).get(str(currency), {}).items(), key=_by_id):
        lender = int(key)
        due = ledger.interest(principal, annual)
        if due <= 0 or lender not in world.islands or lender in out:
            continue
        paid = min(due, have)
        if paid > 0:
            fxmoney.transfer(
                world,
                currency,
                (island.id, ledger.CB),
                (lender, ledger.CB),
                paid,
                INTEREST,
                fxrates.to_own(world.islands[lender], currency, paid)
                if lender != currency
                else None,
            )
            have -= paid
        unpaid = due - paid
        if unpaid > 0 and other is not None:  # FX-104: 留守の国の通貨の利子は、ほかの外貨でも払う
            unpaid -= other.pay_interest(island, lender, currency, unpaid)
        if unpaid <= 0:
            continue
        added = unpaid if room_fx is None else min(unpaid, max(room_fx, 0))
        if added > 0:  # 払えない利子は借りた額に足す（所得収支の支払いと、負債の増加）
            _book(world, lender, island.id, currency, added)
            _record(world, lender, island.id, currency, added, 1)
            for who, sign in ((island, -1), (world.islands[lender], 1)):
                balance.add(who, "income", sign * balance.value_of(world, who, currency, added))
            if room_fx is not None:
                room_fx -= added
        if unpaid > added:  # 枠を超える分は免除する（貸し手の利子の収入にしない。記録だけ残す）
            row = waived(world.islands[lender]).setdefault(str(currency), {})
            row[str(island.id)] = row.get(str(island.id), 0) + unpaid - added
    return have


def _repay(
    world: WorldState,
    config: GameConfig,
    island: IslandState,
    currency: int,
    have: int,
    out: Collection[int] = frozenset(),
) -> None:
    # 計画経済の中央銀行は為替の受け身の注文を出さないので、債務の支払い
    # （planning.export.debt_service。FX-86 の案 2）を入れているときは、手元に置く分を残さずに返す
    turns = 0 if config.get("planning.export.debt_service") and _planned(island) else 1
    spare = have - _keep(island, currency, turns)
    if spare <= 0:
        return
    loans = owed(island).get(str(currency), {})
    issuer_part = 0 if currency in out else min(spare, loans.get(str(currency), 0))
    if issuer_part > 0:
        _pay_back(world, island, currency, currency, issuer_part)
        spare -= issuer_part
    pool = sorted(
        (int(k), v)
        for k, v in owed(island).get(str(currency), {}).items()
        if int(k) != currency and int(k) not in out
    )
    total = sum(v for _, v in pool)
    if spare <= 0 or total <= 0:
        return
    paying = min(spare, total)
    left = paying
    for n, (lender, v) in enumerate(pool):
        take = left if n == len(pool) - 1 else min(left, paying * v // total)
        take = min(take, v)
        if take > 0:
            _pay_back(world, island, lender, currency, take)
            left -= take


def _pay_back(
    world: WorldState, island: IslandState, lender: int, currency: int, amount: int
) -> None:
    if lender in world.islands:
        value = (
            fxrates.to_own(world.islands[lender], currency, amount) if lender != currency else None
        )
        fxmoney.transfer(
            world, currency, (island.id, ledger.CB), (lender, ledger.CB), amount, KIND, value
        )
        _record(world, lender, island.id, currency, amount, -1)
    _book(world, lender, island.id, currency, -amount)


class OtherCurrencies:
    """FX-104: 発行した国が留守の通貨 Z の借りを、借り手の中央銀行が余らせているほかの外貨で払う。

    使える外貨は、処理を始める時点の持ち高（W-71。同じ処理で受け取った分は次のターンから）から、手元に
    置く分（その外貨で払い・受け取った額の平均の fx.swap_keep_turns ターン分。融通で貸せる余りと同じ
    数え方）と国営の商社の預かり（FX-83）を引いた余り。処理を始める時点で借りのある通貨・発行した国が
    留守の通貨・発行した島のない通貨は使わない（自国の通貨は外貨の持ち高に入らない）。払うたびに余りを
    減らす。受け取る外貨と換え方は rates。"""

    def __init__(
        self,
        world: WorldState,
        absent_ids: set[int],
        pools: dict[int, dict[int, int]],
        claims: set[tuple[int, int]],
        out: Collection[int] = frozenset(),
    ) -> None:
        self.world = world
        self.absent = absent_ids  # 発行した国が留守の通貨
        self.pools = pools  # 借り手の島 → 外貨 → まだ使える余り
        # 処理を始める時点で、国営の商社が預けた通貨 Z の請求（FX-83）がある (貸し手の島, Z)
        self.claims = claims
        self.out = out  # 計算し直しで貿易から外した国（GT-54）。受け取らない
        self._settles: dict[int, set[int]] = {}  # 貸し手の島 → 受け取る通貨
        # (留守の発行した国, 外貨) → 組のレートがなかった外貨を受け取ったときに換えたレート
        # （place_first_rates で、払い終えてから置く）
        self.first_rates: dict[tuple[int, int], int] = {}

    @classmethod
    def start(
        cls, world: WorldState, config: GameConfig, out: Collection[int] = frozenset()
    ) -> OtherCurrencies | None:
        """処理を始める時点の余りを写す。切り替えが切か、留守の国がなければ None。"""
        absent_ids = {i for i in sorted(world.islands) if repays_other(world, config, i)}
        if not absent_ids:
            return None
        from hakoniwa_core.economy import export_plan  # export_plan は swap を読むので、ここで読む

        turns = config.get("fx.swap_keep_turns")
        pools: dict[int, dict[int, int]] = {}
        claims: set[tuple[int, int]] = set()
        for b in sorted(set(world.islands) - set(out)):
            island = world.islands[b]
            held = export_plan.deposited(island)
            claims |= {(b, int(k)) for k, v in held.items() if v > 0 and int(k) in absent_ids}
            debts = owed(island)
            if not any(int(key) in absent_ids for key in debts):
                continue
            pool: dict[int, int] = {}
            for key, (amount, _) in sorted(
                fxmoney.holdings(island).get(ledger.CB, {}).items(), key=_by_id
            ):
                currency = int(key)
                issuer = world.islands.get(currency)
                if (
                    currency in absent_ids
                    or key in debts
                    or issuer is None
                    or not issuer.has_economy
                ):
                    continue
                spare = amount - _keep(island, currency, turns) - held.get(key, 0)
                if spare > 0:
                    pool[currency] = spare
            if pool:
                pools[b] = pool
        return cls(world, absent_ids, pools, claims, out)

    def rates(
        self, lender_id: int, paid_in: int, currency: int, principal: bool
    ) -> tuple[int, int] | None:
        """貸し手が通貨 currency の借りを外貨 paid_in で受け取るなら、貸し手から見た 1 単位の値打ち
        (currency の, paid_in の)（貸し手の通貨 × BASIS）。受け取らなければ None。

        - 発行した国のほかの貸し手は、貸し手の通貨と、今入っている貿易圏の決済通貨だけを受け取る。
          貸し手に両方の組のレートがあること（fx.rate は組がないと黙って 1 を返す）。国営の商社が
          預けた currency の請求（FX-83）がある貸し手は、元本を自国の通貨では受け取らない（商社の
          預かりは外貨だけで、自国の通貨では戻せない）。
        - 留守の発行した国（貸し手 = 発行した国。最後の手で作って貸した分）は、自分では圏に入れない
          ので、どの外貨でも値打ちを出せれば受け取る（_pair_rate）。"""
        world = self.world
        lender = world.islands.get(lender_id)
        if lender is None or not lender.has_economy or lender_id in self.out:
            return None
        if lender_id == currency:
            paid = _pair_rate(world, lender, paid_in)
            return (BASIS, paid) if paid is not None and paid > 0 else None
        settles = self._settles.get(lender_id)
        if settles is None:
            settles = {lender_id} | {b["currency"] for b in blocs.member_of(world, lender_id)}
            self._settles[lender_id] = settles
        if paid_in not in settles:
            return None
        if principal and paid_in == lender_id and (lender_id, currency) in self.claims:
            return None
        if not (fxrates.has_rate(lender, paid_in) and fxrates.has_rate(lender, currency)):
            return None
        owed_rate = fxrates.rate(lender, currency)
        paid_rate = fxrates.rate(lender, paid_in)
        return (owed_rate, paid_rate) if owed_rate > 0 and paid_rate > 0 else None

    def place_first_rates(self) -> None:
        """留守の発行した国が、組のレートのなかった外貨を受け取ったときに換えたレートを、その組の
        初めのレートとして置く（置かないと、ターンの終わりの評価は 1 対 1 になり、次のターンからは
        為替の段が置く初めのレート〔賃金の比〕で換えることになって、換え方が跳ねる。ネオンの見直し
        #9608）。払い終えてからまとめて置く（途中で置くと、後の借り手の共通の通貨を通した値が
        変わり、島の順で結果が変わる。#9625）。"""
        for (lender_id, paid_in), rate_now in sorted(self.first_rates.items()):
            lender = self.world.islands[lender_id]
            if not fxrates.has_rate(lender, paid_in):
                fxrates.rates(lender)[str(paid_in)] = rate_now
        self.first_rates.clear()

    def pay_interest(self, borrower: IslandState, lender: int, currency: int, due: int) -> int:
        """通貨 currency の利子 due のうち、ほかの外貨で払えた額を返す（貸し手が受け取る外貨を、
        通貨の番号の順に使う）。"""
        pool = self.pools.get(borrower.id)
        if not pool or due <= 0:
            return 0
        paid = 0
        for paid_in in sorted(pool):
            if paid >= due:
                break
            if pool[paid_in] <= 0:
                continue
            rates = self.rates(lender, paid_in, currency, principal=False)
            if rates is None:
                continue
            amount = min(due - paid, _worth(rates, pool[paid_in]))
            if amount <= 0:
                continue
            spent = _needed(rates, amount)
            self._settle(borrower, lender, currency, paid_in, amount, spent, rates, INTEREST)
            pool[paid_in] -= spent
            paid += amount
        return paid

    def repay(self, borrower: IslandState, currency: int) -> None:
        """通貨 currency の余りで返した残りの元本を、外貨ごとに（通貨の番号の順）、その外貨を
        受け取る貸し手のあいだで、借りの全部を返すのに要る外貨の額の比で返す（足りなくても、どの
        貸し手の借りも同じ割合だけ減る。発行した国を先にしない）。"""
        pool = self.pools.get(borrower.id)
        if not pool:
            return
        for paid_in in sorted(pool):
            spare = pool[paid_in]
            if spare <= 0:
                continue
            takers = []
            for key, amount in sorted(owed(borrower).get(str(currency), {}).items(), key=_by_id):
                lender = int(key)
                rates = self.rates(lender, paid_in, currency, principal=True)
                if amount > 0 and rates is not None:
                    takers.append((lender, amount, rates, _needed(rates, amount)))
            total = sum(need for *_, need in takers)
            if total <= 0:
                continue
            left = spare
            for n, (lender, amount, rates, need) in enumerate(takers):
                if total <= spare:
                    give = need
                else:  # 足りない: 要る外貨の比で分ける（切り捨てた端数は最後の貸し手へ）
                    give = left if n == len(takers) - 1 else min(left, spare * need // total)
                    give = min(give, need)
                settled = min(amount, _worth(rates, give))
                if settled <= 0:
                    continue
                spent = _needed(rates, settled)
                self._settle(borrower, lender, currency, paid_in, settled, spent, rates, KIND)
                left -= spent
            pool[paid_in] = left

    def _settle(
        self,
        borrower: IslandState,
        lender_id: int,
        currency: int,
        paid_in: int,
        amount: int,
        spent: int,
        rates: tuple[int, int],
        kind: str,
    ) -> None:
        """通貨 currency の利子か元本 amount を、外貨 paid_in の spent で払う（kind は INTEREST か
        KIND）。国際収支は受け渡した外貨の値で、両側に同じ値を入れる（貸し手の側は rates の値打ちを
        values で渡す。留守の発行した国の初めのレートを置く前は、balance.value_of の共通の通貨を
        通した値と違うことがあるため）。"""
        world = self.world
        lender = world.islands[lender_id]
        if lender_id == currency and not fxrates.has_rate(lender, paid_in):
            # 留守の発行した国が、組のレートのない外貨を受け取る: 換えたレートを、その組の初めの
            # レートとして覚えておく（place_first_rates）
            self.first_rates.setdefault((lender_id, paid_in), rates[1])
        value = spent * rates[1] // BASIS  # 貸し手の通貨に直した、受け取った外貨の値打ち
        fxmoney.transfer(
            world,
            paid_in,
            (borrower.id, ledger.CB),
            (lender_id, ledger.CB),
            spent,
            kind,
            value if paid_in != lender_id else None,
            values={lender_id: value},
        )
        if kind == KIND:
            # 元本: 融通の残高を、受け渡した外貨の値で両側とも減らす（経常収支 = 金融収支 を保つ。
            # transfer が入れる外貨の持ち高・非居住者の預金の増減と同じ値）
            balance.add(lender, "assets.swaps", -value)
            balance.add(
                borrower, "liabilities.swaps", -balance.value_of(world, borrower, paid_in, spent)
            )
            if lender_id == currency:  # 発行した国が作って貸した分。出回った通貨は戻らない
                state = island_state(lender)
                state[ISSUED_OUT] = state.get(ISSUED_OUT, 0) + amount
            elif paid_in != lender_id:  # 国営の商社の預かりの請求を、受け取った外貨へ振り替える
                from hakoniwa_core.economy import export_plan  # export_plan は swap を読む

                assets = fxmoney.holding(lender, ledger.CB, currency) + sum(
                    lent(lender).get(str(currency), {}).values()
                )
                export_plan.shift_deposits(lender, currency, paid_in, amount, spent, assets)
            _book(world, lender_id, borrower.id, currency, -amount)
        for island, table, other in (
            (borrower, REPAID_OTHER_OWED, lender_id),
            (lender, REPAID_OTHER_LENT, borrower.id),
        ):
            row = island_state(island).setdefault(table, {}).setdefault(str(currency), {})
            row[str(other)] = row.get(str(other), 0) + amount


def _pair_rate(world: WorldState, island: IslandState, currency: int) -> int | None:
    """FX-104: 島から見た通貨 currency の 1 単位の値打ち（島の通貨 × BASIS）。組のレートがあれば
    そのレート、なければ相手の島にあるこの組のレートの逆数（同じ組のレートは 1 つ。fx.ensure と
    同じ）、それもなければ共通の通貨を通した値（fx.cross）。出せなければ None。"""
    if fxrates.has_rate(island, currency):
        return fxrates.rate(island, currency)
    there = world.islands.get(currency)
    if there is not None and fxrates.has_rate(there, island.id):
        return fxrates.inverse(fxrates.rate(there, island.id))
    return fxrates.cross(world, island, currency)


def _needed(rates: tuple[int, int], amount: int) -> int:
    """FX-104: 貸し手から見た値打ち rates（OtherCurrencies.rates）で、借りの通貨の amount の値打ちに
    届く外貨の量（切り上げ。貸し手は損をしない）。"""
    return -(-amount * rates[0] // max(1, rates[1]))


def _worth(rates: tuple[int, int], paid: int) -> int:
    """FX-104: 外貨の paid が、貸し手から見て借りの通貨のいくらに当たるか（切り捨て）。"""
    return paid * rates[1] // max(1, rates[0])


def _by_id(item: tuple[str, int]) -> int:
    return int(item[0])


def reconcile(world: WorldState) -> list[str]:
    """世界の確かめ: 借りた側と貸した側の記録が合うか。問題を文で返す。"""
    problems: list[str] = []
    seen: dict[tuple[int, int, int], int] = {}
    for b in world.island_ids():
        for key, row in owed(world.islands[b]).items():
            for lender, amount in row.items():
                seen[(int(key), int(lender), b)] = amount
    booked: dict[tuple[int, int, int], int] = {}
    for a in world.island_ids():
        for key, row in lent(world.islands[a]).items():
            for borrower, amount in row.items():
                booked[(int(key), a, int(borrower))] = amount
    for k in sorted(set(seen) | set(booked)):
        if seen.get(k, 0) != booked.get(k, 0):
            currency, lender, borrower = k
            problems.append(
                f"島 {borrower} が島 {lender} から借りた通貨 {currency} の額 {seen.get(k, 0)} が、"
                f"貸した側の記録 {booked.get(k, 0)} と合いません"
            )
    return problems


def view(world: WorldState, island: IslandState, config: GameConfig) -> dict[str, Any]:
    """画面向け: 借りている相手と貸している相手ごとの額（その通貨と、自国通貨に直した額）と金利、
    ほかの外貨でも返す借りか（FX-104）、まだ借りられる額。決済通貨を発行した国には、まだ新しく
    作って貸せる額も。ほかの外貨で払った・受け取った利子と元本の累計（自国通貨に直す）も。"""

    def rows(table: dict[str, dict[str, int]], field: str) -> list[dict[str, Any]]:
        out = []
        for key, row in sorted(table.items(), key=_by_id):
            currency = int(key)
            for other, amount in sorted(row.items(), key=_by_id):
                out.append(
                    {
                        "currency": currency,
                        field: int(other),
                        "amount": amount,
                        "own": fxrates.to_own(island, currency, amount),
                        "rate": rate(world, config, currency),
                        "repay_other": repays_other(world, config, currency),
                    }
                )
        return out

    issuer = any(b["currency"] == island.id for b in blocs.blocs(world))
    return {
        "owed": rows(owed(island), "lender"),
        "lent": rows(lent(island), "borrower"),
        "room": quota_room(island, config),
        "borrowed": debt_value(island),
        "issuer_room": issuer_room(world, island, config) if issuer else None,
        "issued": issued(island),
        "repaid_other_owed": repaid_other_value(island, as_lender=False),
        "repaid_other_lent": repaid_other_value(island, as_lender=True),
    }
