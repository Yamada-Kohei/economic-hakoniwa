"""つまずいたターンの守り（GT-54〜GT-57）の稽古。本番に出す前に、本番の写しの DB で、計算がつまずく
場面をわざと作り、守りが働くことを確かめる（設計書 12 確かめ方「つまずいたターンの守り」）。

    cd <試す版の作業ツリー>
    DATABASE_URL=<写しの DB> <venv>/bin/python tools/deploy/prod/relief_drill.py

写しは hakoniwa-deploy --trial が作る試し用の DB（名前に trial の入らない DB では動かない）。試しが
使う作業ツリーは終わると消えるので、試す版は別に切り出しておく。release に入れる前に回す（入れた
後だと、自動の写しの試しが同じ DB を作り直す）。写しの世界は、進む場面ごとに 1 ターン進む。

場面ごとに run_turn を別のプロセスで動かし、そのプロセスの中だけで計算の関数を差し替える（ゲームの
コードには、わざとつまずかせるための口を作らない）。終わりの番号・外した所・その国の記録とログ・画面を
見て、時間とメモリの使った量を書く。1 つでも違えば、終わりの番号 1 で終わる。
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "server.settings")

from hakoniwa_core.game import Game  # noqa: E402
from hakoniwa_core.modules.trade import _Round  # noqa: E402
from hakoniwa_core.simulate import world_digest  # noqa: E402
from hakoniwa_core.state import ORDER_FAILED, ORDER_PENDING, WorldState  # noqa: E402
from hakoniwa_core.trade import contracts, started, world_state  # noqa: E402
from hakoniwa_core.turn.aftercare import HISTORY  # noqa: E402
from hakoniwa_core.turn.relief import CALC_ERROR  # noqa: E402

MANY = 5  # 一度に落とす国の数。休ませられる数の限り（turn.relief.max_islands）より多くする
ORDER = "rename_island"  # つまずかせる命令。守りが働けば実行されず、国の名前は変わらない
NEW_NAME = "稽古"
MAIN_PAGES = ("/", "/help/", "/world/", "/board/", "/rankings/", "/api/rankings", "/api/world")
TOLD = {"no_trade": "relief_trade_rested", "resting": "relief_rested"}  # 外し方 → 国のログの種類

Put = Callable[[Any, str, Any], None]  # (持ち主, 名前, 差し替える物)。稽古では setattr


# --- 場面 -------------------------------------------------------------------------------------


def trip_fx(game: Game, hits: set[int], put: Put) -> None:
    """輸入の外貨を買う計算（2026-12-26 に止まった所）で、同じ種類の例外を起こす。"""
    original = _Round._fx_orders

    def trip(island: Any, *args: Any, **kwargs: Any) -> None:
        if island.id in hits:
            raise IndexError("list index out of range")
        original(island, *args, **kwargs)

    put(_Round, "_fx_orders", staticmethod(trip))


def spoil_books(game: Game, hits: set[int], put: Put) -> None:
    """貿易の計算は通るが、その中で、国のお金が仕訳なしに増える。"""
    original = _Round._fx_orders

    def spoil(island: Any, *args: Any, **kwargs: Any) -> None:
        original(island, *args, **kwargs)
        if island.id in hits:
            island.accounts[next(iter(island.accounts))] += 1

    put(_Round, "_fx_orders", staticmethod(spoil))


def trip_production(game: Game, hits: set[int], put: Put) -> None:
    stage = game.registry.stages["production"]
    original = stage.run_island

    def trip(island: Any, ctx: Any) -> None:
        if island.id in hits:
            raise ZeroDivisionError("division by zero")
        original(island, ctx)

    put(stage, "run_island", trip)


def spoil_state(game: Game, hits: set[int], put: Put) -> None:
    """計算も帳簿の確かめも通るが、国の状態に、DB に書けない値（NaN）が入る。"""
    stage = game.registry.stages["production"]
    original = stage.run_island

    def spoil(island: Any, ctx: Any) -> None:
        original(island, ctx)
        if island.id in hits:
            island.ext["relief_drill"] = math.nan

    put(stage, "run_island", spoil)


def trip_order(game: Game, hits: set[int], put: Put) -> None:
    def trip(island: Any, payload: Any, ctx: Any) -> None:
        raise KeyError("name")

    orders = game.registry.orders
    put(game.registry, "orders", {**orders, ORDER: replace(orders[ORDER], execute=trip)})


def trip_migration(game: Game, hits: set[int], put: Put) -> None:
    def trip(requests: Any, ctx: Any) -> None:
        raise KeyError("migration")

    put(game.registry.stages["migration"], "resolve", trip)


@dataclass(frozen=True)
class Scene:
    title: str
    code: int  # run_turn の終わりの番号
    trip: Callable[[Game, set[int], Put], None] | None = None  # 計算の関数を差し替える
    hits: int = 1  # つまずかせる国の数
    left_out: str = ""  # 外れるはずの所（記録 relief_log の項目）
    months: int = 1  # 同じ所で続いた月数。2 か月めからは、知らせの題にも出る
    args: tuple[str, ...] = ()


SCENES = (
    Scene("いつものターン", 0),
    Scene("1 つの国の、輸入の外貨を買う計算で例外（2026-12-26 の所）", 3, trip_fx, 1, "no_trade"),
    Scene("次の月も、同じ所で例外（2 か月続き）", 3, trip_fx, 1, "no_trade", months=2),
    Scene("1 つの国の、生産の計算で例外", 3, trip_production, 1, "resting"),
    Scene("1 つの国の帳簿が、貿易の計算で合わなくなる", 3, spoil_books, 1, "no_trade"),
    Scene("1 つの国の状態に、DB に書けない値（NaN）が入る", 3, spoil_state, 1, "resting"),
    Scene("1 つの命令の計算で例外", 3, trip_order, 1, "order"),
    Scene("世界の段（国をまたぐ移民と送金）で例外", 3, trip_migration, 1, "closed"),
    Scene(f"{MANY} つの国の、生産の計算で一度に例外（手が尽きる）", 4, trip_production, MANY),
    Scene("その後の、計算し直さない回", 1, trip_production, MANY, args=("--no-relief",)),
    Scene("直した後の、いつものターン", 0),
)


def pick(state: WorldState) -> list[int]:
    """つまずかせる国。ほかの国とのつながり（契約と、運ぶ途中の荷）の多い順。"""
    links: Counter[Any] = Counter()
    for c in contracts.contracts(state):
        if c["state"] == contracts.ACTIVE:
            links.update((c["buyer"], c["seller"]))
    for s in world_state(state)["shipments"]:
        links.update((s["from"], s["to"]))
    trading = [i for i, land in state.islands.items() if land.has_economy and started(land)]
    return sorted(trading, key=lambda i: (-links[i], i))[:MANY]


# --- 子のプロセス: 差し替えて、1 回動かす ----------------------------------------------------


def act(scene: Scene, hits: set[int]) -> None:
    from django.core.management import execute_from_command_line

    from server.game import get_game

    if scene.trip is not None:
        scene.trip(get_game(), hits, setattr)
    # 始めの検査は、読み込んだゲームを作り直す（差し替えが消える）ので飛ばす
    command = ["manage.py", "run_turn", "--force", "--skip-checks", *scene.args]
    execute_from_command_line(command)


# --- 親のプロセス: 動かして、写しの DB を見る -------------------------------------------------


@dataclass(frozen=True)
class Run:
    code: int
    seconds: float
    megabytes: int
    text: str


def play(number: int, hits: Sequence[int]) -> Run:
    command = [sys.executable, __file__, "--act", str(number), "--hit", *map(str, hits)]
    started_at = time.monotonic()
    with tempfile.TemporaryFile("w+", encoding="utf-8") as out:
        child = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT)
        _, status, used = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        text = out.read()
    seconds = time.monotonic() - started_at
    return Run(child.returncode, seconds, used.ru_maxrss // 1024, text)


@dataclass(frozen=True)
class Look:
    """場面の前と後の、写しの世界。"""

    turn: int
    record: dict[str, Any]  # 守りが動いた記録の、最後の 1 つ
    ranked: set[tuple[str, int]]  # 順位の画面に出る（統計の名前, 国）
    digest: str  # 世界の指紋（変わらないはずの場面だけ）


def look(whole: bool) -> Look:
    from server.turns.services import get_world
    from server.web.rankings import SOURCES
    from server.world.models import StatRecord
    from server.world.repository import WorldRepository

    world = get_world()
    ranked = StatRecord.objects.filter(turn=world.turn, name__in=SOURCES)
    return Look(
        turn=world.turn,
        record=(world.ext.get(HISTORY) or [{}])[-1],
        ranked=set(ranked.values_list("name", "island")),
        digest=world_digest(WorldRepository(world).load()) if whole else "",
    )


def add_order(island_id: int) -> Any:
    """つまずかせる命令を、国の命令の列の先頭に置く。"""
    from server.orders.models import Order

    waiting = Order.objects.filter(island_id=island_id, status=ORDER_PENDING).order_by("seq")
    first = waiting.values_list("seq", flat=True).first()
    seq = 1 if first is None else first - 1
    return Order.objects.create(
        island_id=island_id, seq=seq, kind=ORDER, payload={"name": NEW_NAME}
    )


def check(
    scene: Scene, hits: Sequence[int], order: Any, run: Run, old: Look, new: Look
) -> list[str]:
    """思ったとおりでない所を、文で返す（なければ空）。"""
    wrong = []
    if run.code != scene.code:
        wrong.append(f"終わりの番号が {run.code}（{scene.code} のはず）")
    if scene.code in (1, 4):
        if (new.turn, new.digest) != (old.turn, old.digest):
            wrong.append("止まったのに、世界が変わっている")
        return wrong
    if new.turn != old.turn + 1:
        wrong.append(f"ターンが {old.turn} から {new.turn} になった")
    if old.ranked - new.ranked:
        wrong.append(f"順位から消えた国: {sorted(old.ranked - new.ranked)}")
    ran = new.record.get("turn") == new.turn
    if ran != (scene.code == 3):
        wrong.append("守りが動いた記録がない" if scene.code == 3 else "守りが動いた")
    if not ran or scene.code != 3:
        return wrong
    want = {
        "no_trade": list(hits),
        "resting": list(hits),
        "order": [[hits[0], order.id]] if order is not None else None,
        "closed": ["migration"],
    }
    kinds = ("order", "orders", "no_trade", "resting", "handed", "closed")
    left_out = {kind: new.record[kind] for kind in kinds if new.record[kind]}
    if left_out != {scene.left_out: want[scene.left_out]}:
        wrong.append(f"外した所が {left_out}")
    if new.record["months"] != scene.months:
        wrong.append(f"続いた月数が {new.record['months']}（{scene.months} のはず）")
    if (f"同じ所で {scene.months} か月続き" in run.text) != (scene.months > 1):
        wrong.append("続いた月数が、知らせの題と合わない")
    return wrong + check_country(scene, hits[0], order, new.turn)


def check_country(scene: Scene, island_id: int, order: Any, turn: int) -> list[str]:
    """外した国の、ログ・命令・画面。"""
    from server.turns.models import TurnLog

    wrong = []
    told = "relief_stage_closed" if scene.left_out == "closed" else TOLD.get(scene.left_out)
    log = TurnLog.objects.filter(island_id=island_id, turn=turn)
    if told is not None and not log.filter(kind=told).exists():
        wrong.append(f"国 {island_id} のログに、休みの知らせ {told} がない")
    if order is not None:
        order.refresh_from_db()
        order.island.refresh_from_db()
        if (order.status, order.reason) != (ORDER_FAILED, CALC_ERROR):
            wrong.append(f"命令が {order.status}（{order.reason}）になった")
        if order.island.name == NEW_NAME:
            wrong.append("失敗のはずの命令が実行された")
    return wrong + [f"画面 {path} が {status}" for path, status in broken_pages(island_id)]


def broken_pages(island_id: int) -> list[tuple[str, int]]:
    """開かない画面。主な画面と、国の番号だけで開ける画面と API の全部を、その国の持ち主で開く。"""
    from django.conf import settings
    from django.test import Client
    from django.urls import get_resolver

    from server.world.models import Island

    client = Client(raise_request_exception=False, HTTP_HOST=settings.ALLOWED_HOSTS[0])
    owner = Island.objects.get(id=island_id).owner
    if owner is not None:
        client.force_login(owner)
    paths = [f"/{path}" for path in island_paths(get_resolver().url_patterns, island_id)]
    status = {path: client.get(path, secure=True).status_code for path in dict.fromkeys(MAIN_PAGES)}
    broken = [(path, code) for path, code in status.items() if code != 200]
    for path in paths:  # 書き込むだけの道（405）や、持ち主だけの道（403・404）は数えない
        code = client.get(path, secure=True).status_code
        if code >= 500:
            broken.append((path, code))
    return broken


def island_paths(patterns: Any, island_id: int, prefix: str = "") -> list[str]:
    found = []
    for p in patterns:
        path = prefix + str(p.pattern)
        if hasattr(p, "url_patterns"):
            found += island_paths(p.url_patterns, island_id, path)
        elif "<int:island_id>" in path:
            path = path.replace("<int:island_id>", str(island_id))
            if "<" not in path:
                found.append(path)
    return found


# --- 通し -------------------------------------------------------------------------------------


def only_on_a_copy() -> None:
    from django.conf import settings

    name = Path(str(settings.DATABASES["default"]["NAME"])).name
    if "trial" not in name:
        sys.exit(f"DB の名前に trial がないので動かしません（本番の世界を守るため）: {name}")


def rehearse() -> bool:
    from server.turns.services import get_world
    from server.world.repository import WorldRepository

    state = WorldRepository(get_world()).load()
    hits = pick(state)
    if len(hits) < MANY:
        sys.exit(f"貿易をしている国が {MANY} つないので、稽古になりません")
    print(f"写しの世界: ターン {state.turn}、{len(state.islands)} か国。つまずかせる国: {hits}")
    del state
    failed = 0
    began = time.monotonic()
    old = look(whole=False)
    for number, scene in enumerate(SCENES):
        stops = scene.code in (1, 4)
        order = add_order(hits[0]) if scene.left_out == "order" else None
        if stops:
            old = look(whole=True)
        run = play(number, hits[: scene.hits])
        new = look(whole=stops)
        wrong = check(scene, hits[: scene.hits], order, run, old, new)
        failed += bool(wrong)
        cost = f"{run.seconds:.0f} 秒、メモリ {run.megabytes}MB"
        print(f"{number + 1}. {scene.title}: {'違う' if wrong else '思ったとおり'}（{cost}）")
        lines = run.text.strip().splitlines()
        print(f"   終わりの番号 {run.code}。{lines[-1] if lines else ''}")
        for line in wrong:
            print(f"   × {line}")
        if wrong:
            print("\n".join(f"   | {line}" for line in lines[-40:]))
        old = new
    minutes = (time.monotonic() - began) / 60
    result = f"{failed} つの場面が違いました" if failed else "全部の場面が、思ったとおりでした"
    print(f"{result}（{len(SCENES)} 場面、{minutes:.1f} 分）")
    return not failed


def main() -> None:
    parser = argparse.ArgumentParser(description="つまずいたターンの守りの稽古（写しの DB だけ）")
    parser.add_argument("--act", type=int, help=argparse.SUPPRESS)  # 場面の番号（子のプロセス用）
    parser.add_argument("--hit", type=int, nargs="*", default=[], help=argparse.SUPPRESS)
    args = parser.parse_args()

    import django

    django.setup()
    only_on_a_copy()
    if args.act is not None:
        act(SCENES[args.act], set(args.hit))
    elif not rehearse():
        sys.exit(1)


if __name__ == "__main__":
    main()
