"""沖の商船（案6）と母港の艦隊（W-100）の、地図の API が渡す材料。

sea_traffic: この島を出入りする航海中の荷の重さを船の数に直して切り上げた数。
harbor_fleets: 母港に繋留中の艦隊で、持ち主には艦種と隻数、ほかの国には見えている
艦種だけ、ログインしていない人には何も出さない。
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from server.game import get_game
from server.world.models import Island

pytestmark = pytest.mark.django_db


def _map(client, island: Island) -> dict:
    return client.get(reverse("api_island_map", args=[island.id])).json()


def test_sea_traffic_counts_ships_for_cargo_to_and_from_the_island(client, world):
    island, other = Island.objects.order_by("id")[:2]
    _map(client, island)  # 先に 1 回読んで、世界の倍率込みの設定を読み込ませる
    capacity = get_game().config.get("trade.ship_capacity")
    shipments = [
        {"id": 1, "from": island.id, "to": other.id, "load": capacity * 1500},
        {"id": 2, "from": other.id, "to": island.id, "load": capacity * 700},
        {"id": 3, "from": other.id, "to": other.id, "load": capacity * 9000},  # よその荷
    ]
    world.ext = {**(world.ext or {}), "trade": {"shipments": shipments}}
    world.save(update_fields=["ext"])
    assert _map(client, island)["sea_traffic"] == 3  # 2.2 隻分 → 3 隻


def test_sea_traffic_is_zero_without_cargo(client, world):
    island = Island.objects.order_by("id").first()
    assert _map(client, island)["sea_traffic"] == 0


def _docked_unit(island: Island, **over) -> dict:
    unit = {
        "id": 1,
        "owner": island.id,
        "kind": "frigate",
        "arm": "sea",
        "ships": 3,
        "x": island.wx,
        "y": island.wy,
        "soldiers": 0,
        "equipment": {},
        "status": "ready",
        "order": None,
        "cargo": [],
    }
    unit.update(over)
    return unit


def _own_island(client, world) -> Island:
    user = User.objects.create_user("owner", password="<redacted>")
    client.force_login(user)
    island = Island.objects.order_by("id").first()
    island.owner = user
    island.save(update_fields=["owner"])
    return island


def test_harbor_fleets_for_owner_only_when_docked(client, world):
    island = _own_island(client, world)
    world.ext = {
        "military": {
            "units": [
                _docked_unit(island),
                _docked_unit(island, id=2, kind="corvette", x=island.wx + 1),  # 航海中
            ]
        }
    }
    world.save(update_fields=["ext"])
    data = _map(client, island)
    assert data["harbor_fleets"] == [{"army": "frigate", "ships": 3, "mine": True}]


def test_harbor_fleets_hidden_from_anonymous_and_strangers(client, world):
    island = _own_island(client, world)
    world.ext = {"military": {"units": [_docked_unit(island)]}}
    world.save(update_fields=["ext"])

    client.logout()
    assert _map(client, island)["harbor_fleets"] == []

    other = User.objects.create_user("other", password="<redacted>")
    client.force_login(other)
    # 見える範囲の記録がなければ、ほかの国には艦種も出ない
    assert _map(client, island)["harbor_fleets"] == []
