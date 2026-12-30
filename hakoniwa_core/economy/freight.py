"""島の中の運賃の率。

物は売り手の施設から買い手まで、陸のマスを上下左右にたどって運ばれます。運賃は荷の重さ ×
道のりで数え（game.yaml の freight.weight。設計書 18 の LF-01〜LF-07）、売り手と買い手が半分ずつ島の
運送業に払います。1 トンを 1 マス運ぶ運賃は、運送業の賃金 ÷（freight.labor_share ×
freight.weight.load）です（haul_cost）。払いは「約定の額 × 率」で、率は財ごとに「その運賃 ÷ 財の
値段」から出します（GoodsRate。1人が払う率の上限は freight.max_rate）。財の代金に掛ける率は
on(率, 財) で取ります（fee は代金から運賃の額まで出します）。近い施設どうしの取引ほど安く、重くて
安い物ほど高くなります。

freight.weight を切にすると前の形に戻り、どの財も道のり 1 あたり freight.per_step × 約定価格です。
率は 1 つの整数なので、on はそのまま返します。

道のりは、陸のマス1つを越えるのに1かかり、道路と鉄道で短くなります（フェーズ2-3）。マスを越える
重さは「1 − 整備度 ×（1 − 定義の path）」（道路 100% で 0.5、鉄道 100% で 0.3。マスごとに軽い方。
hakoniwa_core/infra.py の path_weight）で、隣のマスへ移る重さは2マスの重さの平均です。道のりは
この重さで一番短い道で測ります（内部では1マスを STEP として整数で持つ）。

板寄せでは取引の相手が決まる前に指値を出すので、率は施設と財ごとに見込みで決めます。施設が売る物
と買う物のそれぞれについて、取引の相手になりうる所（売る物なら、それを買う施設・工事と住民。買う物
なら、それを作る施設）を近い順に、全力で動いたときの自分の量に届くまで数えた平均の道のりを出しま
す。1 つの率が要る所（画面・場所選び・大まかな見積もり。freight.weight が切の間はどこも）では、財の
金額（量 × 今の値段）で平均した率を使います。住民は量の限りのない相手で、一番近い住んでいるマス
まで運びます。相手で埋まらない分は拠点（首都、freight.hub_level 以上の町、freight.weight が入なら
動いている港）までの道のりで数え、陸でつながらない相手は数えません。拠点にも行けない分は上限の
率です。
家計の率は、財ごとに、住んでいるマスごとの一番近い売り手までの道のりの率を、人口で平均します
（切の間は、食料と消費財の率を平均した 1 つの率）。市場では、近い相手から順に約定を割り当てます
（hakoniwa_core/modules/market）。

運送業の人手が足りないときは、足りない割合だけ率を割り増します（economy.freight["surcharge"]、
1万分の1、最大 freight.max_surcharge 倍）。

作り方と違う物を売り買いする施設（商社。フェーズ3-1）は、施設の economy["freight_goods"]
（[財, 量, 売るか] の並び）を売る物と買う物にし、economy["site"]（[x, y]。港のマス）があれば、
そのマスから道のりを数えます。港がいくつもある島の商社は economy["sites"]（動いている港のマスの
全部）から、取引の相手に一番近い港までの道のりで数えます（W-317）。
"""

from __future__ import annotations

import heapq
from array import array
from collections.abc import Callable
from functools import partial
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import Facility, IslandState, Tile
from hakoniwa_core.trade import ports_of, unit_tons
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, part, round_money, to_basis

Pos = tuple[int, int]

# 道のりの単位: 陸のマス1つを越える道のり（重さ 10 のマスどうしを移る 10 + 10）
STEP = 20

# 陸の形とマスの重さごとの、出発のマスから各マスまでの道のり（インフラが変わればキーが変わる
# ので、ターンをまたいで使い回せる）
_PATHS: dict[bytes, dict[Pos, array]] = {}
_PATHS_MAX = 256
# 同じく、いくつかの出発のマス（拠点など）のどれかから各マスまでの道のり
_MANY: dict[bytes, dict[tuple[Pos, ...], array]] = {}


WEIGHTS = "freight_weights"  # island.scratch: マスごとの重さ（整備度が変わったら捨てる）


def _weights(island: IslandState, defs: Defs) -> bytes:
    """マスごとの重さ（0 は海。陸は 1〜10 で、10 が道のない陸のマス。浅瀬の埋め立ての現場も 10）。

    ターンの中では、整備度が変わるまで island.scratch に置いて使い回す（forget と forget_paths）。
    """
    cached = island.scratch.get(WEIGHTS)
    if cached is None:
        land = {name for name in defs.terrain if fac.is_land(defs, name)}
        # 陸でないマスに置かれた施設（埋め立ての現場。W-293）は、道のない陸のマスと同じ 10。資材は
        # 陸続きに運び込むので、海（0）にすると現場へも現場からも道が無く、運賃がいつも上限になって
        # いた（ネオンの見直し #9629）。ほかの施設は陸にしか建たないので、重みは変わらない
        sites = {
            (f.x, f.y)
            for f in island.facilities
            if fac.on_map(f) and island.tile(f.x, f.y).terrain not in land
        }
        # インフラのない陸のマスは path_weight を呼ばずに 10（道のない陸のマス）
        cached = island.scratch[WEIGHTS] = bytes(
            ((infra.path_weight(defs, t) if t.infra else 10) if t.terrain in land else 0)
            or (10 if (t.x, t.y) in sites else 0)
            for t in island.tiles
        )
    return cached


def _search(size: int, weights: bytes, starts: list[int]) -> array:
    """starts から各マスまでの一番短い道のり（STEP で1マス）。行けないマスは -1。"""
    count = size * size
    dist = array("i", [-1]) * count
    # 隣へ進む費用は「出るマスの重さ ＋ 入るマスの重さ」。出る分まで足した
    # 道のりの順に取り出せば、同じ行き先に足す重さはどこからでも同じなので、
    # 初めて届いたときに最短と決まる。出発点がいくつあっても同じ。
    heap = []
    for start in starts:
        dist[start] = 0
        heap.append((weights[start], start))
    heapq.heapify(heap)
    while heap:
        leaving, p = heapq.heappop(heap)
        x = p % size
        for n in (
            p - 1 if x > 0 else -1,
            p + 1 if x < size - 1 else -1,
            p - size,
            p + size,
        ):
            if 0 <= n < count and weights[n] and dist[n] < 0:
                weight = weights[n]
                dist[n] = leaving + weight
                heapq.heappush(heap, (dist[n] + weight, n))
    return dist


class Routes:
    """島の陸のマスの道のり（STEP で1マス）。"""

    def __init__(self, island: IslandState, defs: Defs) -> None:
        self.size = island.size
        weights = _weights(island, defs)
        key = self.size.to_bytes(2, "big") + weights
        table = _PATHS.get(key)
        if table is None:
            if len(_PATHS) >= _PATHS_MAX:
                _PATHS.clear()
                _MANY.clear()
            table = _PATHS[key] = {}
        self._weights = weights
        self._table = table
        self._many = _MANY.setdefault(key, {})
        self.homes = [(t.x, t.y) for t in island.tiles if t.population > 0]

    def from_(self, origin: Pos) -> array:
        """origin から各マス（y * size + x の順）までの道のり。陸でつながらないマスは -1。"""
        found = self._table.get(origin)
        if found is not None:
            return found
        dist = _search(self.size, self._weights, [origin[1] * self.size + origin[0]])
        self._table[origin] = dist
        return dist

    def from_many(self, origins: list[Pos]) -> array:
        """origins のどれかから各マスまでの一番短い道のり（拠点からの道のりなど）。

        from_ と同じく、返す array はほかの島やターンと使い回すので書き換えないこと。"""
        key = tuple(origins)
        found = self._many.get(key)
        if found is None:
            found = _search(self.size, self._weights, [y * self.size + x for x, y in origins])
            self._many[key] = found
        return found

    def between(self, a: Pos, b: Pos) -> int | None:
        """a から b までの道のり。陸でつながらなければ None。"""
        d = self.from_(a)[b[1] * self.size + b[0]]
        return d if d >= 0 else None

    def from_any(self, origins: list[Pos]) -> array:
        """origins のどれかから各マスまでの道のり（出発が 1 つなら from_）。"""
        return self.from_(origins[0]) if len(origins) == 1 else self.from_many(origins)

    def reach(self, origins: list[Pos], goals: list[Pos]) -> int | None:
        """origins のどれかから goals のどれかまでの一番短い道のり（港がいくつもある商社の荷。
        W-317）。どこにも陸でつながらなければ None。"""
        if len(origins) == 1 and len(goals) == 1:
            return self.between(origins[0], goals[0])
        dist = self.from_any(origins)
        found = [dist[y * self.size + x] for x, y in goals]
        found = [d for d in found if d >= 0]
        return min(found) if found else None

    def to_homes(self, origin: Pos | list[Pos]) -> int | None:
        """origin（いくつもあればどれか）から一番近い住んでいるマスまでの道のり。住んでいるマスに
        行けなければ None。"""
        dist = self.from_any(origin) if isinstance(origin, list) else self.from_(origin)
        found = [dist[y * self.size + x] for x, y in self.homes]
        found = [d for d in found if d >= 0]
        return min(found) if found else None


# --- 重さで数える運賃（freight.weight。設計書 18 の段 1） --------------------------------


class GoodsRate(int):
    """財ごとに違う運賃の率（1万分の1。LF-02）。

    整数としては、扱う財の金額で平均した率。1 つの率が要る所（建てるマスの比べ・画面）は整数の
    まま使い、財の代金に掛ける所は on で財の率を取る。表 goods にない財（設備を直す資材や、替えよう
    としている作り方の原料）は、初めて要るときに find で数えて表に足す。"""

    goods: dict[str, int]
    find: Callable[[str], int] | None

    def __new__(
        cls,
        mean: int,
        goods: dict[str, int] | None = None,
        find: Callable[[str], int] | None = None,
    ) -> GoodsRate:
        self = super().__new__(cls, mean)
        self.goods = {} if goods is None else goods
        self.find = find
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> GoodsRate:
        # 数と同じく書き換えない物なので、写しを作らない（find の先の島と定義まで写してしまう）
        return self

    def times(self, ratio: int) -> GoodsRate:
        """どの財の率も ratio / 1万 倍にした率。"""
        find = self.find
        return GoodsRate(
            part(self, ratio),
            {g: part(r, ratio) for g, r in self.goods.items()},
            None if find is None else lambda good: part(find(good), ratio),
        )


def on(rate: int, good: str) -> int:
    """運賃の率 rate のうち、財 good の代金に掛ける率。率が 1 つなら（重さで数えない間と、マスを
    持たない施設の 0）その率。"""
    if not isinstance(rate, GoodsRate):
        return rate
    found = rate.goods.get(good)
    if found is None:
        found = rate.goods[good] = int(rate) if rate.find is None else rate.find(good)
    return found


def fee(amount: int, rate: int, good: str) -> int:
    """財 good の代金 amount にかかる片側の運賃（切り捨て）。"""
    return part(amount, on(rate, good))


def by_weight(config: GameConfig) -> bool:
    """運賃を荷の重さ × 道のりで数えるか（freight.weight）。"""
    return bool((config.get("freight").get("weight") or {}).get("enabled"))


def haul_cost(island: IslandState, config: GameConfig) -> float:
    """荷 1 トンを道のり 1（道のない陸のマス 1 つ）運ぶ運賃（自国通貨。売り手と買い手の分を合わせた
    額で、割り増しの前。LF-01）。

    運送業は、運賃の収入の freight.labor_share を賃金に充てて運転手を雇う（payroll）。運転手 1 人が
    1 ターンに freight.weight.load（トン × マス）を運ぶので、この運賃を受け取ると、運ぶのに要る
    運転手をちょうど雇える。"""
    kind = config.get("freight.facility")
    wage = next((f.economy.get("wage", 0) for f in island.facilities if f.kind == kind), 0)
    wage = wage or island.economy.average_wage or config.get("labor.initial_wage")
    return wage / (config.get("freight.labor_share") * config.get("freight.weight.load"))


# --- 率の計算 -------------------------------------------------------------------


def hubs(island: IslandState, defs: Defs, config: GameConfig) -> list[Pos]:
    """拠点のマス: 首都と、game.yaml の freight.hub_level 以上の段階の町。運賃を重さで数えるとき
    は、動いている港も（占領された港を除く。LF-06）。"""
    found = set()
    if island.capital is not None:
        found.add(island.capital)
    levels = defs.settlement_levels()
    hub_level = config.get("freight.hub_level")
    least = levels.index(hub_level) if hub_level in levels else len(levels)
    housing = fac.housing_kind(config)
    for f in island.facilities:
        if f.kind == housing and fac.on_map(f):
            level = f.ext.get("level") or levels[0]
            if levels.index(level) >= least:
                found.add((f.x, f.y))
    if by_weight(config):
        found |= {(p.x, p.y) for p in ports_of(island, config) if not p.ext.get("occupied")}
    return sorted(found, key=lambda p: (p[1], p[0]))


def distances(
    island: IslandState, defs: Defs, config: GameConfig, routes: Routes | None = None
) -> dict[Pos, int]:
    """拠点から陸地の各マスまでの道のり（STEP で1マス。陸でつながらないマスは入らない）。"""
    routes = routes or Routes(island, defs)
    found = hubs(island, defs, config)
    if not found:
        return {}
    dist = routes.from_many(found)
    size = island.size
    return {(i % size, i // size): d for i, d in enumerate(dist) if d >= 0}


def hub_rates(island: IslandState, defs: Defs, config: GameConfig) -> dict[Pos, int]:
    """陸のマスごとの、拠点まで運ぶときの片側の運賃の率（1万分の1、割り増しを含む）。

    地図の重ね表示に使う（施設を建てる場所の目安）。拠点に行けないマスは上限の率です。
    """
    per_step = to_basis(config.get("freight.per_step"))
    top = to_basis(config.get("freight.max_rate"))
    hub = distances(island, defs, config)
    return {
        (t.x, t.y): _surcharged(island, _one_side(hub.get((t.x, t.y)), per_step, top))
        for t in island.tiles
        if fac.is_land(defs, t.terrain)
    }


def hub_costs(island: IslandState, defs: Defs, config: GameConfig) -> dict[Pos, float]:
    """陸のマスごとの、荷 1 トンを拠点まで運ぶ運賃（自国通貨。売り手と買い手の分を合わせた額で、
    割り増しを含む）。運賃を重さで数えるときの、地図の重ね表示に使う（率は財ごとに違うので、マスの
    比べには使えない）。拠点に行けないマスは入らない。"""
    surcharge = island.economy.freight.get("surcharge", BASIS)
    step = haul_cost(island, config) * surcharge / BASIS / STEP
    return {pos: d * step for pos, d in distances(island, defs, config).items()}


def _one_side(distance: int | None, per_step: int, top: int) -> int:
    """片側の率: 道のり（STEP で1マス）の半分 × per_step（上限 top）。行けなければ上限。"""
    if distance is None:
        return top
    return min(top, distance * per_step // (2 * STEP))


def household_goods(defs: Defs, config: GameConfig, island: IslandState) -> list[str]:
    """家計が買う財（食料と消費財。電力は送電網で送る）と、町の床を足すのに要る資材。"""
    power = config.get("power.good")
    goods = {g for g, d in defs.goods.items() if d.get("consumer") and g != power}
    housing = island.economy.housing
    goods |= set(housing.get("want", {}))
    goods |= {g for wanted in housing.get("move", {}).values() for g in wanted}
    return sorted(goods)


class _Trade:
    """財ごとの、取引の相手になりうる所（マスと、全力で動いたときの量）。"""

    def __init__(self, island: IslandState, defs: Defs, config: GameConfig) -> None:
        power = config.get("power.good")
        self.sellers: dict[str, list[tuple[Facility, int]]] = {}
        self.buyers: dict[str, list[tuple[Facility, int]]] = {}
        self.goods: dict[int, list[tuple[str, int, bool]]] = {}  # 施設ごとの (財, 量, 売るか)
        for f in sorted(island.facilities, key=lambda f: f.id):
            if not fac.on_map(f) or fac.is_housing(config, f):
                continue
            goods = facility_goods(defs, power, f)
            self.goods[f.id] = goods
            for good, qty, sell in goods:
                side = self.sellers if sell else self.buyers
                side.setdefault(good, []).append((f, qty))
        self.household = set(household_goods(defs, config, island))


def position(f: Facility) -> Pos:
    """運賃の道のりを数えるマス（商社は港のマス。economy["site"]）。"""
    site = f.economy.get("site")
    return (site[0], site[1]) if site else (f.x, f.y)


def positions(f: Facility) -> list[Pos]:
    """運賃の道のりを数える出発のマスの全部。港がいくつもある島の商社は、動いている港の全部
    （economy["sites"]。取引の相手に一番近い港から数える。W-317）。ほかの施設は position の 1 つ。
    """
    sites = f.economy.get("sites")
    if sites:
        return [(x, y) for x, y in sites]
    return [position(f)]


def facility_goods(defs: Defs, power: str, f: Facility) -> list[tuple[str, int, bool]]:
    """施設が売る物と買う物（財, 全力の量, 売るか）。工事中は次の1ターン分の資材。
    economy["freight_goods"] があれば、それを使う（商社）。"""
    if "freight_goods" in f.economy:
        return [(g, q, bool(sell)) for g, q, sell in f.economy["freight_goods"] if q > 0]
    goods = []
    if f.built:
        recipe = fac.recipe_of(defs, f)
        goods += [(g, q, True) for g, q in sorted(recipe["outputs"].items())]
        goods += [(g, q, False) for g, q in sorted(recipe["inputs"].items())]
    else:
        goods += [(g, q, False) for g, q in fac.step_materials(defs, f).items()]
    # 売り手が出向いて届ける物（企業向けサービス。設計書 17）は、荷として運ばない
    return [
        (g, q, sell)
        for g, q, sell in goods
        if g != power and q > 0 and not defs.goods.get(g, {}).get("on_site")
    ]


def _on_site_only(defs: Defs, f: Facility) -> bool:
    """売り手が出向いて届ける物だけを作り、買う原料のない施設（事業所）か。"""
    recipe = fac.recipe_of(defs, f)
    return (
        f.built
        and bool(recipe["outputs"])
        and not recipe["inputs"]
        and all(defs.goods[g].get("on_site") for g in recipe["outputs"])
    )


class _Rates:
    """率の計算（1万分の1。割り増しの前）。"""

    def __init__(self, island: IslandState, defs: Defs, config: GameConfig) -> None:
        self.island = island
        self.defs = defs
        self.routes = Routes(island, defs)
        self.trade = _Trade(island, defs, config)
        self.hub = distances(island, defs, config, self.routes)
        self.per_step = to_basis(config.get("freight.per_step"))
        self.top = to_basis(config.get("freight.max_rate"))
        self.prices = island.economy.prices
        self.haul = haul_cost(island, config) if by_weight(config) else None
        if self.haul is not None:
            # 後から数え足す財（GoodsRate.find）も同じ値段で数える。市場の段の終わりに値段が
            # 変わっても、同じターンの率が混ざらない
            self.prices = dict(self.prices)
        self._slopes: dict[str, float] = {}

    def rate(self, distance: int | None) -> int:
        return _one_side(distance, self.per_step, self.top)

    def slope(self, good: str) -> float:
        """財 good を道のり distance だけ運ぶ片側の率は、distance × これ（1万分の1。重さで数えると
        き）。1 単位の重さの運賃の半分 ÷ 今の値段。重さのない財は 0（LF-03）。"""
        assert self.haul is not None
        found = self._slopes.get(good)
        if found is None:
            cost = self.haul * unit_tons(self.defs, good) / (2 * STEP)
            found = self._slopes[good] = cost * BASIS / max(1, self.prices.get(good, 1))
        return found

    def _rate_on(self, good: str) -> Callable[[int | None], float]:
        """財 good の、道のりから片側の率を出す式（上限まで。行けない所は上限。LF-04）。"""
        if self.haul is None:
            return self.rate
        slope, top = self.slope(good), self.top
        if slope <= 0:
            return lambda distance: 0
        return lambda distance: top if distance is None else min(top, distance * slope)

    def facility(self, f: Facility, power: str | None = None) -> int:
        goods = self.trade.goods.get(f.id)
        if goods is None:  # まだ建っていない施設（民営工場の参入の場所選び）
            goods = facility_goods(self.defs, power or "", f) if power is not None else []
        hub = self._hub(f)
        if self.haul is not None:
            return self._by_goods(f, goods, hub)
        if not goods:
            return 0 if _on_site_only(self.defs, f) else self.rate(hub)
        weighted = total = 0
        for good, qty, sell in goods:
            value = max(1, self.prices.get(good, 1)) * qty
            weighted += value * self._cover(f, good, qty, sell, hub)
            total += value
        return weighted // total

    def _by_goods(
        self, f: Facility, goods: list[tuple[str, int, bool]], hub: int | None
    ) -> GoodsRate:
        """重さで数えるときの施設の率: 売る物と買う物の 1 つずつ（LF-02）。"""
        rates: dict[str, int] = {}
        weighted = total = 0
        for good, qty, sell in goods:
            rates[good] = self._cover(f, good, qty, sell, hub)
            value = max(1, self.prices.get(good, 1)) * qty
            weighted += value * rates[good]
            total += value
        mean = weighted // total if total else 0
        return GoodsRate(mean, rates, partial(self._other, f, hub))

    def _other(self, f: Facility, hub: int | None, good: str) -> int:
        """今の売り買いの表にない財の率。工事中の施設の作る物と、ほかの作り方の産物と原料は、その
        作り方の全力の量で数える（替えるかを比べるとき、今の作り方と同じ物差しになるように。選んだ
        作り方を先に見る）。商社に残った荷は売り、設備を直す資材などは買いとして、一番近い相手までで
        数える。"""
        recipes = self.defs.facilities[f.kind].get("recipes", {})
        names = sorted(recipes, key=lambda name: (name != f.recipe, name))
        for side, sell in (("outputs", True), ("inputs", False)):
            for name in names:
                qty = recipes[name].get(side, {}).get(good, 0)
                if qty > 0:
                    return self._cover(f, good, fac.scaled(f, qty), sell, hub)
        return self._cover(f, good, QUANTITY_SCALE, "freight_goods" in f.economy, hub)

    def _hub(self, f: Facility) -> int | None:
        """施設の出発のマス（港がいくつもあればその全部）から一番近い拠点までの道のり。"""
        found = [d for p in positions(f) if (d := self.hub.get(p)) is not None]
        return min(found) if found else None

    def _cover(self, f: Facility, good: str, qty: int, sell: bool, hub: int | None) -> int:
        """good の量 qty を近い相手から順に埋めたときの、量で平均した率。"""
        if self.haul is not None and qty > 0 and self.slope(good) <= 0:
            return 0  # 重さのない財は、相手がどこでも運賃がかからない
        partners = (self.trade.buyers if sell else self.trade.sellers).get(good, [])
        here = positions(f)
        found: list[tuple[int, int | None]] = []  # (道のり, 量)。量 None は限りなし（住民）
        for other, amount in partners:
            if other.id != f.id:
                d = self.routes.reach(here, positions(other))
                if d is not None:
                    found.append((d, amount))
        if sell and good in self.trade.household:
            d = self.routes.to_homes(here)
            if d is not None:
                found.append((d, None))
        rate_at = self._rate_on(good)
        left, total = qty, 0
        for d, amount in sorted(found, key=lambda p: p[0]):
            take = left if amount is None else min(left, amount)
            total += take * rate_at(d)
            left -= take
            if left <= 0:
                break
        total += max(0, left) * rate_at(hub)
        return total // qty if self.haul is None else round_money(total / qty + 0.5)

    def household(self) -> int:
        """住んでいるマスごとの、家計が買う財の一番近い売り手までの率の平均を、人口で平均する。"""
        if self.haul is not None:
            return self._household_by_goods()
        sellers = {
            g: [self.routes.from_any(positions(f)) for f, _ in self.trade.sellers.get(g, [])]
            for g in sorted(self.trade.household)
        }
        sellers = {g: s for g, s in sellers.items() if s}
        size = self.routes.size
        people = total = 0
        for tile in self.island.tiles:
            if tile.population <= 0:
                continue
            index = tile.y * size + tile.x
            rates = []
            for paths in sellers.values():
                near = [p[index] for p in paths if p[index] >= 0]
                rates.append(self.rate(min(near) if near else None))
            rate = sum(rates) // len(rates) if rates else self.rate(self.hub.get((tile.x, tile.y)))
            people += tile.population
            total += tile.population * rate
        return total // people if people else 0

    def _household_by_goods(self) -> GoodsRate:
        """重さで数えるときの家計の率: 財ごと（LF-02）。整数として見た率は、前のターンに家計が買った
        額で平均する。家計の率を借りる買い物（公共事業の資材・運送業の車と燃料・土木業者の重機・
        海運業の燃料）の財は、要るときに同じ数え方で足す。"""
        # 一緒に数える財だけ、住民のいるマスを一度に拾う。後から足す財はその時点で拾い直す。
        homes = [t for t in self.island.tiles if t.population > 0]
        goods = {
            g: self._home(g, homes)
            for g in sorted(self.trade.household)
            if self.trade.sellers.get(g)
        }
        bought = self.island.economy.bought_history
        spent = {g: (bought.get(g) or [0])[-1] * self.prices.get(g, 0) for g in goods}
        if not any(spent.values()):  # 建国のターンなど、買った記録がない
            spent = dict.fromkeys(goods, 1)
        whole = sum(spent.values())
        mean = sum(goods[g] * spent[g] for g in goods) // whole if whole else 0
        return GoodsRate(mean, goods, self._home)

    def _home(self, good: str, homes: list[Tile] | None = None) -> int:
        """家計が財 good を買うときの率: 住んでいるマスごとに一番近い売り手（いなければ拠点）まで
        運ぶ率を、人口で平均する。"""
        if self.slope(good) <= 0:
            return 0
        rate_at = self._rate_on(good)
        paths = [self.routes.from_any(positions(f)) for f, _ in self.trade.sellers.get(good, [])]
        size = self.routes.size
        people = 0
        total = 0.0
        for tile in self.island.tiles if homes is None else homes:
            if tile.population <= 0:
                continue
            index = tile.y * size + tile.x
            near = [p[index] for p in paths if p[index] >= 0]
            people += tile.population
            total += tile.population * rate_at(
                min(near) if near else self.hub.get((tile.x, tile.y))
            )
        return round_money(total / people + 0.5) if people else 0


def payroll(island: IslandState, config: GameConfig) -> int:
    """運送業が賃金に充てる額: 運賃の収入（割り増しの分を除く）× freight.labor_share。

    このターンに受け取った運賃（economy.freight["paid"]）があればそれで、なければ前のターンの
    収入（"revenue"）で見る。雇う人数と、会計の段で手元に残す額の両方に使う。
    """
    freight = island.economy.freight
    surcharge = freight.get("surcharge", BASIS) or BASIS
    if "paid" in freight:
        revenue = freight["paid"] * BASIS // surcharge
    else:
        revenue = freight.get("revenue", 0)
    return part(revenue, to_basis(config.get("freight.labor_share")))


def _surcharged(island: IslandState, rate: int) -> int:
    """率の上限を掛けた後の率に、運送業の人手が足りない分の割り増しを掛ける（LF-05）。施設と家計の
    率はみなここを通る。

    上限の前に掛けると、上限で止まった荷は割り増しを受け取っていないのに payroll が割り戻し、人手が
    足りないときほど求人が減る。"""
    surcharge = island.economy.freight.get("surcharge", BASIS)
    if isinstance(rate, GoodsRate):
        return rate.times(surcharge)
    return rate * surcharge // BASIS


def compute(island: IslandState, defs: Defs, config: GameConfig) -> tuple[dict[int, int], int]:
    """施設ごとの運賃の率と、家計の率（1万分の1、割り増しを含む）。"""
    calc = _Rates(island, defs, config)
    rates = {
        f.id: _surcharged(island, calc.facility(f))
        for f in sorted(island.facilities, key=lambda f: f.id)
        if fac.on_map(f)
    }
    return rates, _surcharged(island, calc.household())


def rate_of(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """施設 f の今の運賃の率（ターンの途中で決まり方が変わった施設の出資の見積もりなど）。"""
    return rates_of(island, defs, config, [f])[f.id]


def rates_of(
    island: IslandState, defs: Defs, config: GameConfig, facilities: list[Facility]
) -> dict[int, int]:
    """いくつかの施設の今の運賃の率（市場の段より前の見積もり。施設の数だけ計算するので、
    全部の施設の率は facility_rates で）。"""
    calc = _Rates(island, defs, config)
    return {f.id: _surcharged(island, calc.facility(f)) if fac.on_map(f) else 0 for f in facilities}


def candidate_rates(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    kind: str,
    recipe: str,
    positions: list[Pos],
) -> dict[Pos, int]:
    """まだ建っていない施設 kind を positions のマスに建てたときの運賃の率（割り増しを含む）。"""
    calc = _Rates(island, defs, config)
    power = config.get("power.good")
    out = {}
    for x, y in positions:
        probe = Facility(id=-1, kind=kind, x=x, y=y, recipe=recipe, built=True)
        out[(x, y)] = _surcharged(island, calc.facility(probe, power))
    return out


def facility_rates(island: IslandState, defs: Defs, config: GameConfig) -> dict[int, int]:
    """施設ごとの運賃の率。ターンの中では同じなので、初めに使うときに計算して island.scratch に置く
    （割り増しが決まる雇用の段より後で使う）。家計の率も一緒に置く（freight_household）。
    工事が済んで取引の相手が変わったときは forget で捨てる。"""
    cached = island.scratch.get("freight_rates")
    if cached is None:
        cached, household = compute(island, defs, config)
        island.scratch["freight_rates"] = cached
        island.scratch["freight_household"] = household
    return cached


def keep_household(island: IslandState, rate: int) -> None:
    """家計の率を残す。次のターンの、市場の段より前の見積もり（公共事業の資材と食費）に使う。"""
    freight = island.economy.freight
    freight["household"] = int(rate)
    if isinstance(rate, GoodsRate):
        # 写しではなく同じ表を置く（この後の注文で数え足した財も、次のターンの見積もりに要る）
        freight["household_goods"] = rate.goods
    else:
        freight.pop("household_goods", None)


def last_household(island: IslandState, good: str) -> int:
    """keep_household で残した家計の率のうち、財 good の代金に掛ける率（買ったことのない財は、
    家計の買い物の平均の率）。"""
    freight = island.economy.freight
    return freight.get("household_goods", {}).get(good, freight.get("household", 0))


def forget(island: IslandState) -> None:
    """このターンに計算した率を捨てる（次に使うときに計算し直す）。"""
    island.scratch.pop("freight_rates", None)
    island.scratch.pop("freight_household", None)
    forget_paths(island)


def forget_paths(island: IslandState) -> None:
    """マスの重さだけを捨てる（インフラの段の傷み。率はそのターンのものを使い続ける）。"""
    island.scratch.pop(WEIGHTS, None)
