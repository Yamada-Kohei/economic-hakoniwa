"""つまずいたターンの守りの稽古（tools/deploy/prod/relief_drill.py）: 写しの DB でしか動かないこと、
場面ごとの差し替えが今のコードに当たり、思ったとおりの所でつまずくこと。

稽古そのもの（run_turn を別のプロセスで動かし、画面まで見る通し）は、本番に出す前に写しで回す。
"""

from __future__ import annotations

import copy
import os
import subprocess
import sys

import pytest

from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.game import load_game
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import world_state
from hakoniwa_core.turn import rerun
from server.turns.relief import unsavable
from tests.core.test_tenders import run
from tools.deploy.prod import relief_drill as drill


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def trading(game):
    """貿易をしている 5 か国。"""
    world = generate_world(7, drill.MANY, game.config, game.defs)
    run(game, world, 13)
    return world


def test_only_runs_on_a_copy(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path}/hakoniwa.sqlite3"}
    command = [sys.executable, drill.__file__]
    done = subprocess.run(command, env=env, capture_output=True, encoding="utf-8")
    assert done.returncode != 0 and "trial がないので動かしません" in done.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "scene", [s for s in drill.SCENES if s.trip], ids=lambda s: s.trip.__name__
)
def test_each_scene_stumbles_where_it_says(game, trading, monkeypatch, scene):
    # 圏の決済通貨を出している国は輸入の外貨を買わず、trip_fx が当たらないので、後ろへ回す
    issuers = {b["currency"] for b in world_state(trading)["blocs"]}
    hits = sorted(drill.pick(trading), key=lambda i: i in issuers)[: scene.hits]
    assert len(hits) == scene.hits
    start = copy.deepcopy(trading)
    first = start.islands[hits[0]]
    queue_orders(first, [(drill.ORDER, {"name": drill.NEW_NAME})])
    # 1 ターンに実行できる命令の数には限りがある。写しでの稽古（add_order）と同じく、列の先頭に置く
    first.orders[-1].seq = min(o.seq for o in first.orders) - 1
    scene.trip(game, set(hits), monkeypatch.setattr)
    left = iter(range(8, -1, -1))

    def play():
        return rerun.run(game.engine, lambda: copy.deepcopy(start), lambda: next(left), unsavable)

    if scene.code != 3:  # 計算し直しても通らない（計算し直さない回も、同じつまずき）
        with pytest.raises(rerun.GaveUp):
            play()
        return
    relief = play().relief
    assert [kind for kind, what in vars(relief).items() if what] == [scene.left_out]
    if scene.left_out in ("no_trade", "resting"):
        assert set(getattr(relief, scene.left_out)) == set(hits)


@pytest.mark.parametrize(
    "recorded, told, ranked, said",
    [
        (2, 2, True, []),
        (1, 1, True, ["続いた月数が 1（2 のはず）", "続いた月数が、知らせの題と合わない"]),
        (1, 2, True, ["続いた月数が 1（2 のはず）"]),
        (2, 1, True, ["続いた月数が、知らせの題と合わない"]),
        (2, 2, False, ["順位から消えた国: [('gdp', 5)]"]),
    ],
)
def test_the_drill_fails_the_second_month_when_anything_is_off(
    monkeypatch, recorded, told, ranked, said
):
    monkeypatch.setattr(drill, "check_country", lambda *args: [])  # 画面は通しの稽古で見る
    [scene] = [s for s in drill.SCENES if s.months > 1]
    record = dict.fromkeys(("order", "orders", "resting", "handed", "closed"), [])
    record |= {"no_trade": [5], "turn": 8, "months": recorded}
    listed = {("gdp", 5)}
    old, new = drill.Look(7, {}, listed, ""), drill.Look(8, record, listed if ranked else set(), "")
    title = "ターン 8 を、つまずいた所を外して進めました"
    title += f"（同じ所で {told} か月続き）" if told > 1 else ""
    run_ = drill.Run(code=3, seconds=1.0, megabytes=100, text=title)
    assert drill.check(scene, [5], None, run_, old, new) == said


def test_the_drill_opens_the_pages_where_a_rested_country_would_be_missed():
    from django.urls import resolve

    assert {"/rankings/", "/api/rankings", "/api/world"} <= set(drill.MAIN_PAGES)
    assert all(resolve(path) for path in drill.MAIN_PAGES)


def test_the_drill_opens_every_page_of_a_country():
    from django.urls import get_resolver

    paths = drill.island_paths(get_resolver().url_patterns, 3)
    assert {"islands/3/", "islands/3/log/", "islands/3/trade/"} <= set(paths)
    assert not [p for p in paths if "<" in p or "/3" not in p]
