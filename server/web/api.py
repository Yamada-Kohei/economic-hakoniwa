"""画面の JavaScript が使う JSON API。"""

from __future__ import annotations

import hashlib
import json
import math
import string
from collections import Counter
from collections.abc import Mapping
from functools import cache
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature, stops
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.yamlio import load_yaml
from hakoniwa_core.economy import HEALTH, family, freight, funds
from hakoniwa_core.founding import land_terrains
from hakoniwa_core.military import army
from hakoniwa_core.modules import production, reclamation
from hakoniwa_core.naming import default_place_style, place_of, place_styles
from hakoniwa_core.orders import OrderCheck, check_order
from hakoniwa_core.trade import blocs as trade_blocs
from hakoniwa_core.trade import ships as trade_ships
from hakoniwa_core.units import from_milli, to_basis
from server import jsonbody
from server.accounts import keys
from server.game import get_game
from server.letters import services as letter_services
from server.orders.models import Order
from server.turns import services as turn_services
from server.web import (
    budget_guide,
    carriage,
    display,
    helptext,
    hospitals,
    hydro,
    order_confirm,
    order_notes,
    overview,
    rankings,
    reports,
    shortage_advice,
    stocks_view,
    urban_mine,
)
from server.web import chain as chain_views
from server.web import changes as changes_views
from server.web import country as country_views
from server.web import diplomacy as diplomacy_views
from server.web import facility_page as facility_views
from server.web import households as households_view
from server.web import military as military_views
from server.web import news as news_views
from server.web import politics as politics_views
from server.web import producer_services as upkeep_view
from server.web import top as top_page
from server.web import trade as trade_views
from server.web import views as pages
from server.web.todo import short_goods
from server.world import models as m
from server.world.repository import load_island
from server.world.services import grid_size

JSON = {"json_dumps_params": {"ensure_ascii": False}}


def _json(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, **JSON)


@require_GET
def defs(request):
    """画面が使う定義データと表示名、テーマ。"""
    game = get_game()
    d = game.defs
    axes = d.regime_axes()
    return _json(
        {
            "terrain": {tid: _terrain_def(tid, t) for tid, t in d.terrain.items()},
            "facilities": {fid: _facility_def(fid, f) for fid, f in d.facilities.items()},
            "goods": {
                gid: {
                    "name": d.name("goods", gid, display.defs_lang(d)),
                    "tier": g.get("tier"),
                    "unit": d.unit_name(gid, display.defs_lang(d)),
                }
                for gid, g in ((gid, d.goods[gid]) for gid in display.goods_in_order(d))
            },
            "orders": {
                oid: {
                    "name": d.name("orders", oid, display.defs_lang(d)),
                    "admin_cost": o["admin_cost"],
                    **_caution(oid),
                }
                for oid, o in d.orders.items()
            },
            "settlements": {
                sid: {
                    "name": d.name("settlements", sid, display.defs_lang(d)),
                    **{k: v for k, v in s.items() if k != "materials"},
                    "materials": _shown_amounts(s.get("materials", {})),
                }
                for sid, s in d.settlements.items()
            },
            "axes": {
                axis: {
                    "name": display.message(f"axis_{axis}"),
                    "choices": {
                        rid: d.name("regimes", rid, display.defs_lang(d)) for rid in choices
                    },
                }
                for axis, choices in axes.items()
            },
            "regimes": {
                rid: {
                    "axis": r["axis"],
                    "capital_building": r.get("capital_building"),
                    "capital_building_name": display.message(
                        f"capital_building_{r['capital_building']}"
                    )
                    if r.get("capital_building")
                    else "",
                }
                for rid, r in d.regimes.items()
            },
            "infrastructure": {kid: _infra_def(kid, k) for kid, k in d.infrastructure.items()},
            "mining": {
                gid: d.name("goods", gid, display.defs_lang(d)) for gid in d.mining_resources()
            },
            "army": {aid: _army_def(aid, a) for aid, a in d.army.items()},
            "housing": fac.housing_kind(game.config),
            "commute_radius": game.config.get("labor.commute_radius"),
            "founding": {
                "size": game.config.get("island.size"),
                "land_min": game.config.get("island.land_min"),
                "land_max": game.config.get("island.land_max"),
                "max_resources": game.config.get("founding.max_resources"),
                "terrain_edits": game.config.get("founding.terrain_edits"),
                "land_terrains": land_terrains(d, game.config),
                "sea_terrain": game.config.get("founding.sea_terrain"),
                "name_max": game.config.get("founding.name_max"),
                "name_labels": {
                    key: display.message(f"name_{key}")
                    for key in game.config.get("founding.name_max")
                },
                "place_styles": place_styles(d, game.config, display.defs_lang(d)),
                "place_style": default_place_style(d, game.config),
            },
            "theme": _theme(game.config.raw.get("theme", "default")),
        }
    )


@require_GET
def order_defs(request):
    """命令の定義: 表示名・要る行政力・中身の形（JSON Schema）・議会の採決・実行まで伏せるか。

    中身の形は packs/base/data/orders.yaml の payload そのまま。命令の列（PUT .../orders）と確かめ
    （POST .../orders/check）に送る {"kind": 種類, "payload": 中身} の中身がこの形になる。ただし財の
    量と 1 単位あたりの値段は画面と同じ見せる単位で送る（W-30。値段は小数も受け付ける）。
    """
    d = get_game().defs
    return _json(
        {
            "orders": {
                oid: {
                    "name": d.name("orders", oid, display.defs_lang(d)),
                    "admin_cost": o["admin_cost"],
                    "payload": _order_schema(oid, _plain(o["payload"])),
                    **({"units": ORDER_UNITS_NOTE} if display.order_has_units(oid) else {}),
                    **({"parliament": o["parliament"]} if o.get("parliament") else {}),
                    **({"secret": _plain(o["secret"])} if o.get("secret") else {}),
                    **_caution(oid),
                }
                for oid, o in d.orders.items()
            }
        }
    )


def _caution(kind: str) -> dict[str, str]:
    """軽く動かすと戻らない命令の注意（W-255）。ない命令は空。"""
    text = display.ORDER_CAUTIONS.get(kind)
    return {"caution": gettext(text)} if text else {}


ORDER_UNITS_NOTE = gettext_lazy(
    "財の量と 1 単位あたりの値段は、画面・国の要約と同じ見せる単位"
    "（重さの財は実物のトン）で書きます"
)


def _order_schema(kind: str, schema: Any) -> Any:
    """命令の中身の形。値段の項目は見せる単位で小数も書けるので number にする（W-30・W-182）。"""
    if not isinstance(schema, dict):
        return schema
    if not carriage.on():
        schema = carriage.without_field(schema)
    schema = _without_switched_off(kind, schema)
    spec = display.ORDER_UNITS.get(kind)
    if spec is not None:
        schema = _number_prices(schema, spec[2])
    nested = display.ORDER_NESTED_UNITS.get(kind)
    if nested is not None:
        key, item_spec = nested
        properties = dict(schema.get("properties", {}))
        array = properties.get(key)
        if isinstance(array, dict) and isinstance(array.get("items"), dict):
            items = _number_prices(array["items"], item_spec[2])
            properties[key] = {**array, "items": items}
            schema = {**schema, "properties": properties}
    return schema


def _without_switched_off(kind: str, schema: dict[str, Any]) -> dict[str, Any]:
    """切り替えが切の仕組みの項目を外す（書いても断られる項目を、AI や人に見せないため）。
    予算の医療費（PO-76）と、労働の政策の子育ての手当（PO-77）。"""
    config = get_game().config
    if kind == "set_budget":
        return {**schema, "propertyNames": {"enum": funds.budget_items(config)}}
    if kind == "set_labor_policy" and not family.enabled(config):
        kept = {k: v for k, v in schema["properties"].items() if k != "child_allowance"}
        return {**schema, "properties": kept}
    return schema


def _number_prices(schema: dict[str, Any], price_keys: tuple[str, ...]) -> dict[str, Any]:
    properties = dict(schema.get("properties", {}))
    for key in price_keys:
        if isinstance(properties.get(key), dict):
            properties[key] = {**properties[key], "type": "number"}
    return {**schema, "properties": properties}


def _shown_amounts(amounts: dict[str, int]) -> dict[str, float]:
    """財 → 1000 分の 1 単位の量を、財 → 見せる量に（display_scale を掛ける。W-30）。"""
    return {g: display.exact_amount(q, g) for g, q in amounts.items()}


def _charge(charge: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "good": charge["good"],
        "share": from_milli(charge["share"]),
        "per": from_milli(charge["per"]),
        "replaces": list(charge["replaces"]),
        "labor": charge["labor"],
    }


def _plain(value: Any) -> Any:
    """書き換えられない定義データ（Defs）を、JSON にできる dict と list に直す。"""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _terrain_def(tid: str, t: Any) -> dict[str, Any]:
    name = get_game().defs.name("terrain", tid, display.defs_lang(get_game().defs))
    return {"name": name, "height": t.get("height", 0), "land": t["land"]}


def _infra_def(kid: str, k: Any) -> dict[str, Any]:
    """インフラの種類（フェーズ2-3）。資材と人手は 1マスを 0% から 100% にする分。"""
    d = get_game().defs
    return {
        "name": d.name("infrastructure", kid, display.defs_lang(d)),
        "role": k["role"],
        "grid": k.get("grid"),
        "turns": k.get("turns", 1),
        "labor": k.get("labor", 0),
        "materials": _shown_amounts(k.get("materials", {})),
    }


def _army_def(aid: str, a: Any) -> dict[str, Any]:
    """部隊・艦隊の種類（army.yaml）。装備は財 → 見せる量、重さ・燃料・運べる重さは見せるトン。
    海の艦隊は 1 隻あたりの値。"""
    out = {
        "name": get_game().defs.name("army", aid, display.defs_lang(get_game().defs)),
        "arm": a["arm"],
        "soldiers": a["soldiers"],
        "equipment": _shown_amounts(a["equipment"]),
        "speed": a["speed"],
        "strength": a.get("strength"),
    }
    weight_scale = get_game().defs.weight_scale()
    for key in ("weight", "vehicles", "vision", "fuel", "capacity", "stealth", "detect", "hunt"):
        if key in a:
            # 重さ（トン）は積荷の量と同じ見せる単位に（W-182）
            out[key] = a[key] * weight_scale if key in ("weight", "fuel", "capacity") else a[key]
    return out


def _facility_def(fid: str, f: Any) -> dict[str, Any]:
    d = get_game().defs
    construction = f["construction"]
    return {
        "name": d.name("facilities", fid, display.defs_lang(d)),
        "category": f["category"],
        "terrain": list(f["terrain"]),
        "buildable": f.get("buildable", True),
        "coastal": f.get("coastal", False),
        "near_capital": f.get("near_capital"),
        "max_per_island": f.get("max_per_island"),
        # 真なら、上限は max_per_island と島の使える鉱業資源の数の大きい方（FM-66）
        "limit_by_resources": bool(f.get("limit_by_resources")),
        "workers": f["workers"],
        "staff": dict(f.get("staff", {})),
        "priority": f.get("priority"),
        "sprite": f.get("sprite", fid),
        "tileless": f.get("tileless", False),
        "site": f.get("site"),
        "zone": f.get("zone"),
        "monument": "monument" in f,
        # 隠して建てられる施設（MI-62）だけ。工期と資材の倍率
        **({"hide": dict(f["hide"])} if f.get("hide") else {}),
        "construction": {
            "turns": construction["turns"],
            "labor": construction.get("labor", 0),
            "materials": _shown_amounts(construction.get("materials", {})),
        },
        # 原料に混ぜられる物（製鉄所の鉄くず。FM-88）: 産出のうち混ぜる物から作れる割合の上限、
        # 産出 1 に要る量、その分だけ減る原料、その分の人手（ふだんの作り方の分に比べた割合）
        **({"charge": _charge(f["charge"])} if f.get("charge") else {}),
        # 病院（PO-76）: 全力で受け持てる人数と、届く範囲（マス）
        **({"health": dict(f["health"])} if f.get("health") else {}),
        "recipes": {
            rid: {
                "name": d.recipe_name(fid, rid, display.defs_lang(d)),
                "inputs": _shown_amounts(r["inputs"]),
                "outputs": _shown_amounts(r["outputs"]),
                "requires_resource": r.get("requires_resource"),
                # 電子機器を使う作り方（MI-43）は少ない人手で同じだけ作り、学校は育ちが上がる
                "labor": r.get("labor", 1.0),
                "workers": fac.workers_needed(d, fid, rid),
                **(_graded_build(fid, rid) if fac.build_grade(d, fid, rid) else {}),
                **({"education_scale": r["education_scale"]} if "education_scale" in r else {}),
            }
            for rid, r in f["recipes"].items()
        },
    }


def _graded_build(fid: str, rid: str) -> dict[str, Any]:
    """段階の作り方（機械化・近代化）で新しく建てる農場・牧場・漁港・林業場の工期と資材（W-257・
    W-208）。手作業の段階の工事に、その段階までの工事を足した分。"""
    d = get_game().defs
    turns, materials = fac.build_spec(d, fid, rid)
    grade = fac.build_grade(d, fid, rid)
    name = display.message(fac.grade_name(d, fid, grade))
    return {
        "construction": {"turns": turns, "materials": _shown_amounts(materials)},
        "build_hint": gettext(
            "初めから{name}の段階で建ちます。手作業の{facility}の工事に、{name}までの"
            "工事の工期と資材（機械など）を足した分がかかります。"
        ).format(name=name, facility=d.name("facilities", fid, display.defs_lang(d))),
    }


@cache
def _theme(name: str) -> dict:
    path = settings.BASE_DIR / "server" / "static" / "themes" / name / "theme.yaml"
    with path.open(encoding="utf-8") as fh:
        data = load_yaml(fh)
    data["base"] = static(f"themes/{name}/")  # 絵（sprites）のファイル名はここからの相対
    # SVG の絵をまとめて 1 回で読む口（sprite_bundle）。版を付けて、版が変わるまでブラウザに置かせる
    data["bundle"] = f"{reverse('api_sprite_bundle', args=[name])}?v={settings.HAKONIWA_VERSION}"
    return data


@cache
def _sprite_bundle_body(name: str) -> bytes:
    """テーマの sprites の SVG の絵を全部、名前 → SVG の中身にまとめた JSON（sprite_bundle）。"""
    theme_dir = settings.BASE_DIR / "server" / "static" / "themes" / name
    with (theme_dir / "theme.yaml").open(encoding="utf-8") as fh:
        sprites = load_yaml(fh).get("sprites") or {}
    bundle = {}
    for key, spec in sprites.items():
        file = spec["file"] if isinstance(spec, dict) else spec
        path = (theme_dir / file).resolve()
        if path.suffix == ".svg" and path.is_relative_to(theme_dir.resolve()) and path.exists():
            bundle[key] = path.read_text(encoding="utf-8")
    return json.dumps({"sprites": bundle}, ensure_ascii=False, separators=(",", ":")).encode()


@require_GET
def sprite_bundle(request, name: str):
    """地図の SVG の絵をまとめて返す（docs/map-art.md「描画の重さ」）。

    絵は 1 枚ずつのファイルのまま置いて直し
    （12-04 本人「ファイルまとめたら管理しにくいんじゃない」）、まとめた 1 本はここで
    ファイルから作る（サーバーの中に一度だけ作って使い回す）。地図は 225 本のファイルを
    1 本ずつ取りに行く代わりにこれを 1 回読む。?v= が今の版なら、版が変わるまで
    ブラウザに置かせる（版が変わると URL も変わる）。
    """
    theme_dir = settings.BASE_DIR / "server" / "static" / "themes"
    if not name.isidentifier() or not (theme_dir / name / "theme.yaml").exists():
        raise Http404
    # 開発中（DEBUG）は絵を直したらすぐ出るよう、毎回ファイルから作り、ブラウザにも置かせない
    body = _sprite_bundle_body.__wrapped__(name) if settings.DEBUG else _sprite_bundle_body(name)
    response = HttpResponse(body, content_type="application/json")
    if (
        not settings.DEBUG
        and settings.HAKONIWA_VERSION
        and request.GET.get("v") == settings.HAKONIWA_VERSION
    ):
        response["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response["Cache-Control"] = "no-cache"
    return response


# --- 島 ---------------------------------------------------------------------


def _capital_buildings(regime: dict[str, str], ext: dict[str, Any], d: Defs) -> list[str]:
    """体制で決まる首都の建物（議事堂・王宮など）を軸の順に。地図の絵とマスの欄が使う。

    政治の仕組みを変えて建て替えている間は、前の体制の建物（フェーズ3-4）。
    """
    rebuilding = (ext or {}).get("politics", {}).get("building")
    buildings = []
    for axis in d.regime_axes():
        rid = regime.get(axis)
        if rid not in d.regimes:
            continue
        building = (rebuilding if axis == "politics" else None) or d.regimes[rid].get(
            "capital_building"
        )
        if building:
            buildings.append(building)
    return buildings


@require_GET
def island_map(request, island_id: int):
    """島のマスと施設。マスの値は y * size + x の順に並べる。

    infra は種類ごとの整備度（%）の並び、infra_queue はインフラの工事の列（[種類, x, y]）。
    ?freight=1 のときだけ、陸のマスごとの拠点までの運賃（freight。海は null。単位は freight_unit。
    _freight）も返す（計算が重いので、重ね表示で選んだときだけ読む）。
    ?changes=1 のときだけ、持ち主に、前のターンから変わったマス（changed）も返す。
    ?health=1 のときだけ、マスごとの医療の届いた割合（health。%。人の住まないマスは null。病院の
    ある世界だけ。UI-145）も返す。
    """
    island = get_object_or_404(m.Island, pk=island_id)
    columns = ["terrain", "population", "zone", "infra", "pollution", "ext"]
    mine = _mine(request, island)
    viewer = letter_services.own_island(request.user)
    facility_rows = list(island.facilities.filter(x__gte=0).order_by("number"))
    unseen = [
        f
        for f in facility_rows
        if not display.sees_facility(f, mine, viewer.id if viewer else None)
    ]
    visible = {str(f.number) for f in facility_rows if f not in unseen}
    hidden_places = {(f.x, f.y) for f in unseen}
    data: dict[str, Any] = {
        "terrain": [],
        "population": [],
        "zone": [],
        "power_line": [],
        "trench": [],
        "occupied": [],
        "fallout": [],
        "pollution": [],
        "happiness": [],
        "power": [],
        "infra": {kind: [] for kind in get_game().defs.infrastructure},
    }
    for index, (terrain, population, zone, infra, pollution, ext) in enumerate(
        island.tiles.order_by("y", "x").values_list(*columns)
    ):
        concealed = (index % island.size, index // island.size) in hidden_places
        data["terrain"].append(terrain)
        data["population"].append(population)
        data["zone"].append(zone)
        data["power_line"].append(1 if display.carries_power(infra) else 0)
        data["trench"].append(1 if (ext or {}).get(army.TRENCH) else 0)
        data["occupied"].append(((ext or {}).get("occupied") or {}).get("by", 0))
        data["fallout"].append(
            round((ext or {}).get("fallout", 0) / 1000, 1)
        )  # 核の汚染の濃さ（点）
        data["pollution"].append(display.visible_pollution(pollution, ext or {}, visible, mine))
        data["happiness"].append(None if concealed else (ext or {}).get("happiness"))
        data["power"].append(None if concealed else (ext or {}).get("power"))
        for kind, level in display.infra_levels(infra).items():
            data["infra"][kind].append(level)
    works = (island.economy or {}).get("infra", {})
    data["infra_queue"] = works.get("queue", [])
    data["infra_why"] = display.works_why(island.economy)
    if request.GET.get("freight"):
        data.update(_freight(island))
    if request.GET.get("health") and hospitals.enabled():
        data["health"] = hospitals.overlay(island)
    if request.GET.get("changes") and mine:
        # 前のターンから変わったマスの印（案3 の静止版）。前のターンの写しと比べるので、
        # 切り替えたときだけ読む。持ち主の地図だけに出す（他国の施設の変化は見せない）
        data["changed"] = changes_views.changed_cells(island)
    # 部隊の印は、見ている国に見えるものだけ（自分の部隊と、見える範囲に入った相手の部隊。
    # 陣地と占領は誰にでも見える）
    data["units"] = military_views.island_units(island, letter_services.own_island(request.user))
    # 港に停泊中の商船（案6）と、母港に繋留中の艦隊（W-100）。地図に船を浮かべるための材料
    data["sea_traffic"] = _sea_traffic(island)
    data["harbor_fleets"] = military_views.harbor_fleets(island, viewer)
    facilities = [
        {
            "number": f.number,
            "kind": f.kind,
            "x": f.x,
            "y": f.y,
            "built": f.built,
            "level": (f.ext or {}).get("level"),
            # 地図が絵を選ぶ: 作り方（綿の畑・銅の鉱山など）、農場の段階（FM-50）、
            # 建て増しの規模（FM-47）
            "recipe": f.recipe,
            "grade": (f.ext or {}).get("grade"),
            "size": (f.ext or {}).get("size", 1),
            # 小さく建てた施設（FM-85）の大きさ（全力の 1 つ分に対する %。ふつうの施設には付けない）
            **({"share": share} if (share := display.size_share(f)) is not None else {}),
            # 複数パターンの絵の番号（建てた時に決まり、あとから変わらない。docs/map-art.md）
            "look": facility_look(island.id, f.number, f.ext),
            "status": f.status,
            "rate": f.operating_rate,
            # 地図の止まった印: 出すかと、印の組（電力・原料・人手・お金など）。理由の表
            # hakoniwa_core/stops.py で決め、地図は組の名前で印の絵を選ぶ（W-34）
            **_stop_fields(get_game().config, f),
            **({"hidden": True} if (f.ext or {}).get("hidden") else {}),
        }
        for f in facility_rows  # マスを持つ施設だけ
        # 隠した施設（MI-62）は、持ち主と、見つけた国（と同盟国）にだけ見える
        if display.sees_facility(f, mine, viewer.id if viewer else None)
    ]
    return _json(
        {
            "id": island.id,
            "name": island.name,
            "size": island.size,
            "turn": island.world.turn,
            "capital": [island.capital_x, island.capital_y]
            if island.capital_x is not None
            else None,
            "regime": island.regime,
            "capital_buildings": _capital_buildings(island.regime, island.ext, get_game().defs),
            "mine": mine,
            "facilities": facilities,
            **data,
        }
    )


def facility_look(island_id: int, number: int, ext: dict[str, Any] | None = None) -> int:
    """施設の絵のパターンを選ぶ番号（0 以上の整数）。地図は look % パターンの数 + 1 を描く。

    島の番号と施設の番号から決める。施設の番号は建てる時に付き、取り壊しても使い回さない
    （hakoniwa_core の next_facility_id）ので、同じ施設の番号は建ってから変わらない
    （規模が上がっても、体制が変わっても同じ。12-04 本人「建設時にパターンが決まる。
    あとから勝手に変わったりしない」）。拡張欄に look があればそれを使う
    （あとで建てた時に番号を保存する形に変えても、この口はそのまま）。
    """
    stored = (ext or {}).get("look")
    if isinstance(stored, int) and stored >= 0:
        return stored
    digest = hashlib.blake2s(f"{island_id}:{number}".encode(), digest_size=4).digest()
    return int.from_bytes(digest, "big") & 0x7FFFFFFF


def _stop_fields(config: Any, f: Any) -> dict[str, Any]:
    """地図の施設の止まった印の欄（stopped は前からの真偽、stop は印の組。動いていれば空）。"""
    group = stops.stop_mark(config, f.status, f.operating_rate, f.ext or {})
    return {"stopped": bool(group), "stop": group}


def _sea_traffic(island: m.Island) -> int:
    """島の俯瞰図の沖に浮かべる商船の隻数（案6）: この島から出た荷とこの島へ向かう荷の、
    航海中の重さを船の数に直して切り上げた数（世界地図の航路の船の数と同じ換算。公開の情報）。"""
    config = get_game().config
    shipments = trade_views.world_state(island.world)["shipments"]
    load = sum(s["load"] for s in shipments if island.id in (s["from"], s["to"]))
    return math.ceil(trade_ships.ships_of_load(config, load) / trade_ships.MILLI)


def _freight(island: m.Island) -> dict[str, Any]:
    """陸のマスごとの、拠点（首都と大きな町）まで運ぶときの運賃（freight）と、その単位（freight_unit）。

    rate: 片側の運賃の率（1万分の1）。拠点に行けないマスは上限（freight_max）の率。
    ton: 荷 1 トンを運ぶ運賃（自国通貨。売り手と買い手の分の合計）。運賃を重さで数えるとき
    （freight.weight）は率が財ごとに違うので、こちらを出す。上限はなく、拠点に行けないマスは null。
    """
    game = get_game()
    state = load_island(island)
    size = island.size
    values: dict[tuple[int, int], float]
    if freight.by_weight(game.config):
        costs = freight.hub_costs(state, game.defs, game.config)
        values = {pos: display.weight_price(cost) for pos, cost in costs.items()}
        unit, top = "ton", None
    else:
        values = dict(freight.hub_rates(state, game.defs, game.config))
        unit, top = "rate", to_basis(game.config.get("freight.max_rate"))
    return {
        "freight": [values.get((i % size, i // size)) for i in range(size * size)],
        "freight_max": top,
        "freight_unit": unit,
    }


@require_GET
def tile(request, island_id: int, x: int, y: int):
    try:
        row = m.Tile.objects.select_related("island").get(island_id=island_id, x=x, y=y)
    except m.Tile.DoesNotExist as e:
        raise Http404 from e
    game = get_game()
    d = game.defs
    island = display.island_for_naming(row.island)
    ext = row.ext or {}
    data: dict[str, Any] = {
        "x": row.x,
        "y": row.y,
        "terrain": row.terrain,
        "terrain_name": d.name("terrain", row.terrain, display.defs_lang(d)),
        "population": row.population,
        "place": place_of(island, row.x, row.y, game.config),
        "zone": row.zone,
        "pollution": row.pollution,
        "employed": ext.get("employed", 0),
        "happiness": ext.get("happiness"),
        "power": ext.get("power"),
        "capital": island.capital == (row.x, row.y),
    }
    if "fertility" in ext:  # 平地の肥沃度（フェーズ3-2。1000 分の 1）
        data["fertility"] = ext["fertility"] / 1000
    # インフラの整備度と並んでいる工事（フェーズ2-3）。送電線の表示は送電網の整備度で決まる
    economy = row.island.economy or {}
    data.update(display.infra_view(row.infra, economy.get("infra", {}).get("queue", []), x, y))
    if data["works"]:
        data["works_total"] = len(economy["infra"]["queue"])
        data["works_why"] = display.works_why(economy)
    if data["capital"]:
        data["capital_name"] = island.names.get("capital", "")
        data["capital_buildings"] = [
            display.message(f"capital_building_{b}")
            for b in _capital_buildings(island.regime, island.ext, d)
        ]
    f = m.Facility.objects.filter(island_id=island_id, x=x, y=y).first()
    viewer = letter_services.own_island(request.user)
    mine = _mine(request, row.island)
    visible = {
        str(facility.number)
        for facility in row.island.facilities.all()
        if display.sees_facility(facility, mine, viewer.id if viewer else None)
    }
    data["pollution"] = display.visible_pollution(row.pollution, ext, visible, mine)
    if f is not None and not display.sees_facility(f, mine, viewer.id if viewer else None):
        data.update(employed=0, happiness=None, power=None)
        f = None
    if f is not None:
        data["facility"] = display.facility_info(f, island, _mine(request, row.island))
    if f is None:
        water = _site_water(row)
    else:
        water = hydro.plant(row.island, f) if f.built else None
    if water is not None:  # 水力発電所の見込み（W-148）と、建っている発電所の水（UI-127）
        data["water" if f is None else "facility_water"] = water
    care = hospitals.hospital(row.island, f) if f is not None else None
    if care is not None:  # 病院の受け持てる人数と、医療の届いた人（UI-145）
        data["facility_health"] = care
    if mine and f is None and reclamation.reclaimable(d, row.terrain):
        data["reclaim"] = _reclaim(row)
    return _json(data)


def _reclaim(row: m.Tile) -> dict[str, Any]:
    """浅瀬の埋め立て（W-293）の見込み: 埋め立てられないわけ（なければ None）と、工期・人手と、
    今の値段と平均賃金で数えた費用（島の年の GDP に対する割合も）。島の持ち主にだけ出す。"""
    game = get_game()
    state = load_island(row.island)
    found = reclamation.problem(state, game.defs, game.config, row.x, row.y)
    est = reclamation.estimate(state, game.defs, game.config)
    return {
        "reason": None if found is None else display.message(found[0], **found[1]),
        "turns": round(est.turns),
        "labor": est.labor,
        "cost": display.money_text(est.cost, _currency(row.island)),
        "gdp_share": round(est.cost / est.gdp, 2) if est.gdp > 0 else None,
    }


def _site_water(row: m.Tile) -> dict[str, Any] | None:
    """山のマスに水力発電所を建てたときの見込み（年の平均の出力。全力を 100）。集水域は周りのマスの
    地形で決まる。近くの水力発電所と水を分け合うので、島の施設も読む。"""
    defs = get_game().defs
    if row.terrain != "mountain":
        return None
    kind, spec = next(
        (
            (k, w)
            for k, v in defs.facilities.items()
            if v.get("buildable") is not False
            and (w := nature.water_spec(v["recipes"].get("default", {}))) is not None
            and row.terrain in v["terrain"]
        ),
        (None, None),
    )
    if spec is None:
        return None
    here = nature.water_factor(load_island(row.island), defs, spec, row.x, row.y, weather=False)
    return {
        "kind": kind,
        "kind_name": defs.name("facilities", kind, display.defs_lang(defs)),
        "percent": round(here * 100),
        "min": round(spec["min"] * 100),
        "buildable": here >= spec["min"],
    }


# --- 統計（経済・市場・施設・金融の画面） ---------------------------------------------


def _mine(request, island: m.Island) -> bool:
    return request.user.is_authenticated and island.owner_id == request.user.id


def _currency(island: m.Island) -> str:
    return (island.names or {}).get("currency_symbol", "")


@require_GET
def economy(request, island_id: int):
    """統計の系列。?names=gdp,cpi,price.*（末尾の * はその頭の統計すべて）&from=&to=（ターン）。

    名前を決めなければ経済の画面のグラフの統計を、範囲を決めなければ直近の 120 ターンを返す。
    currency=official なら、お金の系列を末尾のターンの公式の基準通貨に直す。
    他国の島には銀行ごとの統計を返さない。
    """
    island = get_object_or_404(m.Island, pk=island_id)
    names = [n.strip() for n in request.GET.get("names", "").split(",") if n.strip()]
    start, end = reports.turn_range(island, request.GET.get("from"), request.GET.get("to"))
    mine = _mine(request, island)
    data = reports.series(island, names or reports.default_names(), start, end, mine)
    if request.GET.get("currency") == "official":
        basis = rankings.official_currency(island, end)
        for name, unit in data["units"].items():
            if unit == "money":
                data["series"][name] = [
                    v * basis["factor"] if v is not None else None for v in data["series"][name]
                ]
        return _json({**data, "mine": mine, "currency": basis["symbol"], "currency_basis": basis})
    return _json({**data, "mine": mine, "currency": _currency(island)})


@require_GET
def economy_overview(request, island_id: int):
    """経済の画面の中身: 主な指標と国勢（直近のターンの値）・得意産業と称号・系列を読める統計の
    名前の一覧（choices。画面の「統計を選ぶ」欄と同じ）・経済の画面のグラフの並び（charts。
    見出しと描く統計の名前。HTML の画面を使わない画面（Steam 版）が同じグラフを並べるため）。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    mine = _mine(request, island)
    turn, stats = display.latest_stats(island)
    summary_names = [key for key, _, _ in display.SUMMARY_STATS]
    return _json(
        {
            "island": island.id,
            "mine": mine,
            "stats_turn": turn,
            "currency": _currency(island),
            "tiles": reports.stats_part(reports.with_fiscal(stats), reports.ECONOMY_TILES),
            "summary": reports.stats_part(stats, summary_names),
            "gdp_breakdown": reports.gdp_breakdown(stats, rankings.official_currency(island, turn)),
            "strengths": rankings.island_strengths(island, stats),
            "choices": reports.stat_choices(island, mine),
            "charts": reports.economy_charts(),
            # 幸福度の内訳（W-172。持ち主だけ。他国には None）
            "happiness": reports.happiness_view(island, turn, stats, mine),
        }
    )


@require_GET
def market(request, island_id: int, good: str):
    """財の値段と量の推移と直近のターンの市場。約定の相手と買えなかった施設は持ち主だけ。"""
    island = get_object_or_404(m.Island, pk=island_id)
    if good not in get_game().defs.goods:
        raise Http404
    start, end = reports.turn_range(island, request.GET.get("from"), request.GET.get("to"))
    return _json(
        reports.market_series(island, good, start, end, _mine(request, island), _currency(island))
    )


@require_GET
def facility_book(request, island_id: int, number: int):
    """施設の帳簿の推移（島の持ち主だけ）。?from=&to=（ターン）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    if not _mine(request, island):
        return _json({"error": gettext("施設の帳簿は島の持ち主だけが見られます")}, status=403)
    start, end = reports.turn_range(island, request.GET.get("from"), request.GET.get("to"))
    data = reports.facility_book(island, number, start, end, _currency(island))
    if data is None:
        raise Http404
    return _json(data)


@require_GET
def facility(request, island_id: int, number: int):
    """施設のページ（UI-72）と同じ中身。持ち主には帳簿・借入・この施設に出ている命令・前のターンの
    結果・出せる命令（actions）も。ほかの人には地図のマスの窓と同じ公開の中身。見えない施設は
    404。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    viewer = letter_services.own_island(request.user)
    data = facility_views.facility_data(
        island, number, _mine(request, island), viewer.id if viewer else None
    )
    if data is None:
        town = _town_hint(island, number)
        if town is not None:  # 町（住まい）は施設のページが無い。マスの窓を案内する（No.15）
            return _json(town, status=404)
        raise Http404
    return _json({"island": island.id, **data})


def _town_hint(island: m.Island, number: int) -> dict[str, Any] | None:
    """番号が町（住まい）なら、施設の詳細の代わりに読むマスの API を教える。"""
    row = island.facilities.filter(number=number).first()
    if row is None or row.kind != fac.housing_kind(get_game().config):
        return None
    x, y = row.x, row.y
    return {
        "error": "town_has_no_facility_page",
        "message": gettext("町（住まい）には施設のページがありません。マスの API で読んでください"),
        "tile": [x, y],
        "url": reverse("api_tile", args=[island.id, x, y]),
    }


@require_GET
def finance(request, island_id: int):
    """金融の統計と中央銀行の方針。持ち主には銀行ごとの帳簿と金融の政策も。"""
    island = get_object_or_404(m.Island, pk=island_id)
    return _json(reports.finance_data(island, _mine(request, island), _currency(island)))


@require_GET
def stocks(request, island_id: int):
    """株式市場（設計書 16）: 取引所・株価指数・銘柄の表（値段・時価総額・PER・PBR・配当の利回り・
    売り買い・株主）・株主の内訳・公募の予定。だれにでも。持ち主には取引所の命令を出せるかも。
    株式市場のない世界は enabled が偽。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    return _json(stocks_view.stocks_data(island, _mine(request, island), _currency(island)))


# --- 貿易と為替（フェーズ3-1） --------------------------------------------------------


@require_GET
def trade(request, island_id: int):
    """島の貿易。だれにでも輸出・輸入・貿易収支・船の数と貿易圏の加盟を、持ち主には貿易圏の値段・
    契約・商社・船団と港・運ぶ途中の荷・海外の商人も（server/web/trade.py）。?bloc=（島の入って
    いない貿易圏の番号）を付けるとその圏の財ごとの値段 other_bloc も、?good=（財）を付けると全部の
    貿易圏の値段の比べ compare も、持ち主に返す（UI-126）。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    bloc, good = request.GET.get("bloc") or None, request.GET.get("good") or None
    data = trade_views.trade_data(
        island, _mine(request, island), _currency(island), bloc=bloc, good=good
    )
    if bloc is not None and data.get("other_bloc", 0) is None:
        text = gettext("島の入っていない貿易圏の番号ではありません（番号は other_blocs の id）")
        return _json({"error": text}, status=404)
    if good is not None and data.get("compare", 0) is None:
        return _json({"error": gettext("商社が貿易圏で売り買いする財ではありません")}, status=404)
    return _json(data)


@require_GET
def fx(request, island_id: int):
    """為替と国際収支。だれにでもレート・国全体の数・推移（?from=&to=）を、持ち主には外貨の
    持ち高と非居住者の預金の内訳も。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    data = trade_views.fx_data(
        island,
        _mine(request, island),
        _currency(island),
        request.GET.get("from"),
        request.GET.get("to"),
    )
    return _json(data)


# --- 政治と計画（フェーズ3-4） ----------------------------------------------------------


@require_GET
def island_politics(request, island_id: int):
    """政治。だれにでも体制・政情とその段階・支持率・議席・選挙・混乱期間・報道と集会の扱いを、
    持ち主には政情の内訳・出来事・採決の履歴・たまった不満・警察・動員も（server/web/politics.py）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    return _json(politics_views.politics_data(island, _mine(request, island)))


@require_GET
def island_military(request, island_id: int):
    """軍（フェーズ4-2）。持ち主には兵の数・士気・練度・国防費・部隊・艦隊・基地・陣地を、ほかの国には
    国全体の兵の数と国防費と見えた艦隊（MI-26・MI-55。server/web/military.py）。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    viewer = letter_services.own_island(request.user)
    return _json(
        {
            "military": military_views.brief(
                island, _mine(request, island), viewer.id if viewer else None
            )
        }
    )


@require_GET
def world_fleets(request):
    """世界マップの艦隊: 自分の艦隊と、見える範囲に入ったほかの国の艦隊（前に見た所とターンも）。"""
    w = m.World.objects.order_by("id").first()
    if w is None:
        return _json({"turn": 0, "viewer": None, "mine": [], "seen": []})
    viewer = letter_services.own_island(request.user)
    return _json(military_views.world_fleets(w, viewer.id if viewer else None))


@require_GET
def island_diplomacy(request, island_id: int):
    """外交。だれにでも戦争の状態・効いている条約・終わった条約・条約の違反の記録を、持ち主には返事待ちの
    条約の提案（届いたもの・出したもの）と命令の選択肢も（server/web/diplomacy.py）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    return _json(diplomacy_views.diplomacy_data(island, _mine(request, island)))


@require_GET
def news(request):
    """世界の近況（?page=）。全部の国の主な出来事を新しい順に。誰でも読める（server/web/news.py）。"""
    world = m.World.objects.order_by("id").first()
    if world is None:
        return _json({"turn": 0, "page": 1, "pages": 1, "count": 0, "entries": []})
    return _json(news_views.news_data(world, request.GET.get("page")))


@require_GET
def help_text(request):
    """手引き（/help/ など）を見出しごとの文字で。?which=start|general|chain|fx|ai|hakoniwa
    （AI 用の道具 guide と同じページ。省くと手引きの一覧だけ）。誰でも読める。"""
    which = request.GET.get("which")
    if not which:
        return _json({"pages": helptext.page_list()})
    data = helptext.help_data(request, which)
    if data is None:
        return _json(
            {"error": gettext("手引きの名前が違います"), "pages": helptext.page_list()}, 404
        )
    return _json(data)


@require_GET
def island_country(request, island_id: int):
    """国の公開ページ。だれにでも国旗・名前・元首・体制・通貨・人口・紹介文・年表（国ごとの紀年の
    日付）・来訪者の一言を、持ち主には紀年の選択肢と紹介文の元の文も。書き込みは
    server/country/api.py。"""
    island = get_object_or_404(m.Island.objects.select_related("world", "owner"), pk=island_id)
    viewer = letter_services.own_island(request.user)
    return _json(country_views.country_data(island, _mine(request, island), viewer))


@require_GET
def island_plan(request, island_id: int):
    """計画経済の計画と値段の規制。だれにでも国全体の行列と強制貯蓄を、持ち主には公定価格・生産
    目標と達成率・重点産業・財ごとの行列と、値段の上限と下限も。"""
    island = get_object_or_404(m.Island, pk=island_id)
    mine = _mine(request, island)
    _, stats = display.latest_stats(island)
    data = politics_views.plan_data(island, mine, stats)
    return _json({**data, "mine": mine, **reports.stats_part(stats, pages.PLAN_STATS)})


# --- 画面だけにあった中身（施設・財政・市場の表・産業の鎖・ターンログ・順位） ---------------
# 画面と同じ値を、同じ見せる範囲で JSON にしたもの。


@require_GET
def facilities(request, island_id: int):
    """施設の画面: 国全体の施設の統計と、持ち主には施設ごとの状態・人手・損益・預金・借入。"""
    island = get_object_or_404(m.Island, pk=island_id)
    mine = _mine(request, island)
    turn, stats = display.latest_stats(island)
    data: dict[str, Any] = {
        "island": island.id,
        "mine": mine,
        "stats_turn": turn,
        "stats": reports.stat_rows(stats, pages.FACILITY_STATS, _currency(island)),
        "towns": reports.town_rows(island),
        "industry_workers": reports.industry_workers(island),
        "fuel_reserves": display.fuel_reserves(island) if mine else [],
    }
    if mine:
        data["table"] = reports.facility_rows(island, _currency(island))
        upkeep = upkeep_view.island_info(stats, _currency(island))
        if upkeep is not None:  # 企業向けサービス（設計書 17）のある世界だけ
            data["upkeep"] = upkeep
    else:  # 他国には企業の名前・所有・施設の数と種類・働く人だけ
        state = display.island_for_naming(island)
        data["firms"] = reports.firm_rows(island, state, _currency(island), mine=False)
    return _json(data)


@require_GET
def fiscal(request, island_id: int):
    """財政の画面: 国庫の収入と支出、予算と使った額、税率、国債の一覧（持ち主には持ち手も）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    mine = _mine(request, island)
    turn, stats = display.latest_stats(island)
    return _json(
        {
            "island": island.id,
            "mine": mine,
            "stats_turn": turn,
            "fiscal": reports.fiscal_view(island, stats, _currency(island), mine),
            "bonds": reports.bond_rows(island, _currency(island), mine),
        }
    )


@require_GET
def households(request, island_id: int):
    """家計のページ（W-346・UI-120）と同じ中身（島の持ち主だけ）: 家計の使う額の予定と使った額
    （summary）、品目ごとの取り置いた額・使った額・預金に戻した額・指値の範囲・家計の買い注文と
    買えた量・買えなかった量の分け・注文に出さなかった量（rows）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    if not _mine(request, island):
        return _json(
            {"error": gettext("家計の買い物の中身は島の持ち主だけが見られます")}, status=403
        )
    turn, stats = display.latest_stats(island)
    view = households_view.households_view(island, turn, stats, _currency(island))
    return _json({"island": island.id, "stats_turn": turn, **view})


@require_GET
def market_table(request, island_id: int):
    """市場の画面の表: 財ごとの値段・変わり方・売買量・買いたかった量と売りたかった量・生産量・
    在庫。持ち主には、原料を買えずに止まった施設も。"""
    island = get_object_or_404(m.Island, pk=island_id)
    mine = _mine(request, island)
    turn, stats = display.latest_stats(island)
    data: dict[str, Any] = {
        "island": island.id,
        "mine": mine,
        "turn": reports.market_turn(island),
        "rows": reports.market_table(island, stats, _currency(island), mine),
    }
    if mine:
        state = display.island_for_naming(island)
        data["short"] = reports.short_facilities(island, state)
        # 品不足の財の打てる手（ホームの「今月すべきこと」と同じ。Steam 版の不足の案内も読む）。
        # 売りが残っていて指値が届かなかっただけの財には付けない（UI-133）
        settling = shortage_advice.settling(island)
        outside = trade_views.bloc_advice(island).outside
        for row in short_goods(data["rows"]):
            row["advice"] = shortage_advice.advice(state, row["good"], settling, outside=outside)
    return _json(data)


@require_GET
def chain(request, island_id: int):
    """産業の鎖（誰にでも。見えない隠した施設は数えない）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    mine = _mine(request, island)
    viewer = letter_services.own_island(request.user)
    _, stats = display.latest_stats(island)
    return _json(
        chain_views.chain_view(
            island, stats, _currency(island), mine, viewer.id if viewer else None
        )
    )


@require_GET
def turn_log(request, island_id: int):
    """ターンログ（誰にでも。画面と同じ）。?from=&to=（ターン）。決めなければ、記録のある最後の
    ターンだけ。1回に返すのは LOG_TURNS_MAX ターン分まで（新しいほうを残す）。
    kind と facility で、公開してよい行から出来事・施設の種類を絞る。"""
    island = get_object_or_404(m.Island, pk=island_id)
    last = island.logs.aggregate(t=Max("turn"))["t"]
    if last is None:
        return _json({"island": island.id, "from": None, "to": None, "entries": []})
    end = _turn_arg(request.GET.get("to"), last)
    start = _turn_arg(request.GET.get("from"), end)
    start = max(start, end - overview.LOG_TURNS_MAX + 1)
    return _json(
        {
            "island": island.id,
            "from": start,
            "to": end,
            "entries": overview.log_range(
                island,
                start,
                end,
                _mine(request, island),
                request.GET.get("kind"),
                request.GET.get("facility"),
            ),
        }
    )


def _turn_arg(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@require_GET
def rankings_data(request):
    """統計の順位の画面（?base=島の番号 で、お金の額を直す通貨。決めなければ見る人の国の通貨）。"""
    w = m.World.objects.order_by("id").first()
    if w is None:
        return _json({"turn": 0, "categories": [], "industries": []})
    own = None
    if request.user.is_authenticated:
        own = m.Island.objects.filter(owner=request.user, world=w).first()
    base = _turn_arg(request.GET.get("base"), -1)
    if not w.islands.filter(pk=base).exists():
        base = rankings.default_base(w, own)
    return _json(rankings.ranking_data(w, base))


# --- AI が遊ぶための入り口（国の要約・差分・自分） -------------------------------------
# 中身は server/web/overview.py。鍵（server/accounts/keys.py）でも、ログインした画面からでも読める。


@require_GET
def me(request):
    """自分: アカウント・使っている AI 用の鍵・自分の島・世界のターン・届いた公電の未読の数。"""
    w = m.World.objects.order_by("id").first()
    turn = w.turn if w else 0
    data: dict[str, Any] = {
        "user": request.user.username if request.user.is_authenticated else None,
        "key": None,
        "island": None,
        "turn": turn,
        "date": display.turn_text(turn),
        "next_turn_at": w.next_turn_at.isoformat() if w and w.next_turn_at else None,
        "turn_schedule": display.turn_schedule(w) if w else None,
    }
    key = getattr(request, "api_key", None)
    if key is not None:
        data["key"] = {
            "name": key.name,
            "prefix": key.prefix,
            "calls_per_minute": settings.HAKONIWA_AI_CALLS_PER_MINUTE,
        }
    island = letter_services.own_island(request.user)
    if island is not None:
        data["island"] = {"id": island.id, "name": island.name, "ai": keys.is_ai_island(island)}
        data["unread_letters"] = letter_services.unread_count(island)
    return _json(data)


@require_GET
def summary(request, island_id: int):
    """国の要約: 主な指標と GDP の内訳、前のターンからの変化、政情、施設と工事、財の値段と品切れ、
    満期の近い国債、直近のターンの出来事、注意、貿易の 1 行。持ち主には今月すべきこと（todo）・
    赤字の施設・命令の列と結果・公電も。"""
    island = get_object_or_404(m.Island.objects.select_related("owner", "world"), pk=island_id)
    viewer = letter_services.own_island(request.user)
    return _json(overview.summary(island, _mine(request, island), viewer.id if viewer else None))


@require_GET
def changes(request, island_id: int):
    """ターン since より後に起きたこと（?since=ターン。決めなければ前のターンから）。"""
    island = get_object_or_404(m.Island.objects.select_related("world"), pk=island_id)
    since = _turn_arg(request.GET.get("since"), island.world.turn - 1)
    mine = _mine(request, island)
    return _json(overview.changes(island, since, mine, _secret_orders(), _hidden_orders()))


# --- 命令 -------------------------------------------------------------------


def _check_order(island: m.Island, state, kind: Any, payload: Any):
    """命令を確かめる。種類が文字でないもの（JSON の型違い）は、知らない命令として断る。"""
    if not isinstance(kind, str):
        return OrderCheck(False, "reason_unknown_order")
    result = check_order(get_game().defs, get_game().registry, state, kind, payload)
    if kind == "create_bloc" and result.reason not in _MALFORMED:
        existing = trade_views.world_state(island.world)["blocs"]
        if trade_blocs.find_by_name(existing, payload["name"]) is not None:
            return OrderCheck(False, "reason_bloc_name_taken")
    return result


@require_http_methods(["GET", "PUT"])
def orders(request, island_id: int):
    """GET: 待っている命令の列と行政力。PUT: 列を丸ごと置き換える（島の持ち主だけ）。

    PUT に version（GET の答えの版）を付けると、その後にほかの画面や道具で列が変わっていれば
    置き換えずに 409 を返す（古い列で上書きして、足した命令を消さないため。UI-74）。画面は
    1 件ずつの API（order_items・order_item・order_sequence）を使う。
    新しく足す命令に打ち間違いに見えるものか戻せないものがあれば、送りに confirm: true が
    付いていない限り並べずに、確かめの文を 428 で返す（UI-75。order_confirm）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    if request.method == "GET":
        mine = _mine(request, island)
        data = _orders_view(island, mine)
        if mine and request.GET.get("check") == "1":  # 命令のページ: 今は実行できない命令の警告も
            data["warnings"] = _queue_warnings(island, load_island(island))
        return _json(data)
    if not request.user.is_authenticated or island.owner_id != request.user.id:
        return _json({"error": gettext("この島の命令は持ち主だけが変えられます")}, status=403)
    try:
        body = jsonbody.loads(request.body or b"{}")
        items = body["orders"]
        if not isinstance(items, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest(gettext("orders の一覧を JSON で送ってください"))
    # 並べておける数は行政力に合わせる（OV-30）。行政力が下がって列が上限を超えていても、今の列の数
    # までなら置き換えられる（並べ替え・消す・入れ替えのため。並べてある命令を消させない）
    limit, full = _queue_room(island)
    if len(items) > limit and len(items) > island.orders.filter(status="pending").count():
        return _json(full, status=400)
    state = load_island(island)
    errors, warnings, notes = [], [], []
    seen: set[tuple[str, bool]] = set()
    # 送った列（置き換えた後の列）。補助を出す命令の注意が、同じ列の予算の命令を見る（UI-115）
    queued = [(it.get("kind"), it.get("payload")) for it in items if isinstance(it, dict)]
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            text = display.message("reason_invalid_payload")
            errors.append(
                {
                    "index": i,
                    "text": text,
                    "details": [gettext("{kind, payload} の形で送ってください")],
                }
            )
            continue
        # 量と値段は見せる単位で受け取り、計算の単位に直して確かめ、並べる（W-30）
        kind = item.get("kind")
        payload = item["payload"] = display.order_payload(kind, item.get("payload"), to_game=True)
        result = _check_order(island, state, kind, payload)
        # 1 度だけ出せばよい命令が同じ向きで 2 つあれば並べない。形の誤った命令は数えない
        # （形の誤りで断る。取り消しかどうかは、形の正しい payload でだけ決まる）
        once = None if result.reason in _MALFORMED else _once_key(kind, payload)
        if once is not None and once in seen:
            errors.append({"index": i, "text": _already_queued(kind, payload), "details": []})
            continue
        if once is not None:
            seen.add(once)
        if result.ok:
            for note in order_notes.notes(island, state, kind, payload or {}, queued):
                notes.append({"index": i, "text": note})  # 通るが思った通りに動かない（注意）
            continue
        text = display.message(result.reason or "reason_unknown_order", **result.args)
        if result.reason in _REFUSED:
            errors.append({"index": i, "text": text, "details": list(result.details)})
        else:
            # 今の島では実行できなくても、前の命令が済めば実行できることがあるので受け付ける
            warnings.append({"index": i, "text": text})
    if errors:
        return _json({"errors": errors}, status=400)
    if body.get("confirm") is not True:
        asks = _confirmations(island, state, items)
        if asks:
            return _json(
                {"error": order_confirm.CONFIRM_TEXT, "confirm": asks},
                status=order_confirm.CONFIRM_STATUS,
            )
    with transaction.atomic():
        if turn_services.order_write_blocked(island):
            return _json({"error": BUSY_TEXT}, status=409)
        stale = _stale(island, body.get("version"))
        if stale is not None:
            return stale
        old = Order.objects.filter(island=island, status="pending")
        # 島の命令の鎖を取った後で、行政力と上限を取り直してもう一度（検証の間にほかの画面で
        # 待ちが減ったり、ターンが進んで行政力が下がったりしても、上限を超えて列を増やさない）
        limit, full = _queue_room(island)
        if len(items) > limit and len(items) > old.count():
            return _json(full, status=400)
        marks = _ai_marks(request, old, items)
        old.delete()
        Order.objects.bulk_create(
            [
                Order(
                    island=island,
                    seq=i + 1,
                    kind=item["kind"],
                    payload=item["payload"],
                    by_ai=marks[i],
                )
                for i, item in enumerate(items)
            ]
        )
    return _json({**_orders_view(island), "warnings": warnings, "notes": notes})


def _queue_room(island: m.Island) -> tuple[int, dict[str, str]]:
    """命令の列に並べておける数と、届いたときに断る答え（OV-30）。

    次のターンの行政力（画面に出す値）から求める。受付は島の命令の鎖を取る前と後の 2 度呼ぶ。"""
    power = display.admin_power(island, display.latest_stats(island)[1])
    return display.queue_limit(power), {"error": display.queue_full_text(power)}


def _ai_marks(request, old, items: list[dict]) -> list[bool]:
    """丸ごと置き換える時の「AI が入れた」の印。AI 用の鍵からなら全部に付け、人からなら、
    前の列で AI が入れた命令と同じ中身の物に印を残す（並べ替えや足し引きで印が消えないように）。"""
    if getattr(request, "api_key", None) is not None:
        return [True] * len(items)
    left: dict[str, int] = {}
    for o in old.filter(by_ai=True):
        key = _order_key(o.kind, o.payload)
        left[key] = left.get(key, 0) + 1
    marks = []
    for item in items:
        key = _order_key(item["kind"], item["payload"])
        marks.append(left.get(key, 0) > 0)
        if marks[-1]:
            left[key] -= 1
    return marks


BUSY_TEXT = gettext_lazy(
    "いま更新中か、別の書き換えと重なりました。数秒おいてもう一度送ってください"
)
STALE_TEXT = gettext_lazy(
    "命令の列が、読んだ後にほかの画面か道具で変わりました。読み直してから送ってください"
    "（version は今の版）"
)
GONE_TEXT = gettext_lazy("その命令はもうありません（実行されたか、ほかの画面で消されました）")


def queue_version(island: m.Island) -> str:
    """待っている命令の列の版（命令の番号と順番から作る）。足す・消す・並べ替える・実行するたびに
    変わるので、古い列を元にした丸ごとの置き換えを見分けられる（UI-74）。"""
    rows = island.orders.filter(status="pending").order_by("seq", "id").values_list("id", "seq")
    text = ",".join(f"{i}:{s}" for i, s in rows)
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _stale(island: m.Island, version: Any) -> JsonResponse | None:
    """送られた版（省けば見ない）が今の列の版と違えば 409 の答え。"""
    if version is None:
        return None
    current = queue_version(island)
    if version == current:
        return None
    return _json({"error": STALE_TEXT, "version": current}, status=409)


def _owner_only(request, island: m.Island) -> JsonResponse | None:
    if _mine(request, island):
        return None
    return _json({"error": gettext("この島の命令は持ち主だけが変えられます")}, status=403)


def _queue_warnings(island: m.Island, state) -> list[dict[str, Any]]:
    """待っている命令のうち、今の島では実行できないもの（列の位置・命令の番号・わけ）。"""
    out = []
    pending = island.orders.filter(status="pending").order_by("seq", "id")
    for i, o in enumerate(pending):
        result = _check_order(island, state, o.kind, o.payload)
        if not result.ok:
            text = display.message(result.reason or "reason_unknown_order", **result.args)
            out.append({"index": i, "id": o.id, "text": text})
    return out


def _changed(island: m.Island, state=None, **extra: Any) -> JsonResponse:
    """1 件ずつの書き換えの答え: 今の列（版つき）と、今は実行できない命令の警告。"""
    state = state if state is not None else load_island(island)
    view = _orders_view(island)
    return _json({**view, "warnings": _queue_warnings(island, state), **extra})


# 1 度だけ出せばよい命令（国営の取引所を開く・民間の取引所の許可とその取り消し・民間銀行の免許）。
# 同じ向きの物がもう列で待っていれば足さない。画面にも同じ止めがある（orders.js の ONCE）が、別の
# 画面・API・AI の道具から重ねても 1 つにするため、受け付ける側でも止める
ONCE_ORDERS = frozenset({"open_stock_exchange", "grant_exchange_license", "grant_bank_license"})
# 形の誤りと既存の貿易圏との同名は並べずに 400 で断る。ほかのわけは警告にする。
_MALFORMED = ("reason_unknown_order", "reason_invalid_payload")
_REFUSED = (*_MALFORMED, "reason_bloc_name_taken")


def _once_key(kind: Any, payload: Any) -> tuple[str, bool] | None:
    """1 度だけ出せばよい命令なら (種類, 取り消しか)。ほかの命令は None。"""
    if not isinstance(kind, str) or kind not in ONCE_ORDERS:
        return None
    return kind, bool(isinstance(payload, dict) and payload.get("revoke"))


def _already_queued(kind: str, payload: Any) -> str:
    text = display.describe_order(kind, payload if isinstance(payload, dict) else {})
    return gettext("「{text}」は、もう命令の列に入っています").format(text=text)


def _waits_already(pending, once: tuple[str, bool] | None) -> bool:
    """1 度だけ出せばよい命令 once と同じ向きの物が、待っている命令の列 pending にあるか。"""
    if once is None:
        return False
    waiting = pending.filter(kind=once[0]).values_list("payload", flat=True)
    return any(_once_key(once[0], other) == once for other in waiting)


@require_http_methods(["POST"])
def order_items(request, island_id: int):
    """命令を 1 つ、列の最後に足す（島の持ち主だけ。UI-74）。本文は {kind, payload}。

    今の列を読み直さずにサーバーが最後に足すので、2 つの画面や道具で同時に足しても消えない。
    形の誤りは 400、確かめの要る命令（UI-75）は confirm: true が付いていなければ 428 と確かめの文、
    今の島では実行できない命令は警告（warning）を付けて受け付ける。1 度だけ出せばよい命令
    （ONCE_ORDERS）は、同じ向きの物がもう列にあれば 400。答えは今の列と、足した命令の番号
    （added）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    refused = _owner_only(request, island)
    if refused is not None:
        return refused
    try:
        body = jsonbody.loads(request.body or b"{}")
    except ValueError:
        return HttpResponseBadRequest(gettext("JSON で送ってください"))
    if not isinstance(body, dict) or not isinstance(body.get("payload", {}), dict):
        return HttpResponseBadRequest(gettext("命令は1つずつ {kind, payload} の形で送ってください"))
    # 並べておける数は次のターンの行政力の決めた月数分（OV-30。下がって超えた列には足せない）
    limit, full = _queue_room(island)
    pending = island.orders.filter(status="pending")
    if pending.count() >= limit:
        return _json(full, status=400)
    state = load_island(island)
    kind = body.get("kind")
    payload = display.order_payload(kind, body.get("payload", {}), to_game=True)
    result = _check_order(island, state, kind, payload)
    warning = ""
    notes_now: list[str] = []  # 通るが思った通りに動かないと分かっている命令への注意
    if not result.ok:
        text = display.message(result.reason or "reason_unknown_order", **result.args)
        if result.reason in _REFUSED:
            return _json({"error": text, "details": list(result.details)}, status=400)
        warning = text  # 前の命令が済めば実行できることがあるので受け付ける
    else:
        notes_now = order_notes.notes(island, state, kind, payload or {})
    # 形の誤りを弾いた後で、1 度だけ出せばよい命令の重ねを見る（確かめの文を出す前に断る）
    once = _once_key(kind, payload)
    if _waits_already(pending, once):
        return _json({"error": _already_queued(kind, payload)}, status=400)
    if body.get("confirm") is not True:
        notes = order_confirm.confirmations(order_confirm.Context(island, state), kind, payload)
        if notes:
            text = display.describe_order(kind, payload, display.facility_labels(island))
            ask = {"index": 0, "kind": kind, "text": text, "notes": notes}
            return _json(
                {"error": order_confirm.CONFIRM_TEXT, "confirm": [ask]},
                status=order_confirm.CONFIRM_STATUS,
            )
    with transaction.atomic():
        if turn_services.order_write_blocked(island):
            return _json({"error": BUSY_TEXT}, status=409)
        # 鎖を取った後で、行政力と上限も取り直す（検証の間にターンが進んで行政力が下がっても
        # 上限どおりにする）
        limit, full = _queue_room(island)
        queue = pending.aggregate(count=Count("pk"), top=Max("seq"))
        if queue["count"] >= limit:
            return _json(full, status=400)
        # 島の命令の鎖を取った後でもう一度（2 つの画面や道具から同時に来ても 1 つ。上限と同じ）
        if _waits_already(pending, once):
            return _json({"error": _already_queued(kind, payload)}, status=400)
        top = queue["top"] or 0
        by_ai = getattr(request, "api_key", None) is not None
        order = Order.objects.create(
            island=island, seq=top + 1, kind=kind, payload=payload, by_ai=by_ai
        )
    return _changed(island, state, added=order.id, warning=warning, notes=notes_now)


@require_http_methods(["DELETE"])
def order_item(request, island_id: int, order_id: int):
    """待っている命令を 1 つ消す（島の持ち主だけ。UI-74）。もうなければ 404 と今の列。"""
    island = get_object_or_404(m.Island, pk=island_id)
    refused = _owner_only(request, island)
    if refused is not None:
        return refused
    with transaction.atomic():
        if turn_services.order_write_blocked(island):
            return _json({"error": BUSY_TEXT}, status=409)
        deleted, _ = island.orders.filter(pk=order_id, status="pending").delete()
    if not deleted:
        return _json({**_orders_view(island), "error": GONE_TEXT}, status=404)
    return _changed(island)


@require_http_methods(["POST"])
def order_sequence(request, island_id: int):
    """待っている命令を並べ替える（島の持ち主だけ。UI-74）。本文は {"ids": [命令の番号を上から]}。

    もうない番号（実行された・ほかの画面で消された）は飛ばし、ids にない命令（ほかの画面で足した
    命令）は、今の順のまま後ろに置く。version（列の版）を付けると、変わっていれば 409。"""
    island = get_object_or_404(m.Island, pk=island_id)
    refused = _owner_only(request, island)
    if refused is not None:
        return refused
    try:
        body = jsonbody.loads(request.body or b"{}")
        ids = body["ids"]
        if not isinstance(ids, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in ids
        ):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest(gettext("ids に命令の番号の一覧を JSON で送ってください"))
    with transaction.atomic():
        if turn_services.order_write_blocked(island):
            return _json({"error": BUSY_TEXT}, status=409)
        stale = _stale(island, body.get("version"))
        if stale is not None:
            return stale
        pending = list(island.orders.filter(status="pending").order_by("seq", "id"))
        by_id = {o.id: o for o in pending}
        chosen = list(dict.fromkeys(i for i in ids if i in by_id))
        ordered = [by_id[i] for i in chosen] + [o for o in pending if o.id not in set(chosen)]
        for seq, o in enumerate(ordered, 1):
            o.seq = seq
        Order.objects.bulk_update(ordered, ["seq"])
    return _changed(island)


def _order_key(kind: Any, payload: Any) -> str:
    """同じ命令かを比べる鍵（中身は計算の単位。小数の丸めの差は見ない）。"""

    def plain(value: Any) -> Any:
        if isinstance(value, float):
            return round(value, 6)
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return [plain(v) for v in value]
        return value

    return json.dumps([kind, plain(payload)], sort_keys=True, ensure_ascii=False, default=str)


def _confirmations(island: m.Island, state, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """新しく足す命令（今の列になかった命令）の確かめの文（UI-75）。並べ替えと消すだけなら空。

    列を丸ごと送る作りなので、今待っている命令と同じ種類と中身の命令は数の分だけ足したものに
    数えない。"""
    waiting = Counter(_order_key(o.kind, o.payload) for o in island.orders.filter(status="pending"))
    ctx = order_confirm.Context(island, state)
    asks = []
    for i, item in enumerate(items):
        key = _order_key(item.get("kind"), item.get("payload"))
        if waiting[key] > 0:
            waiting[key] -= 1
            continue
        texts = order_confirm.confirmations(ctx, item.get("kind"), item.get("payload"))
        if texts:
            text = display.describe_order(
                item["kind"], item.get("payload") or {}, display.facility_labels(island)
            )
            asks.append({"index": i, "kind": item["kind"], "text": text, "notes": texts})
    return asks


@require_http_methods(["POST"])
def check(request, island_id: int):
    """命令を1つ、今の島の状態で確かめる（並べる前の確認用。島の持ち主だけ。ほかの人に返すと、
    倉庫の中身など持ち主だけの値を確かめの結果から読めてしまう）。"""
    island = get_object_or_404(m.Island, pk=island_id)
    if not _mine(request, island):
        return _json({"error": gettext("この島の命令は持ち主だけが確かめられます")}, status=403)
    try:
        body = jsonbody.loads(request.body or b"{}")
    except ValueError:
        return HttpResponseBadRequest(gettext("JSON で送ってください"))
    if not isinstance(body, dict) or not isinstance(body.get("payload", {}), dict):
        return HttpResponseBadRequest(gettext("命令は1つずつ {kind, payload} の形で送ってください"))
    state = load_island(island)
    payload = display.order_payload(body.get("kind"), body.get("payload"), to_game=True)
    result = _check_order(island, state, body.get("kind"), payload)
    text = "" if result.ok else display.message(result.reason or "", **result.args)
    data = {"ok": result.ok, "text": text, "details": list(result.details)}
    # 打ち間違いに見えるか、戻せない命令なら、並べるときに聞く確かめの文も先に返す（UI-75）
    asks = order_confirm.confirmations(
        order_confirm.Context(island, state), body.get("kind"), payload
    )
    if asks:
        data["confirm"] = asks
    if result.ok:  # どう読んだか（率の % や量の単位）を見られるように、命令の列と同じ説明を添える
        data["summary"] = display.describe_order(
            body["kind"], payload or {}, display.facility_labels(island)
        )  # 計算の単位で渡す
    if result.ok and body.get("kind") == "build":
        # 建てても人手が集まるかを見られるように、通勤圏の労働者の数を添える
        payload = body["payload"]
        kind, x, y = payload["facility"], payload["x"], payload["y"]
        labor, employed = fac.commute_labor(get_game().defs, get_game().config, state, kind, x, y)
        radius = fac.commute_radius(get_game().defs, get_game().config, kind)
        data["commute"] = {"radius": radius, "labor": labor, "employed": employed}
        data["notes"] = _build_notes(state, kind, x, y, labor - employed)
        data["notes"] += _budget_notes(island, state, kind)
        # 回収業者とくずを使う施設: 島で集まるくずの見込み（UI-122）。建て増しは今の作り方で見る
        target = fac.expansion_target(state, kind, x, y)
        recipe = payload.get("recipe") or fac.default_recipe(get_game().defs, kind)
        data["notes"] += urban_mine.build_notes(state, kind, target.recipe if target else recipe)
        # 病院: ここに建てると新しく医療の届く人と、届く人の多いマス（UI-145）
        care = hospitals.site(state, kind, x, y)
        if care is not None:
            data["health"] = care
    if result.ok:
        # 通るが、出しても思った通りに動かないと分かっている命令（港も船もない島の契約・反対の売りで
        # 休む決まった買い）への注意
        more = order_notes.notes(island, state, body.get("kind"), payload or {})
        if more:
            data["notes"] = data.get("notes", []) + more
    return _json(data)


def _build_notes(state, kind: str, x: int, y: int, free: int) -> list[str]:
    """建てられるが、建てた後に止まりそうなわけ（試し遊びで、確かめの時点で分かっていたのに
    言わなかったもの: 送電網につながらない・通勤圏に空いている働き手が足りない）。"""
    game = get_game()
    notes = []
    if production.reaches_power(state, game.defs, game.config, kind, x, y) is False:
        notes.append(display.message("check_note_no_grid"))
    need = game.defs.facilities[kind].get("workers", 0)
    if need > free:
        notes.append(display.message("check_note_few_workers", free=max(0, free), need=need))
    return notes


def _budget_notes(island: m.Island, state, kind: str) -> list[str]:
    """命令で建てる国の工事は公共事業費（年の予算の月割り）で人手と資材を払う。今の工事と合わせて
    月割りを超えそうなら、建てる前に知らせる（超えた分は作業員を雇えず工事が遅れる）。病院は、建って
    からの賃金と薬を払う医療費（建国の値は 0。PO-76）が足りなければ、それも知らせる。"""
    if not state.has_economy:
        return []
    budget = (island.policy or {}).get("budget") or {}
    cur = (island.names or {}).get("currency_symbol", "")
    notes = []
    now, new = budget_guide.works_month(state, kind)
    month = int(budget.get("construction", 0)) // TURNS_PER_YEAR
    if now + new > month:
        notes.append(
            display.message(
                "check_note_works_budget",
                month=display.money_text(month, cur),
                now=display.money_text(now, cur),
                new=display.money_text(new, cur),
            )
        )
    if hospitals.is_hospital(kind):
        have, need = int(budget.get(HEALTH, 0)), budget_guide.staffed_year(state, HEALTH, kind)
        if have < need:
            notes.append(
                display.message(
                    "check_note_health_budget",
                    have=display.money_text(have, cur),
                    need=display.money_text(need, cur),
                )
            )
    return notes


def _secret_orders() -> Q:
    """実行するまで伏せる命令の条件。

    定義の secret が true か always ならその種類の命令すべて、{項目: 値} なら中身のその項目が
    その値の命令。
    """
    secret = Q(pk__in=[])
    for kind, spec in get_game().defs.orders.items():
        when = spec.get("secret")
        if when is True or when == "always":
            secret |= Q(kind=kind)
        elif when:
            secret |= Q(kind=kind, **{f"payload__{key}": value for key, value in when.items()})
    return secret


def _hidden_orders() -> Q:
    """実行した後も持ち主だけに見せる命令の条件（secret が always の種類。部隊と艦隊への命令）。"""
    hidden = Q(pk__in=[])
    for kind, spec in get_game().defs.orders.items():
        if spec.get("secret") == "always":
            hidden |= Q(kind=kind)
    return hidden


def _orders_view(island: m.Island, mine: bool = True) -> dict[str, Any]:
    """命令の列・行政力・今の政策と、最近実行した命令。

    ほかの国の人（mine でない）には、実行するまで伏せる命令（定義の secret。為替介入・利下げ・
    不履行・国の倉庫の買い入れなど、現実の国が前もって公表しないもの）を待っている列から除き、
    最近の結果からは、伏せる命令のうち失敗したもの（実行されなかったもの）と、実行した後も伏せる命令
    （secret: always。部隊と艦隊への命令）を除く。前もって公表する
    命令（予算・税・関税・備蓄の放出など）と、実行した命令は誰にでも見える。
    """
    d = get_game().defs
    pending = island.orders.filter(status="pending")
    recent = island.orders.exclude(status="pending")
    if not mine:
        secret = _secret_orders()
        pending = pending.exclude(secret)
        recent = recent.exclude(Q(status="failed") & secret).exclude(_hidden_orders())
    pending = pending.order_by("seq", "id")
    turn, stats = display.latest_stats(island)
    admin_power = display.admin_power(island, stats)
    recent = recent.order_by("-executed_turn", "-seq")[:20]
    labels = display.facility_labels(island)  # 施設への命令の文に種類と作る物を（W-262）
    return {
        "admin_power": admin_power,
        # 前もって並べておける命令の数（持ち主だけ。OV-30。行政力の決めた月数分、最低の件数あり）
        **({"max_queue": display.queue_limit(admin_power)} if mine else {}),
        "policy": (
            budget_guide.attach(display.policy_view(island), island)
            if mine
            else display.policy_view(island, mine=False)
        ),
        "power_good": get_game().config.get("power.good"),
        "orders": [
            {
                **({"id": o.id} if mine else {}),
                "kind": o.kind,
                "payload": display.order_payload(o.kind, o.payload, to_game=False),
                "cost": d.orders[o.kind]["admin_cost"] if o.kind in d.orders else 0,
                "text": display.describe_order(o.kind, o.payload, labels),
                **({"by_ai": o.by_ai} if mine else {}),  # AI 用の鍵で入れた命令の印
            }
            for o in pending
        ],
        # 列の版（持ち主だけ。丸ごとの置き換えと並べ替えで、古い列を元にしていないかを見る。UI-74）
        **({"version": queue_version(island)} if mine else {}),
        "recent": [
            {
                "turn": o.executed_turn,
                "status": o.status,
                "text": display.describe_order(o.kind, o.payload, labels, executed=True),
                "reason": display.message(o.reason, **(o.reason_args or {})) if o.reason else "",
            }
            for o in recent
        ],
    }


# --- 世界 -------------------------------------------------------------------


SYMBOLS = string.ascii_uppercase + string.ascii_lowercase + string.digits


@require_GET
def world_shapes(request):
    """世界マップに1マス1ピクセルで描く、島の形と町・施設の並び。

    島ごとに、マスごとの1文字の記号を y * size + x の順に並べた文字列を返す。記号の意味は codes
    （記号 → "terrain:地形"・"settlement:段階"・"facility:種類"・"capital"・"construction"）。
    """
    w = m.World.objects.order_by("id").first()
    if w is None:
        return _json({"codes": {}, "islands": []})
    d = get_game().defs
    housing = fac.housing_kind(get_game().config)
    codes: dict[str, str] = {}
    symbol: dict[str, str] = {}

    def code_of(key: str) -> str:
        if key not in symbol:
            symbol[key] = SYMBOLS[len(symbol)] if len(symbol) < len(SYMBOLS) else "?"
            codes[symbol[key]] = key
        return symbol[key]

    islands = {}
    for i in w.islands.order_by("id").values("id", "size", "capital_x", "capital_y"):
        islands[i["id"]] = {**i, "cells": ["?"] * (i["size"] * i["size"])}
    tiles = m.Tile.objects.filter(island__world=w).values_list("island_id", "x", "y", "terrain")
    for island_id, x, y, terrain in tiles.iterator(chunk_size=4000):
        island = islands[island_id]
        island["cells"][y * island["size"] + x] = code_of(f"terrain:{terrain}")
    facilities = m.Facility.objects.filter(island__world=w).values_list(
        "island_id", "x", "y", "kind", "built", "ext"
    )
    viewer = letter_services.own_island(request.user)
    for island_id, x, y, kind, built, ext in facilities.iterator(chunk_size=4000):
        island = islands[island_id]
        if x < 0 or y < 0:  # 運送業のようなマスを持たない施設
            continue
        # 隠した施設（MI-62）は、持ち主と見つけた国にだけ。ほかには元の地形のまま
        if (ext or {}).get("hidden") and not (
            viewer is not None and (viewer.id == island_id or viewer.id in ext.get("found", ()))
        ):
            continue
        if kind == housing:
            level = (ext or {}).get("level") or d.settlement_levels()[0]
            key = f"settlement:{level}"
        elif (x, y) == (island["capital_x"], island["capital_y"]):
            key = "capital"
        else:
            key = f"facility:{kind}" if built else "construction"
        island["cells"][y * island["size"] + x] = code_of(key)
    return _json(
        {
            "codes": codes,
            "islands": [
                {"id": i["id"], "size": i["size"], "cells": "".join(i["cells"])}
                for i in islands.values()
            ],
        }
    )


@require_GET
def world_trade(request):
    """世界マップの貿易（フェーズ3-1）: 貿易圏、島ごとの加盟と港、運ぶ途中の荷のある航路。

    航路は誰にでも見せ、荷の中身（財と量）は見ている人の島が積み出したか受け取る荷だけ返す。
    """
    w = m.World.objects.order_by("id").first()
    if w is None:
        return _json({"turn": 0, "blocs": [], "islands": [], "routes": []})
    own: set[int] = set()
    if request.user.is_authenticated:
        own = set(m.Island.objects.filter(owner=request.user).values_list("id", flat=True))
    return _json(trade_views.world_trade(w, own))


@require_GET
def world(request):
    w = m.World.objects.order_by("id").first()
    if w is None:
        return _json(
            {
                "grid": 0,
                "turn": 0,
                "islands": [],
                "recent": [],
                **_site_notes(),
                "unseen_updates": top_page.unseen_updates(request.user),
            }
        )
    islands = w.islands.select_related("owner").order_by("id")
    ai_owners = keys.ai_owner_ids(w.turn)
    return _json(
        {
            "grid": grid_size(w),
            "turn": w.turn,
            "islands": [
                {
                    "id": i.id,
                    "name": i.name,
                    "wx": i.wx,
                    "wy": i.wy,
                    "owner": i.owner.username if i.owner else "",
                    "mine": request.user.is_authenticated and i.owner_id == request.user.id,
                    "ai": i.owner_id is not None and i.owner_id in ai_owners,  # AI の国の印
                    "climate": (i.ext or {}).get("climate", ""),  # フェーズ3-2
                }
                for i in islands
            ],
            # トップの画面の「最近の出来事」と、管理人の書く欄（カウンタとキリ番は AI に要らない）
            "recent": top_page.recent_events(w),
            **_site_notes(),
            # 見ていない更新履歴（画面の「更新のお知らせ」の窓と同じ。ログインしていなければ null）
            "unseen_updates": top_page.unseen_updates(request.user),
        }
    )


@require_http_methods(["POST"])
def updates_seen(request):
    """更新のお知らせを見たことにする（{"last": 更新履歴の番号}。UI-96）。答えは今の印。"""
    if not request.user.is_authenticated:
        return _json({"error": gettext("ログインしてください")}, status=403)
    try:
        body = jsonbody.loads(request.body or b"{}")
        last = int(body.get("last", 0))
    except (ValueError, TypeError, AttributeError):
        return _json({"error": gettext("last は更新履歴の番号（整数）にしてください")}, status=400)
    return _json({"last": top_page.mark_updates_seen(request.user, last)})


def _site_notes() -> dict[str, Any]:
    """更新履歴（管理画面）・管理人より・リンク集（server/web/top.yaml）。"""
    notes = top_page.site_notes()
    return {"updates": notes["updates"], "message": notes["message"], "links": notes["links"]}
