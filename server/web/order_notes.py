"""通るが、出しても思った通りに動かないと分かっている命令への注意（命令の確かめ・並べる時に添える）。

AI 接続の試し（2026-12-06、本人）で、港も船もない島の買い契約に check_order が何の注意もなく
ok を返し、国の穀物の備蓄が入れ替え・放出で同じ物を売る月に置いた決まった買いが、黙って
「反対の注文」で休んだ。
どちらも命令の確かめ（hakoniwa_core.orders.check_order）では断らない（前の命令で港を建てる・備蓄を
変えるなどで動くようになることがある）ので、断らずに注意の文だけを返す。
補助金の年の予算が 0 のときの補助の命令も同じ（予算の命令を後で入れれば払われる。UI-115、
server/web/subsidy_budget.py）。医療費の足りない病院の建設と建て増しも同じ（UI-145、
server/web/hospitals.py）。
契約の通貨に貿易圏の決済通貨も選べるとき（FX-112）の、今は選べない通貨も同じ（命令が見るのは
次のターンの貿易か外交の段の初めの様子なので、それまでに条約で圏に入れば通る）。
資本取引が自由でない国の、市中銀行の国債の購入停止（FX-120）も同じ（外国の国債をもともと買わない
ので、今は何も変わらないが、自由にした後で効く）。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core.trade import lighters, policy, port_of, shipping_of
from hakoniwa_core.trade import ships as trade_ships
from server.game import get_game
from server.web import carriage, display, hospitals, subsidy_budget, trade

# 契約の命令と、こちらが買い手か（None は契約を見ないと分からない）
CONTRACT_KINDS = {"propose_contract": None, "open_tender": True, "bid_tender": False}
RELEASED = "warehouse_released"  # economy.ext（modules/market の RELEASED と同じ名前）


def notes(
    island, state, kind: str, payload: dict[str, Any], queued: list[tuple[Any, Any]] | None = None
) -> list[str]:
    """命令 kind（payload は計算の単位）への注意の文（なければ空）。island は DB の島、state は
    読んだ島の状態。queued は命令の列の（種類, 中身）で、列を丸ごと置き換える送りが渡す（None なら
    待っている命令の列を読む。補助金や医療費の予算を同じ列で決めたかを見るため）。"""
    if kind in CONTRACT_KINDS or kind == "accept_contract":
        return _currency_notes(island, kind, payload) + _contract_notes(
            island, state, kind, payload
        )
    if kind in ("propose_treaty", "sign_treaty"):
        return _currency_notes(island, kind, payload)
    if kind == "set_warehouse_standing" and payload.get("kind") == "buy":
        return _standing_buy_notes(state, payload.get("good"))
    if kind in ("set_subsidy", "set_export_subsidy", "set_budget"):
        # 補助金の予算が 0 なら補助は払われない（建国のときは 0。UI-115）
        return subsidy_budget.order_notes(island, kind, payload, queued)
    if kind == "build":  # 病院の医療費
        return hospitals.order_notes(island, state, payload, queued)
    if kind == "set_bank_bond_ban" and not payload.get("lift"):
        return _bank_bond_notes(state)
    return []


def _agreed_currencies(island, kind: str, payload: dict[str, Any]) -> list[tuple[Any, int, Any]]:
    """命令が申し込むか受ける契約（条約の契約の条項も）の、（通貨, 国, 相手の国）。"""
    own, partner, ext = island.id, payload.get("partner"), island.world.ext or {}
    if kind == "propose_contract":
        return [(payload.get("currency", own), own, partner)]
    if kind == "propose_treaty":
        clauses = [c for c in payload.get("clauses") or [] if c.get("type") == "contract"]
        return [(c.get("currency", c.get("seller")), own, partner) for c in clauses]
    if kind == "accept_contract":
        return [
            (c["currency"], c["seller"], c["buyer"])
            for c in ext.get("trade", {}).get("contracts", [])
            if c["id"] == payload.get("contract")
            and c["state"] == "proposed"
            and own in (c["seller"], c["buyer"])
        ]
    if kind == "sign_treaty":
        return [
            (c["currency"], *t["parties"])
            for t in ext.get("diplomacy", {}).get("treaties", [])
            if t["id"] == payload.get("treaty") and t["state"] == "proposed" and own in t["parties"]
            for c in t["clauses"]
            if c["type"] == "contract"
        ]
    return []


def _currency_notes(island, kind: str, payload: dict[str, Any]) -> list[str]:
    """契約の通貨が、今の貿易圏の様子では選べないとき（FX-112）の注意（条約の契約の条項がいくつか
    あれば、選べない通貨を全部）。貿易圏の決済通貨を選べる切り替えが切なら出さない。"""
    if not get_game().config.get("trade.contract_bloc_currency"):
        return []
    refused = {  # 通貨の番号（並びは条項の順、重なりなし）
        currency: None
        for currency, a, b in _agreed_currencies(island, kind, payload)
        if isinstance(currency, int) and not trade.currency_allowed(island.world, currency, a, b)
    }
    if not refused:
        return []
    return [
        gettext(
            "契約の通貨（{currency}）は、今の貿易圏の様子では選べないので、このままでは命令は"
            "断られます。選べるのは、どちらかの国の通貨か、両方の国が入っている貿易圏の"
            "決済通貨です。"
        ).format(currency=gettext("・").join(display.currency_name(c) for c in refused))
    ]


def _own_ships(state, config) -> int:
    f = shipping_of(state, config)
    return trade_ships.fleet(f) if f is not None else 0


def _arranges(island, kind: str, payload: dict[str, Any]) -> bool:
    """契約の命令 kind の荷の船を、命令を出す国 island が手配するか（SH-02）。手配する側を選べない
    世界では、今までどおり、買う側にも売る側にも船がないことを知らせる。"""
    if not carriage.on():
        return True
    by_seller = payload.get("carriage") == carriage.SELLER
    if kind == "open_tender":
        return not by_seller
    if kind == "propose_contract":
        return (payload.get("side") == "sell") == by_seller
    state = trade.world_state(island.world)
    rows = state["tenders" if kind == "bid_tender" else "contracts"]
    number = payload.get("tender" if kind == "bid_tender" else "contract")
    row = next((r for r in rows if r["id"] == number), None)
    if row is None:
        return False
    if kind == "bid_tender":  # 札を入れるのは売る国
        return carriage.side_of(row) == carriage.SELLER
    return carriage.arranger_of(row) == island.id


def _no_ships_note(config) -> str:
    """船のない国が契約の荷の船を手配する時の注意（どの国の船を借りられるか、外国の船の運賃）。"""
    if not config.get("trade.foreign_carrier.enabled"):
        if carriage.on():
            return gettext(
                "この島には船がないので、相手の国や同じ貿易圏の国の空いた船を借りられないと届きま"
                "せん。"
            )
        return gettext("この島には船がないので、貿易圏や条約で空いた船を借りられないと届きません。")
    rate = f"{config.get('trade.foreign_carrier.rate'):g}"
    if carriage.on():
        return gettext(
            "この島には船がないので、相手の国や同じ貿易圏の国の空いた船を借りられなければ外国の船で"
            "運び、運賃は自分の船のおよそ {rate} 倍を契約の通貨で払います（足りないと届きません）。"
        ).format(rate=rate)
    return gettext(
        "この島には船がないので、貿易圏や条約で空いた船を借りられなければ外国の船で"
        "運び、運賃は自分の船のおよそ {rate} 倍を外貨で払います（外貨が足りないと"
        "届きません）。"
    ).format(rate=rate)


def _contract_notes(island, state, kind: str, payload: dict[str, Any]) -> list[str]:
    config = get_game().config
    out = []
    if lighters(state, config):
        out.append(_lighter_note(config, None))
    elif port_of(state, config) is None:
        out.append(
            gettext(
                "この島には動いている港がないので、契約の荷を積み下ろしできず、届きません"
                "（結んでも毎ターン届かないまま終わります）。先に港を建ててください。"
            )
        )
    elif _own_ships(state, config) <= 0 and _arranges(island, kind, payload):
        out.append(_no_ships_note(config))
    partner = payload.get("partner") if kind == "propose_contract" else None
    if isinstance(partner, int):
        from server.world import models as m
        from server.world.repository import load_island

        row = m.Island.objects.filter(pk=partner).first()
        other = load_island(row) if row is not None else None
        if other is not None and lighters(other, config):
            out.append(_lighter_note(config, row.name))
        elif other is not None and port_of(other, config) is None:
            out.append(
                gettext(
                    "相手の島（{name}）には動いている港がないので、荷を積み下ろしできず、届きません。"
                ).format(name=row.name)
            )
    return out


def _lighter_note(config, name: str | None) -> str:
    """港のない島のはしけ（trade.lighter）の注意。name は相手の島の名前（自分の島なら None）。"""
    values = {
        "capacity": f"{config.get('trade.lighter.capacity'):g}",
        "rate": f"{config.get('trade.lighter.rate'):g}",
    }
    if name is None:
        text = gettext(
            "この島には動いている港がないので、沖に泊めたほかの国や外国の船から、はしけで"
            " 1 ターンに {capacity} トンまでしか積み下ろしできず、運賃はおよそ {rate} 倍に"
            "なります。たくさん運ぶなら港を建ててください。"
        )
    else:
        text = gettext(
            "相手の島（{name}）には動いている港がないので、はしけで 1 ターンに {capacity} トン"
            "までしか積み下ろしできず、運賃はおよそ {rate} 倍になります。"
        )
        values["name"] = name
    return text.format(**values)


def _bank_bond_notes(state) -> list[str]:
    """資本取引が自由でない国の市中銀行は、外国の国債を新しく買わない（FX-40）。"""
    if policy.capital_controls(state, get_game().defs) == policy.FREE:
        return []
    return [
        gettext(
            "資本取引が「自由」でないので、市中銀行は今、外国の国債を新しく買いません。この命令は、"
            "資本取引を「自由」にした後で効きます。"
        )
    ]


def _standing_buy_notes(state, good: Any) -> list[str]:
    config = get_game().config
    out = []
    if good == config.get("food_reserve.good"):
        out.append(
            gettext(
                "国の穀物の備蓄は、傷む前の入れ替えや値上がり・飢えの時の放出で穀物を売りに出します。"
                "その月は、同じ物の決まった買いは「反対の売りがある」ので休みます。備蓄を増やしたい時は"
                " kind: reserve（目安の量と放出の値段）で置いてください。"
            )
        )
    released = (state.economy.ext or {}).get(RELEASED, []) if state.economy else []
    if state.policy.warehouse_release and good in released:
        out.append(
            gettext(
                "この財はいま、備蓄の放出の決まりで国の倉庫から施設へ売りに出ています。決まった買いを"
                "置くと、この財の放出は止まります（決まった売り買いのある財は放出しません）。"
            )
        )
    return out
