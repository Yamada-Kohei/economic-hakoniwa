from __future__ import annotations

import json
import pickle
from importlib import import_module
from unittest.mock import patch

import pytest
from django.apps import apps
from django.core.management import call_command
from django.db.models.signals import post_migrate
from django.utils import translation

import server.game
from hakoniwa_core.i18n import get_language, set_language
from server.game import get_game
from server.world import services
from server.world.models import World


@pytest.fixture(scope="session", autouse=True)
def game_is_loaded():
    """ゲームの定義（server.game.get_game。プロセスで 1 回だけ読む）を、画面の試験の前に読んでおく。
    読み込みは保存した世界の倍をデータベースで見るので、そのプロセスで初めて呼ぶのがデータベースを
    使わない試験だと落ちる。どの試験が初めになるかは、試験の分け方で変わる。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.game, "world_scale", lambda: None)  # 世界がまだないとき
        server.game.get_game()


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup):
    """transaction=True の片付けの flush では、データ移行で作った板も消える。"""
    seed = import_module("server.board.migrations.0003_seed_boards").seed
    board = apps.get_app_config("board")

    def restore_boards(**kwargs):
        seed(apps, None)

    post_migrate.connect(restore_boards, sender=board)
    try:
        yield
    finally:
        post_migrate.disconnect(restore_boards, sender=board)


@pytest.fixture(scope="session")
def sample_islands():
    return {}


@pytest.fixture
def world(db, sample_islands) -> World:
    """初回の建国・開業後、DB が番号を振る前の島を保存。行の作成は毎回行う。"""
    game = get_game()
    raw = json.dumps(game.config.raw, ensure_ascii=False)
    key = (raw, translation.get_language(), get_language())  # 画面の言葉と、計算の側の言葉
    saved = sample_islands.get(key)
    if World.objects.exists():
        call_command("create_sample_world", islands=3, seed=1, stdout=_Null())
    elif saved is None or saved[0] != game.defs:
        create = services.create_island
        islands = []

        def save(world, island, owner=None):
            # 開業直後で、ターン処理の関数はまだない。自分で作ったメモリ上の写しだけを読む。
            islands.append(pickle.dumps(island, protocol=pickle.HIGHEST_PROTOCOL))
            return create(world, island, owner=owner)

        with patch.object(services, "create_island", save):
            call_command("create_sample_world", islands=3, seed=1, stdout=_Null())
        sample_islands[key] = (game.defs, islands)
    else:
        world = services.get_or_create_world(seed=1)
        for data in saved[1]:
            services.create_island(world, pickle.loads(data))
    return World.objects.get()


@pytest.fixture
def screen_passwords(settings):
    """全画面の巡回でもログイン・照合を毎回行い、試験用の軽い方式を使う。"""
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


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
