"""複数パターンの絵の番号（地図の API の facilities[].look。docs/map-art.md「複数パターン」）。

12-04 本人「複数パターン作る場合、建設時にパターンが決まる。（あとから勝手に変わったりしない。）」
番号は島の番号と施設の番号から決まり、規模・作り方・状態が変わっても同じであること。
"""

from __future__ import annotations

import pytest
from django.urls import reverse

from server.web.api import facility_look
from server.world.models import Island

pytestmark = pytest.mark.django_db


def _looks(client, island: Island) -> dict[int, int]:
    data = client.get(reverse("api_island_map", args=[island.id])).json()
    return {f["number"]: f["look"] for f in data["facilities"]}


def test_look_is_fixed_while_the_facility_changes(client, world):
    island = Island.objects.order_by("id").first()
    before = _looks(client, island)
    assert before, "島に施設がありません"
    assert all(isinstance(v, int) and v >= 0 for v in before.values())
    # 規模・状態・稼働率が変わっても番号は変わらない
    for f in island.facilities.filter(x__gte=0):
        f.ext = {**(f.ext or {}), "size": 7}
        f.status = "no_workers"
        f.operating_rate = 0
        f.save(update_fields=["ext", "status", "operating_rate"])
    assert _looks(client, island) == before


def test_look_differs_between_facilities_and_islands():
    looks = {facility_look(i, n) for i in (1, 2, 3) for n in range(1, 41)}
    # 120 件がほとんど別の番号になる（同じ番号ばかりならパターンが偏る）
    assert len(looks) > 110
    # 3 パターンに分けたとき、どのパターンも出る
    assert {facility_look(1, n) % 3 for n in range(1, 31)} == {0, 1, 2}


def test_look_is_stable_across_calls_and_honours_a_stored_value():
    assert facility_look(5, 12) == facility_look(5, 12)
    assert facility_look(5, 12, {"look": 4}) == 4
    assert facility_look(5, 12, {"look": "x"}) == facility_look(5, 12)
