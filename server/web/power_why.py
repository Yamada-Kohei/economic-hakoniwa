"""電力が足りないときの注意に添える、いちばん大きいわけと打てる手（UI-137、台帳 W-484）。

ホームの「注意」「今月すべきこと」・建国から 1 年の「次にすること」・国の要約（API・MCP）で、同じ文
と同じ行き先を使います。前のターンの終わりに島に残っている記録だけで選び、計算は変えません（決め方の
表は設計書 11 の「電力が足りないわけ」）。施設の中身は持ち主だけの物なので、持ち主にだけ出します。
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import NamedTuple

from django.urls import reverse
from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature, stock, stops
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import equipment, is_seized, is_stopped, standing
from hakoniwa_core.geo import shortest_path
from hakoniwa_core.modules.market import GROUP_WAREHOUSE
from hakoniwa_core.modules.production import Production
from hakoniwa_core.naming import facility_name
from hakoniwa_core.state import OWNER_STATE, Facility, IslandState
from hakoniwa_core.trade import contracts
from hakoniwa_core.units import QUANTITY_SCALE, to_milli
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import display, reports, todo, trade
from server.world import models as m
from server.world.repository import load_island

# 燃料を買えなかったわけ（economy["short"]）ごとの、今までの手（display.STATUS_HINTS）
SHORT_HINTS = {"price": "input_price", "funds": "funds"}


class Remedy(NamedTuple):
    """打てる手の文と行き先（page は「次にすること」の行の、画面の名前）。"""

    action: str
    page: str
    url: str
    link: str


class Why(NamedTuple):
    """わけと打てる手。mark は設計書の表の印（A1・A2・B・C・B2・D）。"""

    mark: str
    cause: str
    remedy: Remedy

    def after(self, *before: str) -> str:
        """文 before の後ろに、わけと手をつないだ文（手の付くほかの行と同じく、句点で終わる）。"""
        return todo.with_hint(display.sentences([*before, self.cause]), self.remedy.action)


class _Place(NamedTuple):
    """電気の要る町か施設: 要る量・マス・町か。"""

    need: int
    x: int
    y: int
    town: bool


@dataclass
class _Net:
    """送電網 1 つの、発電所と、電気の要る町と施設。"""

    plants: list[Facility] = field(default_factory=list)
    places: list[_Place] = field(default_factory=list)

    @property
    def unsold(self) -> int:
        return sum(offered - sold for offered, sold in map(_sales, self.plants))

    @property
    def short(self) -> bool:
        """足りない網か: 出した電気が全部売れたか、要る量が出した量より大きい。計算の側の不足（要る
        量 − 売りに出した量）と同じ見方で、料金が上がって少し売れ残った網も入る。"""
        need = sum(p.need for p in self.places)
        return need > 0 and (self.unsold <= 0 or need > sum(_sales(f)[0] for f in self.plants))


def look(row: m.Island, stats: dict[str, float]) -> Why | None:
    """電力の足りない国 row の、いちばん大きいわけと打てる手。stats は直近のターンの統計。足りている
    国（島を読まない）と、記録からわけを決められない月は None。"""
    share = stats.get("power.short_supply", 0.0)
    if not share:
        return None
    island = load_island(row)
    nets = _nets(island, row.world.turn)
    plants = [f for net in nets for f in net.plants]
    if not plants:
        return _no_plant(row, island)
    missing = share * stats.get("power.demand", 0.0) * QUANTITY_SCALE
    dark = [p for net in nets if not net.plants for p in net.places]  # つながっていない所
    cut = sum(p.need for p in dark)
    if dark and cut >= missing - cut:
        return _cut_off(row, island, plants, dark)
    short = [net for net in nets if net.plants and net.short]
    # わけが target の発電所は、売れ行きに合わせて少なめに動いていて、次のターンは増やす
    idle = [f for net in short for f in net.plants if _lost(f) > 0 and _cause(f) != stops.TARGET]
    if idle:
        # 建ったばかりの発電所は次のターンに動き出すので、ほかに無いときだけ選ぶ
        ready = [f for f in idle if _cause(f) != stops.STARTING]
        return _idle(row, island, max(ready or idle, key=lambda f: (_lost(f), -f.id)))
    full = [net for net in short if all(_lost(f) <= 0 for f in net.plants)]
    if not full:
        return None
    spare = [net for net in nets if net.plants and not net.short and net.unsold > 0]
    if spare:
        return _split(row, island, spare, full)
    return _too_few(row, plants, missing - cut)


def reserve(row: m.Island, stats: dict[str, float]) -> todo.Alert | None:
    """発電所の燃料を、国の倉庫の備蓄を取り崩して賄っている国に、備蓄が尽きる前に出す注意
    （UI-139。持ち主にだけ出す）。stats は直近のターンの統計。備蓄がある間は市場に品不足が出ない
    ので、発電所の燃料が細った時の知らせ（UI-87）も商社の輸入も始まらず、尽きた後に電気が
    いっぺんに止まる。倉庫に残る量が取り崩しの 1 年分を切ったら、あと何か月分かと手を出す。"""
    drawn = _drawn(row, stats)
    if not drawn:
        return None
    defs, config = get_game().defs, get_game().config
    island = load_island(row)
    found: list[tuple[float, int, str, Facility]] = []
    for f in island.facilities:
        if not f.built or is_stopped(f) or is_seized(f) or fac.is_halted(f, row.world.turn):
            continue
        recipe = fac.recipe_of(defs, f)
        if recipe["outputs"].get(_power()):
            for good in sorted(drawn.keys() & recipe["inputs"].keys()):
                left = standing.spare(island, defs, config, good)[0]
                found.append((left / drawn[good], f.id, good, f))
    if not found or min(found)[0] >= TURNS_PER_YEAR:
        return None
    months, _, good, plant = min(found)
    name = defs.name("goods", good, display.defs_lang(defs))
    cause = gettext("発電所の{good}は、国の倉庫の備蓄を取り崩して足りています").format(good=name)
    if months >= 1:
        rest = gettext("備蓄はあと約 {months} か月分です").format(months=int(months))
    else:
        rest = gettext("備蓄はあと 1 か月分もありません")
    remedy = _supply(row, island, plant, good, sell=False)
    if remedy.page == "facilities":  # 輸入できないわけが、記録に無い
        action = gettext("「二国間契約の申し込み」で{good}を輸入できます").format(good=name)
        url = reverse("trade_contracts", args=[row.id]) + "#contracts"
        remedy = Remedy(action, "trade", url, gettext("契約のタブへ"))
    text = todo.with_hint(display.sentences([cause, rest]), remedy.action)
    return todo.Alert("fuel", text, remedy.url, remedy.link)


def _drawn(row: m.Island, stats: dict[str, float]) -> dict[str, int]:
    """直近のターンに島で渡った量の半分より多くを、国の倉庫の備蓄の取り崩しが支えた発電所の燃料と、
    その 1 か月の取り崩し（1000 分の 1 単位）。取り崩しは、倉庫から市場で売れた量と、国営の施設が
    倉庫から直に使った量の和から、倉庫が市場で買った量と、契約で毎月届く量を引いた物。"""
    kinds = get_game().defs.facilities.values()
    recipes = [r for kind in kinds for r in kind.get("recipes", {}).values()]
    fuels = {good for r in recipes if r["outputs"].get(_power()) for good in r["inputs"]}
    turn = reports.market_turn(row)
    records = MarketRecord.objects.filter(island=row, turn=turn, good__in=fuels)
    traded = {r.good: r for r in records}
    out = {}
    for good in fuels:
        sold = bought = volume = 0
        direct = to_milli(stats.get(f"warehouse.to_state.{good}", 0))
        if r := traded.get(good):
            volume = r.volume
            sold, bought = (
                (groups or {}).get(GROUP_WAREHOUSE, (0, 0))[1] for groups in (r.sellers, r.buyers)
            )
        if sold + direct > 0:
            falls = sold + direct - bought - _delivered(row, good)
            if 2 * falls > volume + direct:
                out[good] = falls
    return out


def _delivered(row: m.Island, good: str) -> int:
    """結んである契約で、財 good が毎月この国へ届く量（直近に届かなかった分を引く）。"""
    return sum(
        max(0, c["qty"] - (c.get("short") or 0))
        for c in trade.world_state(row.world)["contracts"]
        if c["buyer"] == row.id and c["good"] == good and contracts.running(c, row.world.turn + 1)
    )


def _power() -> str:
    return get_game().config.get("power.good")


def _cause(f: Facility) -> str:
    return stops.split(f.status)[0]


def _sales(f: Facility) -> tuple[int, int]:
    """発電所 f が前のターンに売りに出した量と、売れた量。"""
    offered, sold = ((f.economy.get("sales") or {}).get(_power()) or (0, 0))[:2]
    return offered, sold


def _full(f: Facility) -> int:
    """発電所 f が全力で出せる量（水力の、その月の水の分も生産性に入っている）。"""
    return fac.scale(fac.recipe_of(get_game().defs, f)["outputs"][_power()], fac.productivity_of(f))


def _lost(f: Facility) -> int:
    """全力の量のうち、売りに出せなかった量。料金が高くて 1 つも売れなかった発電所は、全部。"""
    return _full(f) - (0 if _cause(f) == stops.POWER_PRICE else _sales(f)[0])


def _nets(island: IslandState, turn: int) -> list[_Net]:
    """島の送電網（分け方は計算の側と同じ）。閉鎖の途中と、差し押さえで動いていない物は入れない。
    建ったばかりの施設は、前のターンに電気を使っていないので、要る量に数えない。"""
    defs, config = get_game().defs, get_game().config
    power, housing = _power(), fac.housing_kind(config)
    each = config.get("power.household_use") * nature.household_power(defs, island)
    grid_of = Production._grids(island, defs)
    nets: dict[int, _Net] = defaultdict(_Net)
    for f in island.facilities:
        grid = grid_of.get(fac.position(f)) if f.built and fac.located(f) else None
        if grid is None or is_stopped(f):
            continue
        need, recipe = 0, fac.recipe_of(defs, f)
        if f.kind == housing:
            need = to_milli(island.tile(f.x, f.y).population * each)
        elif recipe["outputs"].get(power):
            nets[grid].plants.append(f)
        elif not fac.is_halted(f, turn) and _cause(f) != stops.STARTING:
            target = f.economy.get("target", fac.FULL)
            need = fac.scale(recipe["inputs"].get(power, 0), target)
        if need > 0:
            nets[grid].places.append(_Place(need, *fac.position(f), f.kind == housing))
    return [nets[grid] for grid in sorted(nets)]


def _on_fiscal(row: m.Island, action: str) -> Remedy:
    """「予算の変更」を出す所（命令のページには、命令を足す欄が無い。UI-74）。"""
    url = reverse("island_fiscal", args=[row.id])
    return Remedy(action, "fiscal", url, gettext("財政の画面へ"))


def _on_map(row: m.Island, action: str) -> Remedy:
    """「施設の建設」「インフラの工事」を出す所（地図のマスの窓）。"""
    url = reverse("island", args=[row.id]) + "#island-map"
    return Remedy(action, "map", url, gettext("地図へ"))


def _on_page(row: m.Island, f: Facility, action: str = "") -> Remedy:
    """手 action（空なら、施設の状態に合わせた今までの手 display.status_hint）と施設のページ。"""
    action = (
        action
        or display.status_hint(f)
        or gettext("施設のページで、働き手・技術者・設備を確かめます")
    )
    url = reverse("facility_page", args=[row.id, f.id])
    return Remedy(action, "facilities", url, gettext("施設のページへ"))


def _no_plant(row: m.Island, island: IslandState) -> Why:
    """表の A1・A2: 動かせる発電所が無い。"""
    defs, config = get_game().defs, get_game().config
    sites = [
        f
        for f in island.facilities
        if not f.built and fac.recipe_of(defs, f)["outputs"].get(_power())
    ]
    if sites:
        f = max(sites, key=lambda f: (f.progress / max(1, fac.total_progress(defs, f)), -f.id))
        text = gettext("発電所はまだ工事中です（{name}: {status}）").format(
            name=facility_name(defs, config, island, f), status=display.status_text(f)
        )
        return Why("A1", text, _on_page(row, f))
    action = gettext(
        "「施設の建設」で発電所を建て、「インフラの工事」の送電線で町と施設につなぎます"
    )
    return Why("A2", gettext("動かせる発電所がありません"), _on_map(row, action))


def _by_land(island: IslandState, plants: list[Facility], x: int, y: int) -> bool:
    """発電所 plants のどれかから (x, y) へ、陸だけを通って行けるか。送電線は海のマスに引けない。"""
    defs = get_game().defs
    starts = [(f.x, f.y) for f in plants]
    way = shortest_path(
        island, starts, (x, y), lambda p: fac.is_land(defs, island.tile(*p).terrain)
    )
    return way is not None


def _cut_off(row: m.Island, island: IslandState, plants: list[Facility], dark: list[_Place]) -> Why:
    """表の B: 足りない分の半分より多くが、発電所のある送電網につながっていない所の分。"""
    towns = sum(p.town for p in dark)
    others = len(dark) - towns
    if towns and others:
        text = gettext(
            "{towns} か所の町と {others} か所の施設が、発電所のある送電網につながっていません"
        )
    elif towns:
        text = gettext("{towns} か所の町が、発電所のある送電網につながっていません")
    else:
        text = gettext("{others} か所の施設が、発電所のある送電網につながっていません")
    worst = max(dark, key=lambda p: (p.need, -p.y, -p.x))
    if _by_land(island, plants, worst.x, worst.y):
        action = gettext("「インフラの工事」の送電線でつなぎます（要る電気の一番多いマス {x},{y}）")
    else:
        action = gettext(
            "海を挟んで送電線が届かないので、「施設の建設」で {x},{y} のある陸地に発電所を建てます"
        )
    action = action.format(x=worst.x, y=worst.y)
    return Why("B", text.format(towns=towns, others=others), _on_map(row, action))


def _split(row: m.Island, island: IslandState, spare: list[_Net], full: list[_Net]) -> Why:
    """表の B2: 電気の余っている送電網 spare と、足りない送電網 full が別。"""
    lacking = [f for net in full for f in net.plants]
    linked = [net for net in spare if _by_land(island, lacking, net.plants[0].x, net.plants[0].y)]
    if linked:
        net = max(linked, key=lambda net: net.unsold)
        f = max(net.plants, key=lambda f: (_sales(f)[0] - _sales(f)[1], -f.id))
        action = gettext(
            "「インフラの工事」の送電線で 2 つをつなぎます（余っている送電網の発電所 {x},{y}）"
        )
    else:
        f = min(lacking, key=lambda f: f.id)
        action = gettext(
            "海を挟んで送電線が届かないので、「施設の建設」で {x},{y} のある陸地に発電所を足します"
        )
    text = gettext("電気の余っている送電網と、足りない送電網が分かれています")
    return Why("B2", text, _on_map(row, action.format(x=f.x, y=f.y)))


def _too_few(row: m.Island, plants: list[Facility], missing: float) -> Why:
    """表の D: 発電所はどれも全力で、まだ足りない。いくつ要るかは、水力でない一番多い種類で数える
    （水力は、出せる量が川の水で変わる）。"""
    defs = get_game().defs
    action = gettext("「施設の建設」で発電所を増やします")
    kinds = Counter(
        (f.kind, f.recipe) for f in plants if nature.water_spec(fac.recipe_of(defs, f)) is None
    )
    if kinds:
        kind, recipe = min(kinds, key=lambda k: (-kinds[k], k))
        one = defs.facilities[kind]["recipes"][recipe]["outputs"][_power()]
        note = gettext("今の不足は、{name} あと {count} つ分").format(
            name=display.kind_label(defs, kind, recipe), count=max(1, math.ceil(missing / one))
        )
        action = display.with_note(action, note)
    text = gettext("発電所はどれも目いっぱい動いていますが、要る量に足りません")
    return Why("D", text, _on_map(row, action))


def _idle(row: m.Island, island: IslandState, f: Facility) -> Why:
    """表の C: 足りない送電網で、売りに出せなかった量の一番多い発電所 f。"""
    where = {
        "name": facility_name(get_game().defs, get_game().config, island, f),
        "x": f.x,
        "y": f.y,
    }
    if _cause(f) == stops.STARTING:
        text = gettext("{name}（{x},{y}）は、まだ動き出していません").format(**where)
    else:
        percent = 100 * (_full(f) - _lost(f)) // _full(f)
        text = gettext("{name}（{x},{y}）は、全力の {percent}% しか電気を出していません").format(
            percent=percent, **where
        )
        # 料金が上がって少し売れ残ると、計算の側でわけが消える。推し量らずに、かっこを省く
        if f.status:
            text = display.with_note(text, display.status_text(f))
    return Why("C", text, _remedy(row, island, f))


def _remedy(row: m.Island, island: IslandState, f: Facility) -> Remedy:
    """C の手。燃料と設備の傷みのほかは、施設の状態に合わせた今までの手。"""
    cause, good = stops.split(f.status)
    if cause == stops.INPUT:
        return _refuel(row, island, f, good)
    if cause == stops.EQUIPMENT:
        return _repair(row, island, f)
    return _on_page(row, f)


def _refuel(row: m.Island, island: IslandState, f: Facility, good: str) -> Remedy:
    """燃料 good の切れた発電所の手。市場は生産の後に開くので、もう届いていることがある。"""
    why = f.economy.get("short", {}).get(good)  # 止まった後の市場でも買えなかったわけ
    # わけが残っていても、売り手の言い値で買い足せた分（FM-103）で足りていれば、届いている
    ready, _ = fac.input_ratio(get_game().defs, f, _power())
    if ready >= f.economy.get("target", fac.FULL) or (not why and stock.total(f.stock, good) > 0):
        return _on_page(row, f, _arrived())
    if _lacking(row, [good]):
        return _supply(row, island, f, good)
    # 市場では足りていて、割高かお金が足りずに買えなかった。国の倉庫から売り出しても届かない。
    # わけの記録が無ければ推し量らず、施設のページで確かめてもらう（輸入は勧めない）
    hint = display.STATUS_HINTS.get(SHORT_HINTS.get(why, ""), "")
    return _on_page(row, f, hint or gettext("施設のページで、燃料の在庫と仕入れを確かめます"))


def _repair(row: m.Island, island: IslandState, f: Facility) -> Remedy:
    """設備の傷んだ発電所の手。国営は公共事業費で直し、国の倉庫の資材を先に使う。"""
    if _mended(f):
        return _on_page(row, f, _arrived())
    if is_seized(f):  # 管財人のもとの施設は、設備を直さない（FM-59）
        action = gettext(
            "差し押さえ中の発電所の設備は、買い手が付くまで直りません。"
            "急ぐときは「施設の建設」で発電所を増やします"
        )
        return _on_map(row, action)
    state = f.owner == OWNER_STATE
    good = _scarcest(row, f)
    if good:
        return _supply(row, island, f, good, sell=not state)
    if state:
        action = gettext(
            "「予算の変更」で公共事業費を増やします"
            "（国営の設備は公共事業費で直し、国の倉庫の資材を先に使います）"
        )
        return _on_fiscal(row, action)
    # 生産補助で増えるのは直すお金だけで、直す採算の比べ（Market._repairs）には入らない
    action = gettext(
        "民営の設備は、採算が合ってお金もある時に、持ち主が直します。お金の側は「補助金の変更」の"
        "生産補助、採算の側は電力の「値段の上限（公共料金など）の変更」で助けられます"
    )
    return _on_page(row, f, action)


def _mended(f: Facility) -> bool:
    """設備が、操業目標まで動けるだけ直っているか。設備は市場の後の決算でまた 1 か月分傷むので、
    市場で満額直した月にも残りは目標を少し下回る。その分（と端数）は足りているとみる。"""
    defs, config = get_game().defs, get_game().config
    goal = f.economy.get("target", fac.FULL)
    whole, held = equipment.kit_of(defs, f), equipment.holdings(defs, f)
    return all(
        fac.ratio(left, whole[good])
        + math.ceil(fac.FULL * equipment.wear_rate(config, good) / TURNS_PER_YEAR)
        + 1
        >= goal
        for good, left in held.items()
    )


def _arrived() -> str:
    """人手やほかのわけも重なっている月があるので、全力に戻るとは言わない。"""
    return gettext("足りなかった分は届いているので、この理由の止まりは次の更新で解けます")


def _supply(
    row: m.Island, island: IslandState, f: Facility, good: str, sell: bool = True
) -> Remedy:
    """市場で足りない財 good を手に入れる手: 国の倉庫の余り（sell）・貿易圏・商社のわけの順。"""
    defs, config = get_game().defs, get_game().config
    name = defs.name("goods", good, display.defs_lang(defs))
    left = display.amount(standing.spare(island, defs, config, good)[0], good)
    if left > 0 and sell:
        action = gettext(
            "国の倉庫に{good}が {quantity} {unit}あります。"
            "「国の倉庫のこのターンの売り買い」で売り出せます"
        ).format(
            good=name,
            quantity=display.quantity_text(left),
            unit=defs.unit_name(good, display.defs_lang(defs)),
        )
        url = reverse("market_good", args=[row.id, good])
        return Remedy(action, "market", url, gettext("品目のページへ"))
    blocs = trade.bloc_advice(row)
    if blocs.outside and blocs.count:
        action = gettext(
            "どの貿易圏にも入っていないので、市場では輸入できません。貿易圏に入るか、"
            "「二国間契約の申し込み」で{good}を輸入します"
        ).format(good=name)
        url = reverse("trade_blocs", args=[row.id]) + "#other-blocs"
        return Remedy(action, "trade", url, gettext("貿易圏のタブへ"))
    if blocs.outside:  # 世界にまだ貿易圏が無い（UI-135 と同じ文と行き先）
        action = gettext(
            "どの貿易圏にも入っていないので、足りない{goods}の輸入は二国間の契約だけです"
        ).format(goods=name)
        url = reverse("trade_contracts", args=[row.id]) + "#contracts"
        return Remedy(action, "trade", url, gettext("契約のタブへ"))
    reason = trade.import_reason(island, good)
    if reason:
        action = display.with_note(gettext("{good}の輸入が足りません").format(good=name), reason)
        url = reverse("island_trade", args=[row.id])
        return Remedy(action, "trade", url, gettext("貿易の画面へ"))
    return _on_page(row, f)


def _scarcest(row: m.Island, f: Facility) -> str:
    """施設 f の設備のうち、稼働の上限を決めている資材（新品に対する残りの割合が一番低い物。同じなら
    どれも）で、市場でも売りの足りない物。なければ空。ほかの資材の品不足は、今の上限のわけではない。"""
    defs = get_game().defs
    whole, held = equipment.kit_of(defs, f), equipment.holdings(defs, f)
    left = {g: fac.ratio(held.get(g, 0), whole[g]) for g in equipment.shortfall(defs, f)}
    low = min(left.values(), default=0)
    return min(_lacking(row, [g for g in left if left[g] == low]), default="")


def _lacking(row: m.Island, goods) -> set[str]:
    """財 goods のうち、直近のターンの島の市場で、売りに出た量が買いたい量に足りなかった物。"""
    records = MarketRecord.objects.filter(
        island=row, turn=reports.market_turn(row), good__in=list(goods)
    )
    return {r.good for r in records if display.lacking(r) > 0}
