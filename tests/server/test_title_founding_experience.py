"""称号と世界の順位は建国の後に積んだ経験で比べる（FM-81。公開世界の掲示板 t/25 #135）: 前からの島へ
建国のときの経験の残りを置くターンの初めの移し替えと、順位の画面の経験の上位。"""

from __future__ import annotations

import pytest

from hakoniwa_core.economy import experience
from server.game import get_game
from server.turns import services
from server.turns.services import run_turn
from server.world import models as m
from server.world.repository import WorldRepository

pytestmark = pytest.mark.django_db

FULL = experience.FULL


def _head() -> int:
    return round(get_game().config.get("founding.experience_turns") * FULL)


def _keep() -> float:
    return 1 - get_game().config.get("experience.decay")


def _set_experience(island: m.Island, rows: dict, start: dict | None) -> None:
    """島の経験の累積と、建国のときの経験の残り（None なら印を消して前からの島にする）。"""
    island.refresh_from_db()
    ext = dict(island.ext)
    ext[experience.KEY] = rows
    if start is None:
        ext.pop(experience.START, None)
    else:
        ext[experience.START] = start
    m.Island.objects.filter(pk=island.pk).update(ext=ext)


def _record(island: m.Island, industry: str, values: list[tuple[int, int]]) -> None:
    m.StatRecord.objects.bulk_create(
        [
            m.StatRecord(island=island, turn=turn, name=f"experience.{industry}", value=v / FULL)
            for turn, v in values
        ]
    )


def test_turn_start_fills_the_head_start_of_islands_from_before(world):
    head, keep = _head(), _keep()
    a, b, c = m.Island.objects.order_by("id")[:3]
    # a: 建国のときの経験のある農業（使わない年の終わりに 1 回減った）と、建国の後に 0 から始めた
    # 繊維（PO-72 の前に建国した国が、後で繊維工場を建てた）
    faded = int((head + 2600) * keep)
    rows = {"agriculture": [faded + 5 * FULL, 0], "textile": [100 * FULL, 0]}
    _set_experience(a, rows, None)
    _record(a, "agriculture", [(1, head + 1300), (2, head + 2600), (12, faded)])
    _record(a, "textile", [(5, 1200), (6, 2400)])
    # b: 建国から一度も更新していない（記録がない）
    _set_experience(b, {"textile": [head, 0], "mining": [3 * FULL, 0]}, None)
    # c: もう印のある島は変えない
    _set_experience(c, {"textile": [head, 0]}, {"textile": head})
    state = WorldRepository(m.World.objects.get()).load()
    services._fill_experience_start(state)
    assert state.islands[a.id].ext[experience.START] == {"agriculture": int(head * keep)}
    assert state.islands[b.id].ext[experience.START] == {"textile": head, "mining": 3 * FULL}
    assert state.islands[c.id].ext[experience.START] == {"textile": head}
    earned = experience.earned_amounts(state.islands[a.id].ext)
    assert earned == {"agriculture": faded + 5 * FULL - int(head * keep), "textile": 100 * FULL}


def test_the_turn_writes_the_record_for_islands_from_before(world):
    a = m.Island.objects.order_by("id").first()
    _set_experience(a, {"textile": [7 * FULL, 0]}, None)
    _record(a, "textile", [(0, 7 * FULL)])
    run_turn(force=True)
    a.refresh_from_db()
    assert a.ext[experience.START] == {}  # 小さい最初の記録は、建国の後に積んだ経験


def test_rankings_page_lists_experience_since_founding(client, world):
    head = _head()
    old, new = m.Island.objects.order_by("id")[:2]
    # 前からの国は繊維を自分で 100 ターン分積んだ。建国したばかりの国は建国のときの経験に 2 ターン分
    _set_experience(old, {"textile": [100 * FULL, 0]}, {})
    _set_experience(new, {"textile": [head + 2 * FULL, 0]}, {"textile": head})
    w = m.World.objects.get()
    w.ext["rankings"] = {"titles": {"textile": old.id}, "turn": w.turn}
    w.save()
    data = client.get("/rankings/").context["data"]
    textile = next(i for i in data["industries"] if i["industry"] == "textile")
    assert textile["holder"] == old.id
    assert [(t["island"], t["turns"]) for t in textile["top"]] == [(old.id, 100.0), (new.id, 2.0)]
    api = client.get("/api/rankings").json()
    textile = next(i for i in api["industries"] if i["industry"] == "textile")
    assert [t["turns"] for t in textile["top"]] == [100.0, 2.0]
    html = client.get("/rankings/").content.decode()
    assert "建国の後に積んだ経験" in html
