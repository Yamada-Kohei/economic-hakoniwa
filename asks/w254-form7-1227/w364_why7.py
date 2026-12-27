"""停電（台帳 W-254）の直しを、商社の仕入れ（W-364、FX-111）と切り離しても入れられるかと、仕入れを続ける
財をしぼる形を見るための、記録だけの回し（2026-12-27、w254-form7-1227。w364-form6-1227 と同じ台本で、
腕を足した物）。合格線は無い。腕で入にするのは、どれも既定が切の
切り替え。

腕（--arm。書いていない物は切）:

- off: どれも切
- xr: FX-111 ＋ 商社の運転資金の借り換え（loans.trade_rollover、BK-59）＋ 商社の建て増し
  （trade.trader_expand、W-308 の 4 版。規模 2 まで）
- pc: xr ＋ 電気料金の上限の見直し（autoplan.power_cap_review、GT-51）＋ 発電所の雇い方と賃金の
  追いつき（power.staffing、MK-57 の 3 版）
- m1: xr ＋ 続けている財の圏の指値でも、商社の取り分を引く（trade.steady_keep_cut）
- m3: xr ＋ 島の作り手の力で買いたい量に足りる財には、仕入れを続ける決まりを当てない
  （trade.steady_home_cover = 1.0）
- m13: m1 と m3 の両方
- pi: pc ＋ 島の外から運べない財（電気）の参入は、原料を商社が輸入していれば空きがあると見る
  （firms.entry_counts_imports、台帳 W-377）
- p3i: pi ＋ m3 の決まり
- p13i: pi ＋ m1 と m3 の決まり
- pn: 停電の直しだけ（電気料金の上限の見直し GT-51 ＋ 発電所の雇い方 MK-57 ＋ 輸入の石炭の火力の参入
  W-377）。仕入れを続ける決まり・借り換え・建て増しは切
- fn: pn ＋ 仕入れを続ける決まりを、発電所の燃料（石炭と燃料）だけに当てる（trade.steady_only）
- fx: fn ＋ 商社の運転資金の借り換え（BK-59）＋ 商社の建て増し（W-308）
- z3: xr ＋ 島に動ける作り手が 1 つでもある財には、仕入れを続ける決まりを当てない
  （trade.steady_home_cover = 0.0001）
- ro（xr から建て増しを抜いた形）・pw（pc から賃金の追いつきを抜いた形）
- st（FX-111 だけ）・ex（FX-111 ＋ 建て増し）・offro（BK-59 だけ）は、手元の短い試しのための腕

書く物: w364_dig.py の {name}.dig.json（前の測りと同じ欄。線 1 の止まり・線 5 の商社の倒産・停電の
わけも）と、{name}.why.json（stockwhy.py の cells・counted・gap・made・stuck・spells・episodes・
opened・failed、planwatch.py の orders・why・ended・shipped・prices・money と、下の load・goods・
sizes・loans）。

load: "体制|50 ターンの区切り" → [商社×ターン, 扱える重さの和, 手元の輸出の荷の重さの和, 割り振った
輸入の重さの和, 輸入の注文のどれかが重さで縮んだ数, 輸出の荷だけで重さが埋まった数, どれかが外貨で
縮んだ数]
goods: "体制|区切り|財" → [注文を出そうとした商社×ターン, 重さで縮んだ数, うち 0 になった数, 外貨で
縮んだ数, うち 0 になった数, 割り振った重さ, 続けている数, 手元の輸出の荷の重さ]
sizes: "体制|区切り" → [島×ターン, 商社の数の和, 規模の和, 規模 2 以上の商社の数の和]
loans: "体制|区切り|規模" → [商社×ターン, 運転資金の残高の和, 建設資金の残高の和, 荷と外貨の担保の
和, 返済の段で借りた額の和, このターンに返す運転資金の元金の和, 遅れている商社×ターン]

    python w364_why7.py --scenario plan --seed 1 --turns 500 --name w254f7-fn-plan-s1 --arm fn
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import hakoniwa_core.modules.banking as banking_mod
import hakoniwa_core.modules.trade as trade_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.economy import banks, facility_entity
from hakoniwa_core.trade import traders

import planwatch
import stockwhy
import w364_dig as dig

STEADY = "trade.steady_import"
CAP_REVIEW = "autoplan.power_cap_review"
EXPAND = "trade.trader_expand"
ROLL = "loans.trade_rollover"
MAX_SIZE = "trade.trader_max_size"
# 腕で替える切り替えの、土台の値（どれも今のままの計算）
TRIAL: dict[str, Any] = {
    EXPAND: False,
    ROLL: False,
    MAX_SIZE: 2,
    "power.staffing.enabled": False,
    "trade.steady_keep_cut": False,
    "trade.steady_home_cover": 0.0,
    "firms.entry_counts_imports": False,
    "trade.steady_only": [],
}
RAISE = "power.staffing.max_raise"  # power.staffing が入の腕だけに効く
STAFF = {"power.staffing.enabled": True, RAISE: 0}
XR = {STEADY: True, EXPAND: True, ROLL: True}
PC = XR | {CAP_REVIEW: True} | STAFF | {RAISE: 0.1}
M1 = {"trade.steady_keep_cut": True}
M3 = {"trade.steady_home_cover": 1.0}
IMP = {"firms.entry_counts_imports": True}
POWER = {CAP_REVIEW: True} | STAFF | {RAISE: 0.1} | IMP
FUELS = {STEADY: True, "trade.steady_only": ["coal", "fuel"]}
ARMS: dict[str, dict[str, Any]] = {
    "off": {},
    "st": {STEADY: True},
    "ex": {STEADY: True, EXPAND: True},
    "ro": {STEADY: True, ROLL: True},
    "xr": {STEADY: True, EXPAND: True, ROLL: True},
    "x4": {STEADY: True, EXPAND: True, ROLL: True, MAX_SIZE: 4},
    "offro": {ROLL: True},
    "pw": {STEADY: True, EXPAND: True, ROLL: True, CAP_REVIEW: True} | STAFF,
    "pc": PC,
    "m1": XR | M1,
    "m3": XR | M3,
    "m13": XR | M1 | M3,
    "pi": PC | IMP,
    "p3i": PC | IMP | M3,
    "p13i": PC | IMP | M1 | M3,
    "pn": POWER,
    "fn": POWER | FUELS,
    "fx": POWER | FUELS | {EXPAND: True, ROLL: True},
    "z3": XR | {"trade.steady_home_cover": 0.0001},
}


def watch_loans(out: dict[str, Any]) -> None:
    """銀行の返済の段の前後で、商社の運転資金の動きを数える（読むだけ）。"""
    table = out.setdefault("loans", {})
    stage = banking_mod.Banking
    service = stage._service_loans

    def serviced(self, island, ctx, lent):
        rows = {}
        for f in traders.traders_of(island, ctx.config):
            name = facility_entity(f.id)
            loans = banks.loans_by_borrower(island, name)
            due = working = works = 0
            for x in loans:
                left = banks.outstanding(island, x)
                if x.purpose == banks.WORKING:
                    working += left
                    due += min(left, x.installment) if ctx.turn >= x.repay_from else 0
                elif x.purpose == banks.CONSTRUCTION:
                    works += left
            worth = sum(traders.trade_collateral(island, f))
            rows[f.id] = [1, working, works, worth, 0, due, 0]
        lend = banks.lend

        def lending(island_, bank, borrower, amount, purpose, *args, **kwargs):
            if purpose == banks.WORKING and borrower.startswith("fac:"):
                row = rows.get(int(borrower.split(":")[1]))
                if row is not None:
                    row[4] += amount
            return lend(island_, bank, borrower, amount, purpose, *args, **kwargs)

        banks.lend = lending
        try:
            service(self, island, ctx, lent)
        finally:
            banks.lend = lend
        block = (ctx.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        for f in traders.traders_of(island, ctx.config):
            row = rows.get(f.id)
            if row is None:
                continue
            loans = banks.loans_by_borrower(island, facility_entity(f.id))
            row[6] = int(any(x.arrears for x in loans))
            key = f"{dig.group_of(island)}|{block}|{min(2, fac.size_of(f))}"
            total = table.setdefault(key, [0] * 7)
            for i, v in enumerate(row):
                total[i] += v

    stage._service_loans = serviced


def main(argv: list[str]) -> int:
    name, _ = dig.take(argv, "--name")
    arm, _ = dig.take(argv, "--arm")
    # 手元の試しの切り替え（名前=値,名前=値）。測りでは使わない
    extra, argv = dig.take(argv, "--set")
    if not name or arm not in ARMS:
        raise SystemExit(f"--name と --arm {'|'.join(ARMS)} が要る")
    want = dict(ARMS[arm])
    for part in filter(None, (extra or "").split(",")):
        k, v = part.split("=")
        want[k] = json.loads(v)
    out: dict[str, Any] = {"arm": arm, "trial": {}, "load": {}, "goods": {}, "sizes": {}}
    box: dict[str, Any] = {}
    stockwhy.install(out, box)
    planwatch.install(out, box)
    watch_loans(out)
    dig.ARMS = {arm: (bool(want.get(CAP_REVIEW)), bool(want.get(STEADY)))}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_ in sorted((set(TRIAL) | set(want)) - {STEADY, CAP_REVIEW}):
            if path_ in TRIAL and game.config.get(path_) != TRIAL[path_]:
                raise SystemExit(f"土台が違う: {path_} = {game.config.get(path_)!r}")
            if path_ in want:
                dig.set_switch(game.config.raw, path_, want[path_])
            out["trial"][path_] = game.config.get(path_)
        box["config"] = game.config
        box["tradable"] = set(trade_mod.tradable_goods(game.defs))
        return game

    simulate.load_game = load_game
    stage = next(
        c for c in vars(trade_mod).values() if isinstance(c, type) and hasattr(c, "_allocate")
    )
    allocate = stage._allocate

    def allocated(self) -> None:
        allocate(self)
        block = (self.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        for i in self.ids:
            island = self.world.islands[i]
            regime = dig.group_of(island)
            sizes = [fac.size_of(f) for f in traders.traders_of(island, self.config)]
            row = out["sizes"].setdefault(f"{regime}|{block}", [0, 0, 0, 0])
            for k, v in enumerate((1, len(sizes), sum(sizes), sum(x > 1 for x in sizes))):
                row[k] += v
            for f in traders.traders_of(island, self.config, self.turn):
                cap = traders.capacity(self.config, f)
                held = moved = 0
                short = money = 0
                got_of = {}  # 財 → 圏ごとの割り振りの合計（量・わけ）
                for (m_, fid, good, _), a in self.alloc.items():
                    if m_ == i and fid == f.id:
                        q, w = got_of.get(good, (0, None))
                        got_of[good] = (q + a.qty, a.why or w)
                for good, item in traders.goods_of(f).items():
                    key = f"{regime}|{block}|{good}"
                    if item.get("dir") == traders.EXPORT:
                        weight = trade_mod.weight(self.defs, good, stock.total(f.stock, good))
                        held += weight
                        if weight:
                            out["goods"].setdefault(key, [0] * 8)[7] += weight // 1000
                    if good not in got_of:
                        continue
                    qty, why = got_of[good]
                    unit = traders.unit_weight(self.defs, good)
                    weight = qty * unit // traders.QUANTITY_SCALE
                    moved += weight
                    row = out["goods"].setdefault(key, [0] * 8)
                    row[0] += 1
                    if why == trade_mod.WHY_CAPACITY:
                        short += 1
                        row[1] += 1
                        row[2] += qty <= 0
                    elif why == trade_mod.WHY_MONEY:
                        money += 1
                        row[3] += 1
                        row[4] += qty <= 0
                    row[5] += weight // 1000
                    row[6] += traders.is_steady(item)
                row = out["load"].setdefault(f"{regime}|{block}", [0] * 7)
                for k, v in enumerate(
                    (1, cap // 1000, held // 1000, moved // 1000, short > 0, held >= cap, money > 0)
                ):
                    row[k] += v

    stage._allocate = allocated
    code = dig.main(argv)
    planwatch.finish(out)
    path = f"{name}.why.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code if os.path.exists(path) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
