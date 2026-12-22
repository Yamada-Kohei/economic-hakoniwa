"""商社が売れている輸入の仕入れを止めない決まり（FX-111、trade.steady_import、台帳 W-364）の次の形を、停電
（W-254）の次の版と一緒に比べる、記録だけの回し。合格線は無い。腕で入にするのは、どれも既定が切の切り替え。

腕（--arm。書いていない物は切）:

- off: どれも切
- ex: FX-111 ＋ 商社の建て増し（trade.trader_expand、W-308 の 2 版。規模 2 まで）
- xr: ex ＋ 商社の運転資金の借り換え（loans.trade_rollover、BK-59）
- x4: xr で、建て増しを規模 4 まで
- pw: xr ＋ 電気料金の上限の見直し（autoplan.power_cap_review、GT-51）＋ 発電所の雇い方（power.staffing、MK-57）
- st（FX-111 だけ）・ro（FX-111 ＋ BK-59）・offro（BK-59 だけ）は、手元の短い試しのための腕

書く物: w364_dig.py の {name}.dig.json（前の測りと同じ欄。線 1 の止まり・線 5 の商社の倒産・停電のわけも）と、
{name}.why.json（stockwhy.py の cells・counted・gap・made・stuck・spells・episodes・opened・failed と、下の
load・goods・sizes）。

load: "体制|50 ターンの区切り" → [商社×ターン, 扱える重さの和, 手元の輸出の荷の重さの和, 割り振った輸入の
重さの和, 輸入の注文のどれかが重さで縮んだ数, 輸出の荷だけで重さが埋まった数, どれかが外貨で縮んだ数]
goods: "体制|区切り|財" → [注文を出そうとした商社×ターン, 重さで縮んだ数, うち 0 になった数, 外貨で縮んだ数,
うち 0 になった数, 割り振った重さ, 続けている数, 手元の輸出の荷の重さ]
sizes: "体制|区切り" → [島×ターン, 商社の数の和, 規模の和, 規模 2 以上の商社の数の和]

    python w364_why.py --scenario plan --seed 1 --turns 500 --name w364f3-xr-plan-s1 --arm xr
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import hakoniwa_core.modules.trade as trade_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.trade import traders

import stockwhy
import w364_dig as dig

STEADY = "trade.steady_import"
CAP_REVIEW = "autoplan.power_cap_review"
LAND = "trade.entry_open_land"
EXPAND = "trade.trader_expand"
ROLL = "loans.trade_rollover"
MAX_SIZE = "trade.trader_max_size"
# 腕で替える切り替えの、土台の値（どれも今のままの計算）
TRIAL: dict[str, Any] = {
    LAND: False,
    EXPAND: False,
    ROLL: False,
    MAX_SIZE: 2,
    "power.staffing.enabled": False,
}
STAFF = {"power.staffing.enabled": True}
ARMS: dict[str, dict[str, Any]] = {
    "off": {},
    "st": {STEADY: True},
    "ex": {STEADY: True, EXPAND: True},
    "ro": {STEADY: True, ROLL: True},
    "xr": {STEADY: True, EXPAND: True, ROLL: True},
    "x4": {STEADY: True, EXPAND: True, ROLL: True, MAX_SIZE: 4},
    "offro": {ROLL: True},
    "pw": {STEADY: True, EXPAND: True, ROLL: True, CAP_REVIEW: True} | STAFF,
}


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
    path = f"{name}.why.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code if os.path.exists(path) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
