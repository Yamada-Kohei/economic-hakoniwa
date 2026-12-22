"""命令の検証。受付時（画面から）と実行時（ターン処理）の両方でここを通します。"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator, ValidationError
from jsonschema.validators import extend

from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.freeze import thaw
from hakoniwa_core.i18n import gettext
from hakoniwa_core.registry import OrderFailed, Registry
from hakoniwa_core.state import ORDER_FAILED, IslandState

# 命令に書ける数の大きさの限り（プラスもマイナスも。OV-29）。ゲームの釣り合いの数ではなく、
# ありえない大きさの数を断るための数なので、定義データでなくここに置く。もっと低い限りの要る欄は、
# 定義（orders.yaml）の maximum に書く
MAX_NUMBER = 10**15


def _is_whole(_checker: Any, value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(checker: Any, value: Any) -> bool:
    """整数か小数。NaN と無限大は数に入れない。"""
    return _is_whole(checker, value) or (isinstance(value, float) and math.isfinite(value))


def _type_and_size(
    validator: Any, types: Any, value: Any, schema: Any
) -> Iterator[ValidationError]:
    """JSON Schema の type の確かめに、数の大きさの確かめ（MAX_NUMBER）を足した物。"""
    rules = Draft202012Validator.VALIDATORS
    yield from rules["type"](validator, types, value, schema)
    yield from rules["maximum"](validator, MAX_NUMBER, value, schema)  # 数でない値は見ない
    yield from rules["minimum"](validator, -MAX_NUMBER, value, schema)


# 命令の中身の形の確かめ（OV-29）。JSON Schema の決まりでは 3.0 も整数（integer）に入るが、番号や
# 座標などの整数の欄には、整数の形で書いた数だけを通す。API が受け取る 3.0 は、入り口で 3 と
# 読んである（server/jsonbody.py）
PayloadValidator = extend(
    Draft202012Validator,
    validators={"type": _type_and_size},
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine_many(
        {"integer": _is_whole, "number": _is_number}
    ),
)


@dataclass(frozen=True)
class OrderCheck:
    ok: bool
    reason: str | None = None  # messages の名前（reason_...）
    args: dict[str, Any] = field(default_factory=dict)
    details: tuple[str, ...] = ()  # 形の誤りの詳細（画面に出す）


def check_order(
    defs: Defs, registry: Registry, island: IslandState, kind: str, payload: Any
) -> OrderCheck:
    if kind not in defs.orders or kind not in registry.orders:
        return OrderCheck(False, "reason_unknown_order")
    schema = thaw(defs.orders[kind]["payload"])
    errors = list(PayloadValidator(schema).iter_errors(payload))
    if errors:
        details = tuple(
            f"{'/'.join(map(str, e.absolute_path)) or gettext('(全体)')}: {e.message}"
            for e in errors
        )
        return OrderCheck(False, "reason_invalid_payload", details=details)
    handler = registry.orders[kind]
    if handler.check is not None:
        try:
            handler.check(island, payload, defs)
        except OrderFailed as e:
            return OrderCheck(False, e.reason, e.args_)
    if handler.check_settings is not None and registry.config is not None:
        try:
            handler.check_settings(island, payload, defs, registry.config)
        except OrderFailed as e:
            return OrderCheck(False, e.reason, e.args_)
    return OrderCheck(True)


# --- 後の段へ申し送る命令（外交・部隊・貿易） ---------------------------------------------------

# island.scratch: 計画の実行の段が、いま実行している命令の番号
CURRENT = "current_order"


def defer(island: IslandState, key: str, kind: str, payload: dict[str, Any]) -> None:
    """命令の段から、後の世界の段への申し送り（island.scratch[key]）を積む。

    後の段で断られたとき命令を失敗に直せるよう、どの命令からかを同じ並びで覚えておく
    （断られても「実行済み」のままだと、遊ぶ人は命令が効いたと読んでしまう。W-185）。
    """
    island.scratch.setdefault(key, []).append({"kind": kind, **payload})
    island.scratch.setdefault(f"{key}.orders", []).append(island.scratch.get(CURRENT))


def take_deferred(island: IslandState, key: str) -> list[tuple[dict[str, Any], int | None]]:
    """積まれた申し送りと、積んだ命令の番号（命令の段の外から積まれたものは None）を取り出す。"""
    requests = island.scratch.pop(key, [])
    orders = island.scratch.pop(f"{key}.orders", [])
    return [(r, orders[n] if n < len(orders) else None) for n, r in enumerate(requests)]


def fail_deferred(
    island: IslandState, order_id: int | None, reason: str, args: dict[str, Any] | None = None
) -> None:
    """後の段で断られた命令を、実行済みから失敗に直す（理由つき。ログの「実行しました」も外す）。"""
    order = next((o for o in island.orders if order_id is not None and o.id == order_id), None)
    if order is None:
        return
    order.status = ORDER_FAILED
    order.reason = reason
    order.reason_args = dict(args or {})
    for n in range(len(island.log) - 1, -1, -1):
        entry = island.log[n]
        if entry.kind == "order_done" and entry.args.get("order") == order.kind:
            del island.log[n]
            break
