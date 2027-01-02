"""画面に出す文と数の組み立て。ルールの計算はせず、保存した値と定義データの表示名を使う。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import replace
from functools import reduce
from types import SimpleNamespace
from typing import Any, NamedTuple

from django.db.models import Q, Sum
from django.utils import timezone, translation
from django.utils.translation import gettext, gettext_lazy, gettext_noop, pgettext

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger, politics, stock, stops
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import (
    books,
    companies,
    dismissal,
    entity_of,
    equipment,
    facility_entity,
    family,
    funds,
    in_receivership,
    is_bank,
    is_contractor,
    is_private_site,
    is_seized,
    is_self_supporting,
    is_stopped,
    power_fuel,
    power_fuel_notice,
    receivership,
    recycling,
    retail,
    services,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.economy.prices import site_material_cost
from hakoniwa_core.log import format_log, format_turn
from hakoniwa_core.military import PRIVATE_LOGS
from hakoniwa_core.modules.banking import ENTRY as BANK_ENTRY
from hakoniwa_core.modules.bonds import CUT, UNDERWRITE
from hakoniwa_core.modules.failures import METHODS as RESOLUTION_METHODS
from hakoniwa_core.modules.population import dwelling_status, work_step_materials
from hakoniwa_core.modules.records import is_short, shortfall
from hakoniwa_core.naming import facility_name
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    Facility,
    IslandState,
    Policy,
)
from hakoniwa_core.state.serialize import build
from hakoniwa_core.trade import KEY as TRADE_KEY
from hakoniwa_core.trade import currency_labels, traders
from hakoniwa_core.units import (
    BASIS,
    MAX_NUMBER,
    from_milli,
    money_of,
    quantity_text,
    to_basis,
)
from server.economy.models import Account, FacilityBook, Loan, MarketRecord
from server.game import get_game
from server.letters.services import LETTER_LOG
from server.world import models as m
from server.world.repository import facility_from_row, island_from_row, load_island


def message(key: str, **args: Any) -> str:
    """定義データの文面（messages）を、今の言語で（UI-129）。"""
    game = get_game()
    return format_log(game.defs, key, args, defs_lang(game.defs), game.calendar)


def with_note(text: str, note: str) -> str:
    """文や名前の後ろに、かっこ書きを添える（かっこの形は言語ごと）。"""
    return gettext("{text}（{note}）").format(text=text, note=note)


def run_on(texts: Iterable[str]) -> str:
    """続けて読む文を並べる（日本語はそのまま続け、英語では間を空ける。空の文は飛ばす）。"""
    shown = [t for t in texts if t]
    return (
        reduce(lambda a, b: gettext("{first}{second}").format(first=a, second=b), shown)
        if shown
        else ""
    )


def quoted(text: str) -> str:
    """名前や題を、かぎかっこ（英語では引用符）に入れる。"""
    return gettext("「{text}」").format(text=text)


def sentences(parts: list[str]) -> str:
    """文を句点でつなぐ（終わりの句点は付けない。空の文は飛ばす）。"""
    shown = [p for p in parts if p]
    return (
        reduce(lambda a, b: gettext("{text}。{note}").format(text=a, note=b), shown)
        if shown
        else ""
    )


# 称号の文（ターンログ）。文に称号の名前 {title} を足して書く
TITLE_LOGS = {"title_gained", "title_lost", "title_lost_any"}


def title_name(industry: str) -> str:
    """産業の称号の名前（史実のあだ名。messages.yaml の title_name_<産業>）。なければ「〜の国」。"""
    key = f"title_name_{industry}"
    name = get_game().defs.name("messages", key, defs_lang(get_game().defs))
    return (
        gettext("{name}の国").format(
            name=get_game().defs.name("industries", industry, defs_lang(get_game().defs))
        )
        if name == key
        else name
    )


def defs_lang(defs) -> str:
    """定義データの表示名に使う今の言語（locale の置き場の名前。"ja"・"en"）。

    定義データの locale は言語コードの頭の部分で引く（"en-us" なら "en"）。
    locale の無い言語では日本語にする（Defs.name は無いキーを識別子のまま
    返すので、そのまま渡すと画面にキー名が出てしまう）。
    """
    lang = (translation.get_language() or "ja").split("-")[0]
    return lang if lang in defs.locales else "ja"


def turn_text(turn: int) -> str:
    """ある時点のターンを、世界の暦の日付で書く（「箱庭暦32年11月（ターン 383）」）。

    暦の文面は定義データの locale に言語別の書式があるので、今の言語で書く
    （英語では「箱庭暦, Year 32, Month 11 (Turn 383)」）。暦の名前そのものは
    世界のデータなので訳さない。
    """
    game = get_game()
    return format_turn(game.defs, turn, game.calendar, defs_lang(game.defs))


def turn_schedule(world) -> dict[str, Any]:
    """更新の予定（U07）: 一時停止・更新中・次の更新時刻と、サーバーの今の時刻・予定を過ぎたか・
    更新の間隔。画面（turn_schedule.html）・JSON API・MCP が同じ値を読む。"""
    now = timezone.now()
    nxt = world.next_turn_at
    state = "paused" if world.paused else "updating" if world.updating_since else "scheduled"
    if state == "scheduled" and nxt is None:
        state = "unscheduled"
    elif state == "scheduled" and now > nxt:
        state = "late"
    return {
        "state": state,
        "paused": world.paused,
        "updating_since": world.updating_since.isoformat() if world.updating_since else None,
        "next_turn_at": nxt.isoformat() if nxt else None,
        "server_now": now.isoformat(),
        "interval_minutes": get_game().config.get("turn.interval_minutes"),
    }


def calendar_settings() -> dict[str, Any]:
    """画面の JavaScript が日付を書くのに使う、世界の暦（hakoniwa_core/dates.py）とその文面。"""
    game = get_game()
    defs, calendar = game.defs, game.calendar
    lang = defs_lang(defs)
    return {
        "name": calendar.name,
        "first_year": calendar.first_year,
        "turns_per_year": TURNS_PER_YEAR,
        "date": defs.name("messages", "calendar_date", lang),
        "before": defs.name("messages", "calendar_before", lang),
        "with_turn": defs.name("messages", "calendar_turn", lang),
    }


def amount(milli: int, good: str) -> float:
    """財 good の 1000 分の 1 単位の量を、見せる量に（display_scale を掛け、小数第1位まで）。"""
    return round(get_game().defs.shown_amount(good, from_milli(milli)), 1)


def exact_amount(milli: int, good: str) -> float:
    """財 good の 1000 分の 1 単位の量を、丸めずに見せる量に（作り方の投入と産出・資材の表）。
    小数第1位に丸めると、小さな施設の少ない量が実際とずれる（回収業者の石油燃料 0.05 トンが倍の
    0.1 トンに、製鉄所がごくわずかに混ぜた鉄くずが 0.0 トンになる。ネオンの見回り #9957）。"""
    # 量の刻み（1000 分の 1）に display_scale を掛けた数は小数第 3 位まで。その先は計算の誤差
    return round(get_game().defs.shown_amount(good, from_milli(milli)), 3)


def shown(good: str, value: float) -> float:
    """財 good の量（1 単位で数えた数。統計の値など）を、見せる量に（小数第1位まで）。"""
    return round(get_game().defs.shown_amount(good, value), 1)


def price(good: str, value: float, *, rounded: bool = True) -> float:
    """財 good の 1 単位あたりの値段を、見せる単位 1 つあたりの値段に。"""
    defs = get_game().defs
    if rounded:
        return defs.shown_price(good, value)
    return _unit_value(value, defs.display_scale(good), is_price=True, to_game=False)


def price_text(good: str, value: float, currency: str = "") -> str:
    """財 good の 1 単位あたりの値段を、見せる単位 1 つあたりの値段の文に（安ければ小数も）。"""
    shown_price = price(good, value)
    if isinstance(shown_price, float) and not shown_price.is_integer():
        return f"{'-' if shown_price < 0 else ''}{currency_prefix(currency)}{abs(shown_price):,.1f}"
    return money_text(int(shown_price), currency)


def producible(resources: list[str], climate: str | None) -> list[str]:
    """島の地下資源と気候から作れる財（建設の欄の「原料は輸入が必要」の見分けと、国の要約の
    producible）。くずから作る鋼鉄と銅は、集まるくずの分しか作れないので数えない（鉱石のない島に、
    輸入が必要と出す）。回収業者の集めるくずは、島で手に入る物に数える（FM-88）。"""
    defs = get_game().defs
    made = fac.producible_goods(defs, resources, climate, recycled=False)
    return sorted(made | {good for good in defs.goods if recycling.collected(defs, good)})


def island_for_naming(row: m.Island) -> IslandState:
    """自動の施設名を作るのに要るところだけを持った島の状態（マスは読まない）。

    同じ種類の施設が同じ名前になるときは地名に番号を付ける（「オーパス第二銀行公社」）ので、施設の
    並びは読む（読まないと、どの施設も番号のない同じ名前になる）。
    """
    island = island_from_row(row)
    island.facilities = [facility_from_row(f) for f in row.facilities.order_by("number")]
    return island


def _firm_name(island: IslandState, defs: Any, f: Facility) -> str:
    """施設の属する企業の名前（回7。なければ ""）。"""
    number = f.economy.get(companies.FIRM)
    if number is None or companies.record(island, int(number)) is None:
        return ""
    return companies.display_name(island, defs, int(number))


def fuel_stock_info(f: Facility) -> list[dict[str, Any]]:
    """施設の燃料在庫と目標を、画面・JSON・要約で同じ形にする。"""
    game = get_game()
    out = []
    for row in power_fuel_notice.stock_status(game.defs, game.config, f):
        good = row["good"]
        # 中の量（1000 分の 1 単位の quantity・expected・target）は出さない。見せる量の amount と
        # 並ぶと、AI が 40 倍などに読み違えた（2026-12-06 ChatGPT の試し遊び No.5）
        out.append(
            {
                "good": good,
                "target_months": row["target_months"],
                "name": game.defs.name("goods", good, defs_lang(game.defs)),
                "amount": amount(row["quantity"], good),
                "expected_amount": amount(row["expected"], good),
                "target_amount": amount(row["target"], good),
                "unit": game.defs.unit_name(good, defs_lang(game.defs)),
                "months": round(row["months"], 1) if row["months"] is not None else None,
            }
        )
    return out


def fuel_reserves(
    island: m.Island, mine: bool = True, viewer: int | None = None
) -> list[dict[str, Any]]:
    """見える火力発電所の燃料。民営と国営の両方を同じ表示で出す。"""
    game = get_game()
    state = island_for_naming(island)
    rows = []
    for row in island.facilities.filter(built=True).order_by("number"):
        f = facility_from_row(row)
        if (
            f.kind not in game.defs.facilities
            or not power_fuel.is_thermal(game.defs, f)
            or not sees_facility(row, mine, viewer)
        ):
            continue
        stored = row.stocks.values("good").annotate(qty=Sum("quantity"))
        f.stock = {good: [[0, qty]] for good, qty in stored.values_list("good", "qty")}
        rows.append(
            {
                "number": f.id,
                "name": facility_name(game.defs, game.config, state, f),
                "x": f.x,
                "y": f.y,
                "fuels": fuel_stock_info(f),
            }
        )
    return rows


def product_of(defs: Any, kind: str, recipe: str | None) -> str:
    """作る物が方式で変わる施設（農場・鉱山など）の、作り方 recipe で作る物の名前（W-262）。
    方式を変えても作る物が同じ施設（食品工場など）や、作り方の分からない施設は ""。"""
    recipes = defs.facilities.get(kind, {}).get("recipes", {})
    if recipe not in recipes:
        return ""
    outputs = {tuple(sorted(r.get("outputs", {}))) for r in recipes.values()}
    if len(outputs) < 2:
        return ""
    return gettext("・").join(
        defs.name("goods", g, defs_lang(defs)) for g in recipes[recipe].get("outputs", {})
    )


def kind_label(defs: Any, kind: str, recipe: str | None = None) -> str:
    """施設の種類の表示名に、方式で変わる作る物を添えた名前（「農場（穀物）」「鉱山（銅鉱石）」。
    W-262、掲示板 #25 の 21 番）。作る物が変わらない施設は種類の名前だけ。"""
    name = defs.name("facilities", kind, defs_lang(defs))
    product = product_of(defs, kind, recipe)
    return with_note(name, product) if product else name


def facility_label(f: Facility) -> str:
    """施設 f の種類の表示名（作る物を添える。kind_label）。"""
    return kind_label(get_game().defs, f.kind, f.recipe)


def size_share(f: Facility) -> int | float | None:
    """小さく建てた施設（FM-85）とその工事の大きさ: 全力の 1 つ分に対する %（12.5・25 など。ログと
    同じ数）。ふつうの施設は None。"""
    if fac.PART not in (f.ext or {}) or fac.GRADE_TO in f.ext:
        return None
    return fac.percent(fac.size_of(f) * fac.part_of(f))


def size_label(f: Facility) -> str:
    """施設の大きさの短い文（施設の一覧と AI の地図）: 建て増した施設は規模、小さく建てた施設
    （FM-85）は全力の何 % か（その建て増しの工事は足す分）。ふつうの大きさ（規模 1）は空。"""
    share = size_share(f)
    if share is None:
        size = fac.size_of(f)
        return gettext("規模 {size}").format(size=size) if size > 1 else ""
    if fac.expansion_of(f) is not None:
        return gettext("全力の {share}% 分").format(share=share)
    return gettext("全力の {share}% の大きさ").format(share=share)


def size_text(island: IslandState, f: Facility) -> str:
    """マスの欄と施設のページの「規模」の行の文（段6 A3・FM-85）。ふつうの大きさ（規模 1）で、
    建て増しの工事もなければ空（行を出さない）。"""
    size, share, works = fac.size_of(f), size_share(f), fac.pending_expansions(island, f)
    if share is None:
        if not works:
            return str(size) if size > 1 else ""
        return gettext("{size}（建て増しの工事 {count} 件）").format(size=size, count=works)
    if fac.expansion_of(f) is not None:
        return gettext("全力の {share}% 分（小さく建てた施設の建て増しの工事）").format(share=share)
    if works:
        return gettext("全力の {share}% の大きさ（建て増しの工事 {count} 件）").format(
            share=share, count=works
        )
    if share >= 100:  # 全力の 1 つ分に届いていれば「小さな施設」とは書かない
        return size_label(f)
    if f.owner == OWNER_PRIVATE:
        return gettext(
            "全力の {share}% の大きさ（島の買いたい量に合わせた小さな施設で、"
            "売れ行きを見て大きくなります）"
        ).format(share=share)
    return gettext("全力の {share}% の大きさ（小さく建てた施設）").format(share=share)


def crew_needed(defs: Any, f: Facility) -> int:
    """施設 f が全力で動くのに要る人数。工事中は、雇いたい建設労働者の数（雇用の段の数え方と同じく、
    施設の大きさ・造成・その場で作る資材・高くつく建て増し・クレーンの工事の人手を入れる）。
    商業・サービス業は、決まった人数がないので雇う人数の目安（回4）。運送会社と海運会社は、運ぶ荷に
    合わせて雇うので 0。"""
    if not f.built:
        return fac.construction_labor(defs, f)
    return fac.workers_of(defs, f) or int(f.economy.get(services.SEATS, 0))


def facility_info(row: m.Facility, island: IslandState, mine: bool = False) -> dict[str, Any]:
    """マスの欄の施設。だれにでも見える姿（種類・人手・稼働率・状態・在庫・補助金・閉鎖と差し押さえ）
    と、持ち主にだけ帳簿・借入・銀行の帳簿と、命令の入力に使う値（mine のとき）。"""
    game = get_game()
    defs, config = game.defs, game.config
    f: Facility = facility_from_row(row)
    fdef = defs.facilities.get(f.kind, {})
    info: dict[str, Any] = {
        "number": f.id,
        "kind": f.kind,
        "kind_name": kind_label(defs, f.kind, f.recipe),
        "name": facility_name(defs, config, island, f) if fdef else f.kind,
        "custom_name": f.name,
        "owner": f.owner,
        "owner_name": message(f"owner_{f.owner}"),
        "accounting_name": message(f"accounting_{f.accounting}"),
        "firm_name": _firm_name(island, defs, f),
        "built": f.built,
        "workers": f.workers,
        "operating_rate": f.operating_rate / fac.FULL,
        "size": fac.size_of(f),  # 規模（段6 A3。建て増した数 + 1）
        "size_text": size_text(island, f),  # 「規模」の行の文（UI-125）
        "expanding": fac.pending_expansions(island, f),
        "works": pending_works(defs, island, f),
        "works_label": message("works_label"),
        "priority": fac.priority_of(defs, config, f) if fdef else None,
        "priority_hint": priority_hint(island),
        "priority_changed": f.priority is not None,
        "status": f.status,
        "status_text": status_text(f),
        "stock": [
            {
                "good": good,
                "name": defs.name("goods", good, defs_lang(defs)),
                "amount": amount(qty, good),
                "unit": defs.unit_name(good, defs_lang(defs)),
            }
            for good, qty in row.stocks.values("good")
            .annotate(qty=Sum("quantity"))
            .order_by("good")
            .values_list("good", "qty")
        ],
    }
    share = size_share(f)  # 小さく建てた施設（FM-85）。段階工事の機械の割合は除く
    if share is not None:
        info["share"] = share
    if not fdef:
        return info
    if power_fuel.is_thermal(defs, f):
        stored = row.stocks.values("good").annotate(qty=Sum("quantity"))
        f.stock = {good: [[0, qty]] for good, qty in stored.values_list("good", "qty")}
        info["fuel_reserves"] = fuel_stock_info(f)
    if mine:
        info["hint"] = run_on((own_power_hint(f), recipe_hint(island, f), str(status_hint(f))))
        # どちらも display を使うので、ここで読み込む
        from server.web import slowdown, urban_mine

        mined = urban_mine.stock(island, f)  # 回収業者: 都市鉱山の量と見込み（UI-122）
        if mined:
            info["urban_mine"] = mined

        # 生産調整中・生産停止中のわけと打てる手（W-250）。打てる手は、わけに合わせたものにする
        # 市場の記録を読むのは、わけを出す施設のときだけ（ほかの施設の窓を重くしない）
        why = (
            slowdown.explain(slowdown.Facts(row.island, island), f) if slowdown.applies(f) else None
        )
        if why is not None:
            info["slowdown"] = why
            info["hint"] = why["hint"] or info["hint"]
    from server.web import monuments  # 記念碑の碑文は display を使うので、ここで読み込む

    note = monuments.detail(row.island, row)  # 記念碑なら、碑文と自作の絵
    if note is not None:
        info["monument"] = note
    recipes = fdef["recipes"]
    steps = fac.grade_steps(defs, f.kind)
    if steps:  # 農場の段階（W-190。FM-50）: 今の段階と、次に上げる工事・機械の残り
        grade = fac.grade_of(f)
        info["grade_name"] = message(fac.grade_name(defs, f.kind, grade))
        # 小さく建てた施設は、全力の 1 つ分に育つまで段階を上げられない（わけは expand_info）
        if grade < len(steps) and share is None:
            info["grade_next"] = {
                "name": message(fac.grade_name(defs, f.kind, grade + 1)),
                "materials": goods_list(steps[grade]["materials"]),
                "turns": steps[grade]["turns"],
            }
        if any(step["machines"] for step in steps[:grade]):
            info["machines"] = round(fac.machine_ratio(f) / fac.FULL, 3)
            info["machines_by_use"] = fac.MACHINES_BY_USE in f.ext
    if len(recipes) > 1:
        info["recipe"] = f.recipe
        info["recipe_name"] = defs.recipe_name(f.kind, f.recipe, defs_lang(defs))
    if f.kind == fac.housing_kind(config):
        level = f.ext.get("level") or defs.settlement_levels()[0]
        info["level"] = level
        info["level_name"] = defs.name("settlements", level, defs_lang(defs))
        info["capacity"] = fac.nominal_housing_capacity(defs, f)  # 床（最低の広さで住める人数）
        # 住まいの広さ（W-201）: 床と、住む人の1人あたりの広さ・望む広さ（㎡）
        spec = config.get("housing.space")
        pos = fac.position(f)
        full = island if island.tiles and island.tiles[0] is not None else load_island(row.island)
        here = dwelling_status(defs, config, full, {pos: f}).get(pos)
        population = full.tile(*pos).population
        info["floor_m2"] = info["capacity"] * spec["min"]
        # 国の床と命令の工事（W-190・W-202）
        info["public_floor"] = pub.floor_of(f)
        work = next((w for w in pub.works_pending(island) if (w["x"], w["y"]) == pos), None)
        if work is not None:
            info["housing_work"] = work["floor"]
            info["housing_work_materials"] = housing_work_materials(island, f, work)
            why = housing_work_why(island, f, work)
            if why:
                info["housing_work_why"] = why
        if here is not None and population > 0 and here.want > 0:
            info["space"] = round(here.floor / population, 1)
            info["space_wanted"] = round(here.want / population, 1)
        # 町の商店（回7）: 入っている数と、町の段階で入る数
        info["shops"] = fac.shops_at(island, fac.position(f))
        info["shop_slots"] = fac.shop_slots(defs, f, full)
        # 強制移住（W-286）: 住める数（傷みを見た上限）を超えて住む人と、体制が命令を許すか
        from hakoniwa_core.modules.population import relocation

        info["crowded"] = max(0, population - fac.housing_capacity(defs, f))
        info["relocate"] = relocation.allowed(full, defs)
        # 補償つきの立ち退き（W-287）: 人の住む町を壊すのに立ち退きの命令が要るか（切り替えが入）
        from hakoniwa_core.modules.population import eviction

        info["evict"] = eviction.needs_eviction(full, defs, config, pos)
        levels = defs.settlement_levels()
        if levels.index(level) + 1 < len(levels):
            following = levels[levels.index(level) + 1]
            info["next_level_name"] = defs.name("settlements", following, defs_lang(defs))
            info["next_materials"] = goods_list(defs.settlements[following].get("materials", {}))
        return info
    if mine:  # 同じマスに同じ施設を建てる命令（建て増し・農場の段階の工事）の入力欄に使う値
        expand = expand_info(defs, island, f)
        if expand is not None:
            info["expand"] = expand
        crane = crane_info(defs, island, f)
        if crane is not None:
            info["crane"] = crane
    # 会計方式の変更の命令を出せる施設には、変えた先を添える（マスの欄はそのときだけ入力欄を出す）
    target = accounting_target(island, f) if mine else None
    if target is not None:
        info["accounting_target"] = target
        info["accounting_target_name"] = message(f"accounting_{target}")
    if f.economy.get("wage"):
        info["wage"] = f.economy["wage"]
    if f.built and is_contractor(config, f):
        info["contract"] = contract_info(island, f)
    info.update(engineers_info(f, fdef))
    info.update(equipment_info(defs, config, f))
    if mine:
        repair = equipment_repair(defs, config, f)
        if repair is not None:
            info["equipment_repair"] = repair
    if fdef.get("education"):
        info["education"] = education_text(fdef["education"], fac.size_of(f))
    if mine and f.built and len(recipes) > 1:
        # 生産方式の切り替え（フェーズ3-2。国営の施設だけ。次の市場の段で切り替わる）
        choices = recipe_choices(island, f)
        if choices:
            info["recipe_choices"] = choices
        pending = f.ext.get(fac.RECIPE_NEXT)
        if pending in recipes:
            info["recipe_next_name"] = defs.recipe_name(f.kind, pending, defs_lang(defs))
    info["workers_needed"] = crew_needed(defs, f)
    if f.built and not info["workers_needed"]:
        info["operating_rate"] = None  # 運送会社・海運会社: 運ぶ荷に合わせて雇い、全力がない
    if f.built:
        # 投入と産出は今の作り方で。畑を作り替えている途中なら、収穫している畑を混ぜた作り方（前の
        # 作物の畑の分も含む。蒔いて育っている畑は何も出さない）と、畑の内訳（Codex の試し遊び）
        recipe = fac.recipe_of(defs, f) if f.recipe in recipes else {}
        info["inputs"] = goods_list(recipe.get("inputs", {}))
        info["outputs"] = goods_list(recipe.get("outputs", {}))
        info.update(mixing_info(defs, f))
        if fac.FIELDS in f.economy:
            info["transition"] = crop_transition(f)
    else:
        if f.ext.get(fac.SITE_WORK):
            info["site_work"] = True  # 工業団地の外の空き地を造成して建てている（FM-61）
        # 工事全体のうち進んだ割合（progress は 1000 で1ターン分）
        total = fac.total_progress(defs, f)
        info["progress"] = f.progress / total
        info["turns"] = -(-total // fac.FULL)
        if f.ext.get("repair"):
            info["repair"] = True  # 暴動で壊れて直している（フェーズ3-4）
        info["materials"] = goods_list(fac.materials_of(defs, f))  # 段階の工事は、その段階の資材
        if mine and "material_estimate" in f.ext and not f.ext.get("repair"):
            info["material_estimate"] = f.ext["material_estimate"]
            stored = (
                row.stocks.values("good").annotate(qty=Sum("quantity")).values_list("good", "qty")
            )
            f.stock = {good: [[0, qty]] for good, qty in stored}
            info["remaining_material_cost"] = site_material_cost(
                island, defs, config, f, remaining=True
            )
    if f.ext.get("halted_until") is not None:
        info["halted_until"] = f.ext["halted_until"]
    if fac.is_paused(f):  # 国の休止（FM-102）
        info["paused"] = paused_info(f)
    if mine:
        pause = pause_info(island, f, row.island)
        if pause is not None:
            info["pause"] = pause
    if is_private_site(f):
        info["private_site"] = True  # 民間の資本が自分のお金で建てている
    if f.built:
        currency = (island.names or {}).get("currency_symbol", "")
        if mine:  # 施設の帳簿は持ち主だけ（帳簿の API と施設の画面と同じ）
            info["books"] = facility_books(row, f, currency)
            # 企業向けサービス（設計書 17）は display を使うので、ここで読み込む
            from server.web import producer_services

            info.update(producer_services.facility_info(island, f, currency))
        if island.has_economy:
            info.update(facility_finance(row, f, island, currency, mine))
    return info


def contract_info(island: IslandState, f: Facility) -> dict[str, Any]:
    """土木業者（W-270）の欄: このターンに受けた工事（維持・新しい工事）・届けた工事・全力（直営の
    作業員の人数に直した単位）・単価と予定価格（工事 1 単位）・国庫直轄か。"""
    from hakoniwa_core.modules.infrastructure import contracts, machines

    game = get_game()
    defs, config = game.defs, game.config
    orders = f.economy.get(contracts.ORDERS, [0, 0])
    out: dict[str, Any] = {
        "upkeep": round(orders[contracts.UPKEEP] / 1000, 1),
        "build": round(orders[contracts.BUILD] / 1000, 1),
        "delivered": round(f.economy.get(contracts.DELIVERED, 0) / 1000, 1),
        "full": round(contracts.full(defs, config, f) / 1000, 1),
        "treasury": contracts.treasury(f),
        "machines": round(machines.owned(f) / machines.MILLI, 2),
        "machines_working": round(f.economy.get(machines.WORKING, 0) / machines.MILLI, 2),
    }
    if not contracts.treasury(f) and island.has_economy:
        out["price"] = contracts.price_of(island, config, f)
        out["ceiling"] = contracts.ceiling(island, config)
    return out


def pending_works(defs, island: IslandState, f: Facility) -> list[str]:
    """施設 f の建て増し・クレーンの工事の進み（あと何ターンと、今の状態。公開世界 #31/21）。"""
    out = []
    for w in island.facilities:
        if w.ext.get(fac.EXPANDS) != f.id or w.built:
            continue
        work = message("work_crane" if w.ext.get(fac.CRANE) else "work_expand")
        left = max(0, fac.total_progress(defs, w) - w.progress)
        turns = -(-left // fac.FULL)
        out.append(message("work_progress", work=work, turns=turns, status=status_text(w)))
    return out


def crane_info(defs, island: IslandState, f: Facility) -> dict[str, Any] | None:
    """港の荷役のクレーンを入れる工事の欄（資材・工期・できないわけ）。入っていれば installed。"""
    spec = defs.facilities[f.kind].get("crane")
    if spec is None:
        return None
    if f.ext.get(fac.CRANE):
        return {"installed": True, "note": message("crane_note")}
    problem = fac.crane_problem(defs, island, f.x, f.y)
    return {
        "installed": False,
        "facility": f.kind,
        "materials": goods_list(spec["materials"]),
        "turns": spec["turns"],
        "problem": message(problem[0], **problem[1]) if problem is not None else "",
        "label": message("crane_label"),
        "button": message("crane_button"),
    }


def expand_info(defs, island: IslandState, f: Facility) -> dict[str, Any] | None:
    """同じマスに同じ施設を建てる命令（build）で始まる工事: 農場なら次の段階への工事（W-190）、
    ほかは規模を 1 つ上げる建て増し（段6 A3）。建て増せない種類と、いちばん上の段階の農場は None。
    今は命令が通らないとき（民営・工事中・規模の上限など）は problem にわけの文を入れる。"""
    steps = fac.grade_steps(defs, f.kind)
    # 小さく建てた施設（FM-85）は、命令では規模も段階も上げられない（わけは problem に出る）
    small = size_share(f) is not None
    if steps and not small:
        grade = fac.grade_of(f)
        if grade >= len(steps):
            return None
        step = steps[grade]
        label = message("expand_grade", grade=message(fac.grade_name(defs, f.kind, grade + 1)))
        materials, turns = step["materials"], step["turns"]
    else:
        limit = fac.size_limit(defs, f)
        if limit <= 1 and not steps:
            return None
        construction = defs.facilities[f.kind]["construction"]
        if small:
            label = message("work_expand")
        else:
            label = message("expand_size", size=fac.size_of(f) + 1, max=limit)
        materials, turns = construction.get("materials", {}), construction["turns"]
        size = fac.size_of(f) + fac.pending_expansions(island, f)
        factor = fac.expansion_factor(defs, f.kind, size)
        if factor != 1:
            materials = {g: round(q * factor) for g, q in materials.items()}
    problem = fac.expansion_problem(defs, island, f)
    return {
        "facility": f.kind,
        "label": label,
        "materials": goods_list(materials),
        "turns": turns,
        "problem": message(problem[0], **problem[1]) if problem is not None else "",
    }


def crop_transition(f: Facility) -> dict[str, Any]:
    """畑を作り替えている途中の農場の畑の内訳: 前の作物の畑（割合・要る原料・取れる物）、蒔いて
    育てている畑（割合・収穫の始まるターン）と、作り替えが済む見込みのターン（蒔いた畑の最後の収穫。
    これから蒔く分は含まない）。"""
    defs = get_game().defs
    recipes = defs.facilities[f.kind]["recipes"]
    fields = [
        {
            "recipe": name,
            "recipe_name": defs.recipe_name(f.kind, name, defs_lang(defs)),
            "share": share / fac.FULL,
            "inputs": goods_list(recipes[name].get("inputs", {})),
            "outputs": goods_list(recipes[name].get("outputs", {})),
        }
        for name, share in sorted(f.economy[fac.FIELDS].items())
        if name != f.recipe and share > 0
    ]
    sown = [
        {
            "recipe_name": defs.recipe_name(f.kind, name, defs_lang(defs)),
            "share": share / fac.FULL,
            "ready_turn": turn,
            "ready_date": turn_text(turn),
        }
        for name, share, turn in sorted(f.economy.get(fac.SOWN, []), key=lambda row: row[2])
    ]
    parts = [
        gettext("{recipe_name}の畑 {share_pct}%").format(
            recipe_name=x["recipe_name"], share_pct=f"{x['share'] * 100:.0f}"
        )
        + (
            gettext("（{join}が要る）").format(
                join=gettext("・").join(g["name"] for g in x["inputs"])
            )
            if x["inputs"]
            else ""
        )
        for x in fields
    ]
    parts += [
        gettext("蒔いた{recipe_name} {share_pct}%（{ready_date}から収穫）").format(
            recipe_name=x["recipe_name"],
            share_pct=f"{x['share'] * 100:.0f}",
            ready_date=x["ready_date"],
        )
        for x in sown
    ]
    return {
        "fields": fields,
        "sown": sown,
        "ready_turn": max((x["ready_turn"] for x in sown), default=None),
        "text": gettext("作り替えの途中: ") + gettext("、").join(parts)
        if parts
        else gettext("作り替えの途中"),
    }


def equipment_info(defs: Any, config: Any, f: Facility) -> dict[str, Any]:
    """施設の設備の割合（回6。傷んだ分は作れない。1 が新品）。設備を持たない施設は出さない。"""
    if not equipment.has_equipment(defs, config, f):
        return {}
    return {"equipment": round(equipment.condition(f) / fac.FULL, 3)}


def equipment_repair(defs: Any, config: Any, f: Facility) -> dict[str, Any] | None:
    """傷んだ設備を直すのに要る資材（UI-124。持ち主だけに出す）。新品の設備と、設備を持たない施設は
    None。

    now は次の更新の市場で買おうとする分、full は新品まで直す分、goal は直したい割合（操業目標に
    1 割を足した割合。農場の機械だけは新品まで直す）。直し始めるほど傷んでいない施設と、差し押さえ
    中・閉鎖中（直さない）の施設では now は空。text は画面に出す文。"""
    if not equipment.has_equipment(defs, config, f):
        return None
    full = _materials(equipment.shortfall(defs, f))
    if not full:
        return None
    resting = is_stopped(f) or is_seized(f)
    now: list[dict[str, Any]] = []
    if not resting and equipment.needs_repair(defs, config, f):
        now = _materials(equipment.wants(defs, config, f))
    goal = equipment.level(config, f) / fac.FULL
    words = {
        key: gettext("、").join(
            f"{m['name']} {quantity_text(m['amount'])} {m['unit']}".rstrip() for m in rows
        )
        for key, rows in (("now", now), ("full", full))
    }
    if resting:
        text = gettext("新品まで直すのに {full}（差し押さえ中・閉鎖中の施設は直しません）")
    elif not now:
        text = gettext(
            "新品まで直すのに {full}（今の操業目標では、設備が {goal}% を下回ってから直します）"
        )
    elif words["now"] == words["full"]:  # 画面に出す桁で同じなら、同じ量を 2 度並べない
        text = "{full}"
    else:
        text = gettext("{now}（今の操業目標に合わせて直す分）。新品まで直すなら {full}")
    return {
        "now": now,
        "full": full,
        "goal": round(goal, 3),
        "text": text.format(goal=f"{goal * 100:.0f}", **words),
    }


def _materials(amounts: dict[str, int]) -> list[dict[str, Any]]:
    """要る資材（0 の物は除く）の並び。小さな量も丸めない（goods_list）。"""
    return goods_list({g: q for g, q in amounts.items() if q > 0})


def mixing_info(defs: Any, f: Facility) -> dict[str, Any]:
    """原料に混ぜられる物（製鉄所の鉄くず。FM-88）を混ぜて作っている施設の、その文。投入にその品が
    加わり、ふだんの原料と要る従業者が減るわけ（ネオンの見回り #9957）。混ぜていなければ空。"""
    charge = fac.charge_of(defs, f.kind)
    mixed = f.economy.get(fac.CHARGE_SHARE, 0)
    if charge is None or mixed <= 0:
        return {}
    text = gettext(
        "{good}（作る量の {pct}% をこれで作り、その分、{replaced}と働き手が少なくて済みます）"
    ).format(
        good=_goods_names([charge["good"]]),
        pct=quantity_text(charge["share"] * mixed * 100 / fac.FULL**2),
        replaced=_goods_names(charge["replaces"]),
    )
    return {"mixing": {"label": gettext("混ぜている原料"), "text": text}}


def engineers_info(f: Facility, fdef: Any) -> dict[str, Any]:
    """施設の技術者（フェーズ2-3）: 全力で動くのに要る数・雇えた数・技術者の席・賃金。

    技術者の要らない施設では、一般の仕事に回った技術者がいるときだけ出す。
    """
    out: dict[str, Any] = {}
    # 規模（段6 A3）と、小さく建てた大きさ（FM-85）の分（core の engineers_of と同じ数え方）
    needed = fac.scaled(f, fdef.get("staff", {}).get(fac.ENGINEER, 0))
    if needed:
        out["engineers_needed"] = needed
        out["engineers"] = f.economy.get("engineers", 0)
        out["engineers_wanted"] = f.economy.get("engineers_wanted", 0)
        if f.economy.get("engineer_wage"):
            out["engineer_wage"] = f.economy["engineer_wage"]
    if f.economy.get("engineers_general"):
        out["engineers_general"] = f.economy["engineers_general"]
    return out


def education_text(spec: Any, size: int = 1) -> str:
    """学校と大学の働き（定義の education）の文。稼働率を掛ける前の数（規模 size の分。段6 A3）。"""
    parts = []
    if spec.get("capacity"):
        parts.append(
            gettext("子どもの定員 {capacity} 人").format(capacity=f"{spec['capacity'] * size:,}")
        )
    if spec.get("engineers"):
        parts.append(
            gettext("1ターンに技術者を {engineers} 人育てる").format(
                engineers=f"{spec['engineers'] * size:,}"
            )
        )
    return gettext("・").join(parts)


def infra_view(infra_value: dict[str, Any], queue: list[list[Any]], x: int, y: int) -> dict:
    """マスのインフラ（フェーズ2-3）: 種類ごとの整備度と維持の目標（%）、並んでいる工事。

    infra_value はマスの infra の欄、queue は島の工事の列（[種類, x, y] の並び）。
    """
    defs = get_game().defs
    tile = _InfraTile(infra_value or {})
    levels = []
    for kind in defs.infrastructure:
        level, target = infra.level(tile, kind), infra.keep(tile, kind)
        if level or target:
            levels.append(
                {
                    "kind": kind,
                    "name": defs.name("infrastructure", kind, defs_lang(defs)),
                    "level": round(level * 100 / infra.FULL, 1),
                    "keep": round(target * 100 / infra.FULL, 1),
                }
            )
    works = [
        {
            "kind": kind,
            "name": defs.name("infrastructure", kind, defs_lang(defs)),
            "position": i + 1,
        }
        for i, (kind, qx, qy) in enumerate(queue)
        if (qx, qy) == (x, y)
    ]
    return {"infra": levels, "works": works, "power_line": infra.carries_power(defs, tile)}


class _InfraTile:
    """インフラの読み書きの関数（hakoniwa_core.infra）に渡す、infra の欄だけを持ったマス。"""

    def __init__(self, value: dict[str, Any]) -> None:
        self.infra = value


def carries_power(infra_value: dict[str, Any]) -> bool:
    """マスの infra の欄が送電網として電力を通すか（地図の送電線の表示）。"""
    return infra.carries_power(get_game().defs, _InfraTile(infra_value or {}))


def infra_levels(infra_value: dict[str, Any]) -> dict[str, int]:
    """マスの種類ごとの整備度（%、整数）。地図の重ね表示に使う。"""
    tile = _InfraTile(infra_value or {})
    return {
        kind: round(infra.level(tile, kind) * 100 / infra.FULL)
        for kind in get_game().defs.infrastructure
    }


def works_why(island_economy: dict[str, Any]) -> str:
    """インフラの工事が止まっているわけ（公共事業費・人手・資材）の文。進んでいれば ""。"""
    why = (island_economy or {}).get("infra", {}).get("why")
    return message(f"infrastructure_stalled_{why}") if why else ""


def housing_work_materials(
    island: IslandState, f: Facility, work: dict[str, Any]
) -> list[dict[str, Any]]:
    """国の住宅の工事が次の 1 回で床を足すのに要る資材と、国が住宅費で買い集めた量（見せる量）。

    2026-12-06 ChatGPT の試し遊び（No.14）: 住宅費を 4 か月使っても床が 0 で、理由が「資材不足」
    だけだった。床は 1 回分の資材がそろうまで増えないので、そろった量と要る量を並べる。
    """
    game = get_game()
    defs = game.defs
    need = work_step_materials(defs, game.config, f, work)
    held = pub.state(island)["stock"]
    lang = defs_lang(defs)
    return [
        {
            "good": good,
            "name": defs.name("goods", good, lang),
            "held": amount(min(stock.total(held, good), qty), good),
            "need": amount(qty, good),
            "unit": defs.unit_name(good, lang),
        }
        for good, qty in sorted(need.items())
    ]


def housing_work_why(island: IslandState, f: Facility, work: dict[str, Any] | None = None) -> str:
    """国の住宅の工事が止まっているわけ（W-302。印を読むだけで、計算はしない）。

    上下水道の印（町の ext["water_short"]。育つのに要る整備度、1000 分の 1）と、命令の工事の
    資材（次の 1 回の床に要る量のうち、国が住宅費で買い集めた量）を見る。資材がそろわない時は、
    足りない分の値段と住宅費（月）から、そろうまでのおよその月数も書く。どちらもなければ ""。
    （前は島の印 housing_short を見ていたが、あれは家計が町を育てる分の不足で、国の工事の
    資材とは別だった。2026-12-06 ChatGPT の試し遊び No.14）
    """
    parts = []
    need = f.ext.get("water_short")
    if need:
        parts.append(message("housing_work_water_short", need=need / 10))
    if work is None:
        work = next((w for w in pub.works_pending(island) if (w["x"], w["y"]) == (f.x, f.y)), None)
    if work is None:
        return gettext("、").join(parts)
    game = get_game()
    defs = game.defs
    held = pub.state(island)["stock"]
    want = work_step_materials(defs, game.config, f, work)
    short = {g: q - stock.total(held, g) for g, q in want.items() if stock.total(held, g) < q}
    if not short:
        return gettext("、").join(parts)
    lang = defs_lang(defs)
    have = gettext("・").join(
        f"{defs.name('goods', g, lang)} "
        f"{quantity_text(exact_amount(min(stock.total(held, g), q), g))}/"
        f"{quantity_text(exact_amount(q, g))} {defs.unit_name(g, lang)}"
        for g, q in sorted(want.items())
    )
    budget = (island.policy.budget or {}).get(pub.HOUSING, 0) // TURNS_PER_YEAR
    if budget <= 0:
        parts.append(message("housing_work_no_budget", have=have))
        return gettext("、").join(parts)
    prices = island.economy.prices
    cost = sum(money_of(prices.get(g, 0), q) for g, q in short.items())
    months = max(1, math.ceil(cost / budget)) if cost > 0 else 1
    parts.append(
        message(
            "housing_work_collecting",
            have=have,
            cost=money_text(cost, (island.names or {}).get("currency_symbol", "")),
            budget=money_text(budget, (island.names or {}).get("currency_symbol", "")),
            months=months,
        )
    )
    return gettext("、").join(parts)


# お金が足りないだけの確かめの失敗（命令は出せて、出したときに「国庫が足りません」と知らせる）
MONEY_SHORT = ("reason_treasury_short", "reason_owners_short")


def order_ok(
    island: IslandState, f: Facility, kind: str, payload: dict[str, Any], money: bool = True
) -> bool:
    """施設 f への命令がコアの確かめ（check_order）を通るか。money が False なら、お金が足りない
    だけの失敗は通ったことにする（命令の欄を出し、出したときにわけを見せる）。

    確かめは島の施設の並びからマスの施設を探すので、この施設だけを持たせた島で聞く。
    """
    game = get_game()
    probe = replace(island, facilities=[f])
    result = check_order(game.defs, game.registry, probe, kind, payload)
    return result.ok or (not money and result.reason in MONEY_SHORT)


def accounting_target(island: IslandState, f: Facility) -> str | None:
    """会計方式の変更の命令（set_accounting）で変えられる先の会計方式。命令が通らない施設は None。

    お金の経済が始まる前の島では会計方式に意味がないので出さない。銀行のお金はいつも銀行が持つので、
    国営銀行にも出さない。
    """
    if not island.has_economy or is_bank(get_game().config, f):
        return None
    target = ACCOUNTING_SELF if f.accounting == ACCOUNTING_TREASURY else ACCOUNTING_TREASURY
    if not order_ok(island, f, "set_accounting", {"x": f.x, "y": f.y, "accounting": target}):
        return None
    return target


def recipe_choices(island: IslandState, f: Facility) -> list[dict[str, Any]]:
    """生産方式の変更の命令（change_recipe）で切り替えられる先（今の方式と、切り替えを待っている
    方式を除く）。命令が通らない施設（民営・気候や地下資源で使えないなど）は空。"""
    defs = get_game().defs
    out = []
    for name, recipe in defs.facilities[f.kind]["recipes"].items():
        if name in (f.recipe, f.ext.get(fac.RECIPE_NEXT)):
            continue
        if not order_ok(island, f, "change_recipe", {"x": f.x, "y": f.y, "recipe": name}):
            continue
        out.append(
            {
                "recipe": name,
                "name": defs.recipe_name(f.kind, name, defs_lang(defs)),
                "inputs": goods_list(recipe.get("inputs", {})),
                "outputs": goods_list(recipe.get("outputs", {})),
            }
        )
    return out


def paused_info(f: Facility) -> dict[str, Any]:
    """国が休止にしている施設（FM-102）の「休止」の行: 休止にしたターン（since）・残している見回りの
    人の数（crew）・見出し（label）と文（text）。だれにでも見せる。"""
    crew = fac.pause_crew(get_game().defs, f)
    since = f.ext[fac.PAUSED]["turn"]
    text = gettext("{since}から休止しています（見回りの {crew} 人を残しています）")
    return {
        "since": since,
        "crew": crew,
        "label": gettext("休止"),
        "text": text.format(since=turn_text(since), crew=f"{crew:,}"),
    }


def _pause_effect(f: Facility) -> str:
    """施設 f を休止にすると止まる物の文。"""
    game = get_game()
    fdef = game.defs.facilities[f.kind]
    if fdef.get("admin_power"):
        return gettext(
            "この施設の分の行政力は無くなります（国の行政力は {base} より下がりません）。"
        ).format(base=game.config.get("orders.base_admin_power"))
    if fdef.get("police"):
        return gettext("この施設の分の治安の働きは無くなります。")
    if fdef.get("education"):
        return gettext("この施設の分の教育は止まります。")
    if fdef.get("health"):
        return gettext("この施設の分の医療は止まります。")
    if game.config.get("power.good") in fac.recipe_of(game.defs, f)["outputs"]:
        return gettext("電気を作らず、燃料も買いません。")
    return gettext("物を作らず、原料も電気も買いません。できた物の在庫は売り続けます。")


def pause_info(island: IslandState, f: Facility, row: m.Island) -> dict[str, Any] | None:
    """国営の施設の休止と再開の命令（pause_facility。FM-102）の欄: 出せるのが再開か（resume）と、
    命令の前に読む文（text）。休止なら、残る見回りの人（crew）・離れる人（leaving）・解雇手当の
    見込み（severance）・見回りの人の 1 ターンの賃金（wages）も添える。row は島の行で、次に回る
    ターンは、休止を出せる施設の時だけ読む。どちらの命令も通らない施設（民営・工事中・休止できない
    種類）は None。"""
    place = {"x": f.x, "y": f.y}
    game = get_game()
    defs, config = game.defs, game.config
    if order_ok(island, f, "pause_facility", {**place, "resume": True}):
        if fac.recipe_of(defs, f)["inputs"]:
            text = gettext(
                "次の更新から、休止の前の操業目標に合わせて人を雇い、手元の原料で動ける分から"
                "動かします。"
            )
        else:
            text = gettext("次の更新から、休止の前の操業目標に合わせて人を雇い、動かします。")
        return {"resume": True, "text": text}
    if not order_ok(island, f, "pause_facility", place):
        return None
    turn = row.world.turn + 1  # 次に回るターン
    crew, leaving, severance = dismissal.pause_outlook(island, defs, config, f, turn)
    wages = crew * f.economy.get("wage", 0)
    currency = (island.names or {}).get("currency_symbol", "")
    if leaving > 0:
        staff = gettext("見回りの {crew} 人だけを残し、ほかの {leaving} 人は仕事を離れます。")
        back = gettext("いつでも再開できますが、離れた人がすぐに戻るとは限りません。")
    else:  # 人手不足などで、今いる人が見回りの人数より多くない
        staff = gettext("働く人は、見回りの {crew} 人だけにします。")
        back = gettext("いつでも再開できます。")
    parts = [
        gettext("建物と設備を残したまま、次の更新から止めます。"),
        _pause_effect(f),
        staff.format(crew=f"{crew:,}", leaving=f"{leaving:,}"),
    ]
    if severance > 0:
        paid = gettext("解雇手当の見込みは {amount} です。")
        parts.append(paid.format(amount=money_text(severance, currency)))
    if equipment.has_equipment(defs, config, f):
        cost = gettext(
            "休止の間も、見回りの人の賃金（1 ターンに約 {wages}）と、設備を直す代金がかかります。"
        )
    else:
        cost = gettext("休止の間も、見回りの人の賃金（1 ターンに約 {wages}）がかかります。")
    parts.append(cost.format(wages=money_text(wages, currency)))
    parts.append(back)
    return {
        "resume": False,
        "crew": crew,
        "leaving": leaving,
        "severance": severance,
        "wages": wages,
        "text": run_on(parts),
    }


def ownership_target(island: IslandState, f: Facility) -> str | None:
    """出せる持ち主の変更の命令（nationalize・privatize）。どちらも通らなければ None。"""
    if f.x < 0 or f.y < 0:
        return None
    for kind in ("nationalize", "privatize"):
        if order_ok(island, f, kind, {"x": f.x, "y": f.y}, money=False):
            return kind
    return None


def facility_finance(
    row: m.Facility, f: Facility, island: IslandState, currency: str = "", mine: bool = False
) -> dict[str, Any]:
    """施設の閉鎖・差し押さえ・補助金（だれにでも）と、借入・銀行の帳簿・出せる命令（フェーズ2-2。
    持ち主だけ。mine のとき）。"""
    game = get_game()
    config = game.config
    out: dict[str, Any] = {}
    turn = row.island.world.turn + 1  # 次の更新で売るときの売り値（ターンの処理と同じ数え方）
    if f.economy.get("closing") is not None:
        out["closing"] = f.economy["closing"]  # 閉鎖に入ったターン
        # 居抜きで売りに出している売り値と、売れなければマスを空けるターン（FM-60）
        out["closing_sale"] = {
            "price": money_text(receivership.asking_price(config, f, turn) or 0, currency),
            "until": f.economy["closing"] + config.get("firms.sale_turns"),
        }
    seized = f.economy.get("foreclosed")
    if seized:
        book, since = receivership.sale_terms(f, config) or (0, 0)
        out["foreclosed"] = {
            "bank": bank_name(row.island_id, island, seized.get("bank")),
            "since": seized.get("since"),
            "price": money_text(receivership.asking_price(config, f, turn) or 0, currency),
            # 管財人が動かしているか（FM-59）と、次に売り値を下げるターン（下限なら None）
            "running": in_receivership(f),
            "next_cut": receivership.next_cut(config, book, since, turn),
            **receivership_terms(config, f, turn, mine),
        }
    if is_self_supporting(f) and not is_bank(config, f):
        # 補助金は独立採算の施設にだけ出る（銀行を除く）。出ている補助金は公表された政策
        recipe = game.defs.facilities[f.kind]["recipes"].get(f.recipe, {})
        outputs = recipe.get("outputs", {})
        out["subsidies"] = [
            subsidy_text(s)
            for s in island.policy.subsidies
            if (s.get("x"), s.get("y")) == (f.x, f.y)
            or (s["kind"] == "production" and s.get("good") in outputs)
        ]
        if mine:
            out["subsidy_target"] = True
    if not mine:
        return out
    loans = facility_loans(row, island, currency)
    if loans:
        out["loans"] = loans
    target = ownership_target(island, f)
    if target is not None:
        out["ownership_target"] = target
        out["ownership_target_name"] = game.defs.name("orders", target, defs_lang(game.defs))
    if is_bank(config, f):
        out["bank"] = bank_view(row, f, island, currency)
        if order_ok(island, f, "emergency_loan", {"x": f.x, "y": f.y, "amount": 0}):
            out["emergency_loan"] = True
        resolve = {"x": f.x, "y": f.y, "method": RESOLUTION_METHODS[0]}
        if order_ok(island, f, "resolve_bank", resolve):
            out["resolve_methods"] = {
                method: message(f"resolution_{method}") for method in RESOLUTION_METHODS
            }
    return out


def receivership_terms(config, f: Facility, turn: int, mine: bool = False) -> dict[str, Any]:
    """差し押さえた施設が、いつまでにどうなるか（管財人の歯止め FM-78・FM-79 が入の世界だけ）:
    取り壊すターン wind_up（清算に移った施設。決まっていなければ None）と、画面に出す見出しと
    文の並び notes。turn は次の更新のターン。賃金と税を払いきれない月の数は持ち主だけ（mine）。"""
    seized = f.economy["foreclosed"]
    wind_up = None
    rows: list[tuple[str, str]] = []
    if not receivership.limits_on(config):
        pass
    elif traders.awaiting_cargo(f):
        text = gettext("新しい仕入れをやめ、船で運ぶ途中の荷が着くのを待って取り壊します。")
        rows.append((gettext("取り壊し"), text))
    elif in_receivership(f):
        rows = _receiver_deadline(config, seized, turn)
        if mine:
            rows += _receiver_unpaid(config, seized)
    elif seized.get(receivership.WIND_UP) is not None:
        wind_up = seized[receivership.WIND_UP]
        text = gettext("売れなければ、遅くとも{turn_text}に取り壊します。")
        rows.append((gettext("取り壊し"), text.format(turn_text=turn_text(wind_up))))
    return {"wind_up": wind_up, "notes": [{"label": a, "text": b} for a, b in rows]}


def _receiver_deadline(config, seized: dict[str, Any], turn: int) -> list[tuple[str, str]]:
    """管財人が動かしている施設の期限（FM-78）の、見出しと文。まだ数え始めていなければ空。"""
    end = receivership.term_end(config, seized)
    if end is None:
        return []
    if turn <= end:
        text = gettext(
            "{turn_text}まで。それまでに運転資金を返しきり、翌月の支払いの分を持てなければ、"
            "清算に移ります（働き手は全員解雇）。"
        ).format(turn_text=turn_text(end))
    else:
        text = gettext(
            "期限を過ぎました。自分の稼ぎで払えている間は動かし続け、翌月の支払いの分が"
            "足りなくなれば清算に移ります（働き手は全員解雇）。"
        )
    return [(gettext("管財人の期限"), text)]


def _receiver_unpaid(config, seized: dict[str, Any]) -> list[tuple[str, str]]:
    """管財人の施設が賃金と税を払いきれない月の数（FM-79）の、見出しと文。なければ空。資金計画
    （firms.receiver_limits.budget）が切なら、続いても清算に移らないので出さない。"""
    months = seized.get(receivership.UNPAID_MONTHS)
    if not months or not receivership.budget_on(config):
        return []
    text = gettext(
        "払いきれず、銀行からも借りられない月が {months} か月続いています。"
        "{limit} か月続くと清算に移ります（働き手は全員解雇）。"
    ).format(months=months, limit=config.get("firms.receiver_limits.unpaid_turns"))
    return [(gettext("賃金と税の未払い"), text)]


def facility_loans(
    row: m.Facility, island: IslandState, currency: str = ""
) -> list[dict[str, Any]]:
    """施設の借入（融資ごとの貸し手・使い道・残高・金利・遅れ）。"""
    borrower = facility_entity(row.number)
    loans = list(Loan.objects.filter(island_id=row.island_id, borrower=borrower).order_by("number"))
    if not loans:
        return []
    names = [ledger.account(x.lender, ledger.loan_item(x.number), borrower) for x in loans]
    balances = dict(
        Account.objects.filter(island_id=row.island_id, name__in=names).values_list(
            "name", "balance"
        )
    )
    return [
        {
            "lender": bank_name(row.island_id, island, x.lender),
            "purpose": message(f"loan_{x.purpose}"),
            "balance": money_text(balances.get(name, 0), currency),
            "rate": rate_text(x.rate),
            "arrears": x.arrears,
        }
        for x, name in zip(loans, names, strict=True)
    ]


def sale_text(row: m.Facility, f: Facility, island: IslandState, currency: str = "") -> str:
    """売りに出している施設の短い説明（管財人のもと・閉鎖に入り売りに出している。FM-59・FM-60）。
    国の要約と MCP の地図の施設の行に出す。売りに出していなければ空。"""
    info = facility_finance(row, f, island, currency)
    seized = info.get("foreclosed")
    if seized:
        how = gettext("動かしながら") if seized["running"] else gettext("止めたまま")
        cut = seized.get("next_cut")
        later = (
            gettext("、{turn_text}に値下げ").format(turn_text=turn_text(cut))
            if cut is not None
            else gettext("、下限")
        )
        if seized["wind_up"] is not None:
            later += gettext("、売れなければ{turn_text}に取り壊す").format(
                turn_text=turn_text(seized["wind_up"])
            )
        return gettext("管財人（{bank}）が{how}売りに出し中: 売り値 {price}{later}").format(
            bank=seized["bank"], how=how, price=seized["price"], later=later
        )
    sale = info.get("closing_sale")
    if sale:
        return gettext(
            "閉鎖に入り売りに出し中: 売り値 {price}、{turn_text}まで売れなければマスを空ける"
        ).format(price=sale["price"], turn_text=turn_text(sale["until"]))
    return ""


def bank_name(island_id: int, island: IslandState, bank: str | None) -> str:
    """銀行の主体（bank:<番号>）の表示名。施設が残っていなければ「銀行」。"""
    game = get_game()
    if not bank or not ledger.is_bank(bank):
        return game.defs.name(
            "facilities", game.config.get("banking.facility"), defs_lang(game.defs)
        )
    row = m.Facility.objects.filter(island_id=island_id, number=int(bank.split(":")[1])).first()
    if row is None:
        return game.defs.name(
            "facilities", game.config.get("banking.facility"), defs_lang(game.defs)
        )
    return facility_name(game.defs, game.config, island, facility_from_row(row))


def bank_view(row: m.Facility, f: Facility, island: IslandState, currency: str = "") -> dict:
    """銀行の預金・融資・自己資本と比率（直近の統計）、預金金利、破綻、緊急の貸し出し。"""
    config = get_game().config
    prefix = f"bank.{f.id}."
    stats = m.StatRecord.objects.filter(island_id=row.island_id, name__startswith=prefix)
    turn = stats.order_by("-turn").values_list("turn", flat=True).first()
    values = {
        name.removeprefix(prefix): value
        for name, value in stats.filter(turn=turn).values_list("name", "value")
    }
    out: dict[str, Any] = {
        "deposit_rate": rate_text(f.economy.get("deposit_rate", island.policy.deposit_rate)),
        "regulatory_ratio": f"{config.get('banking.regulatory_ratio') * 100:g}%",
    }
    if turn is not None:
        out["turn"] = turn
        for key in ("deposits", "loans", "net_worth"):
            if key in values:
                out[key] = money_text(values[key], currency)
        ratio = values.get("capital_ratio")
        out["capital_ratio"] = f"{ratio * 100:.1f}%" if ratio is not None else ""
    failed = f.economy.get("failed")
    if failed is not None:
        out["failed"] = failed
        out["failed_reason"] = f.economy.get("failed_reason") or (
            "liquidity" if f.economy.get("liquidity_failure") == failed else "capital"
        )
    emergency = island.economy.finance.get("emergency", {}).get(ledger.bank_entity(f.id))
    if emergency:
        out["emergency"] = money_text(emergency, currency)
    # 国債の債務不履行で損をして、新しい融資を止めている最後のターン（次のターンもそうなら）
    until = f.economy.get("crunch_until")
    if until is not None and failed is None and until - 1 > row.island.world.turn:
        out["crunch_until"] = until - 1
    return out


def rate_text(rate: int) -> str:
    """1万分の1の率を % の文にする。"""
    return f"{rate * 100 / BASIS:.2f}%"


def subsidy_text(s: dict[str, Any]) -> str:
    """補助金の1件（policy.subsidies）の文。"""
    return gettext("{message}・{_subsidy_target} {rate}%、{_until}").format(
        message=message("subsidy_" + s["kind"]),
        _subsidy_target=_subsidy_target(s),
        rate=f"{s.get('rate', 0) * 100 / BASIS:g}",
        _until=_until(s.get("until")),
    )


def _until(turn: Any) -> str:
    """「〜まで」の文。ターンの数がなければ「ターン None まで」のように崩さない。"""
    return (
        gettext("{turn_text}まで").format(turn_text=turn_text(turn))
        if isinstance(turn, int)
        else gettext("ターン {turn} まで").format(turn=turn)
    )


def _subsidy_target(s: dict[str, Any]) -> str:
    """補助金の対象（財と施設のマス）。"""
    parts = []
    if s.get("good") is not None:
        parts.append(get_game().defs.name("goods", s["good"], defs_lang(get_game().defs)))
    if s.get("x") is not None and s.get("y") is not None:
        parts.append(gettext("({x}, {y}) の施設").format(x=s["x"], y=s["y"]))
    return " ".join(parts)


# マスの欄に出す施設の収支（hakoniwa_core/economy/books.py の項目、表示名、収入なら 1・支出なら -1）
BOOK_ITEMS = [
    (books.SALES, gettext_lazy("売上"), 1),
    (books.PURCHASES, gettext_lazy("仕入れ"), -1),
    (books.ELECTRICITY, gettext_lazy("電気代"), -1),
    (books.FREIGHT, gettext_lazy("運賃"), -1),
    (books.INVENTORY, gettext_lazy("在庫の増減"), 1),
    (books.WAGES, gettext_lazy("賃金"), -1),
    (books.SUBSIDY, gettext_lazy("補助金"), 1),
    (books.INTEREST, gettext_lazy("利子（受け取り − 支払い）"), 1),
    (books.REALIZED, gettext_lazy("国債の売却・償還の損益"), 1),
    (books.WRITE_OFF, gettext_lazy("貸し倒れ"), -1),
    (books.DEPRECIATION, gettext_lazy("減価償却"), -1),
    (books.PROFIT, gettext_lazy("損益"), 1),
    (books.TAX, gettext_lazy("法人税"), -1),
    (books.DIVIDEND, gettext_lazy("配当・国庫への納付"), -1),
    (
        books.VALUATION,
        gettext_lazy("国債の評価損益（売るまで損益に入れず、自己資本にだけ数える）"),
        1,
    ),
]
BOOK_TURNS = 10  # 損益の合計を出すターン数


def currency_prefix(currency: str) -> str:
    """英数字で終わる通貨記号と金額の間に半角空白を置く。"""
    return currency + " " if re.search(r"[A-Za-z0-9]$", currency) else currency


def money_text(amount: int, currency: str = "") -> str:
    return f"{'-' if amount < 0 else ''}{currency_prefix(currency)}{abs(int(amount)):,}"


def facility_books(row: m.Facility, f: Facility, currency: str = "") -> dict[str, Any] | None:
    """施設の直近のターンの収支と預金・借入、直近 BOOK_TURNS ターンの損益の合計。

    帳簿がまだなければ（完成してから決算を迎えていなければ）None。
    """
    recent = list(
        FacilityBook.objects.filter(island_id=row.island_id, facility=f.id).order_by("-turn")[
            :BOOK_TURNS
        ]
    )
    if not recent:
        return None
    last = recent[0]
    config = get_game().config
    gov = entity_of(config, f) == ledger.GOV
    # 国庫直轄で売上の無い施設（役所・学校・警察など）は、損益がいつも費用の分だけ負になる。
    # 赤字に見せず「かかった費用（国の予算でまかなう）」として正の数で出す（12-06 別の PC の
    # 試しで、建国 1 か月目から中央省庁が赤字に見えて不安になった）
    budget = gov and not any(b.items.get(books.SALES) for b in recent)
    total = sum(b.items.get(books.PROFIT, 0) for b in recent)
    rows = []
    for key, label, sign in BOOK_ITEMS:
        if not last.items.get(key):
            continue
        if budget and key == books.PROFIT:
            rows.append(
                {
                    "label": gettext("かかった費用（国の予算でまかなう）"),
                    "text": money_text(-last.items[key], currency),
                    "budget": True,
                }
            )
            continue
        rows.append({"label": label, "text": money_text(sign * last.items[key], currency)})
    out: dict[str, Any] = {
        "turn": last.turn,
        "rows": rows,
        "profit": last.items.get(books.PROFIT, 0),
        "turns": len(recent),
        "profit_total": money_text(-total if budget else total, currency),
        "budget": budget,
    }
    # 国庫直轄の施設は自分の預金を持たない（お金は国庫が出し入れする）
    if not gov:
        out["deposit"] = money_text(last.deposit, currency)
        # 銀行のすぐに払えるお金は、中央銀行に預けた準備預金
        out["deposit_label"] = gettext("準備預金") if is_bank(config, f) else gettext("預金")
    if last.debt:
        out["debt"] = money_text(last.debt, currency)
    return out


# 施設の ext["halt_reason"]（止まったわけ）のうち、状態の文を分けるもの。暴動は施設の状態が
# 「riot」になる（status_riot）ので、ここには入れない
HALT_REASONS = stops.WAR_REASONS  # 戦争・ミサイル・占領で止めたわけ（理由の表 stops）


def priority_hint(island: IslandState) -> str:
    """施設のパネルの優先度の説明（体制で出し分ける。PL-59）。"""
    if planning.is_planned(island, get_game().defs):
        return gettext(
            "値の大きい施設から、空いた人・資材・電力を配る。今いる人を出すには計画の画面の人員計画"
        )
    return gettext(
        "同じ賃金なら値の大きい施設から雇う。資材と電力は値幅の端で足りないときに値の大きい順。"
        "国庫の同じ項目の予算が足りないときは値の大きい施設から分ける"
    )


def _goods_names(keys: Any) -> str:
    """品の名前を「・」でつなぐ。"""
    return gettext("・").join(
        get_game().defs.name("goods", g, defs_lang(get_game().defs)) for g in keys
    )


def status_text(f: Facility) -> str:
    if not f.built:
        # 民営の工事でお金が足りないのは、公共事業費ではなく会社の資金
        private = "_private" if f.ext.get("private_entry") else ""
        if f.ext.get("waiting"):  # 資材が足りない（市場に売りに出ていない、お金が足りないなど）
            price_wait = f.ext.get("material_price_wait", {})
            if not f.ext.get("short_funds") and price_wait:
                goods = _goods_names(sorted(price_wait))
                left = max(price_wait.values())
                retry = (
                    gettext("積算し直しまであと {left} ターン").format(left=left)
                    if left
                    else gettext("積算し直し済み")
                )
                return gettext("建設中（{goods}の買い値が売り値に届かない。{retry}）").format(
                    goods=goods, retry=retry
                )
            key = "funds" + private if f.ext.get("short_funds") else "materials"
            return message(f"status_construction_{key}", goods=f.ext["waiting"])
        if f.ext.get("short_wages"):  # 公共事業費（民営は会社の資金）が足りず、作業員を雇いきれない
            return message(f"status_construction_wages{private}")
        if f.ext.get("no_workers_turns"):
            return message("status_construction_no_workers")
        if f.ext.get("repair"):  # 暴動で壊れて直している（フェーズ3-4）
            return message("status_repair")
        return message("status_construction")
    if not f.status:
        return ""
    config = get_game().config
    kind, good = stops.split(f.status)
    row = stops.show(config, f.status, f.ext)  # 理由の表（W-34）
    if row is stops.WAR_HALT:  # 戦争・ミサイル・占領で止まったのは災害ではない
        text = message(f"halt_reason_{f.ext.get('halt_reason')}")
    elif kind == stops.TARGET and f.operating_rate <= 0:
        # 作る量を 0 まで下げて止まった（UI-84）。作り続けている間の「生産調整中」と分ける
        from server.web import slowdown  # slowdown は display を使うので、ここで読み込む

        return slowdown.stop_text(f) or message("status_target")
    elif row.key == stops.INPUT_PRICE and good:
        # 製品と原料の両方を出す（どちらが原因かは決めつけない。2026-11-14、倭国さんの案 2）。電力の
        # 行は input_price_power で別
        defs = get_game().defs
        products = _goods_names(sorted(fac.recipe_of(defs, f)["outputs"]))
        material = defs.name("goods", good, defs_lang(defs))
        detail = message("status_input_price_items", products=products, material=material)
        return message(row.text_key) + detail
    elif row.key == stops.PUBLIC_PRICE and get_game().defs.facilities[f.kind].get("health"):
        text = message("status_medicine_price")  # 学校の「教材」ではない
    else:
        text = message(row.text_key)
    if row.on_power:  # 電力の行は文に電力が入っている
        return text
    if row.tail == stops.ITEM and good:  # 年の予算の月割りが足りない（項目の名前。LB-45）
        return with_note(text, message(f"budget_{good}"))
    if good and row.tail == stops.GOOD:
        text = with_note(text, get_game().defs.name("goods", good, defs_lang(get_game().defs)))
    return text


# 生産の止まり・調整のわけに合わせ、今ある命令で行える手を案内する。
STATUS_HINTS = {
    "starting": gettext_lazy("次の更新で動き出します。原料と電力の供給を確かめてください。"),
    "workers": gettext_lazy(
        "「移民の受け入れ」や「住宅の建設（国の床）」で通勤圏の人手を増やせます。"
    ),
    "wages": (
        gettext_lazy(
            "「補助金の変更」で救済補助を出せます。"
            "国庫直轄の施設は国庫と「予算の変更」の該当費目も確かめてください。"
        )
    ),
    "budget": (
        gettext_lazy(
            "「予算の変更」でその項目の年の予算を上げられます。同じ優先度の施設は予算を同じ割合で"
            "分けるので、1つに集めたいときは「優先度の変更」で差を付けます。"
        )
    ),
    "staff_plan": gettext_lazy("「人員計画」でこの施設の人数の枠を上げるか外せます。"),
    "input": (
        gettext_lazy(
            "「二国間契約の申し込み」で原料を輸入するか、"
            "「国の倉庫のこのターンの売り買い」で原料を売り出せます。"
        )
    ),
    "input_price": (
        gettext_lazy(
            "原料の「値段の上限（公共料金など）の変更」を見直すか、"
            "「二国間契約の申し込み」で原料を輸入できます。"
            "製品が高く売れるようになれば、採算が合って戻ることもあります。"
            "売り値の側は「補助金の変更」で生産補助を出す手もあります。"
        )
    ),
    "funds": (
        gettext_lazy(
            "「補助金の変更」で生産補助を出すか、"
            "国営なら「国営施設の会計方式の変更」で国庫直轄にできます。"
        )
    ),
    "public_price": (
        gettext_lazy(
            "「予算の変更」で教育費を増やすか、「二国間契約の申し込み」で教材を輸入できます。"
        )
    ),
    "power": (
        gettext_lazy(
            "「施設の建設」で発電所を増やし、「インフラの工事」の送電線でつなげられます。"
            "発電所の原料も確かめてください。"
        )
    ),
    "no_grid": gettext_lazy("「インフラの工事」の送電線で発電所と施設をつなげられます。"),
    "halted": gettext_lazy("停止期間が終わるのを待ち、原料と電力の供給を確かめてください。"),
    "paused": gettext_lazy(
        "「国営施設の休止・再開」で再開できます。休止の間も、見回りの人の賃金がかかります。"
    ),
    "riot": gettext_lazy(
        "「予算の変更」で治安費を見直し、食料や失業などの不満の原因を減らせます。"
    ),
    "no_demand": gettext_lazy("「インフラの工事」の送電線で電力を使う町や施設につなげられます。"),
    "input_price_power": (
        gettext_lazy(
            "電気料金が高く、払うと赤字になるので電力を買っていません。電力の「値段の上限（公共料金など）の"
            "変更」を見直すか、「補助金の変更」で生産補助を出せます。発電所を増やすと電気料金が下がります。"
        )
    ),
    "funds_power": (
        gettext_lazy(
            "電気代を払うお金が足りません。「補助金の変更」で生産補助を出すか、"
            "国営なら「国営施設の会計方式の変更」で国庫直轄にできます。"
        )
    ),
    "power_price": (
        gettext_lazy(
            "電力の「値段の上限（公共料金など）の変更」を見直すか、"
            "「補助金の変更」で生産補助を出せます。"
        )
    ),
    "target": (
        gettext_lazy(
            "「国の倉庫のこのターンの売り買い」で買い取る・「二国間契約の申し込み」で輸出する・"
            "「補助金の変更」で生産補助を出すことができます。"
        )
    ),
    "engineers": gettext_lazy(
        "「施設の建設」で大学を増やすか、「移民の受け入れ」で技術者を受け入れられます。"
    ),
    "equipment": (
        gettext_lazy(
            "「二国間契約の申し込み」で設備を直す資材を輸入するか、"
            "「国の倉庫のこのターンの売り買い」で売り出せます（要る資材と量は、施設の欄の"
            "「設備を直す資材」）。国営なら「予算の変更」で公共事業費も確保してください。"
        )
    ),
    "recipe_change": (
        gettext_lazy(
            "切り替えたターンは稼働が下がります。次の更新まで待ち、新しい方式の原料を確かめてください。"
        )
    ),
    "cargo": gettext_lazy("「二国間契約の申し込み」で貿易する荷を増やせます。"),
    "orders": (
        gettext_lazy(
            "「インフラの工事」や「予算の変更」の公共事業費で、土木業者の受ける工事を増やせます。"
        )
    ),
    "scrap": gettext_lazy(
        "回収業者は、島の都市鉱山（捨てた設備・廃車・使い終えた電子機器の金属）のうち手の届く分だけ"
        "集めます。くずが増えれば集める量も戻ります。"
    ),
    "business": gettext_lazy("「銀行の政策の変更」や「金融政策の変更」で融資の条件を見直せます。"),
    "trading": gettext_lazy(
        "上場する企業と株の売り買いが増えると、職員を増やします。様子は「株式市場」の画面で見られます。"
    ),
    "construction": gettext_lazy("工事に要る資材と人手がそろえば進みます。"),
    "repair": gettext_lazy("「予算の変更」で公共事業費を確保し、修理の資材を供給できます。"),
    "no_zone": (
        gettext_lazy(
            "「工業団地・オフィス街の指定」で地形・資源・通勤圏の合う空き地を工業団地にできます。"
        )
    ),
}

# 発電所は電気を買わず、水力には原料も無いので、「原料と電力の供給を確かめてください」を省く
PLANT_HINTS = {
    "starting": gettext_lazy("次の更新で動き出します。"),
    "halted": gettext_lazy("停止期間が終わるのを待ってください。"),
}


def status_hint(f: Facility) -> str:
    """施設の状態に対応する持ち主向けの手。画面・API・国の要約で共用する。"""
    if not f.built:
        if f.ext.get("short_funds") or f.ext.get("short_wages"):
            if f.ext.get("private_entry"):
                return gettext(
                    "会社の資金を待つ間に、「二国間契約の申し込み」で工事の資材を輸入し、"
                    "資材不足を減らせます。"
                )
            return gettext("「予算の変更」で公共事業費を増やし、国庫の残高も確かめてください。")
        if f.ext.get("waiting"):
            return STATUS_HINTS["input"]
        if f.ext.get("no_workers_turns"):
            return STATUS_HINTS["workers"]
        return STATUS_HINTS["repair" if f.ext.get("repair") else "construction"]
    row = stops.show(get_game().config, f.status, f.ext)  # 理由の表（W-34）
    if row is stops.WAR_HALT:
        return gettext(
            "外交の画面で戦争と占領の状況を確かめ、「条約の提案」で停戦や講和を申し込めます。"
        )
    if row.key == stops.PUBLIC_PRICE and get_game().defs.facilities[f.kind].get("health"):
        return gettext(
            "「予算の変更」で医療費を増やすか、「二国間契約の申し込み」で薬の元の財を輸入できます。"
        )
    if row.key == stops.FUNDS:
        spec = get_game().defs.facilities[f.kind]
        if spec.get("public_service") and spec.get("budget"):
            # 学校・大学・病院は、教材や薬を年の予算の項目から買う（補助金と会計方式は選べない）
            return gettext("「予算の変更」で{item}を増やし、国庫の残高も確かめてください。").format(
                item=message(f"budget_{spec['budget']}")
            )
    if row.hint_key in PLANT_HINTS:
        game = get_game()
        if fac.recipe_of(game.defs, f)["outputs"].get(game.config.get("power.good")):
            return PLANT_HINTS[row.hint_key]
    return STATUS_HINTS.get(row.hint_key, "")


def own_power_hint(f: Facility) -> str:
    """電気が足りない間も、作った燃料で発電して動く炭鉱と製油所の、その説明（FM-106。ほかは空）。"""
    game = get_game()
    row = stops.show(game.config, f.status, f.ext)
    if not f.built or row.group != stops.G_POWER:
        return ""
    recipe = fac.recipe_of(game.defs, f)
    share = power_fuel.own_share(game.config, recipe, game.config.get("power.good"))
    if not share:
        return ""
    return gettext(
        "電気が足りない間も、作った燃料の一部で発電して、全力の{share}%まで動きます。"
    ).format(share=f"{share * 100:g}")


def recipe_hint(island: IslandState, f: Facility) -> str:
    """原料が足りない・高くて止まった国営の施設に、足りない原料を使わない作り方があれば、その手
    （生産方式の変更）。NEC の 3 年の試し（2026-12-06）: 魚で食品を作る工場が、漁港が災害で止まって
    魚が無く止まったまま、余って値下がりした穀物で作る作り方に替える案内がなかった。"""
    kind, good = stops.split(f.status)
    if kind not in (stops.INPUT, stops.INPUT_PRICE) or not good or not f.built:
        return ""
    defs = get_game().defs
    for choice in recipe_choices(island, f):
        inputs = defs.facilities[f.kind]["recipes"][choice["recipe"]].get("inputs") or {}
        if good not in inputs:
            return gettext(
                "「生産方式の変更」で「{recipe}」に替えると、{good}を使わずに動けます。"
            ).format(recipe=choice["name"], good=defs.name("goods", good, defs_lang(defs)))
    return ""


def goods_list(amounts: dict[str, int]) -> list[dict[str, Any]]:
    """作り方の投入と産出・工事の資材の並び（財 → 1000 分の 1 単位の量）を、画面と API に出す行に。
    量は丸めない（exact_amount。文字にするときの桁は、画面の量の書き方が決める）。"""
    defs = get_game().defs
    return [
        {
            "good": g,
            "name": defs.name("goods", g, defs_lang(defs)),
            "amount": exact_amount(q, g),
            "unit": defs.unit_name(g, defs_lang(defs)),
        }
        for g, q in sorted(amounts.items())
    ]


# 命令の中身のうち、財の量と 1 単位あたりの値段の項目（W-30）。
# 種類 → (財の項目, 量の項目, 値段の項目)
ORDER_UNITS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "set_price_cap": ("good", (), ("price",)),
    "warehouse_trade": ("good", ("quantity",), ("limit",)),
    "set_warehouse_standing": ("good", ("quantity",), ("limit", "release")),
    "propose_contract": ("good", ("quantity",), ("price",)),
    "open_tender": ("good", ("quantity",), ("cap",)),  # 入札（W-268）
    "bid_tender": ("good", (), ("price",)),
    "set_export_subsidy": ("good", (), ("amount",)),
    "set_import_quota": ("good", ("quantity",), ()),
    "set_export_cap": ("good", ("quantity",), ()),  # 輸出の上限（W-348）
    "send_aid": ("good", ("quantity",), ()),
    "bloc_settings": ("fixed_good", (), ("fixed_price",)),
    "set_official_price": ("good", (), ("price",)),
    "set_retail_price": ("good", (), ("price",)),
    "set_price_floor": ("good", (), ("price",)),
    "load_supplies": ("good", ("quantity",), ()),
}
# 財の項目を持たず、番号で引く契約から財が決まる命令（G-1）。種類 → (契約の番号の項目, 量の項目,
# 値段の項目)。条件の変更の申し込みの中身には財が無いので、変換には契約の財が要る
ORDER_UNITS_BY_CONTRACT: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "propose_contract_change": ("contract", ("quantity",), ("price",)),
}
# 項目の下の配列の各要素に、同じ形で量と値段を持つ命令（W-182）。種類 → (配列の項目, 要素の形)。
# 条約の条項のうち契約だけが財を持つ（財のない条項は、財の項目が文字列でないので素通りする）
CLAUSE_UNITS = ("good", ("quantity",), ("price",))
ORDER_NESTED_UNITS: dict[str, tuple[str, tuple[str, tuple[str, ...], tuple[str, ...]]]] = {
    "propose_treaty": ("clauses", CLAUSE_UNITS),
    "set_export_plan": ("plans", ("good", ("quantity",), ())),  # 輸出の計画（PL-62）
}
# 項目の下に「財 → 量」の表を持つ命令（W-182）。種類 → 項目。備蓄の目標（food などの補給も財）
ORDER_GOOD_MAPS: dict[str, str] = {"set_defense": "reserve"}


# 動かせるが、軽く動かすと戻らない・効きの大きい命令の注意（W-255。手引きの「軽く動かさない数値」と
# 同じ中身）。画面の命令の欄と、命令の定義の API（AI のプレイヤー向け）に出す
ORDER_CAUTIONS = {
    "set_labor_policy": (
        gettext_noop(
            "最低賃金を上げると、それより低い施設の賃金がそこまで上がります。施設の賃金は人手が足りないと"
            "上がり、一度上がると下がらないので、最低賃金を後で戻しても上がった賃金は戻りません。原料や"
            "資材の値段が高いままになり、止まった工場が動き出さないことがあります。"
        )
    ),
    "set_price_cap": (
        gettext_noop(
            "上限を作る費用より低くすると、作る施設が赤字になって作る量を減らし、足りなくなります。"
            "上限を外すと、値段は 1 ターンに値幅ずつしか戻りません。"
        )
    ),
    "set_fx_intervention": (
        gettext_noop(
            "外貨を買う介入は、自国通貨を作って払うのでお金が増え、物価に響きます。前のターンに市場で"
            "売りに出ていなかった通貨は買えず、行政力だけを使います。"
        )
    ),
}


def order_has_units(kind: str) -> bool:
    """命令の中身に、見せる単位で受け取る量か値段があるか。"""
    return (
        kind in ORDER_UNITS
        or kind in ORDER_UNITS_BY_CONTRACT
        or kind in ORDER_NESTED_UNITS
        or kind in ORDER_GOOD_MAPS
    )


def _plain_number(value: float) -> float:
    return int(value) if float(value).is_integer() else value


def _is_number(value: Any) -> bool:
    """単位を直せる数か。大きすぎる数と NaN は直さずに返し、確かめ（check_order）に任せる。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return abs(value) <= MAX_NUMBER


def _unit_value(value: Any, scale: float, is_price: bool, to_game: bool) -> Any:
    """量か値段 1 つを、見せる単位と計算の単位のあいだで直す。数でない値はそのまま。"""
    if not _is_number(value):
        return value
    if is_price:
        return round(value * scale) if to_game else _plain_number(round(value / scale, 6))
    return round(value / scale, 9) if to_game else _plain_number(round(value * scale, 6))


def _flat_units(
    payload: Any, spec: tuple[str, tuple[str, ...], tuple[str, ...]], to_game: bool
) -> Any:
    """財の項目と量・値段の項目が同じ階層にある中身を直す。形の違う中身はそのまま返す。"""
    if not isinstance(payload, dict):
        return payload
    defs = get_game().defs
    good_key, qty_keys, price_keys = spec
    good = payload.get(good_key)
    if not isinstance(good, str) or good not in defs.goods:
        return payload
    scale = defs.display_scale(good)
    out = dict(payload)
    for key in qty_keys + price_keys:
        if key in out:
            out[key] = _unit_value(out[key], scale, key in price_keys, to_game)
    return out


def shown_clause(clause: dict[str, Any]) -> dict[str, Any]:
    """保存された条約の条項（計算の単位）の量と値段を、見せる単位に直す（W-182）。"""
    return _flat_units(clause, CLAUSE_UNITS, to_game=False)


def _contract_good(contract_id: int) -> str | None:
    """契約の番号から、その契約の財を引く（世界の貿易の状態から）。見つからなければ None。"""
    world = m.World.objects.order_by("id").only("ext").first()
    if world is None:
        return None
    state = (world.ext or {}).get(TRADE_KEY) or {}
    for contract in state.get("contracts", []):
        if isinstance(contract, dict) and contract.get("id") == contract_id:
            good = contract.get("good")
            return good if isinstance(good, str) else None
    return None


def _contract_units(
    payload: Any, spec: tuple[str, tuple[str, ...], tuple[str, ...]], to_game: bool
) -> Any:
    """財の項目を持たない中身を、契約から財を引いて直す（G-1）。契約が引けない中身はそのまま返し、
    確かめ（check_order）に任せる。"""
    if not isinstance(payload, dict):
        return payload
    key, qty_keys, price_keys = spec
    contract_id = payload.get(key)
    if not isinstance(contract_id, int) or isinstance(contract_id, bool):
        return payload
    good = _contract_good(contract_id)
    if good is None:
        return payload
    out = _flat_units({**payload, "good": good}, ("good", qty_keys, price_keys), to_game)
    if "good" not in payload and isinstance(out, dict):
        out.pop("good", None)
    return out


def order_payload(kind: Any, payload: Any, to_game: bool) -> Any:
    """命令の中身の量と値段を、見せる単位と計算の単位のあいだで直す（API の出入り口。W-30・W-182）。

    to_game なら打ち込まれた中身（見せる単位）を計算の単位に、そうでなければ計算の単位の中身を見せる
    単位に。丸めないので、命令の列を読んでそのまま送り返しても同じ命令になる（値段は計算の単位の
    整数に丸めて受け取る。倍率 1 の財でも）。形の違う中身はそのまま返し、確かめ（check_order）に
    任せる。どの命令のどの項目を直すかは ORDER_UNITS・ORDER_UNITS_BY_CONTRACT・
    ORDER_NESTED_UNITS・ORDER_GOOD_MAPS（一覧に載っていない命令は直さないので、量か値段を持つ
    命令を足したら一覧にも足す。tests/server/test_display_units.py が見つける）。
    """
    if not isinstance(kind, str) or not isinstance(payload, dict):
        return payload
    out = payload
    if kind in ORDER_UNITS:
        out = _flat_units(out, ORDER_UNITS[kind], to_game)
    if kind in ORDER_UNITS_BY_CONTRACT:
        out = _contract_units(out, ORDER_UNITS_BY_CONTRACT[kind], to_game)
    if kind in ORDER_NESTED_UNITS:
        key, spec = ORDER_NESTED_UNITS[kind]
        if isinstance(out.get(key), list):
            out = {**out, key: [_flat_units(item, spec, to_game) for item in out[key]]}
    if kind in ORDER_GOOD_MAPS:
        key = ORDER_GOOD_MAPS[kind]
        table = out.get(key)
        if isinstance(table, dict):
            defs = get_game().defs
            out = {
                **out,
                key: {
                    good: _unit_value(q, defs.display_scale(good), False, to_game)
                    if good in defs.goods
                    else q
                    for good, q in table.items()
                },
            }
    return out


# マスの施設に出す命令（命令の文に、施設の種類と作る物を添える。W-262）
FACILITY_ORDERS = frozenset(
    {
        "rename_facility",
        "demolish",
        "set_priority",
        "change_recipe",
        "pause_facility",
        "set_accounting",
        "nationalize",
        "privatize",
        "emergency_loan",
        "resolve_bank",
    }
)


class FacilityLabel(NamedTuple):
    """命令の文に添える、マスの施設の表示名（text）と種類（kind）。"""

    text: str
    kind: str


def facility_labels(island: m.Island) -> dict[tuple[int, int], FacilityLabel]:
    """島のマスごとの施設の種類の表示名（作る物を添える。町は除く）と種類。命令の文に使う（W-262）。
    種類は、生産方式の変更の命令の行き先の方式の名前を引くのに使う（方式の名前「default」は
    農場にも火力発電所にもあるので、施設の種類が分からないと「穀物」と出てしまう。
    不具合報告 #12）。"""
    defs = get_game().defs
    housing = fac.housing_kind(get_game().config)
    return {
        (x, y): FacilityLabel(kind_label(defs, kind, recipe), kind)
        for kind, recipe, x, y in island.facilities.exclude(kind=housing)
        .filter(x__gte=0, y__gte=0)
        .values_list("kind", "recipe", "x", "y")
    }


def _build_label(defs: Any, kind: str, recipe: str | None) -> str:
    """建設の命令の文の施設（「農場（穀物・肥料あり）」「鉱山（銅鉱石）」「食品工場・魚から製造」）。"""
    if kind not in defs.facilities:
        return defs.name("facilities", kind, defs_lang(defs))
    recipes = defs.facilities[kind]["recipes"]
    recipe = recipe or ("default" if "default" in recipes else None)  # 書かなければ既定の作り方
    if not recipe or len(recipes) < 2:
        return defs.name("facilities", kind, defs_lang(defs))
    label = kind_label(defs, kind, recipe)
    product = product_of(defs, kind, recipe)
    shown = defs.recipe_name(kind, recipe, defs_lang(defs))
    if not product:  # 作る物は同じで作り方だけ違う（食品工場など）
        return gettext("{label}・{shown}").format(label=label, shown=shown)
    detail = re.fullmatch(re.escape(product) + r" ?[（(](.+)[）)]", shown)
    if detail:  # 「穀物（肥料あり）」
        return gettext("{name}（{product}・{detail}）").format(
            name=defs.name("facilities", kind, defs_lang(defs)),
            product=product,
            detail=detail.group(1),
        )
    return label


def describe_order(
    kind: str,
    payload: dict[str, Any],
    labels: dict[tuple[int, int], FacilityLabel] | None = None,
    executed: bool = False,
) -> str:
    """命令の列に出す、命令の中身の短い説明（量と値段は見せる単位で）。labels（facility_labels）を
    渡すと、施設への命令の文に施設の種類と作る物を添える（W-262）。

    executed は済んだ命令（結果の欄）。建設の命令を「建て増し」と書くかを今の地図で決めると、
    その命令で建った施設を見て新しく建てた命令まで「建て増し」になる（2026-12-06 ChatGPT の
    試し遊び No.12）ので、済んだ命令では地図を見ない。"""
    defs = get_game().defs
    stored = payload  # 条約の条項の説明（clause_summary）は、計算の単位の条項を受け取る
    payload = order_payload(kind, payload, to_game=False)
    name = defs.name("orders", kind, defs_lang(defs))
    where = f"({payload['x']}, {payload['y']})" if "x" in payload and "y" in payload else ""
    label = labels.get((payload["x"], payload["y"])) if where and labels else None
    if label and kind in FACILITY_ORDERS:
        where = f"{label.text} {where}"
    if kind == "build":
        facility = _build_label(defs, payload.get("facility", ""), payload.get("recipe"))
        here = labels.get((payload.get("x"), payload.get("y"))) if labels and not executed else None
        if payload.get("crane"):  # 同じマスへの建て増しと見分ける（公開世界 #31/21）
            facility = message("order_crane", facility=facility)
        elif here and here.kind == payload.get("facility"):
            facility = message("order_expand", facility=facility)
        return f"{name}: {facility} {where}"
    if kind == "explore":
        return f"{name}: {defs.name('goods', payload.get('resource', ''), defs_lang(defs))} {where}"
    if kind == "force_relocate":
        to = f"({payload.get('to_x')}, {payload.get('to_y')})"
        return gettext("{name}: {where} → {to} {count} 人").format(
            name=name, where=where, to=to, count=f"{payload.get('count', 0):,}"
        )
    if kind == "build_housing":
        if "level" in payload:
            return gettext("{name}: {where} {level_name}まで").format(
                name=name,
                where=where,
                level_name=defs.name("settlements", payload["level"], defs_lang(defs)),
            )
        return gettext("{name}: {where} 床 +{floors} 人分").format(
            name=name, where=where, floors=f"{payload.get('floors', 0):,}"
        )
    if kind == "build_infrastructure":
        kind_name = defs.name("infrastructure", payload.get("kind", ""), defs_lang(defs))
        return gettext("{name}: {kind_name} {len} マス").format(
            name=name, kind_name=kind_name, len=len(payload.get("tiles", []))
        )
    if kind in ("build_power_line", "set_no_development"):
        count = len(payload.get("tiles", []))
        if kind == "set_no_development" and not payload.get("value", True):
            return gettext("{name}の解除: {count} マス").format(name=name, count=count)
        return gettext("{name}: {count} マス").format(name=name, count=count)
    if kind == "set_priority":
        return f"{name}: {where} → {payload.get('priority')}"
    if kind == "set_accounting":
        return f"{name}: {where} → {message('accounting_' + payload.get('accounting', ''))}"
    if kind == "pause_facility":
        what = gettext("再開する") if payload.get("resume") else gettext("休止する")
        return f"{name}: {where} → {what}"
    if kind == "change_recipe":
        # 命令には施設の種類がないので、マスの施設（labels）から引く。分からなければ、その名前の
        # 方式を持つ施設が1種類だけのときに限ってそこから引く（「default」などは多くの施設にあり、
        # 先に見つかった農場の「穀物」と出ていた。不具合報告 #12）
        recipe = payload.get("recipe", "")
        owners = [k for k, d in defs.facilities.items() if recipe in d["recipes"]]
        owner = label.kind if label and label.kind in owners else None
        if owner is None and len(owners) == 1:
            owner = owners[0]
        if owner:
            shown = defs.recipe_name(owner, recipe, defs_lang(defs))
        else:
            shown = gettext("基本の作り方") if recipe == "default" else recipe
        return f"{name}: {where} → {shown}"
    if kind in ("rename_island", "rename_facility", "rename_place"):
        new = payload.get("name", "")
        return f"{name}: {where} {quoted(new)}" if where else f"{name}: {quoted(new)}"
    if kind in ("set_taxes", "set_labor_policy", "set_budget"):
        parts = []
        for k, v in payload.items():
            label = message(_POLICY_LABELS.get(k, f"budget_{k}"))
            if k == "dismissal":  # 解雇の決まり（LB-43）は段の名前
                parts.append(f"{label} {message(f'dismissal_{v}')}")
                continue
            parts.append(f"{label} {v:g}%" if k in _PERCENT else f"{label} {v:,}")
        return f"{name}: " + gettext("・").join(parts)
    if kind == "set_warehouse_standing":
        good = payload.get("good", "")
        action = {
            "buy": gettext("毎ターン買う"),
            "sell": gettext("毎ターン売る"),
            "reserve": gettext("備蓄する"),
            "stop": gettext("決まった売り買いをやめる"),
        }.get(payload.get("kind"), "")
        text = gettext("{name}: {goods_name}を{action}").format(
            name=name, goods_name=defs.name("goods", good, defs_lang(defs)), action=action
        )
        if payload.get("kind") != "stop":
            amount = exact_number_text(payload.get("quantity", 0))
            text += f" {amount} {defs.unit_name(good, defs_lang(defs))}"
            if payload.get("limit"):
                text += gettext("（指値 {limit}）").format(limit=f"{payload['limit']:,}")
            if payload.get("release"):
                text += gettext("（放出 {release}）").format(release=f"{payload['release']:,}")
            if payload.get("turns"):
                text += gettext(" {turns}ターン").format(turns=payload["turns"])
        return text
    if kind == "warehouse_trade":
        good = payload.get("good", "")
        side = message("side_" + payload.get("side", ""))
        amount = exact_number_text(payload.get("quantity", 0))
        qty = f"{amount} {defs.unit_name(good, defs_lang(defs))}" if good in defs.goods else ""
        limit = (
            gettext("（指値 {limit}）").format(limit=f"{payload['limit']:,}")
            if payload.get("limit")
            else ""
        )
        return gettext("{name}: {goods_name}を{side} {qty}{limit}").format(
            name=name,
            goods_name=defs.name("goods", good, defs_lang(defs)),
            side=side,
            qty=qty,
            limit=limit,
        )
    if kind in ("nationalize_firm", "privatize_firm"):
        return gettext("{name}: 企業の番号 {firm}").format(name=name, firm=payload.get("firm"))
    if kind == "set_price_cap":
        good = payload.get("good", "")
        return f"{name}: {defs.name('goods', good, defs_lang(defs))} {payload.get('price', 0):,}"
    text = (
        _describe_finance(kind, payload, name, where)
        or _describe_trade(kind, payload, name)
        or _describe_politics(kind, payload, name)
        or _describe_diplomacy(kind, stored, name)
        or _describe_military(kind, payload, name)
    )
    if text:
        return text
    return f"{name} {where}".strip()


def _describe_military(kind: str, payload: dict[str, Any], name: str) -> str:
    """兵の命令（フェーズ4-2）の説明。ほかの命令は ""。"""
    if kind in ("recruit", "conscript", "discharge"):
        return gettext("{name}: {count} 人").format(name=name, count=f"{payload.get('count', 0):,}")
    if kind == "form_unit":
        defs = get_game().defs
        army = payload.get("army", "")
        label = defs.name("army", army, defs_lang(defs)) if army in defs.army else army
        return gettext("{name}: {label}（兵舎 {x}, {y}）").format(
            name=name, label=label, x=payload.get("x"), y=payload.get("y")
        )
    if kind == "move_unit":
        return gettext("{name}: 部隊 {unit} 番 → ({x}, {y})").format(
            name=name, unit=payload.get("unit"), x=payload.get("x"), y=payload.get("y")
        )
    if kind in ("disband_unit", "dig_trench", "stop_unit"):
        return gettext("{name}: 部隊 {unit} 番").format(name=name, unit=payload.get("unit"))
    if kind == "set_neutral_ships":
        return f"{name}: " + (gettext("沈める") if payload.get("sink") else gettext("追い返す"))
    if kind == "set_defense":
        parts = []
        annual, share = payload.get("annual"), payload.get("personnel_share")
        if annual is not None:
            # 分け方を書かない命令は、今の割合のまま（国防費がまだ 0 なら全部が兵の分。set_defense）
            text = (
                gettext("年 {annual}（兵の分 {share}%）")
                if share is not None
                else gettext("年 {annual}（兵の分は今の割合のまま。初めて決めるなら 100%）")
            )
            parts.append(text.format(annual=f"{annual:,}", share=share))
        elif share is not None:
            parts.append(gettext("兵の分 {share}%").format(share=share))
        if payload.get("volunteer_wage") is not None:
            parts.append(
                gettext("志願の賃金 {volunteer_wage}%").format(
                    volunteer_wage=f"{payload['volunteer_wage']:g}"
                )
            )
        if payload.get("reserve"):
            defs = get_game().defs
            goods = gettext("・").join(
                f"{defs.name('goods', g, defs_lang(defs)) if g in defs.goods else g} "
                f"{exact_number_text(q)}"
                for g, q in payload["reserve"].items()
            )
            parts.append(gettext("備蓄の目標（トン）{goods}").format(goods=goods))
        return f"{name}: " + gettext("・").join(parts)
    return ""


def _describe_diplomacy(kind: str, payload: dict[str, Any], name: str) -> str:
    """外交の命令（フェーズ4-1）の説明。ほかの命令は ""。島は番号から名前にする。"""
    if kind == "declare_war":
        text = f"{name}: {island_name(payload.get('target'))}"
        return with_note(text, payload["reason"]) if payload.get("reason") else text
    if kind == "propose_treaty":
        clauses = gettext("・").join(clause_summary(c) for c in payload.get("clauses", []))
        if payload.get("title"):
            title = payload["title"]
            clauses = gettext("「{title}」{clauses}").format(title=title, clauses=clauses)
        return f"{name}: {island_name(payload.get('partner'))} {clauses}"
    if kind in ("sign_treaty", "refuse_treaty", "withdraw_treaty", "denounce_treaty"):
        return gettext("{name}: 条約 {treaty} 番").format(name=name, treaty=payload.get("treaty"))
    return ""


def clause_summary(c: dict[str, Any]) -> str:
    """条約の条項（命令の中身か、保存された条項。どちらも計算の単位）を 1 つの文にする。経済の条項
    （フェーズ4-1 の②）は中身（誰が・何を・いくら）まで書く。島と通貨は番号から名前にする。契約の
    量と値段は見せる単位に直して書く（W-182）。"""
    kind = c.get("type")
    label = message(f"clause_{kind}")
    if kind == "bloc":
        if c.get("bloc") is not None:
            return gettext("{label}（{_bloc_name}に相手を入れる）").format(
                label=label, _bloc_name=_bloc_name(c["bloc"])
            )
        return gettext("{label}（「{name}」をつくる）").format(label=label, name=c.get("name", ""))
    if kind == "contract":
        defs = get_game().defs
        good = c.get("good", "")
        unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
        goods_name = defs.name("goods", good, defs_lang(defs)) if good in defs.goods else good
        currency = currency_name(c["currency"]) if "currency" in c else gettext("売る国の通貨")
        shown = shown_clause(c)
        quantity, price = shown.get("quantity", 0), shown.get("price", 0)
        text = gettext(
            "{label}（{island_name}が{goods_name}を毎ターン {quantity} {unit}、"
            "1{unit} {price}（{currency}）で {turns} ターン）"
        ).format(
            label=label,
            island_name=island_name(c.get("seller")),
            goods_name=goods_name,
            quantity=exact_number_text(quantity),
            unit=unit,
            price=f"{price:,}",
            currency=currency,
            turns=c.get("turns", 0),
        )
        return with_carriage(text, c)
    if kind == "peg":
        return gettext("{label}（{island_name}が相手の通貨 1 を {rate} に固定）").format(
            label=label, island_name=island_name(c.get("pegger")), rate=f"{c.get('rate', 0):g}"
        )
    if kind == "aid":
        currency = currency_name(c["currency"]) if "currency" in c else gettext("払う国の通貨")
        return gettext(
            "{label}（{island_name}が{currency} {amount} を {period} ターンごとに {count} 回）"
        ).format(
            label=label,
            island_name=island_name(c.get("payer")),
            currency=currency,
            amount=f"{c.get('amount', 0):,}",
            period=c.get("period", 1),
            count=c.get("count", 1),
        )
    if kind == "refugees":
        return gettext("{label}（{island_name}が受け入れる）").format(
            label=label, island_name=island_name(c.get("host"))
        )
    return label


def with_carriage(text: str, terms: dict[str, Any]) -> str:
    """契約の条件の文に、売る国が船を手配すること（SH-02）を添える。何も選んでいない条件と、いつもの
    とおり買う国が手配する条件は、そのまま。"""
    if terms.get("carriage") != "seller":
        return text
    return gettext("・").join([text, str(CARRIAGES["seller"])])


def _describe_trade(kind: str, payload: dict[str, Any], name: str) -> str:
    """貿易の命令（フェーズ3-1）の説明。ほかの命令は ""。島と通貨は番号から名前にする。"""
    defs = get_game().defs
    bloc = _bloc_name(payload["bloc"]) if "bloc" in payload else ""
    if kind == "create_bloc":
        entry = gettext("誰でも入れる") if payload.get("open", True) else gettext("加盟は承認制")
        return gettext("{name}: 「{bloc}」（{entry}）").format(
            name=name, bloc=payload.get("name", ""), entry=entry
        )
    if kind in ("join_bloc", "leave_bloc", "take_over_bloc"):
        return f"{name}: {bloc}"
    if kind == "bloc_settings":
        parts = []
        if "open" in payload:
            parts.append(gettext("誰でも入れる") if payload["open"] else gettext("加盟は承認制"))
        if "currency" in payload:
            parts.append(
                gettext("決済通貨を{currency_name}に").format(
                    currency_name=currency_name(payload["currency"])
                )
            )
        if "approve" in payload:
            parts.append(
                gettext("{island_name}の加盟を承認").format(
                    island_name=island_name(payload["approve"])
                )
            )
        if "no_tariff" in payload:
            parts.append(
                gettext("圏内の関税をなくす")
                if payload["no_tariff"]
                else gettext("圏内の関税を認める")
            )
        if "fixed_good" in payload:
            good = payload["fixed_good"]
            price = payload.get("fixed_price", 0)
            unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
            text = (
                gettext("{name}の値段を1{unit}あたり {price} に固定")
                if price
                else gettext("{name}の値段の固定をやめる")
            )
            parts.append(
                text.format(
                    name=defs.name("goods", good, defs_lang(defs)), unit=unit, price=f"{price:,}"
                )
            )
        return f"{name}: {bloc} " + gettext("・").join(parts)
    if kind == "transfer_bloc":
        return f"{name}: {bloc} → {island_name(payload.get('to'))}"
    if kind == "propose_contract":
        good = payload.get("good", "")
        unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
        side = SIDES.get(payload.get("side", ""), "")
        currency = (
            currency_name(payload["currency"]) if "currency" in payload else gettext("自国通貨")
        )
        delivery = DELIVERIES.get(payload.get("delivery", ""), "")
        period = (
            gettext("無期限")
            if payload.get("indefinite")
            else gettext("{turns} ターン").format(turns=payload.get("turns", 0))
        )
        delivery_part = with_carriage(gettext("・") + delivery if delivery else "", payload)
        return gettext(
            "{name}: {partner}に{goods_name}を毎ターン {quantity} {unit}{side}"
            "（1{unit} {price}・{currency}・{period}{delivery_part}）"
        ).format(
            name=name,
            partner=island_name(payload.get("partner")),
            goods_name=defs.name("goods", good, defs_lang(defs)),
            quantity=exact_number_text(payload.get("quantity", 0)),
            unit=unit,
            side=side,
            price=f"{payload.get('price', 0):,}",
            currency=currency,
            period=period,
            delivery_part=delivery_part,
        )
    if kind == "accept_contract" and payload.get("delivery") in DELIVERIES:
        return gettext("{name}: 契約 {contract} 番（{delivery}）").format(
            name=name, contract=payload.get("contract"), delivery=DELIVERIES[payload["delivery"]]
        )
    if kind in ("accept_contract", "cancel_contract"):
        return gettext("{name}: 契約 {contract} 番").format(
            name=name, contract=payload.get("contract")
        )
    if kind == "set_contract_delivery" and payload.get("delivery") in DELIVERIES:
        return gettext("{name}: 契約 {contract} 番（{delivery}）").format(
            name=name, contract=payload.get("contract"), delivery=DELIVERIES[payload["delivery"]]
        )
    if kind == "propose_contract_change":
        parts = []
        if payload.get("quantity") is not None:
            quantity = exact_number_text(payload["quantity"])
            parts.append(gettext("量 {quantity}").format(quantity=quantity))
        if payload.get("price") is not None:
            parts.append(gettext("値段 {price}").format(price=f"{payload['price']:,}"))
        if payload.get("indefinite"):
            parts.append(gettext("無期限"))
        elif payload.get("turns") is not None:
            parts.append(gettext("期間 {turns} ターン").format(turns=payload["turns"]))
        if payload.get("carriage") in CARRIAGES:
            parts.append(str(CARRIAGES[payload["carriage"]]))
        detail = gettext("・").join(parts) if parts else gettext("申し込みの取り下げ")
        return gettext("{name}: 契約 {contract} 番（{detail}）").format(
            name=name, contract=payload.get("contract"), detail=detail
        )
    if kind in ("accept_contract_change", "refuse_contract_change"):
        return gettext("{name}: 変更 {change} 番").format(name=name, change=payload.get("change"))
    return _describe_tender(kind, payload, name) or _describe_policy(kind, payload, name)


TENDER_CHOICES = {
    "collect": gettext_lazy("取る"),
    "forgive": gettext_lazy("許す"),
    "terminate": gettext_lazy("取ったうえで契約をやめる"),
}


def _describe_tender(kind: str, payload: dict[str, Any], name: str) -> str:
    """入札の命令（W-268）の説明。ほかの命令は ""。"""
    if kind == "cancel_tender":
        return gettext("{name}: 入札 {tender} 番").format(name=name, tender=payload.get("tender"))
    if kind == "settle_tender_default":
        return gettext("{name}: 契約 {contract} 番の罰金を{choice}").format(
            name=name,
            contract=payload.get("contract"),
            choice=TENDER_CHOICES.get(payload.get("choice"), ""),
        )
    if kind == "bid_tender" and payload.get("price") is None:
        return gettext("{name}: 入札 {tender} 番の札を取り下げる").format(
            name=name, tender=payload.get("tender")
        )
    if kind not in ("open_tender", "bid_tender"):
        return ""
    defs = get_game().defs
    good = payload.get("good", "")
    unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
    if kind == "bid_tender":
        return gettext("{name}: 入札 {tender} 番に 1{unit} {price}").format(
            name=name, tender=payload.get("tender"), unit=unit, price=f"{payload['price']:,}"
        )
    text = gettext(
        "{name}: {good}を毎ターン {quantity} {unit}、{turns} ターン"
        "（上限 1{unit} {cap}・{deadline} ターン後に締め切り）"
    ).format(
        name=name,
        good=defs.name("goods", good, defs_lang(defs)) if good in defs.goods else good,
        quantity=exact_number_text(payload.get("quantity", 0)),
        unit=unit,
        turns=payload.get("turns", 0),
        cap=f"{payload.get('cap', 0):,}",
        deadline=payload.get("deadline", 0),
    )
    delivery = DELIVERIES.get(payload.get("delivery"), "")
    if delivery:
        text = gettext("{text}（{delivery}）").format(text=text, delivery=delivery)
    return with_carriage(text, payload)


def _describe_policy(kind: str, payload: dict[str, Any], name: str) -> str:
    """産業政策と国際金融の命令（フェーズ3-3）の説明。ほかの命令は ""。"""
    defs = get_game().defs
    good = payload.get("good", "")
    good_name = defs.name("goods", good, defs_lang(defs)) if good else ""
    unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
    if kind == "set_tariff":
        rate = payload.get("rate", 0)
        return (
            f"{name}: {good_name} {rate:g}%"
            if rate
            else gettext("{name}をやめる: {good_name}").format(name=name, good_name=good_name)
        )
    if kind == "set_export_subsidy":
        amount = payload.get("amount", 0)
        if not amount:
            return gettext("{name}をやめる: {good_name}").format(name=name, good_name=good_name)
        return gettext("{name}: {good_name} 1{unit}あたり {amount}").format(
            name=name, good_name=good_name, unit=unit, amount=f"{amount:,}"
        )
    if kind in ("set_import_quota", "set_export_cap"):
        if "quantity" not in payload:
            return gettext("{name}をやめる: {good_name}").format(name=name, good_name=good_name)
        if kind == "set_export_cap" and not payload["quantity"]:
            return gettext("{name}: {good_name} 輸出しない").format(name=name, good_name=good_name)
        quantity = exact_number_text(payload["quantity"])
        return gettext("{name}: {good_name} 1ターン {quantity} {unit}まで").format(
            name=name, good_name=good_name, quantity=quantity, unit=unit
        )
    if kind == "set_ship_lending":
        return f"{name}: " + (gettext("貸す") if payload.get("lend") else gettext("貸さない"))
    if kind == "set_embargo":
        what = good_name or gettext("すべての財")
        verb = gettext("やめる") if payload.get("lift") else gettext("始める")
        return gettext("{name}を{verb}: {island_name}（{what}）").format(
            name=name, verb=verb, island_name=island_name(payload.get("partner")), what=what
        )
    if kind == "send_aid":
        partner = island_name(payload.get("partner"))
        if good:
            return gettext(
                "{name}: {partner}に{good_name}を毎ターン {quantity} {unit}（{turns} ターン）"
            ).format(
                name=name,
                partner=partner,
                good_name=good_name,
                quantity=exact_number_text(payload.get("quantity", 0)),
                unit=unit,
                turns=payload.get("turns", 0),
            )
        currency = (
            currency_name(payload["currency"]) if "currency" in payload else gettext("自国通貨")
        )
        return gettext("{name}: {partner}に {amount}（{currency}）").format(
            name=name, partner=partner, amount=f"{payload.get('amount', 0):,}", currency=currency
        )
    if kind == "set_capital_controls":
        return f"{name}: {CAPITAL_CONTROLS.get(payload.get('mode', ''), '')}"
    if kind == "set_bank_bond_ban":  # 市中銀行が国債を新しく買わない国（FX-120）
        verb = gettext("やめる") if payload.get("lift") else gettext("始める")
        return gettext("{name}を{verb}: {island_name}").format(
            name=name, verb=verb, island_name=island_name(payload.get("issuer"))
        )
    if kind in ("set_fx_intervention", "set_foreign_bonds"):
        amount = payload.get("amount", 0)
        if kind == "set_fx_intervention":
            target = currency_name(payload.get("currency"))
        else:
            holder = HOLDERS.get(payload.get("holder", ""), "")
            target = gettext("{holder}が{island_name}の国債").format(
                holder=holder, island_name=island_name(payload.get("issuer"))
            )
        if not amount:
            return gettext("{name}をやめる: {target}").format(name=name, target=target)
        side = gettext("買う") if amount > 0 else gettext("売る")
        return gettext("{name}: {target}を毎ターン {amount} {side}").format(
            name=name, target=target, amount=f"{abs(amount):,}", side=side
        )
    if kind == "set_fx_peg":
        currency = currency_name(payload.get("currency"))
        rate = payload.get("rate", 0)
        if not rate:
            return gettext("{name}をやめる: {currency}").format(name=name, currency=currency)
        return gettext("{name}: {currency} 1 = 自国通貨 {rate}").format(
            name=name, currency=currency, rate=f"{rate:g}"
        )
    return ""


def _describe_politics(kind: str, payload: dict[str, Any], name: str) -> str:
    """政治と計画の命令（フェーズ3-4）の説明。ほかの命令は ""。"""
    defs = get_game().defs
    if kind == "set_press":
        return f"{name}: {message('press_' + payload.get('mode', ''))}"
    if kind == "set_immigration":
        text = f"{name}: {message('immigration_' + payload.get('mode', ''))}"
        if payload.get("cap"):
            text += gettext("（1年に住民の {cap}% まで）").format(cap=f"{payload['cap'] / 100:g}")
        return text
    if kind == "set_emigration":
        text = f"{name}: {message('emigration_' + payload.get('mode', ''))}"
        if payload.get("mode") == "permit":
            text += gettext("（1年に住民の {quota}% まで）").format(
                quota=f"{payload.get('quota', 0) / 100:g}"
            )
        return text
    if kind == "amend_constitution":
        chosen = [payload[a] for a in ("politics", "head_of_state") if a in payload]
        return f"{name}: " + gettext("・").join(
            defs.name("regimes", r, defs_lang(defs)) for r in chosen
        )
    if kind == "change_economy":
        return f"{name}: {defs.name('regimes', payload.get('economy', ''), defs_lang(defs))}"
    if kind == "mobilize_labor":
        return gettext("{name}を{verb}").format(
            name=name, verb=gettext("始める") if payload.get("on") else gettext("やめる")
        )
    if kind == "rename_leader":
        return f"{name}: {quoted(payload.get('name', ''))}"
    if kind in ("set_official_price", "set_retail_price", "set_price_floor"):
        good = defs.name("goods", payload.get("good", ""), defs_lang(defs))
        price = payload.get("price", 0)
        if not price:
            return gettext("{name}: {good}を{verb}").format(
                name=name,
                good=good,
                verb=gettext("なくす") if kind == "set_price_floor" else gettext("上書きをやめる"),
            )
        return f"{name}: {good} {price:,}"
    if kind == "review_official_prices":
        goods = [defs.name("goods", g, defs_lang(defs)) for g in payload.get("goods", [])]
        return f"{name}: " + (
            gettext("・").join(goods) or gettext("命令で決めた値段のない財すべて")
        )
    if kind == "set_official_price_rules":
        parts = []
        if "band" in payload:
            parts.append(gettext("見直す幅 ±{band}%").format(band=payload["band"]))
        if "held" in payload:
            held = gettext("・").join(
                defs.name("goods", g, defs_lang(defs)) for g in payload["held"]
            ) or gettext("なし")
            parts.append(gettext("小売を据え置く財 {held}").format(held=held))
        return f"{name}: " + gettext("、").join(parts)
    if kind == "set_priority_industries":
        names = [defs.name("industries", i, defs_lang(defs)) for i in payload.get("industries", [])]
        return f"{name}: " + (gettext("・").join(names) or gettext("なし"))
    if kind == "set_staff_plan":
        rows = []
        for entry in payload.get("plans", []):
            where = (
                defs.name("facilities", entry["kind"], defs_lang(defs))
                if "kind" in entry
                else f"({entry.get('x')}, {entry.get('y')})"
            )
            cap = entry.get("cap")
            cap_text = (
                gettext("枠を外す") if cap is None else gettext("{cap} 人").format(cap=f"{cap:,}")
            )
            rows.append(f"{where} {cap_text}")
        return f"{name}: " + gettext("、").join(rows)
    if kind == "set_export_plan":
        rows = []
        for entry in payload.get("plans", []):
            good = entry.get("good", "")
            label = defs.name("goods", good, defs_lang(defs)) if good in defs.goods else good
            qty = entry.get("quantity", 0)
            unit = defs.unit_name(good, defs_lang(defs)) if good in defs.goods else ""
            amount = f"{exact_number_text(qty)} {unit}"
            rows.append(f"{label} {gettext('輸出しない') if not qty else amount}")
        every = gettext("名指しをやめる（全部の財を自動で選ぶ）")
        return f"{name}: " + (gettext("、").join(rows) or every)
    return ""


CAPITAL_CONTROLS = {
    "free": gettext_lazy("自由"),
    "official": gettext_lazy("政府と中央銀行だけ"),
    "closed": gettext_lazy("禁止"),
}
HOLDERS = {"gov": gettext_lazy("政府"), "cb": gettext_lazy("中央銀行")}


SIDES = {"sell": gettext_lazy("売る"), "buy": gettext_lazy("買う")}
# 契約で届いた物の行き先（hakoniwa_core/trade/contracts.py）
DELIVERIES = {
    "market": gettext_lazy("届いた物は市場に出す"),
    "warehouse": gettext_lazy("届いた物は国の倉庫に置く"),
}
# 契約の荷の船を手配して、運賃を払う側（SH-02。hakoniwa_core/trade/contracts.py）。値段に運賃が
# 入っているかは、買い手と売り手のどちらにも大事なので、いつも添える
CARRIAGES = {
    "buyer": gettext_lazy("買う国が船を手配（運賃は別）"),
    "seller": gettext_lazy("売る国が船を手配（値段は運賃込み）"),
}


def _bloc_name(bloc_id: Any) -> str:
    """貿易圏の名前（世界の貿易の状態 World.ext["trade"] から）。見つからなければ番号。"""
    world = m.World.objects.order_by("id").first()
    blocs = ((world.ext or {}).get(TRADE_KEY) or {}).get("blocs", []) if world else []
    for b in blocs:
        if b.get("id") == bloc_id:
            return quoted(b.get("name", ""))
    return gettext("貿易圏 {bloc_id} 番").format(bloc_id=bloc_id)


def island_name(island_id: Any) -> str:
    row = m.Island.objects.filter(pk=island_id).values_list("name", flat=True).first()
    return row if row is not None else gettext("島 {island_id}").format(island_id=island_id)


def currency_names() -> dict[int, str]:
    """通貨（番号は島の番号）の名前。同じ名前の通貨がほかの島にもあれば国名を前に付ける。"""
    names = {
        i: (name, (names or {}).get("currency", name))
        for i, name, names in m.Island.objects.values_list("id", "name", "names")
    }
    return currency_labels(names)


def currency_name(island_id: Any) -> str:
    """通貨 island_id（currency_names）の名前。島がなければ番号。"""
    try:
        return currency_names()[int(island_id)]
    except (TypeError, ValueError, KeyError):
        return gettext("通貨 {island_id}").format(island_id=island_id)


def currency_symbol(island_id: Any) -> str:
    """通貨（番号は島の番号）の記号。島がないか記号がなければ ""。"""
    try:
        key = int(island_id)
    except (TypeError, ValueError):
        return ""
    names = m.Island.objects.filter(pk=key).values_list("names", flat=True).first()
    return (names or {}).get("currency_symbol", "")


def _describe_finance(kind: str, payload: dict[str, Any], name: str, where: str) -> str:
    """銀行・国債・企業の命令（フェーズ2-2）の説明。ほかの命令は ""。"""
    defs = get_game().defs
    if kind == "set_zone":
        count = len(payload.get("tiles", []))
        if payload.get("zone") == "none":
            return gettext("{name}の解除: {count} マス").format(name=name, count=count)
        return gettext("{name}: {message} {count} マス").format(
            name=name, message=message("zone_" + payload.get("zone", "")), count=count
        )
    if kind == "set_subsidy":
        subsidy = gettext("{message}・{_subsidy_target}").format(
            message=message("subsidy_" + payload.get("kind", "")),
            _subsidy_target=_subsidy_target(payload),
        )
        if not payload.get("rate"):
            return gettext("{name}: {subsidy}をやめる").format(name=name, subsidy=subsidy)
        return gettext("{name}: {subsidy} {rate}% {turns} ターン").format(
            name=name, subsidy=subsidy, rate=f"{payload['rate']:g}", turns=payload.get("turns", 0)
        )
    if kind == "set_monetary_policy":
        parts = []
        if "policy_rate" in payload:
            parts.append(
                gettext("政策金利 {policy_rate}%").format(policy_rate=f"{payload['policy_rate']:g}")
            )
        if "bond_trade" in payload:
            parts.append(bond_trade_text(payload["bond_trade"]))
        return f"{name}: " + gettext("・").join(parts)
    if kind == "set_central_bank_independence":
        return f"{name}: " + (
            gettext("独立させる") if payload.get("independent") else gettext("政府の下に戻す")
        )
    if kind == "set_bond_policy":
        parts = []
        if payload.get("unsold"):
            parts.append(
                gettext("売れ残りは{message}").format(
                    message=message("bond_unsold_" + payload["unsold"])
                )
            )
        for key, label in (
            ("issue", gettext("追加の入札")),
            ("underwrite", gettext("中央銀行の直接の引き受け")),
        ):
            if payload.get(key):
                term = payload.get(f"{key}_term")
                text = f"{label} {payload[key]:,}"
                if term:
                    text = with_note(text, defs.name("finance", term, defs_lang(defs)))
                parts.append(text)
        terms = payload.get("terms") or {}
        total = sum(terms.values())
        if total > 0:
            shares = gettext("、").join(
                f"{defs.name('finance', t, defs_lang(defs))} {share * 100 / total:.0f}%"
                for t, share in terms.items()
                if share
            )
            parts.append(gettext("期間の割合（{shares}）").format(shares=shares))
        return f"{name}: " + gettext("・").join(parts) if parts else name
    if kind == "set_bond_payment":
        return f"{name}: " + (
            gettext("止める（債務不履行）") if payload.get("stop") else gettext("再開する")
        )
    if kind == "set_public_works":
        parts = []
        if "auto" in payload:
            parts.append(
                gettext("役所の決まった事業を")
                + (gettext("始める") if payload["auto"] else gettext("止める"))
            )
        if "upkeep_priority" in payload:
            parts.append(
                gettext("維持の優先度 {upkeep_priority}").format(
                    upkeep_priority=payload["upkeep_priority"]
                )
            )
        if "build_priority" in payload:
            parts.append(
                gettext("新しい工事の優先度 {build_priority}").format(
                    build_priority=payload["build_priority"]
                )
            )
        return f"{name}: " + gettext("・").join(parts)
    if kind == "set_warehouse_release":
        return f"{name}: " + (gettext("始める") if payload.get("auto") else gettext("止める"))
    if kind == "set_bank_policy":
        parts = []
        if payload.get("entry"):
            parts.append(
                gettext("民間銀行の参入 {message}").format(
                    message=message("bank_entry_" + payload["entry"])
                )
            )
        if "deposit_insurance" in payload:
            parts.append(
                gettext("預金保護の上限 {insurance_text}").format(
                    insurance_text=insurance_text(payload["deposit_insurance"])
                )
            )
        return f"{name}: " + gettext("・").join(parts)
    if kind == "set_retail_policy":
        parts = []
        if payload.get("large_store"):
            parts.append(
                gettext("百貨店の出店 {message}").format(
                    message=message("large_store_" + payload["large_store"])
                )
            )
        if payload.get("approve"):
            parts.append(gettext("出店の申請を許す"))
        return f"{name}: " + gettext("・").join(parts)
    if kind == "grant_exchange_license" and payload.get("revoke"):
        return f"{name}: " + pgettext("証券取引所の許可", "取り消し")
    if kind == "emergency_loan":
        amount = payload.get("amount", 0)
        return f"{name}: {where} " + (
            gettext("上限 {amount}").format(amount=f"{amount:,}") if amount else gettext("取り消し")
        )
    if kind == "resolve_bank":
        return f"{name}: {where} {message('resolution_' + payload.get('method', ''))}"
    return ""


def bond_trade_text(amount: int) -> str:
    """中央銀行が毎ターン国債を売り買いする額（マイナスは売る）の文。"""
    if amount > 0:
        return gettext("中央銀行が国債を毎ターン {amount} 買う").format(amount=f"{amount:,}")
    if amount < 0:
        return gettext("中央銀行が国債を毎ターン {sold} 売る").format(sold=f"{-amount:,}")
    return gettext("中央銀行の国債の売買なし")


def insurance_text(limit: int) -> str:
    """預金保護の上限額（-1 は無制限）の文。"""
    return (
        gettext("無制限") if limit < 0 else gettext("1人あたり {limit}").format(limit=f"{limit:,}")
    )


_PERCENT = (
    "income_tax",
    "corporate_tax",
    "consumption_tax",
    "unemployment_benefit",
    "child_allowance",
)
# 政策の命令の中身の項目の表示名（messages.yaml のキー）
_POLICY_LABELS = {
    "income_tax": "policy_income_tax",
    "corporate_tax": "policy_corporate_tax",
    "consumption_tax": "policy_consumption_tax",
    "minimum_wage": "policy_minimum_wage",
    "unemployment_benefit": "policy_unemployment_benefit",
    "dismissal": "policy_dismissal",
    "child_allowance": "policy_child_allowance",
}


def warehouse_standing(island) -> dict[str, Any]:
    """設定と前ターンの結果を画面・AI 共通の単位に直す。持ち主だけに渡す。"""
    from hakoniwa_core.units import from_milli

    state = (island.economy or {}).get("ext", {}).get("warehouse_standing", {})
    out = {}
    reasons = {
        "budget": gettext("予算"),
        "treasury": gettext("国庫"),
        "stock": gettext("倉庫に残りがない（工事の資材と、もう市場に出した物は除く）"),
        "military": gettext("軍の備え"),
    }
    # 前のターンに休んだわけ（AI 接続の試しで「opposite」だけが出て、わけが読めなかった。12-06）
    paused = {
        "manual": gettext("このターンに国の倉庫の売り買いの命令があったので休みました"),
        "opposite": gettext(
            "国の倉庫が同じ物を反対向きに出した（穀物の備蓄の入れ替え・放出の売りなど）ので休みました"
        ),
    }
    for good, item in sorted(state.items()):
        payload = {
            "good": good,
            "kind": item["kind"],
            "quantity": from_milli(item["quantity"]),
            "limit": item["limit"],
            "release": item["release"],
        }
        row = order_payload("set_warehouse_standing", payload, to_game=False)
        row["remaining"] = (
            max(0, item["expires"] - island.world.turn) if item.get("expires") is not None else None
        )
        row["name"] = get_game().defs.name("goods", good, defs_lang(get_game().defs))
        row["text"] = describe_order("set_warehouse_standing", payload)
        row["text"] += (
            gettext("・残り {remaining}ターン").format(remaining=row["remaining"])
            if row["remaining"] is not None
            else gettext("・止めるまで")
        )
        if "last" in item:
            last = dict(item["last"])
            for key in ("offered", "filled"):
                last[key] = amount(last[key], good)
            last["reason_name"] = reasons.get(last.get("reason"), "")
            if last.get("paused"):
                last["paused_name"] = paused.get(last["paused"], "")
            row["last"] = last
        out[good] = row
    return out


def _short_number(value: Any) -> str:
    """量や値段を 3 けた区切りで。小数は末尾の 0 を落とす（1,000・0.05・38,000.5）。"""
    if not _is_number(value):
        return str(value)
    if float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.3f}".rstrip("0").rstrip(".")


def standing_short(row: dict[str, Any]) -> str:
    """市場の一覧に出す決まった売り買いの短い文（売る 1,000 トン・指値 38,000 など）。

    row は warehouse_standing の 1 行（見せる単位）。一覧の欄が長く表が横に伸びていたので、
    向き・量・指値と放出だけにし、残りのターンと前のターンの結果は資源のページで見る
    （掲示板 t/25 #17・#23、倭国さんのまとめ Q.2086）。
    """
    defs = get_game().defs
    good = row.get("good", "")
    action = {
        "buy": gettext("買う"),
        "sell": gettext("売る"),
        "reserve": gettext("備蓄"),
    }.get(row.get("kind"), "")
    unit = defs.unit_name(good, defs_lang(defs))
    text = f"{action} {_short_number(row.get('quantity', 0))} {unit}"
    if row.get("limit"):
        text += gettext("・指値 {limit}").format(limit=_short_number(row["limit"]))
    if row.get("release"):
        text += gettext("・放出 {release}").format(release=_short_number(row["release"]))
    return text


def policy_view(island, mine: bool = True) -> dict[str, Any]:
    """島の今の政策（税率と失業手当は %、予算と最低賃金はお金）。命令の入力の初めの値に使う。"""
    policy = island.policy or {}
    budget_items = funds.budget_items(get_game().config)
    budget = policy.get("budget", {})
    return {
        "income_tax": policy.get("income_tax", 0) / 100,
        "corporate_tax": policy.get("corporate_tax", 0) / 100,
        "consumption_tax": policy.get("consumption_tax", 0) / 100,
        "minimum_wage": policy.get("minimum_wage", 0),
        "unemployment_benefit": policy.get("unemployment_benefit", 0) / 100,
        **dismissal_view(island),
        **child_allowance_view(island),
        "budget": {
            item: {"name": message(f"budget_{item}"), "amount": budget.get(item, 0)}
            for item in budget_items
        },
        # 役所の決まった事業（W-186 回4。命令 set_public_works で止めていなければ動く）
        "public_works_auto": not (island.economy or {}).get("infra", {}).get("auto_off"),
        # 備蓄の放出の決まり（2026-10-31。命令 set_warehouse_release で止めていなければ動く）
        "warehouse_release": policy.get("warehouse_release", True),
        **({"warehouse_standing": warehouse_standing(island)} if mine else {}),
        # 公共料金の上限は見せる単位 1 つあたり（W-30）
        "price_cap": {g: price(g, p) for g, p in policy.get("price_cap", {}).items()},
        # 体制で出せない命令は、押す前に分かるように（12-06 ChatGPT の画面の試し遊び。労働の動員は
        # 全体主義だけ。押して初めて「全体主義だけです」と出ていた）
        "can_mobilize": bool(
            politics.traits(SimpleNamespace(regime=island.regime or {}), get_game().defs).get(
                "mobilization", False
            )
        ),
        **finance_policy_view(island),
    }


def dismissal_view(island) -> dict[str, Any]:
    """解雇の決まり（LB-43）: 決めた段（"" は経済体制の既定）・既定の段・段ごとの名前と決まり
    （1か月に減らせる割合 %・解雇手当の月数）。"""
    game = get_game()
    chosen = (island.policy or {}).get("dismissal", "")
    regime = game.defs.regimes.get((island.regime or {}).get("economy", ""), {})
    default = str(regime.get("dismissal", "weak"))
    table = game.config.get("labor.dismissal")
    return {
        "dismissal": chosen,
        "dismissal_default": default,
        "dismissal_choices": {k: message(f"dismissal_{k}") for k in table},
        "dismissal_terms": {
            k: {"rate": round(v["rate"] * 100, 1), "months": v["months"]} for k, v in table.items()
        },
        "dismissal_attrition": round(game.config.get("labor.attrition") * 100, 1),
    }


def child_allowance_view(island) -> dict[str, Any]:
    """子育ての手当（PO-77。切り替えが切なら空）: 今の率 child_allowance と、決められる上限
    child_allowance_max（どちらも %）、上限まで払った時の 1 年の額 child_allowance_max_cost と、
    その説明 child_allowance_text（額は率に比例する。いまの人口と平均賃金で数える）。"""
    config = get_game().config
    if not family.enabled(config):
        return {}
    top = to_basis(config.get("population.child_allowance.max"))
    out: dict[str, Any] = {
        "child_allowance": (island.policy or {}).get("child_allowance", 0) / 100,
        "child_allowance_max": top / 100,
    }
    state = island_from_row(island)
    if not state.has_economy:
        return out
    cost = family.monthly_cost(state, config, top) * TURNS_PER_YEAR
    currency = (island.names or {}).get("currency_symbol", "")
    out["child_allowance_max_cost"] = cost
    out["child_allowance_text"] = gettext(
        "子ども 1 人に毎月、平均賃金の {top}% まで払えます。{top}% なら 1 年に約 {cost}"
        "（いまの人口と賃金で。額は率に比例します）。"
        "税を上げずに払うと、物価が上がりやすくなります。"
    ).format(top=f"{top / 100:g}", cost=money_text(cost, currency))
    return out


def finance_policy_view(island) -> dict[str, Any]:
    """島の今の金融の政策（フェーズ2-2）。金利は %、国債の期間の割合は %。

    民間銀行の参入を決めていなければ（""）、経済体制の既定を bank_entry_default に入れる。
    """
    game = get_game()
    defs = game.defs
    p: Policy = build(Policy, island.policy or {})
    economy = island.economy or {}
    finance = economy.get("finance", {})
    regime = defs.regimes.get((island.regime or {}).get("economy", ""), {})
    entry_default = str(regime.get("bank_entry", "closed"))
    shares = p.bond_terms or {
        term: round(share * BASIS) for term, share in game.config.get("bonds.auto_terms").items()
    }
    total = sum(shares.values()) or 1
    # 中央銀行の独立を切り替えた後は、しばらく戻せない（次のターンの命令で戻せるようになるターン）
    lock = game.config.get("central_bank.switch_lock_turns")
    switched = finance.get("cb_switched")
    unlock = switched + lock if switched is not None else None
    since = finance.get("default_turn")
    exclusion = game.config.get("bonds.default_exclusion_turns")
    closed_until = since + exclusion - 1 if since is not None else -1
    # 証券取引所（設計書 16 SM-04）: 株式市場が切の世界と、お金の経済が始まる前の島では、取引所の
    # 命令はどれも通らない。民営の参入なし・許した印なしと同じに扱い、欄を出さない
    has_economy = economy.get("started") is not None
    stocks_on = bool(game.config.get("stocks.enabled")) and has_economy
    private = str(regime.get("private_entry", "none")) if stocks_on else "none"
    licensed = stocks_on and bool((finance.get("stocks") or {}).get("license"))
    has_exchange = (
        stocks_on and island.facilities.filter(kind=game.config.get("stocks.facility")).exists()
    )
    return {
        "has_economy": has_economy,
        "planned": regime.get("owner") == OWNER_STATE,  # 計画経済（倒産も民間の参入もない）
        "policy_rate": p.policy_rate * 100 / BASIS,
        "cb_independent": p.cb_independent,
        "cb_lock_turns": lock,
        "cb_unlock_turn": unlock if unlock is not None and unlock > island.world.turn + 1 else None,
        "cb_bond_trade": p.cb_bond_trade,
        "cb_bond_trade_text": bond_trade_text(p.cb_bond_trade),
        "bond_unsold": p.bond_unsold,
        "bond_unsold_choices": {k: message(f"bond_unsold_{k}") for k in (UNDERWRITE, CUT)},
        "bond_terms": {
            term: {
                "name": defs.name("finance", term, defs_lang(defs)),
                "turns": t["turns"],
                "share": round(shares.get(term, 0) * 100 / total, 1),
            }
            for term, t in defs.bond_terms().items()
        },
        "bonds": island.bonds.count(),  # 国債の銘柄の数
        "default_turn": finance.get("default_turn"),  # 最後に債務不履行になったターン
        # 債務不履行の後、銀行が国債を買わない最後のターン（次のターンもそうなら）
        "bonds_closed_until": closed_until if closed_until > island.world.turn else None,
        # 債務不履行の罰（利払いと償還を止める命令の説明に出す）
        "default_premium": round(game.config.get("bonds.default_premium") * 100, 2),
        "default_decay": game.config.get("bonds.default_decay_turns"),
        "default_exclusion": game.config.get("bonds.default_exclusion_turns"),
        "default_crunch": game.config.get("banking.default_crunch_turns"),
        "bank_entry": p.bank_entry,
        "bank_entry_default": entry_default,
        "bank_entry_choices": {k: message(f"bank_entry_{k}") for k in BANK_ENTRY},
        "bank_license": bool(finance.get("bank_license")),  # 免許を出して開業を待っている
        # 民間の証券取引所を許していて、取り消せる（設計書 16 SM-04）
        "exchange_license": licensed,
        # 島の画面の「金融の命令」に並べる取引所の欄: 国営の取引所を開く欄は、民営の企業のある体制で
        # 取引所がまだない島だけ。許可の欄は許可制の島（混合経済）で取引所がまだない間と、許した印が
        # 残っている間（取り消せる）だけ。市場経済は許可が要らないので出さない
        "exchange_forms": {
            "open": private != "none" and not has_exchange,
            "license": licensed or (private not in ("none", "any") and not has_exchange),
        },
        "deposit_insurance": p.deposit_insurance,
        "deposit_insurance_text": insurance_text(p.deposit_insurance),
        # 大きな店（百貨店）の出店の規制（回7）と、許すのを待っている申請
        "large_store": p.large_store or retail.NONE,
        "large_store_choices": {
            k: message(f"large_store_{k}") for k in (retail.NONE, retail.PERMIT, retail.BAN)
        },
        "store_application": _store_application(defs, finance.get(retail.APPLICATION)),
        "subsidy_kinds": {k: message(f"subsidy_{k}") for k in ("production", "capital")},
        "subsidies": [
            {
                "text": subsidy_text(s),
                # やめる命令（率 0）を出すための対象
                "stop": {
                    "kind": s["kind"],
                    **{k: s[k] for k in ("good", "x", "y") if s.get(k) is not None},
                    "rate": 0,
                    "turns": 1,
                },
            }
            for s in p.subsidies
        ],
    }


def hidden_places(island) -> list[dict[str, int]]:
    """隠した施設があったマスと期間。古い保存はターン 0 から隠す。"""
    places = list((island.ext or {}).get("hidden_places", []))
    opened = {(p["x"], p["y"]) for p in places if "until" not in p}
    for f in island.facilities.filter(x__gte=0):
        if (f.ext or {}).get("hidden") and (f.x, f.y) not in opened:
            places.append({"x": f.x, "y": f.y, "from": 0})
    return places


def sees_facility(row, mine: bool, viewer: int | None) -> bool:
    """施設の行が、見る人に見えるか。隠した施設（MI-62）は、持ち主と、見つけた国（と同盟国）だけ。"""
    ext = row.ext or {}
    return mine or not ext.get("hidden") or (viewer is not None and viewer in ext.get("found", ()))


def visible_pollution(pollution: int, ext: dict, visible: set[str], mine: bool) -> int:
    """見る国に見えない施設の汚染だけを、マスの表示から引く。"""
    sources = ext.get("hidden_pollution", {})
    if mine:
        return pollution
    return max(
        0, round(pollution - sum(amount for key, amount in sources.items() if key not in visible))
    )


def visible_logs(logs, mine: bool, island=None):
    """軍（MI-55）・公電（W-39）・入札の札（W-268）・隠した施設（MI-62）のログは持ち主だけ。"""
    if mine:
        return logs
    from hakoniwa_core.economy.standing import PRIVATE_LOGS as STANDING_LOGS
    from hakoniwa_core.trade.tenders import PRIVATE_LOGS as TENDER_LOGS

    logs = logs.exclude(kind__in=(*PRIVATE_LOGS, *STANDING_LOGS, *TENDER_LOGS, LETTER_LOG))
    logs = logs.exclude(Q(args__has_key="order", args__order="bid_tender"))
    if island is not None:
        for place in hidden_places(island):
            # x・y のキーが無い行は残す（キー無しは NULL になり、単純な exclude では消えてしまう）
            where = Q(args__has_key="x") & Q(args__has_key="y")
            where &= Q(args__x=place["x"], args__y=place["y"], turn__gte=place["from"])
            if "until" in place:
                where &= Q(turn__lte=place["until"])
            logs = logs.exclude(where)
    return logs


def log_entries(logs) -> list[dict[str, Any]]:
    """公開してよいターンログの行を、文面・施設の種類・リンク先のマス付きで。"""
    game = get_game()
    out = []
    for log in logs:
        args = log.args or {}
        if log.kind in TITLE_LOGS and isinstance(args.get("industry"), str):
            args = {**args, "title": title_name(args["industry"])}
        if log.kind in {"grade_started", "grade_done"} and isinstance(args.get("grade"), str):
            grade = args["grade"]
            args = {**args, "grade": grade if grade.startswith("grade_") else f"grade_{grade}"}
        facility, recipe = args.get("facility"), args.get("recipe")
        if isinstance(facility, str) and isinstance(recipe, str):
            name = recipe.removeprefix(f"{facility}_")
            if name in game.defs.facilities.get(facility, {}).get("recipes", {}):
                args = {
                    **args,
                    "recipe": game.defs.recipe_name(facility, name, defs_lang(game.defs)),
                }
        text = format_log(game.defs, log.kind, args, defs_lang(game.defs), game.calendar)
        entry = {"turn": log.turn, "kind": log.kind, "text": text}
        facility = args.get("facility")
        if isinstance(facility, str) and facility in game.defs.facilities:
            entry.update(
                facility=facility,
                facility_name=game.defs.name("facilities", facility, defs_lang(game.defs)),
            )
        if "x" in args and "y" in args:
            entry["tile"] = (args["x"], args["y"])
        out.append(entry)
    return out


# 島の画面に出す統計の名前と表示名（StatRecord の name）と単位。単位の good: は資源の単位
SUMMARY_STATS = [
    ("population", gettext_lazy("人口"), gettext_lazy("人")),
    ("labor", gettext_lazy("労働力人口"), gettext_lazy("人")),
    ("employed", gettext_lazy("就業者"), gettext_lazy("人")),
    ("subsistence", gettext_lazy("自給農家"), gettext_lazy("人")),
    ("unemployment", gettext_lazy("完全失業率"), "%"),
    ("happiness", gettext_lazy("幸福度"), ""),
    ("housing.floor", gettext_lazy("町の延べ床（最低の広さで住める人数）"), gettext_lazy("人")),
    ("housing.space", gettext_lazy("1人あたりの住まいの広さ"), "㎡"),
    ("housing.want", gettext_lazy("住む人が望む広さ（1人あたり）"), "㎡"),
    ("housing.investment", gettext_lazy("住宅への投資（1ターン）"), "money"),
    ("housing.public_floor", gettext_lazy("国の床（最低の広さで住める人数）"), gettext_lazy("人")),
    ("housing.rent", gettext_lazy("国の床の家賃の収入（1ターン）"), "money"),
    ("food.ratio", gettext_lazy("食料充足率"), "%"),
    ("farm.grade", gettext_lazy("農場の段階の平均（0 手作業・1 機械化・2 近代化）"), ""),
    ("power.capacity", gettext_lazy("発電量"), "good:electricity"),
    ("power.demand", gettext_lazy("電力需要"), "good:electricity"),
    ("admin_power", gettext_lazy("行政力（次ターンの命令実行数）"), ""),
    ("facilities", gettext_lazy("施設数"), ""),
    ("construction", gettext_lazy("建設中の施設"), ""),
    ("gdp", gettext_lazy("GDP（1ターン）"), "money"),
    ("cpi", gettext_lazy("物価指数（建国時 100）"), "index"),
    ("inflation", gettext_lazy("物価上昇率（年率）"), "%"),
    ("wage.average", gettext_lazy("平均賃金（1人1ターン）"), "money"),
    ("treasury", gettext_lazy("国庫"), "money"),
    ("debt", gettext_lazy("国債の残高"), "money"),
    ("net_public_debt", gettext_lazy("政府と中央銀行を合わせた借り"), "money"),
    ("policy_rate", gettext_lazy("政策金利"), "rate"),
    ("deposit_rate", gettext_lazy("預金金利（銀行の平均）"), "rate"),
    ("interbank_rate", gettext_lazy("銀行間の金利"), "rate"),
    ("loans", gettext_lazy("融資の残高"), "money"),
    ("loans.arrears", gettext_lazy("うち返済が遅れている融資"), "money"),
    ("banks", gettext_lazy("銀行の数"), ""),
    ("banks.failed", gettext_lazy("銀行の破綻件数（1ターン）"), ""),
    ("firms.private", gettext_lazy("民間事業所数"), ""),
    ("firms.entered", gettext_lazy("新規参入数（1ターン）"), ""),
    ("firms.bankrupt", gettext_lazy("倒産件数（1ターン）"), ""),
    ("firms.closed", gettext_lazy("閉鎖件数（1ターン）"), ""),
    ("education.level", gettext_lazy("教育水準"), "percent"),
    ("engineers", gettext_lazy("技術者"), gettext_lazy("人")),
    ("engineers.unemployment", gettext_lazy("技術者の失業率"), "%"),
    # 本当の電力不足（売りに出た発電では、要る量に足りない割合。UI-89）。発電が足りているときに
    # 控えた分は入らない
    ("power.short_supply", gettext_lazy("電力の不足率"), "%"),
    # 商業・サービス業の店と人口の増減のわけ（Codex の試し遊び、ターン 250〜300）
    ("services.workers", gettext_lazy("商業・サービス業就業者数"), gettext_lazy("人")),
    ("services.seats", gettext_lazy("商業・サービス業の求人数"), gettext_lazy("人")),
    ("services.price", gettext_lazy("サービスの値段（1単位）"), "money"),
    ("services.sales", gettext_lazy("サービスの売上高（1ターン）"), "money"),
    ("population.births", gettext_lazy("出生数（1ターン）"), gettext_lazy("人")),
    ("population.deaths", gettext_lazy("死亡数（餓死を除く。1ターン）"), gettext_lazy("人")),
    ("population.starved", gettext_lazy("餓死者数（1ターン）"), gettext_lazy("人")),
    # 病院と子育ての手当（PO-76・PO-77。切り替えが入の世界にだけ記録がある）
    ("health.reach", gettext_lazy("医療の届いた人の割合"), "percent"),
    ("health.saved", gettext_lazy("病院で助かった人数（1ターン）"), gettext_lazy("人")),
    ("child_allowance.paid", gettext_lazy("子育ての手当に払った額（1ターン）"), "money"),
    (
        "child_allowance.births",
        gettext_lazy("子育ての手当で増えた出生数（1ターン）"),
        gettext_lazy("人"),
    ),
    (
        "migration.arrived",
        gettext_lazy("入国者数（移住。帰国者を含む。1ターン）"),
        gettext_lazy("人"),
    ),
    ("migration.left", gettext_lazy("出国者数（移住。1ターン）"), gettext_lazy("人")),
]


def latest_stats(island: m.Island) -> tuple[int | None, dict[str, float]]:
    """島の直近のターンと、その統計（名前 → 値）。"""
    last = island.stats.order_by("-turn").values_list("turn", flat=True).first()
    if last is None:
        return None, {}
    stats = dict(island.stats.filter(turn=last).values_list("name", "value"))
    # 電力の不足率（UI-89）を残していない前の版で進んだターンは、そのころの不足率で代える
    if "power.shortage" in stats:
        stats.setdefault("power.short_supply", stats["power.shortage"])
    return last, stats


def admin_power(island: m.Island, stats: dict[str, float]) -> int:
    """次のターンの行政力（画面・API・MCP に出す値）。

    更新の後は記録（統計の admin_power）をそのまま使う。建国してから最初の更新の前は記録が無いので、
    コアの計算（planning の admin_power）と同じく、最低の行政力に体制（権威主義 +1）と政情の
    足し引きをした値を出す（建国の島の官庁にはまだ働く人がいない）。
    """
    if "admin_power" in stats:
        return int(stats["admin_power"])
    config = get_game().config
    low = config.get("orders.base_admin_power")
    high = config.get("orders.max_admin_power")
    return politics.adjust_admin(island_from_row(island), get_game().defs, config, low, low, high)


def queue_limit(power: int) -> int:
    """次のターンの行政力が power の国が、前もって並べておける命令の数（OV-30・W-350）。

    行政力の orders.queue_months か月分で、少なくとも orders.base_queue 件。1 ターンに実行できる数
    （行政力）は変えず、使い残しもためない。並べておける予定の数だけを行政力に合わせる。
    """
    config = get_game().config
    return max(config.get("orders.base_queue"), power * config.get("orders.queue_months"))


def queue_full_text(power: int) -> str:
    """命令の列が上限に届いて、足せないときの文（上限・行政力・月数・最低の数）。"""
    config = get_game().config
    return gettext(
        "命令の列に並べられるのは {limit} 件までです（行政力 {power} の {months} か月分。"
        "少なくとも {base} 件）"
    ).format(
        limit=queue_limit(power),
        power=power,
        months=config.get("orders.queue_months"),
        base=config.get("orders.base_queue"),
    )


def summary(stats: dict[str, float], currency: str = "") -> list[dict[str, Any]]:
    """国勢の表の行。currency はお金の額に付ける通貨記号。"""
    return [
        {"key": key, "label": label, "text": stat_text(key, stats[key], unit, currency)}
        for key, label, unit in SUMMARY_STATS
        if key in stats
    ]


# 船の荷の重さ（freight_weight のトン）の統計の単位と、荷 1 トンあたりのお金の統計（W-30）
WEIGHT_UNIT = gettext_lazy(" トン")
WEIGHT_PRICE_STATS = ("freight.ship_rate",)
# 量と数の統計の単位（W-343・UI-116）: 財の量（good:<財>）とこの単位の統計は quantity_text で
# 書く（10 以上は整数で三桁区切り、10 未満は小数第 1 位まで、1 に満たない量は有効数字 2 桁）。
# 幸福度や政情のような点数（単位なし）は今までどおり小数第 1 位まで
QUANTITY_UNITS = (
    WEIGHT_UNIT,
    gettext_lazy("人"),
    gettext_lazy(" 台"),
    gettext_lazy(" 隻"),
    gettext_lazy(" 株"),
    gettext_lazy(" マス"),
    gettext_lazy(" 人月"),
    "㎡",
)


def exact_number_text(value: Any) -> str:
    """命令に書いた量のように、書いたとおりの数の書き方（W-343・UI-116）: 三桁区切りを付け、
    小数は書いた桁まで出す（:g のように有効数字で丸めたり 1e+06 と書いたりしない。小数第 6 位までに
    丸め、それで 0 になる小さな数は 0）。数でない物（真偽値を含む）と無限大・非数はそのまま文字に
    する。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if not math.isfinite(value):
        return str(value)
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    text = f"{value:,.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-", "-0") else text


def is_quantity_unit(unit: str) -> bool:
    """統計の単位が量か数か（財の量・重さ・人・台・隻・株・マス・人月・㎡）。"""
    return str(unit).startswith("good:") or any(unit == u for u in QUANTITY_UNITS)


def tons(milli: int) -> float:
    """1000 分の 1 トンの船の荷の重さを、見せるトンに（小数第1位まで）。財ごとの違いは計算の重さ
    （trade.unit_weight）で直してあるので、倍率はどの財も同じ。"""
    return round(from_milli(milli) * get_game().defs.weight_scale(), 1)


def weight_price(value: float) -> float:
    """荷 1 トンあたりのお金（運賃・港の使用料）を、見せる 1 トンあたりに。"""
    shown_value = value / get_game().defs.weight_scale()
    return round(shown_value) if abs(shown_value) >= 100 else round(shown_value, 1)


def stat_value(key: str, value: float | None, unit: str) -> float | None:
    """統計の値を見せる単位に: 財の量（単位 good:<財>）は display_scale を掛け、財の値段
    （price.<財>）は見せる単位 1 つあたりに割る（W-30。統計は計算の単位のまま記録してある）。"""
    if value is None:
        return None
    defs = get_game().defs
    if unit.startswith("good:"):
        return defs.shown_amount(unit.removeprefix("good:"), value)
    if unit == WEIGHT_UNIT:  # 船の荷の重さ
        return value * defs.weight_scale()
    if key in WEIGHT_PRICE_STATS:  # 荷 1 トンあたりのお金
        return weight_price(value)
    good = key.removeprefix("price.")
    if key.startswith("price.") and good in defs.goods:
        return defs.shown_price(good, value)
    return value


def _per_unit(key: str) -> bool:
    """1 単位あたりのお金の統計か（財の値段と、荷 1 トンあたりの運賃）。"""
    return key.startswith("price.") or key in WEIGHT_PRICE_STATS


def stat_text(key: str, value: float, unit: str, currency: str = "") -> str:
    """統計の値の文。

    unit は money（お金）・money:<記号>（ほかの国の通貨の額）・index（指数）・rate（% の数で
    入っている率）・percent（% の数で入っている割合）・%（0〜1 の割合）・ratio（倍）・fx（為替
    レート）・good:<財>（その単位）か、数の後ろに付ける文字。
    """
    value = stat_value(key, value, unit)
    quantity = is_quantity_unit(unit)
    if unit.startswith("good:"):
        unit = " " + get_game().defs.unit_name(
            unit.removeprefix("good:"), defs_lang(get_game().defs)
        )
    if unit.startswith("money:"):  # ほかの国の通貨の額（為替の売買量など。money:<記号>。W-70）
        return money_text(round(value), unit.removeprefix("money:"))
    if unit == "money":
        if abs(value) < 100 and not float(value).is_integer() and _per_unit(key):
            # 安い 1 単位の値段
            return f"{'-' if value < 0 else ''}{currency_prefix(currency)}{abs(value):,.1f}"
        return money_text(round(value), currency)
    if unit == "fx":
        return f"{value:.4f}"
    # 丸めて 0 になる小さな減りは、「-0.0%」と書かずに「0.0%」にする（z の書き方）
    if unit == "index":
        return f"{value:z.1f}"
    if unit == "rate":
        return f"{value:z.2f}%"
    if unit == "percent":
        return f"{value:z.1f}%"
    if unit == "ratio":
        return gettext("{value} 倍").format(value=f"{value:.2f}")
    if key == "inflation":
        return f"{value * 100:+z.1f}%"
    if unit == "%":
        text = f"{value * 100:z.0f}%"
        if value < 1 and text == "100%":  # 99.9% を 100% と出さない（食料充足率。Codex の試し遊び）
            return f"{math.floor(value * 1000) / 10:.1f}%"
        return text
    if quantity:  # 量と数（W-343）
        return f"{quantity_text(value)}{unit}"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:z,.1f}{unit}"
    return f"{int(value):,}{unit}"


# 値段の種類（W-171）: 約定（売買が成立した値段）・気配（買いと売りの注文はあったが折り合わず、
# その間に置いた値段）・持ち越し（注文が片側だけかなく、前の値段のまま）・未観測（市場の記録がない）
PRICE_KINDS = {
    "trade": gettext_lazy("約定"),
    "quote": gettext_lazy("気配"),
    "carry": gettext_lazy("持ち越し"),
    "none": gettext_lazy("未観測"),
}


def price_kind(record: MarketRecord | None, previous: MarketRecord | None = None) -> str:
    """市場の記録の値段の種類（PRICE_KINDS の名前）。市場の段が記録に残した種類（W-227）を使う。
    種類を残す前の記録は、量から推し量る: 市場の段の板寄せは、売買があれば約定の値段、両側の注文が
    折り合わなければ間の気配、注文が片側だけかなければ基準の値段を残す。

    記録の買い注文の量は、約定の値段に届かない海外の商人の買いを除いた量なので、商人の安い買いと
    島の売りだけで折り合わなかった気配は、買い注文 0 に見える。前のターンの記録（previous）が
    あれば、値段が前と違うものも気配に数える（持ち越しなら前の値段のまま）。"""
    if record is None:
        return "none"
    kind = getattr(record, "kind", "")
    if kind in PRICE_KINDS:
        return kind
    if record.volume > 0:
        return "trade"
    if record.demand > 0 and record.supply > 0:
        return "quote"
    if previous is not None and record.supply > 0 and record.price != previous.price:
        return "quote"
    return "carry"


def goods_in_order(defs: Any = None) -> list[str]:
    """品目を、段（goods.yaml の tier: 原料・中間財・最終財）の順に、同じ段の中は定義の順に並べる
    （UI-86、掲示板 #25 の 45 番）。品目を並べる表と選ぶ欄はこの順にそろえる。"""
    defs = defs or get_game().defs
    order = list(defs.goods)
    return sorted(order, key=lambda g: (defs.goods[g].get("tier") or 99, order.index(g)))


def goods_table(
    stats: dict[str, float], markets: dict[str, Any] | None = None, currency: str = ""
) -> list[dict[str, Any]]:
    """資源ごとの国の倉庫の在庫と、このターンの生産量・市場の値段と売買の量。

    markets は財 → そのターンの市場の記録（server.economy.models.MarketRecord）。
    """
    defs = get_game().defs
    markets = markets or {}
    rows = []
    for good in goods_in_order(defs):
        gdef = defs.goods[good]
        stock = stats.get(f"stock.{good}", 0)
        made = stats.get(f"production.{good}", 0)
        record = markets.get(good)
        if stock or made or (record is not None and record.volume):
            rows.append(
                {
                    "good": good,
                    "name": defs.name("goods", good, defs_lang(defs)),
                    "unit": defs.unit_name(good, defs_lang(defs)),
                    "tier": gdef.get("tier"),
                    "stock": shown(good, stock),
                    "production": shown(good, made),
                    "price": price_text(good, record.price, currency) if record is not None else "",
                    "volume": amount(record.volume, good) if record is not None else "",
                    "price_kind": price_kind(record),
                    "price_kind_name": PRICE_KINDS[price_kind(record)],
                }
            )
    return rows


def unmet(record: MarketRecord | None) -> int:
    """市場に買えなかった量（1000 分の 1 単位）。国の倉庫の買い足しと燃料の備えの買いは、
    買いたかった量にも買えた量にも数えない（W-328・W-365）。量を残す前の記録は、買いたかった量 −
    売買の量。"""
    if record is None:
        return 0
    if record.unmet is not None:
        return record.unmet
    return max(0, record.demand - record.volume)


def lacking(record: MarketRecord | None) -> int:
    """売りに出た量で足りなかった量（1000 分の 1 単位。買いたい量 − 売りに出た量。UI-133）。

    買えなかった量（unmet）のうち、売りが残っているのに指値が届かず買えなかった分は入らない（物は
    あるので、作る施設を建てても輸入しても買えるようにならない）。手引きの「品不足」・ターンログの
    知らせ・産業の鎖と同じ数え方（records.shortfall）。"""
    return 0 if record is None else shortfall(record)


def in_short_supply(record: MarketRecord | None) -> bool:
    """このターンが、手引きの「品不足のターン」か（買いたい量の records.shortage.share 以上、
    売りに出た量が足りない。UI-133）。"""
    share = to_basis(get_game().config.get("records.shortage.share"))
    return record is not None and is_short(record, share)


def latest_markets(island: m.Island, turn: int | None) -> dict[str, Any]:
    """ターン turn の財ごとの市場の記録。"""
    if turn is None:
        return {}
    return {r.good: r for r in MarketRecord.objects.filter(island=island, turn=turn)}


def _store_application(defs: Any, found: dict[str, Any] | None) -> dict[str, Any] | None:
    """百貨店の出店の申請（許可制のとき）。許したものは approved。"""
    if not found:
        return None
    return {
        "turn": found["turn"],
        "facility": found["facility"],
        "name": defs.name("facilities", found["facility"], defs_lang(defs)),
        "x": found["x"],
        "y": found["y"],
        "approved": bool(found.get("approved")),
    }
