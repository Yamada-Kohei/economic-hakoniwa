"""定義ファイルの種類ごとの決まり（スキーマ・内部の形への変換・ファイルをまたぐ確認）。

新しい種類の定義ファイルを足すときは、ここに KindSpec を1つ足し、schemas/ にスキーマを置きます。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from hakoniwa_core.defs.freeze import thaw
from hakoniwa_core.units import to_milli

# 確認の結果は (種類, 名前, たどる場所, 内容) で返す。行番号は読み込み側で探す。
Problem = tuple[str, str, tuple[str | int, ...], str]
Tables = Mapping[str, Mapping[str, Mapping[str, Any]]]
AUTOMATED = "automated"  # 施設の automation から作る、電子機器を使う作り方の名前
# 電子機器を使う作り方の、元の作り方の名前（automated と、アルミ版の自動化
# aluminium_automated。MI-70）。定義では、この項目だけを書いた作り方を、元の作り方と
# 施設の automation から読み込みで埋める
AUTOMATES = "automates"
ELECTRONICS = "electronics"
DIGITAL = "digital"  # 学校・大学の、教材に電子機器を足す作り方
# 電子機器がなければ基本の作り方に戻す作り方。名前で決まるのはこの 2 つで、定義で automates を
# 書いた作り方（アルミ版の自動化 aluminium_automated。MI-70）も戻り、戻り先は automates の作り方
# （modules/production の _fall_back）
OPTIONAL_RECIPES = (AUTOMATED, DIGITAL)
# 標準の計画が段階を上げるとき（facilities.yaml の grades の when。W-208）
WHEN_SCARCE = "scarce"  # 島の人手が足りないとき（機械化）
WHEN_HUNGRY = "hungry"  # 食料が足りず、新しい農場の平地もないとき（近代化）


@dataclass(frozen=True)
class KindSpec:
    name: str  # ファイル名（拡張子なし）と同じ
    schema: str  # schemas/ の中のファイル名
    normalize: Callable[[dict[str, Any]], dict[str, Any]] = lambda entry: entry
    check: Callable[[str, Mapping[str, Any], Tables], Iterator[Problem]] = (
        lambda _id, _entry, _tables: iter(())
    )
    needs_locale: bool = True  # 表示名（locale/<言語>/<種類>.yaml）が要るか


def _milli_map(amounts: Mapping[str, float]) -> dict[str, int]:
    return {good: to_milli(qty) for good, qty in amounts.items()}


def _normalize_facility(entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    # 労働者: workers は合計の人数にそろえ、種類ごとの人数を staff に残す（数だけなら一般）
    workers = entry["workers"]
    staff = dict(workers) if isinstance(workers, Mapping) else {"general": workers}
    entry["workers"] = sum(staff.values())
    entry["staff"] = staff
    construction = dict(entry["construction"])
    construction["materials"] = _milli_map(construction.get("materials", {}))
    entry["construction"] = construction
    if "crane" in entry:  # 港の荷役のクレーン（W-310）の資材もほかの工事と同じ単位に
        entry["crane"] = {**entry["crane"], "materials": _milli_map(entry["crane"]["materials"])}
    entry["recipes"] = {
        name: {
            **recipe,
            "inputs": _milli_map(recipe.get("inputs", {})),
            "optional_inputs": entry.get("optional_inputs", []),
            "outputs": _milli_map(recipe.get("outputs", {})),
            "factors": dict(recipe.get("factors", entry.get("factors", {}))),
            # 経験と集積（フェーズ3-3）で、作り方から施設の産業と分類を引けるようにする
            "industry": entry.get("industry"),
            "experience_share": entry.get("experience_share", 1),
            "category": entry.get("category"),
            "water": entry.get("water"),  # 川の水で出力が決まる施設の水の決まり（W-148）
        }
        for name, recipe in entry["recipes"].items()
    }
    if "charge" in entry:  # 原料に混ぜられる物（製鉄所の鉄くず。FM-88）の割合と量を 1000 分の 1 に
        charge = entry["charge"]
        entry["charge"] = {
            **charge,
            "share": to_milli(charge["share"]),
            "per": to_milli(charge["per"]),
        }
    entry = _normalize_grades(entry)
    automation = entry.get("automation")
    if automation:
        entry["recipes"] = _automate(entry["recipes"], automation)
    return entry


def _automate(recipes: dict[str, Any], automation: Mapping[str, Any]) -> dict[str, Any]:
    """電子機器を使う作り方（MI-43）: 元の作り方と同じ投入と産出に電子機器を足し、一般の労働者を
    automation の labor の割合にした作り方。automated（元は automation の from、書かなければ
    default）を足し、定義で automates（元の作り方の名前）だけを書いた作り方（アルミ版の自動化
    aluminium_automated。MI-70）も同じ電子機器と人手で埋める。元が自動化の作り方か、無い作り方の
    ときは埋めない（読み込みの確かめ _check_facility が知らせる）。"""

    def automated(source: str) -> dict[str, Any]:
        base = recipes[source]
        inputs = dict(base["inputs"])
        inputs[ELECTRONICS] = inputs.get(ELECTRONICS, 0) + to_milli(automation["electronics"])
        return {**base, "inputs": inputs, "labor": automation["labor"], AUTOMATES: source}

    out = dict(recipes)
    for name, recipe in recipes.items():
        source = recipe.get(AUTOMATES)
        if source is None or source not in recipes or AUTOMATES in recipes[source]:
            continue
        gate = {k: recipe[k] for k in ("requires_setting",) if k in recipe}
        out[name] = {**automated(source), **gate}
    out[AUTOMATED] = automated(automation.get("from", "default"))
    return out


def _normalize_grades(entry: dict[str, Any]) -> dict[str, Any]:
    """農場の段階（W-190。FM-50）: 手作業の作り方の上に、段階ごとの作り方 <元の作り方>_<段階の名前>
    を足す。段階 n の作り方は、段階 n-1 の作り方（requires_input があれば、その財を使うものだけ）を
    元に、働き手の割合・産出の倍率・足す投入を変える。作り方には grade（段階の番号）と base（元の
    手作業の作り方の名前。段階の作り方は、機械が傷んだ分の畑をこの作り方で動かす）を持たせる。"""
    grades = entry.get("grades")
    if not grades:
        return entry
    recipes = {
        name: {**recipe, "grade": 0, "base": name} for name, recipe in entry["recipes"].items()
    }
    lower = dict(recipes)
    steps = []
    for number, grade in enumerate(grades, 1):
        need = grade.get("requires_input")
        made: dict[str, dict[str, Any]] = {}
        for _, source in sorted(lower.items()):
            if need is not None and need not in source["inputs"]:
                continue
            inputs = {
                good: round(qty * grade.get("scale_inputs", {}).get(good, 1))
                for good, qty in source["inputs"].items()
            }
            for good, qty in grade.get("inputs", {}).items():
                inputs[good] = inputs.get(good, 0) + to_milli(qty)
            outputs = {
                good: round(qty * grade["output"]) for good, qty in source["outputs"].items()
            }
            made[f"{source['base']}_{grade['name']}"] = {
                **source,
                "inputs": inputs,
                "outputs": outputs,
                "labor": grade["labor"],
                "grade": number,
            }
        recipes.update(made)
        lower = made
        steps.append(
            {
                "name": grade["name"],
                "grade": number,
                "turns": grade["construction"]["turns"],
                "materials": _milli_map(grade["construction"]["materials"]),
                "machines": bool(grade.get("machines")),
                # 標準の計画が上げるとき（W-208）: 人手が足りない（scarce）か、食料が
                # 足りない（hungry）
                "when": grade.get("when", WHEN_SCARCE if number == 1 else WHEN_HUNGRY),
            }
        )
    return {**entry, "recipes": recipes, "grade_steps": steps}


def is_variant(name: str, recipe: Mapping[str, Any]) -> bool:
    """自動化（アルミ版の自動化も。MI-70）や農場の段階、操業の見直しに使う追加の作り方か。
    初めの値段・参入と参入価格・標準の計画の建設候補は基本の作り方から選ぶ。"""
    return (
        name == AUTOMATED
        or AUTOMATES in recipe
        or recipe.get("grade", 0) > 0
        or bool(recipe.get("operating_variant"))
    )


def is_recycled(recipe: Mapping[str, Any]) -> bool:
    """回収した物（鉄くず・銅くず）で作る作り方か（FM-88。電炉と銅の精錬所の作り方 scrap）。
    初めの値段と公定価格の原価、標準の計画の建設候補には入れない（値段は鉱石から作る作り方で決め、
    回収業者の作れる量は島の都市鉱山で決まるので）。民営の参入と見直し、作り方の変更の命令では選べる。"""
    return bool(recipe.get("recycled"))


def _normalize_settlement(entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    entry["materials"] = _milli_map(entry.get("materials", {}))
    return entry


def _normalize_infrastructure(entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    entry["materials"] = _milli_map(entry.get("materials", {}))
    if "fallback" in entry:
        entry["fallback"] = _milli_map(entry["fallback"])
    return entry


def _normalize_army(entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    entry["equipment"] = _milli_map(entry.get("equipment", {}))
    return entry


def _normalize_start(entry: dict[str, Any]) -> dict[str, Any]:
    entry = dict(entry)
    entry["warehouse"] = _milli_map(entry.get("warehouse", {}))
    return entry


def _goods(
    kind: str, eid: str, path: tuple[str | int, ...], goods: Any, tables: Tables
) -> Iterator[Problem]:
    for good in goods:
        if good not in tables["goods"]:
            yield (kind, eid, (*path, good), f"財 {good} は定義されていません")


def _check_facility(fid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    yield from _goods(
        "facilities", fid, ("optional_inputs",), entry.get("optional_inputs", ()), tables
    )
    for kind in entry["staff"]:
        if kind not in tables["workers"]:
            message = f"労働者の種類 {kind} は定義されていません"
            yield ("facilities", fid, ("workers", kind), message)
    for i, terrain in enumerate(entry["terrain"]):
        if terrain not in tables["terrain"]:
            yield ("facilities", fid, ("terrain", i), f"地形 {terrain} は定義されていません")
    materials = entry["construction"].get("materials", {})
    yield from _goods("facilities", fid, ("construction", "materials"), materials, tables)
    crane = entry.get("crane", {}).get("materials", {})
    yield from _goods("facilities", fid, ("crane", "materials"), crane, tables)
    if "charge" in entry:
        charge = entry["charge"]
        yield from _goods("facilities", fid, ("charge", "good"), (charge["good"],), tables)
        yield from _goods("facilities", fid, ("charge", "replaces"), charge["replaces"], tables)
    for rname, recipe in entry["recipes"].items():
        for side in ("inputs", "outputs"):
            yield from _goods("facilities", fid, ("recipes", rname, side), recipe[side], tables)
        resource = recipe.get("requires_resource")
        if resource is not None and not tables["goods"].get(resource, {}).get("mining"):
            path = ("recipes", rname, "requires_resource")
            message = f"{resource} は鉱業資源（mining: true の財）ではありません"
            yield ("facilities", fid, path, message)
        # automated は automation から作るので確かめない。automation の無い施設に書いた
        # automated は、ほかの作り方と同じく確かめる（読み込みで埋まらないまま残るため）
        if rname != AUTOMATED or "automation" not in entry:
            yield from _check_automates(fid, entry, rname, recipe)
    yield from _check_facility_zone(fid, entry)


def _check_automates(
    fid: str, entry: Mapping[str, Any], rname: str, recipe: Mapping[str, Any]
) -> Iterator[Problem]:
    """定義で automates を書いた作り方（アルミ版の自動化。MI-70）の元の作り方を確かめる。"""
    source = recipe.get(AUTOMATES)
    if source is None:
        return
    recipes = entry["recipes"]
    if (
        "automation" not in entry
        or entry.get("grades")
        or source not in recipes
        or AUTOMATES in recipes[source]
    ):
        message = (
            f"automates（{source}）は、automation があり段階（grades）のない施設の、"
            "同じ施設の自動化でない作り方だけを指せます"
        )
        yield ("facilities", fid, ("recipes", rname, AUTOMATES), message)


def _check_settlement(sid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    yield from _goods("settlements", sid, ("materials",), entry.get("materials", {}), tables)


def _check_infrastructure(iid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    for key in ("materials", "fallback"):
        yield from _goods("infrastructure", iid, (key,), entry.get(key, {}), tables)
    if "path" in entry and entry["role"] != "transport":
        yield ("infrastructure", iid, ("path",), "path は role: transport のときだけ書けます")
    if "grid" in entry and entry["role"] != "power":
        yield ("infrastructure", iid, ("grid",), "grid は role: power のときだけ書けます")


def _check_order(oid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    try:
        Draft202012Validator.check_schema(thaw(entry["payload"]))
    except SchemaError as e:
        yield ("orders", oid, ("payload",), f"payload のスキーマが正しくありません: {e.message}")
        return
    secret = entry.get("secret", True)
    if secret is True or secret == "always":
        return
    # 中身で伏せる命令: 項目は payload にあり、値はその項目の形に合う
    properties = entry["payload"].get("properties", {})
    for key, value in secret.items():
        if key not in properties:
            yield ("orders", oid, ("secret", key), f"payload に {key} がありません")
        elif not Draft202012Validator(thaw(properties[key])).is_valid(thaw(value)):
            yield ("orders", oid, ("secret", key), f"{value!r} は {key} の値になりません")


def _check_facility_zone(fid: str, entry: Mapping[str, Any]) -> Iterator[Problem]:
    # 町の中に置く店（site: town。回7）は、町のマスを決めて建てられる
    town = entry.get("site") == "town"
    if entry.get("tileless") and entry.get("buildable") is not False and not town:
        yield (
            "facilities",
            fid,
            ("tileless",),
            "マスを持たない施設は buildable: false にしてください",
        )


def _check_regime(rid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    for i, fid in enumerate(entry.get("state_owned", ())):
        if fid not in tables["facilities"]:
            yield ("regimes", rid, ("state_owned", i), f"施設 {fid} は定義されていません")
    start = entry.get("start")
    if start is not None and start not in tables["start_island"]:
        yield ("regimes", rid, ("start",), f"start_island.yaml に {start} がありません")


def _check_start(sid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    facilities = tables["facilities"]
    capital = entry["capital"]
    if capital["facility"] not in facilities:
        yield ("start_island", sid, ("capital", "facility"), "施設が定義されていません")
    level = capital.get("town_level")
    if level is not None and level not in tables["settlements"]:
        yield ("start_island", sid, ("capital", "town_level"), f"段階 {level} がありません")
    for i, item in enumerate(entry["facilities"]):
        kind = item["kind"]
        if kind not in facilities:
            yield ("start_island", sid, ("facilities", i), f"施設 {kind} は定義されていません")
            continue
        recipe = item.get("recipe")
        if recipe is not None and recipe not in facilities[kind]["recipes"]:
            yield ("start_island", sid, ("facilities", i), f"{kind} に作り方 {recipe} はありません")
        resource = item.get("if_resource")
        if resource is not None and not tables["goods"].get(resource, {}).get("mining"):
            yield ("start_island", sid, ("facilities", i), f"{resource} は鉱業資源ではありません")
        for zone in item.get("if_climate", ()):
            if zone not in tables["climate"]:
                yield ("start_island", sid, ("facilities", i), f"気候帯 {zone} はありません")
    yield from _goods("start_island", sid, ("warehouse",), entry.get("warehouse", {}), tables)


def _check_naming(nid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    for fid in entry.get("industries", {}):
        if fid not in tables["facilities"]:
            yield ("naming", nid, ("industries", fid), f"施設 {fid} は定義されていません")
    keys = {r["axis"] for r in tables["regimes"].values()} | {"owner", "category"}
    for i, pattern in enumerate(entry["patterns"]):
        for key in pattern.get("when", {}):
            if key not in keys:
                path = ("patterns", i, "when", key)
                message = f"条件 {key} は使えません（使えるもの: {sorted(keys)}）"
                yield ("naming", nid, path, message)


def _check_army(uid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    yield from _goods("army", uid, ("equipment",), entry.get("equipment", {}), tables)


def _check_climate(cid: str, entry: Mapping[str, Any], tables: Tables) -> Iterator[Problem]:
    yield from _goods("climate", cid, ("outputs",), entry.get("outputs", {}), tables)


KINDS: dict[str, KindSpec] = {
    spec.name: spec
    for spec in [
        KindSpec("goods", "goods.schema.json"),
        KindSpec("terrain", "terrain.schema.json"),
        KindSpec(
            "facilities",
            "facilities.schema.json",
            normalize=_normalize_facility,
            check=_check_facility,
        ),
        KindSpec("orders", "orders.schema.json", check=_check_order),
        KindSpec(
            "settlements",
            "settlements.schema.json",
            normalize=_normalize_settlement,
            check=_check_settlement,
        ),
        KindSpec("workers", "workers.schema.json"),
        KindSpec(
            "infrastructure",
            "infrastructure.schema.json",
            normalize=_normalize_infrastructure,
            check=_check_infrastructure,
        ),
        KindSpec("regimes", "regimes.schema.json", check=_check_regime),
        KindSpec(
            "start_island",
            "start_island.schema.json",
            normalize=_normalize_start,
            check=_check_start,
        ),
        KindSpec("naming", "naming.schema.json", check=_check_naming, needs_locale=False),
        KindSpec("finance", "finance.schema.json"),
        KindSpec("climate", "climate.schema.json", check=_check_climate),
        KindSpec("army", "army.schema.json", normalize=_normalize_army, check=_check_army),
    ]
}

# 表示名のファイルで使える種類。messages はターンログなどの文面、recipes は作り方の表示名、
# units は量の単位（goods.yaml の unit）の表示名、industries は産業の分類（facilities.yaml の
# industry）、place_styles は地名の様式（naming.yaml の places。日本語は label に書く）。
LOCALE_KINDS = (*KINDS, "messages", "recipes", "units", "industries", "place_styles")
