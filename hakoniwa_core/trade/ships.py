"""港と海運業（フェーズ3-1）。

海運業（島に1つ、マスを持たない）は輸送船を設備として持ちます（``economy["fleet"]``: [使い始めた
ターン, 1000 分の 1 隻] の組）。1 隻で 1 航海に trade.ship_capacity トン運べ、航海に出ている
船の数に合わせて船員（trade.ship_crew）を雇います（港につないでいる船は少しの船員で守る）。船は
trade.ship_life ターン使ったら解体します。市場で買った船（造船所の船や輸入した船）は、在庫から
船団に移して使い始めます。

荷は買う側の島の船で運びます。船は空で売り手の港へ行き、積んで戻ります。往復の間（片道の 2 倍）は、
実際に走る時間（区画 ÷ 船の速さ）の分の船を使います（``economy["busy"]``: 荷の番号 → 使っている
重さ。荷の重さ × 区画 ÷（片道のターン数 × 船の速さ）。近い島へは 1 ターンに何度も行き来できる）。
船出のときに、その船の往復の分の燃料
（trade.ship_fuel。1隻1ターンあたり）を使います。燃料が足りなければ、その分だけ運べる重さが減ります。
trade.ship_fuel に財が複数あれば、どれか1つで動きます（フェーズ3-2 から燃料と石炭）。使うときも買う
ときも、今の値段で1隻1ターンあたりの費用が安い財から先にします。

運賃は「荷 1 トン × 区画 1 つ」あたりで、（1 + trade.cost_markup）×（運航費 ＋ 資本費 ×
min(1, 2u)）÷ 1 隻を 1 ターン全部使ったときに運ぶ量です（タブ 9 FX-74。2026-11-12、W-233）。運航費は
1 隻 1 ターンの船員の賃金と一番安い燃料、資本費は直近 trade.cost_turns ターンの船の傷みと沈んだ船の
値段 ÷ 延べ隻数、u は同じターンの運んだ量 ÷ 船団を全部使ったときの量。船が余れば運航費まで下がり、
半分より多く使えば、船の傷みまで回収する全部の費用で止まります。

船に払う一番高い値段（タブ 9 FX-110。trade.foreign_carrier.caps_ship_price、既定は入）は、
寿命まで休まず使った船の費用が、外国の船（FX-88）を借りる運賃と同じになる値段です（most_to_pay）。

港は荷の積み下ろしを 1 ターンに trade.port_capacity トンまで扱い、直近の扱った量の平均 ×
trade.port_labor 人を雇います。使用料は荷 1 トンあたり
「trade.port_labor × 平均賃金 ×（1 + trade.cost_markup）」です。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import books, recycling
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.state import Facility, IslandState, LogEntry
from hakoniwa_core.trade import ports_of, shipping_of
from hakoniwa_core.units import (
    QUANTITY_SCALE,
    from_milli,
    money_of,
    round_money,
    scale_price,
    to_milli,
)

MILLI = QUANTITY_SCALE
# 海運業の economy: 期日に届かないか、代金を払えない前注文を取り消したターン。船が船団に入ったら消す
# （SH-24。trade/orders.py の cannot_order）
FAILED = "ship_order_failed"


def contract_carriage_on(config: GameConfig) -> bool:
    """契約の荷の船の決まり（SH-01〜SH-10。trade.contract_carriage）が入か。"""
    return bool(config.get("trade.contract_carriage.enabled"))


def bloc_cheapest_ships_on(config: GameConfig) -> bool:
    """圏の市場の荷も、ほかの国の空いた船を運賃の安い順に使うか（SH-27。trade.bloc_cheapest_ships。
    契約の荷の船が切なら効かない）。"""
    return contract_carriage_on(config) and bool(config.get("trade.bloc_cheapest_ships"))


# --- 船の値段の上げ止め（FX-110） ----------------------------------------------------

BID = "ship_bid"  # 海運業の economy: このターンに市場で船を買いに出した値段（上げ止めが働く島だけ）


def charter_caps_price(island: IslandState, defs: Defs, config: GameConfig) -> bool:
    """海運業が、外国の船を借りるより高くつく値段では船を買わない島か（FX-110。
    trade.foreign_carrier.caps_ship_price）。借りる外国の船（FX-88）が来ない設定と、船の値段を政府が
    公定価格で決めている島（計画経済）では働かない。"""
    settings = config.get("trade.foreign_carrier")
    if not (settings.get("enabled") and settings.get("caps_ship_price", False)):
        return False
    return not (
        planning.is_planned(island, defs)
        and config.get("trade.ship_good") in planning.official(island)
    )


def abroad_price(island: IslandState, defs: Defs, config: GameConfig) -> int:
    """外国の船会社が船 1 隻を買う値段（島の通貨）: 初めの値段 × 島の物価。海外の商人（FX-27）と同じ
    見方で、外国の値段は島の中の品薄では動かない。"""
    base = initial_prices(defs, config, base_resources(island))
    level = price_level(island.economy, config)
    return scale_price(base.get(config.get("trade.ship_good"), 1), level)


def most_to_pay(island: IslandState, defs: Defs, config: GameConfig) -> int | None:
    """海運業が船 1 隻に払う一番高い値段（FX-110）: 船を寿命まで休まず使ったときの費用（運航費と船の
    傷み）が、同じ荷を外国の船（FX-88）に運ばせる運賃と同じになる値段。上げ止めの働かない島は
    None。"""
    if not charter_caps_price(island, defs, config):
        return None
    rate = config.get("trade.foreign_carrier.rate")
    life = config.get("trade.ship_life")
    run = _ship_run_cost(island, config)
    # 運航費 + 値段 ÷ 寿命 = rate ×（運航費 + 外国の値段 ÷ 寿命）を、値段について解く
    return max(1, round_money(rate * abroad_price(island, defs, config) + (rate - 1) * run * life))


def ship_value(
    island: IslandState, defs: Defs, config: GameConfig, price: int | None = None
) -> int:
    """海運業から見た船 1 隻の値打ち: 値段 price（渡さなければ今の値段）。上げ止め（FX-110）の働く
    島では、払う一番高い値段まで（それより高い値段で買い替える人はいない）。"""
    if price is None:
        price = island.economy.prices.get(config.get("trade.ship_good"), 0)
    top = most_to_pay(island, defs, config)
    return price if top is None else min(price, top)


def stock_prices(island: IslandState, defs: Defs, config: GameConfig) -> dict[str, int]:
    """在庫の値打ちを数える値段の表: 島の今の値段。船だけは ship_value（FX-110）。島の値段が上限まで
    下がりきらないうちに、造船所の作った船や商社の運ぶ船が、誰も払わない値段でもうけや GDP に
    入らないようにする。"""
    prices, good = island.economy.prices, config.get("trade.ship_good")
    value = ship_value(island, defs, config)
    return prices if value == prices.get(good, 0) else {**prices, good: value}


# --- 船団 --------------------------------------------------------------------------


def fleet(f: Facility) -> int:
    """船の数（1000 分の 1 隻）。"""
    return sum(q for _, q in f.economy.get("fleet", []))


def add_ships(f: Facility, qty: int, turn: int) -> None:
    if qty > 0:
        f.economy.setdefault("fleet", []).append([turn, qty])


def capacity(config: GameConfig, f: Facility) -> int:
    """船団が1航海で運べる重さ（1000 分の 1 トン）。"""
    return fleet(f) * config.get("trade.ship_capacity")


def busy(f: Facility) -> int:
    """航海に出ている船の重さ（1000 分の 1 トン）。"""
    return sum(f.economy.get("busy", {}).values())


def free(config: GameConfig, f: Facility) -> int:
    return max(0, capacity(config, f) - busy(f))


def idle(config: GameConfig, f: Facility) -> bool:
    """空いている船があるか（燃料があるかは見ない）。1 隻の 100 分の 1 に届かない空きは、荷を積み
    きった後に端の丸めで残った分と見る。"""
    return free(config, f) * 100 >= config.get("trade.ship_capacity") * MILLI


def occupy(f: Facility, shipment: int, load: int) -> None:
    if load > 0:
        table = f.economy.setdefault("busy", {})
        table[str(shipment)] = table.get(str(shipment), 0) + load


def release(f: Facility, shipment: int) -> None:
    f.economy.get("busy", {}).pop(str(shipment), None)


def ships_wanted(config: GameConfig, f: Facility, turn: int) -> int:
    """海運業が市場で買う輸送船（1000 分の 1 隻。買って船団に入れる前の船があれば、その分を引く）。

    - 直近 trade.cost_turns ターンの半分以上で、船が足りずに荷を残していたら 1 隻（S2: 圏の市場や
      契約で約定した荷が、どの船にも載らなかったとき。前は空いている船を商社の狙う量と比べていた）。
    - 先回りの買い替え（回6。Codex E31）: 寿命まで trade.ship_order_turns ターン以内の船があれば、
      直近 trade.cost_turns ターンに一番多く航海に出ていた船の数から、寿命の来ない船の数を引いた
      分を、寿命の来る船の数まで買う（使っていない船は替えない。S1 の後は、ほかの国に貸して航海に
      出た船も数える）。
    """
    want = 0
    history = f.economy.get("ships_short", [])
    turns = config.get("trade.cost_turns")
    if len(history) >= turns and sum(history) * 2 >= len(history):
        want = MILLI
    life = config.get("trade.ship_life")
    ahead = config.get("trade.ship_order_turns")
    retiring = sum(q for since, q in f.economy.get("fleet", []) if turn + ahead - since >= life)
    if retiring > 0:
        used = ships_of_load(config, max(f.economy.get("used", []), default=0))
        want = max(want, min(retiring, used - (fleet(f) - retiring)))
    have = stock.total(f.stock, config.get("trade.ship_good"))
    return max(0, want - have)


def ships_of_load(config: GameConfig, load: int) -> int:
    """重さ load を運ぶ船の数（1000 分の 1 隻）。"""
    return load // max(1, config.get("trade.ship_capacity"))


def lose_ships(island: IslandState, config: GameConfig, f: Facility, qty: int) -> int:
    """沈んだ船 qty（1000 分の 1 隻）を古い順に船団から除く。設備の額と償却済みの額から沈んだ船の
    割合を除き、まだ償却していなかった分を船の傷みと同じ費用に数えて運賃に乗せる（close_turn）。除いた量を返す。"""
    before = fleet(f)
    taken = 0
    keep = []
    for since, q in sorted(f.economy.get("fleet", []), key=lambda e: e[0]):
        n = min(q, qty - taken)
        taken += n
        if q - n > 0:
            keep.append([since, q - n])
    f.economy["fleet"] = keep
    if before > 0 and taken > 0:  # 設備の額と償却済みの額から、沈んだ船の分の割合を除く
        capital, done = f.economy.get("capital", 0), f.economy.get("depreciated", 0)
        gone_capital, gone_done = capital * taken // before, done * taken // before
        f.economy["capital"] = capital - gone_capital
        f.economy["depreciated"] = done - gone_done
        f.economy["sunk_value"] = f.economy.get("sunk_value", 0) + max(0, gone_capital - gone_done)
    return taken


def commission(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> int:
    """海運業の在庫にある輸送船（市場で買った船）を船団に移す。移した量を返す。"""
    f = shipping_of(island, config)
    if f is None:
        return 0
    good = config.get("trade.ship_good")
    qty = stock.total(f.stock, good)
    if qty <= 0:
        return 0
    stock.take(f.stock, good, qty)
    # 船は設備（設備の額に足し、減価償却で費用にする）。GDP では買ったときの在庫の増えを、そのまま
    # 設備への投資として残す（在庫の減りに数えない）
    value = money_of(ship_value(island, defs, config), qty)
    f.economy["capital"] = f.economy.get("capital", 0) + value
    add_ships(f, qty, turn)
    f.economy.pop(FAILED, None)  # 船が入った: もう船を頼めている（SH-24）
    island.log.append(LogEntry("ships_commissioned", {"count": from_milli(qty)}))
    return qty


def scrap(island: IslandState, config: GameConfig, turn: int) -> int:
    """使えるターン数を過ぎた船を解体する。解体した量を返す。"""
    f = shipping_of(island, config)
    if f is None:
        return 0
    life = config.get("trade.ship_life")
    before = fleet(f)
    keep, gone = [], 0
    for since, qty in f.economy.get("fleet", []):
        if turn - since >= life:
            gone += qty
        else:
            keep.append([since, qty])
    if gone:
        f.economy["fleet"] = keep
        # 解体した船の割合を設備の額と償却済みの額から除く（固定資産の除却。FX-74。前は除かず、
        # 1 隻になっても解体した船の分の減価償却が続いた）
        capital, done = f.economy.get("capital", 0), f.economy.get("depreciated", 0)
        f.economy["capital"] = capital - capital * gone // before
        f.economy["depreciated"] = done - done * gone // before
        island.log.append(LogEntry("ships_scrapped", {"count": from_milli(gone)}))
        # 解体した船の鉄は都市鉱山へ（鉄くずと都市鉱山が入のとき。FM-88）
        recycling.discard(island, config, {config.get("trade.ship_good"): gone})
    return gone


# --- 燃料 --------------------------------------------------------------------------


def fuel_per_turn(config: GameConfig, load: int) -> dict[str, int]:
    """重さ load の荷を運ぶ船が1ターンに使う燃料（1000 分の 1 単位）。財が複数あれば、どれか1つ
    の量。"""
    ships = load / (config.get("trade.ship_capacity") * MILLI)
    return {
        g: round_money(to_milli(q) * ships + 0.999)
        for g, q in config.get("trade.ship_fuel").items()
    }


def fuel_order(config: GameConfig, prices: dict[str, int]) -> list[str]:
    """燃料の財を、1隻1ターンあたりの費用が安い順に（同じなら定義の順）。"""
    settings = config.get("trade.ship_fuel")
    names = list(settings)
    return sorted(names, key=lambda g: (prices.get(g, 0) * settings[g], names.index(g)))


def _ship_turns(config: GameConfig, f: Facility) -> float:
    """手元の燃料で動ける「船 1 隻 × 1 ターン」の数。"""
    total = 0.0
    for good, per_ship in config.get("trade.ship_fuel").items():
        need = to_milli(per_ship)
        if need > 0:
            total += stock.total(f.stock, good) / need
    return total


def fuel_room(config: GameConfig, f: Facility, turns: int) -> int:
    """手元の燃料で、turns ターンの航海に出せる重さ（1000 分の 1 トン）。"""
    if not any(to_milli(q) > 0 for q in config.get("trade.ship_fuel").values()) or turns <= 0:
        return capacity(config, f)
    return int(_ship_turns(config, f) / turns * config.get("trade.ship_capacity") * MILLI)


def burn(island: IslandState, config: GameConfig, f: Facility, load: int, turns: int) -> int:
    """船出のときに往復の燃料を使う（安い財から）。使った燃料の値打ち（今の値段）を返す。"""
    prices = island.economy.prices
    per_load = fuel_per_turn(config, load)
    left = 1.0  # まだ燃料を使っていない割合
    value = 0
    for good in fuel_order(config, prices):
        need = per_load[good] * turns
        if need <= 0 or left <= 0:
            continue
        want = round_money(need * left + 0.999)
        used = stock.take(f.stock, good, want)
        books.stock_moved(island, f.id, good, -used)
        value += money_of(prices.get(good, 0), used)
        left -= used / need
    return value


def fuel_short(config: GameConfig, f: Facility) -> float:
    """船を全部出したときの trade.fuel_turns ターン分の燃料に足りない分（船 1 隻 × 1 ターンの数。
    足りていれば 0 以下）。"""
    ships = fleet(f) / MILLI
    return ships * config.get("trade.fuel_turns") - _ship_turns(config, f)


def fuel_for(config: GameConfig, good: str, ship_turns: float) -> int:
    """船 1 隻 × 1 ターンの数 ship_turns を、燃料 good で走る量（1000 分の 1 単位。切り上げ）。"""
    return round_money(to_milli(config.get("trade.ship_fuel")[good]) * ship_turns + 0.999)


def fuel_wanted(island: IslandState, config: GameConfig, f: Facility) -> dict[str, int]:
    """海運業が市場で買う燃料: 船を全部出したときの trade.fuel_turns ターン分に足りない分を、今の
    値段で一番安い燃料で。"""
    short = fuel_short(config, f)
    if short <= 0:
        return {}
    good = fuel_order(config, island.economy.prices)[0]
    want = fuel_for(config, good, short)
    return {good: want} if want > 0 else {}


def most_for_fuel(island: IslandState, defs: Defs, config: GameConfig) -> float:
    """船 1 隻を 1 ターン走らせる燃料に払う一番高い額（SH-08）: 船員の賃金と合わせて、1 隻が休まず
    運ぶ荷を外国の船（FX-88）に頼んだ時の運賃と同じになる額。それより高い燃料で走るなら、外国の船に
    任せるほうが荷主には安い。外国の船が来ない設定では、自分の船の満船時の運賃で見る。"""
    foreign = config.get("trade.foreign_carrier")
    rate = foreign.get("rate") if foreign.get("enabled") else 1
    earned = full_rate(island, defs, config) * _full_use(config) * rate
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    return earned - config.get("trade.ship_crew") * wage


# --- 運賃と使用料 --------------------------------------------------------------------


def freight_rate(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility | None = None
) -> int:
    """船の運賃（荷 1 トン × 区画 1 つあたり。自国通貨）。"""
    f = f or shipping_of(island, config)
    if f is None:
        return 0
    if "rate" in f.economy:
        return f.economy["rate"]
    return _estimate(island, defs, config, f)


def _estimate(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """実績がないときの運賃: 船を半分使ったとき（u = 0.5）の今の値段での見積もり。船がなければ
    資本費は 0（FX-74）。"""
    wear = _ship_wear(island, defs, config) if fleet(f) > 0 else 0
    return _rate(config, _ship_run_cost(island, config), wear, 0.5)


def full_rate(island: IslandState, defs: Defs, config: GameConfig) -> int:
    """満船時の運賃（荷 1 トン × 区画 1 つあたり。島の自国通貨）: 船を半分より多く使ったときの、
    運航費と船の傷みを全部乗せた運賃。外国の船の受け皿（FX-88）の値段の元。船の値段の上げ止め
    （FX-110）の働く島では、島の船の値段が外国の値段より高ければ、外国の値段で見る（外国の船会社は
    船を外国で買う）。"""
    price = island.economy.prices.get(config.get("trade.ship_good"), 0)
    if charter_caps_price(island, defs, config):
        price = min(price, abroad_price(island, defs, config))
    return _rate(config, _ship_run_cost(island, config), price / config.get("trade.ship_life"), 1.0)


def _full_use(config: GameConfig) -> float:
    """1 隻を 1 ターン全部使ったときに運ぶ量（トン × 区画）。往復で片道の 2 倍走るので、速さの
    半分。"""
    return config.get("trade.ship_capacity") * config.get("trade.ship_speed") / 2


def _rate(config: GameConfig, run_cost: float, wear: float, use: float) -> int:
    """運賃 =（1 + 上乗せ）×（運航費 + 資本費 × min(1, 2u)）÷ 1 隻を全部使ったときに運ぶ量
    （FX-74）。船が余れば運航費まで下がり、半分より多く使えば船の傷みまで回収する全部の費用で止まる（足りない
    ときの割増は付けない。2026-11-12 の X870 の比べで、割増が輸入を減らし、使った船の数で決める
    買い替えが減って船が細る回り道に入った）。"""
    cost = run_cost + wear * min(1.0, 2 * max(0.0, use))
    return max(1, round_money(cost / _full_use(config) * (1 + config.get("trade.cost_markup"))))


def _ship_run_cost(island: IslandState, config: GameConfig) -> float:
    """船 1 隻を 1 ターン走らせる費用（船員の賃金と一番安い燃料。今の値段）。"""
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    prices = island.economy.prices
    settings = config.get("trade.ship_fuel")
    fuel = min((prices.get(g, 0) * q for g, q in settings.items()), default=0)
    return config.get("trade.ship_crew") * wage + fuel


def _ship_wear(island: IslandState, defs: Defs, config: GameConfig) -> float:
    """船 1 隻の 1 ターンの傷み（今の船の値打ち ÷ 寿命）。"""
    return ship_value(island, defs, config) / config.get("trade.ship_life")


def close_turn(
    island: IslandState, defs: Defs, config: GameConfig, carried: int, fuel_value: int
) -> None:
    """船の運賃を見直す。carried はこのターンに運び出した量（トン × 区画。1000 分の 1）。"""
    from hakoniwa_core.trade import ship_exit  # 余った船の手放し（W-298）。循環を避けて、ここで読む

    f = shipping_of(island, config)
    if f is None:
        return
    keep = config.get("trade.cost_turns")
    wage_bill = f.economy.get("wage", 0) * f.workers
    wear = round_money(_ship_wear(island, defs, config) * from_milli(fleet(f)))
    sunk = f.economy.pop("sunk_value", 0)  # 沈んだ船の値段も船の傷みと同じ費用（MI-35）
    costs = [*f.economy.get("costs", []), wage_bill + fuel_value + wear + sunk][-keep:]
    f.economy["used"] = [*f.economy.get("used", []), busy(f)][-keep:]
    loads = [*f.economy.get("carried", []), carried][-keep:]
    # 資本費（傷みと沈んだ船）と船団の数はターンごとに残す（解体の後も、その時の船団で数える）
    capital = [*f.economy.get("capital_costs", []), wear + sunk][-keep:]
    fleets = [*f.economy.get("fleets", []), fleet(f)][-keep:]
    ship_exit.record_use(config, f)
    f.economy["costs"] = costs
    f.economy["carried"] = loads
    f.economy["capital_costs"] = capital
    f.economy["fleets"] = fleets
    ship_turns = sum(fleets) / MILLI  # 延べ隻数
    if ship_turns <= 0:
        f.economy["rate"] = _rate(config, _ship_run_cost(island, config), 0, 0)
        return
    # 運んだ量も船団を全部使ったときの量も 1000 分の 1（トン × 区画）で数える
    use = sum(loads) / (sum(fleets) * _full_use(config))
    f.economy["rate"] = _rate(
        config, _ship_run_cost(island, config), sum(capital) / ship_turns, use
    )


def port_fee(island: IslandState, config: GameConfig) -> int:
    """港の使用料（荷 1 トンあたり。自国通貨）。"""
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    return round_money(
        config.get("trade.port_labor") * wage * (1 + config.get("trade.cost_markup"))
    )


def fee_for(island: IslandState, config: GameConfig, load: int) -> int:
    """重さ load（1000 分の 1 トン）の荷の使用料。"""
    return port_fee(island, config) * load // MILLI


def port_room(island: IslandState, config: GameConfig, scratch: dict[str, Any]) -> int:
    """港でこのターンにまだ積み下ろしできる重さ（1000 分の 1 トン）。港がなければ 0。"""
    capacity = island_capacity(island, config)
    if not capacity:
        return 0
    used = scratch.get("port_used", {}).get(island.id, 0)
    return max(0, capacity * MILLI - used)


def island_capacity(island: IslandState, config: GameConfig) -> int:
    """島の動いている港を合わせた、1 ターンに積み下ろしできる重さ（トン。W-310）。港がなければ、
    はしけで積み下ろしできる重さ（trade.lighter.capacity。trade.lighters）。"""
    ports = ports_of(island, config)
    if ports:
        return sum(port_capacity(config, p) for p in ports)
    from hakoniwa_core.trade import lighters

    if lighters(island, config):
        return int(config.get("trade.lighter.capacity"))
    return 0


def split_by_capacity(
    config: GameConfig, ports: list[Facility], amount: int
) -> list[tuple[Facility, int]]:
    """荷の量や使用料 amount を港の扱える量で分ける（端数は番号の一番小さい港）。"""
    total = sum(port_capacity(config, p) for p in ports)
    shares = [amount * port_capacity(config, p) // total for p in ports]
    shares[0] += amount - sum(shares)
    return list(zip(ports, shares, strict=True))


def port_capacity(config: GameConfig, port: Facility) -> int:
    """港が 1 ターンに積み下ろしできる重さ（トン）。建て増した港は規模の分だけ多く（段6 A3）、
    荷役のクレーンがあれば trade.port_crane 倍（W-310）。"""
    capacity = config.get("trade.port_capacity") * fac.size_of(port)
    if port.ext.get(fac.CRANE):
        capacity = round(capacity * config.get("trade.port_crane"))
    return capacity


def use_port(island: IslandState, scratch: dict[str, Any], load: int) -> None:
    table = scratch.setdefault("port_used", {})
    table[island.id] = table.get(island.id, 0) + load


def close_port(island: IslandState, config: GameConfig, handled: int) -> None:
    """港の扱った量（1000 分の 1 トン）の記録を足す（働く人の数をここから決める）。港が 2 つあれば
    扱える量で分ける。"""
    ports = ports_of(island, config)
    if not ports:
        return
    keep = config.get("trade.cost_turns")
    for f, share in split_by_capacity(config, ports, handled):
        f.economy["handled"] = [*f.economy.get("handled", []), share][-keep:]


def port_workers(config: GameConfig, defs: Defs, f: Facility) -> int:
    """港が雇いたい人数: 直近の扱った量の平均（トン）× trade.port_labor（定義の人数まで、
    少なくともその 2%）。"""
    handled = f.economy.get("handled", [])
    average = sum(handled) / len(handled) / MILLI if handled else 0.0
    full = fac.workers_of(defs, f)
    want = round_money(average * config.get("trade.port_labor") + 0.999)
    return max(full // 50, min(full, want))


def crew_wanted(config: GameConfig, f: Facility) -> int:
    """海運業が雇いたい船員の数: 直近 trade.cost_turns ターンに航海に出ていた船の数の平均 ×
    trade.ship_crew（港につないでいる船は、少なくとも船団の trade.idle_crew の割合の船員で
    守る）。"""
    used = f.economy.get("used", [])
    sailing = sum(used) // len(used) // config.get("trade.ship_capacity") if used else 0
    idle = round_money(fleet(f) * config.get("trade.idle_crew"))
    return -(-max(sailing, idle) * config.get("trade.ship_crew") // MILLI)
