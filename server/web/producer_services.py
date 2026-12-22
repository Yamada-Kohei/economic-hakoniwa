"""企業向けサービス（生産者サービス。設計書 17）の、施設の欄に足す中身。

地図のマスの窓・施設のページ・JSON API・MCP の道具が、ここで作る同じ数と文を出す。計算はせず、
市場の段と決算の段が施設に残した数（hakoniwa_core/economy/producer_services.py の UPKEEP と、
売れ行き sales・定価 ask）だけを読む。切り替え producer_services.enabled が切の世界では何も
出さない。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import producer_services as core
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState
from hakoniwa_core.units import quantity_text
from server.game import get_game
from server.web import display


def facility_info(island: IslandState, f: Facility, currency: str) -> dict[str, Any]:
    """施設 f の欄に足す分（持ち主だけに出す）: 設備の保守（upkeep）か、事業所の売れ行き（office）。
    切の世界と、どちらも関係のない施設は {}。"""
    config = get_game().config
    if not core.enabled(config) or not f.built:
        return {}
    if core.is_office(config, f.kind):
        return {"office": _office(island, f, currency)}
    note = f.economy.get(core.UPKEEP)
    if not note or note["need"] <= 0:
        return {}
    return {"upkeep": _upkeep(island, f, note, currency)}


def island_info(stats: dict[str, float], currency: str) -> dict[str, Any] | None:
    """施設の一覧の画面に出す、国全体の直近のターンの設備の保守（持ち主だけに出す）。切の世界と、
    まだ統計のない国は None。"""
    if "upkeep.hours" not in stats:
        return None
    good = _good()
    hours, unused = (
        display.shown(good, stats.get(name, 0))
        for name in ("upkeep.hours", "producer_services.unused")
    )
    paid, spared = (
        display.money_text(stats.get(name, 0), currency)
        for name in ("upkeep.paid", "upkeep.spared")
    )
    share = stats.get("upkeep.share", 0)
    if hours > 0:
        text = gettext(
            "設備の保守（企業向けサービス）: 国全体で {hours}を {paid} で買い、設備の傷みを {pct}% "
            "減らしました（防いだ分 {spared}）。"
        ).format(hours=_text(hours), paid=paid, pct=f"{share * 100:.1f}", spared=spared)
    else:
        text = gettext("設備の保守（企業向けサービス）: このターンはどの施設も買っていません。")
    if unused > 0:
        text += gettext("売れ残った手間は {unused}です。").format(unused=_text(unused))
    return {
        "hours": hours,
        "unit": _unit(),
        "paid": paid,
        "share": share,
        "spared": spared,
        "unused": unused,
        "text": text,
    }


def _upkeep(island: IslandState, f: Facility, note: dict[str, int], currency: str) -> dict:
    """直近のターンの設備の保守。need は全部の手間、asked は料金に見合うので頼みたかった手間、
    unpaid はお金が足りず頼めなかった手間、hours は買えた手間（人月）、share は減った傷みの割合
    （0〜1）。text は買わなかったわけも入れた文。"""
    need, asked, unpaid, hours = (note[k] for k in ("need", "asked", "unpaid", "hours"))
    paid, spared = (display.money_text(note[k], currency) for k in ("paid", "spared"))
    share = note["share"] / fac.FULL
    if hours > 0:
        text = gettext(
            "要る手間 {need}のうち {hours}を {paid} で買い、設備の傷みを {pct}% "
            "減らしました（防いだ分 {spared}）。"
        ).format(
            need=_hours(need),
            hours=_hours(hours),
            paid=paid,
            pct=f"{share * 100:.1f}",
            spared=spared,
        )
    else:
        text = gettext("要る手間 {need}を買っていません。").format(need=_hours(need))
    if f.owner == OWNER_PRIVATE:
        broke = gettext("手元のお金が足りない（{hours}）")
    else:
        broke = gettext("公共事業費が足りない（{hours}）")
    if _has_office(island):
        missing = gettext("サービス事業所の人月が足りない（{hours}）")
    else:
        missing = gettext("島にサービス事業所がない（{hours}）")
    reasons = [
        reason.format(hours=_hours(qty))
        for qty, reason in (
            (need - asked, gettext("浮く直し代より料金が高い（{hours}）")),
            (unpaid, broke),
            (asked - unpaid - hours, missing),
        )
        if display.amount(qty, _good()) > 0  # 見せる桁で 0 になる端数は書かない
    ]
    if reasons:
        text += gettext("買わなかったわけ: {reasons}。").format(reasons=gettext("・").join(reasons))
    return {
        "need": display.amount(need, _good()),
        "asked": display.amount(asked, _good()),
        "unpaid": display.amount(unpaid, _good()),
        "hours": display.amount(hours, _good()),
        "unit": _unit(),
        "paid": paid,
        "share": share,
        "spared": spared,
        "text": text,
    }


def _office(island: IslandState, f: Facility, currency: str) -> dict[str, Any]:
    """事業所の直近のターンの料金（1 人月。市場の値段）と、売りに出した手間・売れた手間（人月）。
    この事業所の定価が市場の値段と違うときだけ、list_price も出す（公定価格の島では出さない）。"""
    good = _good()
    offered, sold = (f.economy.get("sales", {}).get(good) or [0, 0])[:2]
    price = island.economy.prices.get(good, 0)
    own = 0 if good in planning.official(island) else f.economy.get("ask", {}).get(good, 0)
    out = {
        "price": display.price_text(good, price, currency),
        "offered": display.amount(offered, good),
        "sold": display.amount(sold, good),
        "unit": _unit(),
    }
    if offered <= 0:
        return {**out, "text": gettext("このターンは売りに出した手間がありません。")}
    text = gettext("料金は 1 {unit} {price}。売りに出した {offered}のうち {sold}が売れました。")
    if own and own != price:
        out["list_price"] = display.price_text(good, own, currency)
        text = gettext(
            "料金は 1 {unit} {price}（この事業所の定価は {own}）。"
            "売りに出した {offered}のうち {sold}が売れました。"
        )
    out["text"] = text.format(
        unit=_unit(),
        price=out["price"],
        own=out.get("list_price"),
        offered=_hours(offered),
        sold=_hours(sold),
    )
    return out


def _has_office(island: IslandState) -> bool:
    config = get_game().config
    return any(core.is_office(config, f.kind) and f.built for f in island.facilities)


def _good() -> str:
    return core.settings(get_game().config)["good"]


def _unit() -> str:
    defs = get_game().defs
    return defs.unit_name(_good(), display.defs_lang(defs))


def _hours(milli: int) -> str:
    return _text(display.amount(milli, _good()))


def _text(hours: float) -> str:
    return f"{quantity_text(hours)} {_unit()}"
