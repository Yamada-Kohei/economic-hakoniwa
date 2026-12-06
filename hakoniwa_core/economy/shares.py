"""株と株主の名簿（株式市場の段 1 の 1a。設計書 16 株式市場「株と株主」SM-01〜03・18・21）。

民営の企業の持ち分を株数で持ちます。企業の記録（economy.firms[番号]）に、株主の名簿
``shares``（主体 → 株数）と、出した株の合計 ``issued`` を置きます。配当・残った財産の分け前・
国有化の代金・過半の判定は、この名簿の株数の割合で決めます（株主を資本家階級 1 人と決め打ちに
しない）。

- 株を持てる主体（SM-02）: 家計の層 ``hh:<層>``、民営の企業 ``firm:<番号>``、政府 ``gov``、
  担保で取った株を売るまでの銀行 ``bank:<番号>``、外国の持ち手 ``nr:<島>:<主体>``（段 3）。
- 帳簿の出資の勘定（``<株主>/equity/firm:<番号>``。払い込んだ額）は今までどおり残します。株数は
  持ち分の割合、出資の勘定は払い込んだ額で、株を移すときは出資の勘定も同じ割合で移します。
- 新しい株の数は「払い込む額 ÷ 1 株の値段」。株主がまだいない企業と、ただ 1 人の株主が自分で
  足す増資は額面（``stocks.par``。少なくとも 1 株）。ほかの株主がいる企業に入るときは純資産
  （非上場の株の値打ち。SM-03）で数え、「払い込む額 × 今の株数 ÷ 純資産」を切り捨てた数です
  （前からの株主の持ち分を薄めない。1 株に満たない払い込みは受けない。純資産が 0 以下の企業は
  純資産 1 とみるので、新しく払い込む人がほぼ全部を持つ。現実の債務超過の会社の増資と同じ）。
  1 株の値打ちが額面より大きい企業は、先に今の株を分けて（株式分割）端数を小さくします。上場した
  株の値段は市場の値段で、段 1 の 1b で足します。
- 企業は自分の株を持てません（自己株式は段 2 の自社株買いで扱う）。
- 名簿のない民営の企業（この仕組みの前から続く企業。移し替えの前）は、今までどおり資本家階級が
  1 人で持つとみます。移し替えの段（modules/upgrade）が、帳簿の出資の勘定から名簿を作ります。
- 国営企業は名簿だけでお金を持たないので株を持たせません（株主は政府とみる。段 2 の SM-27）。
- 企業が消えるとき、名簿は企業の記録と一緒に消えます（SM-21）。施設の倒産だけでは株は消えません。

株主が資本家階級 1 人だけの企業は、この仕組みを入れる前と同じ結果になります（SM-25 の土台）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from hakoniwa_core import ledger
from hakoniwa_core.economy import companies as co
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, IslandState

SHARES = "shares"  # 企業の記録: 株主の名簿 {主体: 株数}
ISSUED = "issued"  # 企業の記録: 出した株の合計（名簿の株数の和）
LISTED = "listed"  # 企業の記録: 上場したターン（なければ非上場。上場は段 1 の 1b で作る）
PRICE = "price"  # 企業の記録: 上場株の直近の 1 株の値段（economy/stocks.py が書く）
PRICES = "prices"  # 企業の記録: 上場株の直近の月々の 1 株の値段（economy/stocks.py が書く）
CHART = "chart"  # 企業の記録: 上場株の月々の 1 株の値段の長い記録（画面の値段の動き）
SPLIT = "split"  # これまでの株式分割の倍率の積（split_shares が付ける）

HOLDER_PREFIXES = ("hh:", "firm:", "bank:", "nr:")


def can_hold(holder: str) -> bool:
    """株を持てる主体か（SM-02）。"""
    return holder == ledger.GOV or holder.startswith(HOLDER_PREFIXES)


# --- 名簿（企業の記録だけを見る） ---------------------------------------------------


def register(rec: Mapping[str, Any]) -> dict[str, int]:
    """名簿（主体 → 株数）。まだなければ空。返した物は書き換えない。"""
    return rec.get(SHARES) or {}


def issued(rec: Mapping[str, Any]) -> int:
    """出した株の合計。"""
    return int(rec.get(ISSUED, 0))


def held(rec: Mapping[str, Any], holder: str) -> int:
    """holder の持ち株の数。"""
    return int(register(rec).get(holder, 0))


def is_listed(rec: Mapping[str, Any]) -> bool:
    """上場しているか（SM-03）。"""
    return LISTED in rec


def issue(rec: dict[str, Any], holder: str, count: int) -> None:
    """新しい株 count を holder に出す。"""
    if count <= 0:
        raise ValueError(gettext("出す株数は 1 以上: {count}").format(count=count))
    if not can_hold(holder):
        raise ValueError(gettext("株を持てない主体: {holder}").format(holder=holder))
    table = rec.setdefault(SHARES, {})
    table[holder] = table.get(holder, 0) + count
    rec[ISSUED] = issued(rec) + count


def retire(rec: dict[str, Any], holder: str, count: int) -> None:
    """holder の株 count を消す。"""
    table = rec.get(SHARES) or {}
    if count <= 0 or table.get(holder, 0) < count:
        text = gettext("消せない株数: {holder} の {count}（持ち株 {held}）")
        raise ValueError(text.format(holder=holder, count=count, held=table.get(holder, 0)))
    table[holder] -= count
    if table[holder] == 0:
        del table[holder]
    rec[ISSUED] = issued(rec) - count


def move(rec: dict[str, Any], source: str, target: str, count: int) -> None:
    """source の株 count を target に移す（名簿だけ。帳簿の出資の勘定は transfer が一緒に移す）。
    移せないとき（株数が 1 より小さい・持ち株が足りない・受け手が株を持てない）は、名簿を変えずに
    例外にする。"""
    have = held(rec, source)
    if count <= 0 or have < count:
        text = gettext("消せない株数: {holder} の {count}（持ち株 {held}）")
        raise ValueError(text.format(holder=source, count=count, held=have))
    if not can_hold(target):
        raise ValueError(gettext("株を持てない主体: {holder}").format(holder=target))
    if source == target:
        return
    retire(rec, source, count)
    issue(rec, target, count)


def split_factor(rec: dict[str, Any]) -> int:
    """これまでの株式分割の倍率の積（分けたことがなければ 1）。株価指数が、分割の前と後の 1 株を
    比べるのに使う（設計書 16 SM-23）。"""
    return rec.get(SPLIT, 1)


def split_shares(rec: dict[str, Any], times: int) -> None:
    """今の株を等しく times 倍に分ける（株式分割。株主の割合は変わらない）。上場株の 1 株の値段の
    記録（直近の値段と月々の値段）も同じだけ割る（時価総額は変わらない）。"""
    if times <= 1 or not register(rec):
        return
    rec[SHARES] = {holder: count * times for holder, count in register(rec).items()}
    rec[ISSUED] = issued(rec) * times
    rec[SPLIT] = split_factor(rec) * times
    if PRICE in rec:
        rec[PRICE] = max(1, rec[PRICE] // times)
    for key in (PRICES, CHART):
        if key in rec:
            rec[key] = [max(1, price // times) for price in rec[key]]


def split(amount: int, table: Mapping[str, int], rotate: int = 0) -> list[tuple[str, int]]:
    """amount を株数の割合で分ける（主体の名前の順）。端数は、切り捨てた余りの大きい株主から 1 ずつ
    足し、合計は必ず amount になる。余りが同じ株主の間は名前の順で、rotate（ターンの番号など）の分
    だけ順をずらす（毎回同じ株主が端数を取らないように）。株主が 1 人なら全部がその人。"""
    if any(count < 0 for count in table.values()):
        raise ValueError(gettext("株数が負の名簿では分けられない"))
    total = sum(table.values())
    if total <= 0:
        raise ValueError(gettext("株主のいない名簿では分けられない"))
    names = sorted(table)
    parts = {name: amount * table[name] // total for name in names}
    left = amount - sum(parts.values())
    if left:
        turn = {name: (i - rotate) % len(names) for i, name in enumerate(names)}
        order = sorted(names, key=lambda name: (-(amount * table[name] % total), turn[name]))
        for name in order[:left]:
            parts[name] += 1
    return [(name, parts[name]) for name in names]


# --- 島の企業の株主 ---------------------------------------------------------------


def _record(island: IslandState, number: int) -> dict[str, Any]:
    rec = co.record(island, number)
    if rec is None:
        raise KeyError(gettext("企業 {number} はありません").format(number=number))
    return rec


def default_holder(rec: Mapping[str, Any] | None) -> str:
    """名簿のない企業の株主: 国営企業は政府、民営の企業は資本家階級（この仕組みの前と同じ）。"""
    from hakoniwa_core.economy import OWNERS, household

    if rec is not None and rec[co.OWNER] == OWNER_STATE:
        return ledger.GOV
    return household(OWNERS)


def holders(island: IslandState, number: int) -> dict[str, int]:
    """企業の株主と株数。名簿のない企業（国営企業と、移し替えの前の民営の企業）は、決まった株主が
    1 株を持つ形で返す（割合で分けると全部がその株主になる）。"""
    rec = co.record(island, number)
    table = register(rec) if rec is not None and rec[co.OWNER] == OWNER_PRIVATE else {}
    return dict(table) if table else {default_holder(rec): 1}


def sole_holder(island: IslandState, number: int) -> str | None:
    """株主がただ 1 人ならその主体、複数なら None。"""
    table = holders(island, number)
    return next(iter(table)) if len(table) == 1 else None


def controlling(island: IslandState, number: int) -> str | None:
    """株の過半（半分を超える数）を持つ株主。いなければ None（SM-01 の過半の判定）。"""
    table = holders(island, number)
    total = sum(table.values())
    for name in sorted(table):
        if table[name] * 2 > total:
            return name
    return None


def distribute(
    island: IslandState, number: int, amount: int, rotate: int = 0
) -> list[tuple[str, int]]:
    """amount を企業の株主に株数の割合で分ける（0 の分け前は省く）。配当・残った財産・国有化の
    代金の分け方。rotate は端数を取る株主の順のずらし（split。ターンの番号を渡す）。"""
    if amount <= 0:
        return []
    table = holders(island, number)
    return [(name, part) for name, part in split(amount, table, rotate) if part > 0]


# --- 株の値打ちと、新しい株 ---------------------------------------------------------


def holding_worth(island: IslandState, holder: str, market: bool = False) -> int:
    """holder が持つ民営の企業の株の値打ちの合計。非上場の株は純資産で値をつけ（SM-03）、企業ごとに
    持ち株の割合で分ける。資本家階級がどの企業も 1 人で持つ島では、企業の純資産の合計と同じ。
    market が真なら、上場株は市場の値段で数える（株を担保にした借入の担保。SM-20）。"""
    total = 0
    for number, worth in co.net_worths(island).items():
        table = holders(island, number)
        mine = table.get(holder, 0)
        if not mine:
            continue
        rec = co.record(island, number)
        if market and rec is not None and is_listed(rec) and rec.get(PRICE, 0) > 0:
            total += rec[PRICE] * mine
        else:
            total += worth * mine // sum(table.values())
    return total


def count_for(amount: int, price: int) -> int:
    """額面で出すときの株数（払い込む額 amount ÷ 額面 price。少なくとも 1 株）。株主がまだいない
    企業と、ただ 1 人の株主が自分で足す増資に使う（ほかの株主がいないので端数で損も得もしない）。"""
    return max(1, amount // max(1, price))


class Terms(NamedTuple):
    """新しい株を出す条件（払い込みが企業に入る前に決める）。

    at_par が真なら額面 value で出す（株数は count_for。少なくとも 1 株）。偽なら、今の株 count 株が
    値打ち value にあたるとみて「払い込む額 × count ÷ value」を切り捨てた数を出す（1 株に満たない
    払い込みは 0 株）。"""

    value: int
    count: int
    at_par: bool

    def shares_for(self, amount: int) -> int:
        """払い込む額 amount で受け取る株数。"""
        if amount <= 0:
            return 0
        if self.at_par:
            return count_for(amount, self.value)
        return amount * self.count // self.value


def check_holder(number: int, holder: str) -> None:
    """holder が企業 number の株を持てなければ例外（SM-02。企業は自分の株を持てない）。"""
    if not can_hold(holder):
        raise ValueError(gettext("株を持てない主体: {holder}").format(holder=holder))
    if holder == co.entity(number):
        raise ValueError(gettext("企業 {number} は自分の株を持てない").format(number=number))


def paid_in(island: IslandState, number: int) -> dict[str, int]:
    """企業 number の出資の勘定の残高（株主 → 払い込んだ額。0 より大きいものだけ）。"""
    suffix = f"/{ledger.EQUITY}/{co.entity(number)}"
    return {
        ledger.parse(name)[0]: value
        for name, value in island.accounts.items()
        if value > 0 and name.endswith(suffix) and not ledger.is_issued(name)
    }


def _initial_count(island: IslandState, number: int, par: int, worth: int) -> int:
    """名簿のない民営の企業の、決まった株主（資本家階級）の持ち株の数: 帳簿に出資の勘定が残って
    いればその額の合計 ÷ 額面、なければ純資産 ÷ 額面（少なくとも 1 株）。"""
    paid = sum(paid_in(island, number).values())
    return count_for(paid if paid > 0 else max(0, worth), par)


def materialize(
    island: IslandState, number: int, par: int, worth: int | None = None, empty: bool = True
) -> None:
    """名簿のない民営の企業の、決まった株主（資本家階級）の持ち株を名簿に書く。この仕組みの前は
    民営の企業をみな資本家階級が 1 人で持っていたので、全部を資本家階級に付ける。empty が偽なら、
    出資の勘定も純資産もない企業（できたばかりで中身のない企業）には何も書かない。"""
    rec = _record(island, number)
    if register(rec) or rec[co.OWNER] != OWNER_PRIVATE:
        return
    if worth is None:
        worth = co.net_worths(island).get(number, 0)
    if not empty and worth <= 0 and not paid_in(island, number):
        return
    issue(rec, default_holder(rec), _initial_count(island, number, par, worth))


def issue_terms(island: IslandState, number: int, par: int, buyers: Iterable[str]) -> Terms:
    """企業 number が buyers に新しい株を出す条件。払い込みが企業に入る前の値打ちで決める。何も
    書き換えない（値段を見るだけのときにも使える）。

    株主がまだいない企業（できたばかりで中身のない企業）と、ただ 1 人の株主だけが足す増資は額面
    par。ほかの株主がいる企業は純資産（非上場の株の値打ち。SM-03）で、純資産が 0 以下なら 1 とみる
    （前からの株主の持ち分に値打ちがないので、払い込む人がほぼ全部を持つ）。名簿のない企業（移し
    替えの前）は、資本家階級が「出資の勘定 ÷ 額面」の株を持っているとみる。"""
    rec = _record(island, number)
    buyers = set(buyers)
    table = register(rec)
    if table and is_listed(rec) and rec.get(PRICE, 0) > 0:
        # 上場株は市場の値段で出す（前からの株主の持ち分を、市場の値打ちで薄めない）
        return Terms(rec[PRICE] * issued(rec), issued(rec), False)
    worth = co.net_worths(island).get(number, 0)
    if not table:
        if worth <= 0 and not paid_in(island, number):
            return Terms(par, 1, True)  # 中身のない新しい企業
        if buyers <= {default_holder(rec)}:
            return Terms(par, 1, True)
        return Terms(max(1, worth), _initial_count(island, number, par, worth), False)
    if len(table) == 1 and buyers <= set(table):
        return Terms(par, 1, True)
    return Terms(max(1, worth), issued(rec), False)


def prepare_issue(island: IslandState, number: int, par: int, buyers: Iterable[str]) -> Terms:
    """新しい株を出す前の支度をして、出す条件を返す。払い込みが企業に入る前に 1 度だけ呼ぶ。

    名簿のない企業（移し替えの前）は、先に資本家階級の持ち株を名簿に書く（前からの出資を数え
    落とさない）。ほかの株主がいる企業で 1 株の値打ちが額面より大きければ、今の株を等しく分ける
    （株式分割。株主の割合は変わらない）。出資 0 で始まって 1 株だけの企業に後から入る人の株数が、
    切り捨てで大きくずれないようにするため。"""
    materialize(island, number, par, empty=False)
    terms = issue_terms(island, number, par, buyers)
    if terms.at_par or terms.value <= terms.count * par:
        return terms
    times = -(-terms.value // (terms.count * par))  # 切り上げ
    split_shares(_record(island, number), times)
    return Terms(terms.value, terms.count * times, False)


def allot(island: IslandState, number: int, holder: str, amount: int, terms: Terms) -> int:
    """払い込んだ額 amount の分の新しい株を holder に出す（帳簿の出資の勘定は呼ぶ側が作る）。
    terms は払い込みの前に prepare_issue で決めた条件。出した株数を返す（1 株に満たなければ 0）。
    民営の企業だけ（国営企業は株を持たない）。"""
    rec = _record(island, number)
    if rec[co.OWNER] != OWNER_PRIVATE:
        return 0
    check_holder(number, holder)
    count = terms.shares_for(amount)
    if count > 0:
        issue(rec, holder, count)
    return count


def subscribe(island: IslandState, number: int, holder: str, amount: int, par: int) -> int:
    """holder が企業 number に amount を払い込み、新しい株を受け取る（増資）。出した株数を返す。
    民営の企業でないとき・1 株に満たない払い込みのときは、お金を動かさずに 0 を返す。"""
    from hakoniwa_core.economy.start import invest

    rec = _record(island, number)
    if amount <= 0 or rec[co.OWNER] != OWNER_PRIVATE:
        return 0
    check_holder(number, holder)
    terms = prepare_issue(island, number, par, [holder])
    count = terms.shares_for(amount)
    if count <= 0:
        return 0
    invest(island, holder, co.entity(number), amount)
    issue(rec, holder, count)
    return count


def transfer(
    island: IslandState, number: int, source: str, target: str, count: int, kind: str
) -> int:
    """source の株 count を target に移し、帳簿の出資の勘定（払い込んだ額）も同じ割合で移す。
    移した出資の額を返す（代金のやり取りは呼ぶ側）。移せないときは何も変えずに例外にする。"""
    rec = _record(island, number)
    if not register(rec):
        raise ValueError(gettext("企業 {number} に名簿がない").format(number=number))
    check_holder(number, target)
    had = held(rec, source)
    move(rec, source, target, count)
    if source == target:
        return 0
    name = co.entity(number)
    balance = ledger.balance(island, ledger.account(source, ledger.EQUITY, name))
    value = balance * count // had if balance > 0 else 0
    if value > 0:
        ledger.transfer(island, ledger.EQUITY, name, source, target, value, kind)
    return value


def stakes(island: IslandState, holder: str) -> dict[int, int]:
    """holder が持つ民営の企業の株（企業の番号 → 株数）。"""
    out: dict[int, int] = {}
    for key, rec in island.economy.firms.items():
        count = held(rec, holder)
        if count > 0:
            out[int(key)] = count
    return out


def hand_over(island: IslandState, source: str, target: str) -> None:
    """source が持つ株を、名簿の上で全部 target に付け替える（銀行の引き継ぎ・合併。帳簿の出資の
    勘定は、呼ぶ側が持ち物をまとめて移す）。"""
    for rec in island.economy.firms.values():
        count = held(rec, source)
        if count > 0:
            move(rec, source, target, count)


def pass_on(island: IslandState, number: int, rotate: int = 0) -> None:
    """消える企業 number が持つほかの企業の株を、number の株主に株数の割合で渡す（残った財産の
    現物の分け前。設計書 16 SM-17・21）。出資の勘定も一緒に移す。渡す先がその株の企業自身なら
    （持ち合い）、その分の株は消す（企業は自分の株を持てない）。"""
    name = co.entity(number)
    table = holders(island, number)
    for other, count in sorted(stakes(island, name).items()):
        rec = _record(island, other)
        for holder, piece in split(count, table, rotate):
            if piece <= 0:
                continue
            if holder != co.entity(other):
                transfer(island, other, name, holder, piece, "equity_transfer")
                continue
            had = held(rec, name)
            balance = ledger.balance(island, ledger.account(name, ledger.EQUITY, holder))
            retire(rec, name, piece)
            if balance > 0:
                value = balance * piece // had
                ledger.cancel(island, name, ledger.EQUITY, holder, value, "equity_loss")


# --- 移し替えと確かめ ---------------------------------------------------------------


def ensure(island: IslandState, par: int) -> int:
    """名簿のない民営の企業に名簿を作る（移し替え。SM-01）: 資本家階級に「帳簿の出資の勘定の額
    ÷ 額面」の株を付ける。出資の勘定が残っていない企業は「純資産 ÷ 額面」（どちらも少なくとも
    1 株）。作った名簿の数を返す。"""
    missing = [
        int(key)
        for key, rec in island.economy.firms.items()
        if rec[co.OWNER] == OWNER_PRIVATE and not register(rec)
    ]
    if not missing:
        return 0
    worths = co.net_worths(island)
    for number in sorted(missing):
        materialize(island, number, par, worths.get(number, 0))
    return len(missing)


def problems(island: IslandState) -> list[str]:
    """名簿の確かめ。問題を文で返す（空なら問題なし）: 出した株の合計が名簿の株数の和と同じで、
    株数はどれも 1 以上、株主は株を持てる主体（自分の株は持てない）、国営企業は名簿を持たない。"""
    found: list[str] = []
    for key in sorted(island.economy.firms, key=int):
        rec = island.economy.firms[key]
        table = rec.get(SHARES)
        if table is None and ISSUED not in rec:
            continue
        table = table or {}
        if rec[co.OWNER] != OWNER_PRIVATE and table:
            found.append(gettext("国営企業 {key} が株主の名簿を持っています").format(key=key))
        total = sum(table.values())
        if total != issued(rec):
            text = gettext("企業 {key} の出した株 {issued} が、名簿の株数の和 {total} と違います")
            found.append(text.format(key=key, issued=issued(rec), total=total))
        for holder, count in sorted(table.items()):
            if count <= 0:
                text = gettext("企業 {key} の株主 {holder} の株数が 1 より小さい（{count}）")
                found.append(text.format(key=key, holder=holder, count=count))
            if not can_hold(holder):
                text = gettext("企業 {key} の株主 {holder} は株を持てない主体です")
                found.append(text.format(key=key, holder=holder))
            if holder == co.entity(int(key)):
                found.append(gettext("企業 {key} が自分の株を持っています").format(key=key))
            if co.is_firm(holder) and co.record(island, co.number_of(holder)) is None:
                text = gettext("企業 {key} の株主 {holder} は、もうない企業です")
                found.append(text.format(key=key, holder=holder))
    return found
