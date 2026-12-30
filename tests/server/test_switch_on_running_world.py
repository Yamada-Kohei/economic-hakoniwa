"""動いてきた世界で、財と施設を足す切り替え（鉄くずと都市鉱山 recycling.enabled。設計書 5 の FM-88。
企業向けサービス producer_services.enabled。設計書 17）を入にしたとき、最初のターン更新の前にも
後にも、全部の画面と API が開くことを確かめる（ネオンの見直し #9701）。

サーバーを入の定義で起動し直してから次のターン更新までは、足した財が定義にあって、島の値段・公定価格・
貿易圏の値段にはまだない。
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

import server.game
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.turn import Engine
from server.game import get_game
from server.turns.services import run_turn
from server.world.models import World
from server.world.repository import WorldRepository
from tests.server.busy_world import build
from tests.server.test_all_screens import _clients, _open_everything

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("screen_passwords")]

# 切り替え（game.yaml の節）→ 入で定義に足される財
SWITCHES = {
    "recycling": ("iron_scrap", "copper_scrap"),
    "producer_services": ("business_services",),
}
WORLD_PAGES = ["top", "world", "rankings", "news", "help", "help_start", "help_chain", "help_fx"]
WORLD_APIS = ["api_defs", "api_order_defs", "api_rankings", "api_world", "api_world_trade"]


@pytest.fixture
def restart(monkeypatch):
    """サーバーを、切り替え switch を on にした定義で起動し直したことにする。"""

    def to(switch: str, on: bool) -> None:
        def load(path=None, people=None) -> Game:
            config = load_config(path or default_config_path(), people)
            config.raw[switch]["enabled"] = on
            defs = load_defs(config)
            registry = build_registry(defs)
            engine = Engine(defs, config, registry)
            return Game(config, defs, registry, engine, world_calendar(config))

        monkeypatch.setattr(server.game, "load_game", load)
        get_game.cache_clear()

    yield to
    # ふだんの定義を読み込み直しておく（空のままだと、この後に来たデータベースを使わない試験が、
    # 読み込みで世界の大きさを見られずに落ちる）
    monkeypatch.undo()
    get_game.cache_clear()
    get_game()


def _problems(kinds: dict[str, int], goods: tuple[str, ...]) -> list[str]:
    _, problems = _open_everything(kinds)
    clients = _clients(kinds)
    for kind, island_id in kinds.items():
        owner = clients[kind]["owner"]
        for name in ("market_good", "api_island_market"):
            for good in goods:
                res = owner.get(reverse(name, args=[island_id, good]))
                if res.status_code != 200:
                    problems.append(f"{kind} / {name} {good}: {res.status_code}")
    for client in (clients["player"]["owner"], Client()):
        for name in WORLD_PAGES + WORLD_APIS:
            res = client.get(reverse(name))
            if res.status_code != 200:
                problems.append(f"{name}: {res.status_code}")
    return problems


@pytest.mark.parametrize("switch", SWITCHES)
def test_every_screen_opens_before_and_after_the_first_turn(restart, switch):
    goods = SWITCHES[switch]
    restart(switch, False)
    kinds = build()
    assert not set(goods) & set(get_game().defs.goods)
    restart(switch, True)
    assert set(goods) <= set(get_game().defs.goods)
    state = WorldRepository(World.objects.get()).load()
    islands = [i for i in state.islands.values() if i.has_economy]
    assert islands and all(not set(goods) & set(i.economy.prices) for i in islands)
    problems = _problems(kinds, goods)
    assert not problems, "\n" + "\n".join(problems)
    run_turn(force=True)
    problems = _problems(kinds, goods)
    assert not problems, "\n" + "\n".join(problems)
