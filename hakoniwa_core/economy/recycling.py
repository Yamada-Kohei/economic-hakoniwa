"""鉄くずと都市鉱山（W-58 の E35。設計書 5 施設と企業 FM-88）。切り替え recycling.enabled
（既定は切）。

入のとき、捨てた物の金属を島の都市鉱山（``economy.ext["urban_mine"]``: くずの財 → まだ集めて
いない量。1000 分の 1）にためます。

- 入る物（``discard``。1 単位に入っている金属は recycling.content）: 設備の傷み（決算の段）、
  取り除いた施設に残った設備（閉鎖・倒産と差し押さえの取り壊し・取り壊しの命令。
  ``scrap_facility``）、家計の自動車（市場の段）と運送業のトラック（雇用の段）の廃車、土木業者の
  重機の傷み（雇用の段）、電子機器を使う作り方（自動化・電子化）で使った電子機器（生産の段）、
  寿命の船（貿易の段）。
- 出る物: 回収業者（定義の ``urban_mine`` の施設）が集めた分（生産の段。``collect``）と、集めない
  まま失われる分（年 recycling.loss。決算の段の ``close_turn``）。
- 回収業者は、島じゅうの業者で 1 ターンに都市鉱山の recycling.reach の割合まで集められます。業者が
  多ければ全力の産出の割合で分け（``share``）、届かない分だけ雇う人数と稼働率を下げます（止まった
  わけ scrap）。くずの値段が人手の費用に届かなければ、ほかの工場と同じく作る量を下げ、閉じます。
- 民営の回収業者が新しく建つのは、手の届くくずで、今の業者とあわせて全力の recycling.entry_share の
  割合より多く動けるときだけです（``entry_room``）。

切のときは何も書かず、読み込んだ定義にも鉄くず・銅くず・回収業者・電炉がありません（定義の
requires_setting）。
"""

from __future__ import annotations

from collections.abc import Mapping

from hakoniwa_core import facilities as fac
from hakoniwa_core import scale
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import is_stopped
from hakoniwa_core.state import Facility, IslandState
from hakoniwa_core.units import from_milli

URBAN_MINE = "urban_mine"  # economy.ext: くずの財 → 都市鉱山の量（1000 分の 1）
DISCARDED = "urban_mine_discarded"  # economy.ext: 前の決算から入った量（統計の後に消す）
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
    """取り除く施設 f に残った設備（建てたときの資材の残り）の金属を都市鉱山に入れる。"""
    if not enabled(config):
        return
    from hakoniwa_core.economy import equipment

    if equipment.has_equipment(defs, config, f):
        discard(island, config, equipment.holdings(defs, f))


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


def capacity(island: IslandState, defs: Defs, good: str) -> int:
    """島の回収業者がくず good を全力で集めたときの量（作り方の産出 × 規模 × 生産性）。"""
    return sum(fac.outputs_of(defs, y).get(good, 0) for y in _yards(island, defs))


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


def collect(island: IslandState, good: str, qty: int) -> None:
    """回収業者が集めた量を都市鉱山から引く。"""
    mine = island.economy.ext.get(URBAN_MINE)
    if not mine or qty <= 0:
        return
    mine[good] = max(0, mine.get(good, 0) - qty)


def entry_room(island: IslandState, defs: Defs, config: GameConfig, kind: str, recipe: str) -> bool:
    """民営の施設 kind が作り方 recipe で新しく建てられるか（回収業者だけを見る）: 手の届くくずで、
    今の業者とあわせて全力の recycling.entry_share の割合より多く動けるとき。"""
    if not defs.facilities[kind].get("urban_mine"):
        return True
    need = config.get("recycling.entry_share")
    for good, qty in defs.facilities[kind]["recipes"][recipe]["outputs"].items():
        if available(island, config, good) <= (capacity(island, defs, good) + qty) * need:
            return False
    return True


def close_turn(island: IslandState, config: GameConfig) -> None:
    """決算の段の終わり: 集めないまま失われる分（年 recycling.loss）を引き、統計を残す。"""
    if not enabled(config) or not island.has_economy:
        return
    ext = island.economy.ext
    mine = ext.get(URBAN_MINE, {})
    added = ext.pop(DISCARDED, {})
    rate = config.get("recycling.loss") / YEAR
    for good in sorted(set(mine) | set(added)):
        have = mine.get(good, 0)
        lost = round(have * rate)
        if lost > 0:
            mine[good] = have - lost
        island.stats[f"recycling.urban_mine.{good}"] = from_milli(mine.get(good, 0))
        island.stats[f"recycling.discarded.{good}"] = from_milli(added.get(good, 0))
        island.stats[f"recycling.lost.{good}"] = from_milli(lost)
