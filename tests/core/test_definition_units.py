"""定義データの量の単位と桁の見張り（2026-11-30。本人「不具合を作り込まないように」）。

自動車の荷の重さが 25 倍（#25/123）、港のクレーンの資材が 1000 分の 1（#31/21）と、単位と桁の
ずれが続いた。定義に書いた量が読み込みで 1000 分の 1 単位に直っているか（直し忘れ）と、工事の資材と
工期が現実の目安の桁に収まっているか（桁の書き間違い）を見る。量の重さは見せるトンで数える
（見せる量 × freight_weight。重さを決めていない財は 1 トンと数える）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.defs import load_defs
from hakoniwa_core.units import to_milli

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "packs" / "base" / "data"
# 試験は国の大きさの倍 1（tests/conftest.py）。切り替えで定義から外れる作り方・財・施設・段階
# （requires_setting）も見るので、製油所の化学品寄りの作り方とその自動化（MI-71）と、鉄くずと
# 都市鉱山（FM-88）と、造船所と部品工場のアルミ版の自動化（MI-70）と、牧場・漁港・林業場の段階
# （W-208）と、サービス事業所（PS-01）と、病院（PO-76）を入れた定義を読む
_CONFIG = load_config(default_config_path())
_CONFIG.raw["firms"]["refinery_cracking"] = True
_CONFIG.raw["recycling"]["enabled"] = True
_CONFIG.raw["automation"]["aluminium_versions"] = True
_CONFIG.raw["automation"]["petrochemical_version"] = True
_CONFIG.raw["firms"]["ranch_fishery_lumber_grades"] = True
_CONFIG.raw["producer_services"]["enabled"] = True
_CONFIG.raw["population"]["health"]["enabled"] = True
DEFS = load_defs(_CONFIG)
# 遊ぶ世界の国の大きさの倍（施設の資材とインフラの資材はこの倍で大きくなる。hakoniwa_core/scale.py）
PEOPLE = yaml.safe_load((ROOT / "game.yaml").read_text(encoding="utf-8"))["scale"]["people"]


def raw(name: str) -> dict:
    return yaml.safe_load((DATA / f"{name}.yaml").read_text(encoding="utf-8")) or {}


def milli(amounts: dict) -> dict:
    return {good: to_milli(qty) for good, qty in (amounts or {}).items()}


def shown_tons(amounts: dict) -> float:
    """遊ぶ世界（国の大きさの倍）での見せるトン。"""
    total = 0.0
    for good, qty in amounts.items():
        weight = DEFS.goods.get(good, {}).get("freight_weight") or 1
        total += qty / 1000 * DEFS.display_scale(good) * weight
    return total * PEOPLE


FACILITIES = raw("facilities")


@pytest.mark.parametrize("fid", sorted(FACILITIES))
def test_facility_amounts_are_converted_when_loaded(fid):
    """書いた量（台・トン）が読み込みで 1000 分の 1 単位に直っている（直し忘れは 1000 倍）。"""
    spec, loaded = FACILITIES[fid], DEFS.facilities[fid]
    construction = spec.get("construction", {})
    assert loaded["construction"].get("materials", {}) == milli(construction.get("materials"))
    if "crane" in spec:
        assert loaded["crane"]["materials"] == milli(spec["crane"]["materials"])
    for name, recipe in spec.get("recipes", {}).items():
        # automates だけを書いた作り方（アルミ版の自動化。MI-70）は、元の作り方の量に施設の
        # automation の電子機器を足した量になる
        source = spec["recipes"][recipe["automates"]] if "automates" in recipe else recipe
        inputs = milli(source.get("inputs"))
        if "automates" in recipe:
            extra = to_milli(spec["automation"]["electronics"])
            inputs["electronics"] = inputs.get("electronics", 0) + extra
        assert loaded["recipes"][name]["inputs"] == inputs, name
        assert loaded["recipes"][name]["outputs"] == milli(source.get("outputs")), name
    for step, grade in zip(loaded.get("grade_steps", []), spec.get("grades", []), strict=True):
        assert step["materials"] == milli(grade["construction"]["materials"])


def works():
    """工事ごとの (名前, 資材, 工期)。"""
    for fid, f in sorted(DEFS.facilities.items()):
        yield f"facility:{fid}", f["construction"].get("materials", {}), f["construction"]["turns"]
        if "crane" in f:
            yield f"crane:{fid}", f["crane"]["materials"], f["crane"]["turns"]
        for step in f.get("grade_steps", []):
            yield f"grade:{fid}:{step['name']}", step["materials"], step["turns"]


# 施設でなく土地を作る工事の目安（工期のターン数の幅, 資材の見せるトンの幅）。浅瀬の埋め立て
# （IN-45、W-293）は、工期が香港の新空港の島ほど（3 年）、資材（護岸の建材と浚渫の燃料と機械）が
# 遊ぶ世界で数百万トン（1 マスを陸にする）
LAND_WORKS = {"facility:reclamation_site": ((24, 60), (100_000, 20_000_000))}


@pytest.mark.parametrize(("name", "materials", "turns"), list(works()))
def test_works_are_on_a_real_scale(name, materials, turns):
    """施設の工事の資材は数百〜数万トン（商店 250 トン〜原子力 7 万トン）、工期は 1〜2 年。土地を
    作る工事は LAND_WORKS の幅（桁の書き間違いを見るのは同じ）。"""
    (fewest, most), (lightest, heaviest) = LAND_WORKS.get(name, ((1, 24), (100, 200_000)))
    assert fewest <= turns <= most, name
    if materials:
        assert lightest <= shown_tons(materials) <= heaviest, (name, shown_tons(materials))


def test_land_works_are_listed_by_their_real_names():
    """土地を作る工事の目安は、今ある工事の名前にだけ置く（名前が変わったら目安が効かなくなる）。"""
    names = {name for name, _, _ in works()}
    assert set(LAND_WORKS) <= names


@pytest.mark.parametrize("iid", sorted(DEFS.infrastructure))
def test_infrastructure_materials_are_on_a_real_scale(iid):
    """インフラ 1 マスの資材は数百〜数万トン（送電線 600 トン、道路 1,500 トン）。"""
    spec = DEFS.infrastructure[iid]
    assert spec.get("materials", {}) == milli(raw("infrastructure")[iid].get("materials"))
    if spec.get("materials"):
        assert 100 <= shown_tons(spec["materials"]) <= 100_000, iid


def test_crane_grows_with_the_country_like_the_port():
    """クレーンの資材と人手も、港の工事と同じく国の大きさの倍で大きくなる（倍 1 の定義のまま）。"""
    from hakoniwa_core import scale

    tables = {
        "facilities": {
            "port": {
                "workers": 1,
                "construction": {"materials": {"steel": 10}},
                "crane": {"labor": 300, "materials": {"steel": 8}},
            }
        }
    }
    scale.apply_defs(tables, 20)
    port = tables["facilities"]["port"]
    assert port["crane"]["materials"] == {"steel": 160} and port["crane"]["labor"] == 6000


def test_food_processing_does_not_create_nutrition():
    """食べ物を作る作り方は、栄養の量を増やさない（加工で人前は増えない。W-291: 穀物 12 → 食品 10 で
    25% 増えていた）。入れる食べ物の栄養の合計 ≥ 出す食べ物の栄養の合計。"""
    goods = raw("goods")

    def nutrition(amounts: dict) -> float:
        return sum(
            qty * (goods.get(g) or {}).get("food", {}).get("nutrition", 0)
            for g, qty in amounts.items()
        )

    checked = 0
    for name, entry in raw("facilities").items():
        if entry.get("category") != "industry":
            continue  # 牧場は草で育てるので穀物より肉の栄養が多くてよい。見るのは加工の工場だけ
        for rname, recipe in (entry.get("recipes") or {}).items():
            out = nutrition(recipe.get("outputs") or {})
            if not out:
                continue
            inp = nutrition(recipe.get("inputs") or {})
            if not inp:
                continue  # 畑・漁場など、食べ物を入れずに作る物は見ない
            checked += 1
            assert out <= inp + 1e-9, f"{name}.{rname}: 栄養が {inp} → {out} に増える"
    assert checked >= 2  # 食品工場の穀物と魚の作り方
