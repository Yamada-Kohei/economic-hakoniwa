"""W-203（C13）海外の商人の為替連動スイッチ（foreign_merchant.fx_linked）
の切／入 A/B 計測プローブ（第 2 回改訂版・FX-73 来訪ターン固定対応）。

4 回目（w203-merchant-fx-4-1219）: 管財人の運転資金の歯止めと管財人の期限（W-338。BK-56・FM-78、
firms.receiver_limits.enabled）に加えて、管財人の資金計画と賃金を払えない管財の清算と清算に移した月の始末
（W-339。BK-57・FM-79・FM-80、firms.receiver_limits.budget）も、切と入の両方の側で入にして回す（W-338 の
2 版目と W-339 の直しを入れた差分 receiver-limits-w339-8842e77a.diff を当てた版で回す前提。差分が当たって
いなければ設定の名前が無く、落ちる）。管財人の数え（receiver）も残す。
3b（w203-merchant-fx-3b-1217）からの台本の違いはこの 3 か所だけ:
  load_game で firms.receiver_limits.budget も入にする／管財人の数えに W-339 の統計 3 つを足す／出力に
  receiver_budget を足す。
2 回目（w203-merchant-fx-2-1216）から 3 回目で足した所（3 か所）:
  load_game で firms.receiver_limits.enabled を入にする／毎ターン島ごとに管財人の数えを足す／出力に receiver を足す。

simulate を --gate --out つきで回し、config の raw を切り替えて <name>.w203.json を出力する。
掲示板 #8876〜#8887・#8923・#8925・#8926 の合意を反映し、以下を毎ターン・全島で厳密計測する：
1. 効果① (w203-price-exact, (b)方式): fx_linked 下の全提示単価と実約定単価・代金の丸め整合、
   および為替変動の実効反映（丸め後約定単価または価格差補助への反映件数）を
   1〜240T 縮小前（<=taper_from）/ 縮小後（>taper_from）/ 緊急食料商人に分けて計上。
   緊急食料商人はプローブが来訪（または滞在中初接続）ターンに独立観測した為替指数・基準物価で
   照合し、滞在中の為替変動で値段が変わらないことと本体固定状態の整合を独立検証する。
2. 効果② (w203-cpi-decoupled): 各注文の使用為替指数・基準単価・アンカー不変かつ国内 CPI 変動時の
   商人提示単価不変
3. 安全線①〜⑤: 銀行資本・不払い/商社海運倒産・日本型低インフレ高債務島・暮らし・為替安定性
4. 参考観測: 品目別輸出入量（商人＋圏契約）、外貨不足による輸入不成立率、
   および共通参考指標 3 点（総債務÷年 GDP［体制別］、市中利払い÷税収、
   12T 実効金利 vs 12T 名目 GDP 成長率・差・上回りターン割合）
5. --island-monthly（long-plan 用）: 島ごとの月別系列（物価 CPI・連鎖為替指数・統合為替幾何平均・
   穀物市場価格・銀行自己資本・規制/マイナス不足・破綻数・食料商人の来訪ターン/固定指数/当月指数/
   約定ゼロ含む提示指値と供給約定量）を記録

使い方:
    python w203_probe.py --arm off|on --scenario small --seed 1 --turns 500 \\
        --name run1 [--island-monthly]
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter, deque
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from hakoniwa_core import ledger, politics, simulate
from hakoniwa_core.economy import banks, retail
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.market import auction
from hakoniwa_core.modules.market import FOOD_MERCHANT, MERCHANT, Book
from hakoniwa_core.trade import KEY as TRADE_KEY
from hakoniwa_core.trade import food_merchant, merchant, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS, money_of, scale_price

EVERY = 10
START = 151
EARLY_END = 72
LONG_RUN = 3
ARMS = {"off": False, "on": True}
# W-338: 管財人の運転資金の歯止め（BK-56・FM-78）を両方の側で入にする（3 回目の前提）
RECEIVER_LIMITS = True
# W-339: 管財人の資金計画と賃金を払えない管財の清算（BK-57・FM-79・FM-80）も両方の側で入にする（4 回目）
RECEIVER_BUDGET = True
RECEIVER_STATS = (
    "receivership.interest_paid",
    "receivership.interest_unpaid",
    "receivership.swept",
    "receivership.written_down",
    "firms.receiver_converted",
    "firms.demolished",
    "firms.bankrupt",
    # W-339（4 回目で足した。合否には使わない）
    "receivership.unfunded",
    "receivership.relapsed",
    "firms.receiver_unpaid",
)
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
RETAIL_BANKRUPT_KINDS = ("facility_bankrupt", "foreclosure_demolished")
RESERVE_ISSUED = ledger.issued(ledger.CB, ledger.RESERVE)
NONRESIDENT_ISSUED = ledger.issued(ledger.CB, ledger.NONRESIDENT)
WINDOWS = ("regular_pre", "regular_taper", "food")


def _merged_rates_readonly(
    island: Any, inv_map: dict[str, int] | None = None
) -> dict[int, tuple[int, str]]:
    """島の状態を書き換えずに直接 rates 優先＋相手側逆数補完の統合レートマップを返す。"""
    state = island.ext.get(TRADE_KEY, {})
    inferred = state.get(merchant.FX_INVERSE, {}) if inv_map is None else inv_map
    direct = state.get("rates", {})
    merged: dict[int, tuple[int, str]] = {}
    for src, src_code, priority in (
        (inferred, merchant.SRC_INVERSE, False),
        (direct, merchant.SRC_DIRECT, True),
    ):
        if not isinstance(src, dict):
            continue
        for key, val in src.items():
            other_id = int(key)
            rate = int(val)
            if other_id != island.id and rate > 0 and (priority or other_id not in merged):
                merged[other_id] = (rate, src_code)
    return merged


def _chain_ratio_readonly(cur: dict[int, tuple[int, str]], prev_raw: Any) -> float:
    """直前ターン時点と相手・取得元とも共通する通貨ペアの変化率（幾何平均）を返す。"""
    if not isinstance(prev_raw, dict):
        return 1.0
    common: list[tuple[int, int]] = []
    for k in sorted(cur):
        cur_val, cur_src = cur[k]
        raw_prev = prev_raw.get(str(k))
        if not (isinstance(raw_prev, (list, tuple)) and len(raw_prev) == 2):
            continue
        prev_val = int(raw_prev[0])
        prev_src = raw_prev[1]
        if prev_val > 0 and prev_src == cur_src:
            common.append((cur_val, prev_val))
    if not common or all(c == p for c, p in common):
        return 1.0
    if len(common) == 1:
        return common[0][0] / common[0][1]
    return math.exp(sum(math.log(c / p) for c, p in common) / len(common))


def _geo_mean_rate(merged: dict[int, tuple[int, str]]) -> int | None:
    """統合レートマップの幾何平均（× BASIS）を返す。空なら None。"""
    if not merged:
        return None
    vals = [r for r, _ in merged.values()]
    if len(vals) == 1:
        return int(vals[0])
    return max(1, round(math.exp(sum(math.log(v) for v in vals) / len(vals))))


def _compute_inv_map(world: Any) -> dict[int, dict[str, int]]:
    """全島の rates から相手島向けの逆数補完マップを読み取り専用で生成する。"""
    inv: dict[int, dict[str, int]] = {}
    for j in world.island_ids():
        other = world.islands[j]
        for key, e in sorted(other.ext.get(TRADE_KEY, {}).get("rates", {}).items()):
            target = int(key)
            val = int(e)
            if target == j or val <= 0 or target not in world.islands:
                continue
            inv.setdefault(target, {})[str(j)] = fxrates.inverse(val)
    return inv


def _shadow_update_fx(
    world: Any,
    shadow_fx: dict[int, dict[str, Any]],
) -> dict[int, dict[str, int]]:
    """OFF アーム比較用に、島の状態を一切汚さず merchant.update_fx と同等の連鎖指数を更新する。"""
    inv = _compute_inv_map(world)
    for i in world.island_ids():
        island = world.islands[i]
        cur = _merged_rates_readonly(island, inv.get(i, {}))
        raw_val = _geo_mean_rate(cur)
        st = shadow_fx.get(i)
        if not cur:
            if st is not None:
                st["prev"] = {}
                st["raw"] = None
                st["idx"] = max(1, round(float(st["index"]) * BASIS))
            continue
        if st is None:
            shadow_fx[i] = {
                "index": 1.0,
                "prev": {str(k): [rate, src] for k, (rate, src) in sorted(cur.items())},
                "idx": BASIS,
                "raw": raw_val,
            }
        else:
            new_index = max(1e-9, float(st["index"]) * _chain_ratio_readonly(cur, st.get("prev")))
            st["index"] = new_index
            st["prev"] = {str(k): [rate, src] for k, (rate, src) in sorted(cur.items())}
            st["idx"] = max(1, round(new_index * BASIS))
            st["raw"] = raw_val
    return inv


def _shadow_fx_rate_now(
    island: Any,
    shadow_fx: dict[int, dict[str, Any]],
    shadow_inv: dict[int, dict[str, int]],
) -> int | None:
    """市場段時点におけるシャドウ連鎖実効為替指数（× BASIS）を読み取り専用で返す。"""
    st = shadow_fx.get(island.id)
    merged = _merged_rates_readonly(island, shadow_inv.get(island.id, {}))
    if st is None:
        return None if not merged else BASIS
    base_index = float(st["index"])
    if not merged:
        return max(1, round(base_index * BASIS))
    ratio = _chain_ratio_readonly(merged, st.get("prev"))
    return max(1, round(base_index * ratio * BASIS))


def _empty_pe_bucket() -> dict[str, int]:
    return {
        "quote_checked": 0,
        "quote_mismatch": 0,
        "trade_checked": 0,
        "trade_mismatch": 0,
        "fx_effect_hits": 0,
        "fx_effect_price_hits": 0,
        "fx_effect_gap_hits": 0,
        "fx_effect_fill_changed": 0,
        "fx_effect_unverified": 0,
    }


def merchant_order_pricing(side: str, raw_price: int, fixed: int | None) -> tuple[int, int]:
    """公定価格の財における海外商人の注文指値と政府価格差を返す（market/__init__.py 準拠）。"""
    if fixed and raw_price > fixed:
        gap = raw_price - fixed
        return (fixed, gap) if side == "sell" else (raw_price, gap)
    return raw_price, 0


def verify_merchant_trade(
    *,
    side: str,
    qty: int,
    amount: int,
    res_price: int,
    expected_price: int,
    fixed: int | None,
    actual_limit: int | None,
    actual_gap: int,
    round_bounds: tuple[int, int] | None,
    rem: int,
    lot: int = 1,
    clear_limit: int | None = None,
    require_bounds: bool = True,
) -> bool:
    """各ラウンドで実際に使った指値・価格差・境界に基づいて個別約定を照合する。"""
    if actual_limit is None:
        return False
    if require_bounds and round_bounds is None:
        return False
    if amount != money_of(res_price, qty):
        return False
    exp_limit, exp_gap = merchant_order_pricing(side, expected_price, fixed)
    if actual_limit != exp_limit or actual_gap != exp_gap:
        return False
    if clear_limit is not None and clear_limit != exp_limit:
        return False
    if round_bounds is not None:
        low_b, high_b = round_bounds
        if not (low_b <= res_price <= high_b):
            return False
    lot_i = max(1, int(lot))
    if side == "sell":
        if res_price < exp_limit:
            return False
        if (
            round_bounds is not None
            and rem >= lot_i
            and res_price > round_bounds[0]
            and res_price != exp_limit
        ):
            return False
        return True
    if side == "buy":
        if res_price > exp_limit:
            return False
        if (
            round_bounds is not None
            and rem >= lot_i
            and res_price < round_bounds[1]
            and res_price != exp_limit
        ):
            return False
        return True
    return False


def compute_round_bounds(
    *,
    round_kind: str,
    round_meta: dict[str, Any] | None,
    orig_bounds: tuple[int, int] | None,
    buys: Sequence[Any],
    sells: Sequence[Any],
    reference: int,
    fixed: int | None,
    cap: int | None,
    floor: int | None,
    controlled: bool,
) -> tuple[int, int] | None:
    """本体 Market と同一のラウンド別境界計算（round_kind 先行分岐）。"""
    meta = round_meta or {}
    if round_kind == "outlet":
        top = meta.get("top")
        if top is not None:
            return (1, int(top))
        return orig_bounds
    if round_kind == "contract":
        first_price = meta.get("first_price")
        top = meta.get("top")
        if first_price is None or top is None:
            return None
        top_i = int(top)
        ceiling = max(
            [
                int(first_price),
                *(o.limit for o in sells if o.limit is not None and o.limit <= top_i),
            ]
        )
        return (1, max(1, min(top_i, ceiling)))
    if round_kind in ("normal", "fuel_restock"):
        if fixed:
            return (fixed, fixed)
        limits = [o.limit for o in buys if o.limit] + [o.limit for o in sells if o.limit]
        low, high = 1, max([reference, *limits])
        if controlled and (cap or floor):
            if cap:
                high = max(1, min(high, cap))
                low = min(low, high)
            if floor:
                low = max(low, floor)
                high = max(high, low)
        return (low, high)
    return None


def replay_merchant_round(
    *,
    clear_fn: Any,
    clear_ctx: tuple[list[Any], list[Any], int, dict[str, Any]] | None,
    round_kind: str,
    round_meta: dict[str, Any] | None,
    fixed: int | None,
    cap: int | None,
    floor: int | None,
    controlled: bool,
    fx_r: int,
    all_sell_merchants: list[tuple[int, int]],
    all_buy_merchants: list[tuple[int, int]],
    party_meta: dict[int, dict[str, Any]],
    post_clear: Any = None,
    rate_key: str | None = None,
) -> tuple[Any, dict[int, int], tuple[int, int]] | None:
    """同一板内の全商人注文を指定指数（または注文個別指数）で値付けし直し、本体と同じ境界で板寄せを再実行する。"""
    if clear_ctx is None:
        return None
    buys, sells, reference, kwargs = clear_ctx
    sell_limits: dict[int, int] = {}
    buy_limits: dict[int, int] = {}
    prices_by_pid: dict[int, int] = {}

    for idx, pid in all_sell_merchants:
        if idx < 0 or idx >= len(sells):
            return None
        meta = party_meta.get(pid)
        if meta is None:
            return None
        order_fx_r = (
            int(meta[rate_key])
            if (rate_key is not None and meta.get(rate_key) is not None)
            else fx_r
        )
        p = scale_price(meta["bp"], meta["mult"] * meta["anchor"] * (order_fx_r / BASIS))
        prices_by_pid[pid] = p
        limit, _ = merchant_order_pricing("sell", p, fixed)
        sell_limits[idx] = limit

    for idx, pid in all_buy_merchants:
        if idx < 0 or idx >= len(buys):
            return None
        meta = party_meta.get(pid)
        if meta is None:
            return None
        order_fx_r = (
            int(meta[rate_key])
            if (rate_key is not None and meta.get(rate_key) is not None)
            else fx_r
        )
        p = scale_price(meta["bp"], meta["mult"] * meta["anchor"] * (order_fx_r / BASIS))
        prices_by_pid[pid] = p
        limit, _ = merchant_order_pricing("buy", p, fixed)
        buy_limits[idx] = limit

    rebuilt_buys = [
        replace(o, limit=buy_limits[i]) if i in buy_limits else o for i, o in enumerate(buys)
    ]
    rebuilt_sells = [
        replace(o, limit=sell_limits[i]) if i in sell_limits else o for i, o in enumerate(sells)
    ]
    bounds = compute_round_bounds(
        round_kind=round_kind,
        round_meta=round_meta,
        orig_bounds=kwargs.get("bounds"),
        buys=rebuilt_buys,
        sells=rebuilt_sells,
        reference=reference,
        fixed=fixed,
        cap=cap,
        floor=floor,
        controlled=controlled,
    )
    if bounds is None:
        return None
    rebuilt_kwargs = dict(kwargs)
    rebuilt_kwargs["bounds"] = bounds
    res = clear_fn(rebuilt_buys, rebuilt_sells, reference, **rebuilt_kwargs)
    if post_clear is not None:
        post_clear(rebuilt_buys, rebuilt_sells, res)
    return res, prices_by_pid, bounds


def evaluate_fx_effect_batch(
    *,
    clear_fn: Any,
    clear_ctx: tuple[list[Any], list[Any], int, dict[str, Any]] | None,
    book_buys_len: int,
    book_sells_len: int,
    res_price: int,
    fixed: int | None,
    cap: int | None,
    floor: int | None,
    controlled: bool,
    round_kind: str,
    round_meta: dict[str, Any] | None = None,
    prev_fx_r: int,
    cur_fx_r: int | None = None,
    orig_bought: tuple[int, ...] | None = None,
    orig_sold: tuple[int, ...] | None = None,
    all_sell_merchants: list[tuple[int, int]],
    all_buy_merchants: list[tuple[int, int]],
    party_meta: dict[int, dict[str, Any]],
    target_trades: list[tuple[str, int | None, int | None, int, str]],
    post_clear: Any = None,
) -> dict[str, Any]:
    """同一板内の全商人注文（未約定含む売り・買い両側）を前回指数で値付けし直し、板寄せを再計算する。"""
    total = {
        "hits": 0,
        "price_hits": 0,
        "gap_hits": 0,
        "fill_changed": 0,
        "unverified": 0,
    }
    by_window: dict[str, dict[str, int]] = {}

    def _inc(bucket: str, key: str) -> None:
        total[key] += 1
        wb = by_window.setdefault(
            bucket,
            {
                "hits": 0,
                "price_hits": 0,
                "gap_hits": 0,
                "fill_changed": 0,
                "unverified": 0,
            },
        )
        wb[key] += 1

    if not target_trades:
        return {"total": total, "by_window": by_window, "replay_ok": True}

    board_meta_ok = True
    any_changed = False
    sell_pids = {pid for _, pid in all_sell_merchants}
    buy_pids = {pid for _, pid in all_buy_merchants}

    for _idx, pid in all_sell_merchants:
        meta = party_meta.get(pid)
        if meta is None:
            board_meta_ok = False
            break
        alt_fx_r = int(meta["alt_fx_rate"]) if meta.get("alt_fx_rate") is not None else prev_fx_r
        alt_p = scale_price(meta["bp"], meta["mult"] * meta["anchor"] * (alt_fx_r / BASIS))
        if alt_p != meta["expected"]:
            any_changed = True

    if board_meta_ok:
        for _idx, pid in all_buy_merchants:
            meta = party_meta.get(pid)
            if meta is None:
                board_meta_ok = False
                break
            alt_fx_r = (
                int(meta["alt_fx_rate"]) if meta.get("alt_fx_rate") is not None else prev_fx_r
            )
            alt_p = scale_price(meta["bp"], meta["mult"] * meta["anchor"] * (alt_fx_r / BASIS))
            if alt_p != meta["expected"]:
                any_changed = True

    for side, idx, pid, _qty, _bucket in target_trades:
        if idx is None or pid is None or pid not in party_meta:
            board_meta_ok = False
            continue
        if side == "sell" and pid not in sell_pids:
            board_meta_ok = False
            continue
        if side == "buy" and pid not in buy_pids:
            board_meta_ok = False
            continue

    if (
        not board_meta_ok
        or clear_ctx is None
        or len(clear_ctx[0]) != book_buys_len
        or len(clear_ctx[1]) != book_sells_len
    ):
        for _side, _idx, _pid, _qty, bucket in target_trades:
            _inc(bucket, "unverified")
        return {"total": total, "by_window": by_window, "replay_ok": False}

    if cur_fx_r is not None:
        cur_replay = replay_merchant_round(
            clear_fn=clear_fn,
            clear_ctx=clear_ctx,
            round_kind=round_kind,
            round_meta=round_meta,
            fixed=fixed,
            cap=cap,
            floor=floor,
            controlled=controlled,
            fx_r=cur_fx_r,
            all_sell_merchants=all_sell_merchants,
            all_buy_merchants=all_buy_merchants,
            party_meta=party_meta,
            post_clear=post_clear,
            rate_key="fx_rate",
        )
        if (
            cur_replay is None
            or cur_replay[0].price != res_price
            or (orig_bought is not None and tuple(cur_replay[0].bought) != orig_bought)
            or (orig_sold is not None and tuple(cur_replay[0].sold) != orig_sold)
        ):
            for _side, _idx, _pid, _qty, bucket in target_trades:
                _inc(bucket, "unverified")
            return {"total": total, "by_window": by_window, "replay_ok": False}

    if not any_changed:
        return {"total": total, "by_window": by_window, "replay_ok": True}

    prev_replay = replay_merchant_round(
        clear_fn=clear_fn,
        clear_ctx=clear_ctx,
        round_kind=round_kind,
        round_meta=round_meta,
        fixed=fixed,
        cap=cap,
        floor=floor,
        controlled=controlled,
        fx_r=prev_fx_r,
        all_sell_merchants=all_sell_merchants,
        all_buy_merchants=all_buy_merchants,
        party_meta=party_meta,
        post_clear=post_clear,
        rate_key="alt_fx_rate",
    )
    if prev_replay is None:
        for _side, _idx, _pid, _qty, bucket in target_trades:
            _inc(bucket, "unverified")
        return {"total": total, "by_window": by_window, "replay_ok": False}

    alt_res, alt_by_pid, _ = prev_replay

    for side, idx, pid, qty, bucket in target_trades:
        meta = party_meta.get(pid) if pid is not None else None
        alt_p = alt_by_pid.get(pid) if pid is not None else None
        if idx is None or meta is None or alt_p is None:
            _inc(bucket, "unverified")
            continue
        if side == "sell":
            if idx < 0 or idx >= len(alt_res.sold):
                _inc(bucket, "unverified")
                continue
            alt_filled = alt_res.volume > 0 and alt_res.sold[idx] > 0
        else:
            if idx < 0 or idx >= len(alt_res.bought):
                _inc(bucket, "unverified")
                continue
            alt_filled = alt_res.volume > 0 and alt_res.bought[idx] > 0
        if not alt_filled:
            _inc(bucket, "fill_changed")
            continue
        price_hit = alt_res.price != res_price
        _, actual_gap = merchant_order_pricing(side, meta["expected"], fixed)
        _, alt_gap = merchant_order_pricing(side, alt_p, fixed)
        gap_hit = money_of(actual_gap, qty) != money_of(alt_gap, qty)
        if price_hit:
            _inc(bucket, "price_hits")
        if gap_hit:
            _inc(bucket, "gap_hits")
        if price_hit or gap_hit:
            _inc(bucket, "hits")

    return {"total": total, "by_window": by_window, "replay_ok": True}


def install_market_round_hooks(market_stage: Any, orig_clear: Any) -> dict[str, Any]:
    """market_stage と auction.clear にラウンド種別・板入力・精算増分の捕捉フックを装着する。"""
    orig_settle = market_stage._settle
    orig_clear_book = market_stage._clear_book
    orig_outlet = market_stage._outlet
    orig_contract_round = market_stage._contract_round
    orig_fuel_reserves = market_stage._fuel_reserves_after_clearing
    active_rounds: list[tuple[str, dict[str, Any]]] = []
    replaying_flag = [False]
    clear_inputs: dict[
        int,
        tuple[
            Any,
            tuple[list[Any], list[Any], int, dict[str, Any]],
            str,
            dict[str, Any],
        ],
    ] = {}
    settled_batches: dict[int, list[tuple[Any, ...]]] = {}

    def set_replaying(val: bool) -> None:
        replaying_flag[0] = val

    def wrapped_clear_book(*args, **kwargs):
        active_rounds.append(("normal", {}))
        try:
            return orig_clear_book(*args, **kwargs)
        finally:
            active_rounds.pop()

    def wrapped_outlet(*args, **kwargs):
        island_arg = kwargs["island"] if "island" in kwargs else args[0]
        good_arg = kwargs["good"] if "good" in kwargs else args[2]
        first_arg = kwargs["first"] if "first" in kwargs else args[4]
        top = (
            first_arg.price if first_arg.supply > 0 else island_arg.economy.prices.get(good_arg, 1)
        )
        active_rounds.append(("outlet", {"top": top}))
        try:
            return orig_outlet(*args, **kwargs)
        finally:
            active_rounds.pop()

    def wrapped_contract_round(*args, **kwargs):
        good_arg = kwargs["good"] if "good" in kwargs else args[2]
        book_arg = kwargs["book"] if "book" in kwargs else args[3]
        held_arg = kwargs["held"] if "held" in kwargs else args[5]
        results_arg = kwargs["results"] if "results" in kwargs else args[6]
        first_arg = results_arg[good_arg]
        top = max(auction.buy_limit(book_arg.buys[k][0], first_arg.high) for k in held_arg)
        active_rounds.append(("contract", {"first_price": first_arg.price, "top": top}))
        try:
            return orig_contract_round(*args, **kwargs)
        finally:
            active_rounds.pop()

    def wrapped_fuel_reserves(*args, **kwargs):
        active_rounds.append(("fuel_restock", {}))
        try:
            return orig_fuel_reserves(*args, **kwargs)
        finally:
            active_rounds.pop()

    def wrapped_clear(*args, **kwargs):
        res = orig_clear(*args, **kwargs)
        if replaying_flag[0]:
            return res
        rkind, rmeta = active_rounds[-1] if active_rounds else ("unknown", {})
        if len(args) >= 3:
            buys, sells, reference = args[0], args[1], args[2]
            extra_kw = dict(kwargs)
            for pname, pval in zip(
                ("width", "cap", "allocate", "bounds", "allocate_buys", "lot"),
                args[3:],
                strict=False,
            ):
                extra_kw[pname] = pval
            clear_inputs[id(res)] = (
                res,
                (list(buys), list(sells), reference, extra_kw),
                rkind,
                rmeta,
            )
        elif "buys" in kwargs and "sells" in kwargs and "reference" in kwargs:
            extra_kw = {k: v for k, v in kwargs.items() if k not in ("buys", "sells", "reference")}
            clear_inputs[id(res)] = (
                res,
                (
                    list(kwargs["buys"]),
                    list(kwargs["sells"]),
                    kwargs["reference"],
                    extra_kw,
                ),
                rkind,
                rmeta,
            )
        return res

    def wrapped_settle(island, ctx, good, book, res, transport, bought, routes):
        trades_before = len(island.trades)
        paid_before = int(island.stats.get("trade.merchant", 0) or 0)
        gap_before = int(island.stats.get("trade.merchant_gap", 0) or 0)
        sold_before = int(island.stats.get("trade.merchant_sold", 0) or 0)
        prem_before = int(island.stats.get("trade.merchant_premium", 0) or 0)
        clear_entry = clear_inputs.pop(id(res), None)
        clear_ctx = clear_entry[1] if clear_entry is not None else None
        round_kind = clear_entry[2] if clear_entry is not None else "unknown"
        round_meta = dict(clear_entry[3]) if clear_entry is not None else {}
        orig_bought = tuple(res.bought)
        orig_sold = tuple(res.sold)
        orig_book_buys = list(book.buys)
        orig_book_sells = list(book.sells)
        pair_list = market_stage._pairs(island, book, res, routes)
        all_sell_merchants = [
            (idx, id(p)) for idx, (_, p) in enumerate(book.sells) if p.kind == MERCHANT
        ]
        all_buy_merchants = [
            (idx, id(p)) for idx, (_, p) in enumerate(book.buys) if p.kind == MERCHANT
        ]
        sell_rem_by_idx = {
            idx: max(0, o.quantity - res.sold[idx])
            for idx, (o, p) in enumerate(book.sells)
            if p.kind == MERCHANT and idx < len(res.sold)
        }
        buy_rem_by_idx = {
            idx: max(0, o.quantity - res.bought[idx])
            for idx, (o, p) in enumerate(book.buys)
            if p.kind == MERCHANT and idx < len(res.bought)
        }
        stale_ret = orig_settle(island, ctx, good, book, res, transport, bought, routes)
        settlement_delta = {
            "merchant_paid": int(island.stats.get("trade.merchant", 0) or 0) - paid_before,
            "merchant_gap": int(island.stats.get("trade.merchant_gap", 0) or 0) - gap_before,
            "merchant_sold": int(island.stats.get("trade.merchant_sold", 0) or 0) - sold_before,
            "merchant_premium": (
                int(island.stats.get("trade.merchant_premium", 0) or 0) - prem_before
            ),
        }
        raw_new_trades = island.trades[trades_before:]
        if raw_new_trades:
            pair_matched = len(raw_new_trades) == len(pair_list)
            merchant_trades: list[tuple[Any, int | None, int | None, int | None, int | None]] = []
            for idx_tr, tr in enumerate(raw_new_trades):
                if tr.seller != MERCHANT and tr.buyer != MERCHANT:
                    continue
                if pair_matched:
                    b_idx, s_idx, _ = pair_list[idx_tr]
                    b_pid = id(book.buys[b_idx][1])
                    s_pid = id(book.sells[s_idx][1])
                else:
                    b_idx = None
                    s_idx = None
                    b_pid = None
                    s_pid = None
                merchant_trades.append((tr, b_idx, s_idx, b_pid, s_pid))
            if merchant_trades:
                settled_batches.setdefault(island.id, []).append(
                    (
                        good,
                        res.price,
                        len(book.buys),
                        len(book.sells),
                        round_kind,
                        round_meta,
                        orig_bought,
                        orig_sold,
                        orig_book_buys,
                        orig_book_sells,
                        all_sell_merchants,
                        all_buy_merchants,
                        sell_rem_by_idx,
                        buy_rem_by_idx,
                        merchant_trades,
                        clear_ctx,
                        settlement_delta,
                    )
                )
        return stale_ret

    auction.clear = wrapped_clear
    market_stage._clear_book = wrapped_clear_book
    market_stage._outlet = wrapped_outlet
    market_stage._contract_round = wrapped_contract_round
    market_stage._fuel_reserves_after_clearing = wrapped_fuel_reserves
    market_stage._settle = wrapped_settle

    def restore() -> None:
        auction.clear = orig_clear
        market_stage._clear_book = orig_clear_book
        market_stage._outlet = orig_outlet
        market_stage._contract_round = orig_contract_round
        market_stage._fuel_reserves_after_clearing = orig_fuel_reserves
        market_stage._settle = orig_settle

    return {
        "clear_inputs": clear_inputs,
        "settled_batches": settled_batches,
        "set_replaying": set_replaying,
        "restore": restore,
        "orig_clear": orig_clear,
        "late_to_eaters": market_stage._late_to_eaters,
    }


def evaluate_settled_merchant_batch(
    *,
    batch: tuple[Any, ...],
    snap: dict[str, Any],
    party_meta: dict[int, dict[str, Any]],
    fixed: int | None,
    cap: int | None,
    floor: int | None,
    controlled: bool,
    fx_r_now: int | None,
    prev_fx_r: int | None,
    turn: int,
    island_id: int,
    price_exact: dict[str, Any],
    clear_fn: Any,
    late_to_eaters_fn: Any = None,
    set_replaying: Any = None,
) -> None:
    """精算済みバッチの個別約定・価格差補助精算・現行再現・前回指数差分を一括検証する。"""
    (
        batch_good,
        res_p,
        book_buys_len,
        book_sells_len,
        round_kind,
        round_meta,
        orig_bought,
        orig_sold,
        orig_book_buys,
        orig_book_sells,
        all_sell_merchants,
        all_buy_merchants,
        sell_rem_by_idx,
        buy_rem_by_idx,
        merchant_trades,
        clear_ctx,
        settlement_delta,
    ) = batch

    round_bounds: tuple[int, int] | None = None
    lot_val = 1
    if clear_ctx is not None:
        lot_val = int(clear_ctx[3].get("lot", 1) or 1)
        orig_bounds = clear_ctx[3].get("bounds")
        computed_bounds = compute_round_bounds(
            round_kind=round_kind,
            round_meta=round_meta,
            orig_bounds=orig_bounds,
            buys=clear_ctx[0],
            sells=clear_ctx[1],
            reference=clear_ctx[2],
            fixed=fixed,
            cap=cap,
            floor=floor,
            controlled=controlled,
        )
        if (
            computed_bounds is not None
            and orig_bounds is not None
            and tuple(int(v) for v in computed_bounds) == tuple(int(v) for v in orig_bounds)
        ):
            round_bounds = (int(computed_bounds[0]), int(computed_bounds[1]))

    sell_records: list[dict[str, Any]] = []
    buy_records: list[dict[str, Any]] = []
    exp_sell_gap_sum = 0
    exp_sell_paid_sum = 0
    sell_info_complete = True
    exp_buy_prem_sum = 0
    exp_buy_sold_sum = 0
    buy_info_complete = True

    for tr, b_idx, s_idx, b_pid, s_pid in merchant_trades:
        if tr.seller == MERCHANT:
            sinfo = (
                party_meta.get(s_pid) if s_pid is not None else snap.get("sell", {}).get(tr.good)
            )
            if sinfo is None:
                sell_info_complete = False
                sell_records.append(
                    {
                        "tr": tr,
                        "idx": s_idx,
                        "pid": s_pid,
                        "info": None,
                        "item_ok": False,
                    }
                )
            else:
                exp_p = int(sinfo["expected"])
                sell_rem = sell_rem_by_idx.get(s_idx, 0) if s_idx is not None else 0
                if s_idx is not None and 0 <= s_idx < len(orig_book_sells):
                    s_order, s_party = orig_book_sells[s_idx]
                    actual_limit = s_order.limit
                    actual_gap = int(getattr(s_party, "gap", 0))
                else:
                    actual_limit = sinfo.get("actual_limit")
                    actual_gap = int(sinfo.get("gap", 0))
                clear_limit = (
                    clear_ctx[1][s_idx].limit
                    if clear_ctx is not None
                    and s_idx is not None
                    and 0 <= s_idx < len(clear_ctx[1])
                    else None
                )
                item_ok = verify_merchant_trade(
                    side="sell",
                    qty=tr.quantity,
                    amount=tr.amount,
                    res_price=res_p,
                    expected_price=exp_p,
                    fixed=fixed,
                    actual_limit=actual_limit,
                    actual_gap=actual_gap,
                    round_bounds=round_bounds,
                    rem=sell_rem,
                    lot=lot_val,
                    clear_limit=clear_limit,
                    require_bounds=clear_ctx is not None,
                )
                _, exp_gap = merchant_order_pricing("sell", exp_p, fixed)
                gap_amt = money_of(exp_gap, tr.quantity)
                exp_sell_gap_sum += gap_amt
                exp_sell_paid_sum += money_of(res_p, tr.quantity) + gap_amt
                sell_records.append(
                    {
                        "tr": tr,
                        "idx": s_idx,
                        "pid": s_pid,
                        "info": sinfo,
                        "actual_limit": actual_limit,
                        "actual_gap": actual_gap,
                        "rem": sell_rem,
                        "item_ok": item_ok,
                    }
                )

        if tr.buyer == MERCHANT:
            binfo = party_meta.get(b_pid) if b_pid is not None else snap.get("buy", {}).get(tr.good)
            if binfo is None:
                buy_info_complete = False
                buy_records.append(
                    {
                        "tr": tr,
                        "idx": b_idx,
                        "pid": b_pid,
                        "info": None,
                        "item_ok": False,
                    }
                )
            else:
                exp_p = int(binfo["expected"])
                buy_rem = buy_rem_by_idx.get(b_idx, 0) if b_idx is not None else 0
                if b_idx is not None and 0 <= b_idx < len(orig_book_buys):
                    b_order, b_party = orig_book_buys[b_idx]
                    actual_limit = b_order.limit
                    actual_gap = int(getattr(b_party, "gap", 0))
                else:
                    actual_limit = binfo.get("actual_limit")
                    actual_gap = int(binfo.get("gap", 0))
                clear_limit = (
                    clear_ctx[0][b_idx].limit
                    if clear_ctx is not None
                    and b_idx is not None
                    and 0 <= b_idx < len(clear_ctx[0])
                    else None
                )
                item_ok = verify_merchant_trade(
                    side="buy",
                    qty=tr.quantity,
                    amount=tr.amount,
                    res_price=res_p,
                    expected_price=exp_p,
                    fixed=fixed,
                    actual_limit=actual_limit,
                    actual_gap=actual_gap,
                    round_bounds=round_bounds,
                    rem=buy_rem,
                    lot=lot_val,
                    clear_limit=clear_limit,
                    require_bounds=clear_ctx is not None,
                )
                _, exp_gap = merchant_order_pricing("buy", exp_p, fixed)
                gap_amt = money_of(exp_gap, tr.quantity)
                exp_buy_prem_sum += gap_amt
                exp_buy_sold_sum += money_of(res_p, tr.quantity) + gap_amt
                buy_records.append(
                    {
                        "tr": tr,
                        "idx": b_idx,
                        "pid": b_pid,
                        "info": binfo,
                        "actual_limit": actual_limit,
                        "actual_gap": actual_gap,
                        "rem": buy_rem,
                        "item_ok": item_ok,
                    }
                )

    sell_settlement_ok = (
        sell_info_complete
        and int(settlement_delta.get("merchant_gap", 0)) == exp_sell_gap_sum
        and int(settlement_delta.get("merchant_paid", 0)) == exp_sell_paid_sum
    )
    buy_settlement_ok = (
        buy_info_complete
        and int(settlement_delta.get("merchant_premium", 0)) == exp_buy_prem_sum
        and int(settlement_delta.get("merchant_sold", 0)) == exp_buy_sold_sum
    )

    target_trades: list[tuple[str, int | None, int | None, int, str]] = []
    for side, records, settlement_ok, exp_gap_sum, exp_amt_sum in (
        ("sell", sell_records, sell_settlement_ok, exp_sell_gap_sum, exp_sell_paid_sum),
        ("buy", buy_records, buy_settlement_ok, exp_buy_prem_sum, exp_buy_sold_sum),
    ):
        for rec in records:
            tr = rec["tr"]
            info = rec["info"]
            if info is None:
                price_exact["trade_checked"] += 1
                price_exact["trade_mismatch"] += 1
                if len(price_exact["samples"]) < 10:
                    price_exact["samples"].append(
                        {
                            "turn": turn,
                            "island": island_id,
                            "kind": f"trade_{side}_missing_meta",
                            "good": tr.good,
                            "round_kind": round_kind,
                        }
                    )
                continue
            bucket = info["bucket"]
            b = price_exact["by_window"].setdefault(bucket, _empty_pe_bucket())
            price_exact["trade_checked"] += 1
            b["trade_checked"] += 1
            ok = rec["item_ok"] and settlement_ok
            if not ok:
                price_exact["trade_mismatch"] += 1
                b["trade_mismatch"] += 1
                if len(price_exact["samples"]) < 10:
                    price_exact["samples"].append(
                        {
                            "turn": turn,
                            "island": island_id,
                            "bucket": bucket,
                            "kind": f"trade_{side}",
                            "good": tr.good,
                            "round_kind": round_kind,
                            "round_bounds": (
                                list(round_bounds) if round_bounds is not None else None
                            ),
                            "qty": tr.quantity,
                            "amount": tr.amount,
                            "res_price": res_p,
                            "expected": info["expected"],
                            "actual_limit": rec["actual_limit"],
                            "actual_gap": rec["actual_gap"],
                            "rem": rec["rem"],
                            "fixed": fixed,
                            "settlement_delta": dict(settlement_delta),
                            "exp_gap_sum": exp_gap_sum,
                            "exp_amt_sum": exp_amt_sum,
                        }
                    )
            else:
                cur_order_fx = info.get("fx_rate", fx_r_now)
                alt_order_fx = info.get("alt_fx_rate", prev_fx_r)
                if (
                    tr.quantity > 0
                    and cur_order_fx is not None
                    and alt_order_fx is not None
                    and int(cur_order_fx) != int(alt_order_fx)
                ):
                    target_trades.append((side, rec["idx"], rec["pid"], tr.quantity, bucket))

    post_clear = None
    if round_kind == "normal" and late_to_eaters_fn is not None:
        sell_idx_set = {idx for idx, _ in all_sell_merchants}
        buy_idx_set = {idx for idx, _ in all_buy_merchants}

        def _post_clear(
            rebuilt_buys: list[Any],
            rebuilt_sells: list[Any],
            replay_res: Any,
            *,
            _orig_buys: list[tuple[Any, Any]] = orig_book_buys,
            _orig_sells: list[tuple[Any, Any]] = orig_book_sells,
            _buy_set: set[int] = buy_idx_set,
            _sell_set: set[int] = sell_idx_set,
        ) -> None:
            b_orders = [
                (rebuilt_buys[i], _orig_buys[i][1]) if i in _buy_set else _orig_buys[i]
                for i in range(len(_orig_buys))
            ]
            s_orders = [
                (rebuilt_sells[i], _orig_sells[i][1]) if i in _sell_set else _orig_sells[i]
                for i in range(len(_orig_sells))
            ]
            late_to_eaters_fn(Book(b_orders, s_orders), replay_res)

        post_clear = _post_clear

    if fx_r_now is not None:
        price_exact["replay_checked"] += 1
        rb = price_exact["replay_by_round"].setdefault(round_kind, {"checked": 0, "mismatch": 0})
        rb["checked"] += 1
        if set_replaying is not None:
            set_replaying(True)
        try:
            cur_replay = replay_merchant_round(
                clear_fn=clear_fn,
                clear_ctx=clear_ctx,
                round_kind=round_kind,
                round_meta=round_meta,
                fixed=fixed,
                cap=cap,
                floor=floor,
                controlled=controlled,
                fx_r=fx_r_now,
                all_sell_merchants=all_sell_merchants,
                all_buy_merchants=all_buy_merchants,
                party_meta=party_meta,
                post_clear=post_clear,
                rate_key="fx_rate",
            )
        finally:
            if set_replaying is not None:
                set_replaying(False)
        cur_ok = (
            cur_replay is not None
            and cur_replay[0].price == res_p
            and tuple(cur_replay[0].bought) == orig_bought
            and tuple(cur_replay[0].sold) == orig_sold
        )
        if not cur_ok:
            price_exact["replay_mismatch"] += 1
            rb["mismatch"] += 1
            if len(price_exact["samples"]) < 10:
                price_exact["samples"].append(
                    {
                        "turn": turn,
                        "island": island_id,
                        "kind": "replay_mismatch",
                        "good": batch_good,
                        "round_kind": round_kind,
                        "res_price": res_p,
                        "replay_price": cur_replay[0].price if cur_replay is not None else None,
                    }
                )

    if target_trades and prev_fx_r is not None:
        if set_replaying is not None:
            set_replaying(True)
        try:
            fx_res = evaluate_fx_effect_batch(
                clear_fn=clear_fn,
                clear_ctx=clear_ctx,
                book_buys_len=book_buys_len,
                book_sells_len=book_sells_len,
                res_price=res_p,
                fixed=fixed,
                cap=cap,
                floor=floor,
                controlled=controlled,
                round_kind=round_kind,
                round_meta=round_meta,
                prev_fx_r=prev_fx_r,
                cur_fx_r=fx_r_now,
                orig_bought=orig_bought,
                orig_sold=orig_sold,
                all_sell_merchants=all_sell_merchants,
                all_buy_merchants=all_buy_merchants,
                party_meta=party_meta,
                target_trades=target_trades,
                post_clear=post_clear,
            )
        finally:
            if set_replaying is not None:
                set_replaying(False)
        tot = fx_res["total"]
        price_exact["fx_effect_hits"] += tot["hits"]
        price_exact["fx_effect_price_hits"] += tot["price_hits"]
        price_exact["fx_effect_gap_hits"] += tot["gap_hits"]
        price_exact["fx_effect_fill_changed"] += tot["fill_changed"]
        price_exact["fx_effect_unverified"] += tot["unverified"]
        for wk, wv in fx_res["by_window"].items():
            wb = price_exact["by_window"].setdefault(wk, _empty_pe_bucket())
            wb["fx_effect_hits"] += wv["hits"]
            wb["fx_effect_price_hits"] += wv["price_hits"]
            wb["fx_effect_gap_hits"] += wv["gap_hits"]
            wb["fx_effect_fill_changed"] += wv["fill_changed"]
            wb["fx_effect_unverified"] += wv["unverified"]


def _empty_ref_bucket() -> dict[str, Any]:
    return {
        "debt_sum": 0.0,
        "ann_gdp_sum": 0.0,
        "debt_obs": 0,
        "mint_sum": 0.0,
        "tax_sum": 0.0,
        "rg_obs": 0,
        "rg_exceed": 0,
        "r_eff_sum": 0.0,
        "g_nom_sum": 0.0,
        "spread_sum": 0.0,
    }


def _retail_facility_kinds(defs: Any, config: Any) -> set[str]:
    good = retail.good_of(config)
    kinds: set[str] = set()
    for kind, spec in defs.facilities.items():
        for recipe in (spec.get("recipes") or {}).values():
            if good in (recipe.get("outputs") or {}):
                kinds.add(kind)
                break
    return kinds


def _rows(world: Any) -> list[dict[str, Any]]:
    groups: dict[str, list[Any]] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row: dict[str, Any] = {
            "turn": world.turn,
            "regime": regime,
            "islands": len(islands),
            "population": 0,
            "gdp": 0.0,
            "real_gdp": 0.0,
            "cpi_sum": 0.0,
            "island_real": {},
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            if cpi:
                row["island_real"][str(island.id)] = gdp * 100.0 / cpi
            row["cpi_sum"] += cpi
        out.append(row)
    return out


def _regular_bucket(island: Any, config: Any, turn: int) -> str:
    since = island.ext.get("trade", {}).get("merchant_from")
    if since is None:
        return "regular_pre"
    age = turn - int(since)
    taper_from = int(config.get("foreign_merchant.taper_from"))
    return "regular_pre" if age <= taper_from else "regular_taper"


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    enabled = ARMS[arm]
    total_turns = int(argv[argv.index("--turns") + 1]) if "--turns" in argv else 500
    late_start = max(1, total_turns - 99)
    island_monthly_enabled = "--island-monthly" in argv

    rest: list[str] = []
    skip = False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        if a == "--island-monthly":
            continue
        rest.append(a)

    original = simulate.load_game
    orig_clear = auction.clear
    rows: list[dict[str, Any]] = []
    short = {"turns": Counter(), "long_turns": Counter()}
    gdp_watch = {"island_turns": 0, "negative": 0, "cb_heavy": 0, "cb_peak": 0.0}
    islands_metrics: dict[str, dict[str, Any]] = {}
    banking = {
        "active_bank_turns": 0,
        "capital_negative_turns": 0,
        "capital_deficit_sum": 0.0,
        "under_regulatory_turns": 0,
        "under_regulatory_deficit_sum": 0.0,
        "bank_failures_total": 0,
    }
    defaults = {
        "early_default_events": 0,
        "early_default_lost": 0,
        "total_default_events": 0,
        "total_default_lost": 0,
    }
    retail_stats = {
        "failures_all": 0,
        "bankrupt_only": 0,
        "all_facility_failures": 0,
        "trade_facility_failures": 0,
    }
    price_exact: dict[str, Any] = {
        **_empty_pe_bucket(),
        "food_lock_checked": 0,
        "food_lock_mismatch": 0,
        "off_food_fx_leak": 0,
        "replay_checked": 0,
        "replay_mismatch": 0,
        "replay_by_round": {},
        "by_window": {w: _empty_pe_bucket() for w in WINDOWS},
        "samples": [],
    }
    cpi_decoupled: dict[str, Any] = {
        "checked": 0,
        "mismatch": 0,
        "skipped_param_change": 0,
        "by_window": {w: {"checked": 0, "mismatch": 0} for w in WINDOWS},
        "samples": [],
    }
    fx_stability = {"stick_obs": 0, "stick_hits": 0}
    trade_obs = {
        "merchant_import_qty": Counter(),
        "merchant_import_amt": Counter(),
        "merchant_export_qty": Counter(),
        "merchant_export_amt": Counter(),
        "bloc_import_qty": Counter(),
        "bloc_export_qty": Counter(),
        "import_try": Counter(),
        "import_short_money": Counter(),
        "import_short_any": Counter(),
        "merchant_paid": 0,
        "merchant_sold": 0,
        "merchant_gap": 0,
    }
    common_ref: dict[str, dict[str, dict[str, Any]]] = {
        "all": {},
        "post_151": {},
    }
    island_monthly_rows: dict[str, list[list[Any]]] = {}
    grain_good_box: list[str] = ["grain"]
    shadow_fx_mismatch = [0]
    receiver_obs: dict[str, dict[str, Any]] = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw.setdefault("foreign_merchant", {})["fx_linked"] = enabled
        game.config.raw["firms"]["receiver_limits"]["enabled"] = RECEIVER_LIMITS
        game.config.raw["firms"]["receiver_limits"]["budget"] = RECEIVER_BUDGET
        config = game.config
        reg_ratio = float(config.get("banking.regulatory_ratio"))
        fx_band = float(config.get("fx.band"))
        retail_kinds = _retail_facility_kinds(game.defs, config)
        trader_kind = str(config.get("trade.trader_facility"))
        shipping_kind = str(config.get("trade.shipping_facility"))
        trade_fac_kinds = {trader_kind, shipping_kind}
        mult = float(config.get("foreign_merchant.multiplier"))
        buy_mult = float(config.get("foreign_merchant").get("buy_multiplier", 0))
        grain_good = str(food_merchant.good_of(config))
        grain_good_box[0] = grain_good

        # market 段での提示単価・約定単価・板寄せ入力を厳密捕捉するためステージ等を薄くラップする
        market_stage = game.registry.stages["market"]
        orig_trade_orders = market_stage._trade_orders
        hooks = install_market_round_hooks(market_stage, orig_clear)
        clear_inputs = hooks["clear_inputs"]
        settled_batches = hooks["settled_batches"]
        set_replaying = hooks["set_replaying"]
        market_snaps: dict[int, dict[str, Any]] = {}
        prev_quote_state: dict[int, dict[str, Any]] = {}
        prev_fx_rates: dict[int, dict[str, int]] = {}
        island_hist: dict[int, dict[str, deque[float]]] = {}
        food_visit_lock: dict[int, dict[str, Any]] = {}
        shadow_fx: dict[int, dict[str, Any]] = {}
        shadow_inv: dict[int, dict[str, int]] = {}

        def _record_quote_check(
            bucket: str,
            kind: str,
            good: str,
            actual: int,
            exp: int,
            turn: int,
            island_id: int,
            fx_r: int,
        ) -> None:
            price_exact["quote_checked"] += 1
            b = price_exact["by_window"].setdefault(bucket, _empty_pe_bucket())
            b["quote_checked"] += 1
            if actual != exp:
                price_exact["quote_mismatch"] += 1
                b["quote_mismatch"] += 1
                if len(price_exact["samples"]) < 10:
                    price_exact["samples"].append(
                        {
                            "turn": turn,
                            "island": island_id,
                            "bucket": bucket,
                            "kind": kind,
                            "good": good,
                            "actual": actual,
                            "expected": exp,
                            "fx_rate": fx_r,
                        }
                    )

        def wrapped_trade_orders(island, ctx, books_by_good, rates_arg, hh_rate):
            # --- 1. orig_trade_orders 呼び出し前に独立観測し、緊急食料商人の来訪時固定値を保持 ---
            uses = merchant.uses_fx(island, ctx.config)
            fx_r = merchant.fx_rate(island)
            cur_cpi = retail.cpi(island)
            tr_state = island.ext.get("trade", {})
            reg_anchor = float(tr_state.get(merchant.FX_ANCHOR_CPI, cur_cpi))
            food_st = tr_state.get(food_merchant.KEY, {})
            food_active = bool(food_st.get("active"))
            food_since = food_st.get("since") if food_active else None
            food_visit_cpi = float(food_st.get("cpi", 1.0)) if food_active else None

            if not food_active:
                food_visit_lock.pop(island.id, None)
            else:
                lock = food_visit_lock.get(island.id)
                if lock is None or lock["since"] != food_since:
                    pre_fx_cpi = float(food_st.get("cpi", 1.0))
                    if uses and fx_r is not None:
                        f_anchor = pre_fx_cpi if not merchant.has_fx_history(island) else reg_anchor
                        lock = {
                            "since": food_since,
                            "locked_fx": int(fx_r),
                            "locked_anchor": f_anchor,
                            "pre_fx_cpi": pre_fx_cpi,
                            "locked_turn": ctx.turn,
                        }
                    else:
                        lock = {
                            "since": food_since,
                            "locked_fx": None,
                            "locked_anchor": None,
                            "pre_fx_cpi": pre_fx_cpi,
                            "locked_turn": None,
                        }
                    food_visit_lock[island.id] = lock
                elif lock["locked_fx"] is None and uses and fx_r is not None:
                    lock["locked_fx"] = BASIS
                    lock["locked_anchor"] = lock["pre_fx_cpi"]
                    lock["locked_turn"] = ctx.turn

            # --- 2. 本体の注文生成を実行 ---
            orig_trade_orders(island, ctx, books_by_good, rates_arg, hh_rate)

            # --- 3. 独立観測した食料商人固定値と本体状態を突合（トートロジー回避） ---
            food_st_after = island.ext.get("trade", {}).get(food_merchant.KEY, {})
            lock = food_visit_lock.get(island.id)
            if enabled and food_active and uses and fx_r is not None:
                if lock is not None and lock["locked_fx"] is not None:
                    price_exact["food_lock_checked"] += 1
                    st_rate = food_st_after.get(food_merchant.FX_RATE)
                    st_anchor = food_st_after.get(food_merchant.FX_ANCHOR_CPI)
                    lock_ok = (
                        st_rate == lock["locked_fx"]
                        and st_anchor is not None
                        and abs(float(st_anchor) - float(lock["locked_anchor"])) <= 1e-12
                    )
                    if not lock_ok:
                        price_exact["food_lock_mismatch"] += 1
                        price_exact["quote_mismatch"] += 1
                        fb = price_exact["by_window"].setdefault("food", _empty_pe_bucket())
                        fb["quote_mismatch"] += 1
                        if len(price_exact["samples"]) < 10:
                            price_exact["samples"].append(
                                {
                                    "turn": ctx.turn,
                                    "island": island.id,
                                    "bucket": "food",
                                    "kind": "food_lock_mismatch",
                                    "expected_fx": lock["locked_fx"],
                                    "actual_fx": st_rate,
                                    "expected_anchor": lock["locked_anchor"],
                                    "actual_anchor": st_anchor,
                                }
                            )
            elif not enabled:
                if (
                    food_merchant.FX_RATE in food_st_after
                    or food_merchant.FX_ANCHOR_CPI in food_st_after
                ):
                    price_exact["off_food_fx_leak"] += 1

            prev = prev_quote_state.get(island.id)
            prev_fx_r = prev["fx_rate"] if (prev is not None and prev["uses_fx"]) else None
            reg_bucket = _regular_bucket(island, ctx.config, ctx.turn)
            official = planning.official(island) if planning.is_planned(island, ctx.defs) else {}
            base_reg = initial_prices(ctx.defs, ctx.config, base_resources(island))
            base_isl = initial_prices(ctx.defs, ctx.config, island.resources)
            food_entry = island.scratch.get(FOOD_MERCHANT)
            food_order = food_entry[0] if isinstance(food_entry, tuple) and food_entry else None
            food_pid: int | None = None
            party_meta: dict[int, dict[str, Any]] = {}
            sell_snap: dict[str, dict[str, Any]] = {}
            buy_snap: dict[str, dict[str, Any]] = {}
            cur_quotes: dict[str, tuple[int, str, int, float, int | None]] = {}

            for g, book in books_by_good.items():
                for order, party in book.sells:
                    if party.kind != MERCHANT:
                        continue
                    actual_ask = (order.limit or 0) + party.gap
                    is_food = food_order is not None and order is food_order
                    if is_food:
                        food_pid = id(party)
                    bp = base_isl.get(g, 1) if is_food else base_reg.get(g, 1)
                    bucket = "food" if is_food else reg_bucket
                    if is_food:
                        if uses and lock is not None and lock["locked_fx"] is not None:
                            order_fx_r: int | None = int(lock["locked_fx"])
                            anchor = float(lock["locked_anchor"])
                            is_new_food_arrival = (
                                lock["since"] == ctx.turn and lock["locked_turn"] == ctx.turn
                            )
                            alt_order_fx_r: int | None = (
                                prev_fx_r
                                if (is_new_food_arrival and prev_fx_r is not None)
                                else order_fx_r
                            )
                        else:
                            order_fx_r = fx_r
                            anchor = (
                                float(food_visit_cpi) if food_visit_cpi is not None else reg_anchor
                            )
                            alt_order_fx_r = order_fx_r
                    else:
                        order_fx_r = fx_r
                        anchor = reg_anchor
                        alt_order_fx_r = prev_fx_r if prev_fx_r is not None else fx_r

                    if uses and order_fx_r is not None:
                        exp = scale_price(bp, mult * anchor * (order_fx_r / BASIS))
                        _record_quote_check(
                            bucket,
                            "quote_sell",
                            g,
                            actual_ask,
                            exp,
                            ctx.turn,
                            island.id,
                            order_fx_r,
                        )
                    else:
                        exp = actual_ask
                    meta = {
                        "expected": exp,
                        "bp": bp,
                        "anchor": anchor,
                        "mult": mult,
                        "fx_rate": order_fx_r,
                        "alt_fx_rate": alt_order_fx_r,
                        "bucket": bucket,
                        "is_food": is_food,
                        "actual_ask": actual_ask,
                        "actual_limit": order.limit,
                        "order_limit": order.limit,
                        "gap": party.gap,
                        "qty": order.quantity,
                    }
                    party_meta[id(party)] = meta
                    sell_snap[g] = meta
                    cur_quotes[f"s:{g}:{'food' if is_food else 'reg'}"] = (
                        actual_ask,
                        bucket,
                        bp,
                        anchor,
                        order_fx_r,
                    )
                for order, party in book.buys:
                    if party.kind != MERCHANT:
                        continue
                    actual_bid = order.limit or 0
                    bp = base_reg.get(g, 1)
                    alt_buy_fx_r = prev_fx_r if prev_fx_r is not None else fx_r
                    if uses and fx_r is not None:
                        exp = scale_price(bp, buy_mult * reg_anchor * (fx_r / BASIS))
                        _record_quote_check(
                            reg_bucket,
                            "quote_buy",
                            g,
                            actual_bid,
                            exp,
                            ctx.turn,
                            island.id,
                            fx_r,
                        )
                    else:
                        exp = actual_bid
                    meta = {
                        "expected": exp,
                        "bp": bp,
                        "anchor": reg_anchor,
                        "mult": buy_mult,
                        "fx_rate": fx_r,
                        "alt_fx_rate": alt_buy_fx_r,
                        "bucket": reg_bucket,
                        "is_food": False,
                        "actual_bid": actual_bid,
                        "actual_limit": order.limit,
                        "gap": party.gap,
                        "qty": order.quantity,
                    }
                    party_meta[id(party)] = meta
                    buy_snap[g] = meta
                    cur_quotes[f"b:{g}"] = (
                        actual_bid,
                        reg_bucket,
                        bp,
                        reg_anchor,
                        fx_r,
                    )

            food_monthly: dict[str, Any] | None = None
            if island_monthly_enabled and (food_active or food_entry is not None):
                food_cut = bool(food_entry[1]) if isinstance(food_entry, tuple) else False
                food_ask_raw = int(food_entry[2]) if isinstance(food_entry, tuple) else None
                food_cur_fx = (
                    fx_r if enabled else _shadow_fx_rate_now(island, shadow_fx, shadow_inv)
                )
                food_locked_fx = (
                    int(lock["locked_fx"])
                    if (enabled and lock is not None and lock["locked_fx"] is not None)
                    else None
                )
                food_locked_anchor = (
                    round(float(lock["locked_anchor"]), 6)
                    if (enabled and lock is not None and lock["locked_anchor"] is not None)
                    else None
                )
                food_monthly = {
                    "since": food_since,
                    "locked_fx": food_locked_fx,
                    "locked_anchor": food_locked_anchor,
                    "visit_cpi": (round(food_visit_cpi, 6) if food_visit_cpi is not None else None),
                    "cur_fx": food_cur_fx,
                    "ask": food_ask_raw,
                    "limit": food_order.limit if food_order is not None else None,
                    "qty": food_order.quantity if food_order is not None else 0,
                    "cut": food_cut,
                    "pid": food_pid,
                }

            market_snaps[island.id] = {
                "uses_fx": uses,
                "fx_rate": fx_r,
                "prev_fx_rate": prev_fx_r,
                "official": dict(official),
                "party_meta": party_meta,
                "sell": sell_snap,
                "buy": buy_snap,
                "food_monthly": food_monthly,
            }
            settled_batches[island.id] = []

            # 効果②: 使用指数・基準単価・アンカー不変かつ CPI 変動時に提示価格不変か検証
            if prev is not None and uses and prev["uses_fx"] and abs(cur_cpi - prev["cpi"]) > 1e-6:
                for qkey, (
                    cur_p,
                    bucket,
                    cur_bp,
                    cur_anchor,
                    cur_ord_fx,
                ) in cur_quotes.items():
                    if qkey in prev["quotes"]:
                        prev_p, _prev_bucket, prev_bp, prev_anchor, prev_ord_fx = prev["quotes"][
                            qkey
                        ]
                        if cur_ord_fx is None or prev_ord_fx is None or cur_ord_fx != prev_ord_fx:
                            continue
                        if cur_bp != prev_bp or abs(cur_anchor - prev_anchor) > 1e-12:
                            cpi_decoupled["skipped_param_change"] += 1
                            continue
                        cpi_decoupled["checked"] += 1
                        wb = cpi_decoupled["by_window"].setdefault(
                            bucket, {"checked": 0, "mismatch": 0}
                        )
                        wb["checked"] += 1
                        if cur_p != prev_p:
                            cpi_decoupled["mismatch"] += 1
                            wb["mismatch"] += 1
                            if len(cpi_decoupled["samples"]) < 10:
                                cpi_decoupled["samples"].append(
                                    {
                                        "turn": ctx.turn,
                                        "island": island.id,
                                        "bucket": bucket,
                                        "key": qkey,
                                        "prev_p": prev_p,
                                        "cur_p": cur_p,
                                        "prev_cpi": prev["cpi"],
                                        "cur_cpi": cur_cpi,
                                        "fx_rate": cur_ord_fx,
                                    }
                                )
            prev_quote_state[island.id] = {
                "uses_fx": uses,
                "fx_rate": fx_r,
                "cpi": cur_cpi,
                "quotes": cur_quotes,
            }

        market_stage._trade_orders = wrapped_trade_orders
        run = game.engine.run_turn

        def run_turn(world):
            nonlocal shadow_inv
            market_snaps.clear()
            settled_batches.clear()
            clear_inputs.clear()
            report = run(world)
            t = world.turn
            if island_monthly_enabled:
                shadow_inv = _shadow_update_fx(world, shadow_fx)

            for island in world.islands.values():
                if not island.has_economy:
                    continue
                iid = str(island.id)
                regime = island.regime.get("economy", "?")
                s = island.stats
                rcv = receiver_obs.setdefault(
                    iid,
                    {
                        **{k: 0 for k in RECEIVER_STATS},
                        "dip_max": 0,
                        "dip_max_t": 0,
                        "dip_last": 0,
                        "seized_last": 0,
                        "running_last": 0,
                        "age_max": 0,
                    },
                )
                for key in RECEIVER_STATS:
                    rcv[key] += int(s.get(key, 0) or 0)
                dip_now = sum(
                    banks.outstanding(island, x) for x in island.loans if x.purpose == banks.RECEIVER
                )
                if dip_now > rcv["dip_max"]:
                    rcv["dip_max"], rcv["dip_max_t"] = dip_now, t
                rcv["dip_last"] = dip_now
                seized_now = [
                    f.economy["foreclosed"]
                    for f in island.facilities
                    if isinstance(f.economy.get("foreclosed"), dict)
                ]
                rcv["seized_last"] = len(seized_now)
                rcv["running_last"] = sum(1 for x in seized_now if x.get("run"))
                rcv["age_max"] = max(
                    [rcv["age_max"]] + [t - int(x.get("since", t)) for x in seized_now]
                )
                gdp_m = float(s.get("gdp", 0) or 0)
                cb_bonds = float(s.get("bonds.central_bank", 0) or 0)
                tot_debt = float(s.get("debt", 0) or 0)
                infl = float(s.get("inflation", 0) or 0)
                debt_ratio = float(s.get("debt_ratio", 0) or 0)
                cb_share = (cb_bonds / tot_debt) if tot_debt > 0 else 0.0
                cur_cpi_stat = float(s.get("cpi", 0) or 0)

                rec = islands_metrics.setdefault(
                    iid,
                    {
                        "regime": regime,
                        "japan_matched": False,
                        "post_defaults": 0,
                        "post_bank_failures": 0,
                        "last_cpi": cur_cpi_stat,
                        "late_fx_sum": 0.0,
                        "late_fx_n": 0,
                        "last_debt": 0.0,
                        "last_ann_gdp": 0.0,
                    },
                )
                rec["last_cpi"] = cur_cpi_stat

                # --- 共通参考指標 3 点 ---
                hist = island_hist.setdefault(
                    island.id,
                    {
                        "gdp": deque(maxlen=24),
                        "mint": deque(maxlen=12),
                        "mdebt": deque(maxlen=12),
                    },
                )
                mdebt = max(0.0, tot_debt - cb_bonds)
                mint = float(
                    sum(
                        e.amount
                        for e in island.journal
                        if e.kind == "bond_interest"
                        and e.credit in (RESERVE_ISSUED, NONRESIDENT_ISSUED)
                    )
                )
                tax_rev = float(sum(v or 0 for k, v in s.items() if k.startswith("fiscal.in.tax_")))
                hist["gdp"].append(gdp_m)
                hist["mint"].append(mint)
                hist["mdebt"].append(mdebt)

                ann_gdp = sum(list(hist["gdp"])[-12:]) if len(hist["gdp"]) >= 12 else 0.0
                if len(hist["gdp"]) >= 12 and ann_gdp > 0:
                    rec["last_debt"] = tot_debt
                    rec["last_ann_gdp"] = ann_gdp

                scopes = ("all", "post_151") if t >= START else ("all",)
                for scope in scopes:
                    rb = common_ref[scope].setdefault(regime, _empty_ref_bucket())
                    rb["mint_sum"] += mint
                    rb["tax_sum"] += tax_rev
                    if len(hist["gdp"]) >= 12 and ann_gdp > 0:
                        rb["debt_sum"] += tot_debt
                        rb["ann_gdp_sum"] += ann_gdp
                        rb["debt_obs"] += 1
                    if len(hist["gdp"]) == 24 and len(hist["mdebt"]) == 12:
                        gdp_list = list(hist["gdp"])
                        gdp_prev12 = sum(gdp_list[:12])
                        gdp_cur12 = sum(gdp_list[12:])
                        avg_mdebt = sum(hist["mdebt"]) / 12.0
                        if gdp_prev12 > 0 and gdp_cur12 > 0 and avg_mdebt > 0:
                            r_eff = sum(hist["mint"]) / avg_mdebt
                            g_nom = (gdp_cur12 / gdp_prev12) - 1.0
                            spread = r_eff - g_nom
                            rb["rg_obs"] += 1
                            if r_eff > g_nom:
                                rb["rg_exceed"] += 1
                            rb["r_eff_sum"] += r_eff
                            rb["g_nom_sum"] += g_nom
                            rb["spread_sum"] += spread

                # --- 効果①: 実約定単価・代金の丸め突合 ＋ 品目別商人輸出入量 ---
                for tr in island.trades:
                    if tr.seller == MERCHANT:
                        trade_obs["merchant_import_qty"][tr.good] += tr.quantity
                        trade_obs["merchant_import_amt"][tr.good] += tr.amount
                    elif tr.buyer == MERCHANT:
                        trade_obs["merchant_export_qty"][tr.good] += tr.quantity
                        trade_obs["merchant_export_amt"][tr.good] += tr.amount

                snap = market_snaps.get(island.id, {})
                uses_fx_now = bool(snap.get("uses_fx"))
                fx_r_now = snap.get("fx_rate")
                prev_fx_r = snap.get("prev_fx_rate")
                official = snap.get("official", {})
                party_meta = snap.get("party_meta", {})
                controlled = politics.trait(island, game.defs, "price_controls", False)
                if uses_fx_now:
                    for batch in settled_batches.get(island.id, []):
                        batch_good = batch[0]
                        cap = island.policy.price_cap.get(batch_good) if controlled else None
                        floor = island.policy.price_floor.get(batch_good) if controlled else None
                        fixed = official.get(batch_good)
                        evaluate_settled_merchant_batch(
                            batch=batch,
                            snap=snap,
                            party_meta=party_meta,
                            fixed=fixed,
                            cap=cap,
                            floor=floor,
                            controlled=controlled,
                            fx_r_now=fx_r_now,
                            prev_fx_r=prev_fx_r,
                            turn=t,
                            island_id=island.id,
                            price_exact=price_exact,
                            clear_fn=orig_clear,
                            late_to_eaters_fn=market_stage._late_to_eaters,
                            set_replaying=set_replaying,
                        )

                trade_obs["merchant_paid"] += int(s.get("trade.merchant", 0) or 0)
                trade_obs["merchant_sold"] += int(s.get("trade.merchant_sold", 0) or 0)
                trade_obs["merchant_gap"] += int(s.get("trade.merchant_gap", 0) or 0)

                # --- 外貨不足による輸入不成立率 ---
                for fac in traders_of(island, config, t):
                    for good, item in traders.goods_of(fac).items():
                        mt = item.get(traders.IMPORT_TRY)
                        if isinstance(mt, list) and len(mt) >= 1 and mt[0] == t:
                            trade_obs["import_try"][good] += 1
                            why = item.get("why")
                            if why == "money":
                                trade_obs["import_short_money"][good] += 1
                            if why in ("money", "fx_priority"):
                                trade_obs["import_short_any"][good] += 1

                # --- 為替張り付き率 & 終盤外貨保有 ---
                cur_fx = {k: int(v) for k, v in fxrates.rates(island).items()}
                prev_fx = prev_fx_rates.get(island.id)
                if prev_fx is not None:
                    for k, e_now in cur_fx.items():
                        e_prev = prev_fx.get(k)
                        if e_prev and e_prev > 0:
                            fx_stability["stick_obs"] += 1
                            if abs(e_now - e_prev) / e_prev >= fx_band * 0.95:
                                fx_stability["stick_hits"] += 1
                prev_fx_rates[island.id] = cur_fx
                if t >= late_start and (cur_fx or s.get("fx.holdings", 0)):
                    rec["late_fx_sum"] += float(s.get("fx.holdings", 0) or 0)
                    rec["late_fx_n"] += 1

                # --- ログ検査（早期不払い・全不払い・小売倒産・商社海運倒産） ---
                turn_defaults = 0
                turn_bank_failures = 0
                for entry in island.log:
                    k = entry.kind
                    args = entry.args or {}
                    if k in ("bond_default", "bond_default_ordered"):
                        lost = int(args.get("amount", 0) or 0)
                        turn_defaults += 1
                        defaults["total_default_events"] += 1
                        defaults["total_default_lost"] += lost
                        if t <= EARLY_END:
                            defaults["early_default_events"] += 1
                            defaults["early_default_lost"] += lost
                    if k in FAIL_KINDS:
                        retail_stats["all_facility_failures"] += 1
                        fac_kind = args.get("facility")
                        if fac_kind in retail_kinds:
                            retail_stats["failures_all"] += 1
                            if k in RETAIL_BANKRUPT_KINDS:
                                retail_stats["bankrupt_only"] += 1
                        if fac_kind in trade_fac_kinds:
                            retail_stats["trade_facility_failures"] += 1

                # --- 安全線 ①: 銀行資本割れ・破綻 ---
                isl_bank_active_n = 0
                isl_bank_nw_sum = 0.0
                isl_bank_min_nw: float | None = None
                isl_bank_req_def = 0.0
                isl_bank_neg_def = 0.0
                for bank in banks.bank_list(island):
                    f = banks.facility_of(island, bank)
                    if f is None:
                        continue
                    failed_turn = f.economy.get("failed")
                    if failed_turn is None:
                        banking["active_bank_turns"] += 1
                        nw = banks.net_worth(island, config, bank, t)
                        loans = banks.loans_of(island, bank)
                        isl_bank_active_n += 1
                        isl_bank_nw_sum += float(nw)
                        if isl_bank_min_nw is None or float(nw) < isl_bank_min_nw:
                            isl_bank_min_nw = float(nw)
                        if nw < 0:
                            banking["capital_negative_turns"] += 1
                            banking["capital_deficit_sum"] += float(-nw)
                            isl_bank_neg_def += float(-nw)
                        if loans > 0:
                            req_cap = reg_ratio * loans
                            if nw < req_cap:
                                banking["under_regulatory_turns"] += 1
                                banking["under_regulatory_deficit_sum"] += float(req_cap - nw)
                                isl_bank_req_def += float(req_cap - nw)
                        elif nw < 0:
                            banking["under_regulatory_turns"] += 1
                            banking["under_regulatory_deficit_sum"] += float(-nw)
                            isl_bank_req_def += float(-nw)
                    elif failed_turn == t:
                        banking["bank_failures_total"] += 1
                        turn_bank_failures += 1

                # --- 島別月次系列（--island-monthly 指定時のみ、long-plan 追跡用） ---
                if island_monthly_enabled:
                    sh_st = shadow_fx.get(island.id)
                    fx_idx_shadow = sh_st["idx"] if sh_st is not None else None
                    fx_raw_end = sh_st["raw"] if sh_st is not None else None
                    if enabled:
                        fx_idx_end = merchant.fx_rate(island)
                        if fx_idx_end != fx_idx_shadow:
                            shadow_fx_mismatch[0] += 1
                    else:
                        fx_idx_end = fx_idx_shadow
                    grain_rec = next((m for m in island.markets if m.good == grain_good), None)
                    grain_p = (
                        int(grain_rec.price)
                        if grain_rec is not None
                        else island.economy.prices.get(grain_good)
                    )
                    food_m = snap.get("food_monthly")
                    food_out: dict[str, Any] | None = None
                    if food_m is not None:
                        f_pid = food_m["pid"]
                        f_sold = 0
                        f_val = 0
                        if f_pid is not None:
                            for batch in settled_batches.get(island.id, []):
                                b_price = int(batch[1])
                                for tr, _b_idx, _s_idx, _b_pid, s_pid in batch[14]:
                                    if tr.seller == MERCHANT and s_pid == f_pid:
                                        f_sold += int(tr.quantity)
                                        f_val += b_price * int(tr.quantity)
                        food_out = {
                            "since": food_m["since"],
                            "locked_fx": food_m["locked_fx"],
                            "locked_anchor": food_m["locked_anchor"],
                            "visit_cpi": food_m["visit_cpi"],
                            "cur_fx": food_m["cur_fx"],
                            "ask": food_m["ask"],
                            "limit": food_m["limit"],
                            "qty": food_m["qty"],
                            "sold": f_sold,
                            "avg_price": round(f_val / f_sold, 2) if f_sold > 0 else None,
                            "cut": food_m["cut"],
                        }
                    island_monthly_rows.setdefault(iid, []).append(
                        [
                            t,
                            round(cur_cpi_stat, 4),
                            fx_idx_end,
                            fx_raw_end,
                            int(grain_p) if grain_p is not None else None,
                            int(round(isl_bank_nw_sum)) if isl_bank_active_n > 0 else None,
                            int(round(isl_bank_min_nw)) if isl_bank_min_nw is not None else None,
                            int(round(isl_bank_req_def)),
                            int(round(isl_bank_neg_def)),
                            turn_bank_failures,
                            food_out,
                        ]
                    )

                # --- 安全線 ③: 低インフレ・高債務（日本型）島別追跡 ---
                if t >= START:
                    rec["post_defaults"] += turn_defaults
                    rec["post_bank_failures"] += turn_bank_failures
                    if infl < 0.03 and (
                        (debt_ratio >= 1.5 and cb_share >= 0.30)
                        or (gdp_m > 0 and cb_bonds >= 12.0 * gdp_m)
                    ):
                        rec["japan_matched"] = True

                # --- 安全線 ④: 品切れ・参考指標 ---
                found = island.economy.ext.get("shortage", {}) or {}
                for good, n_short in found.items():
                    short["turns"][good] += 1
                    if n_short >= LONG_RUN:
                        short["long_turns"][good] += 1

                if t >= START:
                    gdp_watch["island_turns"] += 1
                    if gdp_m < 0:
                        gdp_watch["negative"] += 1
                    if gdp_m > 0:
                        ratio_m = cb_bonds / gdp_m
                        gdp_watch["cb_peak"] = max(gdp_watch["cb_peak"], ratio_m)
                        if cb_bonds > 120.0 * gdp_m:
                            gdp_watch["cb_heavy"] += 1

            # --- 国際貿易（圏・契約）の品目別輸出入量（船積み発生分） ---
            for ship in world.ext.get("trade", {}).get("shipments", []):
                if ship.get("loaded") != t:
                    continue
                qty = sum(q for _, q in ship.get("batches", []))
                good = ship.get("good")
                if not good or qty <= 0:
                    continue
                to_isl = world.islands.get(ship.get("to"))
                from_isl = world.islands.get(ship.get("from"))
                if to_isl is not None and to_isl.has_economy:
                    trade_obs["bloc_import_qty"][good] += qty
                if from_isl is not None and from_isl.has_economy:
                    trade_obs["bloc_export_qty"][good] += qty

            if t % EVERY == 0:
                rows.extend(_rows(world))
            clear_inputs.clear()
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    try:
        code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    finally:
        simulate.load_game = original
        auction.clear = orig_clear

    islands_summary = {
        iid: {
            "regime": rec["regime"],
            "japan_matched": rec["japan_matched"],
            "post_defaults": rec["post_defaults"],
            "post_bank_failures": rec["post_bank_failures"],
            "last_cpi": rec["last_cpi"],
            "last_debt": rec["last_debt"],
            "last_ann_gdp": rec["last_ann_gdp"],
            "late_fx_holdings_mean": (
                rec["late_fx_sum"] / rec["late_fx_n"] if rec["late_fx_n"] > 0 else None
            ),
        }
        for iid, rec in sorted(islands_metrics.items(), key=lambda kv: int(kv[0]))
    }

    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "gdp_watch": gdp_watch,
        "islands": islands_summary,
        "banking": banking,
        "defaults": defaults,
        "retail": retail_stats,
        "price_exact": price_exact,
        "cpi_decoupled": cpi_decoupled,
        "fx_stability": fx_stability,
        "trade_obs": {k: dict(v) if isinstance(v, Counter) else v for k, v in trade_obs.items()},
        "common_ref": common_ref,
        "receiver_limits": RECEIVER_LIMITS,
        "receiver_budget": RECEIVER_BUDGET,
        "receiver": {
            iid: rec for iid, rec in sorted(receiver_obs.items(), key=lambda kv: int(kv[0]))
        },
    }
    if island_monthly_enabled:
        out["island_monthly"] = {
            "columns": [
                "t",
                "cpi",
                "fx_idx",
                "fx_raw",
                "grain_p",
                "bank_nw",
                "bank_min_nw",
                "bank_req_def",
                "bank_neg_def",
                "bank_fail",
                "food",
            ],
            "meta": {
                "cpi": "island.stats.cpi (100 base)",
                "fx_idx": (
                    "chained effective fx index x10000 at turn end "
                    "(shadow-computed identically on OFF arm)"
                ),
                "fx_raw": "geometric mean of merged direct+inverse fx rates x10000 at turn end",
                "grain_p": f"market price of {grain_good_box[0]}",
                "bank_nw": "sum of active banks net_worth (None if no active bank)",
                "bank_min_nw": "min of active banks net_worth (None if no active bank)",
                "bank_req_def": "sum of regulatory capital deficit across active banks",
                "bank_neg_def": "sum of negative net_worth deficit across active banks",
                "bank_fail": "count of banks failed on this turn",
                "food": (
                    "food_merchant dict when active or order placed (including sold==0), else None"
                ),
                "shadow_fx_mismatch": shadow_fx_mismatch[0],
            },
            "islands": {
                iid: recs
                for iid, recs in sorted(island_monthly_rows.items(), key=lambda kv: int(kv[0]))
            },
        }
    with open(f"{name}.w203.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
