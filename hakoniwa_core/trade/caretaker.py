"""留守を預かる政府の、二国間契約の申し込みへの返事（FX-100。2026-12-19、公開世界の掲示板
t/25 #149 のエンガラ共和国の案）。

休止中の国（管理画面の印 ``ext["inactive"]``。PL-56）と持ち主のいない国（サーバーが島を
読むときに付ける印 ``ext["unattended"]``）には命令を出す人がいない。民営の会社は動き続ける
のに、届いた契約の申し込みは返事のないまま 12 ターンで流れていた。そこで留守を預かる政府
（PL-56 で停戦と講和を代わりに受ける政府）が、貿易の段で全島の契約の命令を済ませた後に、
届いている申し込みを受けるか断るかをそのターンのうちに決める。命令ではないので行政力は
使わない。現実の職務執行内閣や暫定政府の慣行と同じく、決まった型の取引は続け、新しい
大きな約束や長い約束はしない。

決め方は NPC ユーザーの返事の係（``npc/replies.py`` の ``judge``。GT-50）を、条件を変えて
返さない形で使う（国内で足りない品を相場の 1 割増しまで買い、売れる余りのある品を 5% 引き
まで売る）。その前に留守の間の決まりを見る: 無期限と長い契約（売りは 12 ターンより長い物）は
受けない、自国の通貨建ての契約だけ、同じ品・同じ向きの契約は 1 つまで（同じターンに重なれば
単価のよい 1 つ）、売りと買いが重なれば国内の様子に合わない向きを断る、港のない国は船で運ぶ品
を受けない、国内の食べ物が足りない間は食べ物を売らない、買いの払いは結んでいる買いの契約と
合わせて政府の支出の 2 割まで。売り手が船で運ぶ申し込み（SH-02）は、値段から運賃の目安を引いて
見る（返事の係と同じ。SH-06）。返事の係が見る統計（食べ物の充足・財政再建）は月の終わりに
作るので、貿易の段ではその月の島の市場の記録と、国の借金の記録で見る。

測りの世界にはどちらの印もないので、ここは何もしない。一人用（Steam 版）は持ち主のいない島
を NPC ユーザーが動かすので、サーバーが印を付けない（設定 ``HAKONIWA_CARETAKER_UNOWNED``）。
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.diplomacy import is_inactive
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import contracts, lighters, port_of, unit_weight
from hakoniwa_core.units import money_of

UNATTENDED = "unattended"  # 島の ext: 持ち主のいない島の印（サーバーが読むときに付ける。FX-100）
# 政府が貿易（契約・運賃・使用料）に払う支出の項目（modules/trade の GOV_ITEM）
TRADE_ITEM = "trade"
BUY = "buy"
SELL = "sell"


def runs(island: IslandState) -> bool:
    """留守を預かる政府のいる島か（休止中か、持ち主のいない島）。契約の申し込みに返事をし、その国の
    通貨の融通の借りはほかの外貨でも返せる（FX-104。swap.py）。"""
    return is_inactive(island) or bool(island.ext.get(UNATTENDED))


def reply(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    cancel_wait: int,
    out: Collection[int] = frozenset(),
) -> int:
    """留守を預かる政府の島に届いている契約の申し込みに、受けるか断るかで答える。答えた数を返す。

    島の順番によらないよう、全島の契約の命令を済ませた後に呼ぶ。島・品・向きの組ごとに、自国の通貨に
    した単価のよい順（買いは安い順、売りは高い順。同じなら番号の順）に見る。"""
    if not config.get("trade.caretaker_contracts"):
        return 0
    groups: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
    for c in contracts.contracts(world):
        if c["state"] != contracts.PROPOSED:
            continue
        if c["buyer"] in out or c["seller"] in out:
            continue  # 計算し直しで外した国がからむ申し込みは、次の月に答える（GT-54）
        island_id = c["buyer"] if c["proposer"] == c["seller"] else c["seller"]
        island = world.islands.get(island_id)
        if island is None or not island.has_economy or not runs(island):
            continue
        if c["proposer"] not in world.islands:
            # 申し込んだ島が消えた（管理画面で島を消した。PL-58）。受けても断っても相手の
            # ログを書けないので触らない（申し込みのまま 12 ターンで流れる）
            continue
        side = BUY if c["buyer"] == island_id else SELL
        groups.setdefault((island_id, c["good"], side), []).append(c)
    answered = 0
    for island_id, good in sorted({(i, g) for i, g, _ in groups}):
        island = world.islands[island_id]
        buys = groups.get((island_id, good, BUY), [])
        sells = groups.get((island_id, good, SELL), [])
        if buys and sells:
            # 売りながら買う約束はしない（GT-50）。国内で足りなければ売りを、足りていれば
            # 買いを先に断る（返事の係は申し込み中の契約も「扱っている」と見るので、断らずに
            # 残すと両方が断られる）
            keep_buys = _short(island, good, config)
            dropped = sells if keep_buys else buys
            text = (
                gettext("{good}は国内で足りないため、売りません")
                if keep_buys
                else gettext("{good}は国内で足りているため、今は買いません")
            ).format(good=_name(defs, good))
            for c in dropped:
                _answer(world, island, c, turn, cancel_wait, False, text)
                answered += 1
            if keep_buys:
                sells = []
            else:
                buys = []
        for side, offers in ((BUY, buys), (SELL, sells)):
            ranks = {c["id"]: _rank(world, defs, config, island, c, side) for c in offers}
            for c in sorted(offers, key=lambda c: (ranks[c["id"]], c["id"])):
                accept, reason = _decide(world, defs, config, island, c, side, turn)
                _answer(world, island, c, turn, cancel_wait, accept, reason)
                answered += 1
    return answered


def _decide(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    c: dict[str, Any],
    side: str,
    turn: int,
) -> tuple[bool, str]:
    """受けるか（True）と、相手に見せるわけ。留守の間の決まりを先に見て、残りは返事の係の判断に任せる。"""
    from hakoniwa_core.npc import replies
    from hakoniwa_core.npc.calendar import Calendar
    from hakoniwa_core.npc.mind import Context

    good = c["good"]
    good_name = _name(defs, good)
    if c.get("indefinite"):
        return False, gettext("留守の間は、無期限の契約は結べません")
    if side == BUY:
        longest = config.get("trade.caretaker_max_turns")
        if c.get("turns") is None or c["turns"] > longest:
            text = gettext("留守の間は、{turns} ターンより長い契約は結べません")
            return False, text.format(turns=longest)
    else:
        # 売れる余りは国の倉庫の在庫を 1 年で割った分なので、それより長い売りは在庫より多くを
        # 約束する
        longest = min(config.get("trade.caretaker_max_turns"), replies.SPARE_SPREAD)
        if c.get("turns") is None or c["turns"] > longest:
            text = gettext("留守の間は、{turns} ターンより長い売りの契約は結べません")
            return False, text.format(turns=longest)
    if c["currency"] != island.id:
        # 為替の動きを見て決め直す人がいないので、払いも受け取りも自国の通貨にする
        text = gettext("留守の間は、{currency}建ての契約だけを結びます")
        return False, text.format(currency=island.names.get("currency", island.name))
    if _holding(world, island.id, good, side, turn):
        text = (
            gettext("{good}はもう契約で買っているため、留守の間は増やしません")
            if side == BUY
            else gettext("{good}はもう契約で売っているため、留守の間は増やしません")
        )
        return False, text.format(good=good_name)
    if _offered(world, island.id, good, side):
        text = (
            gettext(
                "{good}は前に出した買いの申し込みの返事を待っているため、留守の間は増やしません"
            )
            if side == BUY
            else gettext(
                "{good}は前に出した売りの申し込みの返事を待っているため、留守の間は増やしません"
            )
        )
        return False, text.format(good=good_name)
    if unit_weight(defs, good) > 0 and port_of(island, config) is None:
        if not lighters(island, config):
            return False, gettext("港がないため、船で運ぶ品の契約は結べません")
    if side == SELL and defs.goods.get(good, {}).get("food") and _food_short(island, defs, config):
        return False, gettext("国内の食べ物が足りないため、食べ物は売れません")
    memory = {"grudges": _grudges(world, island.id, turn), "countered": {}}
    ctx = Context(world, defs, config, Calendar(turn), frozenset({island.id}), {island.id: memory})
    terms = replies.terms_of(c, island.id, config)
    # 返事の係の予算の線は 1 つの契約ごとなので、留守の間は結んでいる買いの払いと合わせた残りを
    # 線にする（断るときに返す「量は予算に合わせて」も、この残りで決まる。ネオンの見直し #9497）
    budget = None
    if side == BUY:
        budget = max(0, _budget(island, config) - _payments(world, island, turn))
    verdict = replies.judge(
        ctx, island, terms, memory, counter=False, caretaker=True, budget=budget
    )
    return verdict.answer == replies.ACCEPT, verdict.reason


def _answer(
    world: WorldState,
    island: IslandState,
    c: dict[str, Any],
    turn: int,
    cancel_wait: int,
    accept: bool,
    reason: str,
) -> None:
    """受けるか断るかを契約に書き、わけを添え書きで相手に見せ、返事をした島の印を残す。"""
    if accept:
        failed = contracts.accept(world, island, c, turn)
        if failed is not None:  # 起きないはず（申し込み中で、こちらが受ける側の契約だけを見ている）
            return
    else:
        contracts.cancel(world, island, c, turn, cancel_wait)
    c["caretaker"] = island.id
    note = gettext("（留守を預かる政府）{reason}").format(reason=reason)
    contracts.add_note(world, c, island, turn, note)


def _rank(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    island: IslandState,
    c: dict[str, Any],
    side: str,
) -> int:
    """申し込みの単価を自国の通貨にした値（小さいほどよい: 買いは安い順、売りは高い順）。売り手が
    運ぶ申し込みは、運賃の目安を引いて比べる（SH-06）。"""
    from hakoniwa_core.npc import replies

    own = replies.own_price(c["price"], replies.rate_in_own(world, island, c["currency"]))
    terms = replies.terms_of(c, island.id, config)
    own -= replies.freight_in(world, defs, config, island, terms)
    return own if side == BUY else -own


def _holding(world: WorldState, island_id: int, good: str, side: str, turn: int) -> bool:
    """同じ品を同じ向きで、次のターンにも効いている契約があるか（このターンに受けて次のターンから効く
    物も含む）。受けた契約は次のターンから効くので、このターンで終わる契約は数えない（終わる契約の
    最後のターンに届いた続きの申し込みを受けられるように。ネオンの見直し #9497）。物の援助（値段 0
    の片道の契約）は数えない（相手が小さな援助を送るだけで、買いを止められないように）。"""
    key = "buyer" if side == BUY else "seller"
    return any(
        c[key] == island_id
        and c["good"] == good
        and not c.get("aid")
        and contracts.next_turn_terms(world, c, turn) is not None
        for c in contracts.contracts(world)
    )


def _offered(world: WorldState, island_id: int, good: str, side: str) -> bool:
    """休止の前などに自分が出した、同じ品・同じ向きの申し込みが返事待ちで残っているか（相手が後で
    受けると、同じ品の契約が 2 つになる）。"""
    key = "buyer" if side == BUY else "seller"
    return any(
        c[key] == island_id
        and c["proposer"] == island_id
        and c["good"] == good
        and c["state"] == contracts.PROPOSED
        for c in contracts.contracts(world)
    )


def _payments(world: WorldState, island: IslandState, turn: int) -> int:
    """次のターンにも効いている買いの契約の 1 か月の払いの合計（自国の通貨。今のレートで直す。物の
    援助は 0）。このターンで終わる契約は、受ける契約と払いが重ならないので数えない（_holding と
    同じ）。"""
    from hakoniwa_core.npc import replies

    total = 0
    for c in contracts.contracts(world):
        if c["buyer"] != island.id or c.get("aid"):
            continue
        terms = contracts.next_turn_terms(world, c, turn)  # このターンに受けた条件の変更も当てる
        if terms is None:
            continue
        rate = replies.rate_in_own(world, island, terms["currency"])
        total += money_of(replies.own_price(terms["price"], rate), terms["qty"])
    return total


def _budget(island: IslandState, config: GameConfig) -> int:
    """留守の政府が契約の払いに使える 1 か月の額: 前のターンの政府の支出（利払いと、契約の払いを
    含む貿易の払いを除く。払いが枠を育てないように）の 2 割。国の借金の返す力の比が財政再建の線に
    当たる間は 1 割（返事の係の線 GT-50。財政再建の判定が読む統計は月の終わりに作るので、ここでは
    国の借金の記録から返す力の比を出す。失業の多い間に財政再建を休む決まりは見ず、厳しい側に倒す）。"""
    from hakoniwa_core import autoplan
    from hakoniwa_core.economy import debt
    from hakoniwa_core.npc import replies

    base = sum(v for k, v in island.economy.spending.items() if k not in ("bonds", TRADE_ITEM))
    tight = False
    if config.get("autoplan.fiscal_consolidation"):
        burden = debt.burden(island)
        tight = burden >= autoplan.FISCAL_LIMIT or (
            burden >= autoplan.CONSOLIDATION_WATCH and autoplan._debt_rising(island)
        )
    share = replies.BUDGET_SHARE_TIGHT if tight else replies.BUDGET_SHARE
    return int(base * share)


def _short(island: IslandState, good: str, config: GameConfig) -> bool:
    """そのターンの島の市場で、品 good の買い注文の 1 割以上が満たされなかったか（返事の係と
    同じ線）。"""
    from hakoniwa_core.npc import replies

    short, demand = replies.shortfall(island, good, config)
    return short > 0 and short >= demand * replies.SHORT_SHARE


def _food_short(island: IslandState, defs: Defs, config: GameConfig) -> bool:
    """そのターンの島の市場で、食べ物の買い注文の 1 割以上が満たされなかったか（食べ物の充足の統計は
    月の終わりに作るので、貿易の段では市場の記録で見る）。"""
    from hakoniwa_core.npc import replies
    from hakoniwa_core.trade.traders import unmet_of

    short = demand = 0
    for r in island.markets:
        if defs.goods.get(r.good, {}).get("food"):
            short += unmet_of(config, r)
            demand += r.demand
    return short > 0 and short >= demand * replies.SHORT_SHARE


def _grudges(world: WorldState, island_id: int, turn: int) -> dict[str, list[int]]:
    """相手の約束破り（相手のせいの契約の不足・期間の途中の解約）を、残っている契約の記録から
    数える。留守の政府は覚えを持たないので、不足は契約ごとに直近の 1 つ（返事の係の 1 年に
    1 度と同じ重み）、解約は解約した国を残した契約ごとに 1 つ。相手の条約の違反は返事の係の
    判断が別に数える。"""
    from hakoniwa_core.npc import replies

    out: dict[str, list[int]] = {}
    for c in contracts.contracts(world):
        if island_id not in (c["seller"], c["buyer"]):
            continue
        partner = c["buyer"] if c["seller"] == island_id else c["seller"]
        if c.get("cancelled_by") == partner:
            out.setdefault(str(partner), []).append(c.get("end") or turn)
        short_turn = c.get("short_turn")  # 直近の不足のターン（後のターンに届いても残る）
        if (
            short_turn is not None
            and turn - short_turn < replies.GRUDGE_TURNS
            and contracts.fault_of(c) == partner
        ):
            out.setdefault(str(partner), []).append(short_turn)
    return out


def _name(defs: Defs, good: str) -> str:
    return defs.name("goods", good)
