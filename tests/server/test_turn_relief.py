"""つまずいたターンの守りの、サーバーの側（GT-54〜GT-57）: 計算し直して保存する流れ、保存できない
値の見張り、記録の補い、知らせ。

手の選び方は tests/core/test_turn_rerun.py、本物の計算で国や段を外す所は
tests/core/test_turn_relief.py。
"""

from __future__ import annotations

import math
import time
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from django.db import models
from django.db.backends.base.operations import BaseDatabaseOperations

from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state import widths
from hakoniwa_core.turn import aftercare
from server.economy import models as em
from server.game import get_game
from server.orders.models import Order
from server.turns import relief, services
from server.turns.models import Backup, TurnLog
from server.turns.services import run_turn
from server.world import models as m
from server.world.repository import WorldRepository

pytestmark = pytest.mark.django_db


@pytest.fixture
def islands(world) -> list[m.Island]:
    return list(world.islands.order_by("id"))


@pytest.fixture
def trip(monkeypatch):
    """国ごとの段 stage を、国 ids のときだけ落とす。rest=True なら、ひと月休ませても落ちる。"""

    def make(stage: str, *ids: int, rest: bool = False) -> None:
        target = get_game().registry.stages[stage]
        for name in ("run_island", "rest_island") if rest else ("run_island",):
            monkeypatch.setattr(target, name, tripping(getattr(target, name), ids))

    def tripping(run, ids):
        def run_or_trip(island, ctx):
            if island.id in ids:
                raise IndexError("list index out of range")
            return run(island, ctx)

        return run_or_trip

    return make


@pytest.fixture
def poison(monkeypatch):
    """段 stage の後に、国 island_id の状態を write で書き換える（休む国には何もしない）。"""

    def make(stage: str, island_id: int, write) -> None:
        target = get_game().registry.stages[stage]
        run = target.run_island

        def run_and_write(island, ctx):
            run(island, ctx)
            if island.id == island_id:
                write(island)

        monkeypatch.setattr(target, "run_island", run_and_write)

    return make


@pytest.fixture
def seen(monkeypatch) -> list[str]:
    """計算を始めるたびの、世界の指紋。"""
    engine, digests = get_game().engine, []
    run = engine.run_turn

    def watch(state, relief=None):
        digests.append(world_digest(state))
        return run(state, relief)

    monkeypatch.setattr(engine, "run_turn", watch)
    return digests


# --- 進めて保存する -----------------------------------------------------------------------------


def test_a_country_that_stumbles_rests_for_a_month(
    world, islands, trip, seen, settings, mailoutbox
):
    settings.ADMINS = [("管理者", "admin@example.com")]
    run_turn(force=True)
    seen.clear()
    sick = islands[1]
    order = Order.objects.create(
        island=islands[0], seq=1, kind="rename_island", payload={"name": "新島"}
    )
    trip("market", sick.id)
    result = run_turn(force=True)

    world.refresh_from_db()
    assert result.ran and result.turn == world.turn == 2 and world.updating_since is None
    # 1 回目は DB から読んだ世界、2 回目はバックアップから作った世界で、どちらも同じ世界から始める
    assert len(seen) == 2 and seen[0] == seen[1]
    assert list(Backup.objects.order_by("turn").values_list("turn", flat=True)) == [0, 1]
    # ほかの国の命令はふつうに動く
    order.refresh_from_db()
    assert order.status == "done" and m.Island.objects.get(pk=islands[0].id).name == "新島"
    # 休んだ国には、休んだことをログに書く
    rested = TurnLog.objects.filter(turn=2, kind="relief_rested")
    assert [log.island_id for log in rested] == [sick.id]
    # 記録は世界に残り、管理者にはメールが 1 通届く
    [record] = world.ext["relief_log"]
    assert record["resting"] == [sick.id] and record["tries"] == 2 and record["turn"] == 2
    assert result.relief.startswith("ターン 2 を、つまずいた所を外して進めました。")
    assert f"ひと月休んだ国: {sick.name}（{sick.id}）。" in result.relief
    assert "つまずき: 段 market" in result.relief and "IndexError" in result.relief
    [mail] = mailoutbox
    assert "ターン 2 を、つまずいた所を外して進めました" in mail.subject
    assert result.relief in mail.body and "list index out of range" in mail.body


def test_a_rested_country_keeps_last_months_records(world, islands, trip):
    """統計・市場の記録・施設の帳簿は前の月の分で補う。世界の段が書いた統計は、その月の値を使う。"""
    run_turn(force=True)
    sick = islands[1].id
    trip("market", sick)
    run_turn(force=True)

    def stats(turn):
        return dict(
            m.StatRecord.objects.filter(island_id=sick, turn=turn).values_list("name", "value")
        )

    before, after = stats(1), stats(2)
    carried = {name for name in before if aftercare.carried(name)}
    assert carried and carried <= set(after)
    assert before["gdp"] > 0 and after["gdp"] == before["gdp"]
    for model in (em.MarketRecord, em.FacilityBook):
        first, second = (
            [
                {k: v for k, v in row.items() if k not in ("id", "turn")}
                for row in model.objects.filter(island_id=sick, turn=t).order_by("id").values()
            ]
            for t in (1, 2)
        )
        assert first and first == second, model


def test_an_ordinary_turn_leaves_no_trace(world, settings, mailoutbox, seen):
    settings.ADMINS = [("管理者", "admin@example.com")]
    result = run_turn(force=True)
    world.refresh_from_db()
    assert result.relief == "" and len(seen) == 1 and not mailoutbox
    assert "relief_log" not in world.ext


@pytest.fixture
def no_mail(monkeypatch) -> list[str]:
    """メールを送ろうとすると落ちる。送ろうとした題を返す。"""
    titles = []

    def boom(title, *args, **kwargs):
        titles.append(title)
        raise OSError("SMTP が落ちている")

    monkeypatch.setattr(services, "mail_admins", boom)
    return titles


def test_a_mail_that_cannot_be_sent_does_not_undo_the_turn(world, islands, trip, no_mail):
    trip("market", islands[1].id)
    assert run_turn(force=True).relief
    assert m.World.objects.get().turn == 1
    assert no_mail == ["ターン 1 を、つまずいた所を外して進めました"]


def test_the_same_place_month_after_month_is_told_in_the_title(
    world, islands, trip, mailoutbox, settings
):
    settings.ADMINS = [("管理者", "admin@example.com")]
    trip("market", islands[1].id)
    for _ in range(3):
        run_turn(force=True)
    assert "続き" not in mailoutbox[0].subject
    assert "同じ所で 3 か月続き" in mailoutbox[2].subject
    world.refresh_from_db()
    assert [r["months"] for r in world.ext["relief_log"]] == [1, 2, 3]


@pytest.mark.parametrize(
    "moving, closed, told",
    [
        (["trade", "bonds"], ["bonds", "stocks", "trade"], True),
        (["trade", "bonds"], ["trade"], False),
        ([], ["stocks"], False),  # お金か荷を動かす段のないエンジン
    ],
)
def test_the_title_says_when_every_moving_stage_was_closed(world, moving, closed, told):
    engine = get_game().engine
    stages = [
        SimpleNamespace(name=name, moves=name in moving) for name in ("trade", "bonds", "tax")
    ]
    small = SimpleNamespace(defs=engine.defs, stages=stages)
    fault = {"stage": "trade", "island": None, "error": "KeyError", "where": "a.py:1"}
    record = dict.fromkeys(("order", "orders", "no_trade", "resting", "handed"), [])
    record |= {"closed": closed, "faults": [fault], "months": 1, "tries": 3}
    title = relief._report(small, WorldRepository(world).load(), record, []).title
    assert ("お金か荷を動かす段を全部閉じた" in title) is told


# --- 進められないとき ---------------------------------------------------------------------------


def test_nothing_is_written_when_no_step_helps(world, islands, trip, settings, mailoutbox, seen):
    """帳簿がひと月休ませても合わないなら、どの手でも通らない。何も保存せずに止まる（GT-54）。"""
    settings.ADMINS = [("管理者", "admin@example.com")]
    before = islands[1].economy
    trip("records", islands[1].id, rest=True)
    with pytest.raises(CommandError) as e:
        call_command("run_turn", "--force", stdout=StringIO())
    assert e.value.returncode == 4 and "計算しても通りませんでした" in str(e.value)
    assert len(seen) > 1
    world.refresh_from_db()
    assert world.turn == 0 and world.updating_since is None and "relief_log" not in world.ext
    assert m.Island.objects.get(pk=islands[1].id).economy == before
    assert not Backup.objects.exists() and not TurnLog.objects.filter(turn__gt=0).exists()
    [mail] = mailoutbox
    assert "ターン更新に失敗しました" in mail.subject


@pytest.mark.parametrize("args, code", [((), 4), (("--no-relief",), None)])
def test_a_mail_that_cannot_be_sent_does_not_hide_why_the_turn_stopped(
    world, islands, trip, no_mail, args, code
):
    """メールの例外にすり替わると、終わりの番号が 1 になり、台本は毎分 9 回ずつ計算し続ける。"""
    trip("records", islands[1].id, rest=True)
    with pytest.raises(CommandError if code else IndexError) as e:
        call_command("run_turn", "--force", *args, stdout=StringIO())
    assert getattr(e.value, "returncode", None) == code
    assert no_mail == ["ターン更新に失敗しました"]
    world.refresh_from_db()
    assert world.turn == 0 and world.updating_since is None


@pytest.mark.parametrize("off", ["command", "config"])
def test_without_the_guard_the_first_error_stops_the_turn(
    world, islands, trip, seen, monkeypatch, off
):
    trip("market", islands[1].id)
    if off == "config":
        monkeypatch.setitem(get_game().config.get("turn.relief"), "enabled", False)
    with pytest.raises(IndexError):
        call_command("run_turn", "--force", *(["--no-relief"] if off == "command" else []))
    assert len(seen) == 1 and m.World.objects.get().turn == 0


def test_the_guard_is_on_by_default():
    assert get_game().config.get("turn.relief") == {
        "enabled": True,
        "max_tries": 9,
        "max_minutes": 20,
        "max_islands": 3,
    }


# --- 命令 run_turn と管理画面 -------------------------------------------------------------------


def test_the_command_ends_with_3_when_something_was_left_out(world, islands, trip):
    """公開サーバーの台本 hakoniwa-run-turn が、終わりの番号と最後の行を見る。"""
    trip("market", islands[1].id)
    out = StringIO()
    with pytest.raises(SystemExit) as e:
        call_command("run_turn", "--force", stdout=out)
    assert e.value.code == 3
    first, last = out.getvalue().splitlines()
    assert first.startswith("ターン 1 に進めました（")
    assert last.startswith("ターン 1 を、つまずいた所を外して進めました。ひと月休んだ国: ")


@pytest.mark.parametrize("action,turns", [("advance_turn", 1), ("advance_turns", 10)])
def test_the_admin_page_says_what_was_left_out(admin_client, world, islands, trip, action, turns):
    trip("market", islands[1].id)
    res = admin_client.post(
        "/admin/world/world/", {"action": action, "_selected_action": [world.pk]}, follow=True
    )
    told = [str(x) for x in res.context["messages"] if x.level_tag == "warning"]
    assert len(told) == turns and all("ひと月休んだ国" in text for text in told)


def test_the_admin_page_says_that_the_turn_did_not_pass(admin_client, world, islands, trip):
    trip("records", islands[1].id, rest=True)
    res = admin_client.post(
        "/admin/world/world/",
        {"action": "advance_turn", "_selected_action": [world.pk]},
        follow=True,
    )
    [told] = [str(x) for x in res.context["messages"]]
    assert "計算しても通りませんでした" in told


# --- 回数と時間の限り ---------------------------------------------------------------------------


def test_tries_are_limited_by_count_and_by_time(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    config = get_game().config  # 9 回・20 分
    clock = relief.Clock(config, started=1000.0)
    clock.begin()
    now[0] += 10
    assert clock.tries_left() == 8  # 時間は足りる。回数の残りが 8
    clock.begin()
    now[0] += 300
    assert clock.tries_left() == 2  # 残り 890 秒に、300 秒の計算が 2 回入る
    clock.begin()
    now[0] += 10
    assert clock.tries_left() == 2  # 次も、一番長かった計算と同じだけかかるとみる
    now[0] += 1000
    assert clock.tries_left() == 0


# --- 保存できない値 -----------------------------------------------------------------------------

MODELS = [
    m.World,
    m.Island,
    m.Tile,
    m.Facility,
    m.Stock,
    m.StatRecord,
    em.Account,
    em.Bond,
    em.Loan,
    em.JournalEntry,
    em.Trade,
    em.MarketRecord,
    em.FacilityBook,
    Order,
    TurnLog,
]
# 計算では大きくならない整数の列（どの表にもある turn はターンの番号）。ここに書くか、
# hakoniwa_core/state/widths.py の WIDTHS に書く
FIXED = {
    ("World", "seed"),
    ("Island", "wx"),
    ("Island", "wy"),
    ("Island", "size"),
    ("Island", "capital_x"),
    ("Island", "capital_y"),
    ("Tile", "x"),
    ("Tile", "y"),
    ("Facility", "x"),
    ("Facility", "y"),
    ("Order", "seq"),
    ("Order", "executed_turn"),
}


def test_every_integer_column_has_its_width():
    """計算が書く整数の列を足したら、幅の表にも足す。"""
    found, limits = set(), {}
    for model in MODELS:
        for f in model._meta.concrete_fields:
            if not isinstance(f, models.IntegerField) or f.primary_key or f.name == "turn":
                continue
            found.add((model.__name__, f.name))
            low, high = BaseDatabaseOperations.integer_field_ranges[f.get_internal_type()]
            limits[model.__name__, f.name] = high
            assert low in (-high - 1, 0), f
    listed = {(table, name): n for table, row in widths.WIDTHS.items() for name, n in row.items()}
    assert found - set(listed) == FIXED
    assert listed == {key: limits[key] for key in listed}


def calculated(world):
    """1 ターン計算した世界（記録もログも入っている。保存はしていない）。"""
    state = services._migrate(WorldRepository(world).load())
    get_game().engine.run_turn(state)
    return state


def write_nan(island, column: str) -> None:
    """JSON の列 column に書く値のどこかを NaN にする。"""
    table, name = column.split(".")
    if table == "Island":
        value = getattr(island, name)
        if name == "resources":
            value.append(math.nan)
        elif name in ("economy", "policy"):
            field = next(k for k, v in vars(value).items() if isinstance(v, int | float))
            setattr(value, field, math.nan)
        else:
            value["x"] = {"y": [math.nan]}
        return
    rows = {
        "Tile": island.tiles,
        "Facility": island.facilities,
        "Order": island.orders,
        "TurnLog": island.log,
        "MarketRecord": island.markets,
        "FacilityBook": island.books,
    }[table]
    getattr(rows[-1], name)["x"] = math.nan


def test_every_json_column_is_checked_before_saving(world, islands):
    """JSON の列を足したら、保存する前の見張りにも足す。見張りは、どの列でも NaN を見つける。"""
    Order.objects.create(island=islands[1], seq=1, kind="rename_island", payload={"name": ""})
    columns = {
        f"{model.__name__}.{f.name}"
        for model in MODELS
        for f in model._meta.concrete_fields
        if isinstance(f, models.JSONField)
    }
    # 命令の中身は書き戻さない。パックの版は計算の外。world.ext は世界の値として見る
    columns -= {"Order.payload", "World.packs", "World.ext"}
    state = calculated(world)
    checked = [name for name, _ in relief._json_columns(state.islands[islands[1].id])]
    assert sorted(checked) == sorted(columns)
    assert relief.unsavable(state) == []
    for column in sorted(columns):
        state = calculated(world)
        write_nan(state.islands[islands[1].id], column)
        [fault] = relief.unsavable(state)
        assert (fault.stage, fault.island, fault.where) == ("records", islands[1].id, column)
        assert fault.suspects == (islands[1].id,)


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan, {1, 2}, object()])
def test_values_a_json_column_cannot_hold_are_found_in_world_ext(world, value):
    state = calculated(world)
    state.ext["trade"]["x"] = [value]
    [fault] = relief.unsavable(state)
    assert (fault.stage, fault.island, fault.where) == ("trade_check", None, "world.ext")


def test_statistics_may_be_infinite_but_not_nan(world, islands):
    """収入が 0 の国の国債の重さは、ふだんでも無限大になる（ネオンの見直し #9985 の 2）。"""
    [value] = [
        (model.__name__, f.name)
        for model in MODELS
        for f in model._meta.concrete_fields
        if isinstance(f, models.FloatField | models.DecimalField)
    ]
    assert value == ("StatRecord", "value")
    state = calculated(world)
    island = state.islands[islands[1].id]
    island.stats["bonds.burden"] = math.inf
    assert relief.unsavable(state) == []
    row = m.StatRecord.objects.create(
        island_id=island.id, turn=1, name="bonds.burden", value=math.inf
    )
    row.refresh_from_db()
    assert row.value == math.inf
    island.stats["gdp"] = math.nan
    [fault] = relief.unsavable(state)
    assert (fault.stage, fault.island, fault.where) == ("records", island.id, "stats")
    assert "gdp" in fault.text


@pytest.mark.parametrize(
    "write,where,text",
    [
        (lambda island: island.ext.update(x=math.nan), "Island.ext", "nan"),
        (lambda island: island.stats.update(x=math.nan), "stats", "統計 x が NaN"),
        (lambda island: setattr(island.tiles[0], "pollution", 2**40), "records", "pollution が"),
    ],
    ids=["json", "stat", "integer"],
)
def test_a_value_that_cannot_be_saved_does_not_stop_the_turn(
    world, islands, poison, write, where, text, settings, mailoutbox
):
    """書き戻しで落ちる前に見つけて、その国の帳簿の確かめで落ちたのと同じ手で計算し直す。"""
    settings.ADMINS = [("管理者", "admin@example.com")]
    sick = islands[1].id
    poison("events", sick, write)
    assert run_turn(force=True).ran
    world.refresh_from_db()
    [record] = world.ext["relief_log"]
    assert world.turn == 1 and record["resting"] == [sick]
    [fault] = record["faults"]
    assert (fault["stage"], fault["island"]) == ("records", sick) and where in fault["where"]
    assert "保存できない" in mailoutbox[0].body and text in mailoutbox[0].body
