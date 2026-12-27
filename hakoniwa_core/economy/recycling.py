"""鉄くずと都市鉱山（W-58 の E35。設計書 5 施設と企業 FM-88）。切り替え recycling.enabled
（2026-12-21 に既定を入）。

入のとき、捨てた物の金属を島の都市鉱山（``economy.ext["urban_mine"]``: くずの財 → まだ集めて
いない量。1000 分の 1）にためます。

- 入る物（``discard``。1 単位に入っている金属は recycling.content）: 設備の傷み（決算の段）、
  取り除いた施設に残った設備（閉鎖・倒産と差し押さえの取り壊し・取り壊しの命令。
  ``scrap_facility``）、家計の自動車（市場の段）と運送業のトラック（雇用の段）の廃車、土木業者の
  重機の傷み（雇用の段）、電子機器を使う作り方（自動化とアルミ版の自動化 MI-70・電子化）で使い
  終えた電子機器（生産の段。部品として製品に入る分は製品を捨てるときに入る）、寿命の船（貿易の段）。
- 出る物: 回収業者（定義の ``urban_mine`` の施設）が集めた分（生産の段。``collect``）と、集めない
  まま失われる分（年 recycling.loss。決算の段の ``close_turn``）。
- 回収業者は、島じゅうの業者で 1 ターンに都市鉱山の recycling.reach の割合まで集められます。業者が
  多ければ全力の産出の割合で分け（``share``）、届かない分だけ雇う人数と稼働率を下げます（止まった
  わけ scrap）。くずの値段が人手の費用に届かなければ、ほかの工場と同じく作る量を下げ、閉じます。
- 民営の回収業者が新しく建つ・建て増す・作り方を替えるのは、続けて集められるくずで、今の業者と
  あわせて全力の recycling.entry_share の割合より多く動けるときだけです（``entry_room``・
  ``outlook``）。続けて集められる量は、たまった量でなく、直近 recycling.flow_turns ターンに捨てた
  量の平均 × reach ÷（reach ＋ 1 ターンに失われる割合）≒ 0.9 で見ます（``sustained``。ネオンの
  見直し #9589: たまった量 × reach で見ると、続けて集められる量の最大 10 倍に見える。small の種 8 の
  島 4 では、たまった分で電炉が建ち、集め終えるとくずが足りずに閉じた）。実際に集める量は都市鉱山 ×
  reach のまま（``share``）。新しい業者は、前の業者の工事と開店を待たずに建つ。買いたい量（くずの
  足りない使い手の要る量 ``needed`` を含む）と続けて集められる量の、どちらからも今の業者の全力と
  工事中の業者の分を引き、少ないほうの残りの分だけ売れると見る（modules/firms の _yard_fill）。
  売り逃しの建て増しと、くずが品切れ続きの電炉などと組で建つ業者も、くずの残りまで（``room_for``）。
- くずを使う作り方（電炉と銅くずの精錬）の民営の参入と建て増しは、続けて集められるくずから島の
  使い手が全力で使う量を引いた空きが、新しい施設の全力の使う量の firms.entry_gap 倍あるときだけです
  （``entry_room``。回収業者を増やしても、続けて集められる量より多くは集まらない）。

切のときは何も書かず、読み込んだ定義にも鉄くず・銅くず・回収業者・電炉がありません（定義の
requires_setting）。
"""

from __future__ import annotations

from collections.abc import Mapping

from hakoniwa_core import facilities as fac
from hakoniwa_core import scale, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import is_recycled
from hakoniwa_core.economy import is_contractor, is_stopped, is_transport
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.units import from_milli

URBAN_MINE = "urban_mine"  # economy.ext: くずの財 → 都市鉱山の量（1000 分の 1）
DISCARDED = "urban_mine_discarded"  # economy.ext: 前の決算から入った量（統計の後に消す）
# economy.ext: くずの財 → 直近 recycling.flow_turns ターンの決算ごとに入った量（古い順。
# 1000 分の 1）
FLOW = "urban_mine_flow"
# island.scratch: 回収業者の番号 → 雇用の段で手の届くくずに合わせて縛った人数（そのターンだけ）
CREW = "scrap_crew"
FULL = fac.FULL


def enabled(config: GameConfig) -> bool:
    try:
        return bool(config.get("recycling.enabled"))
    except KeyError:
        return False


def pool(island: IslandState) -> dict[str, int]:
    """都市鉱山（くずの財 → まだ集めていない量）。"""
    return island.economy.ext.get(URBAN_MINE, {})


def content(config: GameConfig, good: str) -> Mapping[str, float]:
    """捨てた財 good 1 単位に入っている金属（くずの財 → 量）。game.yaml の数は国の大きさの倍 1 の
    数なので、1 単位が倍の分だけ大きくなる財（大きな貨物船。scale.GROWN）には倍を掛ける。"""
    per = config.get("recycling.content").get(good, {})
    if good in scale.GROWN:
        k = scale.people(config)
        return {scrap: qty * k for scrap, qty in per.items()}
    return per


def discard(island: IslandState, config: GameConfig, goods: Mapping[str, int]) -> None:
    """捨てた物（財 → 量。1000 分の 1）の金属を都市鉱山に入れる。切なら何もしない。"""
    if not enabled(config) or not island.has_economy:
        return
    mine = island.economy.ext.setdefault(URBAN_MINE, {})
    added = island.economy.ext.setdefault(DISCARDED, {})
    for good, qty in sorted(goods.items()):
        if qty <= 0:
            continue
        for scrap, per in sorted(content(config, good).items()):
            amount = round(qty * per)
            if amount > 0:
                mine[scrap] = mine.get(scrap, 0) + amount
                added[scrap] = added.get(scrap, 0) + amount


def scrap_facility(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> None:
    """取り除く施設 f に残った設備（建てたときの資材の残り）と、持っていた重機（土木業者）・
    トラック（運送業）の金属を都市鉱山に入れる（重機とトラックは設備の外に持つ。土木業者は産出物が
    なく設備も持たないので、前は取り壊しで重機の鉄が消えていた。ネオンの見直し #9589）。"""
    if not enabled(config):
        return
    from hakoniwa_core.economy import equipment, trucks
    from hakoniwa_core.modules.infrastructure import machines

    if equipment.has_equipment(defs, config, f):
        discard(island, config, equipment.holdings(defs, f))
    if is_contractor(config, f) and machines.owned(f) > 0:
        discard(island, config, {machines.settings(config)["good"]: machines.owned(f)})
    if is_transport(config, f) and trucks.owned(f) > 0:
        discard(island, config, {config.get("freight.trucks.good"): trucks.owned(f)})


def is_yard(defs: Defs, f: Facility) -> bool:
    """回収業者（定義の urban_mine）か。"""
    return bool(defs.facilities[f.kind].get("urban_mine"))


def _yards(island: IslandState, defs: Defs) -> list[Facility]:
    """島で動ける回収業者（建ち終わり、閉鎖の途中でも差し押さえで止まってもいない）。"""
    return [
        y
        for y in island.facilities
        if y.built and fac.located(y) and is_yard(defs, y) and not is_stopped(y)
    ]


def available(island: IslandState, config: GameConfig, good: str) -> int:
    """このターンに島じゅうの回収業者が集められるくず good の量（都市鉱山 × recycling.reach）。"""
    return round(pool(island).get(good, 0) * config.get("recycling.reach"))


def capacity(island: IslandState, defs: Defs, good: str, worn: bool = False) -> int:
    """島の回収業者がくず good を全力で集めたときの量（作り方の産出 × 規模 × 生産性）。worn が真なら
    設備の傷んだ分を除く。"""
    return sum(
        fac.scale(fac.outputs_of(defs, y).get(good, 0), fac.equipment_cap(y) if worn else FULL)
        for y in _yards(island, defs)
    )


def building(island: IslandState, defs: Defs, good: str) -> int:
    """工事中の回収業者がくず good を全力で集めるようになる量（民営も国営も）。"""
    return sum(
        fac.recipe_of(defs, y)["outputs"].get(good, 0)
        for y in island.facilities
        if is_yard(defs, y) and not y.built
    )


def share(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """回収業者 f がこのターンに動ける割合（1000 分の 1）: 手の届くくず ÷ 島の業者の全力。"""
    found = FULL
    for good in fac.recipe_of(defs, f)["outputs"]:
        total = capacity(island, defs, good)
        if total > 0:
            found = min(found, fac.ratio(available(island, config, good), total))
    return found


def reach_crew(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int | None:
    """回収業者 f が手の届くくずで要る働き手（全力の働き手 × share）。全力まで届けば None（ふだんの
    決め方のまま）。雇う人数は、これと売れ行き・原料で決まるふだんの人数の少ないほう。"""
    reach = share(island, defs, config, f)
    if reach >= FULL:
        return None
    return fac.scale(fac.workers_of(defs, f), reach)


def sustained(island: IslandState, config: GameConfig, good: str) -> int:
    """くず good を島じゅうの回収業者が続けて集められる量の見込み（1 ターン。1000 分の 1）: 直近
    recycling.flow_turns ターンに捨てた量の平均 × reach ÷（reach ＋ 1 ターンに失われる割合）。業者が
    十分いて都市鉱山がつり合ったときに集まる量（reach 0.15・年の loss 0.2 で約 0.9）。"""
    history = island.economy.ext.get(FLOW, {}).get(good, [])
    if not history:
        return 0
    reach = config.get("recycling.reach")
    kept = reach / (reach + config.get("recycling.loss") / YEAR)
    return round(sum(history) / len(history) * kept)


def room_for(
    island: IslandState, defs: Defs, config: GameConfig, outputs: Mapping[str, int]
) -> float:
    """産出 outputs の回収業者を足す（新しく建てる・建て増す）とき、足す分が動ける割合の見込み（0〜
    1）: 続けて集められるくず（``sustained``）から、今の業者の全力（設備の傷んだ分を除く）と工事中の
    業者の全力を引いた残り ÷ 足す産出。残りがなければ 0（今の業者でもう集めきれる）。

    売れると見込む割合は、合図から建つ業者も、電炉といっしょに建つ業者も、売り逃しで建て増す業者も、
    この割合までにする。買い手の欲しがる量や、たまったくずで売り切れが続く間の売り逃しだけで見ると、
    くずの残りがない島でも業者が増え、くずを分け合って倒れる（ネオンの見直し #9778・#9816）。"""
    found = 1.0
    for good, qty in outputs.items():
        running = capacity(island, defs, good, worn=True) + building(island, defs, good)
        found = min(found, (sustained(island, config, good) - running) / qty)
    return max(0.0, found)


def outlook(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, recipe: str | None = None
) -> int:
    """回収業者 f が作り方 recipe（既定は今の作り方）で続けて動ける割合の見込み（1000 分の 1）:
    続けて集められる量（``sustained``）÷ 島の業者の全力（f がまだその作り方で動いていなければ、f の
    全力を足す）。参入・建て増し・作り方の見直しの見積もりに使う（実際に動ける割合は
    ``share``）。"""
    name = recipe or f.recipe
    counted = name == f.recipe and any(y is f for y in _yards(island, defs))
    p = fac.productivity_of(f)
    found = FULL
    for good, qty in defs.facilities[f.kind]["recipes"][name]["outputs"].items():
        total = capacity(island, defs, good)
        if not counted:
            total += qty * fac.size_of(f) * p // FULL
        if total > 0:
            found = min(found, fac.ratio(sustained(island, config, good), total))
    return found


def hold_crew(island: IslandState, f: Facility, crew: int | None, need: int) -> None:
    """雇用の段: 回収業者 f を手の届くくずに合わせて need より少なく雇うなら、その人数を残す（生産の
    段の止まったわけに使う。雇用の段と生産の段の間に都市鉱山が増えても、労働者不足と取り違えない。
    ネオンの見直し #9589）。"""
    held = island.scratch.setdefault(CREW, {})
    if crew is not None and crew < need:
        held[f.id] = crew
    else:
        held.pop(f.id, None)


def held_crew(island: IslandState, f: Facility) -> int | None:
    """雇用の段で、回収業者 f を手の届くくずに合わせて縛った人数（縛らなかったか、雇用の段を
    通っていなければ None）。"""
    return island.scratch.get(CREW, {}).get(f.id)


def collect(island: IslandState, good: str, qty: int) -> None:
    """回収業者が集めた量を都市鉱山から引く。"""
    mine = island.economy.ext.get(URBAN_MINE)
    if not mine or qty <= 0:
        return
    mine[good] = max(0, mine.get(good, 0) - qty)


def collected(defs: Defs, good: str) -> bool:
    """good が回収業者の集めるくず（回収業者の作り方の産出）か。"""
    return any(
        good in spec["outputs"]
        for fdef in defs.facilities.values()
        if fdef.get("urban_mine")
        for spec in fdef["recipes"].values()
    )


def in_use(island: IslandState, defs: Defs, good: str) -> int:
    """島の施設（建ち終わり、止まっていない）がくず good を全力で使う量（規模の分。1000 分の
    1）。くずを混ぜるだけの施設（製鉄所）は、くずがなくても鉄鉱石で動くので、今使っている分だけ。"""
    total = 0
    for f in island.facilities:
        if not f.built or is_stopped(f):
            continue
        qty = fac.recipe_of(defs, f)["inputs"].get(good, 0)
        if qty and fac.is_charge(defs, f.kind, good):
            qty = fac.scale(qty, f.operating_rate)
        total += qty
    return total


def needed(island: IslandState, defs: Defs, good: str) -> int:
    """くず good が足りれば島の使い手（建ち終わり、止まっていない施設）が使う量（1 ターン。1000 分の
    1）: くずの品切れ（input）か高さ（input_price）で動けなかった施設は、設備の傷みを除いた全力で、
    ほかの施設は動いた割合で数える（鋼鉄が売れ残って作る量を下げた電炉の分まで、業者を増やさない。
    使い残しの力 FM-91 と同じわけの分け方）。くずを混ぜる製鉄所は、今は混ぜていなくても、上限まで
    混ぜる量で数える。"""
    total = 0
    for f in island.facilities:
        user = fac.with_charge(f, FULL) if fac.is_charge(defs, f.kind, good) else f
        qty = fac.recipe_of(defs, user)["inputs"].get(good, 0)
        if not qty or not f.built or is_stopped(f):
            continue
        head, tail = stops.split(f.status)
        starved = head in (stops.INPUT, stops.INPUT_PRICE) and tail == good
        total += fac.scale(qty, fac.equipment_cap(f) if starved else f.operating_rate)
    return total


def entry_room(island: IslandState, defs: Defs, config: GameConfig, kind: str, recipe: str) -> bool:
    """民営の施設 kind が作り方 recipe で新しく建てられるか（建て増しも同じ）。回収業者は、続けて
    集められるくず（``sustained``）で、今の業者（工事中も）とあわせて全力の recycling.entry_share の
    割合より多く動けるとき。くずを使う作り方（電炉と銅くずの精錬）は、続けて集められるくずから島の使い手が全力で
    使う量（``in_use``）を引いた空きが、新しい施設（建て増しなら増やす分）の全力の使う量の
    firms.entry_gap 倍あるとき（回収業者を増やしても、続けて集められる量より多くは集まらない。前は
    回収業者をまだ建てられれば電炉が建ち、回収業者を小さくした短い試しでは 90 ターン目に 12 島で
    電炉が 11〜13 建ち、全力の 1〜2 割しか動かなかった）。ほかの施設は見ない。"""
    spec = defs.facilities[kind]["recipes"][recipe]
    if defs.facilities[kind].get("urban_mine"):
        need = config.get("recycling.entry_share")
        for good, qty in spec["outputs"].items():
            full = capacity(island, defs, good) + building(island, defs, good) + qty
            if sustained(island, config, good) <= full * need:
                return False
        return True
    if not is_recycled(spec):
        return True  # くずを使わない作り方（切の定義にはくずを使う作り方がない）
    gap = config.get("firms.entry_gap")
    for good, qty in spec.get("inputs", {}).items():
        if not collected(defs, good):
            continue
        if sustained(island, config, good) - in_use(island, defs, good) < qty * gap:
            return False
    return True


def obtainable(island: IslandState, defs: Defs, config: GameConfig, good: str) -> bool:
    """くず good を混ぜる施設（製鉄所）が買い注文を出すか: 島で直近に売りに出ているか、民営の回収
    業者がこれから建てられるだけのくずが出ている（``entry_room``）とき。注文がなければ、電炉のない島
    ではくずの値段が動かず、業者がいつまでも建たない。どちらでもない島（くずの出ない若い島・民間が
    建てられない島）では、買えない注文を出し続けない。"""
    from hakoniwa_core.modules.firms import private_allowed

    if any(island.economy.finance.get("supply", {}).get(good, ())):
        return True
    return any(
        good in spec["outputs"]
        and private_allowed(defs, island, kind)
        and entry_room(island, defs, config, kind, name)
        for kind, fdef in sorted(defs.facilities.items())
        if fdef.get("urban_mine")
        for name, spec in sorted(fdef["recipes"].items())
    )


def refresh_charges(island: IslandState, defs: Defs, config: GameConfig) -> None:
    """雇用の段の初め: くずを混ぜられる施設（製鉄所）が、このターンに混ぜる量と、次の市場で買うかを
    決める（facilities.refresh_charge）。"""
    if not island.has_economy:
        return
    orders: dict[str, bool] = {}
    for f in island.facilities:
        charge = fac.charge_of(defs, f.kind)
        if charge is None:
            continue
        good = charge["good"]
        if good not in orders:
            orders[good] = obtainable(island, defs, config, good)
        fac.refresh_charge(defs, f, orders[good])


def close_turn(island: IslandState, config: GameConfig) -> None:
    """決算の段の終わり: 集めないまま失われる分（年 recycling.loss）を引き、捨てた量の記録
    （``sustained`` の見込みに使う）と統計を残す。"""
    if not enabled(config) or not island.has_economy:
        return
    ext = island.economy.ext
    mine = ext.get(URBAN_MINE, {})
    added = ext.pop(DISCARDED, {})
    rate = config.get("recycling.loss") / YEAR
    keep = config.get("recycling.flow_turns")
    goods = sorted(set(mine) | set(added) | set(ext.get(FLOW, {})))
    flows = ext.setdefault(FLOW, {}) if goods else {}
    for good in goods:
        flows[good] = [*flows.get(good, []), added.get(good, 0)][-keep:]
        have = mine.get(good, 0)
        lost = round(have * rate)
        if lost > 0:
            mine[good] = have - lost
        island.stats[f"recycling.urban_mine.{good}"] = from_milli(mine.get(good, 0))
        island.stats[f"recycling.discarded.{good}"] = from_milli(added.get(good, 0))
        island.stats[f"recycling.lost.{good}"] = from_milli(lost)
