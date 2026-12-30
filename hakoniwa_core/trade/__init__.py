"""貿易と為替（フェーズ3-1）の共通の部品。

島と島をつなぐ処理は世界の段 trade（hakoniwa_core/modules/trade）で行い、その中身をこのパッケージに
分けて置きます。

- money.py: 島をまたぐお金（非居住者の預金と、外貨の持ち高）と、世界の確かめ
- fx.py: 為替のレートと、為替の板寄せ（変動相場）
- ships.py: 港と海運業（輸送船・航海・燃料・運賃と使用料）
- blocs.py: 貿易圏（作る・入る・抜ける・設定）と、圏の市場
- traders.py: 商社（島の市場と圏の市場の注文、狙う量、仕入れ値）
- contracts.py: 二国間契約
- merchant.py: 海外の商人
- setup.py: 建国と移し替えのときに置くもの（港・海運業・輸送船・商社）

世界の状態（貿易圏・契約・運ぶ途中の荷）は ``world.ext["trade"]``、島ごとの状態（外貨の持ち高・
為替のレート・入っている圏の前のターンの値段など）は ``island.ext["trade"]`` に置きます。どちらも
JSON にそのまま保存できる形（辞書のキーは文字列）にします。島の番号は文字列のキーで持ちます。

距離は世界マップの区画の中心どうしの直線の距離で、船は1ターンに trade.ship_speed 区画進みます。
量は 1000 分の 1 単位、重さは財の freight_weight（トン）を掛けた 1000 分の 1 トンで数えます。
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import is_stopped
from hakoniwa_core.i18n import gettext
from hakoniwa_core.state import Facility, IslandState, WorldState
from hakoniwa_core.units import QUANTITY_SCALE, unit_price

KEY = "trade"


def world_state(world: WorldState) -> dict[str, Any]:
    """世界の貿易の状態（貿易圏・契約・運ぶ途中の荷と、番号の振り出し）。"""
    state = world.ext.setdefault(KEY, {})
    state.setdefault("seq", {"bloc": 0, "contract": 0, "shipment": 0})
    state.setdefault("blocs", [])
    state.setdefault("contracts", [])
    state.setdefault("contract_changes", [])
    state.setdefault("shipments", [])
    return state


def next_id(state: dict[str, Any], kind: str) -> int:
    seq = state["seq"]
    seq[kind] = seq.get(kind, 0) + 1
    return seq[kind]


def island_state(island: IslandState) -> dict[str, Any]:
    """島の貿易の状態（外貨の持ち高・為替のレート・入っている圏の見え方・海外の商人）。"""
    return island.ext.setdefault(KEY, {})


def started(island: IslandState) -> bool:
    """島に貿易の仕組み（港・海運業・商社）を置き終えたか（setup.py）。"""
    return "since" in island.ext.get(KEY, {})


# --- 国の倉庫に届いた腐る物 ------------------------------------------------------

TO_MARKET = "to_market"
# 契約で届いて市場に出している傷まない荷の控え（MK-66。market.contract_clearance が入のとき）。財 →
# {"cost": 1 単位の仕入れ値, "expected": 売れ行きの見込み, "line": 持ちすぎの線, "turns": 線を超えて
# 続いたターン, "start": 値引きの始まりの指値, "steps": 値幅ずつ下げた回数}。後ろの 4 つは持ちすぎの
# 間だけ
MARKET_BOOK = "to_market_book"


def to_market(island: IslandState) -> dict[str, int]:
    """国の倉庫に船で届いた腐る物（契約で買った食品など）のうち、まだ島の市場で売れていない量
    （財 → 量）。市場の段が、売り切れるか傷んで捨てられるまで、毎ターン指値なしで売りに出す
    （試し遊びで、契約で輸入した食品が倉庫で腐り、住民に回らなかったため。
    market.landed_ask_by_demand が入なら、足りないときは値上げ、余るときは値下げした指値で出す。
    MK-56）。閉じた施設から国が引き取った在庫も、ここに足して売りに出す（回6。modules/firms の
    take_over_stock）。"""
    return island.ext.get(KEY, {}).get(TO_MARKET, {})


def send_to_market(island: IslandState, good: str, qty: int, cost: int | None = None) -> None:
    """国の倉庫に届いた腐る物 qty を、市場に出す量に足す。

    cost は、契約で届いた傷まない物に国が払った額（自国通貨）。渡せば、売れ残りと合わせた 1 単位の
    仕入れ値を控える（MK-66。持ちすぎの分の値引きの始まりと止まり）。払った額の分からない物（閉じた
    施設から引き取った在庫、もらった物）は、今の島の値段で数える（それだけなら控えず、値引きもせずに
    島の値段で売る）。"""
    left = island_state(island).setdefault(TO_MARKET, {})
    held = left.get(good, 0)
    left[good] = held + qty
    book = market_book(island).get(good)
    if (cost is None and book is None) or held + qty <= 0:
        return
    price = island.economy.prices.get(good, 0)
    before = book["cost"] if book is not None else price
    added = unit_price(cost, qty) if cost is not None else price
    book = island_state(island).setdefault(MARKET_BOOK, {}).setdefault(good, {})
    book["cost"] = (before * held + added * qty) // (held + qty)


def contract_clearance_on(config: GameConfig) -> bool:
    """契約で届いて市場に出した傷まない荷の、持ちすぎの分を値引きして売る切り替え（MK-66・W-443、
    market.contract_clearance）。古い設定では切。"""
    return bool(config.get("market").get("contract_clearance", False))


def market_book(island: IslandState) -> dict[str, dict[str, int]]:
    """契約で届いて市場に出している傷まない物の控え（MARKET_BOOK）。"""
    return island.ext.get(KEY, {}).get(MARKET_BOOK, {})


# --- 通貨の名前 ------------------------------------------------------------------


def currency_labels(names: dict[int, tuple[str, str]]) -> dict[int, str]:
    """島の番号 → (国名, 通貨の名前) から、見せる通貨の名前を作る。同じ名前の通貨がほかの島にも
    あれば国名を前に付ける（「〇〇国のクレジット」。建国のときに通貨の名前を自由に決めるので、
    重なると契約やレートでどの国の通貨か分からないため）。"""
    count = Counter(currency for _, currency in names.values())
    return {
        i: gettext("{name}の{currency}").format(name=name, currency=currency)
        if count[currency] > 1
        else currency
        for i, (name, currency) in names.items()
    }


def currency_label(world: WorldState, island_id: int) -> str:
    """通貨（番号は島の番号）の見せる名前。島がなければ番号。"""
    names = {
        i: (island.name, island.names.get("currency", island.name))
        for i, island in world.islands.items()
    }
    return currency_labels(names).get(island_id, str(island_id))


# --- 施設 ------------------------------------------------------------------------


def is_port(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("trade.port_facility")


def is_shipping(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("trade.shipping_facility")


def is_trader(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("trade.trader_facility")


def is_trade_facility(config: GameConfig, f: Facility) -> bool:
    """港・海運業・商社（ふつうの工場とは別の決まりで動く施設）。"""
    return is_port(config, f) or is_shipping(config, f) or is_trader(config, f)


def port_of(island: IslandState, config: GameConfig) -> Facility | None:
    """動いている港（建っていて、閉鎖中・差し押さえ中でない。なければ None）。いくつもあれば番号の
    一番小さい港。施設を並べ替えずに 1 回なめて選ぶ（W-236 K-1。貿易の段が 1 ターンに何万回も
    呼ぶ）。"""
    kind = config.get("trade.port_facility")
    best: Facility | None = None
    for f in island.facilities:
        if f.kind == kind and f.built and not is_stopped(f) and (best is None or f.id < best.id):
            best = f
    return best


def lighters(island: IslandState, config: GameConfig) -> bool:
    """港が動いていない島の荷の出入り（はしけ。2026-12-06 本人の決め）: 貿易を始めた島に動いている
    港がなければ、外国の船や他国の船が沖に泊まり、浜からはしけで少しだけ積み下ろしする（1 ターンに
    trade.lighter.capacity トンまで。運賃は trade.lighter.rate 倍）。港がなくなって港の資材も
    輸入できず抜け出せなくなる（AI 接続の試しで見つかった詰み）のを防ぐ。"""
    settings = config.get("trade").get("lighter") or {}
    if not settings.get("enabled") or not island.has_economy or not started(island):
        return False
    return port_of(island, config) is None


def lighter_rate(config: GameConfig, *islands: IslandState) -> float:
    """はしけで積むか下ろす端があるときの運賃の倍率（どちらの端も港なら 1）。"""
    settings = config.get("trade").get("lighter") or {}
    if any(lighters(i, config) for i in islands):
        return float(settings.get("rate", 1))
    return 1.0


def ports_of(island: IslandState, config: GameConfig) -> list[Facility]:
    """動いている港の全部（番号の順）。扱える量はこの全部を合わせた 1 つの枠（W-310）。
    荷の出入り口のマスは port_of の 1 つ。"""
    kind = config.get("trade.port_facility")
    return sorted(
        (f for f in island.facilities if f.kind == kind and f.built and not is_stopped(f)),
        key=lambda f: f.id,
    )


def shipping_of(island: IslandState, config: GameConfig) -> Facility | None:
    """海運業（種類だけで選ぶ。港と違い、建っているか・止まっているかは見ない。なければ None）。
    いくつもあれば番号の一番小さい物を、並べ替えずに 1 回なめて選ぶ（W-236 K-1）。"""
    kind = config.get("trade.shipping_facility")
    best: Facility | None = None
    for f in island.facilities:
        if f.kind == kind and (best is None or f.id < best.id):
            best = f
    return best


def traders_of(island: IslandState, config: GameConfig, turn: int | None = None) -> list[Facility]:
    """動いている商社（番号の順）。

    turn を渡すと、そのターンに暴動・災害・占領で止まっている商社（halted_until）も除く。止まって
    いる商社は人が来ず（雇用の段）、新しい注文も外貨の両替もしない（W-159）。手元と運ぶ途中の荷は
    そのまま持ち、止まりが解けたら売り買いを続ける。turn を渡さないのは、荷の持ち主を数える所
    （輸入している財・運賃のマス）。
    """
    kind = config.get("trade.trader_facility")
    return sorted(
        (
            f
            for f in island.facilities
            if f.kind == kind
            and f.built
            and not is_stopped(f)
            and (turn is None or f.ext.get("halted_until", 0) < turn)
        ),
        key=lambda f: f.id,
    )


def site_of(island: IslandState, config: GameConfig) -> tuple[int, int] | None:
    """島の外との荷の出入り口（港のマス）。港がなければ首都。港がいくつもあれば番号の一番小さい港
    （荷の出入り口の全部は sites_of）。"""
    port = port_of(island, config)
    if port is not None:
        return (port.x, port.y)
    return island.capital


def sites_of(island: IslandState, config: GameConfig) -> tuple[tuple[int, int], ...]:
    """島の外との荷の出入り口になる港のマスの全部（番号の順。W-317）。港がなければ首都だけ。

    動いている港はどれも荷の出入り口で、島の中の運賃は取引の相手に一番近い港から数える（現実の港が
    いくつもある国は、荷主が近い港を使う）。扱える量は港を合わせた 1 つの枠（W-310）。"""
    ports = ports_of(island, config)
    if ports:
        return tuple((p.x, p.y) for p in ports)
    return (island.capital,) if island.capital is not None else ()


# --- 財の重さ --------------------------------------------------------------------


def tradable(defs: Defs, good: str) -> bool:
    """島の外へ運べる財か（goods.yaml に freight_weight がある）。"""
    return "freight_weight" in defs.goods.get(good, {})


def tradable_goods(defs: Defs) -> list[str]:
    """貿易圏の市場と商社で扱う財。軍事品（arms）は国どうしの契約と物の援助でだけ動く。"""
    return sorted(g for g in defs.goods if tradable(defs, g) and not defs.goods[g].get("arms"))


FX_PRIORITY_DEFAULT = 3  # goods.yaml に fx_priority のない財（原料と部品と同じ順）


def fx_priority(defs: Defs, good: str) -> int:
    """計画経済の国営の商社が少ない外貨を使う順（1 が先。goods.yaml の fx_priority。FX-76）。"""
    return int(defs.goods.get(good, {}).get("fx_priority", FX_PRIORITY_DEFAULT))


def contract_goods(defs: Defs) -> list[str]:
    """国どうしの契約と物の援助に使える財（軍事品を含む。MI-17）。"""
    return sorted(g for g in defs.goods if tradable(defs, g))


def _milli_per_unit(defs: Defs, good: str) -> float:
    """計算の量 1 の荷の重さ（1000 分の 1 トン）。

    freight_weight は見せる 1 単位（トンの財は 1 トン、自動車は 1 台）の実際の重さ。計算の量 1 は
    見せる量 display_scale ぶん、計算の重さ 1 は見せる重さ weight_scale ぶん（トンの財の
    display_scale）なので、その比を掛ける。掛けないと 1 台ずつ数える品が 25 倍の荷になり、
    港と船を使い切って運賃も 25 倍になった（公開世界 #25/123）。"""
    raw = defs.goods[good].get("freight_weight", 0)
    if raw <= 0:
        return 0.0
    return raw * defs.display_scale(good) / defs.weight_scale() * QUANTITY_SCALE


def unit_weight(defs: Defs, good: str) -> int:
    """財 1 単位（計算の量）の重さ（1000 分の 1 トン。重さがあれば 1 以上）。

    量の多い計算は weight と qty_of_weight を使う（軽い品は丸めで重くなる）。"""
    value = _milli_per_unit(defs, good)
    return max(1, round(value)) if value > 0 else 0


def unit_tons(defs: Defs, good: str) -> float:
    """財 1 単位（計算の量）の重さ（計算のトン。丸めない。重さのない財は 0）。"""
    return _milli_per_unit(defs, good) / QUANTITY_SCALE


def weight(defs: Defs, good: str, qty: int) -> int:
    """量 qty（1000 分の 1 単位）の重さ（1000 分の 1 トン。切り上げ）。"""
    value = _milli_per_unit(defs, good)
    unit = round(value)
    if abs(value - unit) < 1e-6:  # トンの財と多くの品は整数で数える
        return -(-qty * unit // QUANTITY_SCALE)
    return math.ceil(qty * value / QUANTITY_SCALE - 1e-9)


def qty_of_weight(defs: Defs, good: str, load: int) -> int:
    """重さ load（1000 分の 1 トン）で運べる量（1000 分の 1 単位。重さのない財は限りなし）。"""
    value = _milli_per_unit(defs, good)
    if value <= 0:
        return 10**15
    unit = round(value)
    if abs(value - unit) < 1e-6:
        return load * QUANTITY_SCALE // unit
    return int(load * QUANTITY_SCALE / value + 1e-9)


# --- 距離と航海 --------------------------------------------------------------------


def distance(a: IslandState, b: IslandState) -> float:
    """世界マップの区画の中心どうしの直線の距離（区画）。"""
    return math.hypot(a.wx - b.wx, a.wy - b.wy)


def one_way_turns(config: GameConfig, a: IslandState, b: IslandState) -> int:
    """片道のターン数: 距離 ÷ trade.ship_speed を切り上げ、少なくとも 1。"""
    return max(1, math.ceil(distance(a, b) / config.get("trade.ship_speed") - 1e-9))


def cells(a: IslandState, b: IslandState) -> int:
    """運賃を数える区画の数（距離を切り上げた整数。少なくとも 1）。"""
    return max(1, math.ceil(distance(a, b) - 1e-9))
