"""貿易と為替の画面（フェーズ3-1）と、その JSON API の中身の組み立て。

ルールの計算はせず、世界の貿易の状態（World.ext["trade"]: 貿易圏・契約・運ぶ途中の荷）と島の
貿易の状態（Island.ext["trade"]: レート・外貨の持ち高・海外の商人）、商社・海運業・港の施設の状態、
保存した統計と勘定を、コアの読み出しの道具（hakoniwa_core/trade/）で読む。

見せる範囲（設計「フェーズ3の画面」）:
- 貿易圏（加盟国・決済通貨・圏の値段と売買量）と航路（どの島からどの島へ、何隻分の荷が向かって
  いるか）は誰にでも見せる。荷の中身（財と量）は、見ている人の島が積み出したか受け取る荷だけ。
- 島の貿易と為替の中身（契約・商社・船団・海外の商人・外貨の持ち高・非居住者の預金の内訳）は島の
  持ち主だけ。ほかの人には国全体の数（輸出・輸入・貿易収支・船の数・レート）と貿易圏の加盟だけ。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from django.db.models import Sum
from django.utils.translation import gettext, gettext_lazy, gettext_noop

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, lots
from hakoniwa_core.economy import debt, export_plan, is_stopped
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.modules.trade import contract_view
from hakoniwa_core.naming import facility_name
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import (
    KEY,
    abroad,
    balance,
    blocs,
    contract_goods,
    currency_labels,
    food_merchant,
    is_port,
    is_trader,
    merchant,
    policy,
    port_of,
    ports_of,
    shipping_of,
    ships,
    started,
    swap,
    tradable_goods,
    traders,
    unit_weight,
)
from hakoniwa_core.trade import contracts as contract_states
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade import tenders as tender_rules
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, from_milli, part, to_basis
from server.economy.models import Account
from server.game import get_game
from server.web import carriage, display, reports
from server.world import models as m
from server.world.repository import facility_from_row, island_from_row, load_money, unattended

# 貿易の画面と API に出す統計（持ち主に出す分と、ほかの人に出す国全体の数）
TRADE_STATS = [
    "trade.exports",
    "trade.imports",
    "trade.balance",
    "trade.merchant",
    "trade.merchant_gap",  # 計画経済の国で、海外の商人の値段と公定価格の差を政府が払った分
    "trade.merchant_sold",  # 海外の商人に売った額（W-186 回4）
    "trade.merchant_premium",  # 計画経済の国で、商人の買い値と公定価格の差を政府が受け取った分
    "trade.price_gap_subsidies",  # 計画経済の国で、国営の商社の輸入の価格差を政府が払った分
    "trade.loss_subsidies",  # 計画経済の国で、国営の商社の残りの赤字を政府が払った分（FX-133）
    "ships",
    "ships.busy",
    "freight.ship_rate",
    "port.handled",
    "trade.unpaid",
    "trade.charter_income",  # 貸した船の運賃の収入（ほかの国の荷を運んだ）
    "trade.charter_paid",  # 借りたほかの国の船に払った運賃
    "trade.tariffs",
    "trade.tariff_unpaid",
    "trade.export_subsidies",
    "trade.subsidy_unpaid",
    "aid.sent",
    "aid.received",
]
PUBLIC_TRADE_STATS = ["trade.exports", "trade.imports", "trade.balance", "ships"]
# 為替の画面と API に出す国全体の数（誰にでも）
FX_STATS = [
    "trade.exports",
    "trade.imports",
    "trade.balance",
    "trade.merchant",
    "trade.merchant_gap",
    "trade.merchant_sold",
    "fx.holdings",
    "money.nonresident",
    "fx.reserves",
    "fx.swap.borrowed",
    "fx.swap.lent",
    "fx.swap.waived",
    "bonds.foreign",
]
# 国際収支の内訳（フェーズ3-3。誰にでも。hakoniwa_core/trade/balance.py）
BOP_STATS = [
    "bop.current",
    *(f"bop.{item}" for item in balance.CURRENT_ITEMS),
    "bop.financial",
    *(f"bop.{item}" for item in balance.ASSET_ITEMS),
    *(f"bop.{item}" for item in balance.LIABILITY_ITEMS),
]
# 推移の API で返す、レート以外の系列
FX_HISTORY = [
    "trade.exports",
    "trade.imports",
    "trade.balance",
    "fx.holdings",
    "money.nonresident",
    "fx.reserves",
    "bop.current",
    "bop.financial",
]

SIDE_NAMES = {"sell": gettext_lazy("売る"), "buy": gettext_lazy("買う")}
DELIVERY_NAMES = {
    contract_states.MARKET: gettext_lazy("市場に出す"),
    contract_states.WAREHOUSE: gettext_lazy("国の倉庫に置く"),
}
STATE_NAMES = {
    contract_states.PROPOSED: gettext_lazy("申し込み中"),
    contract_states.ACTIVE: gettext_lazy("有効"),
    contract_states.ENDED: gettext_lazy("終了"),
}
DIRECTION_NAMES = {traders.EXPORT: gettext_lazy("輸出"), traders.IMPORT: gettext_lazy("輸入")}
# 輸入の狙う量を圏で買えなかったわけ（前のターン）。値は _why_text で使うときに訳す
# （テストや比較で実文字列として扱われるため、定義側は gettext_noop で印だけ付ける）
WHY_NAMES = {
    trade_stage.WHY_NO_PRICE: gettext_noop("圏にまだ値段がない"),
    trade_stage.WHY_PRICE: gettext_noop("運賃と港の使用料を引くと、島の値段では引き合わない"),
    trade_stage.WHY_SHIPS: gettext_noop("空いている輸送船が足りない"),
    trade_stage.WHY_CAPACITY: gettext_noop("商社の1ターンに扱える重さの上限に届いた"),
    trade_stage.WHY_MONEY: gettext_noop("払う決済通貨が足りない（為替で買えた外貨が足りない）"),
    trade_stage.WHY_SELLERS: gettext_noop("圏の売りが足りないか、売りの値段が高い"),
    trade_stage.WHY_BUYERS: gettext_noop("圏の買いが足りないか、買いの値段が安い"),
    trade_stage.WHY_FUNDS: gettext_noop("払うお金（商社の預金）が足りない"),
    trade_stage.WHY_QUOTA: gettext_noop("輸入の割り当ての上限まで買った"),
    trade_stage.WHY_EXPORT_CAP: gettext_noop("輸出の上限まで売りに出した"),
    trade_stage.WHY_BLOCKADE: gettext_noop("封鎖で船出を断られた"),
    trade_stage.WHY_PRIORITY: gettext_noop(
        "外貨を、燃料・主食や設備など先に使う物に取り置いた（計画経済）"
    ),
    trade_stage.WHY_LOT: gettext_noop("荷が 1 単位に満たず、たまるのを待っている"),
}
PLANNED_WHY_PRICE = gettext_noop("圏の値段が計画経済の輸入価格の上限を超えた")
SHIPMENT_KINDS = {"bloc": gettext_lazy("貿易圏"), "contract": gettext_lazy("二国間契約")}


def _why_text(item: dict[str, Any], planned: bool = False) -> str:
    """届かなかったわけ。注文を出す前のわけと、板寄せで約定しきらなかったわけ（W-308 案 4a）が
    違えば両方。"""
    before = WHY_NAMES.get(item.get("why"), "")
    if planned and item.get("why") == trade_stage.WHY_PRICE:
        before = PLANNED_WHY_PRICE
    after = WHY_NAMES.get(item.get(trade_stage.MARKET_WHY), "")
    if after and before and after != before:
        return gettext("{before}。出した注文も、{after}").format(
            before=gettext(before), after=gettext(after)
        )
    return gettext(before or after) if (before or after) else ""


# 外貨の持ち高と非居住者の預金の持ち手（施設はまとめて「商社など」。画面に出す順）
FACILITIES = "facilities"
HOLDER_NAMES = {
    ledger.GOV: gettext_lazy("政府"),
    fxmoney.GOV_POCKET: gettext_lazy("政府（国庫直轄の商社の分）"),  # FX-115
    ledger.CB: gettext_lazy("中央銀行（外貨準備）"),
    FACILITIES: gettext_lazy("商社など（合計）"),
}
# 資本取引の制限（フェーズ3-3）
CAPITAL_NAMES = {
    policy.FREE: gettext_lazy("自由（誰でも外国の国債を売り買いできる）"),
    policy.OFFICIAL: gettext_lazy("政府と中央銀行だけ"),
    policy.CLOSED: gettext_lazy("禁止（外国の国債を新しく買えず、外国にも自国の国債を売らない）"),
}
# 外国の国債の持ち手
BOND_HOLDER_NAMES = {
    ledger.GOV: gettext_lazy("政府"),
    ledger.CB: gettext_lazy("中央銀行"),
    abroad.BANKS: gettext_lazy("市中銀行"),
}


# --- 世界 ------------------------------------------------------------------------------


def world_state(world: m.World) -> dict[str, list[dict[str, Any]]]:
    """世界の貿易の状態（読むだけ。まだなければ空の並び）。"""
    state = (world.ext or {}).get(KEY) or {}
    keys = (
        "blocs",
        "contracts",
        "shipments",
        "contract_changes",
        "tenders",
        "tender_claims",
        "tender_debts",
    )
    return {key: state.get(key, []) for key in keys}


class BlocAdvice(NamedTuple):
    outside: bool
    count: int


def bloc_advice(island: m.Island) -> BlocAdvice:
    """圏への案内が必要な国か、入れる圏はいくつか（UI-135）。返事待ち・命令済みは除く。"""
    if "since" not in ((island.ext or {}).get(KEY) or {}):
        return BlocAdvice(False, 0)
    existing = world_state(island.world)["blocs"]
    if any(island.id in b["members"] or island.id in b.get("applicants", []) for b in existing):
        return BlocAdvice(False, 0)
    if island.orders.filter(status="pending", kind__in=("join_bloc", "create_bloc")).exists():
        return BlocAdvice(False, 0)
    # どの圏にも申し込んでいないので、すべての圏を数える。
    return BlocAdvice(True, len(existing))


def directory(world: m.World) -> dict[int, dict[str, Any]]:
    """世界の島の番号 → 国名・通貨の名前と記号・世界マップの位置・休止中か・持ち主のいない島の
    印を付ける島か（FX-100 の unattended。島を読むときと同じ見方）。"""
    out = {}
    rows = world.islands.order_by("id").values(
        "id", "name", "names", "wx", "wy", "inactive", "owner_id"
    )
    for row in rows:
        names = row["names"] or {}
        out[row["id"]] = {
            "name": row["name"],
            "currency": names.get("currency", row["name"]),
            "symbol": names.get("currency_symbol", ""),
            "wx": row["wx"],
            "wy": row["wy"],
            "inactive": row["inactive"],
            "unattended": unattended(row["owner_id"]),
        }
    # 同じ名前の通貨がほかの島にもあれば、国名を前に付ける
    labels = currency_labels({i: (e["name"], e["currency"]) for i, e in out.items()})
    for island_id, entry in out.items():
        entry["currency"] = labels[island_id]
    return out


def _percent(value: float, base: float, digits: int) -> float:
    """value が base より何 % 高いか（-0.0 は 0.0 にする）。"""
    return round((value / base - 1) * 100, digits) or 0.0


def _name(islands: dict[int, dict[str, Any]], island_id: int) -> str:
    entry = islands.get(island_id)
    return entry["name"] if entry else gettext("島 {id}").format(id=island_id)


def _currency(islands: dict[int, dict[str, Any]], island_id: int) -> str:
    entry = islands.get(island_id)
    return entry["currency"] if entry else gettext("通貨 {id}").format(id=island_id)


def trading_islands(world: m.World) -> dict[int, IslandState]:
    """貿易の仕組みを置き終えた島（番号 → マスと施設を読まない島の状態）。"""
    out = {}
    for row in world.islands.order_by("id"):
        state = island_from_row(row)
        if started(state):
            out[row.id] = state
    return out


def add_bloc_currencies(
    data: dict[str, Any], rows: list[dict[str, Any]], islands: dict[int, dict[str, Any]]
) -> None:
    """契約の相手 data["partners"] ごとに、どちらの国の通貨でもなくて契約の通貨に選べる物 currencies
    を足す（島と相手の両方が入っている貿易圏 rows の決済通貨。番号は命令の currency に書く。
    FX-112）。選べるかは命令と同じ関数で見る。切り替えが切なら何も足さない（入なら、その印
    contract_bloc_currency も足す）。"""
    if not get_game().config.get("trade.contract_bloc_currency"):
        return
    data["contract_bloc_currency"] = True
    own, partners = data["island"], data["partners"]
    settled = contract_states.settlements(rows, {own, *(p["id"] for p in partners)})
    for partner in partners:
        pair = (own, partner["id"])
        partner["currencies"] = [
            {
                "currency": currency,
                "currency_name": _currency(islands, currency),
                "blocs": [
                    b["name"]
                    for b in rows
                    if b["currency"] == currency and set(pair) <= set(b["members"])
                ],
            }
            for currency in contract_states.shared_currencies(settled, *pair)
        ]


def currency_allowed(world: m.World, currency: int, a: int, b: int) -> bool:
    """島 a と島 b の契約の通貨に currency を、今の貿易圏の様子で選べるか（FX-112。切り替えが切なら
    どちらかの国の通貨だけ）。"""
    if currency in (a, b):
        return True
    if not get_game().config.get("trade.contract_bloc_currency"):
        return False
    row = world.islands.filter(pk=currency).first()
    trading = {currency} if row is not None and started(island_from_row(row)) else set()
    settled = contract_states.settlements(world_state(world)["blocs"], trading)
    return currency in contract_states.shared_currencies(settled, a, b)


def port_islands(world: m.World) -> set[int]:
    """動いている港（建っていて、閉鎖中・差し押さえ中でない）のある島。"""
    config = get_game().config
    rows = m.Facility.objects.filter(
        island__world=world, kind=config.get("trade.port_facility"), built=True
    )
    return {row.island_id for row in rows if not is_stopped(facility_from_row(row))}


def bloc_goods(bloc: dict[str, Any]) -> list[dict[str, Any]]:
    """圏の市場の財ごとの値段（決済通貨）・前のターンからの変わり方・約定した量・買い・売り。"""
    defs = get_game().defs
    rows = []
    for good in display.goods_in_order(defs):
        numbers = _bloc_good(bloc, good)
        if numbers is None:
            continue
        name = defs.name("goods", good, display.defs_lang(defs))
        unit = defs.unit_name(good, display.defs_lang(defs))
        rows.append({"good": good, "name": name, "unit": unit, **numbers})
    return rows


def _bloc_good(bloc: dict[str, Any], good: str) -> dict[str, Any] | None:
    """圏の市場の 1 つの財の値段（決済通貨）・前のターンからの変わり方・約定した量・買い・売り。
    圏の値段がなければ None。"""
    price = bloc.get("prices", {}).get(good)
    if not price:
        return None
    row: dict[str, Any] = {
        "price": display.price(good, price),
        "volume": display.amount(bloc.get("volume", {}).get(good, 0), good),
        "demand": display.amount(bloc.get("demand", {}).get(good, 0), good),
        "supply": display.amount(bloc.get("supply", {}).get(good, 0), good),
    }
    history = bloc.get("history", {}).get(good, [])
    if len(history) >= 2 and history[-2]:
        row["change"] = _percent(history[-1], history[-2], 1)
    return row


def bloc_view(
    bloc: dict[str, Any], islands: dict[int, dict[str, Any]], goods: bool = True
) -> dict[str, Any]:
    """誰にでも見せる貿易圏の様子（加盟国・代表・決済通貨。goods なら圏の市場の財ごとの数も）。"""
    out: dict[str, Any] = {
        "id": bloc["id"],
        "name": bloc["name"],
        "rep": bloc["rep"],
        "rep_name": _name(islands, bloc["rep"]),
        "members": [{"id": i, "name": _name(islands, i)} for i in bloc["members"]],
        "open": bloc["open"],
        "currency": bloc["currency"],
        "currency_name": _currency(islands, bloc["currency"]),
        "currency_symbol": islands.get(bloc["currency"], {}).get("symbol", ""),
        "created": bloc.get("created"),
        # 圏の決まり（フェーズ3-3）: 圏内の関税をなくすか、財ごとの固定価格（決済通貨）
        "no_tariff": blocs.no_tariff(bloc),
        "fixed": _fixed_rows(bloc),
    }
    if goods:
        out["goods"] = bloc_goods(bloc)
    return out


def _fixed_rows(bloc: dict[str, Any]) -> list[dict[str, Any]]:
    defs = get_game().defs
    return [
        {
            "good": good,
            "name": defs.name("goods", good, display.defs_lang(defs)),
            "unit": defs.unit_name(good, display.defs_lang(defs)),
            "price": display.price(good, p),
        }
        for good, p in sorted(bloc.get("fixed", {}).items())
    ]


def routes(
    shipments: list[dict[str, Any]], islands: dict[int, dict[str, Any]], own: set[int]
) -> list[dict[str, Any]]:
    """運ぶ途中の荷を、積み出した島と受け取る島の組ごとにまとめた航路（船の数は積んだ重さから）。

    荷の中身（財ごとの量と、一番早く着くターン）は、own の島が積み出したか受け取る航路だけに付ける。
    """
    game = get_game()
    defs, config = game.defs, game.config
    groups: dict[tuple[int, int], dict[str, Any]] = {}
    for s in sorted(shipments, key=lambda s: s["id"]):
        key = (s["from"], s["to"])
        group = groups.setdefault(key, {"load": 0, "count": 0, "cargo": {}, "by_good": {}})
        group["load"] += s["load"]
        group["by_good"][s["good"]] = group["by_good"].get(s["good"], 0) + s["load"]
        group["count"] += 1
        if s["from"] in own or s["to"] in own:
            cargo = group["cargo"].setdefault(s["good"], {"qty": 0, "arrive": s["arrive"]})
            cargo["qty"] += sum(q for _, q in s["batches"])
            cargo["arrive"] = min(cargo["arrive"], s["arrive"])
    out = []
    for (source, target), group in sorted(groups.items()):
        row: dict[str, Any] = {
            "from": source,
            "from_name": _name(islands, source),
            "to": target,
            "to_name": _name(islands, target),
            "shipments": group["count"],
            "load": display.tons(group["load"]),
            "ships": round(from_milli(ships.ships_of_load(config, group["load"])), 2),
        }
        if source in own or target in own:
            row["mine"] = True
            row["cargo"] = [
                {
                    "good": good,
                    "name": defs.name("goods", good, display.defs_lang(defs)),
                    "unit": defs.unit_name(good, display.defs_lang(defs)),
                    "amount": display.amount(c["qty"], good),
                    "arrive": c["arrive"],
                }
                for good, c in sorted(group["cargo"].items())
            ]
        out.append(row)
    return out


def world_trade(world: m.World, own: set[int]) -> dict[str, Any]:
    """世界マップの貿易: 貿易圏、島ごとの加盟と港、航路（荷の中身は own の島の分だけ）。"""
    state = world_state(world)
    islands = directory(world)
    ports = port_islands(world)
    member: dict[int, list[int]] = {}
    for bloc in state["blocs"]:
        for island_id in bloc["members"]:
            member.setdefault(island_id, []).append(bloc["id"])
    return {
        "turn": world.turn,
        "blocs": [bloc_view(b, islands) for b in state["blocs"]],
        "islands": [
            {
                "id": island_id,
                "name": entry["name"],
                "wx": entry["wx"],
                "wy": entry["wy"],
                "port": island_id in ports,
                "blocs": member.get(island_id, []),
            }
            for island_id, entry in islands.items()
        ],
        "routes": routes(state["shipments"], islands, own),
    }


# --- 島の貿易 --------------------------------------------------------------------------


def trade_data(
    island: m.Island,
    mine: bool,
    currency: str,
    stats: dict[str, float] | None = None,
    bloc: Any = None,
    good: Any = None,
) -> dict[str, Any]:
    """島の貿易の API の中身。国全体の数・貿易圏の加盟・入札と落札結果は公開する。持ち主には
    自国の札と罰金・貿易圏の値段と自国の値段の比べ・契約・商社・船団と港・運ぶ途中の荷・
    海外の商人・命令の入力に使う一覧も返す。

    持ち主が選べば（UI-126）、島の入っていない貿易圏 bloc（番号）の財ごとの値段 other_bloc と、
    財 good の値段を全部の貿易圏で比べた compare も返す。違う番号や財なら、その値は None。"""
    config = get_game().config
    world = island.world
    turn, latest = display.latest_stats(island)
    stats = latest if stats is None else stats
    islands = directory(world)
    state = world_state(world)
    here = display.island_for_naming(island)
    member = [b for b in state["blocs"] if island.id in b["members"]]
    data: dict[str, Any] = {
        "island": island.id,
        "mine": mine,
        "turn": turn,
        "world_turn": world.turn,
        "currency": currency,
        "currency_name": _currency(islands, island.id),
        "started": started(here),
        "port": port_of(here, config) is not None,
        **reports.stats_part(stats, TRADE_STATS if mine else PUBLIC_TRADE_STATS),
        "blocs": [bloc_view(b, islands, goods=False) for b in member],
    }
    carried = carriage.on()  # 契約の荷の船の決まり（SH-09）。切なら、どの中身も今までと同じ
    if carried:
        data["contract_carriage"] = True
    if carriage.cheapest_for_blocs():  # SH-27。切なら、今までと同じ
        data["bloc_cheapest_ships"] = True
    data["tenders"] = tender_rows(
        state,
        island.id if mine else None,
        world.turn,
        islands,
        data["started"],
        data["port"],
    )
    if mine:
        own_prices(world, here, data["tenders"]["open"])
    data["partner_stats"] = partner_rows(island, islands, currency)
    if not mine:
        data["overview"] = overview(data, stats, currency)
        return data
    data["blocs"] = [_member_bloc(b, here, islands) for b in member]
    data["other_blocs"] = [
        {
            "id": b["id"],
            "name": b["name"],
            "open": b["open"],
            "rep_name": _name(islands, b["rep"]),
            "members": len(b["members"]),
            "currency_name": _currency(islands, b["currency"]),
            "applied": island.id in b.get("applicants", []),
            "priced": sum(1 for p in b.get("prices", {}).values() if p),  # 値段のある財の数
        }
        for b in state["blocs"]
        if island.id not in b["members"]
    ]
    data["contracts"] = contract_rows(
        state["contracts"],
        island.id,
        world.turn,
        islands,
        state["shipments"],
        state["contract_changes"],
    )
    data["traders"] = trader_rows(here, islands, state["blocs"])
    data["fleet"] = fleet_view(island, here, stats)
    data["shipments"] = shipment_rows(state["shipments"], island.id, islands, state["blocs"])
    data["merchant"] = merchant_view(here, world.turn)
    trading = trading_islands(world)
    data["partners"] = [
        {"id": i, "name": _name(islands, i), "currency_name": _currency(islands, i)}
        for i in trading
        if i != island.id
    ]
    add_bloc_currencies(data, state["blocs"], islands)
    defs = get_game().defs
    allowed = set(contract_goods(defs))
    data["goods"] = [
        {
            "good": g,
            "name": defs.name("goods", g, display.defs_lang(defs)),
            "unit": defs.unit_name(g, display.defs_lang(defs)),
            "home_price": _price_or_none(g, here.economy.prices.get(g)),
        }
        for g in display.goods_in_order(defs)
        if g in allowed
    ]
    if carried:
        _add_freight(world, here, trading, islands, data)
        shipping = data["fleet"]["shipping"]
        if shipping:
            shipping["charter_partners"] = carriage.lent_income(stats, islands)
            shipping["short_for"] = carriage.short_for(
                state["contracts"], island.id, islands, world.turn
            )
    # 輸出の上限（W-348）を決められる財: 商社が扱う財（軍事品は契約と援助だけ。MI-17）
    by_trader = set(tradable_goods(defs))
    data["export_cap_goods"] = [g for g in data["goods"] if g["good"] in by_trader]
    # 貿易圏の値段の比べ（UI-126）で選べる財: 商社が扱い、どこかの圏に値段のある財
    data["priced_goods"] = [
        g["good"]
        for g in data["export_cap_goods"]
        if any(b.get("prices", {}).get(g["good"]) for b in state["blocs"])
    ]
    # 入っている圏のどこにも売りのない財を、ほかの圏から買えるか（FX-89）
    data["far_import"] = bool(config.get("trade.far_import"))
    if bloc is not None or good is not None:
        rates = _rates_view(world, here)
        if bloc is not None:
            others = (b for b in state["blocs"] if island.id not in b["members"])
            chosen = next((b for b in others if str(b["id"]) == str(bloc)), None)
            data["other_bloc"] = _other_bloc(chosen, here, islands, rates) if chosen else None
        if good is not None:
            data["compare"] = (
                _compare(world, good, state["blocs"], here, islands, rates)
                if good in by_trader
                else None
            )
    data["cancel_turns"] = config.get("trade.contract_cancel_turns")
    data["tenders"]["goods"] = [
        g for g in data["goods"] if data["port"] or unit_weight(defs, g["good"]) <= 0
    ]
    data["policy"] = policy_view(world, here, islands)
    data["overview"] = overview(data, stats, currency)
    data["overview"]["swap"] = swap_room(here, config)
    data["orders"] = trade_orders(island)
    # いますべきこと（ホームの今月すべきことの貿易の行。overview は todo を通してこのモジュールを
    # 読むので、ここで読む）
    from server.web.overview import trade_todo

    data["todo"] = trade_todo(island)
    return data


# 貿易の概要に出す統計（誰にでも。W-247 (5)）
OVERVIEW_STATS = ["trade.exports", "trade.imports", "trade.balance"]
# 貿易の命令（概要の打てる手の箱に、出ている命令と前のターンの結果を出す種類）
TRADE_ORDERS = (
    "propose_contract",
    "accept_contract",
    "cancel_contract",
    "open_tender",
    "bid_tender",
    "cancel_tender",
    "settle_tender_default",
    "set_contract_delivery",
    "propose_contract_change",
    "accept_contract_change",
    "refuse_contract_change",
    "create_bloc",
    "join_bloc",
    "leave_bloc",
    "bloc_settings",
    "transfer_bloc",
    "take_over_bloc",
    "set_tariff",
    "set_export_subsidy",
    "set_import_quota",
    "set_export_cap",
    "set_embargo",
    "send_aid",
    "set_ship_lending",
)


def overview(data: dict[str, Any], stats: dict[str, float], currency: str) -> dict[str, Any]:
    """貿易の概要（W-247 (5)）: 入っている貿易圏・輸出と輸入と貿易収支と、持ち主には運ぶ途中の荷の
    重さと契約の数。trade_data の値を数えただけで、新しい計算はしない。"""
    out: dict[str, Any] = {
        "blocs": [
            {"id": b["id"], "name": b["name"], "is_rep": b["rep"] == data["island"]}
            for b in data["blocs"]
        ],
        "rows": reports.stat_rows(stats, OVERVIEW_STATS, currency),
    }
    if not data["mine"]:
        return out
    contracts = data["contracts"]
    proposed = [c for c in contracts if c["state"] == contract_states.PROPOSED]
    active = [c for c in contracts if c["state"] == contract_states.ACTIVE]
    moving = [s for s in data["shipments"] if s["direction"] != "lent"]
    out["contracts"] = {
        "active": len(active),
        "offered": sum(1 for c in proposed if c["can_accept"]),  # 相手からの申し込み
        "waiting": sum(1 for c in proposed if c["proposed_by_me"]),  # 相手の返事待ち
        "short": sum(1 for c in active if c["short_any"]),  # 直近に届けきれなかった契約
    }
    tenders_now = data["tenders"]
    out["tenders"] = {
        "mine": sum(1 for t in tenders_now["open"] if t["mine"]),  # 出している入札
        "bid": sum(1 for t in tenders_now["open"] if t["my_bid"] is not None),  # 札を入れた入札
        "to_decide": len(tenders_now["claims_to_decide"]),  # 罰金を決める契約
        "barred": tenders_now["barred"],  # 未払いの罰金で入札に加われない
    }
    out["shipments"] = {
        "count": len(moving),
        "export_tons": round(sum(s["load"] for s in moving if s["direction"] == traders.EXPORT), 1),
        "import_tons": round(sum(s["load"] for s in moving if s["direction"] == traders.IMPORT), 1),
    }
    return out


# 貿易の相手と経路の表示名（#5455・#5605）。統計の表示名（reports.stat_label）と同じ物を使う
PARTNER_LABELS = reports.PARTNER_LABELS
ROUTE_LABELS = reports.ROUTE_LABELS


def _partner_route_parts(name: str) -> tuple[str, str, str]:
    """統計名 partner_route.<相手>.<輸出入>.<経路> を (相手, 輸出入, 経路) に分ける。形の違う
    名前は記録側（books.add_partner_trade）の不具合なので、黙って捨てずに ValueError にして
    試験で気づけるようにする（#6188）。"""
    parts = name.split(".")
    if len(parts) != 4:
        raise ValueError(
            gettext("partner_route の統計名の形が違います: {name}").format(name=repr(name))
        )
    return parts[1], parts[2], parts[3]


def partner_rows(
    island: m.Island, islands: dict[int, dict[str, Any]], currency: str
) -> list[dict[str, Any]]:
    """貿易の相手ごとの輸出・輸入（#5455）: 統計 partner.* を集計ターンと直近 1 年（12 ターン）
    で足し上げた表。相手は島の番号か海外の商人（merchant）。圏の市場の分も、清算で決まった
    実際の相手の国ごとに分かれる（#5605）。各行には経路（圏の市場・二国間契約・海外の商人）
    ごとの直近 1 年の内訳 routes を添える。表では経路の注を金額の欄の 2 行目に小さく出す
    ので、輸出・輸入の片側ずつの route_exports・route_imports も添える。主な品目は直近
    1 年の額の大きい順に 3 つまで。
    記録が無い相手は行に出ない。"""
    turn, _ = display.latest_stats(island)
    if turn is None:
        return []
    rows = island.stats.filter(turn__gt=turn - 12, name__startswith="partner.").values_list(
        "turn", "name", "value"
    )
    totals: dict[str, dict[str, float]] = {}
    goods: dict[str, dict[str, float]] = {}
    for row_turn, name, value in rows:
        parts = name.split(".")
        if len(parts) < 3:
            continue
        partner, side = parts[1], parts[2]
        entry = totals.setdefault(partner, {"exports": 0.0, "imports": 0.0})
        if len(parts) == 3:
            entry[side] += value
            if row_turn == turn:
                entry[f"{side}_turn"] = entry.get(f"{side}_turn", 0.0) + value
        else:
            good = ".".join(parts[3:])
            by_good = goods.setdefault(partner, {})
            by_good[good] = by_good.get(good, 0.0) + value
    route_rows = island.stats.filter(
        turn__gt=turn - 12, name__startswith="partner_route."
    ).values_list("name", "value")
    routes: dict[str, dict[str, dict[str, float]]] = {}
    for name, value in route_rows:
        partner, side, route = _partner_route_parts(name)
        by_route = routes.setdefault(partner, {}).setdefault(
            route, {"exports": 0.0, "imports": 0.0}
        )
        by_route[side] += value
    defs = get_game().defs

    def good_name(good: str) -> str:
        return (
            gettext("運賃")
            if good == "freight"
            else defs.name("goods", good, display.defs_lang(defs))
        )

    def route_entries(partner: str) -> list[dict[str, Any]]:
        entries = [
            {
                "route": route,
                "label": ROUTE_LABELS.get(route, route),
                "exports": display.stat_text(
                    "trade.exports", amounts["exports"], "money", currency
                ),
                "imports": display.stat_text(
                    "trade.imports", amounts["imports"], "money", currency
                ),
                "_total": amounts["exports"] + amounts["imports"],
            }
            for route, amounts in routes.get(partner, {}).items()
            if amounts["exports"] or amounts["imports"]
        ]
        entries.sort(key=lambda entry: -entry["_total"])
        for entry in entries:
            del entry["_total"]
        return entries

    def route_side_entries(partner: str, side: str) -> list[dict[str, Any]]:
        """経路の内訳を輸出・輸入の片側だけに絞ったもの。相手国の表では、経路の注を
        直近 1 年の金額の欄の 2 行目に小さく出すので、欄ごとにその側の額だけを並べる。"""
        entries = [
            {
                "label": ROUTE_LABELS.get(route, route),
                "amount": display.stat_text(f"trade.{side}", amounts[side], "money", currency),
                "_total": amounts[side],
            }
            for route, amounts in routes.get(partner, {}).items()
            if amounts[side]
        ]
        entries.sort(key=lambda entry: -entry["_total"])
        for entry in entries:
            del entry["_total"]
        return entries

    out = []
    for partner, entry in totals.items():
        top = sorted(goods.get(partner, {}).items(), key=lambda kv: -kv[1])[:3]
        out.append(
            {
                "partner": partner,
                # str(): 訳を後で引く形（gettext_lazy）は JSON にそのまま入らない
                "name": str(
                    PARTNER_LABELS.get(partner)
                    or (_name(islands, int(partner)) if partner.isdigit() else partner)
                ),
                "exports_turn": display.stat_text(
                    "trade.exports", entry.get("exports_turn", 0.0), "money", currency
                ),
                "imports_turn": display.stat_text(
                    "trade.imports", entry.get("imports_turn", 0.0), "money", currency
                ),
                "exports_year": display.stat_text(
                    "trade.exports", entry["exports"], "money", currency
                ),
                "imports_year": display.stat_text(
                    "trade.imports", entry["imports"], "money", currency
                ),
                "goods": [{"good": g, "name": good_name(g)} for g, _ in top],
                "routes": route_entries(partner),
                "route_exports": route_side_entries(partner, "exports"),
                "route_imports": route_side_entries(partner, "imports"),
                "_total": entry["exports"] + entry["imports"],
            }
        )
    out.sort(key=lambda row: -row["_total"])
    for row in out:
        del row["_total"]
    return out


def trade_orders(island: m.Island) -> dict[str, Any]:
    """貿易の命令のうち、待っている列にあるものと、直近に実行したターンの結果（持ち主だけ。品目の
    ページの打てる手の箱と同じ形）。"""
    pending = [
        display.describe_order(o.kind, o.payload)
        for o in island.orders.filter(status="pending", kind__in=TRADE_ORDERS).order_by("seq", "id")
    ]
    done = island.orders.exclude(status="pending").filter(kind__in=TRADE_ORDERS)
    last = done.order_by("-executed_turn").values_list("executed_turn", flat=True).first()
    recent = [
        {
            "text": display.describe_order(o.kind, o.payload),
            "status": o.status,
            "reason": display.message(o.reason, **(o.reason_args or {})) if o.reason else "",
        }
        for o in done.filter(executed_turn=last).order_by("seq")
    ]
    return {"pending": pending, "recent": recent, "recent_turn": last if recent else None}


def _amount(good: str, milli: int) -> float:
    """量を見せる量に（丸めない。0.001 トンの未達が「不足なし」に見えないように）。"""
    return round(get_game().defs.shown_amount(good, from_milli(milli)), 3)


def _price_or_none(good: str, price: int | None) -> float | None:
    return None if price is None else display.price(good, price)


def policy_view(
    world: m.World, here: IslandState, islands: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    """産業政策（フェーズ3-3）: 財ごとの関税・輸出補助・輸入の割り当て・輸出の上限（W-348）、禁輸
    している国と、この国に禁輸している国（持ち主向け）。"""
    defs = get_game().defs
    rules = here.policy
    goods = []
    tradable = set(tradable_goods(defs))
    for good in (g for g in display.goods_in_order(defs) if g in tradable):
        tariff = policy.tariff_rate(here, good)
        subsidy = policy.export_subsidy(here, good)
        quota = policy.quota(here, good)
        cap = policy.export_cap(here, good)
        if not tariff and not subsidy and quota is None and cap is None:
            continue
        goods.append(
            {
                "good": good,
                "name": defs.name("goods", good, display.defs_lang(defs)),
                "unit": defs.unit_name(good, display.defs_lang(defs)),
                "tariff": tariff * 100 / BASIS if tariff else None,  # %
                "subsidy": display.price(good, subsidy) if subsidy else None,  # 見せる1単位あたり
                "quota": display.amount(quota, good) if quota is not None else None,
                # 輸出の上限（W-348。0 は輸出しない）
                "export_cap": display.amount(cap, good) if cap is not None else None,
            }
        )
    embargoes = [
        {
            "partner": int(key),
            "partner_name": _name(islands, int(key)),
            "goods": [defs.name("goods", g, display.defs_lang(defs)) for g in sorted(items)],
        }
        for key, items in sorted(rules.embargoes.items(), key=lambda kv: int(kv[0]))
    ]
    against = []
    for row in world.islands.exclude(pk=here.id).order_by("id").values("id", "policy"):
        items = ((row["policy"] or {}).get("embargoes") or {}).get(str(here.id))
        if items is not None:
            against.append(
                {
                    "partner": row["id"],
                    "partner_name": _name(islands, row["id"]),
                    "goods": [
                        defs.name("goods", g, display.defs_lang(defs)) for g in sorted(items)
                    ],
                }
            )
    return {"goods": goods, "embargoes": embargoes, "embargoed_by": against}


def _member_bloc(
    bloc: dict[str, Any], here: IslandState, islands: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    """加盟している圏の様子（持ち主向け）: 圏の値段を今のレートで自国通貨に直したものと、島の値段の
    比べ。代表なら申し込みの一覧も。"""
    view = bloc_view(bloc, islands)
    e = fxrates.rate(here, bloc["currency"])
    for row in view["goods"]:
        row.update(_against_home(bloc, row["good"], here, e))
    rep = islands.get(bloc["rep"], {})
    other_rep = bloc["rep"] != here.id
    inactive = bool(rep.get("inactive"))
    view.update(
        rate=e / BASIS,
        is_rep=not other_rep,
        rep_inactive=inactive and other_rep,
        # 代表を引き継ぐ命令が通るか（FX-13）: 代表が休止中か、切り替え
        # trade.bloc_take_over_unowned が入で持ち主のいない国のとき。ターンの中の決まり
        # （blocs.take_over）と同じ関数で見る
        can_take_over=other_rep
        and blocs.can_take_over(inactive, bool(rep.get("unattended")), get_game().config),
        leaving=here.id in bloc.get("leaving", []),
        applicants=[{"id": i, "name": _name(islands, i)} for i in bloc.get("applicants", [])],
    )
    return view


def _against_home(bloc: dict[str, Any], good: str, here: IslandState, e: int) -> dict[str, Any]:
    """圏の値段をレート e（決済通貨 1 が自国通貨でいくらか × BASIS。決まらなければ 0）で自国通貨に
    直したものと、島の値段、圏が島より何 % 高いか。"""
    home = here.economy.prices.get(good)
    out: dict[str, Any] = {"home_price": _price_or_none(good, home)}
    if e:
        own = bloc["prices"][good] * e // BASIS
        out["price_own"] = display.price(good, own)
        if home:
            out["gap"] = _percent(own, home, 1)
    return out


def _other_bloc(
    bloc: dict[str, Any],
    here: IslandState,
    islands: dict[int, dict[str, Any]],
    rates: WorldState,
) -> dict[str, Any]:
    """島の入っていない圏の様子（UI-126。持ち主向け）: 加盟している圏と同じ品目の表。決済通貨を
    この国がまだ使っていなければ、使い始めるときの初めのレートの目安（estimate）で直す。"""
    view = bloc_view(bloc, islands)
    e, estimate = _own_rate(rates, here, bloc["currency"])
    for row in view["goods"]:
        row.update(_against_home(bloc, row["good"], here, e))
    view.update(rate=e / BASIS if e else None, estimate=estimate)
    return view


def _compare(
    world: m.World,
    good: str,
    rows: list[dict[str, Any]],
    here: IslandState,
    islands: dict[int, dict[str, Any]],
    rates: WorldState,
) -> dict[str, Any]:
    """1 つの財の値段と売り買いを、全部の貿易圏 rows で並べた物（UI-126。持ち主向け）。rows は自国
    通貨に直した値段の高い順。値段のない圏は名前だけを unpriced に並べる。"""
    defs = get_game().defs
    priced, unpriced = [], []
    for bloc in rows:
        head = {"id": bloc["id"], "name": bloc["name"], "member": here.id in bloc["members"]}
        numbers = _bloc_good(bloc, good)
        if numbers is None:
            unpriced.append(head)
            continue
        e, estimate = _own_rate(rates, here, bloc["currency"])
        against = _against_home(bloc, good, here, e)
        del against["home_price"]  # どの圏の行でも同じなので、表の外に 1 度だけ出す
        priced.append(
            {
                **head,
                "currency": bloc["currency"],
                "currency_name": _currency(islands, bloc["currency"]),
                "currency_symbol": islands.get(bloc["currency"], {}).get("symbol", ""),
                "estimate": estimate,
                "fixed": good in bloc.get("fixed", {}),
                **numbers,
                **against,
            }
        )
    priced.sort(key=lambda row: (-row.get("price_own", 0), row["id"]))
    return {
        "good": good,
        "name": defs.name("goods", good, display.defs_lang(defs)),
        "unit": defs.unit_name(good, display.defs_lang(defs)),
        "home_price": _price_or_none(good, here.economy.prices.get(good)),
        "rows": priced,
        "estimated": any(row["estimate"] for row in priced),
        "unpriced": unpriced,
        "recent": _recent_prices(world, good, priced, here, rates),
    }


COMPARE_TURNS = 12
COMPARE_BLOCS = 6


def _recent_prices(
    world: m.World,
    good: str,
    priced: list[dict[str, Any]],
    here: IslandState,
    rates: WorldState,
) -> dict[str, Any]:
    """比べの表のうち、加盟している圏を先に、約定した量の多い圏の推移を出す（UI-134）。"""
    records: dict[int, dict[int, tuple[int, int, int]]] = {row["id"]: {} for row in priced}
    rows = world.bloc_market_records.filter(good=good, bloc__in=records.keys()).values_list(
        "bloc", "turn", "currency", "price", "volume"
    )
    for bloc, turn, currency, price, volume in rows:
        records[bloc][turn] = currency, price, volume

    # 順位は全候補で同じ期間を使う。横軸は、選んだ圏だけで取り直して古い記録も拾う。
    latest = sorted({t for history in records.values() for t in history})[-COMPARE_TURNS:]
    totals = {
        bloc: sum(history[t][2] for t in latest if t in history)
        for bloc, history in records.items()
    }
    ranked = sorted(priced, key=lambda r: (not r["member"], -totals[r["id"]], r["id"]))
    shown = ranked[:COMPARE_BLOCS]
    turns = sorted({t for row in shown for t in records[row["id"]]})[-COMPARE_TURNS:]

    # 決済通貨が替わる前の値段も、そのときの通貨の今のレートで直す。
    exchange: dict[int, int] = {}
    series = []
    for row in shown:
        history = records[row["id"]]
        prices, volumes = [], []
        for turn in turns:
            if turn not in history:
                prices.append(None)
                volumes.append(None)
                continue
            currency, price, volume = history[turn]
            if currency not in exchange:
                exchange[currency], _ = _own_rate(rates, here, currency)
            e = exchange[currency]
            prices.append(display.price(good, price * e // BASIS) if e else None)
            volumes.append(display.amount(volume, good))
        series.append(
            {
                "id": row["id"],
                "name": row["name"],
                "member": row["member"],
                "price_own": prices,
                "volume": volumes,
            }
        )
    return {"turns": turns, "rows": series, "more": len(priced) - len(shown)}


def contract_rows(
    contracts: list[dict[str, Any]],
    island_id: int,
    turn: int,
    islands: dict[int, dict[str, Any]],
    shipments: list[dict[str, Any]] | None = None,
    contract_changes: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """島が当事者の二国間契約（申し込み中・有効・終わったもの）。turn は世界の今のターン。

    shipments は運ぶ途中の荷。契約の荷のうち、まだ海の上の量と、いちばん早く着く見込みのターンを
    出す（送り出した量は、積んで代金を払った時点で足す。届くのは船が着いてから。W-226）。
    """
    defs = get_game().defs
    wait = get_game().config.get("trade.contract_cancel_turns")
    carried = carriage.on()  # 契約の荷の船（SH-09）
    sailing: dict[int, list[int]] = {}  # 契約の番号 → [海の上の量, 早く着くターン, 遅く着くターン]
    for s in shipments or []:
        if s.get("kind") != "contract":
            continue
        qty = sum(q for _, q in s["batches"])
        item = sailing.setdefault(s["ref"], [0, s["arrive"], s["arrive"]])
        item[0] += qty
        item[1] = min(item[1], s["arrive"])
        item[2] = max(item[2], s["arrive"])
    rows = []
    for c in contracts:
        if island_id not in (c["seller"], c["buyer"]):
            continue
        view = contract_view(c, island_id, turn)
        at_sea, first_arrive, last_arrive = sailing.get(c["id"], [0, None, None])
        # 着く予定のターンを過ぎた荷は、買う国の港の荷下ろしの空きを待っている（次のターン以降）
        waiting = first_arrive is not None and first_arrive <= turn
        if waiting:
            first_arrive = max(first_arrive, turn + 1)
            last_arrive = max(last_arrive, turn + 1)
        state = view["state"]
        proposed = state == contract_states.PROPOSED
        rows.append(
            {
                "id": view["id"],
                "state": state,
                "state_name": STATE_NAMES.get(state, state),
                "side": view["side"],
                "side_name": SIDE_NAMES[view["side"]],
                "partner": view["partner"],
                "partner_name": _name(islands, view["partner"]),
                "proposed_by_me": view["proposer"] == island_id,
                "aid": bool(c.get("aid")),  # 物の援助（値段 0 の片道の契約。フェーズ3-3）
                # 休止中・持ち主のいない国の、留守を預かる政府が返事をした契約（FX-100）
                "caretaker": c.get("caretaker") is not None,
                "good": view["good"],
                "good_name": defs.name("goods", view["good"], display.defs_lang(defs)),
                "unit": defs.unit_name(view["good"], display.defs_lang(defs)),
                "quantity": _amount(view["good"], view["qty"]),  # 1ターンの量
                "price": display.price(view["good"], view["price"]),
                "currency": view["currency"],
                "currency_name": _currency(islands, view["currency"]),
                "currency_symbol": islands.get(view["currency"], {}).get("symbol", ""),
                "turns": c.get("turns"),
                "indefinite": view["indefinite"],  # 無期限の契約（FX-68）
                "tender": view.get(
                    "tender"
                ),  # 入札で結んだ契約の入札の番号（W-268。届かない分に罰金）
                "start": view["start"] or None,
                "end": view["end"] or None,
                "active": view["active"],
                # 送り出した量と不足は丸めない（0.001 トンの未達が「不足なし」に見えた。Codex の
                # 報告）。送り出した量は積んで代金を払った量の合計で、まだ海の上の分を含む（W-226）
                "shipped": _amount(view["good"], view["delivered"]),
                "at_sea": _amount(view["good"], at_sea),  # まだ海の上の量
                "arrive_first": first_arrive,  # 海の上の荷が着く見込みのターン（早いもの）
                "arrive_last": last_arrive,  # 同じく遅いもの（積んだターンが違う荷があるとき）
                "port_wait": waiting,  # 港の荷下ろしの空きを待っている荷がある
                "paid": c.get("paid", 0),
                "short": _amount(view["good"], view["short"]),
                "short_any": view["short"] > 0,
                "short_why": view["short_why"],  # goods・money・fx・blockade・ships・port
                # 外貨が足りずに届かなかった直近のターンに、払う外貨をどこからいくら用意できたか
                # （買う側だけ。契約の通貨の額。turn・need・had・reserve・market・short）
                "fx": view["fx"],
                # 届いた物の行き先（買う側だけが決める。決める前は市場）
                "delivery": view["delivery"] if view["side"] == "buy" else "",
                "delivery_name": str(DELIVERY_NAMES.get(view["delivery"], ""))
                if view["side"] == "buy"
                else "",
                "can_accept": proposed and view["proposer"] != island_id,
                # 有効な契約は、やめる命令を出してもまだ先に終わる予定のときだけ
                "can_cancel": proposed
                or (
                    state == contract_states.ACTIVE
                    and (view["end"] is None or view["end"] > turn + 1 + wait)
                ),
                # 受け取り方の切り替え（FX-69）: 買う側だけ・有効な契約だけ（条約の契約は除く）
                "can_set_delivery": state == contract_states.ACTIVE
                and view["side"] == "buy"
                and not c.get("treaty"),
                # 条件の変更の申し込み（FX-70）: 有効な契約だけ。物の援助・条約・入札の契約と、
                # やめる命令を出した契約は変えられない（core の propose_change の判定に合わせる）
                "can_propose_change": state == contract_states.ACTIVE
                and not c.get("aid")
                and not c.get("treaty")
                and not c.get("tender")
                and c.get("cancelled_by") is None,
                # 申し込み中の条件の変更（FX-70。相手のものだけ受けられる）
                "changes": [
                    {
                        "id": ch["id"],
                        "mine": ch["proposer"] == island_id,
                        "proposer_name": _name(islands, ch["proposer"]),
                        "quantity": _amount(view["good"], ch["qty"])
                        if ch.get("qty") is not None
                        else None,
                        "price": display.price(view["good"], ch["price"])
                        if ch.get("price") is not None
                        else None,
                        "turns": ch.get("turns"),
                        "indefinite": bool(ch.get("indefinite")),
                        **(carriage.change_fields(ch) if carried else {}),
                    }
                    for ch in contract_changes or []
                    if not c.get("tender")
                    and ch["contract"] == c["id"]
                    and ch.get("accepted") is None
                ],
                # 命令に添えた短い文（申し込み・受ける・断る・条件の変更のわけ。2026-12-05。
                # 当事国だけに見せる。古い順）
                "notes": [
                    {
                        "by": n["by"],
                        "by_name": _name(islands, n["by"]),
                        "mine": n["by"] == island_id,
                        "turn": n["turn"],
                        "text": n["text"],
                    }
                    for n in c.get("notes", [])
                ],
                **(carriage.contract_fields(c, island_id, islands, turn) if carried else {}),
            }
        )
    order = {contract_states.PROPOSED: 0, contract_states.ACTIVE: 1, contract_states.ENDED: 2}
    return sorted(rows, key=lambda r: (order.get(r["state"], 3), r["id"]))


TENDER_STATE_NAMES = {
    tender_rules.OPEN: gettext_lazy("受付中"),
    tender_rules.AWARDED: gettext_lazy("落札"),
    tender_rules.LAPSED: gettext_lazy("不調（流れた）"),
    tender_rules.WITHDRAWN: gettext_lazy("取り下げ"),
}
TENDER_WHY_NAMES = {
    "goods": gettext_lazy("売る国の品物が足りない"),
    "port": gettext_lazy("売る国の港が足りない"),
    "money": gettext_lazy("買う国のお金が足りない"),
    "ships": gettext_lazy("買う国の船が足りない"),
    "blockade": gettext_lazy("当事者どうしの戦争の封鎖"),
    "embargo": gettext_lazy("禁輸"),
    "cancel": gettext_lazy("期間の途中でやめた"),
}


def _rates_view(
    world: m.World, here: IslandState, trading: dict[int, IslandState] | None = None
) -> WorldState:
    """レートを読むだけの世界（貿易の仕組みを置き終えた島 trading。省けば読む）。見る島は here。"""
    if trading is None:
        trading = trading_islands(world)
    return WorldState(
        turn=world.turn,
        seed=world.seed,
        islands={**trading, here.id: here},
        ext={KEY: {"blocs": []}},
    )


def _own_rate(rates: WorldState, here: IslandState, currency: int) -> tuple[int, bool]:
    """通貨 currency の 1 が自国通貨でいくらか（× BASIS。決まらなければ 0）と、目安か。この国がまだ
    使っていない通貨は、両方が使っている通貨を通したレート。それもなければ、使い始めるときに置く
    初めのレート（賃金の比。fx.ensure）で、目安にする。"""
    e = fxrates.cross(rates, here, currency)
    if e is not None:
        return e, False
    other = rates.islands.get(currency)
    return (fxrates.initial_rate(here, other), True) if other is not None else (0, False)


def _add_freight(
    world: m.World,
    here: IslandState,
    trading: dict[int, IslandState],
    islands: dict[int, dict[str, Any]],
    data: dict[str, Any],
) -> None:
    """契約の申し込みの欄の相手の国と財に、運賃の目安と荷の重さを足す（SH-09）。"""
    others = {p["id"]: trading[p["id"]] for p in data["partners"]}
    carriage.load_ships(world, others)
    rates = _rates_view(world, here, others)
    for partner in data["partners"]:
        rate, _ = _own_rate(rates, here, partner["id"])
        partner["currency_symbol"] = islands[partner["id"]]["symbol"]
        partner["freight"] = carriage.freight_per_ton(here, others[partner["id"]], rate or BASIS)
        for row in partner.get("currencies", ()):  # 貿易圏の決済通貨（FX-112）
            settled, _ = _own_rate(rates, here, row["currency"])
            row["symbol"] = islands[row["currency"]]["symbol"]
            row["rate"] = (settled or BASIS) / BASIS  # その通貨 1 が自国の通貨でいくらか
    for good in data["goods"]:
        good["weight"] = carriage.goods_weight(good["good"])


def own_prices(world: m.World, here: IslandState, rows: list[dict[str, Any]]) -> None:
    """受付中の入札の行（上限・札の下限・自分の札）に、今のレートで自国の通貨にするといくらかを
    足す（W-322。入札は出した国の通貨で値段を入れるので、札を入れる国が自分の通貨の額を見て
    決められるように。画面の補助で、払いと受け取りはこれまでどおり）。

    own_rate は出した国の通貨 1 が自国の通貨でいくらか。この通貨をまだ使っていないときは、使い
    始めるときに置く初めのレート（賃金の比。fx.ensure）で、own_estimate を立てる。出した国の
    通貨が自国の通貨と同じ、またはレートが決まらないときは足さない。"""
    foreign = [r for r in rows if r["currency"] != here.id]
    if not foreign:
        return
    rates = _rates_view(world, here)
    for row in foreign:
        e, estimate = _own_rate(rates, here, row["currency"])
        if not e:
            continue
        rate = e / BASIS
        row["own_rate"] = rate
        row["own_estimate"] = estimate
        for key in ("cap", "floor", "my_bid"):
            if row.get(key) is not None:
                row[f"own_{key}"] = row[key] * rate


def tender_rows(
    state: dict[str, list[dict[str, Any]]],
    island_id: int | None,
    turn: int,
    islands: dict[int, dict[str, Any]],
    started: bool,
    port: bool,
) -> dict[str, Any]:
    """入札（W-268、FX-71・FX-72）の一覧と、罰金・未払い（持ち主に見せる）。turn は世界の今の
    ターン。

    受付中の入札と、閉じた入札の結果（落とした国と値段）は誰にでも見せる。札は伏せ、自分の札だけ
    返す（出した国にも、ほかの国の札も札の数も見せない）。"""
    game = get_game()
    defs, config = game.defs, game.config
    barred = island_id is not None and any(
        d["payer"] == island_id and d["late"] for d in state["tender_debts"]
    )

    def money_name(i: int) -> dict[str, Any]:
        return {
            "currency": i,
            "currency_name": _currency(islands, i),
            "currency_symbol": islands.get(i, {}).get("symbol", ""),
        }

    carried = carriage.on()  # 契約の荷の船（SH-09）
    open_rows, results = [], []
    for t in sorted(state["tenders"], key=lambda t: t["id"]):
        good = t["good"]
        heavy = unit_weight(defs, good) > 0
        mine = t["buyer"] == island_id
        row = {
            "id": t["id"],
            "state": t["state"],
            "state_name": str(TENDER_STATE_NAMES.get(t["state"], t["state"])),
            "buyer": t["buyer"],
            "buyer_name": _name(islands, t["buyer"]),
            "mine": mine,
            "good": good,
            "good_name": defs.name("goods", good, display.defs_lang(defs)),
            "unit": defs.unit_name(good, display.defs_lang(defs)),
            "quantity": _amount(good, t["qty"]),
            "turns": t["turns"],
            "cap": display.price(good, t["cap"], rounded=False),
            "floor": display.price(good, tender_rules.floor_price(config, t["cap"]), rounded=False),
            **money_name(t["buyer"]),
            "deadline": t["deadline"],
            "delivery_name": str(DELIVERY_NAMES.get(t["delivery"], "")) if mine else "",
            **(carriage.tender_fields(t) if carried else {}),
        }
        if t["state"] == tender_rules.OPEN:
            bid = t["bids"].get(str(island_id)) if island_id is not None else None
            row["my_bid"] = display.price(good, bid, rounded=False) if bid is not None else None
            row["can_bid"] = (
                island_id is not None
                and started
                and not mine
                and not barred
                and (port or not heavy)
            )
            row["can_withdraw_bid"] = started and bid is not None
            row["can_withdraw"] = mine
            open_rows.append(row)
        else:
            row["closed"] = t["closed"]
            row["winner"] = t["winner"]
            row["winner_name"] = _name(islands, t["winner"]) if t["winner"] else ""
            row["price"] = (
                display.price(good, t["price"], rounded=False) if t["price"] is not None else None
            )
            row["contract"] = t["contract"]
            results.append(row)
    contracts_by_id = {c["id"]: c for c in state["contracts"]}

    def claim_groups(side: str) -> list[dict[str, Any]]:
        groups: dict[int, dict[str, Any]] = {}
        for claim in sorted(state["tender_claims"], key=lambda c: c["id"]):
            if claim[side] != island_id:
                continue
            other = claim["payer"] if side == "payee" else claim["payee"]
            g = groups.setdefault(
                claim["contract"],
                {
                    "contract": claim["contract"],
                    "partner": other,
                    "partner_name": _name(islands, other),
                    "amount": 0,
                    "count": 0,
                    "whys": [],
                    "first_turn": claim["turn"],
                    **money_name(claim["currency"]),
                },
            )
            g["amount"] += claim["amount"]
            g["count"] += 1
            name = str(TENDER_WHY_NAMES.get(claim["why"], claim["why"]))
            if carried:
                name = carriage.tender_why(claim, contracts_by_id.get(claim["contract"])) or name
            if name not in g["whys"]:
                g["whys"].append(name)
        for g in groups.values():
            g["collect_turn"] = g.pop("first_turn") + tender_rules.CLAIM_TURNS  # 決めないと取る
            c = contracts_by_id.get(g["contract"])
            g["good_name"] = defs.name("goods", c["good"], display.defs_lang(defs)) if c else ""
        return list(groups.values())

    def debt_rows(side: str) -> list[dict[str, Any]]:
        rows = []
        for d in sorted(state["tender_debts"], key=lambda d: d["id"]):
            if d[side] != island_id:
                continue
            other = d["payee"] if side == "payer" else d["payer"]
            rows.append(
                {
                    "contract": d["contract"],
                    "partner": other,
                    "partner_name": _name(islands, other),
                    "amount": d["amount"],
                    "due": d["due"],
                    "late": d["late"],
                    **money_name(d["payer"]),
                }
            )
        return rows

    return {
        "open": open_rows,
        "results": results,
        "claims_to_decide": claim_groups("payee") if island_id is not None else [],
        "claims_against": claim_groups("payer") if island_id is not None else [],
        "debts": debt_rows("payer") if island_id is not None else [],
        "credits": debt_rows("payee") if island_id is not None else [],
        "barred": barred,
        "turn": turn,
        "max_open_turns": config.get("trade.tender.max_open_turns"),
        "floor_percent": round(config.get("trade.tender.floor") * 100),  # 札の下限（上限の %）
        "penalty_percent": round(config.get("trade.tender.penalty_rate") * 100),  # 罰金の割合
        "claim_turns": tender_rules.CLAIM_TURNS,
    }


def import_reason(here: IslandState, good: str) -> str:
    """財 good を輸入しきれなかったわけ（trader_rows の行と同じ文。UI-137）: 輸入の向きの商社と、
    計画経済で圏の値段が輸入価格の上限を超えて見送った商社のうち、狙う量の一番多い物のわけ。輸出の
    向きのわけは使わない。わけがなければ空。"""
    config, planned = get_game().config, traders.is_planned(here)
    found = []
    for f in here.facilities:
        item = traders.goods_of(f).get(good) if is_trader(config, f) else None
        if item is None or item.get("dir") == traders.EXPORT:
            continue
        importing = item.get("dir") == traders.IMPORT
        if importing or (planned and item.get("why") == trade_stage.WHY_PRICE):
            found.append((-item.get("m", 0) if importing else 0, f.id, _why_text(item, planned)))
    return next((why for _, _, why in sorted(found) if why), "")


def trader_rows(
    here: IslandState, islands: dict[int, dict[str, Any]], blocs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """島の商社（工事中・閉鎖中を含む）と、財ごとの向き・狙う量・持つ量・手元の荷・運ぶ途中の荷。"""
    game = get_game()
    defs, config = game.defs, game.config
    names = {b["id"]: b["name"] for b in blocs}
    planned = traders.is_planned(here)
    second = traders.second_bloc(config)
    out = []
    for f in sorted(here.facilities, key=lambda f: f.id):
        if not is_trader(config, f):
            continue
        goods = []
        for good, item in sorted(traders.goods_of(f).items()):
            direction = item.get("dir")
            held, cost = item.get("held", [0, 0])
            transit = item.get("transit", 0)
            bloc = item.get("bx") if direction == traders.EXPORT else item.get("bm")
            target = item.get("x", 0) if direction == traders.EXPORT else item.get("m", 0)
            parts = {}
            if direction == traders.IMPORT and traders.SOURCES in item and second:  # FX-108
                parcel = lots.shipment(config, defs.goods, good)
                small = lots.parcel(config, defs.goods, good) != lots.ANY  # MK-53
                parts = traders.split_import(item, target, parcel, small)
            goods.append(
                {
                    "good": good,
                    "name": defs.name("goods", good, display.defs_lang(defs)),
                    "unit": defs.unit_name(good, display.defs_lang(defs)),
                    "direction": direction or "",
                    "direction_name": DIRECTION_NAMES.get(direction, gettext("休み")),
                    "target": display.amount(target if direction else 0, good),  # 1ターンに狙う量
                    "held": display.amount(max(0, held - transit), good),  # 港の倉庫にある荷
                    "transit": display.amount(transit, good),  # 船で運ぶ途中の荷
                    # 輸入の荷の持つ量（手元と運ぶ途中を合わせて。FX-66）
                    "hold": display.amount(item.get("hold", 0), good)
                    if direction == traders.IMPORT
                    else None,
                    "unit_cost": display.price(good, cost * QUANTITY_SCALE // held)
                    if held > 0
                    else None,
                    "age": item.get("age", 0),  # 売れ残ったターン数
                    "bloc": bloc,
                    "bloc_name": names.get(bloc, "") if bloc is not None else "",
                    # 輸入の注文を 2 つ以上の圏に分けているときの、圏ごとの狙う量（FX-108。よい順）
                    "sources": [
                        {
                            "bloc": b,
                            "bloc_name": names.get(b, ""),
                            "target": display.amount(q, good),
                        }
                        for b, q in parts.items()
                    ]
                    if len(parts) > 1
                    else [],
                    # 入っていない圏から買っている（圏の外から買う道。W-324）
                    "outside": direction == traders.IMPORT
                    and bloc is not None
                    and traders.is_far(here, bloc),
                    "why": _why_text(item, planned)
                    if direction or (planned and item.get("why") == trade_stage.WHY_PRICE)
                    else "",
                }
            )
        out.append(
            {
                "number": f.id,
                "name": facility_name(defs, config, here, f),
                "x": f.x,
                "y": f.y,
                "owner_name": display.message(f"owner_{f.owner}"),
                "built": f.built,
                "status_text": display.status_text(f),
                "workers": f.workers,
                "goods": goods,
            }
        )
    return out


def fleet_view(island: m.Island, here: IslandState, stats: dict[str, float]) -> dict[str, Any]:
    """海運業の船団（船の数・積める量・航海に使っている量・運賃・燃料）と港（使用料・積み下ろしの
    量と上限）。"""
    game = get_game()
    defs, config = game.defs, game.config
    capacity = config.get("trade.ship_capacity")
    weight = defs.weight_scale()  # 荷の重さは見せるトンで（W-30）
    out: dict[str, Any] = {
        "ship_capacity": capacity * weight,
        "shipping": None,
        "port": None,
        # 空いている船を、圏の市場のほかの国の荷のために貸すか（命令 set_ship_lending）
        "lend_ships": here.policy.lend_ships,
    }
    f = shipping_of(here, config)
    if f is not None:
        total = ships.capacity(config, f)
        busy = ships.busy(f)
        need = ships.fuel_per_turn(config, total)
        have = dict(
            m.Stock.objects.filter(island=island, facility__number=f.id)
            .values("good")
            .annotate(qty=Sum("quantity"))
            .values_list("good", "qty")
        )
        out["shipping"] = {
            "number": f.id,
            "name": facility_name(defs, config, here, f),
            "ships": from_milli(ships.fleet(f)),
            "busy": round(ships.busy(f) / QUANTITY_SCALE / capacity, 2),
            "free": round(ships.free(config, f) / QUANTITY_SCALE / capacity, 2),
            "capacity": display.tons(total),  # 全部の船で1航海に運べるトン
            "capacity_tons": display.tons(total),
            "busy_tons": display.tons(busy),
            "free_tons": display.tons(ships.free(config, f)),
            "busy_share": busy / total if total else 0,
            "freight_rate": display.weight_price(ships.freight_rate(here, defs, config, f)),
            "workers": f.workers,
            # 直近の、船が足りずに輸入を減らしたターンの数（数えたターンのうち）
            "short_turns": sum(f.economy.get("ships_short", [])),
            "short_of": len(f.economy.get("ships_short", [])),
            # 島の造船所に注文して、まだ届いていない輸送船（船の前注文。FX-60）
            "on_order": from_milli(ship_orders.on_order(here, f)),
            # 圏の荷を運ぶ船の貸し借り（1ターンの運賃）
            "charter_income": stats.get("trade.charter_income", 0),
            "charter_paid": stats.get("trade.charter_paid", 0),
            "fuel": [
                {
                    "good": good,
                    "name": defs.name("goods", good, display.defs_lang(defs)),
                    "unit": defs.unit_name(good, display.defs_lang(defs)),
                    "amount": display.amount(have.get(good, 0), good),
                    # 船を全部出したときに何ターン持つか
                    "turns": have.get(good, 0) // per_turn if per_turn > 0 else None,
                }
                for good, per_turn in sorted(need.items())
            ],
        }
    port = port_of(here, config)
    if port is not None:
        out["port"] = {
            "number": port.id,
            "name": facility_name(defs, config, here, port),
            "x": port.x,
            "y": port.y,
            "fee": display.weight_price(ships.port_fee(here, config)),  # 荷 1 トンあたり
            # 1ターンに積み下ろせるトン（島の港を合わせた量。W-310）
            "capacity": ships.island_capacity(here, config) * weight,
            "size": sum(fac.size_of(p) for p in ports_of(here, config)),
            "others": len(ports_of(here, config)) - 1,
            "handled": display.stat_value(
                "port.handled", stats.get("port.handled"), gettext(" トン")
            ),
            "workers": port.workers,
        }
    elif any(is_port(config, p) for p in here.facilities):
        out["port_stopped"] = True  # 港はあるが工事中か止まっている
    return out


def _ship_of(
    s: dict[str, Any], island_id: int, islands: dict[int, dict[str, Any]]
) -> tuple[int | None, str]:
    """荷 s を運ぶ、ほかの国から借りた船の国の番号と名前（貸した船の行と自分の船の荷は空）。契約と援
    助の荷は、売る国の船でも運ぶ世界（SH-02）では買う国の船とは限らないので、自国と相手の国の船も名
    前を出す（圏の荷を手配するのは、いつも買う国）。"""
    carrier = s.get("carrier", s["to"])
    if s.get("foreign"):
        return None, gettext("外国")  # 外国の船（FX-88）
    if carriage.on() and s["kind"] != "bloc" and island_id in (s["from"], s["to"]):
        if carrier == island_id:
            return None, gettext("自国")
        return carrier, _name(islands, carrier)
    if carrier in (s["to"], island_id):
        return None, ""
    return carrier, _name(islands, carrier)


def shipment_rows(
    shipments: list[dict[str, Any]],
    island_id: int,
    islands: dict[int, dict[str, Any]],
    blocs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """島が積み出したか受け取る、運ぶ途中の荷と、ほかの国に貸した船で運んでいる荷（着く順）。圏の
    荷は、どの圏で約定したかと、ほかの国から借りた船ならその国も出す。"""
    defs = get_game().defs
    names = {b["id"]: b["name"] for b in blocs or []}
    rows = []
    for s in shipments:
        carrier = s.get("carrier", s["to"])
        if island_id not in (s["from"], s["to"], carrier):
            continue
        incoming = s["to"] == island_id
        lent = island_id not in (s["from"], s["to"])
        partner = s["to"] if lent else s["from"] if incoming else s["to"]
        if lent:
            direction, direction_name = "lent", gettext("貸した船")
        else:
            direction = traders.IMPORT if incoming else traders.EXPORT
            direction_name = gettext("輸入") if incoming else gettext("輸出")
        ship, ship_name = _ship_of(s, island_id, islands)
        rows.append(
            {
                "id": s["id"],
                "direction": direction,
                "direction_name": direction_name,
                "partner": partner,
                "partner_name": _name(islands, partner),
                "carrier": ship,  # 荷を運ぶ、ほかの国から借りた船の国
                "carrier_name": ship_name,
                "kind": s["kind"],
                "kind_name": SHIPMENT_KINDS.get(s["kind"], s["kind"]),
                "bloc_name": names.get(s.get("ref"), "") if s["kind"] == "bloc" else "",
                "good": s["good"],
                "name": defs.name("goods", s["good"], display.defs_lang(defs)),
                "unit": defs.unit_name(s["good"], display.defs_lang(defs)),
                "amount": display.amount(sum(q for _, q in s["batches"]), s["good"]),
                "load": display.tons(s["load"]),
                "loaded": s["loaded"],
                "arrive": s["arrive"],
            }
        )
    return sorted(rows, key=lambda r: (r["arrive"], r["id"]))


def merchant_view(here: IslandState, turn: int) -> dict[str, Any]:
    """海外の商人: 次のターンに来るか、あと何ターン来るか、量を減らし始めるターンと今の量の割合、
    値段の倍率（島の物価を含む）と、売り買いする物（財・1ターンの上限・売る値段・買う値段と島の
    値段）。turn は世界の今のターン（商人は次のターンの市場で売り買いする）。"""
    game = get_game()
    defs, config = game.defs, game.config
    settings = config.get("foreign_merchant")
    coming = turn + 1
    left = merchant.turns_left(here, config, coming)
    share = merchant.taper(here, config, coming)
    since = here.ext.get(KEY, {}).get("merchant_from")
    prices = here.economy.prices
    bids = {good: price for good, _, price in merchant.bids(here, defs, config, coming)}
    return {
        "enabled": bool(settings.get("enabled")),
        "active": merchant.active(here, config, coming),
        "turns_left": left,
        "since": since,
        "until": since + settings["turns"] - 1 if since is not None else None,
        "turns": settings["turns"],
        "taper_from": settings["taper_from"],
        # 持ってくる量を減らし始めるターン（この次のターンから減る）と、今の量の割合（%）
        "taper_start": since + settings["taper_from"] if since is not None else None,
        "tapering": 0 < share < 1,
        "share": round(share * 100),
        "multiplier": round(merchant.multiplier(here, config, coming), 2),
        "buy_multiplier": round(merchant.buy_multiplier(here, config), 2),
        "blockaded": bool(here.ext.get(KEY, {}).get(merchant.BLOCKADE)),
        "goods": [
            {
                "good": good,
                "name": defs.name("goods", good, display.defs_lang(defs)),
                "unit": defs.unit_name(good, display.defs_lang(defs)),
                "quantity": _amount(good, qty),  # 1ターンの上限
                "price": display.price(good, price),
                "buy_price": display.price(good, bids[good]) if good in bids else None,
                "home_price": _price_or_none(good, prices.get(good)),
            }
            for good, qty, price in merchant.offers(here, defs, config, coming)
        ],
        "food": food_merchant_view(here),
    }


def food_merchant_view(here: IslandState) -> dict[str, Any] | None:
    """物がないときの海外の食料商人（FX-73。W-239）: このターンに来ていれば、来始めたターン・売りに
    出した量・売れた量・値段・計画経済の差額の予算で量を削ったか。来ていなければ None。"""
    defs = get_game().defs
    state = here.ext.get(KEY, {}).get(food_merchant.KEY, {})
    last = state.get("last")
    if not state.get("active") or not last:
        return None
    good = get_game().config.get("food_reserve.good")
    return {
        "good": good,
        "name": defs.name("goods", good, display.defs_lang(defs)),
        "unit": defs.unit_name(good, display.defs_lang(defs)),
        "since": state.get("since"),
        "quantity": _amount(good, last["qty"]),
        "sold": _amount(good, last["sold"]),
        "price": display.price(good, last["price"]),
        "cut": bool(last.get("cut")),
    }


# --- 為替 ------------------------------------------------------------------------------


def _uses(state: dict[str, list[dict[str, Any]]], island_id: int) -> dict[int, list[str]]:
    """通貨 → その島がその通貨を使うわけ（加盟している圏の決済通貨・契約の通貨）。"""
    out: dict[int, list[str]] = {}
    for b in state["blocs"]:
        if island_id in b["members"]:
            out.setdefault(b["currency"], []).append(
                gettext("貿易圏「{name}」の決済通貨").format(name=b["name"])
            )
    for c in state["contracts"]:
        if island_id in (c["seller"], c["buyer"]) and c["state"] != contract_states.ENDED:
            out.setdefault(c["currency"], []).append(
                gettext("契約（{id} 番）の通貨").format(id=c["id"])
            )
    return out


def _previous_rates(island: m.Island, turn: int | None) -> dict[str, float]:
    """前のターンの統計のレート（fx.<通貨> → 値）。"""
    if turn is None:
        return {}
    rows = island.stats.filter(turn=turn - 1, name__startswith="fx.").values_list("name", "value")
    return {name: value for name, value in rows if name.removeprefix("fx.").isdigit()}


def rate_names(island: m.Island) -> list[str]:
    """統計に残っているレートの名前（fx.<通貨>。通貨の番号の順）。"""
    names = island.stats.filter(name__startswith="fx.").values_list("name", flat=True).distinct()
    found = {n for n in names if n.removeprefix("fx.").isdigit()}
    return sorted(found, key=lambda n: int(n.removeprefix("fx.")))


# 為替の画面で一度にグラフに出せる通貨の数（UI-130）。線の色は 10 色。統計の系列の API が 1 回に
# 読む名前の数（reports.MAX_NAMES）に、通貨ごとの 4 つのグラフと国全体のグラフが収まる数でもある
CHART_CURRENCIES = 10


def chart_currencies(island: m.Island, data: dict[str, Any]) -> list[dict[str, Any]]:
    """為替の画面の「推移」で、グラフに出す通貨を選ぶ欄の並び（UI-130）: レートの記録が残っている
    通貨。使っている通貨 used（貿易圏の決済通貨と契約の通貨）を前に置き、初めから出しておく shown
    （CHART_CURRENCIES まで）。data は fx_data の中身。"""
    rows = {row["currency"]: row for row in (*data["cross"], *data["rates"])}
    out = []
    for name in rate_names(island):
        key = int(name.removeprefix("fx."))
        row = rows.get(key)
        label = row["name"] if row else display.currency_name(key)
        out.append({"id": key, "name": label, "used": bool(row and row.get("uses"))})
    out.sort(key=lambda c: not c["used"])
    for i, c in enumerate(out):
        c["shown"] = c["used"] and i < CHART_CURRENCIES
    return out


def fx_data(
    island: m.Island,
    mine: bool,
    currency: str,
    start: Any = None,
    end: Any = None,
    history: bool = True,
) -> dict[str, Any]:
    """為替と国際収支の API の中身。だれにでも使っている通貨のレート（と、ほかの通貨の目安の
    レート）、国全体の数、レートと貿易収支の推移を、持ち主には外貨の持ち高（政府・中央銀行・商社
    など）と、自国通貨を持つ外国の主体（非居住者の預金）の内訳も返す。

    start・end は推移のターンの範囲（reports.turn_range と同じ。決めなければ直近の 120 ターン）。
    history が偽なら推移を省く（画面はグラフを統計の系列の API で読むので）。"""
    config = get_game().config
    world = island.world
    turn, stats = display.latest_stats(island)
    islands = directory(world)
    state = world_state(world)
    trading = trading_islands(world)
    here = trading.get(island.id) or island_from_row(island)
    uses = _uses(state, island.id)
    previous = _previous_rates(island, turn)
    rates = []
    for key, e in sorted(fxrates.rates(here).items(), key=lambda kv: int(kv[0])):
        other = int(key)
        row: dict[str, Any] = {
            "currency": other,
            "name": _currency(islands, other),
            "symbol": islands.get(other, {}).get("symbol", ""),
            "island_name": _name(islands, other),
            "rate": e / BASIS,  # 相手の通貨 1 が自国通貨でいくらか
            "inverse": BASIS / e if e else None,  # 自国通貨 1 が相手の通貨でいくらか
            "uses": uses.get(other, []),
        }
        before = previous.get(f"fx.{key}")
        if before:
            row["change"] = _percent(e / BASIS, before, 2)
        # 前のターンに市場で売りと買いに出ていた外貨の量（中央銀行の注文を除く。UI-80。記録の
        # 前のターンは None）
        recorded = 0 if "fx.book" in stats else None  # 0 は書かないので、記録したターンなら 0
        row["offered"] = stats.get(f"fx.offered.{key}", recorded)
        row["wanted"] = stats.get(f"fx.wanted.{key}", recorded)
        rates.append(row)
    world_view = WorldState(
        turn=world.turn,
        seed=world.seed,
        islands={**trading, island.id: here},
        ext={KEY: {"blocs": state["blocs"]}},
    )
    cross = []
    for other in sorted(trading):
        if other == island.id or fxrates.has_rate(here, other):
            continue
        e = fxrates.cross(world_view, here, other)
        cross.append(
            {
                "currency": other,
                "name": _currency(islands, other),
                "symbol": islands.get(other, {}).get("symbol", ""),
                "island_name": _name(islands, other),
                "rate": e / BASIS if e else None,
            }
        )
    data: dict[str, Any] = {
        "island": island.id,
        "mine": mine,
        "turn": turn,
        "currency": currency,
        "currency_name": _currency(islands, island.id),
        "band": config.get("fx.band"),  # 1ターンに動ける幅（割合）
        "rates": rates,
        "cross": cross,
        **reports.stats_part(stats, FX_STATS),
        "bop": reports.stats_part(stats, BOP_STATS),
    }
    if history:
        first, last = reports.turn_range(island, start, end)
        names = rate_names(island) + FX_HISTORY
        data["history"] = reports.series(island, names, first, last, mine)
    if mine:
        data["holdings"] = holding_rows(here, islands)
        data["nonresident"] = nonresident_rows(island, here, islands)
        data["swaps"] = swap_view(world_view, here, islands, _previous_swaps(island, turn, stats))
        data["policy"] = fx_policy_view(here, islands, trading, rates, data["swaps"]["room"])
        data["foreign_bonds"] = foreign_bond_rows(here, islands)
    return data


def _previous_swaps(
    island: m.Island, turn: int | None, stats: dict[str, float]
) -> dict[str, float | None]:
    """融通で借りている額と貸している額の、1 ターンの増加（自国通貨。前のターンの記録がなければ
    None）。"""
    names = ("fx.swap.borrowed", "fx.swap.lent")
    if turn is None:
        return dict.fromkeys(names)
    rows = dict(island.stats.filter(turn=turn - 1, name__in=names).values_list("name", "value"))
    return {
        name: stats[name] - rows[name] if name in rows and name in stats else None for name in names
    }


def fx_policy_view(
    here: IslandState,
    islands: dict[int, dict[str, Any]],
    trading: dict[int, IslandState],
    rates: list[dict[str, Any]] | None = None,
    room: int | None = None,
) -> dict[str, Any]:
    """為替と資本取引の政策（フェーズ3-3）: 資本取引の制限、市中銀行が国債を新しく買わない国
    （FX-120）、中央銀行の介入と固定相場、外国の国債の売り買いの命令。命令の入力に使う一覧（相手の
    通貨と、国債を出している国）も返す。通貨の一覧には前のターンに市場で売りと買いに出ていた量
    （rates の offered・wanted）と、融通で借りられる残り（room。自国通貨）をその通貨に直した額を
    添える（介入の欄の目安と確かめ。UI-80）。"""
    market = {r["currency"]: r for r in rates or []}

    def currency_row(key: str) -> dict[str, Any]:
        cid = int(key)
        row = market.get(cid, {})
        e = fxrates.rate(here, cid)
        return {
            "id": cid,
            "name": _currency(islands, cid),
            "offered": row.get("offered"),
            "wanted": row.get("wanted"),
            "swap_room": room * BASIS // e if room is not None and e > 0 else None,
        }

    defs = get_game().defs
    config = get_game().config
    rules = here.policy
    regime = here.regime.get("economy", "")
    mode = policy.capital_controls(here, defs)
    peg_band = config.get("fx.peg_band")
    return {
        "capital_controls": mode,
        "capital_name": CAPITAL_NAMES.get(mode, mode),
        "capital_default": not rules.capital_controls,
        # 市中銀行が国債を新しく買わない国（FX-120）
        "bank_bond_bans": [{"id": i, "name": _name(islands, i)} for i in rules.bank_bond_bans],
        "regime_name": defs.name("regimes", regime, display.defs_lang(defs)) if regime else "",
        "cb_independent": rules.cb_independent,
        "interventions": [
            {
                "currency": int(key),
                "name": _currency(islands, int(key)),
                "amount": abs(amount),
                "side": gettext("買う") if amount > 0 else gettext("売る"),
            }
            for key, amount in sorted(rules.fx_intervention.items(), key=lambda kv: int(kv[0]))
        ],
        "pegs": [
            {
                "currency": int(key),
                "name": _currency(islands, int(key)),
                "rate": rate / BASIS,
                "low": rate * (1 - peg_band) / BASIS,
                "high": rate * (1 + peg_band) / BASIS,
            }
            for key, rate in sorted(rules.fx_peg.items(), key=lambda kv: int(kv[0]))
        ],
        "peg_band": peg_band * 100,  # 固定相場の幅（%）
        # 介入の効き方の注意（W-255。命令の定義の caution と同じ）
        "intervention_caution": gettext(display.ORDER_CAUTIONS["set_fx_intervention"]),
        "bond_orders": [
            {
                "holder": holder,
                "holder_name": BOND_HOLDER_NAMES.get(holder, holder),
                "issuer": int(key),
                "issuer_name": _name(islands, int(key)),
                "currency_name": _currency(islands, int(key)),
                "amount": abs(amount),
                "side": gettext("買う") if amount > 0 else gettext("売る"),
            }
            for holder, issuers in sorted(rules.foreign_bonds.items())
            for key, amount in sorted(issuers.items(), key=lambda kv: int(kv[0]))
        ],
        "currencies": [
            currency_row(key) for key in sorted(fxrates.rates(here), key=int) if int(key) != here.id
        ],
        "issuers": [
            {"id": i, "name": _name(islands, i), "currency_name": _currency(islands, i)}
            for i in sorted(trading)
            if i != here.id
        ],
    }


def foreign_bond_rows(
    here: IslandState, islands: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    """島の政府・中央銀行・市中銀行が持つ外国の国債（発行した国ごと。額面と時価はその国の通貨、
    値打ちは今のレートで自国通貨に直した額）。"""
    out = []
    for row in abroad.view(here):
        holder = row["holder"]
        key = holder if holder in (ledger.GOV, ledger.CB) else abroad.BANKS
        out.append(
            {
                "holder": key,
                "holder_name": BOND_HOLDER_NAMES[key],
                "issuer": row["issuer"],
                "issuer_name": _name(islands, row["issuer"]),
                "symbol": islands.get(row["issuer"], {}).get("symbol", ""),
                "face": row["face"],
                "value": row["value"],
                "own": row["own"],
            }
        )
    merged: dict[tuple[str, int], dict[str, Any]] = {}
    for r in out:  # 市中銀行はまとめる
        slot = merged.setdefault((r["holder"], r["issuer"]), {**r, "face": 0, "value": 0, "own": 0})
        for k in ("face", "value", "own"):
            slot[k] += r[k]
    order = {ledger.GOV: 0, ledger.CB: 1, abroad.BANKS: 2}
    return sorted(merged.values(), key=lambda r: (order[r["holder"]], r["issuer"]))


def swap_room(here: IslandState, config: Any) -> dict[str, Any]:
    """貿易の概要に出す中央銀行どうしの融通の残り（W-343。為替のタブの頭の「中央銀行どうしの
    融通の残り」と同じ数）: 借りている額・まだ借りられる額（GDP の記録がなければ None で上限
    なし）・借りられる限度額（swap_limit）・貸している額。どれも自国通貨。"""
    borrowed = swap.debt_value(here)
    room = swap.quota_room(here, config)
    lent = sum(
        fxrates.to_own(here, int(key), amount)
        for key, borrowers in swap.lent(here).items()
        for amount in borrowers.values()
    )
    return {
        "borrowed": borrowed,
        "room": room,
        "limit": swap_limit(here),
        "lent": lent,
    }


def _swap_guard_share(here: IslandState) -> float | None:
    """借りの再編（FX-92）を受けて借りられる枠を絞っている年のうちなら、絞る割合
    （fx.swap_relief.guard_share）。そうでなければ None。"""
    if here.ext.get(KEY, {}).get(swap.RELIEF_LEFT, 0) <= 0:
        return None
    return (get_game().config.get("fx.swap_relief") or {}).get("guard_share", 1)


def swap_limit(here: IslandState) -> int | None:
    """融通で借りられる額の合計の上限（自国通貨）。借りている額を引く前の枠そのもので、
    hakoniwa_core/trade/swap.py の quota_room と同じ数え方（年の GDP × fx.swap_quota。借りの再編を
    受けた島は、決めた年数のあいだ guard_share を掛けて絞る）。GDP の記録がなければ None（上限なし。
    建国の最初のターン）。

    前は「借り＋まだ借りられる額」で出していて、借りが枠を超えた国（自国の通貨が安くなって借りの
    値打ちが膨らんだ、GDP が減った）では借りと同じ額に見えた（掲示板 t/25 #157）。画面と API の
    出し方だけで、枠の計算は変えない。"""
    gdp = debt.annual_gdp(here.economy)
    if gdp <= 0:
        return None
    limit = part(gdp, to_basis(get_game().config.get("fx.swap_quota")))
    guard = _swap_guard_share(here)
    if guard is not None:
        limit = part(limit, to_basis(guard))
    return limit


def swap_quota_percent(here: IslandState) -> float:
    """swap_limit の、年の GDP に対する割合（%。小数 2 桁に丸める）。枠を絞っている年は絞った
    割合。"""
    share = get_game().config.get("fx.swap_quota")
    guard = _swap_guard_share(here)
    return round(share * (guard if guard is not None else 1) * 100, 2)


def swap_view(
    world_view: WorldState,
    here: IslandState,
    islands: dict[int, dict[str, Any]],
    changes: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    """中央銀行どうしの融通（フェーズ3-3 の続き。hakoniwa_core/trade/swap.py）: 借りている相手と
    貸している相手ごとの額（その通貨と、自国通貨に直した額）と金利（年率 %）、ほかの外貨でも返す
    貸し借りか（repay_other。通貨を発行した国が休止中か持ち主のいない国。FX-104）とその累計、まだ
    借りられる額と、決済通貨を発行した国なら、まだ新しく作って貸せる額。上限の割合は %。為替の
    タブの頭に出す借りの限度額（limit。swap_limit）と貸している額（lent）、1 ターンの増加
    （changes。UI-80）も。"""
    config = get_game().config
    view = swap.view(world_view, here, config)
    for field, rows in (("lender", view["owed"]), ("borrower", view["lent"])):
        for row in rows:
            other = row[field]
            row["name"] = _currency(islands, row["currency"])
            row["symbol"] = islands.get(row["currency"], {}).get("symbol", "")
            row["other_name"] = _name(islands, other)
            # 発行した国が新しく作って貸した分（借りた側では貸し手が、貸した側では通貨が自国）
            maker = other if field == "lender" else here.id
            row["issued"] = row["currency"] == maker
            row["rate"] = row["rate"] * 100 / BASIS
    view["quota"] = swap_quota_percent(here)
    view["issuer_share"] = config.get("fx.swap_issuer_share") * 100
    view["limit"] = swap_limit(here)
    view["lent_total"] = sum(row["own"] for row in view["lent"])
    view["repay_other"] = any(row["repay_other"] for row in view["owed"] + view["lent"])
    changes = changes or {}
    view["borrowed_change"] = changes.get("fx.swap.borrowed")
    view["lent_change"] = changes.get("fx.swap.lent")
    return view


def holding_rows(here: IslandState, islands: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """外貨の持ち高を、政府・中央銀行・商社など（施設の合計）に分けて通貨ごとに。量は外貨の額、
    帳簿の値打ち（手に入れたときの自国通貨）と今の値打ち（今のレートで自国通貨に直した額）。
    政府の外貨を国庫直轄の商社の分と分けて持つ島（FX-115）は、その分も別の行にする。
    中央銀行の行には、計画経済の国営の商社の預かり（FX-83。中央銀行は使わない）があれば
    deposits。"""
    rates = fxrates.rates(here)
    groups: dict[str, dict[str, list[int]]] = {}
    for entity, currencies in sorted(fxmoney.holdings(here).items()):
        holder = entity if entity in HOLDER_NAMES else FACILITIES
        for key, (amount, book) in currencies.items():
            slot = groups.setdefault(holder, {}).setdefault(key, [0, 0])
            slot[0] += amount
            slot[1] += book
    out = []
    for holder in HOLDER_NAMES:
        if holder not in groups:
            continue
        rows = []
        for key, (amount, book) in sorted(groups[holder].items(), key=lambda kv: int(kv[0])):
            value = amount * rates.get(key, BASIS) // BASIS
            rows.append(
                {
                    "currency": int(key),
                    "name": _currency(islands, int(key)),
                    "symbol": islands.get(int(key), {}).get("symbol", ""),
                    "amount": amount,
                    "book_value": book,
                    "value": value,
                    "gain": value - book,
                }
            )
            if holder == ledger.CB and (kept := export_plan.deposits_held(here, int(key))):
                rows[-1]["deposits"] = kept
        out.append(
            {
                "holder": holder,
                "name": HOLDER_NAMES[holder],
                "currencies": rows,
                "value": sum(r["value"] for r in rows),
            }
        )
    return out


def nonresident_rows(
    island: m.Island, here: IslandState, islands: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    """自国通貨を持つ外国の主体（中央銀行に置いた非居住者の預金）を、持ち主の島ごとに。国庫直轄の
    商社の貿易の分（FX-115）は、商社などに数える。"""
    load_money(
        {island.id: here},
        Account.objects.filter(island=island, name__startswith="nr:"),
    )
    out = []
    for owner, entities in sorted(fxmoney.nonresident_deposits(here).items()):
        parts = {ledger.GOV: 0, ledger.CB: 0, FACILITIES: 0}
        for entity, amount in entities.items():
            parts[entity if entity in parts else FACILITIES] += amount
        out.append(
            {
                "island": owner,
                "name": _name(islands, owner),
                "gov": parts[ledger.GOV],
                "cb": parts[ledger.CB],
                "facilities": parts[FACILITIES],
                "total": sum(parts.values()),
            }
        )
    return out
