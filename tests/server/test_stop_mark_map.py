"""地図の API の止まった印（facilities[].stopped と stop。理由の表 hakoniwa_core/stops.py。W-34）。

12-05 本人「停止時に建物に上書きされる赤い点。これをもっといい形にしたい」: 地図は止まった理由の組
（電力・原料・人手・お金など）ごとの印を描く。組はサーバーが決め、地図は名前で絵を選ぶだけ。
"""

from __future__ import annotations

import pytest
from django.urls import reverse

from hakoniwa_core import stops
from server.world.models import Island

pytestmark = pytest.mark.django_db


def _marks(client, island: Island) -> dict[int, tuple[bool, str]]:
    data = client.get(reverse("api_island_map", args=[island.id])).json()
    return {f["number"]: (f["stopped"], f["stop"]) for f in data["facilities"]}


def test_map_sends_the_stop_group(client, world):
    island = Island.objects.order_by("id").first()
    rows = list(island.facilities.filter(x__gte=0, built=True).order_by("number")[:3])
    assert len(rows) == 3, "島に建った施設が足りません"
    cases = ((stops.POWER, 0), (stops.WORKERS, 0), (stops.WORKERS, 400))
    for row, (status, rate) in zip(rows, cases, strict=True):
        row.status = status
        row.operating_rate = rate
        row.save(update_fields=["status", "operating_rate"])
    marks = _marks(client, island)
    assert marks[rows[0].number] == (True, stops.G_POWER)
    assert marks[rows[1].number] == (True, stops.G_WORKERS)
    assert marks[rows[2].number] == (False, "")
