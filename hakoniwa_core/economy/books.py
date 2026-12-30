"""このターンのお金と物の流れの記録。施設の帳簿・決算・GDP をここから作ります。

段はお金を払うたびに、施設ごとの収支の項目（sales・purchases・wages など）か、家計・工事・
国の倉庫・政府の項目に額を足します。施設の在庫の出入り（作った・使った・買った・売った・
傷んだ量）も財ごとに足し、在庫の増減の値打ちはそのターンの値段で数えます（商社の荷は、
trade.cargo_at_cost が入なら買った値段で数えます。FX-106。決算の段が差し替える）。
取り壊しで倉庫に戻した物のような「持ち主が変わるだけ」の動きは数えません。

GDP（生産の側）= 施設の付加価値（売上 − 仕入れ − 電気代 − 払った運賃 + 在庫の増減）
               ＋ 工事の作業員の賃金 ＋ 公務員の賃金
               ＋ 自給の農家が作って市場で売った物（家計の生産。PO-63）
GDP（支出の側）= 家計の消費（食料・消費財・電気・運賃）＋ 住宅の資材
               ＋ 工事（資材・運賃・作業員の賃金・土木業者への請負の代金）＋ 施設の在庫の増減
               ＋ 国の倉庫の買い入れ − 売り渡し ＋ 公務員の賃金
               ＋ 学校と大学の教材（代金・運賃。フェーズ2-3）
               ＋ 輸出 − 輸入（貿易圏の市場・二国間契約・海外の商人。フェーズ3-1）
売り買いの代金と運賃は払う側と受け取る側の両方に同じ額を足すので、2つは一致します。
輸出と輸入は、商社の売上・仕入れ（圏の市場の代金を、そのターンの為替で自国通貨に直した額）と同じ額を
TRADE の部門に足します。
銀行の利ざやはフェーズ2では入れません（銀行の職員の賃金は、家計への移転として扱う）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hakoniwa_core.defs import Defs
from hakoniwa_core.state import IslandState
from hakoniwa_core.units import money_of

# 施設の収支の項目
SALES = "sales"
PURCHASES = "purchases"
WAGES = "wages"
ELECTRICITY = "electricity"
FREIGHT = "freight"
INVENTORY = "inventory_change"
DEPRECIATION = "depreciation"
INTEREST = "interest"
TAX = "tax"
DIVIDEND = "dividend"
CAPITAL = "capital_injection"
SUBSIDY = "subsidy"  # 受け取った補助金（フェーズ2-2。輸出補助もここ。フェーズ3-3）
TARIFF = "tariff"  # 払った関税（フェーズ3-3。損益の費用。付加価値には入れない）
WRITE_OFF = "write_off"  # 銀行の貸し倒れ（損失）
REALIZED = "bond_realized"  # 銀行の国債を売った・償還された・切り下げられた損益（実現損益）
VALUATION = "valuation"  # 銀行の国債のまだ売っていない評価損益の増減（損益に入れない）
PROFIT = "profit"
# 施設の economy の欄: 決算（accounts）の後の段で入った売上と仕入れ {項目: 額}。その月の統計
# （GDP）にはその月の帳簿で入り、損益には次の月の決算で足して消す（株の売買の手数料。設計書 16
# SM-10）
LATE = "late_items"

# 施設でない部門
HOUSEHOLDS = "households"  # 項目: goods, electricity, freight, housing, tax
# 項目: materials, freight, wages, contracted（土木業者への請負の代金。W-270）
CONSTRUCTION = "construction"
WAREHOUSE = "warehouse"  # 項目: purchases, sales
GOVERNMENT = "government"  # 項目: wages（公務員）、goods・freight（学校と大学の教材）
# 項目: interest（受け取った利子 − 払った利子）、bond_realized（国債の実現損益）、
# valuation（国債のまだ売っていない評価損益の増減）
CENTRAL_BANK = "central_bank"
TRADE = "trade"  # 項目: exports（輸出）、imports（輸入）。フェーズ3-1
SUBSISTENCE = "subsistence"  # 項目: sales（自給の農家が作って市場で売った穀物。PO-63）
# TRADE の品目ごとの内訳（W-72）。項目: exports.<財>・imports.<財>。他国の船を借りた運賃の収入は
# 財でないので exports.freight
TRADE_GOODS = "trade_goods"
# TRADE の相手ごとの内訳（#5455）。項目: <相手>.exports・<相手>.imports と、その品目ごとの
# <相手>.exports.<財>・<相手>.imports.<財>。<相手> は相手の島の番号か、海外の商人は
# "merchant"。圏の市場の約定も、清算で決まった実際の相手の島で記録する（#5605）
TRADE_PARTNERS = "trade_partners"
PARTNER_MERCHANT = "merchant"
PARTNER_FOREIGN_CARRIER = "foreign_carrier"  # 外国の船（FX-88）
# TRADE の相手ごとの経路の内訳（#5605）。項目: <相手>.exports.<経路>・<相手>.imports.<経路>。
# 経路は圏の市場（bloc）・二国間契約（contract）・海外の商人（merchant）
TRADE_PARTNER_ROUTES = "trade_partner_routes"
ROUTE_BLOC = "bloc"
ROUTE_CONTRACT = "contract"
ROUTE_MERCHANT = "merchant"
FREIGHT_ITEM = "freight"
FX_REALIZED = "fx_realized"  # 施設の外貨を売った損益（為替の実現損益。フェーズ3-1）
# 国と国営の施設どうしの売り買いで、国の決めた値段が原価を超えた分（UI-136。GDP だけから引く）。
# 項目: facility:<施設の番号>（付加価値に足す額）と spend:<GDP の支出の項目>（支出に足す額）
OVER_COST = "over_cost"


def _flows(island: IslandState) -> dict:
    return island.scratch.setdefault("flows", {"facilities": {}, "sectors": {}, "stock": {}})


def add(island: IslandState, facility: int, item: str, amount: int) -> None:
    """施設 facility の収支の項目 item に amount を足す。"""
    if amount:
        items = _flows(island)["facilities"].setdefault(facility, {})
        items[item] = items.get(item, 0) + amount


def add_sector(island: IslandState, sector: str, item: str, amount: int) -> None:
    if amount:
        items = _flows(island)["sectors"].setdefault(sector, {})
        items[item] = items.get(item, 0) + amount


def add_trade(island: IslandState, item: str, good: str, amount: int) -> None:
    """貿易（TRADE）の項目 item（exports・imports）と、その品目ごとの内訳（TRADE_GOODS）に足す。"""
    add_sector(island, TRADE, item, amount)
    add_sector(island, TRADE_GOODS, f"{item}.{good}", amount)


def add_partner_trade(
    island: IslandState,
    partner: str,
    item: str,
    good: str,
    amount: int,
    route: str | None = None,
) -> None:
    """貿易の相手ごとの内訳（TRADE_PARTNERS）に足す（#5455）。add_trade と同じ額を、相手と
    品目ごとに分けて記録するだけで、計算は変えない。route を渡すと、経路ごとの内訳
    （TRADE_PARTNER_ROUTES）にも同じ額を足す（#5605）。"""
    if amount:
        add_sector(island, TRADE_PARTNERS, f"{partner}.{item}", amount)
        add_sector(island, TRADE_PARTNERS, f"{partner}.{item}.{good}", amount)
        if route is not None:
            add_sector(island, TRADE_PARTNER_ROUTES, f"{partner}.{item}.{route}", amount)


def stock_moved(island: IslandState, facility: int, good: str, qty: int) -> None:
    """施設の在庫の出入り（入れば正、出れば負）。"""
    if qty:
        goods = _flows(island)["stock"].setdefault(facility, {})
        goods[good] = goods.get(good, 0) + qty


def facility_items(island: IslandState) -> dict[int, dict[str, int]]:
    return _flows(island)["facilities"]


def sector(island: IslandState, name: str) -> dict[str, int]:
    return _flows(island)["sectors"].get(name, {})


def stock_flows(island: IslandState) -> dict[int, dict[str, int]]:
    """施設ごと・財ごとの在庫の出入りの量（入れば正）。"""
    return _flows(island)["stock"]


def note_over_cost(island: IslandState, seller: int | None, buyer: int | str, amount: int) -> None:
    """UI-136: 国と国営の施設どうしの売り買いで原価を超えた分 amount を、GDP から引くために残す。
    seller は売った施設の番号（国の倉庫が売ったなら None）、buyer は買った施設の番号か、GDP の支出の
    項目（construction・government・warehouse）。施設どうしなら足し引き 0 で、産業の分けだけが
    動く。"""
    if amount <= 0:
        return
    sold = "spend:warehouse" if seller is None else f"facility:{seller}"
    add_sector(island, OVER_COST, sold, amount if seller is None else -amount)
    if isinstance(buyer, int):
        add_sector(island, OVER_COST, f"facility:{buyer}", amount)
    else:
        add_sector(island, OVER_COST, f"spend:{buyer}", -amount)


def inventory_changes(island: IslandState, prices: Mapping[str, int]) -> dict[int, int]:
    """施設ごとの在庫の増減の値打ち（そのターンの値段で）。"""
    out = {}
    for facility, goods in _flows(island)["stock"].items():
        out[facility] = sum(money_of(prices.get(g, 0), q) for g, q in sorted(goods.items()))
    return out


def value_added(items: Mapping[str, int]) -> int:
    """施設の付加価値（在庫の増減は items の inventory_change に入れておく）。"""
    return (
        items.get(SALES, 0)
        - items.get(PURCHASES, 0)
        - items.get(ELECTRICITY, 0)
        - items.get(FREIGHT, 0)
        + items.get(INVENTORY, 0)
    )


def operating_margin(items: Mapping[str, int]) -> int:
    """決算の営業収支（在庫増減を含む。利子・減価償却・売却損益などを入れる前）。"""
    return value_added(items) - items.get(WAGES, 0) + items.get(SUBSIDY, 0) - items.get(TARIFF, 0)


def gdp_gap(production: int, spending: int, floor: int) -> float:
    """生産の側と支出の側の GDP の差の割合（関門で見る。Codex のレビュー A08）。

    分母は2つの絶対値の大きい方で、floor（1人の1ターンの賃金など、小さすぎる額）より小さくしない。
    片方だけが 0 のときや、両方が負のとき、符号が違うときも、差を見逃さない（0 なら一致）。
    """
    return abs(production - spending) / max(abs(production), abs(spending), floor, 1)


_GDP_FACILITY_SECTORS = {
    "industry": "manufacturing",
    "power": "power",
    "construction": "construction",
    "commerce": "services",
    "transport": "transport_trade",
    "trade": "transport_trade",
}


def _gdp_sector(spec: Mapping[str, Any]) -> str:
    if spec.get("public_service"):
        return "government"
    category = spec.get("category")
    # 建材工場など、経験の分類（industry）が鉱業でも、工場（category: industry）は製造業。
    if category == "primary" and spec.get("industry") in {"agriculture", "mining"}:
        return spec["industry"]
    return _GDP_FACILITY_SECTORS.get(category, "other")


def gdp(
    island: IslandState, inventory: Mapping[int, int], *, defs: Defs | None = None
) -> tuple[int, int]:
    """このターンの GDP（生産の側, 支出の側）。inventory は inventory_changes の結果。

    記録の段から定義を渡すと、同じ足し算の内訳を統計にも残す。
    """
    facilities = facility_items(island)
    by_id = (
        {f.id: _gdp_sector(defs.facilities.get(f.kind, {})) for f in island.facilities}
        if defs is not None
        else {}
    )
    production = dict.fromkeys(
        (
            "agriculture",
            "mining",
            "manufacturing",
            "power",
            "construction",
            "services",
            "transport_trade",
            "government",
            "household_production",
            "other",
        ),
        0,
    )
    for facility, items in facilities.items():
        production[by_id.get(facility, "other")] += value_added(
            {**items, INVENTORY: inventory.get(facility, 0)}
        )
    for facility, change in inventory.items():
        if facility not in facilities:
            production[by_id.get(facility, "other")] += change
    hh = sector(island, HOUSEHOLDS)
    site = sector(island, CONSTRUCTION)
    store = sector(island, WAREHOUSE)
    gov = sector(island, GOVERNMENT)
    trade = sector(island, TRADE)
    production["construction"] += site.get("wages", 0)
    production["government"] += gov.get("wages", 0)
    production["household_production"] = sector(island, SUBSISTENCE).get("sales", 0)
    spending = {
        "households": hh.get("goods", 0) + hh.get("electricity", 0) + hh.get("freight", 0),
        "government": gov.get("wages", 0) + gov.get("goods", 0) + gov.get("freight", 0),
        "housing": hh.get("housing", 0),
        "construction": site.get("materials", 0)
        + site.get("freight", 0)
        + site.get("wages", 0)
        + site.get("contracted", 0),
        "inventory": sum(inventory.values()),
        "warehouse": store.get("purchases", 0) - store.get("sales", 0),
        "exports": trade.get("exports", 0),
        "imports": -trade.get("imports", 0),
    }
    for key, change in sector(
        island, OVER_COST
    ).items():  # 国の決めた値段が原価を超えた分（UI-136）
        side, name = key.split(":")
        if side == "facility":
            production[by_id.get(int(name), "other")] += change
        else:
            spending[name] += change
    if defs is not None:
        island.stats.update((f"gdp.prod.{key}", amount) for key, amount in production.items())
        island.stats.update((f"gdp.spend.{key}", amount) for key, amount in spending.items())
    return sum(production.values()), sum(spending.values())
