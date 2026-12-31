from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection, transaction
from django.test import Client
from django.utils import timezone

from server.game import get_game
from server.orders.models import Order, OrderQueueLock
from server.turns import services
from server.turns.models import Backup, TurnLog
from server.turns.services import LOCK_GRACE, TurnError, order_write_blocked, rollback, run_turn
from server.world.models import Facility, Island, StatRecord, Stock, Tile, World

pytestmark = pytest.mark.django_db


def _own_island(client) -> Island:
    user = User.objects.create_user("owner", password="a-long-pass-123")
    client.force_login(user)
    island = Island.objects.order_by("id").first()
    island.owner = user
    island.save(update_fields=["owner"])
    return island


def test_sample_world_has_full_islands(world):
    assert world.islands.count() == 3
    assert OrderQueueLock.objects.filter(island__world=world).count() == 3
    size = get_game().config.get("island.size")
    for island in world.islands.all():
        assert island.tiles.count() == size * size


# 乱数の種には島の番号も入るので、番号が変わると世界の道筋も変わる。PostgreSQL は試験を巻き戻しても
# 番号を戻さず、前に回った試験の数で番号が決まる。衣料が 36 ターンのうちに圏へ出ない番号もあるので、
# 空の DB で setup_dev を打った時と同じく、いつも 1 から振る
@pytest.mark.django_db(transaction=True, reset_sequences=True)
def test_setup_dev_sample_produces_and_trades_new_goods() -> None:
    call_command("setup_dev", stdout=StringIO())
    world = World.objects.get()
    island_ids = set(world.islands.values_list("id", flat=True))
    start_turn = world.turn
    turns = 36
    goods = ("automobile", "clothing")
    # 衣料は 3 つの島がどれも作るので、島どうしの値段の差しだいで、1 度も渡らない道すじもある（計算
    # を少し替えただけで落ちた。2026-12-31）。1 つ目の島の工場を除いて、買うしかない島へ渡るのを見る
    mills = Facility.objects.filter(island=min(island_ids), kind="textile_mill")
    assert mills.count() == 1
    mills.delete()
    # 完成品の初期在庫なしで始め、更新で生産した品が圏の市場で別の島へ渡ることを見る。
    assert not Stock.objects.filter(island__world=world, good__in=goods, quantity__gt=0).exists()
    shipped_to: dict[str, set[int]] = {good: set() for good in goods}
    for _ in range(turns):
        assert run_turn(force=True).ran
        world.refresh_from_db()
        for shipment in world.ext.get("trade", {}).get("shipments", []):
            good = shipment["good"]
            if (
                good in shipped_to
                and shipment["kind"] == "bloc"
                and shipment["from"] != shipment["to"]
                and sum(quantity for _, quantity in shipment["batches"]) > 0
            ):
                shipped_to[good].add(shipment["to"])

    assert world.turn == start_turn + turns
    assert any(len(bloc["members"]) >= 2 for bloc in world.ext.get("trade", {}).get("blocs", []))
    for good in goods:
        assert StatRecord.objects.filter(
            island__world=world, name=f"production.{good}", turn__gt=start_turn, value__gt=0
        ).exists(), good
        assert shipped_to[good], good
        assert TurnLog.objects.filter(
            island_id__in=shipped_to[good],
            kind="cargo_arrived",
            turn__gt=start_turn,
            args__good=good,
        ).exists(), good

    call_command("setup_dev", stdout=StringIO())
    existing = World.objects.get()
    assert existing.pk == world.pk and existing.turn == world.turn and existing.ext == world.ext
    assert set(existing.islands.values_list("id", flat=True)) == island_ids


def test_run_turn_advances_once_per_interval(world):
    assert run_turn().ran
    world.refresh_from_db()
    assert world.turn == 1 and world.next_turn_at > timezone.now()
    # 次の更新は設定の間隔だけ先。値はベータ版の決まり（4時間おき、台帳 2026-10-18）の見張りで、
    # 変えるときは設計書の台帳に行を足してからここも直す
    interval = timedelta(minutes=get_game().config.get("turn.interval_minutes"))
    assert interval == timedelta(hours=4)
    assert timezone.now() + interval - timedelta(minutes=1) < world.next_turn_at
    assert world.next_turn_at <= timezone.now() + interval
    assert world.packs == {"base": "0.0.1"}
    # 次の更新時刻の前に呼んでも進まない
    assert not run_turn().ran
    assert World.objects.get().turn == 1
    assert run_turn(force=True).ran
    assert World.objects.get().turn == 2


def test_paused_world_does_not_advance(world):
    world.paused = True
    world.save()
    assert not run_turn().ran
    assert World.objects.get().turn == 0


def test_orders_are_executed_and_logged(world):
    island = Island.objects.order_by("id").first()
    Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "新島"})
    Order.objects.create(island=island, seq=2, kind="rename_island", payload={"name": ""})
    run_turn(force=True)
    island.refresh_from_db()
    assert island.name == "新島"
    assert list(Order.objects.order_by("seq").values_list("status", flat=True)) == [
        "done",
        "failed",
    ]
    kinds = list(TurnLog.objects.filter(island=island, turn=1).values_list("kind", flat=True))
    assert "island_renamed" in kinds and "order_failed" in kinds


def test_orders_arriving_during_update_wait_for_next_turn(world):
    island = Island.objects.first()
    Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "後から"})
    run_turn(force=True, now=timezone.now() - timedelta(seconds=5))
    assert Order.objects.get().status == "pending"
    run_turn(force=True)
    assert Order.objects.get().status == "done"


def test_orders_saved_while_waiting_for_the_queue_lock_run_this_turn(world, monkeypatch):
    island = Island.objects.first()
    old = Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "元"})
    clock = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: clock)
    lock_queues = services._lock_order_queues

    def wait_for_edit(world: World) -> None:
        # 更新の印を立てた後、鎖を待っている間に先行の編集が保存される状況を再現する。
        nonlocal clock
        clock += timedelta(seconds=1)
        old.delete()
        Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "変更"})
        lock_queues(world)

    monkeypatch.setattr(services, "_lock_order_queues", wait_for_edit)
    assert run_turn(force=True).ran
    island.refresh_from_db()
    assert island.name == "変更"
    assert Order.objects.get().executed_turn == 1


def test_failed_turn_writes_nothing(world, monkeypatch):
    island = Island.objects.first()
    Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "X"})

    def boom(state, relief=None):
        state.islands[island.id].name = "壊れた"
        raise RuntimeError("段の中で失敗")

    monkeypatch.setattr(get_game().engine, "run_turn", boom)
    with pytest.raises(RuntimeError):
        run_turn(force=True)
    world.refresh_from_db()
    assert world.turn == 0 and world.updating_since is None
    assert Island.objects.get(pk=island.pk).name != "壊れた"
    assert Order.objects.get().status == "pending"
    assert not Backup.objects.exists()


def test_removed_definition_stops_update(world):
    Tile.objects.filter(pk=Tile.objects.first().pk).update(terrain="lava")
    with pytest.raises(TurnError, match="地形 lava"):
        run_turn(force=True)
    assert World.objects.get().turn == 0


def test_backups_are_pruned(world, monkeypatch):
    monkeypatch.setitem(get_game().config.raw["backups"], "keep", 2)
    for _ in range(4):
        run_turn(force=True)
    assert sorted(Backup.objects.values_list("turn", flat=True)) == [2, 3]


def test_rollback_restores_state(world):
    island = Island.objects.first()
    original = island.name
    run_turn(force=True)  # バックアップ: ターン 1 の前（ターン 0）
    Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "変更後"})
    tile = Tile.objects.filter(island=island).first()
    run_turn(force=True)  # ターン 1 → 2 で名前が変わる
    Tile.objects.filter(pk=tile.pk).update(population=99)
    assert Island.objects.get(pk=island.pk).name == "変更後"

    rollback(1)
    world.refresh_from_db()
    assert world.turn == 1
    assert Island.objects.get(pk=island.pk).name == original
    assert Tile.objects.get(pk=tile.pk).population == tile.population
    assert Order.objects.get().status == "pending"
    assert not TurnLog.objects.filter(turn__gt=1).exists()
    with pytest.raises(TurnError):
        rollback(5)


def test_commands(world):
    out = StringIO()
    call_command("run_turn", "--force", stdout=out)
    assert "ターン 1 に進めました" in out.getvalue()
    out = StringIO()
    call_command("rollback_turn", "0", stdout=out)
    assert "ターン 0 に戻しました" in out.getvalue()
    out = StringIO()
    call_command("check_defs", stdout=out)
    assert out.getvalue().startswith("OK: パック base")


# --- 更新中の印（A03・A04） --------------------------------------------------


def _stale_limit(settings) -> float:
    """残りものの印とみなす古さ（分）。鎖を使える DB では鎖を取った側が短い猶予だけ見る。"""
    settings.HAKONIWA_UPDATE_STALE_MINUTES = 30
    return LOCK_GRACE.total_seconds() / 60 if connection.features.has_select_for_update else 30


def _mark_updating(world, minutes_ago: float):
    world.updating_since = timezone.now() - timedelta(minutes=minutes_ago)
    world.save(update_fields=["updating_since"])


def test_leftover_updating_mark_is_cleared_after_the_stale_limit(world, settings, mailoutbox):
    limit = _stale_limit(settings)
    settings.ADMINS = [("管理者", "admin@example.com")]
    _mark_updating(world, limit / 3)
    result = run_turn()
    assert not result.ran and "更新中です" in result.message  # 走っているかもしれない間は待つ
    _mark_updating(world, limit + 1)
    result = run_turn(force=False, now=timezone.now())
    assert result.ran and World.objects.get().updating_since is None
    assert "更新中の印が残っていた" in mailoutbox[0].subject


def test_rollback_ignores_a_stale_updating_mark(world, settings):
    limit = _stale_limit(settings)
    run_turn(force=True)
    _mark_updating(world, limit / 3)
    with pytest.raises(TurnError, match="更新中は巻き戻せません"):
        rollback(0)
    _mark_updating(world, limit + 1)
    rollback(0)
    assert World.objects.get().turn == 0


def test_orders_are_refused_while_an_update_is_running(client, world, settings):
    limit = _stale_limit(settings)
    island = _own_island(client)
    url = f"/api/islands/{island.id}/orders"
    body = {"orders": [{"kind": "rename_island", "payload": {"name": "新島"}}]}
    Order.objects.create(island=island, seq=1, kind="rename_island", payload={"name": "元"})
    _mark_updating(world, limit / 3)
    res = client.put(url, body, content_type="application/json")
    assert res.status_code == 409 and "更新中" in res.json()["error"]
    # 断られたので、待っていた命令はそのまま（更新が読んだ列と食い違わない）
    assert list(Order.objects.values_list("payload", flat=True)) == [{"name": "元"}]
    # 残りものの印は断る理由にならない
    _mark_updating(world, limit + 1)
    assert client.put(url, body, content_type="application/json").status_code == 200
    assert list(Order.objects.values_list("payload", flat=True)) == [{"name": "新島"}]


@pytest.mark.django_db(transaction=True)
def test_row_lock_tells_a_running_update_from_a_leftover_mark(world):
    """命令の鎖で、古い印だけが残った場合と、更新が続いている場合を見分ける。"""
    if connection.vendor != "postgresql":
        pytest.skip("行の鎖は PostgreSQL だけ")
    island = world.islands.first()
    holding, release, errors = threading.Event(), threading.Event(), []

    def update():  # 更新の本体（run_turn の 2 つ目のトランザクション）の鎖の持ち方
        try:
            with transaction.atomic():
                World.objects.select_for_update().get(pk=world.pk)
                services._lock_order_queues(world)
                holding.set()
                release.wait(10)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
            holding.set()
        finally:
            connection.close()

    _mark_updating(world, 10)  # 10 分前の印
    thread = threading.Thread(target=update)
    thread.start()
    assert holding.wait(10) and not errors
    try:
        with transaction.atomic():
            assert order_write_blocked(island)  # 鎖を持つ更新がいる間は、印が古くても更新中
            # 命令と無関係な島の書き込みに使う、島本体の行の鎖は取れる。
            assert Island.objects.select_for_update(skip_locked=True).filter(pk=island.pk).exists()
    finally:
        release.set()
        thread.join(10)
    with transaction.atomic():
        assert not order_write_blocked(island)  # 更新がいなくなって 2 分以上たった印は残りもの
    _mark_updating(world, 0.5)
    with transaction.atomic():
        assert order_write_blocked(island)  # 印を立てた直後（まだ鎖を取る前かもしれない）は更新中
    _mark_updating(world, 10)
    assert run_turn().ran and World.objects.get().updating_since is None


@pytest.mark.django_db(transaction=True)
def test_order_writes_on_different_islands_can_overlap(client, world):
    if connection.vendor != "postgresql":
        pytest.skip("行の鎖は PostgreSQL だけ")
    first = _own_island(client)
    other = world.islands.exclude(pk=first.pk).first()
    other.owner = User.objects.create_user("other_owner")
    other.save(update_fields=["owner"])
    other_client = Client()
    other_client.force_login(other.owner)
    body = {"orders": [{"kind": "rename_island", "payload": {"name": "新島"}}]}

    def put(browser: Client, island: Island) -> int:
        return browser.put(
            f"/api/islands/{island.pk}/orders", body, content_type="application/json"
        ).status_code

    def overlapping_writes() -> tuple[int, int]:
        try:
            return put(client, first), put(other_client, other)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            assert put(client, first) == 200
            # 最初の書き換えをコミットする前に、同じ島は 409、別の島は保存できる。
            assert pool.submit(overlapping_writes).result(timeout=10) == (409, 200)
    assert Order.objects.filter(status="pending").count() == 2


def test_stale_mark_is_cleared_even_when_the_update_does_not_start(world, settings):
    limit = _stale_limit(settings)
    world.paused = True
    world.save(update_fields=["paused"])
    _mark_updating(world, limit + 1)
    assert not run_turn().ran
    assert World.objects.get().updating_since is None  # 一時停止中でも印は残さない


def test_stale_mark_mail_failure_does_not_block_the_update(world, settings, monkeypatch):
    limit = _stale_limit(settings)

    def boom(*args, **kwargs):
        raise OSError("SMTP が落ちている")

    monkeypatch.setattr("server.turns.services.mail_admins", boom)
    _mark_updating(world, limit + 1)
    assert run_turn().ran


def test_update_stops_if_its_mark_was_taken_over(world, monkeypatch):
    """古い印とみなされて外され、別の更新が印を取り直していたら、遅れてきた更新は何もしない。"""
    real = services._begin_update

    def begin_then_steal(world, force, now):
        result = real(world, force, now)
        World.objects.filter(pk=world.pk).update(updating_since=now + timedelta(seconds=1))
        return result

    monkeypatch.setattr(services, "_begin_update", begin_then_steal)
    result = run_turn(force=True)
    assert not result.ran and "別の更新" in result.message
    assert World.objects.get().turn == 0
