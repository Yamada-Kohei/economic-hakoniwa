"""物価指数・物価上昇率・平均賃金と、その履歴。

物価指数は家計が買う財（goods.yaml の consumer: true）の値段の連鎖指数です。重みは直近の
ターン（game.yaml の records.cpi_weight_turns）に家計が買った量（記録がまだなければ、この
ターンに買った量）で、建国のときの指数が 100 です。
物価上昇率（年率）は、12 ターン前の指数との比です。12 ターン分の記録がないうちは 0 とします。

初めの値段に掛ける物価の高さ（price_level。海外の商人の値段など）は指数 ÷ 100 です。
records.paid_level_turns が 1 以上なら（FX-118）、家計が直近のそのターン数に払った代金を、同じ物を
初めの値段で買う代金と比べた倍率の、records.paid_level_cap 倍を上限にします。
"""

from __future__ import annotations

from collections.abc import Mapping

from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import EconomyState
from hakoniwa_core.units import MAX_PRICE

BASE_CPI = 100.0


def basket(defs: Defs) -> list[str]:
    """物価指数に入れる財。"""
    return sorted(g for g, d in defs.goods.items() if d.get("consumer"))


PAID = "paid_prices"  # economy.ext: 物価指数に入れた財ごとの、最後に約定した値段
# economy.ext: 直近のターンごとの [家計が払った代金, 同じ物を初めの値段で買う代金]（FX-118）
SPENDING = "household_spending"


def update_cpi(
    economy: EconomyState,
    defs: Defs,
    config: GameConfig,
    prices: Mapping[str, int],
    bought: Mapping[str, int],
    traded: Mapping[str, int] | None = None,
) -> float:
    """このターンの値段 prices と家計が買った量 bought で指数を足し、指数を返す。

    traded（このターンに約定した財 → 約定の値段）を渡すと、指数は約定した値段で数える: 約定しな
    かった財は、最後に約定した値段のまま（一度も約定していなければ今の値段）。気配や、作り始める
    値段に向けて上げた値段は誰も払っていないので、物価に入れない（W-227。取引所が約定と気配を分けて
    出すのと同じ）。prices の記録（price_history）は今までどおり基準の値段で残す。"""
    keep = config.get("records.history_turns")
    weight_turns = config.get("records.cpi_weight_turns")
    goods = basket(defs)
    last = {g: economy.price_history.get(g, [prices.get(g, 0)])[-1] for g in goods}
    if traded is not None:
        paid = dict(economy.ext.get(PAID, {}))
        previous = {g: paid.get(g, last[g]) for g in goods}
        paid.update({g: traded[g] for g in goods if g in traded})
        economy.ext[PAID] = paid
        now = {g: paid.get(g, prices.get(g, 0)) for g in goods}
    else:
        previous, now = last, {g: prices.get(g, 0) for g in goods}
    weights = {g: sum(economy.bought_history.get(g, [])[-weight_turns:]) for g in goods}
    if not any(weights.values()):  # 買った記録がまだない（初めのターン）: このターンに買った量
        weights = {g: bought.get(g, 0) for g in goods}
    if not any(weights.values()):
        weights = dict.fromkeys(goods, 1)
    old = sum(weights[g] * previous[g] for g in goods)
    new = sum(weights[g] * now[g] for g in goods)
    last = economy.cpi_history[-1] if economy.cpi_history else BASE_CPI
    cpi = last * new / old if old > 0 else last
    # 前のターンの指数に掛けて続ける数なので、建国のときの MAX_PRICE 倍から MAX_PRICE 分の 1 までに
    # 収める（OV-31）
    cpi = max(BASE_CPI / MAX_PRICE, min(BASE_CPI * MAX_PRICE, cpi))
    economy.cpi_history = [*economy.cpi_history, cpi][-keep:]
    for g in sorted(prices):
        economy.price_history[g] = [*economy.price_history.get(g, []), prices[g]][-keep:]
    for g in goods:
        history = [*economy.bought_history.get(g, []), bought.get(g, 0)]
        economy.bought_history[g] = history[-keep:]
    return cpi


def paid_level_turns(config: GameConfig) -> int:
    """物価の高さの上限を出すのに、家計が払った代金を何ターン分見るか（FX-118）。0 なら上限なし。"""
    return config.get("records").get("paid_level_turns", 0)


def keep_spending(
    economy: EconomyState,
    defs: Defs,
    config: GameConfig,
    first: Mapping[str, int],
    bought: Mapping[str, int],
) -> None:
    """家計がこのターンに買った量 bought に払った代金と、同じ物を島の初めの値段 first で買う代金を
    記録に足す（update_cpi の後に呼ぶ）。残すのは直近 records.paid_level_turns ターン分で、何も買わ
    なかったターンは数えない。

    消費税・取引税の上乗せは入れず、家計の払う値段と売り手の値段が違うとき（計画経済の小売と卸。
    PL-60）は、安い方で数える。取引税で小売が高くなった分も、価格の補助で卸だけが高い分も、上限を
    押し上げない。"""
    asked, traded = economy.prices, economy.ext.get(PAID, {})
    paid = at_first = 0
    for good in basket(defs):
        amount, price = bought.get(good, 0), asked.get(good, 0)
        paid += amount * min(price, traded.get(good, price))
        at_first += amount * first.get(good, price)
    if paid > 0 and at_first > 0:
        rows = [*economy.ext.get(SPENDING, []), [paid, at_first]]
        economy.ext[SPENDING] = rows[-paid_level_turns(config) :]


def price_level(economy: EconomyState, config: GameConfig) -> float:
    """島の初めの値段に掛ける、今の物価の高さ（建国のとき 1）。海外の商人・外国の船・物がないときの
    食料商人の値段と、値段のない新しい財に置く値段に使う。

    物価指数 ÷ 100。records.paid_level_turns が 1 以上なら（FX-118）、家計が直近のそのターン数に
    払った代金が、同じ物を初めの値段で買う代金の何倍かの、records.paid_level_cap 倍を上限にする
    （記録がまだない島は、上限なし）。"""
    history = economy.cpi_history
    level = history[-1] / BASE_CPI if history and history[-1] > 0 else 1.0
    rows = economy.ext.get(SPENDING, []) if paid_level_turns(config) > 0 else []
    if not rows:
        return level
    paid = sum(paid for paid, _ in rows) / sum(at_first for _, at_first in rows)
    return min(level, paid * config.get("records").get("paid_level_cap", 1.1))


def inflation(economy: EconomyState) -> float:
    """直近12ターンの物価上昇率（年率）。記録が足りなければ 0。"""
    history = economy.cpi_history
    if len(history) <= YEAR or history[-1 - YEAR] <= 0:
        return 0.0
    return history[-1] / history[-1 - YEAR] - 1


def real_wage_change(economy: EconomyState) -> float:
    """実質賃金（平均賃金 ÷ 物価指数）の1年前からの変化の割合。記録が足りなければ 0。"""
    wages, cpi = economy.wage_history, economy.cpi_history
    if len(wages) <= YEAR or len(cpi) <= YEAR:
        return 0.0
    before = wages[-1 - YEAR] / cpi[-1 - YEAR]
    now = wages[-1] / cpi[-1]
    return now / before - 1 if before > 0 else 0.0
