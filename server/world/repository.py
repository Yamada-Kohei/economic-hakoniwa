"""DB とコアの状態（hakoniwa_core.state）の変換。

ターン更新では load() で世界全体をメモリに読み込み、コアで計算し、
save() で変わったものだけを書き戻す。トランザクションは呼ぶ側が張る。

在庫（倉庫と施設の手持ち）と、お金の勘定・国債・融資は毎ターンほとんど変わるので、島ごとに消して
書き直す。仕訳・約定・市場の記録・施設の帳簿はターンごとに足し、残す期間を過ぎた行を消す。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, is_dataclass
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db.models import Q

from hakoniwa_core.modules.records import opening_stats
from hakoniwa_core.state import (
    Bond,
    EconomyState,
    Facility,
    IslandState,
    Loan,
    OrderState,
    Policy,
    Tile,
    WorldState,
)
from hakoniwa_core.state.serialize import build
from hakoniwa_core.trade import KEY, caretaker
from server.economy import models as em
from server.game import get_game
from server.orders.models import Order
from server.turns.models import TurnLog
from server.world import models as m
from server.world.bulk import insert_rows, update_rows

BATCH = 2000

ISLAND_FIELDS = [
    "name",
    "wx",
    "wy",
    "capital_x",
    "capital_y",
    "resources",
    "regime",
    "names",
    "economy",
    "policy",
    "ext",
]
TILE_FIELDS = ["terrain", "population", "zone", "infra", "pollution", "ext"]
FACILITY_FIELDS = [
    "kind",
    "x",
    "y",
    "recipe",
    "owner",
    "accounting",
    "name",
    "built",
    "progress",
    "workers",
    "operating_rate",
    "priority",
    "status",
    "economy",
    "ext",
]
ORDER_FIELDS = ["status", "reason", "reason_args", "executed_turn"]


class WorldRepository:
    def __init__(self, world: m.World):
        self.world = world
        # 読み込んだときの値。save() で変わったものだけを書くために覚えておく。
        self._tiles: dict[tuple[int, int, int], tuple[int, tuple[Any, ...]]] = {}
        self._islands: dict[int, tuple[Any, ...]] = {}
        self._facilities: dict[tuple[int, int], tuple[int, tuple[Any, ...]]] = {}
        self._orders: dict[int, tuple[Any, ...]] = {}

    # --- 読み込み ------------------------------------------------------------

    def load(self, orders_until: datetime | None = None) -> WorldState:
        """世界全体を読み込む。orders_until より後に届いた命令は次のターンに回す。"""
        islands: dict[int, IslandState] = {}
        for row in self.world.islands.order_by("id"):
            islands[row.id] = island_from_row(row)
            self._islands[row.id] = _values(islands[row.id], ISLAND_FIELDS)

        tiles = m.Tile.objects.filter(island__world=self.world).values_list(
            "id", "island_id", "x", "y", *TILE_FIELDS
        )
        for pk, island_id, x, y, *rest in tiles.iterator(chunk_size=BATCH):
            island = islands[island_id]
            tile = Tile(x, y, **dict(zip(TILE_FIELDS, rest, strict=True)))
            island.tiles[y * island.size + x] = tile
            self._tiles[(island_id, x, y)] = (pk, _values(tile, TILE_FIELDS))

        by_pk: dict[int, Facility] = {}
        rows = m.Facility.objects.filter(island__world=self.world).order_by("island_id", "number")
        for row in rows.iterator(chunk_size=BATCH):
            f = facility_from_row(row)
            islands[row.island_id].facilities.append(f)
            by_pk[row.pk] = f
            self._facilities[(row.island_id, row.number)] = (row.pk, _values(f, FACILITY_FIELDS))

        stocks = m.Stock.objects.filter(island__world=self.world).order_by(
            "island_id", "facility_id", "good", "made_turn", "id"
        )
        for island_id, facility_id, good, made, qty in stocks.values_list(
            "island_id", "facility_id", "good", "made_turn", "quantity"
        ).iterator(chunk_size=BATCH):
            if facility_id is None:
                islands[island_id].warehouse.setdefault(good, []).append([made, qty])
            else:
                by_pk[facility_id].stock.setdefault(good, []).append([made, qty])

        load_money(islands, em.Account.objects.filter(island__world=self.world))
        bonds = em.Bond.objects.filter(island__world=self.world).order_by("island_id", "number")
        for b in bonds:
            islands[b.island_id].bonds.append(bond_from_row(b))
        loans = em.Loan.objects.filter(island__world=self.world).order_by("island_id", "number")
        for row in loans:
            islands[row.island_id].loans.append(loan_from_row(row))

        orders = Order.objects.filter(island__world=self.world, status="pending")
        if orders_until is not None:
            orders = orders.filter(created_at__lte=orders_until)
        for o in orders.order_by("island_id", "seq", "id"):
            state = order_from_row(o)
            islands[o.island_id].orders.append(state)
            self._orders[o.id] = _values(state, ORDER_FIELDS)

        for island in islands.values():
            if any(t is None for t in island.tiles):
                raise ValueError(f"島 {island.id} のマスがそろっていません")

        return WorldState(
            turn=self.world.turn, seed=self.world.seed, islands=islands, ext=self.world.ext
        )

    # --- 書き戻し ------------------------------------------------------------

    def save(self, state: WorldState) -> None:
        """変わったものだけを書き戻し、ターンログと統計を足す。"""
        islands = list(state.islands.values())
        update_rows(
            m.Island,
            [
                island_row(i)
                for i in islands
                if _values(i, ISLAND_FIELDS) != self._islands.get(i.id)
            ],
            ISLAND_FIELDS,
        )

        changed_tiles = []
        for island in islands:
            for tile in island.tiles:
                pk, before = self._tiles[(island.id, tile.x, tile.y)]
                if _values(tile, TILE_FIELDS) != before:
                    changed_tiles.append(tile_row(tile, pk=pk))
        update_rows(m.Tile, changed_tiles, TILE_FIELDS)

        self._save_facilities(islands)
        write_stocks(islands, replace=True)
        write_money(islands, replace=True)
        write_records(islands, state.turn)
        write_bloc_records(self.world, state)

        changed_orders = [
            order_row(o)
            for island in islands
            for o in island.orders
            if _values(o, ORDER_FIELDS) != self._orders.get(o.id)
        ]
        update_rows(Order, changed_orders, ORDER_FIELDS)

        insert_rows(
            TurnLog,
            ["island_id", "turn", "kind", "args"],
            ((island.id, state.turn, e.kind, e.args) for island in islands for e in island.log),
        )
        insert_rows(
            m.StatRecord,
            ["island_id", "turn", "name", "value"],
            (
                (island.id, state.turn, name, value)
                for island in islands
                for name, value in sorted(island.stats.items())
            ),
        )

        self.world.turn = state.turn
        self.world.ext = state.ext
        self.world.save(update_fields=["turn", "ext"])

    def _save_facilities(self, islands: list[IslandState]) -> None:
        seen = set()
        changed, created = [], []
        for island in islands:
            for f in island.facilities:
                key = (island.id, f.id)
                seen.add(key)
                if key not in self._facilities:
                    created.append(facility_row(island.id, f))
                    continue
                pk, before = self._facilities[key]
                if _values(f, FACILITY_FIELDS) != before:
                    changed.append(facility_row(island.id, f, pk=pk))
        removed = [pk for key, (pk, _) in self._facilities.items() if key not in seen]
        # 取り壊したマスに同じターンで建てることもあるので、消す → 書き換え → 作るの順にする
        m.Facility.objects.filter(pk__in=removed).delete()
        update_rows(m.Facility, changed, FACILITY_FIELDS)
        m.Facility.objects.bulk_create(created, batch_size=BATCH)


# --- 行とコアの状態の変換 -------------------------------------------------------


def unattended(owner_id: int | None) -> bool:
    """持ち主のいない島に印 ext["unattended"] を付けるか（FX-100）。一人用は持ち主のいない島を
    NPC ユーザーが動かすので、設定 HAKONIWA_CARETAKER_UNOWNED を切にして付けない。貿易の画面が
    代表を引き継げるか（FX-13）を出すときも、これで見る（島を読むときと同じ見方にするため）。"""
    return owner_id is None and settings.HAKONIWA_CARETAKER_UNOWNED


def island_from_row(row: m.Island) -> IslandState:
    """島の行から、マス・施設・在庫・お金を除いた島の状態を作る（それぞれ別に読む）。

    休止中の印（管理画面で付ける）は ext["inactive"] に写す（貿易圏の代表の引き継ぎで使う。
    フェーズ3-1）。持ち主のいない島には ext["unattended"] を付ける（留守を預かる政府が契約の
    申し込みに返事をする。FX-100。切り替え trade.bloc_take_over_unowned が入なら、貿易圏の代表の
    引き継ぎでも使う。FX-13。付けるかは unattended）。どちらかの印がある国の通貨で借りた中央銀行の
    融通は、ほかの外貨でも返せる（FX-104）。
    """
    ext = dict(row.ext or {})
    if row.inactive:
        ext["inactive"] = True
    else:
        ext.pop("inactive", None)
    if unattended(row.owner_id):
        ext[caretaker.UNATTENDED] = True
    else:
        ext.pop(caretaker.UNATTENDED, None)
    return IslandState(
        id=row.id,
        name=row.name,
        wx=row.wx,
        wy=row.wy,
        size=row.size,
        tiles=[None] * (row.size * row.size),  # type: ignore[list-item]
        capital_x=row.capital_x,
        capital_y=row.capital_y,
        resources=list(row.resources),
        regime=dict(row.regime),
        names=dict(row.names),
        economy=build(EconomyState, row.economy or {}),
        policy=build(Policy, row.policy or {}),
        ext=ext,
    )


def island_row(island: IslandState) -> m.Island:
    return m.Island(id=island.id, **{name: _plain(getattr(island, name)) for name in ISLAND_FIELDS})


def tile_row(tile: Tile, **extra: Any) -> m.Tile:
    return m.Tile(**extra, **{name: getattr(tile, name) for name in TILE_FIELDS})


def facility_from_row(row: m.Facility) -> Facility:
    return Facility(
        id=row.number, **{name: getattr(row, name) for name in FACILITY_FIELDS}, stock={}
    )


def facility_row(island_id: int, f: Facility, **extra: Any) -> m.Facility:
    values = {name: getattr(f, name) for name in FACILITY_FIELDS}
    return m.Facility(island_id=island_id, number=f.id, **values, **extra)


def order_from_row(o: Order) -> OrderState:
    return OrderState(
        id=o.id,
        seq=o.seq,
        kind=o.kind,
        payload=o.payload,
        status=o.status,
        reason=o.reason or None,
        reason_args=o.reason_args or {},
        executed_turn=o.executed_turn,
    )


def order_row(o: OrderState) -> Order:
    return Order(
        id=o.id,
        status=o.status,
        reason=o.reason or "",
        reason_args=o.reason_args,
        executed_turn=o.executed_turn,
    )


def write_stocks(islands: Iterable[IslandState], replace: bool) -> None:
    """島の倉庫と施設の在庫を書く。replace なら、その島の今の在庫の行を消してから書く。"""
    islands = list(islands)
    ids = [i.id for i in islands]
    if replace:
        m.Stock.objects.filter(island_id__in=ids).delete()
    facility_pk = {
        (island_id, number): pk
        for pk, island_id, number in m.Facility.objects.filter(island_id__in=ids).values_list(
            "id", "island_id", "number"
        )
    }
    rows = []
    for island in islands:
        for good in sorted(island.warehouse):
            for made, qty in island.warehouse[good]:
                rows.append((island.id, None, good, made, qty))
        for f in island.facilities:
            pk = facility_pk[(island.id, f.id)]
            for good in sorted(f.stock):
                for made, qty in f.stock[good]:
                    rows.append((island.id, pk, good, made, qty))
    insert_rows(m.Stock, ["island_id", "facility_id", "good", "made_turn", "quantity"], rows)


def load_money(islands: dict[int, IslandState], accounts) -> None:
    """勘定の残高を島の状態に読み込む。"""
    for island_id, name, balance in accounts.order_by("island_id", "name").values_list(
        "island_id", "name", "balance"
    ):
        islands[island_id].accounts[name] = balance


def write_money(islands: Iterable[IslandState], replace: bool) -> None:
    """島の勘定・国債の銘柄・融資を書く。replace なら、その島の今の行を消してから書く。"""
    islands = list(islands)
    if replace:
        ids = [i.id for i in islands]
        em.Account.objects.filter(island_id__in=ids).delete()
        em.Bond.objects.filter(island_id__in=ids).delete()
        em.Loan.objects.filter(island_id__in=ids).delete()
    insert_rows(
        em.Account,
        ["island_id", "name", "balance"],
        (
            (island.id, name, balance)
            for island in islands
            for name, balance in sorted(island.accounts.items())
        ),
    )
    insert_rows(
        em.Bond,
        ["island_id", "number", "issued", "term", "rate", "face"],
        (
            (island.id, b.id, b.issued, b.term, b.rate, b.face)
            for island in islands
            for b in island.bonds
        ),
    )
    insert_rows(
        em.Loan,
        ["island_id", "number", *LOAN_FIELDS],
        (
            (island.id, x.id, *(getattr(x, name) for name in LOAN_FIELDS))
            for island in islands
            for x in island.loans
        ),
    )


def bond_from_row(row: em.Bond) -> Bond:
    return Bond(id=row.number, issued=row.issued, term=row.term, rate=row.rate, face=row.face)


LOAN_FIELDS = [
    "lender",
    "borrower",
    "purpose",
    "principal",
    "term",
    "start",
    "rate",
    "installment",
    "repay_from",
    "arrears",
]


def loan_from_row(row: em.Loan) -> Loan:
    return Loan(id=row.number, **{name: getattr(row, name) for name in LOAN_FIELDS})


def write_records(islands: Iterable[IslandState], turn: int) -> None:
    """このターンの仕訳・約定・市場の記録・施設の帳簿を足し、残す期間を過ぎた行を消す。"""
    islands = list(islands)
    insert_rows(
        em.JournalEntry,
        ["island_id", "turn", "kind", "debit", "credit", "amount"],
        ((i.id, turn, e.kind, e.debit, e.credit, e.amount) for i in islands for e in i.journal),
    )
    insert_rows(
        em.Trade,
        ["island_id", "turn", "good", "buyer", "seller", "quantity", "amount"],
        (
            (i.id, turn, t.good, t.buyer, t.seller, t.quantity, t.amount)
            for i in islands
            for t in i.trades
        ),
    )
    insert_rows(
        em.MarketRecord,
        [
            "island_id",
            "turn",
            "good",
            "price",
            "volume",
            "demand",
            "supply",
            "kind",
            "buyers",
            "sellers",
            "unmet",
        ],
        (
            (
                i.id,
                turn,
                r.good,
                r.price,
                r.volume,
                r.demand,
                r.supply,
                r.kind,
                r.buyers,
                r.sellers,
                r.unmet,
            )
            for i in islands
            for r in i.markets
        ),
    )
    insert_rows(
        em.FacilityBook,
        ["island_id", "turn", "facility", "items", "deposit", "debt", "inventory"],
        (
            (i.id, turn, b.facility, b.items, b.deposit, b.debt, b.inventory)
            for i in islands
            for b in i.books
        ),
    )
    records = get_game().config.get("records")
    ids = [i.id for i in islands]
    for model, key in (
        (em.JournalEntry, "journal_turns"),
        (em.Trade, "trades_turns"),
        (em.FacilityBook, "books_turns"),
    ):
        model.objects.filter(island_id__in=ids, turn__lte=turn - records[key]).delete()


def write_bloc_records(world: m.World, state: WorldState) -> None:
    """値段のある財だけを圏ごとに記録する。古い行と、書き直すターン以降の行を一緒に消す。"""
    keep = get_game().config.get("trade.history_turns")
    world.bloc_market_records.filter(
        Q(turn__lte=state.turn - keep) | Q(turn__gte=state.turn)
    ).delete()
    insert_rows(
        em.BlocMarketRecord,
        ["world_id", "turn", "bloc", "good", "currency", "price", "volume", "demand", "supply"],
        (
            (
                world.id,
                state.turn,
                bloc["id"],
                good,
                bloc["currency"],
                price,
                bloc.get("volume", {}).get(good, 0),
                bloc.get("demand", {}).get(good, 0),
                bloc.get("supply", {}).get(good, 0),
            )
            for bloc in state.ext.get(KEY, {}).get("blocs", [])
            for good, price in bloc.get("prices", {}).items()
            if price
        ),
    )


def delete_records_after(world: m.World, turn: int) -> None:
    """巻き戻し用: ターン turn より後の、お金と市場の記録を消す。"""
    for model in (em.JournalEntry, em.Trade, em.MarketRecord, em.FacilityBook):
        model.objects.filter(island__world=world, turn__gt=turn).delete()
    world.bloc_market_records.filter(turn__gt=turn).delete()


def create_island(world: m.World, island: IslandState, owner=None) -> m.Island:
    """コアの島の状態から、新しい島を DB に作る（番号は DB が決める）。"""
    values = {name: _plain(getattr(island, name)) for name in ISLAND_FIELDS}
    row = m.Island.objects.create(world=world, owner=owner, size=island.size, **values)
    island.id = row.id
    m.Tile.objects.bulk_create(
        [tile_row(t, island=row, x=t.x, y=t.y) for t in island.tiles], batch_size=BATCH
    )
    m.Facility.objects.bulk_create(
        [facility_row(row.id, f) for f in island.facilities], batch_size=BATCH
    )
    write_stocks([island], replace=False)
    write_money([island], replace=False)
    TurnLog.objects.bulk_create(
        [TurnLog(island=row, turn=world.turn, kind=e.kind, args=e.args) for e in island.log]
    )
    # 最初の更新の前から、島の画面に人口・国の倉庫・国庫が出るように
    m.StatRecord.objects.bulk_create(
        [
            m.StatRecord(island=row, turn=world.turn, name=name, value=value)
            for name, value in sorted(opening_stats(island, get_game().defs).items())
        ]
    )
    return row


def replace_island_contents(islands: list[IslandState]) -> None:
    """巻き戻し用: 島・マス・施設・在庫を、渡した状態で丸ごと書き直す（命令は別に戻す）。"""
    update_rows(m.Island, [island_row(i) for i in islands], ISLAND_FIELDS)
    ids = [i.id for i in islands]
    tile_ids = {
        (island_id, x, y): pk
        for pk, island_id, x, y in m.Tile.objects.filter(island_id__in=ids).values_list(
            "id", "island_id", "x", "y"
        )
    }
    update_rows(
        m.Tile,
        [tile_row(t, id=tile_ids[(i.id, t.x, t.y)]) for i in islands for t in i.tiles],
        TILE_FIELDS,
    )
    m.Facility.objects.filter(island_id__in=ids).delete()  # 在庫の行も一緒に消える
    m.Stock.objects.filter(island_id__in=ids).delete()
    m.Facility.objects.bulk_create(
        [facility_row(i.id, f) for i in islands for f in i.facilities], batch_size=BATCH
    )
    write_stocks(islands, replace=False)
    write_money(islands, replace=True)


def load_island(row: m.Island) -> IslandState:
    """1つの島のマスと施設と施設の在庫を読む（画面で命令を確かめる用。命令は読まない）。

    国の倉庫も読む（倉庫の財を売る命令は、倉庫になければ通らない）。国債の銘柄も読む（国債の
    利払いの停止の命令は、国債がなければ通らない）。勘定の残高と融資も読む（国有化・民営化の
    命令は、純資産の値段を国庫や資本家の預金で払えるかを確かめる。読まないと国庫が 0 に見え、
    足りているのに「国庫が足りません」と出ていた。不具合報告 #14）。
    """
    island = island_from_row(row)
    for x, y, *rest in row.tiles.values_list("x", "y", *TILE_FIELDS):
        island.tiles[y * island.size + x] = Tile(x, y, **dict(zip(TILE_FIELDS, rest, strict=True)))
    by_pk = {f.pk: facility_from_row(f) for f in row.facilities.order_by("number")}
    island.facilities = list(by_pk.values())
    stocks = m.Stock.objects.filter(island=row).order_by("facility_id", "good", "made_turn", "id")
    for facility_id, good, made, qty in stocks.values_list(
        "facility_id", "good", "made_turn", "quantity"
    ):
        held = island.warehouse if facility_id is None else by_pk[facility_id].stock
        held.setdefault(good, []).append([made, qty])
    island.bonds = [bond_from_row(b) for b in em.Bond.objects.filter(island=row).order_by("number")]
    # 値段（純資産 = 設備 + 預金 + 在庫 − 借入 − 未払い）も実行のときと同じになるよう、融資も読む
    load_money({island.id: island}, em.Account.objects.filter(island=row))
    island.loans = [loan_from_row(x) for x in em.Loan.objects.filter(island=row).order_by("number")]
    return island


def _values(obj: Any, names: list[str]) -> tuple[Any, ...]:
    return tuple(_freeze_json(_plain(getattr(obj, name))) for name in names)


def _freeze_json(value: Any) -> Any:
    """比較用。入れ子の dict や list は、キーを並べた JSON の文字列にして比べる。

    DB の JSON の欄に入る形で比べるので、キーの数と文字の違い（1 と "1"）は同じとみなす。
    """
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return value


def _plain(value: Any) -> Any:
    """保存する形（JSON の欄に入れる dict）。経済の状態や政策の dataclass は dict にする。"""
    return asdict(value) if is_dataclass(value) and not isinstance(value, type) else value
