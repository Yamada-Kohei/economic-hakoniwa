"""家計のページ（W-346・UI-120。持ち主だけ）: 家計の使う額の予定と、品目ごとに注文に取り置いた額・
使った額・指値の範囲・買えなかったわけ。

計算の記録（統計 households.*。記録だけで計算には使わない）と、市場の記録の買い手の別「家計」を読む
だけで、計算は変えない。家計は所得と財産から使う額の予定を決め、電気・小売りの代金・品物とサービスに
分けて使う。品物とサービスは品目ごとに「量 × 指値」のお金を取り置いて注文し、約定した分だけ払う
（運賃と消費税を含む）。使わなかった取り置き（買えなかった分と、指値より安く買えた分）は、そのターンの
うちにほかの品目には回さず預金に戻る（小売りだけは、店で買えなかった分を直売・屋台で買う）。住宅の
資材は使う額の予定の外（財産の一部と住宅ローン）で買うので、品目の表には入れず、別の行に出す。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core.economy import retail
from hakoniwa_core.modules.market import (
    GROUP_HOUSEHOLD,
    HOUSEHOLDS_BUDGET,
    HOUSEHOLDS_HOUSING,
    HOUSEHOLDS_LIMIT_HIGH,
    HOUSEHOLDS_LIMIT_LOW,
    HOUSEHOLDS_PLANNED,
    HOUSEHOLDS_POWER,
    HOUSEHOLDS_RESERVED,
    HOUSEHOLDS_SPENT,
)
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import display
from server.world import models as m


def _by_good(stats: dict[str, float], prefix: str) -> dict[str, int]:
    return {k.removeprefix(prefix): int(v) for k, v in stats.items() if k.startswith(prefix)}


def _limits(good: str, stats: dict[str, float], currency: str) -> str:
    """家計の買い注文の指値の範囲（買えなかった分があった品目だけ記録がある）。"""
    low = stats.get(HOUSEHOLDS_LIMIT_LOW + good)
    high = stats.get(HOUSEHOLDS_LIMIT_HIGH + good)
    if low is None or high is None:
        return ""
    low_text = display.price_text(good, low, currency)
    high_text = display.price_text(good, high, currency)
    if low_text == high_text:
        return low_text
    return gettext("{low}〜{high}").format(low=low_text, high=high_text)


def _quantities(good: str, record: MarketRecord | None) -> dict[str, Any]:
    """市場の記録の買い手の別「家計」の、買い注文・買えた量・買えなかった量とその分け（品物が
    足りなかった・指値が届かなかった）と、売りが足りずに注文に出さなかった量。記録の無い欄と、
    それを残す前の記録は None。"""
    out: dict[str, Any] = dict.fromkeys(
        ("ordered", "bought", "unfilled", "short", "below", "unordered")
    )
    group = (record.buyers or {}).get(GROUP_HOUSEHOLD) if record is not None else None
    if not group:
        return out
    ordered, bought = group[0], group[1]
    unfilled = max(0, ordered - bought)
    out.update(
        ordered=display.amount(ordered, good),
        bought=display.amount(bought, good),
        unfilled=display.amount(unfilled, good),
    )
    if len(group) > 2:
        short = min(unfilled, max(0, group[2]))
        out["short"] = display.amount(short, good)
        out["below"] = display.amount(unfilled - short, good)
    if len(group) > 3:
        out["unordered"] = display.amount(group[3], good)
    return out


def _left_out(record: MarketRecord) -> bool:
    """家計が、売りが足りずに注文に出さなかった量があるか（W-374）。"""
    group = (record.buyers or {}).get(GROUP_HOUSEHOLD) or []
    return len(group) > 3 and group[3] > 0


def households_view(
    island: m.Island, turn: int | None, stats: dict[str, float], currency: str
) -> dict[str, Any]:
    """家計のページの中身。記録がまだないターン（この記録を足す前の統計）は rows も summary も
    空。"""
    game = get_game()
    defs, config = game.defs, game.config
    lang = display.defs_lang(defs)
    retail_good = retail.good_of(config)
    reserved = _by_good(stats, HOUSEHOLDS_RESERVED)
    spent = _by_good(stats, HOUSEHOLDS_SPENT)
    records: dict[str, MarketRecord] = {}
    if turn is not None:
        records = {r.good: r for r in MarketRecord.objects.filter(island=island, turn=turn)}
    # 誰も売っていない品目は、取り置きも支払いも無い。注文に出さなかった量だけの行を出す（W-374）
    left_out = {good for good, record in records.items() if _left_out(record)}
    goods = [
        g for g in display.goods_in_order(defs) if g in reserved or g in spent or g in left_out
    ]
    rows = []
    for good in goods:
        record = records.get(good)
        held, paid = reserved.get(good, 0), spent.get(good, 0)
        is_retail = good == retail_good
        rows.append(
            {
                "good": good,
                "name": defs.name("goods", good, lang),
                "unit": defs.unit_name(good, lang),
                "retail": is_retail,
                "reserved": display.money_text(held, currency),
                "spent": display.money_text(paid, currency),
                # 小売りは、店で買えなかった分の取り置きを直売・屋台の支払いに回す（預金に戻すのは
                # その残りで、品目ごとには分けられない）
                "returned": None
                if is_retail
                else display.money_text(max(0, held - paid), currency),
                "price": display.price_text(good, record.price, currency) if record else "",
                "limits": _limits(good, stats, currency),
                **_quantities(good, record),
            }
        )
    if HOUSEHOLDS_PLANNED not in stats and not rows:
        return {"summary": [], "rows": []}
    planned = int(stats.get(HOUSEHOLDS_PLANNED, 0))
    power = int(stats.get(HOUSEHOLDS_POWER, 0))
    housing = int(stats.get(HOUSEHOLDS_HOUSING, 0))
    retail_paid = spent.get(retail_good, 0)
    goods_held = sum(v for g, v in reserved.items() if g != retail_good)
    goods_paid = sum(v for g, v in spent.items() if g != retail_good)
    returned = sum(
        max(0, reserved.get(g, 0) - spent.get(g, 0)) for g in reserved if g != retail_good
    )
    left = planned - power - retail_paid - goods_paid

    def line(label: str, amount: int, note: str = "", level: int = 0, total: bool = False):
        return {
            "label": label,
            "text": display.money_text(amount, currency),
            "note": note,
            "level": level,
            "total": total,
        }

    summary = [
        line(
            gettext("使う額の予定"),
            planned,
            gettext("所得と財産から決めた、このターンに使うつもりの額"),
        ),
        line(gettext("電気に払った額"), power, level=1),
        line(
            gettext("小売りの代金に払った額"),
            retail_paid,
            gettext("店と直売・屋台に払った額"),
            level=1,
        ),
        line(
            gettext("品物とサービスの予算"),
            int(stats.get(HOUSEHOLDS_BUDGET, 0)),
            gettext(
                "予定から、電気に払った額と、小売りの代金の見込みの取り分け（前のターンまでに"
                "小売りに払った割合で見込んだ額で、上の小売りに払った額とは違う）を除き、支え合いで"
                "受け取った額と食べ物のために崩した預金を足して、手元のお金までに抑えた額。品目ごとの注文は"
                "この額から決める"
            ),
            level=1,
        ),
        line(
            gettext("品物とサービスの注文に取り置いた額"),
            goods_held,
            gettext(
                "品目ごとに「量 × 指値」で取り置いた額。どの値段で約定しても払えるように指値で"
                "数えるので、予算より多くなることがある"
            ),
        ),
        line(
            gettext("品物とサービスに使った額"),
            goods_paid,
            gettext("約定した値段で払った額。運賃と消費税を含む"),
            level=1,
        ),
        line(
            gettext("使わずに預金に戻した額"),
            returned,
            gettext(
                "取り置いたのに払わなかった分（買えなかった分と、指値より安く買えた分）。"
                "そのターンのうちにほかの品目には回さない"
            ),
            level=1,
        ),
        line(
            gettext("予定より使わずに預金に残した額")
            if left >= 0
            else gettext("予定を超えて使った額（預金から）"),
            abs(left),
            gettext("使う額の予定 − 電気 − 小売りの代金 − 品物とサービスに使った額"),
            total=True,
        ),
    ]
    if housing:
        summary.append(
            line(
                gettext("住宅の資材に払った額（予定の外）"),
                housing,
                gettext("財産の一部と住宅ローンで払う手入れと床を足す資材。品目の表には入れない"),
            )
        )
    return {"summary": summary, "rows": rows}
