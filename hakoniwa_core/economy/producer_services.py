"""企業向けサービス（生産者サービス。W-341。設計書 17）。切り替え producer_services.enabled
（既定は切）。

オフィス街の事業所（producer_services.facility）が、技術者と一般の働き手を雇って企業向けのサービス
（producer_services.good。人月）を出し、施設が買います。ためておけず、島の外へ出ず、荷として運ばないので
運賃もかかりません。買わなくても施設は今までどおり動き、買えばその使い道の分だけ費用が減ります。

料金は競りでなく定価です（list_price）。1 人月の費用（ほとんどが人件費。economy/prices.py の
subsidized_floor）に、諸経費と利益（producer_services.markup）を上乗せします。費用は島の事業所の平均で、
技術者の賃金のうち島の相場より高い分は載せません（within_going_pay）。どの事業所も同じ料金で売り
（going_rate）、仕事が足りない月は、出した人月の割合で分け合います。売り手のいない島の値段は、今の平均の
賃金で新しい事業所が付ける定価（standing_quote）にします。事業所の賃金も島の相場に合わせます（賃金の段の
follows_average）。

使い道（1 つ目）は設備の保守です。施設の設備が 1 か月に傷む分（economy/equipment.py。今の残りに
比例する）のうち、専門の会社の点検・予定の部品交換・診断で防げる分を減らします。

- 手間: 設備が 1 か月に傷む値打ち（初めの値段で。設備の大きさの物差し）× upkeep.hours ÷ 初めの賃金。
  値段が動いても要る手間は変わりません。
- 効き目: 全部の手間を買うと、傷みが upkeep.saving の割合だけ減ります。効き目を upkeep.steps の数の
  段に等分し、段ごとの手間はその比です（後の段ほど手間がかかる。点検と給油 → 予定の交換 → 診断）。
- 払える値段: 段ごとに、浮く直し代（減る傷み × 直近の値段の平均 × 浮く割合 repair_share）÷ その段の
  手間。料金がこれより高い段は頼みません。直す採算の合わない民営の施設は、稼ぎで賄える割合
  （equipment.earned_share）まで、設備の値打ちを割り引きます。
- 払うお金: 国の施設の分は公共事業費、民営は仕入れの注文の後に残った預金から。お金の届かない分は
  注文せず、品切れにも数えません。民営の料金は毎月の経費なので、次の支払いの見込み（economy/start.py
  の next_payments）にも入れます（next_fee）。
- 足りない月に回す順（rank）: 計画経済の重点産業 → 手間の少ない段 → 施設の優先順位。人月も、国の公共
  事業費も、この順に回します。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import engineer_pay, equipment, is_seized, is_stopped, productivity
from hakoniwa_core.economy.prices import subsidized_floor
from hakoniwa_core.state import ACCOUNTING_SELF, OWNER_PRIVATE, Facility, IslandState
from hakoniwa_core.units import QUANTITY_SCALE, money_of, round_money

# island.scratch: 施設の番号 → このターンの保守。need（全部の手間）・asked（料金に見合う段の手間）・
# unpaid（お金が足りず頼めなかった手間。売り手のいない月は 0）・hours（買えた手間）・paid（払った
# 料金）。asked から unpaid と hours を引いた残りは、事業所の人月が足りなかった分。手間はどれも
# 1000 分の 1 人月
BOUGHT = "upkeep_bought"
# 施設の economy: 上の数に、share（減った傷みの割合。1000 分の 1）と spared（防いだ傷みの値打ち）を
# 足したもの（画面と AI の道具が読む）
UPKEEP = "upkeep"
# 施設の economy: 設備を直したい割合（1000 分の 1）の、直近 1 年の月ごとの列
LEVELS = "repair_levels"
PRIORITIES = 10  # 施設の優先順位（0〜9）の数


def enabled(config: GameConfig) -> bool:
    try:
        return bool(config.get("producer_services.enabled"))
    except KeyError:
        return False


def settings(config: GameConfig) -> Mapping[str, Any]:
    return config.get("producer_services")


def good_of(config: GameConfig) -> str | None:
    """企業向けサービスの財（切なら None）。"""
    return settings(config)["good"] if enabled(config) else None


def is_office(config: GameConfig, kind: str) -> bool:
    """企業向けサービスを出す事業所か（切なら偽）。"""
    return enabled(config) and kind == settings(config)["facility"]


# --- 定価 -------------------------------------------------------------------------


def list_price(config: GameConfig, cost: float) -> int:
    """定価（1 人月）: 1 人月の費用 cost ×（1 ＋ 諸経費と利益の上乗せ）。"""
    return max(1, round_money(cost * (1 + settings(config)["markup"])))


def going_rate(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> int | None:
    """島の料金: 人月を売りに出す事業所の 1 人月の費用を、出す量で平均した定価。どの事業所もこの
    値段で売る。出す事業所がなければ None。

    事業所ごとの費用に上乗せした値段を付けると、板寄せは安い順に売るので、賃金が 1% 高いだけの
    事業所が、仕事の減った分をみなかぶって倒れる。2 割の上乗せは、客が少しの値段の差では会社を
    替えない商売だから成り立つので、値段は相場にそろえ、費用の差は事業所の利益に出す。

    技術者の賃金は、相場までしか載せない（within_going_pay）。賃金は下がらないので、相場が下がった
    島の事業所は高いまま払い続ける。市場の値段で売るほかの施設なら、もうけが減り、差が大きければ
    閉じて入れ替わる。払った額をみな料金に載せると、事業所だけは高い料金で残り、仕事が来なくなる。"""
    good, prices = settings(config)["good"], island.economy.prices
    hours = cost = 0
    for f in island.facilities:
        if not is_office(config, f.kind) or not f.built or f.ext.get("occupied"):
            continue
        qty, wage = stock.total(f.stock, good), f.economy.get("wage", 0)
        office = within_going_pay(island, f)
        hours += qty
        cost += qty * subsidized_floor(island, defs, config, office, good, prices, wage, 0, turn)
    return list_price(config, cost / hours) if hours > 0 else None


# island.scratch: 事業所のほかの施設が、技術者の席に払った賃金の平均（賃金の段が入れる）
ENGINEER_WAGE_ELSEWHERE = "engineer_wage_elsewhere"


def elsewhere_pay(island: IslandState) -> int:
    """技術者の相場: 島のほかの施設が今払っている賃金の平均。技術者は一般の席にも就けるので、一般の
    平均の賃金より下げない。ほかに技術者の席に人を就けた施設がなければ 0。

    賃金の段が払った額（island.scratch）から数える。scratch はターンの初めに消えて世界にも残らない
    ので、賃金の段とその後の段（市場・参入）でだけ使う（前の段や画面から呼ぶと 0 になる）。"""
    pay = island.scratch.get(ENGINEER_WAGE_ELSEWHERE, 0)
    return max(pay, island.economy.average_wage) if pay else 0


def going_pay(island: IslandState) -> int:
    """新しい事業所が技術者を雇う賃金: 相場（elsewhere_pay）。技術者を雇うのが事業所だけの島では、
    今の事業所の平均。技術者の席に就いた人がいなければ 0（一般の賃金の決まった倍で雇う）。"""
    pay = elsewhere_pay(island) or island.scratch.get("engineer_wage", 0)
    return max(pay, island.economy.average_wage) if pay else 0


def within_going_pay(island: IslandState, office: Facility) -> Facility:
    """料金に載せる費用を数える時の事業所 office: 技術者の賃金を、相場（elsewhere_pay）までにする。
    技術者は一般の席にも就けるので、相場が事業所の一般の賃金より安い島では、一般の賃金までにする。

    相場より安く雇えている間は、払っている賃金のまま。相場そのもので数えると、相場が跳ねた月に、払う
    賃金は 1 か月の上限までしか上がらないのに料金だけが上がって、仕事が急に減る。相場のない島
    （技術者を雇う施設が事業所のほかにない）でも、払っている賃金のまま。"""
    pay = elsewhere_pay(island)
    top = max(pay, office.economy.get("wage", 0))
    if not pay or office.economy.get("engineer_wage", 0) <= top:
        return office
    return replace(office, economy={**office.economy, "engineer_wage": top})


def opening_pay(island: IslandState, defs: Defs, config: GameConfig, kind: str) -> int:
    """新しい事業所 kind が技術者を募集する賃金の見積もり: 相場（going_pay）。賃金の上限（LB-52）と
    FM-101 が両方入なら、実際の募集（賃金の段）と同じ、相場と目安の低い方。相場がなければ 0。"""
    pay = going_pay(island)
    if config.get("labor.engineer_pay_cap") and engineer_pay.entry_enabled(
        island, defs, config, kind
    ):
        pay = min(pay, engineer_pay.reference(island, config))
    return pay


def entry_pay(island: IslandState, defs: Defs, config: GameConfig, kind: str) -> int | None:
    """参入の原価に使う技術者の賃金（FM-101）。None なら従来の倍率。"""
    if not engineer_pay.entry_enabled(island, defs, config, kind):
        return None
    if is_office(config, kind):
        return opening_pay(island, defs, config, kind) or None
    return engineer_pay.reference(island, config) or None


def at_going_pay(
    island: IslandState, config: GameConfig, office: Facility, defs: Defs | None = None
) -> Facility:
    """事業所 office が、技術者を going_pay で雇うとした物（建てる前の見積もりと、技術者のいない
    事業所の募集に使う）。技術者の席に就いた人のいない島では、一般の賃金の決まった倍
    （labor.engineer_wage_ratio）で雇うとする。見積もり（defs あり）では opening_pay で雇うとし、
    ほかの施設にも FM-101 を当てる。"""
    if is_office(config, office.kind):
        pay = going_pay(island) if defs is None else opening_pay(island, defs, config, office.kind)
    elif defs is not None and engineer_pay.entry_enabled(island, defs, config, office.kind):
        pay = engineer_pay.reference(island, config)
    else:
        return office
    economy = {k: v for k, v in office.economy.items() if k != "engineer_wage"}
    if pay:
        economy["engineer_wage"] = pay
    return replace(office, economy=economy)


def quote(island: IslandState, defs: Defs, config: GameConfig, office: Facility, turn: int) -> int:
    """建てる前の事業所 office（productivity.probe）が、今の平均の賃金で付ける定価。"""
    good = settings(config)["good"]
    wage = island.economy.average_wage or config.get("labor.initial_wage")  # まだ賃金のない島
    office = at_going_pay(island, config, office, defs)
    office = replace(office, accounting=ACCOUNTING_SELF)  # 生産補助の対象に数える
    prices = island.economy.prices
    return list_price(
        config, subsidized_floor(island, defs, config, office, good, prices, wage, 0, turn)
    )


def standing_quote(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> int:
    """売り手のいない島の値段: 首都に建つ新しい事業所の定価。"""
    kind = settings(config)["facility"]
    recipe = fac.default_recipe(defs, kind)
    assert recipe is not None
    office = productivity.probe(island, defs, config, kind, recipe, island.capital)
    return quote(island, defs, config, office, turn)


def entry_prices(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    office: Facility,
    prices: dict[str, int],
    turn: int,
) -> dict[str, int]:
    """参入の見込みに使う値段。事業所は島の料金でしか売れず、建った後はその平均に自分の費用も入る
    ので、今の料金と新しい事業所の定価の安いほうで見る（高い見込みで建って、建ってから赤字になるのを
    防ぐ）。ほかの品の見込みは直近の値段の平均で見るが、定価は賃金を追って動く値段で月ごとの
    ぶれがなく、平均だと賃金の上がる島で今の賃金と釣り合わず、見込みが低く出るので、今の値段を使う。
    ほかの施設はそのまま。"""
    if not is_office(config, office.kind):
        return prices
    good = settings(config)["good"]
    top = quote(island, defs, config, office, turn)
    return {**prices, good: min(top, island.economy.prices.get(good, top))}


def signal_prices(config: GameConfig, prices: dict[str, int]) -> dict[str, int]:
    """参入の合図に使う値段（firms の _fill）。定価の財は除く: 定価は費用に上乗せした値段なので、
    足りないことを表さず、事業所が増えても下がらない。合図にすると、生産性の低い島では足りていても
    次の会社が建つ。事業所の合図は、買えなかった量だけで見る。"""
    good = good_of(config)
    return prices if good is None else {g: p for g, p in prices.items() if g != good}


# --- 設備の保守 -------------------------------------------------------------------


def rank(config: GameConfig, step: int, priority: int, favored: bool = False) -> int:
    """保守の注文を回す順（大きいほど先）: 計画経済の重点産業の施設（favored）→ 手間の少ない段
    （step は 0 から）→ 施設の優先順位（0〜9）。"""
    steps = len(settings(config)["upkeep"]["steps"])
    return PRIORITIES * (steps * (2 if favored else 1) - step) + priority


def note_level(config: GameConfig, f: Facility) -> None:
    """設備を直したい割合（equipment.level）を、直近 1 年の月ごとに残す。"""
    f.economy[LEVELS] = [*f.economy.get(LEVELS, []), equipment.level(config, f)][-YEAR:]


def has_upkeep(defs: Defs, config: GameConfig, f: Facility) -> bool:
    """保守の要る施設か（傷む設備を持つ施設。保守を売る事業所は除く）。"""
    return not is_office(config, f.kind) and equipment.has_equipment(defs, config, f)


def repair_share(defs: Defs, config: GameConfig, f: Facility, good: str) -> float:
    """今月の傷みを 1 減らすと浮く直し代の、今の値打ちの割合（0〜1）。

    直したい割合まで傷んでいれば、減らした分だけ今月の直しが浮く（1）。直したい割合より多く残って
    いる資材は、そこまで傷んでから買い足す。それまでの年数の間に、減らした分も同じ率で傷んで
    「直したい量 ÷ 今の残り」に縮み、浮くのが先になる分の利子も引く。直したい割合は、直近 1 年で一番
    高かった月で見る（操業は月ごとに上下するが、設備は一番動かす月に合わせて直して残る。その月の割合で
    見ると、同じ工場が保守を月ごとに頼んだりやめたりする）。新品まで直す機械はいつも 1。
    使う分だけそろえる機械（FM-104）はほかの設備と同じ。"""
    if fac.MACHINES_BY_USE not in f.ext and good in equipment.machine_goods(defs, f):
        return 1.0
    have = equipment.holdings(defs, f).get(good, 0)
    goal = max(f.economy.get(LEVELS) or [equipment.level(config, f)])
    need = fac.scale(equipment.kit_of(defs, f)[good], goal)
    monthly = equipment.wear_rate(config, good) / YEAR
    if have <= need or monthly <= 0:
        return 1.0
    if need <= 0:
        return 0.0
    left = need / have
    years = math.log(left) / math.log(1 - monthly) / YEAR
    return left * (1 + config.get("market.initial_prices.capital_rate")) ** -years


def upkeep_steps(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    base: Mapping[str, int],
    prices: Mapping[str, int],
    earned: float = 1.0,
) -> list[tuple[int, int]]:
    """施設 f の保守の段ごとの（手間（1000 分の 1 人月）, 払える一番高い値段）。手間の少ない段から。
    base は初めの値段（手間の物差し）、prices は設備の資材の直近の値段（浮く直し代）、earned は
    設備の値打ちのうち稼ぎで賄える割合（equipment.earned_share）。"""
    rules = settings(config)["upkeep"]
    worn = {
        g: q * equipment.wear_rate(config, g) / YEAR
        for g, q in equipment.holdings(defs, f).items()
        if q > 0
    }
    size = sum(base.get(g, 0) * q for g, q in worn.items()) / QUANTITY_SCALE
    worth = (
        earned
        * sum(prices.get(g, 0) * q * repair_share(defs, config, f, g) for g, q in worn.items())
        / QUANTITY_SCALE
    )
    hours = rules["hours"] * size / config.get("labor.initial_wage")
    weights = rules["steps"]
    out = []
    for w in weights:
        qty = round_money(hours * w / sum(weights) * QUANTITY_SCALE)
        limit = 0
        if qty > 0:
            limit = int(worth * rules["saving"] / len(weights) * QUANTITY_SCALE / qty)
        out.append((qty, limit))
    return out


def upkeep_effect(config: GameConfig, bought: int, need: int) -> float:
    """手間 need のうち bought を買ったときに防げる傷みの割合。手間の少ない段から数える。"""
    if bought <= 0 or need <= 0:
        return 0.0
    rules = settings(config)["upkeep"]
    weights = rules["steps"]
    left = min(1.0, bought / need) * sum(weights)
    done = 0.0
    for w in weights:
        take = min(left, w)
        done += take / w
        left -= take
    return rules["saving"] * done / len(weights)


def note_unpaid(island: IslandState, f: Facility, qty: int) -> None:
    """施設 f が、お金が足りず頼めなかった手間 qty を残す（画面に出す、買えなかったわけ）。"""
    island.scratch[BOUGHT][f.id]["unpaid"] += qty


def next_fee(island: IslandState, config: GameConfig, f: Facility) -> int:
    """民営の施設が次のターンに払う保守の料金の見込み: 前のターンに買った手間と、お金が足りず
    頼めなかった手間の料金（今の値段で）。国の施設の分は国が払うので 0。閉鎖に入った施設と
    差し押さえた施設は、もう頼まないので 0。"""
    note = f.economy.get(UPKEEP)
    if note is None or f.owner != OWNER_PRIVATE or not enabled(config):
        return 0
    if is_stopped(f) or is_seized(f):
        return 0
    price = island.economy.prices.get(settings(config)["good"], 0)
    return money_of(price, note["hours"] + note["unpaid"])


def record(island: IslandState, f: Facility, qty: int, amount: int) -> None:
    """施設 f が保守を qty 買い、amount 払った。"""
    entry = island.scratch[BOUGHT][f.id]
    entry["hours"] += qty
    entry["paid"] += amount


def care(island: IslandState, config: GameConfig, f: Facility) -> float:
    """このターンに施設 f が買った保守で防げる傷みの割合。"""
    entry = island.scratch.get(BOUGHT, {}).get(f.id)
    return 0.0 if entry is None else upkeep_effect(config, entry["hours"], entry["need"])


def close_turn(island: IslandState, config: GameConfig, worn: int, spared: int) -> None:
    """島の統計: 設備の保守で防いだ傷みの値打ち spared と、保守がなければ傷んだ分（傷んだ分 worn に
    防いだ分を足したもの）に対する割合。買った手間と料金（市場の段で足す）は、買わなかった月も 0 で
    残す。切なら何もしない。"""
    if not enabled(config):
        return
    stats = island.stats
    stats["upkeep.spared"] = spared
    stats["upkeep.share"] = round(spared / (worn + spared), 4) if spared > 0 else 0
    for name in ("upkeep.hours", "upkeep.paid", "producer_services.unused"):
        stats.setdefault(name, 0)


def note_result(island: IslandState, f: Facility, share: float, spared: int) -> None:
    """このターンの保守の結果を施設に残す。保守を見なかった施設（止まっている・切り替えが切）からは
    消す。"""
    entry = island.scratch.get(BOUGHT, {}).get(f.id)
    if entry is None:
        f.economy.pop(UPKEEP, None)
    else:
        f.economy[UPKEEP] = {**entry, "share": round(share * fac.FULL), "spared": spared}
