"""予算の目安（W-143）: 年の予算を決めるときの手がかり。

財政の画面の「予算と使った額」と、予算の命令の入力欄に出す。どの数字も今の島の状態から読むだけで、
計算には口を出さない（hakoniwa_core には触れない）。

項目ごとに出すもの:
- last_year: 去年（直近 12 ターン）に使った額の合計
- peak_year: いちばん使った月を 1 年続けた額（今までの最高の目安。直近 12 ターンの中で）
- limit: これより積んでも使い切れない額の目安（わかる項目だけ。None はわからない）
- note: limit の中身の説明

公共事業費（construction）の limit は、始めている国の工事の残りと、インフラの工事の列の残り、
インフラの維持（傷みを戻す分）と国の施設の設備の修理の 1 年分の合計。命令で新しい工事を足すと
増える。教育費（education）・医療費（health。PO-76）・治安費（security）の limit は、その予算で
賃金を払う国営の施設を全力で動かす 1 年の費用（標準の計画の教育費と同じ考え。余裕は足さない）。
住宅費（housing）の limit は、
命令の住宅の工事の残りの資材と、国の床の 1 年の手入れの合計。ほかの項目は去年の使った額だけ。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from django.db.models import Max, Sum
from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import engineer_pay, equipment, funds, standing
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.state import OWNER_STATE, Tile
from hakoniwa_core.units import money_of
from server.game import get_game
from server.web import display
from server.world import models as m

# 賃金を払う国営の施設を全力で動かす費用が上限の項目
STAFFED = ("education", "health", "security")


def _unit_price(prices: dict[str, int], good: str, band: float) -> int:
    """財 1 単位を買う値段の見込み（今の値段の上端まで）。"""
    return int(prices.get(good, 0) * band)


def _materials_cost(
    materials: dict[str, int], prices: dict[str, int], band: float, share: float = 1.0
) -> int:
    """資材（1000 分の 1 単位の量）の代金。share は残りの割合。"""
    return sum(
        money_of(_unit_price(prices, good, band), round(qty * share))
        for good, qty in materials.items()
    )


def _past(island: m.Island, items: list[str]) -> dict[str, list[float]]:
    """項目ごとに、直近 12 ターンに使った額（新しいターンから）。"""
    names = [f"spent.{item}" for item in items]
    out: dict[str, list[float]] = {item: [] for item in items}
    # 使わなかったターンの記録はないので、窓は項目の記録ではなく世界の今のターンから数える
    rows = m.StatRecord.objects.filter(
        island=island, name__in=names, turn__gt=island.world.turn - TURNS_PER_YEAR
    ).order_by("-turn")
    for name, value in rows.values_list("name", "value"):
        out[name.removeprefix("spent.")].append(value)
    return out


def _works_left(state, defs, prices, wage, band) -> int:
    """始めている国の施設の工事の残り（人手の賃金と、これから使う資材の代金）。"""
    total = 0
    for f in state.facilities:
        if f.built or f.owner != OWNER_STATE or f.kind not in defs.facilities:
            continue
        spec = defs.facilities[f.kind]["construction"]
        whole = fac.total_progress(defs, f)
        left = max(0, whole - f.progress)
        turns = left / fac.FULL
        total += round(turns * spec.get("labor", 0) * wage)
        total += _materials_cost(fac.materials_of(defs, f), prices, band, left / whole)
    return total


def works_month(state, kind: str | None = None) -> tuple[int, int]:
    """国の施設の工事を 1 ターン進めるのに要る額の見込み（人手の賃金と、資材の代金を工期で割った
    分）。kind を渡すと、その施設を新しく建てる分も足す。返すのは (今の工事の分, 新しい工事の分)。
    建てる確かめで、公共事業費（年の予算の月割り）に収まるかを見る（12-06 ChatGPT の画面の試し
    遊び: 工事が作業員を雇えず止まったが、確かめでは「足りない物はありません」だった）。"""
    game = get_game()
    defs, config = game.defs, game.config
    prices = dict(state.economy.prices)
    wage = state.economy.average_wage or config.get("labor.initial_wage")
    band = 1 + config.get("market.band")

    def pace(spec: dict[str, Any], materials: dict[str, int], turns: float) -> int:
        return round(spec.get("labor", 0) * wage) + round(
            _materials_cost(materials, prices, band) / max(1.0, turns)
        )

    now = 0
    for f in state.facilities:
        if f.built or f.owner != OWNER_STATE or f.kind not in defs.facilities:
            continue
        spec = defs.facilities[f.kind]["construction"]
        now += pace(spec, fac.materials_of(defs, f), fac.total_progress(defs, f) / fac.FULL)
    new = 0
    if kind in defs.facilities:
        spec = defs.facilities[kind]["construction"]
        new = pace(spec, spec.get("materials", {}), spec.get("turns", 1))
    return now, new


def _infra_costs(island: m.Island, state, defs, prices, wage, band) -> tuple[int, int]:
    """インフラの工事の列の残りと、維持（傷みを戻す分）の 1 年分。"""
    kinds = defs.infrastructure
    tiles = {
        (x, y): Tile(x, y, terrain="", infra=data)
        for x, y, data in island.tiles.values_list("x", "y", "infra")
        if data
    }

    def full_cost(kind: str) -> int:  # 整備度 0% から 100% にする費用
        spec = kinds[kind]
        return round(spec["labor"] * wage) + _materials_cost(spec["materials"], prices, band)

    queued = 0
    for kind, x, y in infra.queue(state):
        tile = tiles.get((x, y))
        if kind in kinds:
            level = infra.level(tile, kind) if tile else 0
            queued += round(full_cost(kind) * (infra.FULL - level) / infra.FULL)
    upkeep = 0.0
    for tile in tiles.values():
        for kind in tile.infra:
            if kind in kinds and infra.level(tile, kind) > 0:
                upkeep += kinds[kind]["wear"] * TURNS_PER_YEAR * full_cost(kind)
    return queued, round(upkeep)


def queued_year(item: str, year: int, queued: Iterable[tuple[Any, Any]]) -> int:
    """予算の項目 item の年の額: 命令の列（種類, 中身）の予算の命令のうち、最後に item を決める
    ものの額。なければ今の額 year。"""
    for kind, payload in queued:
        if kind == "set_budget" and isinstance(payload, Mapping) and item in payload:
            value = payload[item]
            year = int(value) if isinstance(value, int | float) else year
    return year


def staffed_year(state, item: str, new: str, count: int = 1) -> int:
    """予算の項目 item で賃金を払う国営の施設（工事中を含む）に、これから建てる施設 new を
    count か所足して、全力で動かす 1 年の費用。"""
    game = get_game()
    defs, config = game.defs, game.config
    prices = dict(state.economy.prices)
    wage = state.economy.average_wage or config.get("labor.initial_wage")
    band = 1 + config.get("market.band")
    pay = engineer_pay.public_pay(state, defs, config, wage)
    inputs = defs.facilities[new]["recipes"][fac.default_recipe(defs, new)]["inputs"]
    per_turn = fac.labor_cost(defs, config, new, wage, engineer_wage=pay)
    per_turn += _materials_cost(inputs, prices, band)
    added = per_turn * count * TURNS_PER_YEAR
    return _staffed_cost(state, defs, config, item, wage, prices, band) + added


def _staffed_cost(state, defs, config, item: str, wage: int, prices, band) -> int:
    """予算の項目 item で賃金を払う国営の施設（工事中を含む）を全力で動かす 1 年の費用。"""
    per_turn = 0
    for f in state.facilities:
        spec = defs.facilities.get(f.kind, {})
        if f.owner != OWNER_STATE or spec.get("budget") != item:
            continue
        pay = None
        if fac.engineers_needed(defs, f.kind):  # 病院。工事中なら、開いた月に付く賃金で見る
            pay = engineer_pay.outlook(state, defs, config, f, wage)
        per_turn += fac.labor_cost(defs, config, f.kind, wage, f, engineer_wage=pay)
        per_turn += _materials_cost(fac.recipe_of(defs, f)["inputs"], prices, band)
    return per_turn * TURNS_PER_YEAR


def _housing_costs(state, defs, config, prices, band) -> tuple[int, int]:
    """命令の住宅の工事の列の残り（資材の代金）と、国の床の手入れの 1 年分（W-190・W-202）。"""
    left = 0
    for work in pub.works_pending(state):
        home = state.facility_at(work["x"], work["y"])
        floor = fac.floor_of(defs, home) if home is not None else 0
        left += _materials_cost(fac.floor_materials(defs, floor, work["floor"]), prices, band)
    wear = config.get("housing.wear")
    upkeep = sum(
        _materials_cost(fac.housing_materials(defs, pub.floor_of(f)), prices, band)
        for f in state.facilities
        if f.ext.get(pub.PUBLIC)
    )
    return left, round(upkeep * wear)


def guide(island: m.Island) -> dict[str, dict[str, Any]]:
    """予算の項目ごとの目安（数は島の通貨の最小の単位）。"""
    game = get_game()
    defs, config = game.defs, game.config
    items = funds.budget_items(config)
    state = display.island_for_naming(island)
    prices = dict(state.economy.prices)
    wage = state.economy.average_wage or config.get("labor.initial_wage")
    band = 1 + config.get("market.band")
    past = _past(island, items)
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        months = past[item]
        out[item] = {
            "last_year": round(sum(months)),
            "peak_year": round(max(months, default=0) * TURNS_PER_YEAR),
            "limit": None,
            "note": "",
        }
    if not state.has_economy:
        return out
    annual = 0
    held = {
        r["good"]: r["quantity"]
        for r in island.stocks.filter(facility__isnull=True)
        .values("good")
        .annotate(quantity=Sum("quantity"))
    }
    for good, item in standing.settings(state).items():
        want = item["quantity"]
        if item["kind"] == "reserve":
            want = max(0, want - held.get(good, 0))
        if item["kind"] in ("buy", "reserve"):
            annual += money_of(item["limit"], want) * TURNS_PER_YEAR
    last = island.stats.aggregate(turn=Max("turn"))["turn"] or 0
    grain = (
        island.stats.filter(name="warehouse.food_refill", turn__gt=last - TURNS_PER_YEAR).aggregate(
            total=Sum("value")
        )["total"]
        or 0
    )
    out["warehouse"].update(standing_year=annual, food_refill_year=round(grain))
    works = _works_left(state, defs, prices, wage, band)
    queued, upkeep = _infra_costs(island, state, defs, prices, wage, band)
    repairs = round(
        sum(
            equipment.yearly_wear(defs, config, f.kind, prices)
            for f in state.facilities
            if f.owner == OWNER_STATE and equipment.has_equipment(defs, config, f)
        )
    )
    # 公共事業費で賃金と仕入れを払う公務の施設（探鉱隊。MI-68）を全力で動かす 1 年の費用
    explore = _staffed_cost(state, defs, config, "construction", wage, prices, band)
    out["construction"].update(
        limit=works + queued + upkeep + repairs + explore,
        works=works,
        queued=queued,
        upkeep=upkeep,
        repairs=repairs,
        exploration=explore,
        note=gettext(
            "進んでいる国の工事の残り＋インフラの工事の列の残り＋1年の維持と設備の修理＋探鉱隊の1年"
        ),
    )
    if pub.HOUSING in out:
        left, upkeep = _housing_costs(state, defs, config, prices, band)
        out[pub.HOUSING].update(
            limit=left + upkeep,
            housing_works=left,
            housing_upkeep=upkeep,
            note=gettext(
                "命令の住宅の工事の残り＋国の床の1年の手入れ（計画経済の町が育つ分は含みません）"
            ),
        )
    for item in STAFFED:
        if item in out:
            out[item].update(
                limit=_staffed_cost(state, defs, config, item, wage, prices, band),
                note=gettext("この予算で賃金を払う国営の施設を全力で動かす1年の費用"),
            )
    return out


def texts(g: dict[str, Any], currency: str) -> dict[str, str]:
    """画面に出す文（お金は通貨記号つき）。わからない上限は「—」。"""

    def money(value: int) -> str:
        return display.money_text(value, currency)

    out = {
        "last_year": money(g["last_year"]),
        "peak_year": money(g["peak_year"]),
        "limit": money(g["limit"]) if g["limit"] is not None else "—",
        "note": g["note"],
    }
    if "works" in g:
        out["parts"] = gettext(
            "国の施設の工事の残り {works}・インフラの工事の列の残り {queued}"
            "・インフラの維持（1年） {upkeep}・国の施設の設備の修理（1年） {repairs}"
        ).format(
            works=money(g["works"]),
            queued=money(g["queued"]),
            upkeep=money(g["upkeep"]),
            repairs=money(g["repairs"]),
        )
        if g.get("exploration"):
            out["parts"] += gettext("・探鉱隊（1年） {exploration}").format(
                exploration=money(g["exploration"])
            )
    if "housing_works" in g:
        out["parts"] = gettext(
            "命令の住宅の工事の残りの資材 {housing_works}・国の床の手入れ（1年） {housing_upkeep}"
        ).format(housing_works=money(g["housing_works"]), housing_upkeep=money(g["housing_upkeep"]))
    if "standing_year" in g:
        out["standing_year"] = money(g["standing_year"])
        out["food_refill_year"] = money(g["food_refill_year"])
        out["parts"] = gettext(
            "決まった買いと備蓄の1年の見込み {standing_year}"
            "・穀物の備蓄の買い足し（去年） {food_refill_year}"
        ).format(standing_year=out["standing_year"], food_refill_year=out["food_refill_year"])
    return out


def attach(policy: dict[str, Any], island: m.Island) -> dict[str, Any]:
    """政策（display.policy_view の答え）の予算の項目に、目安の文 guide を足す。"""
    currency = (island.names or {}).get("currency_symbol", "")
    guides = guide(island)
    for item, row in policy["budget"].items():
        row["guide"] = texts(guides[item], currency)
    return policy
