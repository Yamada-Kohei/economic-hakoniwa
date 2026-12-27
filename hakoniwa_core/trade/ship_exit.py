"""余った船の手放し（W-298。切り替え trade.ship_exit.enabled、既定は切。船の市場の設計 段 C）。

海運業は船を寿命まで持ち、使っていない船は替えないだけで、船余りのときに手放す道がなかった。現実の
海運は、運賃が運航費まで下がる不況が続くと、古い船から解撤（船を壊して鋼を再利用する）に回し、船腹を
減らす。この道を、貿易の段の初め（寿命の解体と在庫の船の船団入れの後）に 1 つ足す。

解体する船（trade.ship_exit）:

- 直近 idle_turns ターンの間、1 ターンも船が足りずに荷を残していない、造船所への注文も市場の
  買いもない、在庫の船もない。
- 直近 idle_turns ターンに航海に出ていた船の最大に margin を掛けて切り上げ、keep_ships を足した
  数を、船団が 1 隻以上超えている（超えた整数の隻数が余り。margin は、船を買い直して届くまでの間に
  荷が伸びる分の余裕。端数の船は手放さない）。
- 余りのうち、使い始めてから寿命の min_age 割を過ぎた古い船から、1 ターンに per_turn 隻まで。

解体した船の鋼（造船所の作り方の鋼の量 ÷ 船の産出 × salvage）は国の倉庫に入って市場に出る。国は
鋼の今の値段で海運業から買い取って払う（仕訳の種類 ship_scrap。現実の解撤業者が船の重さ × 鋼の
解撤価格で買うのと同じ。国庫直轄の海運業なら、代金は国庫に残る）。国庫が払えなければ解体しない。解体した船の割合は設備の額と償却済みの額から
除き（寿命の解体と同じ）、まだ償却していなかった分の損は運賃に乗せない（持ち主の負担）。

台帳（docs/design/09-trade.md の FX-95）。
"""

from __future__ import annotations

from hakoniwa_core import ledger, stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import Payer, entity_of, funds, is_stopped
from hakoniwa_core.state import IslandState, LogEntry
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade import send_to_market, shipping_of, ships
from hakoniwa_core.units import QUANTITY_SCALE, money_of

EXIT_SHORT = (
    "exit_short"  # 海運業の economy: 直近 idle_turns ターンの、船が足りずに荷を残したか（0・1）
)
EXIT_USED = "exit_used"  # 海運業の economy: 直近 idle_turns ターンの、航海に出ていた船の重さ
SCRAP_GOOD = "steel"  # 船体から戻る財（造船所の投入のうち、鋼）


def enabled(config: GameConfig) -> bool:
    return bool(config.get("trade.ship_exit.enabled"))


def record_use(config: GameConfig, f) -> None:
    """ターンの終わりに、航海に出ていた船の重さを残す（運賃を決める close_turn が呼ぶ）。"""
    if not enabled(config):
        return
    keep = config.get("trade.ship_exit.idle_turns")
    f.economy[EXIT_USED] = [*f.economy.get(EXIT_USED, []), ships.busy(f)][-keep:]


def record_short(config: GameConfig, f, short: bool) -> None:
    """ターンの終わりに、船が足りずに荷を残したかを残す（貿易の段の _close が呼ぶ）。"""
    if not enabled(config):
        return
    keep = config.get("trade.ship_exit.idle_turns")
    f.economy[EXIT_SHORT] = [*f.economy.get(EXIT_SHORT, []), int(short)][-keep:]


def steel_per_ship(defs: Defs, config: GameConfig) -> int:
    """船 1 隻（1000 分の 1 隻で 1000）を作るのに造船所が使う鋼（1000 分の 1 単位）。造船所の
    標準の作り方の投入 ÷ 産出。造船所がなければ 0。"""
    good = config.get("trade.ship_good")
    for kind in sorted(defs.facilities):
        recipe = defs.facilities[kind]["recipes"].get("default")
        made = recipe["outputs"].get(good, 0) if recipe else 0
        if made > 0:
            return recipe["inputs"].get(SCRAP_GOOD, 0) * QUANTITY_SCALE // made
    return 0


def spare_ships(island: IslandState, config: GameConfig, f) -> int:
    """余っている船（1000 分の 1 隻）。条件が揃っていなければ 0。"""
    settings = config.get("trade.ship_exit")
    history = f.economy.get(EXIT_USED, [])
    if len(history) < settings["idle_turns"]:
        return 0
    if any(f.economy.get(EXIT_SHORT, [1])) or f.economy.get("ships_wanted", 0) > 0:
        return 0
    held = stock.total(f.stock, config.get("trade.ship_good"))
    if ship_orders.on_order(island, f) > 0 or held > 0:
        return 0
    # 要る船 = 直近の最大に余裕（margin。船が届くまでの伸び）を掛けて切り上げ、keep_ships を足した数
    peak = ships.ships_of_load(config, max(history)) * (1 + settings["margin"])
    need = (
        -(-round(peak) // QUANTITY_SCALE) * QUANTITY_SCALE + settings["keep_ships"] * QUANTITY_SCALE
    )
    spare = ships.fleet(f) - need
    return max(0, spare // QUANTITY_SCALE * QUANTITY_SCALE)  # 1 隻に満たない端数は手放さない


def exit_idle(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> int:
    """余った古い船を解体して、鋼を国の倉庫へ戻し、国が買い取って払う。解体した量
    （1000 分の 1 隻）を返す。"""
    if not enabled(config):
        return 0
    f = shipping_of(island, config)
    if f is None or not f.built or is_stopped(f):
        return 0
    settings = config.get("trade.ship_exit")
    spare = min(spare_ships(island, config, f), settings["per_turn"] * QUANTITY_SCALE)
    per_ship = steel_per_ship(defs, config)
    if spare <= 0 or per_ship <= 0:
        return 0
    old = settings["min_age"] * config.get("trade.ship_life")
    price = island.economy.prices.get(SCRAP_GOOD, 0)
    payer = Payer(ledger.GOV, "trade")
    entity = entity_of(config, f)  # 国庫直轄の海運業なら国庫（口座を持たない。FX-116）
    before = ships.fleet(f)
    keep, gone, steel, paid = [], 0, 0, 0
    for since, qty in sorted(f.economy.get("fleet", []), key=lambda e: e[0]):
        take = min(qty, spare - gone) if turn - since >= old else 0
        if take > 0:
            salvage = round(per_ship * take / QUANTITY_SCALE * settings["salvage"])
            value = money_of(price, salvage)
            if funds.available(island, payer) < value:
                take = 0  # 国庫が払えない船は手放さない
            else:
                funds.pay(island, payer, entity, value, "ship_scrap")
                gone += take
                steel += salvage
                paid += value
        if qty - take > 0:
            keep.append([since, qty - take])
    if gone <= 0:
        return 0
    f.economy["fleet"] = keep
    capital, done = f.economy.get("capital", 0), f.economy.get("depreciated", 0)
    f.economy["capital"] = capital - capital * gone // before
    f.economy["depreciated"] = done - done * gone // before
    if steel > 0:
        stock.put_batches(island.warehouse, SCRAP_GOOD, [[turn, steel]])
        send_to_market(island, SCRAP_GOOD, steel)
    island.log.append(
        LogEntry(
            "ships_exited",
            {"count": gone / QUANTITY_SCALE, "steel": steel / QUANTITY_SCALE, "price": paid},
        )
    )
    stats = island.stats
    stats["trade.ships_exited"] = stats.get("trade.ships_exited", 0) + gone
    return gone
