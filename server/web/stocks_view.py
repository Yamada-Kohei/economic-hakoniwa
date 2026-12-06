"""株式市場の画面と API の中身（設計書 16 SM-23・24）。

ブラウザ版の画面（/islands/<id>/stocks/）・JSON API（/api/islands/<id>/stocks）・MCP の道具
（report の page=stocks）が同じ中身を使う。Steam 版の「経済」の窓のタブも同じ JSON を読む。

株式市場は公開の市場なので、指数・銘柄の表・株主の内訳はだれにでも見せる。持ち主にだけ、取引所の
命令（国営の取引所を開く・民間の取引所を許す）を出せるかとそのわけ（policy）を足す。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core.economy import GENERAL, shares
from hakoniwa_core.economy import companies as co
from hakoniwa_core.economy import stocks as core
from hakoniwa_core.naming import facility_name
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import IslandState
from server.game import get_game
from server.web import display
from server.world import models as m
from server.world.repository import load_island

# 画面と API に出す統計（この順。直近の統計にあるものだけ）
STATS = [
    "stocks.index",
    "stocks.listed",
    "stocks.market_cap",
    "stocks.turnover",
    "stocks.volume",
    "stocks.raised",
    "stocks.fees",
]
CHART_NAMES = {
    "index": "stocks.index",
    "market_cap": "stocks.market_cap",
    "turnover": "stocks.turnover,stocks.raised",
    "holders": "stocks.held.*",
}

# 株主の内訳の名前（hakoniwa_core.economy.stocks.HOLDER_GROUPS の順）
HOLDER_NAMES = {
    "owners": gettext_lazy("資本家階級"),
    "engineers": gettext_lazy("技術者"),
    GENERAL: gettext_lazy("労働者階級"),
    "jobless": gettext_lazy("失業者"),
    core.HOLDER_FIRMS: gettext_lazy("企業"),
    core.HOLDER_BANKS: gettext_lazy("銀行（担保で取った株）"),
    core.HOLDER_GOV: gettext_lazy("政府"),
    core.HOLDER_FOREIGN: gettext_lazy("外国"),
}

# 民間の取引所がまだ開かないわけ（hakoniwa_core.economy.stocks.entry_block の答え）
BLOCK_TEXTS = {
    "regime": gettext_lazy("計画経済の島には証券取引所は開きません。"),
    "license": gettext_lazy(
        "混合経済では、民間の証券取引所は許可制です。政府が許すか、国営の取引所を開くと始まります。"
    ),
    "closed_recently": gettext_lazy(
        "前の取引所が閉じたばかりです。しばらくは民間の取引所は開きません。"
    ),
    "no_owners": gettext_lazy("出資する資本家階級がいません。"),
    "few_firms": gettext_lazy(
        "上場の条件（実績・黒字・大きさ）を満たす民営の企業がまだ足りません。"
    ),
    "no_office": gettext_lazy(
        "取引所を置く場所がありません（首都の近くに空いたオフィス街か、区画のない平地が要ります）。"
    ),
    "owners_short": gettext_lazy("資本家階級の預金が、取引所の運転資金に足りません。"),
}


def _percent(part: float, whole: float) -> float | None:
    return round(part * 100 / whole, 2) if whole > 0 else None


def _holders(values: dict[str, int], currency: str) -> list[dict[str, Any]]:
    """株主の内訳（時価）の行。持ち分のない分け方は出さない。"""
    total = sum(values.values())
    return [
        {
            "key": key,
            "name": str(HOLDER_NAMES[key]),
            "value": value,
            "value_text": display.money_text(value, currency),
            "share": _percent(value, total),
        }
        for key, value in values.items()
        if value > 0
    ]


def _exchange(state: IslandState, turn: int) -> dict[str, Any]:
    """証券取引所の様子。ないときは、民間の取引所がまだ開かないわけ。"""
    game = get_game()
    defs, config = game.defs, game.config
    f = core.exchange(state, config)
    if f is None:
        block = core.entry_block(state, defs, config, turn)
        return {
            "exists": False,
            "open": False,
            "block": block,
            "block_text": str(BLOCK_TEXTS.get(block or "", "")),
        }
    return {
        "exists": True,
        "open": core.exchange_open(state, defs, config, turn),
        "x": f.x,
        "y": f.y,
        "name": facility_name(defs, config, state, f),
        "owner": f.owner,
        "owner_name": display.message(f"owner_{f.owner}"),
        "workers": f.workers,
    }


def _offering(state: IslandState, number: int, rec: dict[str, Any], currency: str) -> dict | None:
    offer = rec.get(core.OFFERING)
    if offer is None:
        return None
    defs = get_game().defs
    kind = offer.get("kind", "")
    return {
        "firm": number,
        "name": co.display_name(state, defs, number),
        "amount": offer["amount"],
        "amount_text": display.money_text(offer["amount"], currency),
        "facility": kind,
        "facility_name": (
            defs.name("facilities", kind, display.defs_lang(defs))
            if kind in defs.facilities
            else ""
        ),
        "turn": offer["turn"],
        "listed": shares.is_listed(rec),
    }


def _firm(
    state: IslandState, number: int, rec: dict[str, Any], worth: int, currency: str
) -> dict[str, Any]:
    """上場企業 1 社の行（現実の株式欄と同じ言葉: 値段・前の月からの上げ下げ・時価総額・PER・
    PBR・配当の利回り・売り買い）。"""
    defs = get_game().defs
    price = rec.get(core.PRICE, 0)
    issued = shares.issued(rec)
    cap = price * issued
    chart = list(rec.get(core.CHART, []))
    before = chart[-2] if len(chart) >= 2 else None
    earnings = core.annual_earnings(rec)
    volume = rec.get(core.VOLUME, 0)
    register = shares.register(rec)
    groups: dict[str, int] = {}
    for holder, count in register.items():
        key = core.holder_group(holder)
        groups[key] = groups.get(key, 0) + count
    return {
        "firm": number,
        "name": co.display_name(state, defs, number),
        "listed_turn": rec.get(shares.LISTED),
        "price": price,
        "price_text": display.money_text(price, currency),
        # 前の月からの上げ下げ（%。取引所が動いた前の月の値段がなければ None）
        "change": round((price - before) * 100 / before, 2) if before else None,
        "issued": issued,
        "market_cap": cap,
        "market_cap_text": display.money_text(cap, currency),
        # 株価収益率（時価総額 ÷ 直近の年の税引き後の利益。赤字なら None）
        "per": round(cap / earnings, 1) if earnings > 0 and cap > 0 else None,
        # 株価純資産倍率（時価総額 ÷ 純資産。純資産が 0 以下なら None）
        "pbr": round(cap / worth, 2) if worth > 0 and cap > 0 else None,
        # 配当の利回り（直近の月の配当を年に直した額 ÷ 時価総額。%）
        "dividend_yield": _percent(rec.get("dividend", 0) * 12, cap),
        "volume": volume,
        "turnover": volume * price,
        "turnover_text": display.money_text(volume * price, currency),
        "chart": chart,
        "holders": [
            {
                "key": key,
                "name": str(HOLDER_NAMES[key]),
                "shares": groups[key],
                "share": _percent(groups[key], issued),
            }
            for key in core.HOLDER_GROUPS
            if groups.get(key)
        ],
        # 株を持つ企業の名前（共同出資でできた子会社など。SM-17）
        "holder_firms": [
            {
                "firm": co.number_of(holder),
                "name": co.display_name(state, defs, co.number_of(holder)),
                "shares": count,
                "share": _percent(count, issued),
            }
            for holder, count in sorted(register.items())
            if co.is_firm(holder) and co.record(state, co.number_of(holder)) is not None
        ],
        "offering": _offering(state, number, rec, currency),
    }


def _order(state: IslandState, kind: str) -> dict[str, Any]:
    """命令 kind をいま出せるかと、出せないわけ。"""
    game = get_game()
    result = check_order(game.defs, game.registry, state, kind, {})
    return {
        "ok": result.ok,
        "reason": None if result.ok else display.message(result.reason, **(result.args or {})),
    }


def _policy(state: IslandState, currency: str) -> dict[str, Any]:
    """持ち主に出す、取引所の命令の様子。"""
    game = get_game()
    return {
        # 国営の取引所を開く命令（open_stock_exchange）と、国が出資する運転資金
        "open": _order(state, "open_stock_exchange"),
        "capital_text": display.money_text(
            core.exchange_capital(state, game.defs, game.config), currency
        ),
        # 混合経済で民間の取引所を許す命令（grant_exchange_license）と、いま許しているか
        "license": _order(state, "grant_exchange_license"),
        "licensed": bool(state.economy.finance.get(core.STATE, {}).get(core.LICENSE)),
    }


def stocks_data(island: m.Island, mine: bool, currency: str) -> dict[str, Any]:
    """株式市場の API の中身。株式市場のない世界（切り替えが切）は enabled が偽で、ほかは空。"""
    game = get_game()
    config = game.config
    turn, stats = display.latest_stats(island)
    data: dict[str, Any] = {
        "island": island.id,
        "mine": mine,
        "turn": turn,
        "currency": currency,
        "enabled": core.enabled(config),
        "has_economy": bool((island.economy or {}).get("started") is not None),
    }
    if not data["enabled"] or not data["has_economy"]:
        return data
    from server.web import reports  # 画面の統計の名前と単位（循環を避けてここで読む）

    state = load_island(island)
    now = island.world.turn
    names = [n for n in STATS if n in stats]
    listed = core.listed(state)
    worths = co.net_worths(state) if listed else {}
    firms = [
        _firm(state, n, state.economy.firms[str(n)], worths.get(n, 0), currency) for n in listed
    ]
    cap = sum(row["market_cap"] for row in firms)
    gdp = stats.get("gdp", 0) * 12
    index = stats.get("stocks.index", 0)
    offerings = [
        offer
        for key, rec in sorted(state.economy.firms.items(), key=lambda kv: int(kv[0]))
        if (offer := _offering(state, int(key), rec, currency)) is not None
    ]
    data.update(
        exchange=_exchange(state, now),
        index=index,
        market_cap=cap,
        market_cap_text=display.money_text(cap, currency),
        cap_to_gdp=_percent(cap, gdp),  # 時価総額 ÷ 年の GDP（%）
        stats={n: stats[n] for n in names},
        labels={n: reports.stat_label(n)[0] for n in names},
        units={n: reports.unit_of(reports.stat_label(n)[1]) for n in names},
        holders=_holders(core.holder_values(state), currency),
        firms=firms,
        offerings=offerings,
        # 上場の条件を満たす、まだ上場していない企業の数
        candidates=len(core.candidates(state, config, now)),
        charts={**CHART_NAMES, "holders": _held_names(island)},
    )
    if mine:
        data["policy"] = _policy(state, currency)
    return data


def _held_names(island: m.Island) -> str:
    """持ち高のグラフに出す統計の名前。1 度でも株を持った持ち手だけにする（持ったことのない持ち手の
    0 の線を並べない）。まだだれも持っていなければ全部。"""
    held = set(
        m.StatRecord.objects.filter(
            island=island, name__startswith="stocks.held.", value__gt=0
        ).values_list("name", flat=True)
    )
    names = [f"stocks.held.{key}" for key in core.HOLDER_GROUPS if f"stocks.held.{key}" in held]
    return ",".join(names) or CHART_NAMES["holders"]


def brief(island: m.Island, stats: dict[str, float]) -> dict[str, Any] | None:
    """国の要約に出す株式市場の行（指数・上場企業の数・時価総額・売買の額）。株式市場のない世界と、
    まだ 1 社も上場していない島は None。"""
    if not core.enabled(get_game().config) or not stats.get("stocks.listed"):
        return None
    currency = (island.names or {}).get("currency_symbol", "")
    return {
        "index": stats.get("stocks.index", 0),
        "listed": int(stats["stocks.listed"]),
        "market_cap": display.money_text(stats.get("stocks.market_cap", 0), currency),
        "turnover": display.money_text(stats.get("stocks.turnover", 0), currency),
        "open": bool(stats.get("stocks.open")),
        "note": gettext("くわしくは report の page=stocks（銘柄ごとの値段と株主）"),
    }
