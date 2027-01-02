"""契約と物の援助の荷の船を、画面・JSON API・MCP に出す形にする（タブ 19 の SH-09・SH-24。
trade.contract_carriage が入の世界だけ。切なら、どの中身も今までと同じ）。

- 契約の行（contract_fields・change_fields・tender_fields）: 船を手配する側、直近のターンに荷を運ん
  だ船の内訳、届かなかったわけ、足りない船を代わりに数えた国
- 申し込みの欄（freight_per_ton・goods_weight・form_data）: 買う国が手配する時と売る国が手配する時
  の、運賃の目安
- 船団（lent_income・short_for）: 貸した船の収入を、運賃を払った国ごとに。ほかの国の荷のために足
  りない船を、手配する国ごとに
- 国の要約と差分（brief）: 自国が手配した荷を、どの国の船が何割運んだか

払った運賃は、払った国にだけ見せます（外貨の用意の内訳 fx と同じ）。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core.military import naval
from hakoniwa_core.state import IslandState
from hakoniwa_core.trade import contracts, freight, ships, weight
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, QUANTITY_SCALE
from server.game import get_game
from server.web import display
from server.world import models as m
from server.world.repository import facility_from_row

BUYER, SELLER = contracts.BY_BUYER, contracts.BY_SELLER
AID_NAME = gettext_lazy("送る国が船を手配（運賃も送る国）")
# 荷を運んだ船: 手配した国の自分の船・借りたほかの国の船・外国の船
OWN, LENT, OUTSIDE = "own", "lent", "foreign"
# 契約の荷が届かなかったわけ。{who} は、わけのある国（売る国・買う国。物の援助なら送る国・受け取る
# 国）
SHORT_TEXTS = {
    "goods": gettext_lazy("{who}の品物が足りない"),
    "port": gettext_lazy("{who}の港が足りない"),
    "dock": gettext_lazy("{who}に荷を下ろす港がない"),
    "money": gettext_lazy("{who}のお金が足りない"),
    "freight": gettext_lazy("{who}の運賃のお金が足りない"),
    "fx": gettext_lazy("{who}の外貨が足りない"),
    "ships": gettext_lazy("{who}の船が足りない"),
    "blockade": gettext_lazy("封鎖で船を出せない"),
    "embargo": gettext_lazy("禁輸"),
}


def on() -> bool:
    """契約の荷の船の決まり（SH-01〜SH-10）が入の世界か。"""
    return ships.contract_carriage_on(get_game().config)


def cheapest_for_blocs() -> bool:
    """圏の市場の荷のために借りる船も、運賃の安い順に使う世界か（SH-27）。"""
    return ships.bloc_cheapest_ships_on(get_game().config)


def _side_name(side: str, aid: bool = False) -> str:
    if side == SELLER:
        return gettext("送る国") if aid else gettext("売る国")
    return gettext("受け取る国") if aid else gettext("買う国")


def side_of(c: dict[str, Any]) -> str:
    """契約 c の荷の船を手配して、運賃を払う側。"""
    return contracts.carriage_of(c, get_game().config)


def arranger_of(c: dict[str, Any]) -> int:
    """契約 c の荷の船を手配して、運賃を払う国の島の番号。"""
    return c["seller"] if side_of(c) == SELLER else c["buyer"]


def without_field(schema: dict[str, Any]) -> dict[str, Any]:
    """命令の中身の形から、船を手配する側（carriage）の項目を外す（決まりが切の世界。条約の条項の中
    も）。書いても断られる項目を、AI や人に見せないため。"""
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties":
            value = {
                name: without_field(part) for name, part in value.items() if name != "carriage"
            }
        elif key == "items" and isinstance(value, dict):
            value = without_field(value)
        out[key] = value
    return out


# --- 契約と入札の行 ---------------------------------------------------------------------


def short_text(why: str, side: str, aid: bool = False) -> str:
    """届かなかったわけの文。side は、わけのある側。"""
    text = SHORT_TEXTS.get(why)
    return str(text).format(who=_side_name(side, aid)) if text else why


def tender_why(claim: dict[str, Any], contract: dict[str, Any] | None) -> str:
    """入札の罰金のわけのうち、船を手配する側で変わる物（船・運賃）と、船を下ろす港がない時の文。
    ほかのわけは ""。"""
    if claim["why"] not in ("ships", "freight", "dock"):
        return ""
    by_seller = contract is not None and claim["payer"] == contract["seller"]
    return short_text(claim["why"], SELLER if by_seller else BUYER)


def _island_name(island_id: int, islands: dict[int, dict[str, Any]]) -> str:
    entry = islands.get(island_id)
    return entry["name"] if entry else gettext("島 {id}").format(id=island_id)


def _ship_name(carrier: int, viewer: int, islands: dict[int, dict[str, Any]]) -> str:
    if carrier == naval.NO_FLAG:
        return gettext("外国の船")
    if carrier == viewer:
        return gettext("自国の船")
    return gettext("{name}の船").format(name=_island_name(carrier, islands))


def _kind(carrier: int, arranger: int) -> str:
    if carrier == arranger:
        return OWN
    return OUTSIDE if carrier == naval.NO_FLAG else LENT


def _carried(
    c: dict[str, Any], viewer: int, islands: dict[int, dict[str, Any]]
) -> dict[str, Any] | None:
    """直近のターンに契約の荷を運んだ船の内訳: 船の国・量・割合（%）と、借りた船に払った運賃（契約の
    通貨。払った国にだけ）。荷を出していなければ None。"""
    record = c.get(contracts.CARRIED)
    if not record:
        return None
    arranger = arranger_of(c)
    rows: dict[int, list[int]] = {}
    for carrier, qty, cost in record["loads"]:
        row = rows.setdefault(carrier, [0, 0])
        row[0] += qty
        row[1] += cost
    whole = sum(qty for qty, _ in rows.values())
    return {
        "turn": record["turn"],
        "ships": [
            {
                "kind": _kind(carrier, arranger),
                "carrier": None if carrier == naval.NO_FLAG else carrier,
                "carrier_name": _ship_name(carrier, viewer, islands),
                "amount": display.amount(qty, c["good"]),
                "share": round(qty * 100 / whole, 1) if whole else 0,
                "freight": cost if viewer == arranger else None,
            }
            for carrier, (qty, cost) in rows.items()
        ],
    }


def _ship_count(load: int) -> float:
    """足りない船の重さ load が、何隻分か（小数 2 桁。足りない時だけ呼ぶので、丸めると 0 になる分も
    0.01 と出す。荷がごく軽いと、load も 0 に丸まる）。"""
    capacity = get_game().config.get("trade.ship_capacity") * QUANTITY_SCALE
    return max(0.01, round(load / capacity, 2))


def _ship_call(c: dict[str, Any], turn: int) -> dict[str, Any] | None:
    """契約 c の足りない船を、前のターン turn に、船を手配する国の代わりに数えた国の記録（SH-24）。
    なければ None。"""
    call = c.get(contracts.SHIP_CALL)
    return call if call and call["turn"] == turn else None


def _ship_call_view(
    c: dict[str, Any], viewer: int, islands: dict[int, dict[str, Any]], turn: int
) -> dict[str, Any] | None:
    """船を手配する国が船を頼めない間、足りない船を数えた国: 番号 by・名前・何隻分か・画面の文。"""
    call = _ship_call(c, turn)
    if call is None:
        return None
    name = gettext("自国") if call["by"] == viewer else _island_name(call["by"], islands)
    text = gettext("{who}は今、船を頼めません。船の不足が続けば、{name}の海運業が船を増やします")
    return {
        "by": call["by"],
        "by_name": name,
        "ships": _ship_count(call["load"]),
        "text": text.format(who=_side_name(side_of(c), bool(c.get("aid"))), name=name),
    }


def contract_fields(
    c: dict[str, Any], viewer: int, islands: dict[int, dict[str, Any]], turn: int
) -> dict[str, Any]:
    """契約の行に足す中身。viewer は見ている島の番号、turn は前のターン。"""
    side, aid = side_of(c), bool(c.get("aid"))
    why = c.get("short_why") if c["short"] > 0 else None
    fault = SELLER if contracts.fault_of(c) == c["seller"] else BUYER
    return {
        "carriage": side,  # 船を手配して運賃を払う側（buyer・seller）
        "carriage_name": str(AID_NAME if aid else display.CARRIAGES[side]),
        "pays_freight": arranger_of(c) == viewer,  # 運賃を払うのが自国か
        "carried": _carried(c, viewer, islands),
        "short_text": short_text(why, fault, aid) if why else "",
        "ship_call": _ship_call_view(c, viewer, islands, turn),
    }


def change_fields(change: dict[str, Any]) -> dict[str, Any]:
    """条件の変更の申し込みに足す中身（船を手配する側を変えない申し込みは None）。"""
    side = change.get("carriage")
    return {"carriage": side, "carriage_name": str(display.CARRIAGES[side]) if side else ""}


def tender_fields(tender: dict[str, Any]) -> dict[str, Any]:
    """入札の行に足す中身（札は、この条件で比べる）。"""
    side = side_of(tender)
    return {"carriage": side, "carriage_name": str(display.CARRIAGES[side])}


# --- 申し込みの欄の、運賃の目安 --------------------------------------------------------------


def load_ships(world: m.World, islands: dict[int, IslandState]) -> None:
    """運賃の目安に要る海運業と港を、施設を読まない島の状態 islands に足す。"""
    config = get_game().config
    kinds = (config.get("trade.shipping_facility"), config.get("trade.port_facility"))
    rows = m.Facility.objects.filter(island__world=world, island__in=islands, kind__in=kinds)
    for row in rows.order_by("number"):
        islands[row.island_id].facilities.append(facility_from_row(row))


def freight_per_ton(here: IslandState, partner: IslandState, rate: int) -> dict[str, Any]:
    """荷 1 トン（見せるトン）の運賃の目安: こちらが売る時 sell と買う時 buy の、買う国が船を手配す
    る時 buyer と売る国が手配する時 seller。自国の通貨 own と、相手の国の通貨 partner で。rate は、
    相手の国の通貨 1 が自国の通貨でいくらか（× BASIS）。"""
    game = get_game()
    scale = game.defs.weight_scale()

    def cost(seller: IslandState, buyer: IslandState, arranger: IslandState) -> dict[str, float]:
        value = freight.per_ton(game.defs, game.config, seller, buyer, arranger) / scale
        if arranger is here:
            own, theirs = value, value * BASIS / max(1, rate)
        else:
            own, theirs = value * rate / BASIS, value
        return {"own": round(own, 4), "partner": round(theirs, 4)}

    return {
        "sell": {BUYER: cost(here, partner, partner), SELLER: cost(here, partner, here)},
        "buy": {BUYER: cost(partner, here, here), SELLER: cost(partner, here, partner)},
    }


def goods_weight(good: str) -> float:
    """財 1 単位（見せる単位）の、船の荷の重さ（見せるトン。船のいらない財は 0）。"""
    defs = get_game().defs
    many = 1000  # 軽い品の重さが、1 単位ずつの切り上げで重く出ないように
    tons = weight(defs, good, many * QUANTITY_SCALE) / (many * QUANTITY_SCALE)
    return round(tons * defs.weight_scale() / defs.display_scale(good), 6)


def form_data(data: dict[str, Any], currency: str) -> dict[str, Any]:
    """申し込みの欄の JS（trade.js）が、運賃まで入れた 1 単位の値段を出すのに使う数。data は
    trade_data の中身。"""
    return {
        "currency": display.currency_prefix(currency),
        "partners": {
            p["id"]: {
                "currency": display.currency_prefix(p["currency_symbol"]),
                "freight": p["freight"],
                "currencies": {
                    c["currency"]: {
                        "currency": display.currency_prefix(c["symbol"]),
                        "rate": c["rate"],
                    }
                    for c in p.get("currencies", ())
                },
            }
            for p in data["partners"]
        },
        "goods": {g["good"]: g["weight"] for g in data["goods"]},
    }


# --- 船団と国の要約 ----------------------------------------------------------------------


def lent_income(
    stats: dict[str, float], islands: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    """貸した船の収入（1 ターン。自国の通貨）を、運賃を払った国ごとに、多い順に並べる。相手ごとの輸
    出の統計（partner.<島>.exports.freight）を読むだけで、合計は trade.charter_income と同じ。"""
    out = []
    for name, value in stats.items():
        parts = name.split(".")
        if len(parts) != 4 or parts[0] != "partner" or parts[2:] != ["exports", "freight"]:
            continue
        if value and parts[1].isdigit():
            partner = int(parts[1])
            name = _island_name(partner, islands)
            out.append({"partner": partner, "partner_name": name, "income": value})
    return sorted(out, key=lambda row: (-row["income"], row["partner"]))


def concerns(c: dict[str, Any], island_id: int, turn: int) -> bool:
    """契約 c が、島に出す契約か: 島が当事者か、前のターン turn に、足りない船を島に数えた契約。"""
    call = _ship_call(c, turn)
    return island_id in (c["seller"], c["buyer"]) or bool(call and call["by"] == island_id)


def short_for(
    rows: list[dict[str, Any]], island_id: int, islands: dict[int, dict[str, Any]], turn: int
) -> list[dict[str, Any]]:
    """船を頼めない国の代わりに、前のターンに島の海運業に数えた足りない船（SH-24）を、船を手配する国
    ごとに、多い順に並べる。rows は世界の契約の全部。荷の中身と契約の条件は、当事者の物なので出さな
    い。"""
    loads: dict[int, int] = {}
    for c in rows:
        call = _ship_call(c, turn)
        if call and call["by"] == island_id:
            arranger = arranger_of(c)
            loads[arranger] = loads.get(arranger, 0) + call["load"]
    return [
        {
            "partner": partner,
            "partner_name": _island_name(partner, islands),
            "ships": _ship_count(load),
        }
        for partner, load in sorted(loads.items(), key=lambda item: (-item[1], item[0]))
    ]


def brief(
    here: IslandState,
    rows: list[dict[str, Any]],
    islands: dict[int, dict[str, Any]],
    turn: int,
    currency: str,
) -> dict[str, Any] | None:
    """国の要約と差分に出す、前のターンの契約の荷（持ち主だけ）: 自国が船を手配した荷を、自国の船・
    ほかの国の船・外国の船が何割運んだか（重さで）、借りた船に払った運賃（自国の通貨の今の値打ち）、
    届ききらなかった契約とそのわけ、ほかの国の荷のために自国の海運業に数えた足りない船。rows は世界
    の契約の全部。どれもなければ None。"""
    defs = get_game().defs
    loads = {OWN: 0, LENT: 0, OUTSIDE: 0}
    paid = 0
    short = []
    for c in rows:
        if here.id not in (c["seller"], c["buyer"]):
            continue
        arranger = arranger_of(c)
        record = c.get(contracts.CARRIED)
        if record and record["turn"] == turn and arranger == here.id:
            for carrier, qty, cost in record["loads"]:
                kind = _kind(carrier, arranger)
                loads[kind] += weight(defs, c["good"], qty)
                if kind != OWN:
                    paid += (
                        cost
                        if c["currency"] == here.id
                        else fxrates.to_own(here, c["currency"], cost)
                    )
        if c["short"] > 0 and c.get("short_turn") == turn:
            fields = contract_fields(c, here.id, islands, turn)
            other = c["buyer"] if c["seller"] == here.id else c["seller"]
            short.append(
                {
                    "contract": c["id"],
                    "partner": other,
                    "partner_name": _island_name(other, islands),
                    "good": c["good"],
                    "good_name": defs.name("goods", c["good"], display.defs_lang(defs)),
                    "short": display.amount(c["short"], c["good"]),
                    "unit": defs.unit_name(c["good"], display.defs_lang(defs)),
                    "why": c.get("short_why", ""),
                    "text": fields["short_text"],
                }
            )
    whole = sum(loads.values())
    others = short_for(rows, here.id, islands, turn)
    if not whole and not short and not others:
        return None
    return {
        "turn": turn,
        "tons": display.tons(whole),
        "shares": {k: round(v * 100 / whole, 1) if whole else 0 for k, v in loads.items()},
        "freight": paid,
        "freight_text": display.money_text(paid, currency),
        "short": short,
        "short_for": others,
    }
