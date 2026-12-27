"""ターン更新の実行、バックアップ、巻き戻し。"""

from __future__ import annotations

import gzip
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.mail import mail_admins
from django.db import connection, transaction
from django.utils import timezone

from hakoniwa_core import i18n as core_i18n
from hakoniwa_core import ledger
from hakoniwa_core.economy import experience
from hakoniwa_core.economy.start import start_economy
from hakoniwa_core.founding import refound
from hakoniwa_core.modules.trade import check as trade_check
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.units import to_milli
from server.game import get_game
from server.orders.models import Order, OrderQueueLock
from server.turns import relief as rescue
from server.turns.models import Backup, TurnLog
from server.world import models as m
from server.world.bulk import update_rows
from server.world.repository import (
    ORDER_FIELDS,
    WorldRepository,
    delete_records_after,
    order_row,
    replace_island_contents,
)

logger = logging.getLogger(__name__)


class TurnError(Exception):
    pass


@dataclass
class TurnResult:
    ran: bool
    message: str
    turn: int
    seconds: float = 0.0
    relief: str = ""  # 守り（GT-54）を使って進めたなら、外した所とつまずき（1 行）


def get_world() -> m.World:
    world = m.World.objects.order_by("id").first()
    if world is None:
        raise TurnError(
            "世界がまだありません（manage.py create_sample_world などで作ってください）"
        )
    return world


# 更新中の印を立てた直後から、更新が行の鎖を取るまでの間（別の更新が割り込んで見るかもしれない）
LOCK_GRACE = timedelta(minutes=2)


def update_is_stale(world: m.World, now: datetime | None = None) -> bool:
    """更新中の印が、強制終了などで残ったままの古いものか。

    更新の本体は世界と各島の命令の鎖を取ったまま走る。更新や巻き戻しは世界の鎖、命令の編集は
    自分の島の命令の鎖を取ってから印を調べる。鎖を使えない DB（SQLite）では見分けられないので、
    HAKONIWA_UPDATE_STALE_MINUTES より古い印を残りものとみなす。ターンの計算がそれより長くかかる
    世界では、その分だけ大きくする。
    """
    since = world.updating_since
    if since is None:
        return False
    limit = (
        LOCK_GRACE
        if connection.features.has_select_for_update
        else timedelta(minutes=settings.HAKONIWA_UPDATE_STALE_MINUTES)
    )
    return (now or timezone.now()) - since > limit


def order_write_blocked(island: m.Island) -> bool:
    """書き換えのトランザクション内で、対象の島の命令の鎖だけを待たずに取る。"""
    if connection.features.has_select_for_update_skip_locked:
        # 鎖の行がない島（信号を通らずに作られた場合）は作る。ないと命令がずっと断られる
        OrderQueueLock.objects.get_or_create(island_id=island.pk)
        locked = list(
            OrderQueueLock.objects.select_for_update(skip_locked=True)
            .filter(pk=island.pk)
            .values_list("pk", flat=True)
        )
        if not locked:  # 更新・巻き戻し、または同じ島の別の編集
            return True
    world = m.World.objects.only("updating_since").get(pk=island.world_id)
    return world.updating_since is not None and not update_is_stale(world)


def _lock_order_queues(world: m.World) -> None:
    """世界の鎖を取った後、進行中の編集を待ち、命令を読む前に各島の命令の鎖を取る。"""
    if connection.features.has_select_for_update:
        list(
            OrderQueueLock.objects.filter(island_id__in=world.islands.values("pk"))
            .order_by("pk")
            .select_for_update()
            .values_list("pk", flat=True)
        )


def run_turn(force: bool = False, now: datetime | None = None, guarded: bool = True) -> TurnResult:
    """次の更新時刻になっていれば1ターン進める。なっていなければ何もしない。

    短い間隔で何度呼んでも二重に進まない。force=True なら時刻と一時停止を無視する。計算がつまずい
    たら、そこを外して計算し直す（GT-54。turn.relief.enabled）。guarded=False なら計算し直さず、
    最初の例外で止まる。
    """
    # ターン処理の中で計算側が組み立てる文言は、既定の言語で出す
    core_i18n.set_language(settings.LANGUAGE_CODE)
    game = get_game()

    # 1. 更新中の印を立てる（同時に2つ走らないように）
    cleared: str | None = None
    with transaction.atomic():
        world = m.World.objects.select_for_update().get(pk=get_world().pk)
        started_at = now if now is not None else timezone.now()
        if world.updating_since is not None and update_is_stale(world, started_at):
            # 外すのはその場で保存する（一時停止中などで更新を始めずに戻っても、印を残さない）
            logger.warning("更新中の印が残っていたので外します（%s から）", world.updating_since)
            cleared = f"{world.updating_since} に始まった更新が終わらないまま止まっていました"
            world.updating_since = None
            world.save(update_fields=["updating_since"])
        result = _begin_update(world, force, started_at)
    if cleared:  # メールは保存の後に。送れなくても更新は止めない
        try:
            mail_admins(
                "更新中の印が残っていたので外しました",
                f"{cleared}（強制終了など）。ターン {world.turn} から更新をやり直します。",
            )
        except Exception:
            logger.exception("更新中の印を外したことのメールを送れませんでした")
    if result is not None:
        return result
    guarded = guarded and game.config.get("turn.relief.enabled")
    return _run_update(world, game, started_at, orders_until=now, guarded=guarded)


def _begin_update(world: m.World, force: bool, now: datetime) -> TurnResult | None:
    """更新を始めてよければ印を立てて None。だめなら、そのわけの結果。"""
    if world.updating_since is not None and not force:
        return TurnResult(False, f"更新中です（{world.updating_since} から）", world.turn)
    if world.paused and not force:
        return TurnResult(False, "更新は一時停止中です", world.turn)
    if not force and world.next_turn_at is not None and now < world.next_turn_at:
        return TurnResult(False, f"次の更新は {world.next_turn_at} です", world.turn)
    world.updating_since = now
    world.save(update_fields=["updating_since"])
    return None


def _run_update(
    world: m.World, game, started_at: datetime, *, orders_until: datetime | None, guarded: bool
) -> TurnResult:
    started = time.monotonic()
    report = None
    try:
        # 2. 読み込み → バックアップ → 計算 → 書き戻しを1つのトランザクションで行う。
        #    途中で失敗したら何も書かれず、ターンも進まない。
        with transaction.atomic():
            world = m.World.objects.select_for_update().get(pk=world.pk)
            if world.updating_since != started_at:
                # 古い印とみなされて外され、別の更新が印を取り直した。その更新に任せる
                text = "別の更新が始まっていたので、この更新はやめました"
                return TurnResult(False, text, world.turn)
            _lock_order_queues(world)
            # 更新に先立って受け付けた編集は、鎖を待つ間に保存されたものもこのターンで読む。
            cutoff = orders_until if orders_until is not None else timezone.now()
            repo = WorldRepository(world)
            state = repo.load(orders_until=cutoff)
            _check_defs_cover(state)
            backup = _make_backup(world, state)
            _migrate(state)
            if guarded:
                # 1 回目は今読んだ世界、2 回目からはバックアップから作った世界で計算する。読んだ
                # 世界は、渡したら手放す（途中まで動いた世界を、計算し直す間も持ち続けないように）
                first = [state]
                del state

                def make() -> WorldState:
                    return first.pop() if first else _migrate(load_backup(backup))

                state, timing, report = rescue.advance(game.engine, make, started)
            else:
                timing = game.engine.run_turn(state)
            logger.info("ターン %s の段ごとの時間（秒）: %s", timing.turn, timing.seconds)
            repo.save(state)
            world.packs = game.defs.pack_versions()
            world.next_turn_at = _next_turn_time(world.next_turn_at, started_at)
            world.updating_since = None
            world.save(update_fields=["packs", "next_turn_at", "updating_since"])
    except Exception as e:
        m.World.objects.filter(pk=world.pk, updating_since=started_at).update(updating_since=None)
        logger.exception("ターン更新に失敗しました")
        mail_admins("ターン更新に失敗しました", f"ターン {world.turn} → {world.turn + 1}: {e!r}")
        raise
    if report is not None:  # メールは保存の後に。送れなくても、進めたことは変わらない
        try:
            mail_admins(report.title, "\n".join([report.line, "", *report.faults]))
        except Exception:
            logger.exception("つまずいた所を外して進めたことのメールを送れませんでした")
    seconds = time.monotonic() - started
    message = f"ターン {state.turn} に進めました"
    return TurnResult(True, message, state.turn, seconds, "" if report is None else report.line)


def _next_turn_time(previous: datetime | None, now: datetime) -> datetime:
    interval = timedelta(minutes=get_game().config.get("turn.interval_minutes"))
    candidate = (previous or now) + interval
    return candidate if candidate > now else now + interval


def _check_defs_cover(state: WorldState) -> None:
    """保存されている名前が、今の定義データに残っているか。

    パックの版が変わって定義が消えたのに移し替えがない場合は、更新を止める。
    """
    defs = get_game().defs
    missing: set[str] = set()
    for island in state.islands.values():
        missing.update(f"地形 {t.terrain}" for t in island.tiles if t.terrain not in defs.terrain)
        missing.update(f"命令 {o.kind}" for o in island.orders if o.kind not in defs.orders)
        for f in island.facilities:
            if f.kind not in defs.facilities:
                missing.add(f"施設 {f.kind}")
            elif f.recipe not in defs.facilities[f.kind]["recipes"]:
                missing.add(f"施設 {f.kind} の作り方 {f.recipe}")
            missing.update(f"財 {g}" for g in f.stock if g not in defs.goods)
        missing.update(f"財 {g}" for g in island.warehouse if g not in defs.goods)
    if missing:
        raise TurnError("定義データから消えたものがあります: " + "、".join(sorted(missing)))


def _migrate(state: WorldState) -> WorldState:
    """計算の前に、世界の移し替えをする（その世界をそのまま返す）。バックアップの後に行う。"""
    _start_economies(state)
    _fill_experience_start(state)
    return state


def _start_economies(state: WorldState) -> None:
    """フェーズ1のままの島（お金の経済がまだない島）に、お金と経済を始める（世界の移し替え）。

    今の人口と施設から額を決め、施設の会計の形は経済体制の既定にする。バックアップの後に
    行うので、このターンより前に巻き戻せばフェーズ1の島に戻り、次の更新でもう一度移し替える。
    """
    game = get_game()
    for island_id in state.island_ids():
        island = state.islands[island_id]
        if not island.has_economy:
            start_economy(island, game.defs, game.config, state.turn, migrated=True)
            logger.info("島 %s にお金と経済を始めました", island_id)


def _fill_experience_start(state: WorldState) -> None:
    """建国のときの経験の残り（experience.START。FM-81）の印のない島（前からの島）に、統計の記録から
    求めて置く（世界の移し替え）。称号と世界の順位は、経験の累積からこれを引いた、建国の後に積んだ経験で
    比べる。建国のときの経験があったかとその後の減りは、島の経験の累積の記録（experience.<産業>）の
    最初の値と、年の終わりの記録ごとの 1 年の伸びから決める（experience.start_from_history）。

    バックアップの後に行うので、印を置く前のターンへ巻き戻しても、次の更新でもう一度置く。"""
    missing = [i for i in state.island_ids() if experience.START not in state.islands[i].ext]
    if not missing:
        return
    config = get_game().config
    wanted = {
        f"experience.{name}"
        for i in missing
        for name in state.islands[i].ext.get(experience.KEY, {})
    }
    series: dict[int, dict[str, list[tuple[int, int]]]] = {}
    firsts: dict[int, int] = {}
    if wanted:
        # 島の最初の記録のターンは、今は持っていない産業（累積が消えた産業）も含めた経験の記録
        # すべてから取る（今の産業の記録だけで見ると、消えた産業の分だけ最初の記録を見落とす。
        # コデックスの見直し）。順位の記録 experience_rank. は頭が違うので入らない
        records = (
            m.StatRecord.objects.filter(island_id__in=missing, name__startswith="experience.")
            .order_by("island_id", "turn")
            .values_list("island_id", "turn", "name", "value")
        )
        for island_id, turn, name, value in records.iterator():
            firsts.setdefault(island_id, turn)
            if name in wanted:
                rows = series.setdefault(island_id, {}).setdefault(name.split(".", 1)[1], [])
                rows.append((turn, to_milli(value)))
    for island_id in missing:
        island = state.islands[island_id]
        found = series.get(island_id, {})
        begun = {}
        for industry, (total, _) in sorted(island.ext.get(experience.KEY, {}).items()):
            left = experience.start_from_history(
                found.get(industry, []), firsts.get(island_id), total, config
            )
            if left > 0:
                begun[industry] = left
        island.ext[experience.START] = begun
        logger.info("島 %s に建国のときの経験の残りを置きました: %s", island_id, begun)


# --- バックアップと巻き戻し ---------------------------------------------------


def _make_backup(world: m.World, state: WorldState) -> Backup:
    # 圧縮の強さは 6（既定の 9 より1割ほど大きくなるが、時間は4分の1ほど。W-35）
    data = gzip.compress(
        json.dumps(world_to_dict(state), ensure_ascii=False).encode(), compresslevel=6
    )
    backup = Backup.objects.create(world=world, turn=state.turn, data=data)
    keep = get_game().config.get("backups.keep")
    old = (
        Backup.objects.filter(world=world)
        .order_by("-turn", "-id")
        .values_list("id", flat=True)[keep:]
    )
    Backup.objects.filter(id__in=list(old)).delete()
    return backup


def load_backup(backup: Backup) -> WorldState:
    return world_from_dict(json.loads(gzip.decompress(bytes(backup.data))))


@transaction.atomic
def rollback(to_turn: int) -> WorldState:
    """ターン to_turn の更新前の状態に戻す。

    世界全体を同じ時点にそろえる。バックアップの後に建国した島は消さずに、建国したときの姿に戻して
    ターン to_turn に建国したことにする（ほかの島とのお金や荷のやり取りは、相手の島が戻ると消える
    ので、その島にだけ残すと帳簿が合わなくなる）。戻した先より後の更新で実行した命令は待ちに戻し、
    後から届いた命令も残す。書く前に帳簿と島をまたぐお金・荷を確かめ、合わなければ何も変えずに
    TurnError。
    """
    world = m.World.objects.select_for_update().get(pk=get_world().pk)
    if world.updating_since is not None and not update_is_stale(world):
        raise TurnError("更新中は巻き戻せません")
    backup = Backup.objects.filter(world=world, turn=to_turn).order_by("-id").first()
    if backup is None:
        turns = list(Backup.objects.filter(world=world).values_list("turn", flat=True))
        raise TurnError(f"ターン {to_turn} のバックアップがありません（あるもの: {turns}）")
    _lock_order_queues(world)
    state = load_backup(backup)

    existing = set(m.Island.objects.filter(world=world).values_list("id", flat=True))
    islands = {i.id: i for i in state.islands.values() if i.id in existing}
    later = _founding_states(world, backup, sorted(existing - set(islands)))
    founded: dict[int, int] = {}  # 後から建国した島 → 建国のログと統計を書いたターン
    for island in later.values():
        refound(island, to_turn, get_game().defs)
        founded[island.id] = island.ext.get("founded_turn", to_turn)
        island.ext["founded_turn"] = min(founded[island.id], to_turn)
    state.islands = {**islands, **later}
    problems = _world_problems(state)
    if problems:
        shown = " / ".join(problems[:5])
        more = f"（ほかに {len(problems) - 5} 件）" if len(problems) > 5 else ""
        raise TurnError(f"戻した世界の帳簿が合わないので、巻き戻しませんでした: {shown}{more}")

    replace_island_contents([state.islands[i] for i in state.island_ids()])
    order_ids = set(Order.objects.filter(island__world=world).values_list("id", flat=True))
    update_rows(
        Order,
        [order_row(o) for i in state.islands.values() for o in i.orders if o.id in order_ids],
        ORDER_FIELDS,
    )
    Order.objects.filter(island__world=world, executed_turn__gt=to_turn).update(
        status="pending", reason="", reason_args={}, executed_turn=None
    )
    for island_id, turn in founded.items():
        # 建国のときのログと統計を、建国したことにしたターンに移す（後の記録は下で消える）
        if turn > to_turn:
            TurnLog.objects.filter(island_id=island_id, turn=turn).update(turn=to_turn)
            m.StatRecord.objects.filter(island_id=island_id, turn=turn).update(turn=to_turn)
    TurnLog.objects.filter(island__world=world, turn__gt=to_turn).delete()
    from server.hall.models import Statement

    Statement.objects.filter(world=world, turn__gt=to_turn).update(turn=to_turn)
    # 国のページの記録（元号・一言）は世界の写しに入っていないので、戻した時点にそろえる（W-93）:
    # 戻した先より後に始まる元号は消し、一言のターンは戻した先に寄せる（会議場の発言と同じ扱い）
    from server.country.models import Note, Profile

    Note.objects.filter(world=world, turn__gt=to_turn).update(turn=to_turn)
    for profile in Profile.objects.filter(island__world=world):
        eras = [e for e in profile.eras if e["start_turn"] <= to_turn]
        if eras != profile.eras:
            profile.eras = eras
            profile.save(update_fields=["eras"])
    m.StatRecord.objects.filter(island__world=world, turn__gt=to_turn).delete()
    delete_records_after(world, to_turn)
    Backup.objects.filter(world=world, turn__gt=to_turn).delete()
    world.turn = state.turn
    world.ext = state.ext
    world.save(update_fields=["turn", "ext"])
    return state


def _founding_states(world: m.World, backup: Backup, ids: list[int]) -> dict[int, IslandState]:
    """バックアップ backup の後に建国した島の、建国したときの姿（島の番号 → 状態）。

    その島が入ったいちばん古いバックアップ（建国の後の最初の更新の前）から取る。まだ一度も更新して
    いない島は、今の姿が建国したときの姿。
    """
    found: dict[int, IslandState] = {}
    if not ids:
        return found
    # 建国したターンより前のバックアップには入っていないので読まない
    founded = [
        (ext or {}).get("founded_turn", 0)
        for ext in m.Island.objects.filter(id__in=ids).values_list("ext", flat=True)
    ]
    first = max(backup.turn, min(founded))
    later = Backup.objects.filter(world=world, turn__gte=first).exclude(pk=backup.pk)
    for b in later.order_by("turn", "id"):
        state = load_backup(b)
        for island_id in ids:
            if island_id not in found and island_id in state.islands:
                found[island_id] = state.islands[island_id]
        if len(found) == len(ids):
            return found
    current = WorldRepository(world).load()
    for island_id in ids:
        if island_id not in found:
            found[island_id] = current.islands[island_id]
    return found


def _world_problems(state: WorldState) -> list[str]:
    """世界の確かめ: 島ごとの帳簿（持ち物ごとの合計が 0、預金と国庫がマイナスでない）と、島をまたぐ
    お金（外貨・外国の国債・融通）と運ぶ途中の荷。"""
    kinds = get_game().defs.journal_kinds()
    problems = []
    for island_id in state.island_ids():
        island = state.islands[island_id]
        problems += [f"島 {island_id}: {p}" for p in ledger.check(island, island.accounts, kinds)]
    return problems + trade_check(state)
