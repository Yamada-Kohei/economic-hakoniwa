from __future__ import annotations

import pytest
from django.core.management import call_command
from django.utils import translation

import server.game
from hakoniwa_core.i18n import set_language
from server.world.models import World


@pytest.fixture(scope="session", autouse=True)
def game_is_loaded():
    """ゲームの定義（server.game.get_game。プロセスで 1 回だけ読む）を、画面の試験の前に読んでおく。
    読み込みは保存した世界の倍をデータベースで見るので、そのプロセスで初めて呼ぶのがデータベースを
    使わない試験だと落ちる。どの試験が初めになるかは、試験の分け方で変わる。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.game, "world_scale", lambda: None)  # 世界がまだないとき
        server.game.get_game()


@pytest.fixture
def world(db) -> World:
    call_command("create_sample_world", islands=3, seed=1, stdout=_Null())
    return World.objects.get()


class _Null:
    def write(self, *_):
        pass


@pytest.fixture(autouse=True)
def board_without_waiting(settings):
    """掲示板の歯止め（登録直後・連投の間隔）は、試験では待たない。歯止めの試験は自分で戻す。"""
    settings.HAKONIWA_BOARD_NEWCOMER_MINUTES = 0
    settings.HAKONIWA_BOARD_INTERVAL_SECONDS = 0


@pytest.fixture(autouse=True)
def language_is_reset():
    """画面を英語で開いた試験の言葉が、同じプロセスで後に回る試験（計算の側の試験も）に残らない
    ようにする。画面の言語は、次の要求が替えるまでそのまま残る。"""
    yield
    translation.deactivate()
    set_language(None)
