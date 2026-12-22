"""契約の荷の運賃の目安（タブ 19 の SH-06・SH-09。trade.contract_carriage）。

貿易の段が払う運賃は、その月に空いている船で決まります（modules/trade/carriage.py）。ここで出すのは、
申し込みの前に見比べるための目安で、船を手配する国の費用だけから数えます: 自分の船があれば自分の船の
運賃、なければ外国の船の運賃。留守を預かる政府と NPC ユーザーの返事、申し込みの画面が使います。
"""

from __future__ import annotations

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.military import naval
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.trade import cells, lighter_rate, shipping_of, ships, weight
from hakoniwa_core.units import QUANTITY_SCALE


def per_unit(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    good: str,
    seller: IslandState,
    buyer: IslandState,
    arranger: IslandState,
) -> int:
    """good 1 単位を、arranger の国が船を手配して seller から buyer へ運ぶ運賃の目安（arranger の
    通貨。戦争の危険とはしけの上乗せを含む）。船のいらない財は 0。"""
    load = weight(defs, good, QUANTITY_SCALE)
    if load <= 0:
        return 0
    shipping = shipping_of(arranger, config)
    if shipping is not None and ships.fleet(shipping) > 0:
        rate: float = ships.freight_rate(arranger, defs, config, shipping)
        flag = arranger.id
    else:
        rate = ships.full_rate(arranger, defs, config) * config.get("trade.foreign_carrier.rate")
        flag = naval.NO_FLAG
    freight = rate * load * cells(buyer, seller) / QUANTITY_SCALE
    freight *= lighter_rate(config, buyer, seller)
    route = naval.route_cells(world, buyer.id, seller.id)
    risk = naval.risk(world, defs, config, turn, buyer.id, route, flag=flag)
    return round(freight / (1 - min(risk, 0.95)))
