"""補償つきの立ち退き（命令 evict。W-287、設計書 02 PO-74）。

game.yaml の housing.eviction.enabled が入のとき、体制の特色 compensated_eviction のある国
（民主主義）は、人の住む町を取り壊せません（命令 demolish を断る）。開発のために町を空けるには、
命令 evict（立ち退き。議会の過半数）で、国庫から次の三つを払ってから町を取り壊します。日本の
土地収用法と「公共用地の取得に伴う損失補償基準要綱」（建物は移転料か、建て直す値段から傷みを引いた
額。動産の移転料などの通常受ける損失）、アメリカの憲法修正 5 条の正当な補償と 1970 年の統一移転
援助法（引っ越しの費用）に当たります。

- 家の補償: 町の床のうち家計の床（国の床を除いた分）の値打ち。床の資材（settlements.yaml の
  materials）を今の島の値段で数え、家の傷みの割合を掛けた額（建て直す値段から傷みを引いた額）。
  そこに住む層へ、層が使う家計の床（望む広さで使う床から国の床に入る分を引いた分）の割合で払う。
  国の床（公営住宅）は国の物なので払わない。住宅ローンは層ごとに持つので、そのまま残る。
- 店の補償: 町の中の民営の店（差し押さえ中を含む）の設備の帳簿の値打ちを、取り壊す前に店の口座へ
  払う。取り壊しで、店の預金は未払いの賃金・税・借入の順に払われ、残りが持ち主に戻る（今の
  取り壊しと同じ。在庫は国が市場の値段で引き取り、働く人には解雇の手当が出る）。差し押さえ中の店は、
  補償と店のお金を、差し押さえを終えて管財人の運転資金・未払いの賃金と税・貸し手の順に払い、余りだけが
  元の持ち主へ戻る（担保の物の補償金から債権者に先に払う物上代位。construction.remove。ネオンの
  見直し #9627）。
- 引っ越しの運賃: 住む人 × 平均賃金（1 か月）× min(freight.max_rate, freight.per_step × 道のり)。
  強制移住（W-286）と同じ式で、道のりはいちばん近いほかの町まで（陸でつながらなければ
  max_rate）。国庫から島の運送業へ払う。人は今の取り壊しと同じく、消費と人口の段で、空きのある
  町へ移り、入れなければ近い町に詰めて住む。

土地の値段（地価。W-206）と、借家人の補償・生活の立て直しの補償・営業を休む間の補償・村の畑の
補償は持たない（仮）。政情には足さない（補償を払い、議会が認めた手続きなので、強制移住の政情の
下がりとは分ける）。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, politics
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import Payer, entity_of, funds, household
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.economy.banks import book_capital
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState, LogEntry
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import money_of, part, to_basis

Pos = tuple[int, int]
SWITCH = "housing.eviction.enabled"
TRAIT = "compensated_eviction"
COMPENSATION = "eviction_compensation"  # 仕訳の種類（政府 → 家計の層・店）
FREIGHT = "eviction_freight"  # 仕訳の種類（政府 → 運送業）


class Plan(NamedTuple):
    pos: Pos
    residents: int  # 立ち退く人
    homes: dict[str, int]  # 家の補償（層 → 額）
    shops: dict[int, int]  # 店の補償（施設の番号 → 額）
    freight: int  # 引っ越しの運賃
    steps: float | None  # いちばん近いほかの町までの道のり（陸でつながらなければ None）
    own_floor: int  # 家計の床（人数の単位）
    public_floor: int  # 国の床（人数の単位）

    @property
    def total(self) -> int:
        return sum(self.homes.values()) + sum(self.shops.values()) + self.freight


def enabled(config: GameConfig) -> bool:
    return bool(config.get(SWITCH))


def must_compensate(island: IslandState, defs: Defs) -> bool:
    """体制が、人の住む町の取り壊しに補償つきの立ち退きを求めるか（特色 compensated_eviction）。"""
    return bool(politics.trait(island, defs, TRAIT, False))


def _town_at(island: IslandState, config: GameConfig, pos: Pos) -> Facility | None:
    f = island.facility_at(*pos)
    return f if f is not None and fac.is_housing(config, f) else None


def needs_eviction(island: IslandState, defs: Defs, config: GameConfig, pos: Pos) -> bool:
    """pos を取り壊すのに立ち退きの命令が要るか（切り替えが入で、体制の特色があり、人の住む町）。"""
    if not enabled(config) or not island.has_economy or not must_compensate(island, defs):
        return False
    if not island.in_bounds(*pos) or _town_at(island, config, pos) is None:
        return False
    return island.tile(*pos).population > 0


def check_demolish(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    """取り壊しの確かめ（設定の要る所）: 補償の要る国の、人の住む町は取り壊せない。"""
    pos = (payload["x"], payload["y"])
    if needs_eviction(island, defs, config, pos):
        raise OrderFailed("reason_demolish_needs_eviction", x=pos[0], y=pos[1])


def plan(defs: Defs, config: GameConfig, island: IslandState, payload: dict[str, Any]) -> Plan:
    """命令の中身を確かめ、立ち退く人と補償の額を出す（足りなければ OrderFailed）。"""
    from hakoniwa_core.modules.population import dwelling_status, homes_of

    if not enabled(config):
        raise OrderFailed("reason_eviction_off")
    if not island.has_economy:
        raise OrderFailed("reason_no_economy")
    pos = (payload["x"], payload["y"])
    if not island.in_bounds(*pos):
        raise OrderFailed("reason_out_of_bounds")
    if island.capital == pos:
        raise OrderFailed("reason_capital_building")
    home = _town_at(island, config, pos)
    if home is None:
        raise OrderFailed("reason_eviction_not_town", x=pos[0], y=pos[1])
    residents = island.tile(*pos).population
    if residents <= 0:
        raise OrderFailed("reason_eviction_empty", x=pos[0], y=pos[1])
    homes = homes_of(island, config)
    others = [p for p in homes if p != pos]
    if not others:
        raise OrderFailed("reason_eviction_no_other_town")
    # 家の補償: 家計の床の値打ち（今の値段の資材 × 傷みの割合）を、層が使う家計の床の割合で
    floor = fac.floor_of(defs, home)
    public = min(floor, pub.floor_of(home))
    own = floor - public
    to_homes: dict[str, int] = {}
    if own > 0:
        prices = island.economy.prices
        worth = sum(
            money_of(prices.get(good, 0), qty)
            for good, qty in fac.housing_materials(defs, floor).items()
        )
        condition = home.economy.get(fac.HOUSING_CONDITION, fac.HOUSING_FULL)
        value = worth * own // floor * condition // fac.HOUSING_FULL
        here = dwelling_status(defs, config, island, {pos: home}).get(pos)
        held = island.economy.households
        layers = {n: w for n, w in (here.layers if here else {}).items() if n in held}
        to_homes = _split(value, _own_use(layers, public, config), layers)
    # 店の補償: 民営の店（差し押さえ中を含む）の設備の帳簿の値打ちを、店の口座へ（国のお金で動く店は
    # 国の物なので払わない）
    to_shops = {
        s.id: book_capital(s)
        for s in _shops(island, pos)
        if (s.owner == OWNER_PRIVATE or "foreclosed" in s.economy)
        and entity_of(config, s) != ledger.GOV
        and book_capital(s) > 0
    }
    # 引っ越しの運賃: 強制移住（W-286）と同じ式。道のりはいちばん近いほかの町まで
    distance = freight_rates.Routes(island, defs).reach([pos], others)
    steps = distance / freight_rates.STEP if distance is not None else None
    cap = to_basis(config.get("freight.max_rate"))
    per_step = to_basis(config.get("freight.per_step"))
    rate = cap if steps is None else min(cap, round(per_step * steps))
    freight = part(residents * island.economy.average_wage, rate)
    p = Plan(
        pos,
        residents,
        to_homes,
        to_shops,
        freight,
        round(steps, 2) if steps is not None else None,
        own,
        public,
    )
    if funds.available(island, Payer(ledger.GOV)) < p.total:
        raise OrderFailed("reason_treasury_short", amount=p.total)
    return p


def _shops(island: IslandState, pos: Pos) -> list[Facility]:
    key = [pos[0], pos[1]]
    return [s for s in island.facilities if s.ext.get(fac.SITE) == key]


def _own_use(layers: dict[str, float], public: int, config: GameConfig) -> dict[str, float]:
    """層ごとの、家計の床の使い方（㎡）: 望む広さで使う床から、国の床に入る分（所得の低い層から）を
    引いた分。"""
    min_space = config.get("housing.space")["min"]
    taken = pub.tenants(layers, public, min_space) if public > 0 else {}
    return {n: max(0.0, want - taken.get(n, 0.0) * min_space) for n, want in layers.items()}


def _split(value: int, use: dict[str, float], layers: dict[str, float]) -> dict[str, int]:
    """家の補償 value を層に分ける（家計の床の使い方の割合。使い方がなければ望む広さの割合）。
    端数は使い方のいちばん多い層に足し、合わせて value にする。"""
    weights = {n: w for n, w in use.items() if w > 0} or {n: w for n, w in layers.items() if w > 0}
    total = sum(weights.values())
    if value <= 0 or total <= 0:
        return {}
    out = {n: int(value * w / total) for n, w in sorted(weights.items())}
    top = max(sorted(weights), key=lambda n: weights[n])
    out[top] += value - sum(out.values())
    return {n: v for n, v in out.items() if v > 0}


def check_evict(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    # 命令を並べるときの確かめ（設定のいらない所だけ。人数と額は check_settings と実行のときに見る）
    if not island.has_economy:
        raise OrderFailed("reason_no_economy")
    if not island.in_bounds(payload["x"], payload["y"]):
        raise OrderFailed("reason_out_of_bounds")
    if island.capital == (payload["x"], payload["y"]):
        raise OrderFailed("reason_capital_building")


def check_evict_settings(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    # 議会にかける前に、町か・人が住むか・ほかに町があるか・今の国庫で払えるかを見る
    plan(defs, config, island, payload)


def evict(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """補償を払ってから町（と中の店）を取り壊す。住んでいた人は消費と人口の段で移る。"""
    from hakoniwa_core.modules.construction import remove
    from hakoniwa_core.modules.population import relocation

    p = plan(ctx.defs, ctx.config, island, payload)
    payer = Payer(ledger.GOV)
    for name, amount in sorted(p.homes.items()):
        funds.pay(island, payer, household(name), amount, COMPENSATION)
    shops = _shops(island, p.pos)
    for shop in shops:
        amount = p.shops.get(shop.id, 0)
        if amount > 0:
            funds.pay(island, payer, entity_of(ctx.config, shop), amount, COMPENSATION)
    relocation.pay_freight(island, ctx, p.freight, FREIGHT)
    home = island.facility_at(*p.pos)
    assert home is not None
    for gone in [*shops, home]:
        remove(island, gone, ctx)
    paid_homes, paid_shops = sum(p.homes.values()), sum(p.shops.values())
    island.stats["population.evicted"] = island.stats.get("population.evicted", 0) + p.residents
    island.log.append(
        LogEntry(
            "evicted",
            {
                "x": p.pos[0],
                "y": p.pos[1],
                "count": p.residents,
                "homes": paid_homes,
                "shops": paid_shops,
                "freight": p.freight,
                "total": p.total,
            },
        )
    )
