"""施設のページ（UI-72・UI-73）: 1 つの施設の「見る」所と「打てる手」の箱の中身。

画面（views.facility_page）と JSON API（api.facility）が同じ中身を使う。持ち主には帳簿・借入・
この施設に出ている命令・前のターンの結果・出せる命令を出す。ほかの人とログインしていない人には、
地図のマスの窓と同じ公開の中身だけを出す。隠した施設（MI-62）は、見える国のほかには無いものとして
扱う（None）。町（住宅地）は施設の一覧と同じく施設のページを持たない。
"""

from __future__ import annotations

import math
from typing import Any

from django.db.models import Max
from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import services
from server.economy.models import FacilityBook
from server.game import get_game
from server.turns.models import TurnLog
from server.web import display, hospitals, hydro
from server.world import models as m
from server.world.repository import facility_from_row

# 施設のマス（x, y）を指して出す命令。打てる手の箱に出す順。工事・区域・送電線・住宅・地名・部隊の
# 移動など、場所を見て決める命令は地図に残す（UI-78）
FACILITY_ORDERS = (
    "build",  # 同じマスに同じ施設を建てる: 建て増し・農場の次の段階への工事
    "set_priority",
    "change_recipe",
    "pause_facility",  # 休止と再開（FM-102）
    "set_accounting",
    "nationalize",
    "privatize",
    "set_subsidy",
    "emergency_loan",
    "resolve_bank",
    "rename_facility",
    "demolish",
)
RESULTS_MAX = 10  # 前のターンの結果に出す行の数


def _goods(items: list[dict[str, Any]]) -> str:
    """財と量の並びの文。量の書き方は地図のマスの窓（panel.js の goodsText）と同じ（UI-116）。"""
    return gettext("、").join(
        f"{g['name']} {display.quantity_text(g['amount'])} {g['unit']}".rstrip() for g in items
    )


def _pct(value: float) -> str:
    percent = value * 100
    if percent < 100:
        # 100 未満は切り捨て（99.7% が四捨五入で「100%（傷んだ分は作れません）」と出るのを防ぐ）
        percent = math.floor(percent + 1e-9)
    return f"{round(percent)}%"


def view_rows(info: dict[str, Any]) -> list[dict[str, str]]:
    """「見る」の表の行（見出しと文）。地図のマスの窓（static/js/island/panel.js）と同じ中身。"""
    rows: list[tuple[str, str]] = [
        (gettext("種類"), info["kind_name"]),
        (
            gettext("所有"),
            gettext("{owner}・{accounting}").format(
                owner=info["owner_name"], accounting=info["accounting_name"]
            ),
        ),
    ]
    if info.get("firm_name"):
        rows.append((gettext("企業"), info["firm_name"]))
    if info.get("size_text"):
        rows.append((gettext("規模"), info["size_text"]))
    if info.get("grade_name"):
        rows.append((gettext("段階"), info["grade_name"]))
    if info.get("recipe_name"):
        rows.append((gettext("生産方式"), info["recipe_name"]))
    if not info["built"]:
        if info.get("private_site"):
            rows.append((gettext("建設"), gettext("民間の資本が自分の資金で建設中")))
        if "progress" in info:
            rows.append(
                (
                    gettext("建設進捗"),
                    gettext("{pct}（資材と人手がそろえば工期 {turns} ターン）").format(
                        pct=_pct(info["progress"]), turns=info["turns"]
                    ),
                )
            )
        rows.append(
            (
                gettext("建設労働者"),
                gettext("{workers} / {needed} 人").format(
                    workers=f"{info['workers']:,}",
                    needed=f"{info.get('workers_needed', 0):,}",
                ),
            )
        )
        if info.get("materials"):
            rows.append((gettext("建設資材"), _goods(info["materials"])))
    elif info.get("workers_needed") is not None and not info.get("monument"):
        workers, needed = f"{info['workers']:,}", f"{info['workers_needed']:,}"
        if info["workers_needed"]:
            crew = gettext("{workers} / {needed} 人").format(workers=workers, needed=needed)
            rows += [(gettext("従業者"), crew), (gettext("稼働率"), _pct(info["operating_rate"]))]
        elif info["kind"] == services.settings(get_game().config)["facility"]:
            # 商業・サービス業: 売れる物が途絶えて、雇う人数の目安が 0
            rows.append((gettext("従業者"), gettext("{count} 人").format(count=workers)))
        else:  # 運送会社・海運会社: 全力の人数と稼働率がない
            crew = gettext("{workers} 人（運ぶ荷の量に合わせて雇います）").format(workers=workers)
            rows.append((gettext("従業者"), crew))
        # 水力発電所の今月の水・ダムの湖・この先 1 年の見込み（UI-127）
        rows += [(r["label"], r["text"]) for r in (info.get("water") or {}).get("rows", [])]
        # 病院の受け持てる人数・届く範囲に住む人・医療の届いた人（UI-145）
        rows += [(r["label"], r["text"]) for r in (info.get("health") or {}).get("rows", [])]
        if info.get("equipment") is not None:
            worn = gettext("（傷んだ分は作れません）") if info["equipment"] < 1 else ""
            rows.append((gettext("設備"), _pct(info["equipment"]) + worn))
        if info.get("equipment_repair"):  # 傷んだ設備を直すのに要る資材（UI-124。持ち主だけ）
            rows.append((gettext("設備を直す資材"), info["equipment_repair"]["text"]))
        if info.get("upkeep"):  # 買った設備の保守（設計書 17。持ち主だけ）
            rows.append((gettext("設備の保守"), info["upkeep"]["text"]))
        if info.get("office"):
            rows.append((gettext("サービスの売れ行き"), info["office"]["text"]))
        if info.get("wage") is not None:
            rows.append((gettext("賃金（1人1ターン）"), f"{info['wage']:,}"))
        if info.get("engineers_needed"):
            rows.append(
                (
                    gettext("うち技術者"),
                    gettext("{engineers} / {needed} 人").format(
                        engineers=f"{info['engineers']:,}",
                        needed=f"{info['engineers_needed']:,}",
                    ),
                )
            )
        if info.get("engineers_general"):
            rows.append(
                (
                    gettext("一般の仕事に就いた技術者"),
                    gettext("{count} 人").format(count=f"{info['engineers_general']:,}"),
                )
            )
        if info.get("education"):
            rows.append((gettext("教育"), info["education"]))
        if info.get("inputs"):
            rows.append((gettext("投入（1ターン）"), _goods(info["inputs"])))
        if info.get("mixing"):  # 製鉄所が鉄くずを混ぜているとき（FM-88）
            rows.append((info["mixing"]["label"], info["mixing"]["text"]))
        if info.get("outputs"):
            rows.append((gettext("産出（1ターン）"), _goods(info["outputs"])))
        if info.get("transition"):
            rows.append((gettext("作付けの切り替え"), info["transition"]["text"]))
    if info.get("status_text"):
        rows.append((gettext("状態"), info["status_text"]))
    if info.get("halted_until") is not None:
        rows.append(
            (
                gettext("停止期間"),
                gettext("{until}まで").format(until=display.turn_text(info["halted_until"])),
            )
        )
    if info.get("paused"):
        rows.append((info["paused"]["label"], info["paused"]["text"]))
    if info.get("closing") is not None:
        sale = info.get("closing_sale")
        texts = [gettext("{turn}から閉鎖中。").format(turn=display.turn_text(info["closing"]))]
        if sale:
            texts.append(
                gettext(
                    "居抜きで売りに出しています（売り値 {price}）。"
                    "{until}までに売れなければマスを空けます"
                ).format(price=sale["price"], until=display.turn_text(sale["until"]))
            )
        rows.append((gettext("閉鎖"), display.run_on(texts)))
    if info.get("foreclosed"):
        s = info["foreclosed"]
        how = gettext("動かしながら") if s["running"] else gettext("止めたまま")
        rows.append(
            (
                gettext("管財人"),
                gettext("{bank}が{how}売りに出しています。売り値 {price}").format(
                    bank=s["bank"], how=how, price=s["price"]
                ),
            )
        )
        rows.extend((note["label"], note["text"]) for note in s["notes"])
    if info.get("stock"):
        rows.append((gettext("施設在庫"), _goods(info["stock"])))
    for fuel in info.get("fuel_reserves") or []:
        months = (
            gettext("使用量未観測")
            if fuel["months"] is None
            else gettext("約 {months} か月分").format(months=f"{fuel['months']:.1f}")
        )
        rows.append(
            (
                gettext("{name}の備え").format(name=fuel["name"]),
                display.with_note(
                    f"{display.quantity_text(fuel['amount'])} {fuel['unit']}", months
                ),
            )
        )
    for mined in info.get("urban_mine") or []:  # 回収業者: 都市鉱山の量と集まる見込み（UI-122）
        rows += [(row["label"], row["text"]) for row in mined["rows"]]
    return [{"label": label, "text": text} for label, text in rows]


def settings_rows(info: dict[str, Any]) -> list[str]:
    """動いている設定（命令で変えて今も効いているもの）の文。"""
    out = []
    if info.get("priority_changed") and info.get("priority") is not None:
        out.append(gettext("優先度 {priority}（命令で変えた値）").format(priority=info["priority"]))
    if info.get("recipe_next_name"):
        out.append(
            gettext("次のターンに生産方式を{name}に切り替えます").format(
                name=info["recipe_next_name"]
            )
        )
    out += [gettext("補助金: {s}").format(s=s) for s in info.get("subsidies") or []]
    if (info.get("bank") or {}).get("emergency"):
        out.append(
            gettext("緊急の貸し出しの上限: {emergency}").format(emergency=info["bank"]["emergency"])
        )
    return out


def recipe_label(kind: str, recipe: str, name: str) -> str:
    """生産方式の名前に効果を添える（人手の割合・教材の育ち）。地図の建設の欄（static/js/island/
    recipes.js の recipeLabel）と同じ書き方。"""
    r = get_game().defs.facilities[kind]["recipes"].get(recipe, {})
    parts = [name]
    labor = r.get("labor", 1.0)
    if labor < 1:
        parts.append(gettext("人手 {labor} 割").format(labor=f"{round(labor * 100) / 10:g}"))
    if recipe == "digital" and r.get("education_scale") is not None:
        parts.append(
            gettext("育ち +{pct}%").format(pct=f"{round((r['education_scale'] - 1) * 1000) / 10:g}")
        )
    return gettext("・").join(parts)


def _recipe_form(info: dict[str, Any], kind: str, recipe: str = "") -> dict[str, Any]:
    """生産方式の切り替えの欄に出す候補（効果を添えた名前）と、添える注意（電子機器を使う作り方が
    あるか・民営で画面から替えられないか・切り替えで何が起きるか）。"""
    defs = get_game().defs
    recipes = defs.facilities[kind]["recipes"]
    fields = recipe in recipes and fac.grow_turns(defs, kind, recipe) > 0
    return {
        "choices": [
            {
                **c,
                "label": recipe_label(kind, c["recipe"], c["name"])
                + _grow_note(kind, recipe, c["recipe"], fields),
            }
            for c in info.get("recipe_choices") or []
        ],
        "electronics": any("electronics" in (r.get("inputs") or {}) for r in recipes.values()),
        # 民営の施設は持ち主の企業が替える（画面からは替えられない）
        "private": info.get("owner") == "private" and len(recipes) > 1,
        "hint": _recipe_hint(kind, recipe)
        if fields
        else gettext("次のターンの市場の前に切り替わり、そのターンは稼働率が半分になります。"),
    }


def _grow_note(kind: str, now: str, recipe: str, fields: bool) -> str:
    """畑の作物を替える候補に、蒔いてから初めて取れるまでのターン数を添える（同じ作物で肥料の
    有無だけ違う作り方はすぐ替わるので添えない）。"""
    defs = get_game().defs
    if not fields or fac.crop_of(defs, kind, recipe) == fac.crop_of(defs, kind, now):
        return ""
    turns = fac.grow_turns(defs, kind, recipe)
    if turns <= 0:
        return ""
    return gettext("・蒔いてから {turns} ターンで初めて取れる").format(turns=turns)


def _recipe_hint(kind: str, now: str) -> str:
    """畑の作物を替える時の注意。一度には替わらず、今の作物の育つ期間をかけて少しずつ蒔き直し、
    蒔いた畑は育つまで何も取れない（facilities.step_fields）。12-06 ChatGPT の画面の試し遊びで
    「翌月に替わり稼働率が半分」の説明だけで、初めの収穫が 1 年以上先と分からなかった。"""
    old = fac.grow_turns(get_game().defs, kind, now)
    return gettext(
        "作物を替えると、畑を一度には替えず、毎ターン約 {share}% ずつ新しい作物で蒔き直します"
        "（全部替わるまで約 {old} ターン）。蒔き直した畑は育つまで何も取れないので、新しい作物の"
        "初めの収穫は、候補に書いたターン数の後です。その間は今の作物の収穫も減ります。"
        "肥料の有無だけを替える時は、次のターンに替わります。"
    ).format(share=f"{round(100 / old, 1):g}", old=old)


def _actions(info: dict[str, Any], f: Any, capital: Any) -> list[str]:
    """この施設に今出せる命令の種類（FACILITY_ORDERS の順）。マスを持たない施設は出せない。"""
    if not fac.on_map(f):
        return []
    can = {
        "build": "expand" in info or "crane" in info,
        "set_priority": info.get("priority") is not None,
        "change_recipe": bool(info.get("recipe_choices")),
        "pause_facility": "pause" in info,
        "set_accounting": "accounting_target" in info,
        "nationalize": info.get("ownership_target") == "nationalize",
        "privatize": info.get("ownership_target") == "privatize",
        "set_subsidy": bool(info.get("subsidy_target")),
        "emergency_loan": bool(info.get("emergency_loan")),
        "resolve_bank": bool(info.get("resolve_methods")),
        "rename_facility": True,
        "demolish": tuple(capital or ()) != (f.x, f.y),
    }
    return [kind for kind in FACILITY_ORDERS if can[kind]]


def _orders_here(island: m.Island, f: Any) -> tuple[list[dict], list[dict]]:
    """この施設のマスを指す、待っている命令と、前のターンに実行した命令の結果。"""
    here = island.orders.filter(kind__in=FACILITY_ORDERS, payload__x=f.x, payload__y=f.y)
    labels = display.facility_labels(island)  # 生産方式の変更の行き先を施設の種類から引く（#12）
    pending = [
        {"kind": o.kind, "text": display.describe_order(o.kind, o.payload, labels)}
        for o in here.filter(status="pending").order_by("seq", "id")
    ]
    done = island.orders.exclude(status="pending")
    last = done.aggregate(turn=Max("executed_turn"))["turn"]
    results = []
    if last is not None:
        for o in (
            here.exclude(status="pending").filter(executed_turn=last).order_by("seq")[:RESULTS_MAX]
        ):
            results.append(
                {
                    "turn": o.executed_turn,
                    "status": o.status,
                    "text": display.describe_order(o.kind, o.payload, labels, executed=True),
                    "reason": display.message(o.reason, **(o.reason_args or {}))
                    if o.reason
                    else "",
                }
            )
    return pending, results


def _logs_here(island: m.Island, x: int, y: int) -> list[dict[str, Any]]:
    """前のターンのターンログのうち、この施設のマスの行。"""
    logs = TurnLog.objects.filter(island=island)
    last = logs.aggregate(turn=Max("turn"))["turn"]
    if last is None:
        return []
    rows = logs.filter(turn=last, args__x=x, args__y=y).order_by("id")[:RESULTS_MAX]
    return display.log_entries(rows)


def facility_data(
    island: m.Island, number: int, mine: bool, viewer: int | None
) -> dict[str, Any] | None:
    """施設のページの中身。施設が無い・町・見る人に見えない施設なら None（画面と API は 404）。"""
    game = get_game()
    row = island.facilities.filter(number=number).first()
    if row is None or row.kind == fac.housing_kind(game.config):
        return None
    if not display.sees_facility(row, mine, viewer):
        return None
    state = display.island_for_naming(island)
    info = display.facility_info(row, state, mine)
    water = hydro.plant(island, row) if row.built else None
    if water is not None:
        info["water"] = water
    care = hospitals.hospital(island, row)
    if care is not None:
        info["health"] = care
    f = facility_from_row(row)
    x, y = fac.position(f)  # 町の中の店は町のマス
    data: dict[str, Any] = {
        "number": number,
        "name": info["name"],
        "kind_name": info["kind_name"],
        "on_map": x >= 0 and y >= 0,
        "x": x,
        "y": y,
        "mine": mine,
        "facility": info,
        "rows": view_rows(info),
    }
    if not mine:
        return data
    pending, results = _orders_here(island, f) if fac.on_map(f) else ([], [])
    data.update(
        hint=info.get("hint", ""),
        has_books=FacilityBook.objects.filter(island=island, facility=number).exists(),
        settings=settings_rows(info),
        orders=pending,
        results=results,
        logs=_logs_here(island, x, y) if data["on_map"] else [],
        actions=_actions(info, f, state.capital),
        recipe_form=_recipe_form(info, row.kind, f.recipe),
    )
    return data
