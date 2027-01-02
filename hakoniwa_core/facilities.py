"""施設についての共通の計算（定義の引き方・置ける場所・人手や資材の割合）。

段や命令はここを通して施設の定義を読みます。割合はすべて 1000 分の 1 の整数（1000 が 100%）です。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from hakoniwa_core import nature, stock, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.geo import distance, neighbors4, within
from hakoniwa_core.state import (
    OWNER_STATE,
    ZONE_COMMERCIAL,
    ZONE_NONE,
    ZONE_OFFICE,
    Facility,
    IslandState,
    Tile,
)

FULL = 1000  # 割合の 100%
ENGINEER = "engineer"  # 技術者（島全体の人数として持つ働き手。フェーズ2-3）
STATUS_STARTING = stops.STARTING  # 工事が済んで、まだ動いたことがない（施設の status。表は stops）
# 作り方の変更（フェーズ3-2）。命令と民営の見直しで ext["recipe_next"] に置き、次の市場の段で
# 替える（新しい原料はその市場で買う）。替えた次のターン（ext["recipe_changed"]）は稼働率が半分
RECIPE_NEXT = "recipe_next"
RECIPE_CHANGED = "recipe_changed"
# 畑の作付け（回3。Codex E17）: 育つ期間（作り方の grow_turns）のある作り方は、畑を作り方ごとの割合
# で持つ（economy["fields"] {作り方: 1000 分の 1}）。作物を替えると、1ターンに今の作物の収穫の分
# （1000 ÷ 育つ期間）ずつ新しい作物を蒔き、蒔いた畑は育つ期間のあいだ何も出さない
# （economy["sown"] [[作り方, 割合, 収穫の始まるターン]]）。同じ作物（肥料の有無）はすぐ替わる
FIELDS = "fields"
SOWN = "sown"
CROP_READY = "crop_ready"  # 畑をみな新しい作物にし終えたターン（ext。民営の見直しが売れ行きを待つ）
FINISHED = "finished"  # 工事が終わったターン（ext。回6）
# 建て増し（段6 A3）: 施設の規模（ext。書いていなければ 1）。規模 n の施設は、働き手・原料・産出・
# 設備・汚染が規模 1 の n 倍。建て増しの工事は、町の中の店と同じくマスを持たない負の位置に置き、
# 働く場所（SITE）と建て増す施設の番号（EXPANDS）を ext に持つ。済むと建て増す施設に合わせる
SIZE = "size"
EXPANDS = "expands"
# 小さく建てた施設（FM-85。W-288）: ext の PART は、全力の 1 つ分に対する大きさ（1000 分の 1。書いて
# いなければ 1000）。働き手・原料・産出・資材・人手・設備・汚染が全力の PART / 1000 倍（規模 n なら
# さらに n 倍。units）。建て増しの工事に付けると、済んだとき建て増す施設の PART にその分を足す
PART = "part"
# 小さく建てた施設の建て増しの工事（FM-85）: ext の PART_FROM は、建て増す前の施設の大きさ（1000
# 分の 1）。工事の資材は、建て増した後と前の新品の設備の差（part_amounts。済んだとき設備に足す量と
# 同じ）
PART_FROM = "part_from"
CRANE = "crane"  # 港の荷役のクレーン（工事の札にも、入った港にも付く。W-310）
# 農場の段階（W-190。FM-50・FM-51）: ext の GRADE は段階（書いていなければ 0 = 手作業）。段階を
# 上げる工事は建て増しと同じくマスを取らない工事で、上げる先の段階（GRADE_TO）を ext に持つ。
# 機械の設備の割合（MACHINES。economy。1000 分の 1）が下がった分だけ、その割合の畑が手作業で動く
GRADE = "grade"
GRADE_TO = "grade_to"
# 段階の作り方で新しく建てる農場の工事（W-257）: ext に建つ段階を持ち、その段階までの工事の資材も
# 使う。直しの前から工事中だった農場（移行で段階だけそろえた）は持たず、手作業の資材で建つ
GRADE_BUILD = "grade_build"
SITE_WORK = "site_work"  # ext: 空き地に建てる民営の工場の造成 {labor, materials}（FM-61）
# ext: 民営の工場の引き込みの送電線 {tiles, labor, materials}（FM-84。完成のときに tiles へ
# 送電網を引く）
HOOKUP = "hookup"
# ext: 工事の資材のうち、建てる施設の作り方が産む物を、工事の人手でその場で作る分（W-289。森の
# 伐採場が切った木で小屋を建てる）
# {"materials": {財: 量（1000 分の 1）}, "labor": 1 ターンに足す人手}
OWN_MATERIALS = "own_materials"
MACHINES = "machines"
MACHINES_BY_USE = "machines_by_use"  # ext: 機械を使う分だけそろえる段階工事が済んだ施設（FM-104）
FUEL = "fuel"  # 機械化した畑が毎ターン使う燃料の財
FUEL_SHARE = (
    "fuel_share"  # economy: 機械の畑のうち、燃料が手元にある割合（1000 分の 1。なければ全部）
)
FERTILIZER = "chemicals"  # 肥料ありの畑が使う財
# economy: 肥料ありの畑のうち、肥料が手元にある割合（1000 分の 1。なければ全部。FM-53）
FERTILIZER_SHARE = "fertilizer_share"
# 原料に混ぜられる物（定義の charge。製鉄所の鉄くず。FM-88）: economy の CHARGE_SHARE は、上限まで
# 混ぜるのに要る量のうち、手元にある割合（1000 分の 1。なければ 0）。CHARGE_ORDER は、次の市場で
# 買う印（1。なければ買わない）
CHARGE_SHARE = "charge_share"
CHARGE_ORDER = "charge_order"
# 電子機器を使う作り方の施設が、直近のターンに手元の電子機器で動けた割合（economy。1000 分の 1 の
# 並び。動くつもりの分に足りたターンは 1000。ただし前のターンが電子機器待ちなら、動けた割合の
# まま。MI-72）。元の作り方へ戻すとき（modules/production の _fall_back）と、民営の作り方の見直し
# （modules/firms の _recipe_profits）が読む
ELECTRONICS_SEEN = "electronics_seen"
# 国の休止（FM-102）: ext の PAUSED は、国が命令で休止にした国営の施設の印
# {"turn": 休止にしたターン, "crew": 残す見回りの人の、定員に対する割合（1000 分の 1）}
PAUSED = "paused"


def ratio(have: int, need: int) -> int:
    """have / need を 1000 分の 1 で（上限 1000）。need が 0 なら 1000。"""
    if need <= 0:
        return FULL
    return min(FULL, have * FULL // need)


def scale(amount: int, rate: int) -> int:
    """amount の rate / 1000（切り捨て）。"""
    return amount * rate // FULL


def productivity_of(f: Facility) -> int:
    """施設の生産性（1000 分の 1）。決め方は economy/productivity.py。"""
    return f.economy.get("productivity", FULL)


def size_of(f: Facility) -> int:
    """施設の規模（建て増した数 + 1）。"""
    return int(f.ext.get(SIZE, 1))


def part_of(f: Facility) -> int:
    """小さく建てた施設の大きさ（全力の 1 つ分に対する 1000 分の 1。FM-85）。ふつうは 1000。"""
    return int(f.ext.get(PART, FULL))


def percent(milli: int) -> int | float:
    """全力の 1 つ分に対する 1000 分の 1 の大きさ milli を、画面とログに見せる % に（12.5・25 など。
    整数なら小数を付けない）。"""
    share = round(milli * 100 / FULL, 1)
    return int(share) if share == int(share) else share


def units(f: Facility) -> int | float:
    """施設の大きさ（全力の 1 つ分を 1 とした数）: 規模。小さく建てた施設（FM-85）は規模 × PART /
    1000（小数）。"""
    part = f.ext.get(PART)
    if part is None:
        return size_of(f)
    return size_of(f) * int(part) / FULL


def scaled(f: Facility, amount: Any) -> Any:
    """規模 1・全力の 1 つ分の量 amount を、施設 f の大きさの分に（units 倍）。ふつうの施設は
    amount × 規模（前と同じ計算）。小さく建てた施設（FM-85）は、整数なら切り上げ（人数・人手・
    賃金を足りない側に丸めない）。"""
    part = f.ext.get(PART)
    if part is None:
        return amount * size_of(f)
    if isinstance(amount, int):
        return -(-amount * size_of(f) * int(part) // FULL)
    return amount * size_of(f) * int(part) / FULL


def by_part(amount: Any, part: int) -> Any:
    """全力の 1 つ分の量 amount の part / 1000（FM-85。整数は切り上げ）。1000 なら amount。"""
    if part == FULL:
        return amount
    if isinstance(amount, int):
        return -(-amount * part // FULL)
    return amount * part / FULL


def part_amounts(amounts: Mapping[str, Any], part: int) -> dict[str, int]:
    """全力の 1 つ分の資材・設備の量 amounts の、大きさ part（1000 分の 1）の分（FM-85。丸める）。
    小さく建てた施設の新品の設備（equipment.kit_of）と、その工事・建て増しの工事の資材で同じ丸めを
    使う（建て増しの資材と設備に足す量を、建て増した後と前のこの値の差にそろえる）。"""
    return {g: round(q * (part / FULL)) for g, q in amounts.items()}


# 1 マスに入る規模の上限の既定（facilities.yaml の max_size を書いていない施設）。15km 四方ほどの
# マス（国の大きさ 20 倍）に大きな工場が 10 ほど並ぶ見立ての仮の値で、現実の数から出していない。
# 測りで土地が足りるかを見て直す
DEFAULT_MAX_SIZE = 10


def max_size(defs: Defs, kind: str) -> int:
    """1 マスに入る規模の上限。マスを持たない施設・町・記念碑は建て増さない（1）。"""
    fdef = defs.facilities[kind]
    if fdef.get("tileless") or fdef.get("buildable") is False or fdef.get("monument"):
        return 1
    # 数の決まった施設（鉱山・核施設）は建て増さない。港は数も建て増しも決まりがある（W-310）
    if fdef.get("max_per_island") and not fdef.get("expandable"):
        return 1
    return int(fdef.get("max_size", DEFAULT_MAX_SIZE))


def size_limit(defs: Defs, f: Facility) -> int:
    """命令で建て増せる、施設 f の規模の上限。国営の商社は、定義の max_size（1）でなく、民営の商社が
    育つ大きさ（trade.trader_max_size）まで（FX-137。切り替え trade.plan_trader_expand が入のとき、
    定義の読み込みが state_max_size を書く）。"""
    own = defs.facilities[f.kind].get("state_max_size") if f.owner == OWNER_STATE else None
    return int(own or max_size(defs, f.kind))


def expansion_factor(defs: Defs, kind: str, size: int) -> float:
    """規模 size（工事中の建て増しも数える）の施設をもう 1 つ建て増すときの、資材と人手の倍率。"""
    factors = defs.facilities[kind].get("expansion_factors")
    if not factors:
        return 1
    return factors[min(size - 1, len(factors) - 1)]


def pending_expansions(island: IslandState, target: Facility) -> int:
    """施設 target を建て増している工事の数（クレーンの工事は規模を上げないので数えない）。"""
    return sum(
        1 for f in island.facilities if f.ext.get(EXPANDS) == target.id and not f.ext.get(CRANE)
    )


def crane_problem(
    defs: Defs, island: IslandState, x: int, y: int
) -> tuple[str, dict[str, Any]] | None:
    """(x, y) の港に荷役のクレーンを入れる工事を始められないときは (理由, 引数)。"""
    target = island.facility_at(x, y)
    if target is None or "crane" not in defs.facilities[target.kind]:
        return ("reason_crane_no_port", {})
    if not target.built or target.ext.get("repair"):
        return ("reason_expand_unbuilt", {"facility": target.kind})
    if target.owner != OWNER_STATE:
        return ("reason_private_expand", {"facility": target.kind})
    pending = any(f.ext.get(EXPANDS) == target.id and f.ext.get(CRANE) for f in island.facilities)
    if target.ext.get(CRANE) or pending:
        return ("reason_crane_done", {"facility": target.kind})
    return None


def grade_of(f: Facility) -> int:
    """農場の段階（0 手作業・1 機械化・2 近代化）。段階のない施設は 0。"""
    return int(f.ext.get(GRADE, 0))


def grade_steps(defs: Defs, kind: str) -> tuple[Mapping[str, Any], ...]:
    """施設の段階を上げる工事（段階 1 から順に。facilities.yaml の grades）。段階のない施設は空。"""
    return defs.facilities[kind].get("grade_steps", ())


def grade_name(defs: Defs, kind: str, grade: int) -> str:
    """段階の表示名の文面の名前（grade_manual・grade_mechanized・grade_modern）。"""
    return f"grade_{grade_steps(defs, kind)[grade - 1]['name']}" if grade else "grade_manual"


def grade_by_use(config: GameConfig) -> bool:
    """売れ行きで段階工事を決め（FM-99）、機械を使う分だけそろえるか（FM-104）。"""
    return config.get("firms.grade_expected_sales") and config.get("firms.grade_by_use")


def machine_ratio(f: Facility) -> int:
    """機械の設備の割合（1000 分の 1。economy/equipment.py）。機械のない段階は 100%。"""
    return f.economy.get(MACHINES, FULL)


def grade_kit(defs: Defs, f: Facility) -> dict[str, int]:
    """農場が今の段階までの工事で足した設備の資材（機械か、用水路の建材）。"""
    out: dict[str, int] = {}
    for step in grade_steps(defs, f.kind)[: grade_of(f)]:
        for good, qty in step["materials"].items():
            out[good] = out.get(good, 0) + qty
    return out


def machine_goods(defs: Defs, f: Facility) -> set[str]:
    """設備の資材のうち、機械として別に傷みを見る資材（傷むと畑が手作業に戻る。FM-51）。"""
    return {
        good
        for step in grade_steps(defs, f.kind)[: grade_of(f)]
        if step["machines"]
        for good in step["materials"]
    }


def build_grade(defs: Defs, kind: str, recipe: str | None) -> int:
    """作り方 recipe で新しく建てる農場の段階（W-257）。段階の作り方（機械化・近代化）を選んで建てる
    農場は、初めからその段階で建つ。段階のない施設と手作業の作り方は 0。"""
    if not recipe or not grade_steps(defs, kind):
        return 0
    return int(defs.facilities[kind]["recipes"].get(recipe, {}).get("grade", 0))


def build_spec(defs: Defs, kind: str, recipe: str | None) -> tuple[int, dict[str, int]]:
    """作り方 recipe で新しく建てるときの工期（ターン）と資材（1000 分の 1）。段階の作り方の農場は、
    手作業の農場の工事に、その段階までの工事の工期と資材（機械・用水路の建材）を足す（W-257。
    手作業で建ててから段階を上げるのと同じだけかかる。機械を払わずに機械化の作り方で動かさない）。"""
    construction = defs.facilities[kind]["construction"]
    turns = int(construction["turns"])
    materials = dict(construction.get("materials", {}))
    for step in grade_steps(defs, kind)[: build_grade(defs, kind, recipe)]:
        turns += int(step["turns"])
        for good, qty in step["materials"].items():
            materials[good] = materials.get(good, 0) + qty
    return turns, materials


def regrade(defs: Defs, kind: str, recipe: str, grade: int) -> str:
    """作り方 recipe を、段階 grade の同じ作物の作り方にした名前。同じ元の作り方（base）があれば
    それを、なければ同じ作物の作り方を選ぶ（近代化は肥料のある作り方だけ）。"""
    recipes = defs.facilities[kind]["recipes"]
    now = recipes[recipe]
    if now.get("grade", 0) == grade:
        return recipe
    crop = tuple(sorted(now["outputs"]))
    same = [
        name
        for name, r in sorted(recipes.items())
        if r.get("grade", 0) == grade and tuple(sorted(r["outputs"])) == crop
    ]
    for name in same:
        if recipes[name]["base"] == now["base"]:
            return name
    return same[0] if same else recipe


def grade_problem(
    defs: Defs, island: IslandState, target: Facility, private: bool = False
) -> tuple[str, dict[str, Any]] | None:
    """農場 target の段階を上げる工事を始められないときは (理由, 引数)。命令は国営だけ。民営の農場は
    自分の採算で上げる（private が真のとき）。"""
    kind = target.kind
    if not target.built or target.ext.get("repair"):
        return ("reason_expand_unbuilt", {"facility": kind})
    if target.owner != OWNER_STATE and not private:
        return ("reason_private_expand", {"facility": kind})
    if grade_of(target) >= len(grade_steps(defs, kind)):
        return ("reason_grade_top", {"facility": kind})
    if pending_expansions(island, target):
        return ("reason_grade_pending", {"facility": kind})
    return None


def expansion_target(island: IslandState, kind: str, x: int, y: int) -> Facility | None:
    """(x, y) に同じ施設 kind が建っていれば、その施設（建て増す相手）。"""
    f = island.facility_at(x, y)
    return f if f is not None and f.kind == kind else None


def expansion_problem(
    defs: Defs, island: IslandState, target: Facility
) -> tuple[str, dict[str, Any]] | None:
    """施設 target を建て増せないときは (理由, 引数)。"""
    kind = target.kind
    if PART in target.ext:
        # 小さく建てた施設（FM-85）は、売れ行きを見て足りない分だけ大きくなる（民営の建て増し）。
        # 国有化した後も、命令の建て増し（全力の 1 つ分ずつ）と段階の工事はしない
        return ("reason_small_expand", {"facility": kind})
    if grade_steps(defs, kind):  # 農場は規模でなく段階を上げる（W-190。FM-50）
        return grade_problem(defs, island, target)
    limit = size_limit(defs, target)
    if limit <= 1:
        return ("reason_cannot_expand", {"facility": kind})
    if target.owner != OWNER_STATE:
        # 確かめた後に民営が同じマスで先に着工した時も、ここで断る。「工事が済んでから建て増せ
        # ます」では、国が新しく建てようとしたのに建て増しを頼んだように読めた（2026-12-06
        # ChatGPT の試し遊び No.13）
        if not target.built:
            return (
                "reason_private_site_taken",
                {"facility": kind, "x": target.x, "y": target.y},
            )
        return ("reason_private_expand", {"facility": kind})
    if not target.built or target.ext.get("repair"):
        return ("reason_expand_unbuilt", {"facility": kind})
    if size_of(target) + pending_expansions(island, target) >= limit:
        return ("reason_expand_full", {"facility": kind, "max": limit})
    return None


def expansion_of(f: Facility) -> int | None:
    """建て増しの工事なら、建て増す施設の番号。"""
    found = f.ext.get(EXPANDS)
    return int(found) if found is not None else None


def outputs_of(defs: Defs, f: Facility) -> dict[str, int]:
    """全力で動いたときの1ターンの産出（作り方の産出 × 生産性）。"""
    p = productivity_of(f)
    return {g: q * p // FULL for g, q in recipe_of(defs, f)["outputs"].items()}


def facility_def(defs: Defs, f: Facility) -> Mapping[str, Any]:
    return defs.facilities[f.kind]


def recipe_of(defs: Defs, f: Facility, fuelled: bool = True) -> Mapping[str, Any]:
    """施設の今の作り方。畑を作り替えている途中の施設（economy["fields"]）は、収穫している畑の
    作り方を割合で混ぜた作り方（蒔いて育っている畑は何も出さず、何も使わない）。

    機械化した農場は、機械の残っている割合 × 燃料の手元の割合（FUEL_SHARE）の畑が機械で動き、残りは
    手作業で動く（FM-51）。燃料の手元の割合は、残っている機械の畑の分に対する割合なので、掛け合わせる
    （W-456）。肥料ありの畑は、肥料の手元の割合（FERTILIZER_SHARE）だけ肥料ありで、残りは肥料なしの
    作り方で動く（FM-53）。fuelled=False は燃料と肥料の手元を見ない作り方で、燃料と肥料を買う量を
    決めるのに使う（手元が足りないからと買う量を減らすと、いつまでも手作業のままになる）。

    原料に混ぜられる物（製鉄所の鉄くず。FM-88）は、手元にある割合（CHARGE_SHARE）だけ混ぜた作り方に
    なる。fuelled=False では、混ぜる物だけ、上限まで混ぜる量にする（ほかの原料は今混ぜている割合の
    まま。今は混ぜていないのに、買う見込みだけで鉄鉱石を先に減らさないように）。"""
    fields = f.economy.get(FIELDS)
    share = machine_ratio(f) if GRADE in f.ext else FULL
    if share < FULL and MACHINES_BY_USE in f.ext:
        # 動かす分から先に機械で動かす。目標 0 でも機械がなければ手作業のまま。
        share = ratio(share, max(1, f.economy.get("target", FULL)))
    if fuelled and GRADE in f.ext:
        share = scale(share, f.economy.get(FUEL_SHARE, FULL))
    fertilized = f.economy.get(FERTILIZER_SHARE, FULL) if fuelled else FULL
    if fields is None and share >= FULL and fertilized >= FULL:
        recipe = defs.facilities[f.kind]["recipes"][f.recipe]
    else:
        table = {f.recipe: FULL} if fields is None else dict(fields)
        if share < FULL:
            table = _worn(defs, f.kind, table, share)
        if fertilized < FULL:
            table = _unfertilized(defs, f.kind, table, fertilized)
        recipe = _blend(defs, f.kind, f.recipe, tuple(sorted(table.items())))
    mixed = f.economy.get(CHARGE_SHARE, 0)
    order = mixed if fuelled or CHARGE_ORDER not in f.economy else FULL
    if order:
        recipe = _charged(defs, f.kind, recipe, mixed, order)
    size = size_of(f)
    part = f.ext.get(PART)
    if part is not None:  # 小さく建てた施設（FM-85）: 全力の 規模 × PART / 1000 倍
        return parted(recipe, size * int(part))
    return recipe if size == 1 else _sized(recipe, size)


_CHARGED: dict[tuple[int, int, int], tuple[Mapping[str, Any], Mapping[str, Any]]] = {}


def charge_of(defs: Defs, kind: str) -> Mapping[str, Any] | None:
    """施設 kind の原料に混ぜられる物（定義の charge。製鉄所の鉄くず。FM-88）。なければ None。"""
    return defs.facilities[kind].get("charge")


def is_charge(defs: Defs, kind: str, good: str) -> bool:
    """good が施設 kind の原料に混ぜられる物か。"""
    charge = charge_of(defs, kind)
    return charge is not None and charge["good"] == good


def _charged(
    defs: Defs, kind: str, recipe: Mapping[str, Any], mixed: int, order: int
) -> Mapping[str, Any]:
    """混ぜる物を上限の mixed / 1000 まで混ぜた作り方: 産出は変えず、混ぜる物から作る分だけ
    replaces の原料と人手を減らす。混ぜる物の量だけは order / 1000 の分にする（買う量を決める
    とき）。"""
    charge = charge_of(defs, kind)
    if charge is None:
        return recipe
    key = (id(recipe), mixed, order)
    found = _CHARGED.get(key)
    if found is not None and found[0] is recipe:
        return found[1]
    if len(_CHARGED) > 4096:
        _CHARGED.clear()
    share = charge["share"]
    inputs = {
        g: q - q * share * mixed // FULL**2 if g in charge["replaces"] else q
        for g, q in recipe["inputs"].items()
    }
    made = sum(recipe["outputs"].values())
    inputs[charge["good"]] = -(-made * share * order * charge["per"] // FULL**3)
    saved = share * mixed / FULL**2 * (1 - charge["labor"])
    charged = MappingProxyType(
        {
            **recipe,
            "inputs": MappingProxyType(dict(sorted(inputs.items()))),
            # 混ぜる物は、手元になくても動く消耗品（FM-67）と同じに扱う
            "optional_inputs": [*recipe.get("optional_inputs", ()), charge["good"]],
            "labor": recipe.get("labor", 1.0) * (1 - saved),
        }
    )
    _CHARGED[key] = (recipe, charged)
    return charged


def with_charge(f: Facility, mixed: int) -> Facility:
    """混ぜる物が上限の mixed / 1000 まで手元にあるとみた写し（0 なら混ぜない）。混ぜる物に払える
    値段の見込みに使う（prices.charge_limit）。"""
    economy = {k: v for k, v in f.economy.items() if k not in (CHARGE_SHARE, CHARGE_ORDER)}
    if mixed:
        economy[CHARGE_SHARE] = mixed
    return replace(f, economy=economy)


def unmixed(defs: Defs, f: Facility) -> Facility:
    """混ぜる物を混ぜないとみた施設（混ぜる物のない施設はそのまま）。原料の足りなさを、混ぜる物を
    当てにせずに見るとき（標準の計画の作る量と使う量、作り方の見直し）に使う。"""
    return with_charge(f, 0) if charge_of(defs, f.kind) else f


def refresh_charge(defs: Defs, f: Facility, order: bool) -> None:
    """原料に混ぜられる物（製鉄所の鉄くず。FM-88）を、このターンにどれだけ混ぜるかを決める（雇用の
    段の初め。前のターンの市場で買った分）。手元の量が、今の操業目標で上限まで混ぜる量に届かない
    分は、ふだんの原料で作る（混ぜる物が足りなくても止まらない。燃料 FM-51・肥料 FM-53 と同じ形）。
    order が真なら、次の市場で上限まで混ぜる量を買う（recycling.obtainable）。"""
    charge = charge_of(defs, f.kind)
    if charge is None or not f.built:
        f.economy.pop(CHARGE_SHARE, None)
        f.economy.pop(CHARGE_ORDER, None)
        return
    good = charge["good"]
    if order:
        f.economy[CHARGE_ORDER] = 1
    else:
        f.economy.pop(CHARGE_ORDER, None)
    need = scale(
        recipe_of(defs, with_charge(f, FULL))["inputs"][good], f.economy.get("target", FULL)
    )
    have = min(FULL, stock.total(f.stock, good) * FULL // need) if need > 0 else 0
    if have > 0:
        f.economy[CHARGE_SHARE] = have
    else:
        f.economy.pop(CHARGE_SHARE, None)


_SIZED: dict[tuple[int, int], tuple[Mapping[str, Any], Mapping[str, Any]]] = {}
_PARTED: dict[tuple[int, int], tuple[Mapping[str, Any], Mapping[str, Any]]] = {}


def parted(recipe: Mapping[str, Any], milli: int) -> Mapping[str, Any]:
    """全力の milli / 1000 の大きさの施設の作り方（FM-85）: 原料は切り上げ、産出は切り捨て（小さく
    しても、ただで物が増えないように）。"""
    key = (id(recipe), milli)
    found = _PARTED.get(key)
    if found is not None and found[0] is recipe:
        return found[1]
    if len(_PARTED) > 4096:
        _PARTED.clear()
    parted = MappingProxyType(
        {
            **recipe,
            "inputs": MappingProxyType(
                {g: -(-q * milli // FULL) for g, q in recipe["inputs"].items()}
            ),
            "outputs": MappingProxyType(
                {g: q * milli // FULL for g, q in recipe["outputs"].items()}
            ),
        }
    )
    _PARTED[key] = (recipe, parted)
    return parted


def _sized(recipe: Mapping[str, Any], size: int) -> Mapping[str, Any]:
    """規模 size の施設の作り方（原料と産出を size 倍）。"""
    key = (id(recipe), size)
    found = _SIZED.get(key)
    if found is not None and found[0] is recipe:
        return found[1]
    if len(_SIZED) > 4096:
        _SIZED.clear()
    sized = MappingProxyType(
        {
            **recipe,
            "inputs": MappingProxyType({g: q * size for g, q in recipe["inputs"].items()}),
            "outputs": MappingProxyType({g: q * size for g, q in recipe["outputs"].items()}),
        }
    )
    _SIZED[key] = (recipe, sized)
    return sized


def refresh_fuel(defs: Defs, f: Facility) -> None:
    """機械化した農場の、燃料が手元にある割合を決める（雇用の段の初め。前のターンの市場で買った
    分）。足りない割合の畑は手作業で動くので、燃料が買えなくても農場は止まらない（FM-51。石油
    危機の農業）。今の操業目標で使う分に足りるかを見る。"""
    if GRADE not in f.ext or not f.built:
        return
    need = scale(
        recipe_of(defs, f, fuelled=False)["inputs"].get(FUEL, 0), f.economy.get("target", FULL)
    )
    if need <= 0:
        f.economy.pop(FUEL_SHARE, None)
        return
    have = ratio(stock.total(f.stock, FUEL), need)
    if have >= FULL:
        f.economy.pop(FUEL_SHARE, None)
    else:
        f.economy[FUEL_SHARE] = have


def refresh_fertilizer(defs: Defs, f: Facility) -> None:
    """肥料ありの作り方の畑のうち、肥料（化学品）が手元にある割合を決める（雇用の段の初め。前の
    ターンの市場で買った分）。足りない割合の畑は同じ作物の肥料なしの作り方で動き、収量が下がるだけで
    農場は止まらない（FM-53。FM-41 の作物替えの途中の畑と FM-51 の燃料と同じ形）。今の操業目標で
    使う分に足りるかを見る。"""
    if not f.built or grow_turns(defs, f.kind, f.recipe) <= 0:
        f.economy.pop(FERTILIZER_SHARE, None)
        return
    need = scale(
        recipe_of(defs, f, fuelled=False)["inputs"].get(FERTILIZER, 0),
        f.economy.get("target", FULL),
    )
    have = ratio(stock.total(f.stock, FERTILIZER), need) if need > 0 else FULL
    if have >= FULL:
        f.economy.pop(FERTILIZER_SHARE, None)
    else:
        f.economy[FERTILIZER_SHARE] = have


def unfertilized_recipe(defs: Defs, kind: str, name: str) -> str | None:
    """肥料ありの作り方 name の、同じ作物で肥料を使わない作り方（段階は同じか、なければ一番近い下の
    段階。近代化の作り方はみな肥料を使うので、機械化の肥料なしになる）。肥料を使わない作り方なら
    None。"""
    recipes = defs.facilities[kind]["recipes"]
    recipe = recipes[name]
    if FERTILIZER not in recipe["inputs"]:
        return None
    crop = crop_of(defs, kind, name)
    grade = recipe.get("grade", 0)
    rest = set(recipe["inputs"]) - {FERTILIZER}
    found = [
        (r.get("grade", 0), sum(r["outputs"].values()), other)
        for other, r in sorted(recipes.items())
        if crop_of(defs, kind, other) == crop
        and FERTILIZER not in r["inputs"]
        and r.get("grade", 0) <= grade
        and set(r["inputs"]) <= rest
        and grow_turns(defs, kind, other) > 0
    ]
    return max(found)[2] if found else None


def _unfertilized(defs: Defs, kind: str, table: dict[str, int], share: int) -> dict[str, int]:
    """畑の割合 table のうち、肥料が手元にある割合が share しかないぶん、肥料ありの畑を肥料なしの
    作り方の畑にした割合（FM-53）。"""
    out: dict[str, int] = {}
    for name, part in table.items():
        plain = unfertilized_recipe(defs, kind, name)
        if plain is None:
            out[name] = out.get(name, 0) + part
            continue
        kept = part * share // FULL
        out[name] = out.get(name, 0) + kept
        out[plain] = out.get(plain, 0) + part - kept
    return {name: part for name, part in out.items() if part > 0}


def _worn(defs: Defs, kind: str, table: dict[str, int], share: int) -> dict[str, int]:
    """畑の割合 table のうち、機械の設備の割合が share しかないぶん、段階の作り方の畑を手作業の
    作り方の畑にした割合（FM-51。傷んだ機械の分だけ人手が戻り、農場は止まらない）。"""
    recipes = defs.facilities[kind]["recipes"]
    out: dict[str, int] = {}
    for name, part in table.items():
        if recipes[name].get("grade", 0) == 0:
            out[name] = out.get(name, 0) + part
            continue
        kept = part * share // FULL
        manual = recipes[name]["base"]
        out[name] = out.get(name, 0) + kept
        out[manual] = out.get(manual, 0) + part - kept
    return {name: part for name, part in out.items() if part > 0}


_BLENDS: dict[tuple[int, str, str, tuple[tuple[str, int], ...]], Mapping[str, Any]] = {}


def _blend(
    defs: Defs, kind: str, target: str, fields: tuple[tuple[str, int], ...]
) -> Mapping[str, Any]:
    key = (id(defs), kind, target, fields)
    found = _BLENDS.get(key)
    if found is not None:
        return found
    if len(_BLENDS) > 4096:
        _BLENDS.clear()
    recipes = defs.facilities[kind]["recipes"]
    inputs: dict[str, int] = {}
    outputs: dict[str, int] = {}
    for name, share in fields:
        recipe = recipes[name]
        for table, amounts in ((inputs, recipe["inputs"]), (outputs, recipe["outputs"])):
            for good, qty in amounts.items():
                table[good] = table.get(good, 0) + qty * share // FULL
    labor = recipes[target].get("labor", 1.0)
    if "labor" in recipes[target] or any("labor" in recipes[name] for name, _ in fields):
        # 機械化した畑と手作業の畑が混ざるときは、畑の割合で働き手の割合を混ぜる（蒔いたばかりの畑は
        # 今の作り方の人手で数える）
        shared = sum(share for _, share in fields)
        mixed = sum(recipes[name].get("labor", 1.0) * share for name, share in fields)
        labor = (mixed + labor * max(0, FULL - shared)) / FULL
    mixed_recipe = {
        **recipes[target],
        "inputs": MappingProxyType({g: q for g, q in sorted(inputs.items()) if q > 0}),
        "outputs": MappingProxyType({g: q for g, q in sorted(outputs.items()) if q > 0}),
    }
    mixed_recipe.pop("labor", None)
    if labor != 1.0:
        mixed_recipe["labor"] = labor
    blended = MappingProxyType(mixed_recipe)
    _BLENDS[key] = blended
    return blended


def steady(f: Facility) -> Facility:
    """畑を作り替えている途中の施設を、畑がみな今の作り方（f.recipe）で収穫できるとみた写し。
    採算の見込み（変動費の利益・売り値の下限・原料に払える値段）に使う。農家は、蒔き直した作物が
    育つまでの間も、その作物の採算で働き手を雇い続け、撤退するかを決める（育つ間の赤字で閉じない）。"""
    if FIELDS not in f.economy:
        return f
    economy = {k: v for k, v in f.economy.items() if k not in (FIELDS, SOWN)}
    return replace(f, economy=economy)


def supplied(f: Facility) -> Facility:
    """燃料と肥料が手元に足りているとみた写し（燃料の手元の割合 FUEL_SHARE と肥料の手元の割合
    FERTILIZER_SHARE を外す。recipe_of の fuelled=False と同じ作り方になる。機械の傷みはそのまま）。
    燃料と肥料に払える値段の見込みに使う（prices.input_limit。掲示板 t/25 #133）。"""
    if FUEL_SHARE not in f.economy and FERTILIZER_SHARE not in f.economy:
        return f
    economy = {k: v for k, v in f.economy.items() if k not in (FUEL_SHARE, FERTILIZER_SHARE)}
    return replace(f, economy=economy)


def unfertilized(f: Facility) -> Facility:
    """肥料が手元に 1 つもないとみた写し（肥料ありの畑がみな肥料なしの作り方で動く。FM-53）。肥料に
    払える値段の見込みに使う（prices.input_limit。MK-62）。"""
    return replace(f, economy={**f.economy, FERTILIZER_SHARE: 0})


def runs_without(defs: Defs, kind: str, recipe: str, good: str) -> bool:
    """作り方 recipe の施設が、原料 good が切れても止まらないか: 機械の畑の燃料（手作業に戻る。
    FM-51）、肥料ありの畑の肥料（肥料なしの収量になる。FM-53）、手元になくても動く消耗品（FM-67）。"""
    entry = defs.facilities[kind]["recipes"][recipe]
    if good in entry.get("optional_inputs", ()):
        return True
    if good == FUEL:
        return entry.get("grade", 0) > 0
    return (
        good == FERTILIZER
        and grow_turns(defs, kind, recipe) > 0
        and unfertilized_recipe(defs, kind, recipe) is not None
    )


def grow_turns(defs: Defs, kind: str, recipe: str) -> int:
    """作り方 recipe の作物が蒔いてから収穫まで育つターン数（育つ期間のない作り方は 0）。"""
    return int(defs.facilities[kind]["recipes"][recipe].get("grow_turns", 0))


def crop_of(defs: Defs, kind: str, recipe: str) -> tuple[str, ...]:
    """作り方の作物（作る物の組。肥料の有無だけが違う作り方は同じ作物）。"""
    return tuple(sorted(defs.facilities[kind]["recipes"][recipe]["outputs"]))


def has_fields(defs: Defs, f: Facility) -> bool:
    """畑を割合で持って少しずつ作り替える施設か（今の作り方に育つ期間がある）。"""
    return grow_turns(defs, f.kind, f.recipe) > 0


def step_fields(defs: Defs, f: Facility, turn: int) -> None:
    """畑の作付けを1ターン進める（生産の段の初め）。育ちきった畑を収穫の畑に入れ、今の作り方
    （f.recipe）と違う作物の畑を、1ターンに収穫の分（1000 ÷ その作物の育つ期間）ずつ今の作り方で
    蒔き直す。同じ作物で作り方だけ違う畑（肥料の有無）はすぐ今の作り方にする。みな今の作り方で
    収穫できるようになったら、畑の割合を消して元の1つの作り方に戻す。"""
    fields: dict[str, int] | None = f.economy.get(FIELDS)
    if fields is None:
        return
    sown: list[list[Any]] = f.economy.setdefault(SOWN, [])
    crop = crop_of(defs, f.kind, f.recipe)
    for row in sown:
        if crop_of(defs, f.kind, row[0]) == crop:
            row[0] = f.recipe
    ready = [row for row in sown if row[2] <= turn]
    sown[:] = [row for row in sown if row[2] > turn]
    for name, share, _ in ready:
        fields[name] = fields.get(name, 0) + share
    for name in sorted(fields):
        if name != f.recipe and crop_of(defs, f.kind, name) == crop:
            fields[f.recipe] = fields.get(f.recipe, 0) + fields.pop(name)
    grow = max(1, grow_turns(defs, f.kind, f.recipe))
    for name in sorted(fields):
        if name == f.recipe:
            continue
        cycle = max(1, grow_turns(defs, f.kind, name))
        amount = min(fields[name], -(-FULL // cycle))
        fields[name] -= amount  # 0 になっても、作り替えが済むまで前の作物として残す（field_goods）
        if amount > 0:
            sown.append([f.recipe, amount, turn + grow])
    if not sown and not any(v for name, v in fields.items() if name != f.recipe):
        f.economy.pop(FIELDS, None)
        f.economy.pop(SOWN, None)
        f.ext[CROP_READY] = turn
        _forget_other_outputs(defs, f)
    elif not sown:
        f.economy.pop(SOWN, None)


def fit_fields(defs: Defs, f: Facility, power: str) -> None:
    """作物を替えている途中の施設で、前の作物の畑に要る原料（肥料の化学品）が手元に足りなければ、
    その畑を同じ作物の、原料の手元にある作り方（肥料なし）に替える（生産の段の初め。回7）。
    肥料の届かない畑は収量が下がるだけで、新しい作物の畑まで止まらない（台帳 2026-10-18 06:33）。"""
    fields: dict[str, int] | None = f.economy.get(FIELDS)
    if not fields:
        return
    recipes = defs.facilities[f.kind]["recipes"]

    def short() -> set[str]:
        need = recipe_of(defs, f)["inputs"]
        return {g for g, q in need.items() if g != power and stock.total(f.stock, g) < q}

    for name in sorted(fields):
        lacking = short()
        if not lacking:
            return
        uses = set(recipes[name]["inputs"]) & lacking
        if name == f.recipe or fields[name] <= 0 or not uses:
            continue
        crop = crop_of(defs, f.kind, name)
        fallback = [
            other
            for other, r in sorted(recipes.items())
            if other != name
            and crop_of(defs, f.kind, other) == crop
            and r.get("grade", 0) == recipes[name].get("grade", 0)  # 段階は今のまま
            and not set(r["inputs"]) & lacking
        ]
        if not fallback:
            continue
        best = max(fallback, key=lambda other: sum(recipes[other]["outputs"].values()))
        fields[best] = fields.get(best, 0) + fields.pop(name)


def field_goods(defs: Defs, f: Facility) -> set[str]:
    """施設が作っている物と、畑を作り替えている途中なら前の作物と蒔いた作物の物（すぐ作り戻せる
    物。民営の見直しで、今作っていない物として扱わない）。"""
    recipes = defs.facilities[f.kind]["recipes"]
    names = {f.recipe, *f.economy.get(FIELDS, {}), *(row[0] for row in f.economy.get(SOWN, []))}
    if FIELDS not in f.economy:
        names = {f.recipe}
    return {g for name in names for g in recipes[name]["outputs"]}


def food_maker(defs: Defs, kind: str) -> bool:
    """作り方のどれかで食料（goods.yaml の food のある財）を作れる施設の種類か（農場・牧場・漁港・
    食品工場）。食べ物が買えずに畑に戻った村の人も、こういう仕事には勤める（収穫から食べられ、
    作物を食べ物に戻せる。modules/employment。回4）。"""
    recipes = defs.facilities[kind].get("recipes", {})
    return any("food" in defs.goods[g] for r in recipes.values() for g in r.get("outputs", {}))


def _forget_other_outputs(defs: Defs, f: Facility) -> None:
    """今の作り方で作らない物の売り値・売れ行きの見込み・ならした在庫の減り（MK-71）を捨てる
    （手元に残った物は市場の段で売る）。"""
    outputs = defs.facilities[f.kind]["recipes"][f.recipe]["outputs"]
    for key in ("ask", "expected", "drawdown"):
        table = f.economy.get(key)
        if table:
            for good in [g for g in table if g not in outputs]:
                del table[good]


def priority_of(defs: Defs, config: GameConfig, f: Facility) -> int:
    if f.priority is not None:
        return f.priority
    return defs.facilities[f.kind].get("priority", config.get("labor.default_priority"))


def commute_radius(defs: Defs, config: GameConfig, kind: str) -> int:
    return defs.facilities[kind].get("commute_radius", config.get("labor.commute_radius"))


def commute_labor(
    defs: Defs, config: GameConfig, island: IslandState, kind: str, x: int, y: int
) -> tuple[int, int]:
    """施設 kind を (x, y) に置いたときの通勤圏の (労働者, そのうち前のターンの就業者) の数。"""
    tiles = [island.tile(*p) for p in within(island, (x, y), commute_radius(defs, config, kind))]
    tiles = [t for t in tiles if t.population > 0]
    share = labor_share(defs, island)
    labor = sum(labor_force(defs, island, t, share) for t in tiles)
    employed = sum(
        min(t.ext.get("employed", 0), labor_force(defs, island, t, share)) for t in tiles
    )
    return labor, employed


def housing_kind(config: GameConfig) -> str:
    return config.get("housing.facility")


def is_housing(config: GameConfig, f: Facility) -> bool:
    return f.kind == housing_kind(config)


def on_map(f: Facility) -> bool:
    """マスを持つ施設か（運送業・海運業のようなマスを持たない施設は x, y が負）。"""
    return f.x >= 0 and f.y >= 0


SITE = "site"  # 施設の ext: 町の中の店（回7）の属する町のマス [x, y]


def position(f: Facility) -> tuple[int, int]:
    """施設の働く場所（町の中の店は町のマス、ほかは施設のマス）。"""
    site = f.ext.get(SITE)
    if site:
        return int(site[0]), int(site[1])
    return f.x, f.y


def where(f: Facility) -> dict[str, Any]:
    """ログに書く施設と場所（町の中の店は町のマス。負の座標で知らせない。12-06 試し遊び No.17）。"""
    x, y = position(f)
    return {"facility": f.kind, "x": x, "y": y}


def located(f: Facility) -> bool:
    """マスを持つか、町の中に置いた施設か（運送業のような島全体の施設でないか）。"""
    return on_map(f) or bool(f.ext.get(SITE))


def shops_at(island: IslandState, pos: tuple[int, int]) -> int:
    """町のマス pos に入っている店の数。"""
    key = [pos[0], pos[1]]
    return sum(1 for f in island.facilities if f.ext.get(SITE) == key and EXPANDS not in f.ext)


def shop_slots(defs: Defs, town: Facility, island: IslandState | None = None) -> int:
    """町のマスに入る店の数: 町の段階の数（settlements.yaml の shops）と、住む人 ÷ その段階の
    people_per_shop（国の大きさの倍を掛けてある）の大きい方（FM-70。2026-11-12、W-261）。段階の数が
    0 の村には入らない。island がなければ段階の数だけ。"""
    level = town.ext.get("level") or defs.settlement_levels()[0]
    spec = defs.settlements.get(level, {})
    slots = int(spec.get("shops", 0))
    per = spec.get("people_per_shop", 0)
    if island is None or slots <= 0 or per <= 0 or not island.in_bounds(town.x, town.y):
        return slots
    return max(slots, int(island.tile(town.x, town.y).population // per))


def open_water(defs: Defs, island: IslandState, pos: tuple[int, int]) -> bool:
    """海として数えるマスか: 陸でなく、施設も置かれていない（港などの海への出口の確かめ）。

    陸でないマスに置ける施設は埋め立ての現場（W-293）だけで、済めば陸になるので、工事中から海に
    数えない（ネオンの見直し #9629。並べて埋め立てる・工事中の浅瀬の隣に港を建てると、済んだときに
    港が海を失っていた）。"""
    return not is_land(defs, island.tile(*pos).terrain) and island.facility_at(*pos) is None


def vacate(island: IslandState, f: Facility) -> None:
    """閉鎖・倒産・破綻処理で施設を島から取り除く（プレイヤーの取り壊しの命令ではない）。

    施設のマスは送電網の一部なので、マスに送電網（100%）を残して、まわりの施設の送電網が切れない
    ようにする。
    """
    from hakoniwa_core import infra

    island.facilities.remove(f)
    if on_map(f):
        infra.set_level(island.tile(f.x, f.y), infra.POWER, infra.FULL)


def is_tileless(defs: Defs, kind: str) -> bool:
    return bool(defs.facilities[kind].get("tileless"))


def recipe_labor(defs: Defs, kind: str, recipe: str | None) -> float:
    """作り方 recipe の一般の労働者の割合（書かなければ 1）。電子機器を使う作り方は少ない人手で
    同じだけ作る（MI-43。工場の自動化・役所・銀行）。"""
    return defs.facilities[kind]["recipes"].get(recipe or "", {}).get("labor", 1.0)


def workers_needed(defs: Defs, kind: str, recipe: str | None = None) -> int:
    """全力で動くのに要る労働者の数（技術者を含む）。作り方 recipe を渡すと、その作り方の人手
    （技術者の数は変えず、一般の労働者を recipe_labor の割合に）。"""
    return scaled_workers(defs, kind, recipe_labor(defs, kind, recipe))


def scaled_workers(defs: Defs, kind: str, labor: float) -> int:
    """一般の労働者を labor の割合にしたときの、全力で動くのに要る労働者の数。"""
    fdef = defs.facilities[kind]
    if labor >= 1:
        return fdef["workers"]
    return fdef["workers"] - int(fdef["staff"].get("general", 0) * (1 - labor))


def workers_of(defs: Defs, f: Facility) -> int:
    """施設 f の今の作り方で全力で動くのに要る労働者の数（規模の分を含む）。"""
    if grade_steps(defs, f.kind) or CHARGE_SHARE in f.economy:
        # 農場: 機械の傷みで手作業に戻った畑の人手を混ぜる（FM-51）。製鉄所: 鉄くずを混ぜた分だけ
        # 減る（FM-88）
        return scaled(f, scaled_workers(defs, f.kind, recipe_of(defs, f).get("labor", 1.0)))
    return scaled(f, workers_needed(defs, f.kind, f.recipe))


def engineers_needed(defs: Defs, kind: str) -> int:
    """全力で動くのに要る労働者のうちの技術者の数（規模 1）。"""
    return defs.facilities[kind].get("staff", {}).get(ENGINEER, 0)


def engineers_of(defs: Defs, f: Facility) -> int:
    """施設 f が全力で動くのに要る技術者の数（規模の分を含む）。"""
    return scaled(f, engineers_needed(defs, f.kind))


def engineer_wage_of(config: GameConfig, f: Facility | None, wage: Any) -> Any:
    """施設の技術者の賃金。決まっていなければ、一般の賃金 wage の labor.engineer_wage_ratio 倍。"""
    if f is not None and "engineer_wage" in f.economy:
        return f.economy["engineer_wage"]
    value = wage * config.get("labor.engineer_wage_ratio")
    return round(value) if isinstance(wage, int) else value


def labor_cost(
    defs: Defs,
    config: GameConfig,
    kind: str,
    wage: Any,
    f: Facility | None = None,
    labor: float | None = None,
    engineer_wage: int | None = None,
) -> Any:
    """全力で動いたときの1ターンの賃金: 一般の賃金 wage × 一般の人数 ＋ 技術者の賃金 × 技術者の人数
    （施設 f があれば、その技術者の賃金と作り方で。labor を渡すと、その一般の労働者の割合で）。"""
    engineers = engineers_needed(defs, kind)
    if labor is None:
        labor = 1.0
        if f is not None:
            labor = (
                recipe_of(defs, f).get("labor", 1.0)
                if grade_steps(defs, kind) or CHARGE_SHARE in f.economy
                else recipe_labor(defs, kind, f.recipe)
            )
    general = scaled_workers(defs, kind, labor) - engineers
    if engineers and engineer_wage is None:
        engineer_wage = engineer_wage_of(config, f, wage)
    if f is not None and PART in f.ext:
        # 小さく建てた施設（FM-85）: 雇う人数の分。雇う人数は全体と技術者をそれぞれ切り上げ、一般は
        # その差（workers_of − engineers_of）。職種ごとに切り上げて足すと、雇う人数より 1 人多く
        # 払う大きさがある
        crew = scaled(f, engineers)
        pay = (scaled(f, general + engineers) - crew) * wage
        if engineers:
            pay += crew * engineer_wage
        return pay
    size = size_of(f) if f is not None else 1
    if not engineers:
        return general * wage * size
    return (general * wage + engineers * engineer_wage) * size


def engineer_cap(config: GameConfig, f: Facility) -> int:
    """技術者の足りなさで決まる稼働率の上限（1000 分の 1）: floor + (1 − floor) × 技術者の充足率。

    floor は labor.engineer_floor。雇いたい技術者の席（雇用の段の economy["engineers_wanted"]）が
    なければ上限はない。
    """
    seats = f.economy.get("engineers_wanted", 0)
    if seats <= 0:
        return FULL
    floor = round(config.get("labor.engineer_floor") * FULL)
    return floor + (FULL - floor) * ratio(f.economy.get("engineers", 0), seats) // FULL


def equipment_cap(f: Facility) -> int:
    """設備の傷みで決まる稼働率の上限（1000 分の 1。回6。決め方は economy/equipment.py）。"""
    return f.economy.get("condition", FULL)


def is_paused(f: Facility) -> bool:
    """国が休止にしている国営の施設か（FM-102。民営にすると、休止ではなくなる）。"""
    return PAUSED in f.ext and f.owner == OWNER_STATE


def pause_share(config: GameConfig) -> int:
    """これから休止にする施設に残す見回りの人の、定員に対する割合（1000 分の 1。FM-102）。"""
    return round(config.get("firms.pause_crew") * FULL)


def watch_crew(defs: Defs, f: Facility, share: int) -> int:
    """施設 f の定員に対する割合 share（1000 分の 1）の見回りの人の数（切り上げ。FM-102）。"""
    return -(-workers_of(defs, f) * share // FULL)


def pause_crew(defs: Defs, f: Facility) -> int:
    """休止にした施設に残す見回りの人の数（FM-102）。"""
    return watch_crew(defs, f, f.ext[PAUSED]["crew"])


def is_struck(f: Facility, turn: int) -> bool:
    """災害・暴動・攻撃で止まっているか（国の休止は数えない）。"""
    return f.ext.get("halted_until", 0) >= turn


def is_halted(f: Facility, turn: int) -> bool:
    """災害・暴動・攻撃で止まっているか、国が休止にしているか（FM-102）。"""
    return is_paused(f) or is_struck(f, turn)


def labor_share(defs: Defs, island: IslandState) -> float:
    """住民のうち一般の労働者になる割合。

    島全体の人数として持つ家計の層（働かない資産を持つ層と、島のどこにでも通う技術者の層）の
    分だけ減る。労働の動員（全体主義。フェーズ3-4）をしている間は、その分だけ増える。
    """
    share = defs.workers["general"].get("share", 1.0)
    idle = sum(h.get("share", 0.0) for h in island.economy.households.values())
    mobilized = island.ext.get("politics", {}).get("mobilized", 0.0)
    return min(1.0, (share + mobilized) * (1 - idle))


def labor_force(defs: Defs, island: IslandState, tile: Tile, share: float | None = None) -> int:
    """マスの一般の労働者の数。share は labor_share（多くのマスを数えるときに1回だけ出す）。"""
    if share is None:
        share = labor_share(defs, island)
    return int(tile.population * share)


def labor_ratio(defs: Defs, f: Facility) -> int:
    return ratio(f.workers, workers_of(defs, f))


def total_progress(defs: Defs, f: Facility) -> int:
    """工事が済むまでの進みの合計（1ターンに最大 1000 進む）。定義の工期 × 1000 で、体制で工期を
    変えた国の工事と地下の工事は、建て始めたときに決めた ext["build_total"]（フェーズ3-4）。"""
    found = f.ext.get("build_total")
    if found:
        return int(found)
    return defs.facilities[f.kind]["construction"]["turns"] * FULL


def materials_of(defs: Defs, f: Facility) -> dict[str, int]:
    """工事 f の資材の合計。隠して建てる施設（ext["materials_factor"]。MI-62）は定義より多い。
    空き地の工場（FM-61）は造成の資材（ext["site_work"]）を、引き込みの送電線を引く民営の工場
    （FM-84）はその資材（ext["hookup"]）を足す。"""
    materials = defs.facilities[f.kind]["construction"].get("materials", {})
    if f.ext.get(CRANE) and EXPANDS in f.ext:  # クレーンを入れる工事（W-310）
        materials = defs.facilities[f.kind]["crane"]["materials"]
    elif GRADE_TO in f.ext:  # 農場の段階を上げる工事（W-190）は、その段階の資材
        materials = grade_steps(defs, f.kind)[int(f.ext[GRADE_TO]) - 1]["materials"]
    elif GRADE_BUILD in f.ext and not f.built and not f.ext.get("repair"):
        # 段階の作り方で新しく建てる農場（W-257）は、その段階までの工事の資材も足す
        materials = build_spec(defs, f.kind, f.recipe)[1]
    # 建て増した施設の直し（戦争・暴動で壊れた後）は規模の分だけ資材が要る（段6 A3）。小さく建てた
    # 施設とその建て増しの工事は、その大きさの分（FM-85）
    factor = f.ext.get("materials_factor", 1) * units(f)
    start = f.ext.get(PART_FROM)
    if start is not None:
        # 小さく建てた施設の建て増し（FM-85）: 建て増した後と前の新品の設備の差（済んだとき設備に
        # 足す量と同じ。工事ごとに丸めると、払った資材の合計と新品の設備が食い違う大きさがある）
        after = part_amounts(materials, int(start) + part_of(f))
        had = part_amounts(materials, int(start))
        out = {g: after[g] - had[g] for g in materials}
        extra = f.ext.get("materials_factor", 1)
        if extra != 1:
            out = {g: round(q * extra) for g, q in out.items()}
    elif factor == 1:
        out = dict(materials)
    else:
        out = {g: round(q * factor) for g, q in materials.items()}
    for work in (f.ext.get(SITE_WORK), f.ext.get(HOOKUP)):  # 造成（FM-61）と引き込み（FM-84）
        if work:
            for good, qty in work.get("materials", {}).items():
                out[good] = out.get(good, 0) + int(qty)
    own = f.ext.get(OWN_MATERIALS)
    if own:  # その場で作る資材は買わない（W-289）
        for good, qty in own.get("materials", {}).items():
            left = out.get(good, 0) - int(qty)
            if left > 0:
                out[good] = left
            else:
                out.pop(good, None)
    return out


def site_labor(f: Facility) -> int:
    """工事の人手に足す作業員: 空き地の工場の造成（FM-61）、資材をその場で作る分（W-289）と、
    引き込みの送電線（FM-84）。どれもない工事は 0。"""
    return sum(
        int(extra.get("labor", 0))
        for extra in (f.ext.get(SITE_WORK), f.ext.get(OWN_MATERIALS), f.ext.get(HOOKUP))
        if extra
    )


def own_materials(defs: Defs, kind: str, recipe: str | None = None) -> dict[str, int]:
    """施設 kind の工事の資材のうち、その施設の作り方（recipe。なければどれか）が産む物と、その量
    （1000 分の 1。W-289）。工事の人手がその場で作れる（森の伐採場の木材）。"""
    fdef = defs.facilities[kind]
    recipes = [fdef["recipes"][recipe]] if recipe in fdef["recipes"] else fdef["recipes"].values()
    made = {g for r in recipes if not r.get("inputs") for g in r["outputs"]}
    return {
        g: q for g, q in fdef["construction"].get("materials", {}).items() if g in made and q > 0
    }


def own_material_labor(
    defs: Defs, kind: str, recipe: str, good: str, qty: int, productivity: int = FULL
) -> int:
    """資材 good を qty（1000 分の 1）だけ、施設 kind の作り方 recipe の働き方でその場で作るのに
    要る人手（人・ターン。W-289）: 量 × 全力の働き手 ÷ 全力の産出 ÷ 生産性。作り方の数字だけから
    出す。"""
    out = defs.facilities[kind]["recipes"][recipe]["outputs"].get(good, 0)
    if out <= 0 or productivity <= 0:
        return 0
    workers = workers_needed(defs, kind, recipe)
    return -(-qty * workers * FULL // (out * productivity))


def construction_labor(defs: Defs, f: Facility) -> int:
    """工事 f の 1 ターンの人手: 雇いたい人数で、そろえば 1 ターンに 1000 進む（足りなければ、
    集まった割合だけ進む）。定義の工事の人手の、施設の大きさの分（小さく建てた施設 FM-85、建て
    増した施設の修理）に、造成・その場で作る資材・引き込みの送電線の分（site_labor）を足す。
    クレーンを入れる工事はクレーンの人手、高くつく建て増しは labor_factor 倍（W-310）。"""
    labor = scaled(f, defs.facilities[f.kind]["construction"].get("labor", 0))
    if f.ext.get(CRANE) and EXPANDS in f.ext:
        labor = defs.facilities[f.kind]["crane"]["labor"]
    factor = f.ext.get("labor_factor", 1)
    if factor != 1:
        labor = round(labor * factor)
    return labor + site_labor(f)


def step_materials(defs: Defs, f: Facility, progress: int | None = None) -> dict[str, int]:
    """工事を今（progress を渡せばその進みから）1ターン分（1000）進めるのに要る資材。
    全部の工事で合計がちょうど定義の量になる。"""
    whole = total_progress(defs, f)
    if progress is None:
        progress = f.progress
    start = min(progress, whole)
    end = min(progress + FULL, whole)
    return {
        good: qty * end // whole - qty * start // whole
        for good, qty in sorted(materials_of(defs, f).items())
    }


def material_ratio(defs: Defs, f: Facility) -> int:
    """工事中の施設が、手元の資材で今のターンにどれだけ進めるか（1000 分の 1）。"""
    need = step_materials(defs, f)
    return min((ratio(stock.total(f.stock, g), q) for g, q in need.items() if q > 0), default=FULL)


def input_ratio(defs: Defs, f: Facility, power: str) -> tuple[int, str | None]:
    """手元の原料で今のターンにどれだけ動けるか（1000 分の 1）と、一番足りない原料。

    電力（power）は在庫を持たず、生産の段で送電網から買うので数えない。
    optional_inputs の消耗品と、製鉄所の混ぜる鉄くず（FM-88）も操業を制限しない（FM-67）。
    """
    found, short = FULL, None
    recipe = recipe_of(defs, f)
    for good, qty in sorted(recipe["inputs"].items()):
        if good == power or good in recipe.get("optional_inputs", ()):
            continue
        r = ratio(stock.total(f.stock, good), qty)
        if r < found:
            found, short = r, good
    return found, short


def labor_demand(
    defs: Defs, f: Facility, turn: int, power: str | None = None, fit: bool = False
) -> int:
    """このターンに雇いたい人数。工事中は手元の資材で進められる分の人手、動いている施設は
    操業目標（economy["target"]、1000 分の 1）の分だけ（設備の割合まで。回6）。

    お金の経済の施設は、power（電力の財）を渡すと、手元の原料で動ける分までにする（原料が届く
    まで、動けない人を雇って賃金だけ払わない。工事中の資材と同じ）。

    fit が真なら、仕上がるターンの工事は、残りの進みに要る人手だけにする（LB-51）。
    """
    if not f.built:
        labor = construction_labor(defs, f)  # 直しは規模の分（段6 A3）
        rate = material_ratio(defs, f)
        left = total_progress(defs, f) - f.progress
        if fit and left > 0:
            rate = min(rate, left)
        return -(-labor * rate // FULL)  # 切り上げ
    if is_paused(f):
        return pause_crew(defs, f)  # 災害で止まっている間も、見回りの人は残す
    if is_struck(f, turn):
        return 0
    # 設備が傷んで作れない分の人は雇わない（回6）
    target = min(f.economy.get("target", FULL), equipment_cap(f))
    if power is not None and "target" in f.economy:
        target = min(target, input_ratio(defs, f, power)[0])
    return scale(workers_of(defs, f), target)


def placement_problem(
    defs: Defs,
    island: IslandState,
    kind: str,
    x: int,
    y: int,
    recipe: str | None = None,
    expand: bool = False,
    rezone: bool = False,
) -> tuple[str, dict[str, Any]] | None:
    """施設 kind を (x, y) に建てられないときは (理由, 引数) を返す。建てられれば None。

    expand が真なら、同じ施設の建っているマスは建て増しとして見る（段6 A3。建てる命令と標準の
    計画）。偽なら施設のあるマスは埋まっている（建国や民営の会社の空いたマス探し）。rezone が
    真なら、用途の決まっていないマスは、建てるときに施設の用途に決めるものとして見る（設計書 17
    PS-05）。"""
    if kind not in defs.facilities:
        return ("reason_unknown_facility", {})
    fdef = defs.facilities[kind]
    if not island.in_bounds(x, y):
        return ("reason_out_of_bounds", {})
    tile = island.tile(x, y)
    zone = fdef.get("zone")
    wrong_zone = None
    if zone is not None and tile.zone != zone and not (rezone and tile.zone == ZONE_NONE):
        wrong_zone = ("reason_zone_required", {"facility": kind, "zone": f"zone_{zone}"})
    if fdef.get("site") == "town":  # 町の中の店（回7）: 町のマスの、空いた枠に入る
        town = island.facility_at(x, y)
        if town is None or defs.facilities[town.kind].get("category") != "housing":
            return ("reason_shop_needs_town", {"facility": kind})
        slots = shop_slots(defs, town, island)
        if shops_at(island, (x, y)) >= slots:
            return ("reason_shop_slots", {"facility": kind, "max": slots})
        if wrong_zone is not None:
            return wrong_zone
    else:
        if tile.terrain not in fdef["terrain"]:
            return ("reason_wrong_terrain", {"facility": kind, "terrain": tile.terrain})
        # 用途地域の決まりは「施設がある」より先に見る（百貨店を町のマスに置こうとしたとき、
        # 「商業地にだけ建てられる」と分かるように。試し遊び1回目）
        if wrong_zone is not None:
            return wrong_zone
        occupant = island.facility_at(x, y)
        if occupant is not None:
            if occupant.kind != kind or not expand:
                return ("reason_tile_occupied", {})
            # 同じ施設の建っているマスには建て増す（段6 A3。作り方は建っている施設のまま）
            return expansion_problem(defs, island, occupant)
    if zone is None and tile.zone in (ZONE_OFFICE, ZONE_COMMERCIAL) and not fdef.get("site"):
        return ("reason_office_zone" if tile.zone == ZONE_OFFICE else "reason_commercial_zone", {})
    if fdef.get("coastal") and not any(
        open_water(defs, island, p) for p in neighbors4(island, (x, y))
    ):
        return ("reason_not_coastal", {"facility": kind})
    limit = island_limit(defs, island, kind)
    if (
        limit is not None
        and sum(1 for f in island.facilities if f.kind == kind and EXPANDS not in f.ext) >= limit
    ):
        return ("reason_too_many", {"facility": kind, "max": limit})
    near = fdef.get("near_capital")
    if near is not None:
        capital = island.capital
        if capital is None or distance(capital, (x, y)) > near:
            return ("reason_far_from_capital", {"facility": kind, "distance": near})
    recipes = fdef["recipes"]
    if recipe is None:
        recipe = default_recipe(defs, kind)
        if recipe is None:
            return ("reason_recipe_required", {"facility": kind})
    if recipe not in recipes:
        return ("reason_unknown_recipe", {"facility": kind})
    beyond = extra_slot_problem(defs, island, kind, recipe)
    if beyond is not None:
        return beyond
    problem = recipe_problem(defs, island, kind, recipe)
    water = nature.water_spec(recipes[recipe])
    if problem is None and water is not None:
        # 水力発電所は、川の水が足りない場所には建てられない（その年の雨のぶれは見ない。W-148）
        got = nature.water_factor(island, defs, water, x, y, weather=False)
        if got < water["min"]:
            args = {"facility": kind, "percent": round(got * 100), "min": round(water["min"] * 100)}
            return ("reason_dry_site", args)
    return problem


def island_limit(defs: Defs, island: IslandState, kind: str) -> int | None:
    """1つの国が持てる kind の数（工事中も数える。None は上限なし）。

    鉱山のように定義に ``limit_by_resources`` のある施設は、``max_per_island`` と、島が持つ
    鉱業資源（鉱脈を含む）のうちその施設の作り方で使えるものの数の大きい方（FM-66、W-241）。
    """
    fdef = defs.facilities[kind]
    limit = fdef.get("max_per_island")
    if limit is None or not fdef.get("limit_by_resources"):
        return limit
    usable = {r["requires_resource"] for r in fdef["recipes"].values() if "requires_resource" in r}
    return max(limit, len(usable & set(island.resources)))


def extra_slot_problem(
    defs: Defs, island: IslandState, kind: str, recipe: str
) -> tuple[str, dict[str, Any]] | None:
    """``max_per_island`` を超えて建てる鉱山が、島の鉱山の掘っている資源を掘るなら (理由, 引数)。

    資源の数で増えた枠は、まだ掘っていない資源のためのもの（FM-66。石炭の 3 つ目には使えない）。
    """
    fdef = defs.facilities[kind]
    if not fdef.get("limit_by_resources") or fdef.get("max_per_island") is None:
        return None
    mine = [f for f in island.facilities if f.kind == kind and EXPANDS not in f.ext]
    if len(mine) < fdef["max_per_island"]:
        return None
    resource = fdef["recipes"][recipe].get("requires_resource")
    dug = {
        fdef["recipes"][f.recipe].get("requires_resource")
        for f in mine
        if f.recipe in fdef["recipes"]
    }
    if resource in dug:
        return ("reason_extra_slot_dug", {"facility": kind, "good": resource})
    return None


def recipe_problem(
    defs: Defs, island: IslandState, kind: str, recipe: str
) -> tuple[str, dict[str, Any]] | None:
    """作り方 recipe がこの島で使えないときは (理由, 引数)。鉱業資源と気候（フェーズ3-2）を見る。"""
    spec = defs.facilities[kind]["recipes"][recipe]
    resource = spec.get("requires_resource")
    if resource is not None and resource not in island.resources:
        return ("reason_missing_resource", {"good": resource})
    if not nature.usable(defs, island, spec):
        return ("reason_climate", {"facility": kind, "climate": nature.climate_of(island) or ""})
    return None


def is_land(defs: Defs, terrain: str) -> bool:
    return bool(defs.terrain.get(terrain, {}).get("land"))


def climate_allows(defs: Defs, climate: str | None, recipe: Mapping[str, Any]) -> bool:
    """気候帯 climate の島で作り方 recipe が使えるか（nature.usable と同じ決まり）。"""
    if not climate or not (recipe.get("factors") or {}).get("climate"):
        return True
    outputs = defs.climate.get(climate, {}).get("outputs", {})
    return all(float(outputs.get(g, 1.0)) > 0 for g in recipe["outputs"])


def climate_unusable_recipes(defs: Defs, climate: str | None) -> list[str]:
    """気候帯 climate の島で使えない作り方の「施設:作り方」（建設の欄で、選ぶ前に見分けるため）。"""
    return sorted(
        f"{kind}:{key}"
        for kind, f in defs.facilities.items()
        for key, r in f["recipes"].items()
        if not climate_allows(defs, climate, r)
    )


def producible_goods(
    defs: Defs, resources: Iterable[str], climate: str | None = None, recycled: bool = True
) -> set[str]:
    """地下資源 resources のある島で、施設の生産方式をつないで生産できる資源。

    要る地下資源があり、原料をみな島で生産できる生産方式の産出を、増えなくなるまで足していく。
    climate を渡すと、その気候帯で使えない作り方（寒冷の島の綿・嗜好品など）は数えない。
    recycled=False なら、都市鉱山の回収業者（定義の urban_mine）と、くずで作る作り方（recycled）を
    数えない（初めの値段は地下資源から作る原価で決める。鉄くずと都市鉱山 FM-88）。
    """
    resources = set(resources)
    recipes = [
        r
        for f in defs.facilities.values()
        if recycled or not f.get("urban_mine")
        for r in f["recipes"].values()
        if (recycled or not r.get("recycled"))
        and (r.get("requires_resource") is None or r["requires_resource"] in resources)
        and climate_allows(defs, climate, r)
    ]
    made: set[str] = set()
    while True:
        more = {g for r in recipes if set(r["inputs"]) <= made for g in r["outputs"]} - made
        if not more:
            return made
        made |= more


def switch_problem(
    defs: Defs, island: IslandState, f: Facility, recipe: str
) -> tuple[str, dict[str, Any]] | None:
    """施設 f の作り方を recipe に替えられないときは (理由, 引数)。島で使える作り方
    （recipe_problem）で、掘る鉱業資源が今と同じこと（鉱山は掘る鉱床のマスに建つので、石炭の鉱山を
    鉄鉱石の鉱山には替えられない。替えられると、値段の高い方へ掘る物を替え合って、品不足が行ったり
    来たりした）。"""
    recipes = defs.facilities[f.kind]["recipes"]
    if recipe not in recipes:
        return ("reason_unknown_recipe", {"facility": f.kind})
    now = recipes.get(f.recipe, {}).get("requires_resource")
    if recipes[recipe].get("requires_resource") != now:
        return ("reason_recipe_other_resource", {"facility": f.kind})
    if recipes[recipe].get("grade", 0) != grade_of(
        f
    ):  # 農場の段階の作り方は、工事が済んだ段階のもの
        return ("reason_recipe_grade", {"facility": f.kind})
    return recipe_problem(defs, island, f.kind, recipe)


def switch_recipe(defs: Defs, f: Facility, recipe: str, turn: int) -> None:
    """施設 f の作り方を recipe に替え、turn のターンの稼働率を半分にする。前の作り方だけの売り値と
    売れ行きの見込みは捨てる（手元に残った物は市場の段で売る）。

    育つ期間のある作り方（畑）は一度に替えず、今の畑を割合で持って、生産の段で少しずつ蒔き直す
    （step_fields。回3）。稼働率は半分にしない（蒔き直した畑が育つまで何も出さない分で表す）。
    """
    if grow_turns(defs, f.kind, recipe) > 0 and grow_turns(defs, f.kind, f.recipe) > 0:
        if crop_of(defs, f.kind, recipe) != crop_of(defs, f.kind, f.recipe):
            f.economy.setdefault(FIELDS, {f.recipe: FULL})
        elif FIELDS in f.economy:
            fields = f.economy[FIELDS]
            fields[recipe] = fields.get(recipe, 0) + fields.pop(f.recipe, 0)
        f.recipe = recipe
        if FIELDS not in f.economy:
            _forget_other_outputs(defs, f)
        return
    f.recipe = recipe
    f.ext[RECIPE_CHANGED] = turn
    _forget_other_outputs(defs, f)


def default_recipe(defs: Defs, kind: str) -> str | None:
    """作り方が1つだけならその名前。複数あれば default（フェーズ3-2 で作り方を足した農場・
    火力発電所・造船所の元の作り方。前と同じ命令で建つように）、それもなければ None（建てるときに
    選ぶ）。"""
    recipes = defs.facilities[kind]["recipes"]
    if len(recipes) == 1:
        return next(iter(recipes))
    return "default" if "default" in recipes else None


def settlement_of(defs: Defs, population: int) -> str:
    """住民の数から決まる、町（住宅地）の見た目の段階（村・町など）。"""
    levels = defs._settlement_levels
    found = levels[0]
    for level in levels:
        if population >= defs.settlements[level]["min_population"]:
            found = level
    return found


# 町の economy（回3）: 家の傷み具合（HOUSING_FULL 分の 1。書いていなければ新品）と、傷みで住める
# 上限の割合（FULL 分の 1。書いていなければ全部。都市の発展の段が housing.livable から書く）
HOUSING_CONDITION = "housing_condition"
HOUSING_ROOM = "housing_room"
HOUSING_FULL = 100_000


# economy.ext["housing"]: 1 は住まいの広さ（W-201）を幸福度に入れた島
HOUSING_VERSION = 1

# 町の延べ床（W-190・W-201。ext）: 最低の広さ（housing.space.min）で詰めて住める人数の単位で数える。
# 書いていなければ段階の上限（前からある世界の町と、建ったばかりの村・町）。床を足すと書く
FLOOR = "floor"
# 住み替えで買う床のうち、まだ資材がそろわず足せていない分（ext。小数の人数分）
FLOOR_DUE = "floor_due"


def level_bounds(defs: Defs) -> list[tuple[str, int, int]]:
    """町の段階ごとの (名前, 床の下の端, 床の上の端)。下の端は 1 つ下の段階の上限（最下段は 0）。"""
    out = []
    low = 0
    for name in defs.settlement_levels():
        high = defs.settlements[name]["capacity"]
        out.append((name, low, high))
        low = high
    return out


def level_of_floor(defs: Defs, floor: int) -> str:
    """床 floor が収まるいちばん下の段階（上限が floor 以上）。どれにも収まらなければ最上段。"""
    bounds = level_bounds(defs)
    for name, _, high in bounds:
        if floor <= high:
            return name
    return bounds[-1][0]


def max_floor(defs: Defs) -> int:
    """町の床の上限（いちばん上の段階の上限）。"""
    return level_bounds(defs)[-1][2]


def level_after(defs: Defs, floor: int) -> str | None:
    """床 floor に 1 足したときの段階。段階の上限にいるときは次の段階で、最上段の上限なら None。"""
    for name, _, high in level_bounds(defs):
        if floor < high:
            return name
    return None


def floor_of(defs: Defs, f: Facility) -> int:
    """町の延べ床（人数の単位。傷みを見ない）。書いていなければ建った段階の上限。"""
    floor = f.ext.get(FLOOR)
    if floor is not None:
        return int(floor)
    level = f.ext.get("level") or defs.settlement_levels()[0]
    return defs.settlements[level]["capacity"]


def nominal_housing_capacity(defs: Defs, f: Facility) -> int:
    """町の住める上限（傷みを見ない。画面に使う）。床そのもの（最低の広さで住める人数）。"""
    return floor_of(defs, f)


def housing_capacity(defs: Defs, f: Facility) -> int:
    """町に住める上限（傷んだ家は住める人が減る。回3）。"""
    return nominal_housing_capacity(defs, f) * f.economy.get(HOUSING_ROOM, FULL) // FULL


def floor_materials(defs: Defs, low: int, high: int) -> dict[str, int]:
    """床を low から high まで足すのに使う資材（1000 分の 1 単位）。段階ごとの資材（settlements.yaml
    の materials）を、その段階の床の幅（上限 − 下の段階の上限）に比例して割る。いちばん下の段階は
    low = 0 から（新しく建つ村）。端数は切り上げる。"""
    total: dict[str, int] = {}
    for name, start, end in level_bounds(defs):
        overlap = min(high, end) - max(low, start)
        if overlap <= 0:
            continue
        for good, qty in defs.settlements[name].get("materials", {}).items():
            total[good] = total.get(good, 0) + -(-qty * overlap // (end - start))
    return {good: qty for good, qty in total.items() if qty > 0}


def housing_materials(defs: Defs, floor: int) -> dict[str, int]:
    """床 floor を新しく建てるのに使った資材の合計（家の値打ちと手入れの量に使う）。"""
    return floor_materials(defs, 0, floor)


def set_floor(defs: Defs, f: Facility, floor: int) -> None:
    """町の延べ床を floor にし、建った段階をそれに合わせる（床が収まるいちばん下の段階）。"""
    f.ext[FLOOR] = floor
    f.ext["level"] = level_of_floor(defs, floor)


def new_housing(island: IslandState, kind: str, pos: tuple[int, int], level: str) -> Facility:
    """町（住宅地）を建てる（自動で建つので工事はない。資源は呼ぶ側が倉庫から使う）。"""
    home = Facility(
        id=island.next_facility_id(),
        kind=kind,
        x=pos[0],
        y=pos[1],
        owner=OWNER_STATE,
        built=True,
        ext={"level": level},
    )
    island.facilities.append(home)
    return home
