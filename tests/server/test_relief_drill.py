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
from hakoniwa_core.turn import rerun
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
    hits = drill.pick(trading)[: scene.hits]
    assert len(hits) == scene.hits
    start = copy.deepcopy(trading)
    queue_orders(start.islands[hits[0]], [(drill.ORDER, {"name": drill.NEW_NAME})])
    scene.trip(game, set(hits), monkeypatch.setattr)
    left = iter(range(8, -1, -1))

    def play():
        return rerun.run(game.engine, lambda: copy.deepcopy(start), lambda: next(left))

    if scene.code != 3:  # 計算し直しても通らない（計算し直さない回も、同じつまずき）
        with pytest.raises(rerun.GaveUp):
            play()
        return
    relief = play().relief
    assert [kind for kind, what in vars(relief).items() if what] == [scene.left_out]
    if scene.left_out in ("no_trade", "resting"):
        assert set(getattr(relief, scene.left_out)) == set(hits)


def test_the_drill_opens_every_page_of_a_country():
    from django.urls import get_resolver

    paths = drill.island_paths(get_resolver().url_patterns, 3)
    assert {"islands/3/", "islands/3/log/", "islands/3/trade/"} <= set(paths)
    assert not [p for p in paths if "<" in p or "/3" not in p]
