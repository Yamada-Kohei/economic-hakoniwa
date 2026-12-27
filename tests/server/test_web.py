from __future__ import annotations

import pytest
from django.contrib.auth.models import User

from server.turns.models import Backup
from server.turns.services import run_turn
from server.web import display
from server.world import admin as world_admin
from server.world.models import Island, World
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def test_top_lists_islands(client, world):
    res = client.get("/")
    assert res.status_code == 200
    assert "サンプル島1" in res.content.decode()


def test_island_page_and_map_api(client, world):
    island = Island.objects.first()
    page = client.get(f"/islands/{island.id}/")
    assert page.status_code == 200
    # 建設の欄が、この島で使えない施設や生産方式を見分けるのに使う
    resources = ",".join(island.resources)
    assert f'data-resources="{resources}"' in page.content.decode()
    assert "data-producible=" in page.content.decode() and "wood" in page.content.decode()
    data = client.get(f"/api/islands/{island.id}/map").json()
    assert data["size"] == island.size
    assert len(data["terrain"]) == island.size**2
    assert set(data["terrain"]) <= {"sea", "shallows", "plain", "forest", "mountain"}


def test_scrap_does_not_hide_the_need_to_import(world):
    """くずから作る鋼鉄と銅は「島で作れる物」に数えない（集まるくずの分しか作れない）。鉱石のない島の
    建設の欄には「原料は輸入が必要」と出し、回収業者の集めるくずは輸入が必要と出さない（FM-88）。"""
    made = set(display.producible(["coal"], None))
    assert {"iron_scrap", "copper_scrap"} <= made and not {"steel", "copper"} & made
    assert "steel" in display.producible(["coal", "iron_ore"], None)


def test_map_api_capital_buildings(client, world):
    """地図は首都の建物（体制で決まる議事堂・王宮など）を軸の順に返し、首都の絵をそれで選ぶ。
    政治の仕組みを変えて建て替えている間は、前の体制の建物のまま（フェーズ3-4）。"""
    island = Island.objects.first()
    island.regime = {**island.regime, "politics": "democracy", "head_of_state": "monarchy"}
    island.save()
    data = client.get(f"/api/islands/{island.id}/map").json()
    assert data["capital_buildings"] == ["parliament", "palace"]
    island.regime = {**island.regime, "politics": "totalitarian"}
    island.ext = {
        **island.ext,
        "politics": {**island.ext.get("politics", {}), "building": "parliament"},
    }
    island.save()
    data = client.get(f"/api/islands/{island.id}/map").json()
    assert data["capital_buildings"] == ["parliament", "palace"]
    island.ext["politics"].pop("building")
    island.save()
    data = client.get(f"/api/islands/{island.id}/map").json()
    assert data["capital_buildings"] == ["party_headquarters", "palace"]


def test_map_api_farm_grade(client, world):
    """地図は農場の段階（FM-50）・作り方・規模を返し、段階ごとの絵（facility/farm@g1 など）を
    それで選ぶ。
    段階 0（手作業）と段階のない施設は grade が空。"""
    island = Island.objects.first()
    farm = island.facilities.filter(kind="farm").first()
    data = client.get(f"/api/islands/{island.id}/map").json()
    row = next(f for f in data["facilities"] if f["number"] == farm.number)
    assert row["grade"] is None and row["recipe"] == "default"
    # 作物（作り方）も返し、綿の畑・嗜好品の畑の絵（facility/farm+cotton@g2 など）を選ぶ
    farm.ext = {**(farm.ext or {}), "grade": 2}
    farm.recipe = "cotton_fertilized_modern"
    farm.save()
    data = client.get(f"/api/islands/{island.id}/map").json()
    row = next(f for f in data["facilities"] if f["number"] == farm.number)
    assert row["grade"] == 2 and row["recipe"] == "cotton_fertilized_modern"
    # 建て増しの規模（FM-47）も返し、規模の段の絵（facility/steel_mill@s3 など）を選ぶ。
    # 建て増していなければ 1
    assert row["size"] == 1
    farm.ext = {**farm.ext, "size": 6}
    farm.save()
    data = client.get(f"/api/islands/{island.id}/map").json()
    assert next(f for f in data["facilities"] if f["number"] == farm.number)["size"] == 6


def test_tile_api(client, world):
    island = Island.objects.first()
    data = client.get(f"/api/islands/{island.id}/tiles/0,0").json()
    assert {k: data[k] for k in ("x", "y", "terrain", "terrain_name", "population")} == {
        "x": 0,
        "y": 0,
        "terrain": "sea",
        "terrain_name": "海",
        "population": 0,
    }
    assert data["place"] and "facility" not in data
    cx, cy = island.capital_x, island.capital_y
    capital = client.get(f"/api/islands/{island.id}/tiles/{cx},{cy}").json()
    assert capital["capital"] and capital["facility"]["owner"] in ("state", "private")
    assert capital["capital_buildings"]
    assert client.get(f"/api/islands/{island.id}/tiles/99,-1").status_code == 404


def test_tile_api_construction_progress(client, world):
    """工事の進みは、工事全体のうち進んだ割合で返す（工期6ターンの5ターン分なら 5/6）。"""
    island = Island.objects.first()
    tile = island.tiles.filter(terrain="plain", population=0).exclude(
        x=island.capital_x, y=island.capital_y
    )[0]
    island.facilities.filter(x=tile.x, y=tile.y).delete()
    number = max(island.facilities.values_list("number", flat=True), default=0) + 1
    island.facilities.create(
        number=number, kind="steel_mill", x=tile.x, y=tile.y, built=False, progress=5000
    )
    data = client.get(f"/api/islands/{island.id}/tiles/{tile.x},{tile.y}").json()
    assert data["facility"]["turns"] == 6
    assert data["facility"]["progress"] == pytest.approx(5 / 6)


def test_tile_api_facility_books(client, world):
    """施設のマスには、直近のターンの収支と損益の合計を出す（決算の前はない。持ち主だけ）。"""
    island = _own_island(client)
    farm = island.facilities.filter(kind="farm", built=True).first()
    url = f"/api/islands/{island.id}/tiles/{farm.x},{farm.y}"
    assert client.get(url).json()["facility"]["books"] is None
    run_turn(force=True)
    books = client.get(url).json()["facility"]["books"]
    assert books["turn"] == 1 and books["turns"] == 1
    labels = [r["label"] for r in books["rows"]]
    assert "損益" in labels
    assert books["profit_total"]
    assert books["budget"] is False
    # 売上の無い国の施設（役所など）は赤字に見せず、かかった費用（国の予算でまかなう）を正の数で
    budget = []
    for f in island.facilities.filter(built=True, x__isnull=False):
        res = client.get(f"/api/islands/{island.id}/tiles/{f.x},{f.y}")
        b = (res.json().get("facility") or {}).get("books") if res.status_code == 200 else None
        if b and b["budget"]:
            budget.append((f.kind, b))
    assert budget, "売上の無い国の施設が見つからない"
    for kind, b in budget:
        labels = [r["label"] for r in b["rows"]]
        assert "損益" not in labels and "かかった費用（国の予算でまかなう）" in labels, kind
        assert not b["profit_total"].startswith(("−", "-")), (kind, b["profit_total"])


def test_defs_api(client, db):
    data = client.get("/api/defs").json()
    assert data["terrain"]["mountain"] == {"name": "山", "height": 1, "land": True}
    assert data["facilities"]["farm"]["buildable"] is True
    assert data["founding"]["land_terrains"] == ["plain", "mountain", "forest"]
    assert data["theme"]["tile_width"] == 64


def test_signup_and_login(client, db):
    res = client.post(
        "/accounts/signup/",
        {"username": "taro", "password1": "a-long-pass-123", "password2": "a-long-pass-123"},
    )
    assert res.status_code == 302
    assert User.objects.filter(username="taro").exists()


def test_admin_creates_island_with_tiles(admin_client, world):
    res = admin_client.post("/admin/world/island/add/", {"name": "管理島", "owner": ""})
    assert res.status_code == 302, res.content.decode()[:2000]
    island = Island.objects.get(name="管理島")
    assert island.tiles.count() == island.size**2
    assert island.tiles.exclude(terrain__in=["sea", "shallows"]).count() >= 120


def _advance_turns(admin_client, world):
    return admin_client.post(
        "/admin/world/world/",
        {"action": "advance_turns", "_selected_action": [world.pk]},
        follow=True,
    )


def test_admin_advances_ten_turns(admin_client, world):
    page = admin_client.get("/admin/world/world/").content.decode()
    assert "今すぐ10ターン進める（テスト用）" in page
    # 世界をまとめて消す操作は、ターンを進める操作と並べない（押し間違えると世界ごと消える）
    assert 'value="delete_selected"' not in page
    res = _advance_turns(admin_client, world)
    assert res.status_code == 200
    assert World.objects.get().turn == 10
    assert Backup.objects.count() == 10  # ターンごとに巻き戻せる
    assert "10 ターン進めました（ターン 10、" in res.content.decode()


def test_admin_ten_turns_stops_at_failed_turn(admin_client, world, monkeypatch):
    real = world_admin.run_turn
    calls = []

    def fails_on_fourth(**kwargs):
        calls.append(1)
        if len(calls) == 4:
            raise RuntimeError("壊れた")
        return real(**kwargs)

    monkeypatch.setattr(world_admin, "run_turn", fails_on_fourth)
    res = _advance_turns(admin_client, world)
    assert World.objects.get().turn == 3
    assert "3 ターン進めたところで止まりました（ターン 3）: 壊れた" in res.content.decode()
