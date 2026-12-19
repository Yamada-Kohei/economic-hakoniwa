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
まで売る）。その前に留守の間の決まりを見る: 無期限と長い契約は受けない、同じ品・同じ向きの
契約は 1 つまで（同じターンに重なれば単価のよい 1 つ）、売りと買いが重なれば国内の様子に
合わない向きを断る、港のない国は船で運ぶ品を受けない、国内の食べ物が足りない間は食べ物を
売らない。返事の係が見る統計（食べ物の充足・財政再建）は月の終わりに作るので、貿易の段では
その月の島の市場の記録で見る。

測りの世界にはどちらの印もないので、ここは何もしない。一人用（Steam 版）は持ち主のいない島
を NPC ユーザーが動かすので、サーバーが印を付けない（設定 ``HAKONIWA_CARETAKER_UNOWNED``）。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.diplomacy import is_inactive
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import contracts, lighters, port_of, unit_weight

UNATTENDED = "unattended"  # 島の ext: 持ち主のいない島の印（サーバーが読むときに付ける。FX-100）
BUY = "buy"
SELL = "sell"


def runs(island: IslandState) -> bool:
    """留守を預かる政府が契約の申し込みに返事をする島か（休止中か、持ち主のいない島）。"""
    return is_inactive(island) or bool(island.ext.get(UNATTENDED))


def reply(world: WorldState, defs: Defs, config: GameConfig, turn: int, cancel_wait: int) -> int:
    """留守を預かる政府の島に届いている契約の申し込みに、受けるか断るかで答える。答えた数を返す。

    島の順番によらないよう、全島の契約の命令を済ませた後に呼ぶ。島・品・向きの組ごとに、自国の通貨に
    した単価のよい順（買いは安い順、売りは高い順。同じなら番号の順）に見る。"""
    if not config.get("trade.caretaker_contracts"):
        return 0
    groups: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
    for c in contracts.contracts(world):
        if c["state"] != contracts.PROPOSED:
            continue
        island_id = c["buyer"] if c["proposer"] == c["seller"] else c["seller"]
        island = world.islands.get(island_id)
        if island is None or not island.has_economy or not runs(island):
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
            keep_buys = _short(island, good)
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
            for c in sorted(offers, key=lambda c: (_rank(world, island, c, side), c["id"])):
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
    longest = config.get("trade.caretaker_max_turns")
    if c.get("turns") is None or c["turns"] > longest:
        return False, gettext("留守の間は、{turns} ターンより長い契約は結べません").format(
            turns=longest
        )
    if _holding(world, island.id, good, side):
        text = (
            gettext("{good}はもう契約で買っているため、留守の間は増やしません")
            if side == BUY
            else gettext("{good}はもう契約で売っているため、留守の間は増やしません")
        )
        return False, text.format(good=good_name)
    if unit_weight(defs, good) > 0 and port_of(island, config) is None:
        if not lighters(island, config):
            return False, gettext("港がないため、船で運ぶ品の契約は結べません")
    if side == SELL and defs.goods.get(good, {}).get("food") and _food_short(island, defs):
        return False, gettext("国内の食べ物が足りないため、食べ物は売れません")
    memory = {"grudges": _grudges(world, island.id, turn), "countered": {}}
    ctx = Context(world, defs, config, Calendar(turn), frozenset({island.id}), {island.id: memory})
    verdict = replies.judge(ctx, island, replies.terms_of(c, island.id), memory, counter=False)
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


def _rank(world: WorldState, island: IslandState, c: dict[str, Any], side: str) -> int:
    """申し込みの単価を自国の通貨にした値（小さいほどよい: 買いは安い順、売りは高い順）。"""
    from hakoniwa_core.npc import replies

    own = replies.own_price(c["price"], replies.rate_in_own(world, island, c["currency"]))
    return own if side == BUY else -own


def _holding(world: WorldState, island_id: int, good: str, side: str) -> bool:
    """同じ品を同じ向きで結んでいる契約があるか（このターンに受けて次のターンから効く物も含む）。"""
    key = "buyer" if side == BUY else "seller"
    return any(
        c[key] == island_id and c["good"] == good and c["state"] == contracts.ACTIVE
        for c in contracts.contracts(world)
    )


def _short(island: IslandState, good: str) -> bool:
    """そのターンの島の市場で、品 good の買い注文の 1 割以上が満たされなかったか（返事の係と
    同じ線）。"""
    from hakoniwa_core.npc import replies

    short, demand = replies.shortfall(island, good)
    return short > 0 and short >= demand * replies.SHORT_SHARE


def _food_short(island: IslandState, defs: Defs) -> bool:
    """そのターンの島の市場で、食べ物の買い注文の 1 割以上が満たされなかったか（食べ物の充足の統計は
    月の終わりに作るので、貿易の段では市場の記録で見る）。"""
    from hakoniwa_core.npc import replies

    short = demand = 0
    for r in island.markets:
        if defs.goods.get(r.good, {}).get("food"):
            short += max(0, r.demand - r.volume)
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
        short_turn = c.get("short_turn")
        if (
            short_turn is not None
            and c.get("short", 0) > 0
            and turn - short_turn < replies.GRUDGE_TURNS
            and replies.fault_of(c) == partner
        ):
            out.setdefault(str(partner), []).append(short_turn)
    return out


def _name(defs: Defs, good: str) -> str:
    return defs.name("goods", good)
