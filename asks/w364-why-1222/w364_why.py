"""商社が売れている輸入の仕入れを止めない決まり（FX-111、trade.steady_import、台帳 W-364）の測り
w364-steady-import-1222 で、崩れ（品切れと取引なし）が 326 → 381 件に増えたわけを数え、直した形と、停電
（W-254）の次の版の候補を比べる、記録だけの回し。合格線は無い。計算は変えない（trial.diff の試しの切り替えは、
腕で入にしたときだけ効く）。

腕（--arm。ARMS の切り替えを入れる。書いていない物は切）:

- off: どれも切。w364-steady-import-1222 の off と同じ計算（わけの欄だけが増える）
- steady2: 直した FX-111 だけ（3 ターン売れなければ取り分を捨て、1 単位に届かない端数は値段を問わず売り切る）
- land: 2 社目からの民営の商社を、空いたオフィス街がなければ空いた平地にも開く（trade.entry_open_land、W-368）だけ
- next: steady2 ＋ land（次の合否の測りの候補）
- pw: next ＋ 電気料金の上限の見直し（GT-51）＋ 発電所の雇い方の試し（同じ割合・余裕 3 割・多めの募集）
- pwi: pw ＋ 民営の参入の原料の空き（FM-15）で、商社が輸入している原料は増やせると見る試し

書く物: w364_dig.py の {name}.dig.json（前の測りと同じ欄。線 1 の止まり・線 5 の商社の倒産・停電のわけも）と、
{name}.why.json（stockwhy.py の cells・counted・gap・made・stuck・spells・episodes・opened・failed と、下の
load・goods）。

load: "体制|50 ターンの区切り" → [商社×ターン, 扱える重さの和, 手元の輸出の荷の重さの和, 割り振った輸入の
重さの和, 輸入の注文のどれかが重さで縮んだ数, 輸出の荷だけで重さが埋まった数, どれかが外貨で縮んだ数]
goods: "体制|区切り|財" → [注文を出そうとした商社×ターン, 重さで縮んだ数, うち 0 になった数, 外貨で縮んだ数,
うち 0 になった数, 割り振った重さ, 続けている数, 手元の輸出の荷の重さ]

    python w364_why.py --scenario plan --seed 1 --turns 500 --name w364why-next-plan-s1 --arm next
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import stockwhy
import w364_dig as dig

import hakoniwa_core.modules.trade as trade_mod
from hakoniwa_core import simulate, stock
from hakoniwa_core.trade import traders

STEADY = "trade.steady_import"
CAP_REVIEW = "autoplan.power_cap_review"
LAND = "trade.entry_open_land"
# 腕で替える切り替えの、土台の値（どれも今のままの計算。firms と power の物は trial.diff が足す試し）
TRIAL: dict[str, Any] = {
    LAND: False,
    "firms.entry_counts_imports": False,
    "power.staffing_rule": "capacity",
    "power.reserve": 0.15,
    "power.rehire": False,
}
STAFF = {"power.staffing_rule": "share", "power.reserve": 0.3, "power.rehire": True}
NEXT = {STEADY: True, LAND: True}
ARMS: dict[str, dict[str, Any]] = {
    "off": {},
    "steady2": {STEADY: True},
    "land": {LAND: True},
    "next": NEXT,
    "pw": NEXT | {CAP_REVIEW: True} | STAFF,
    "pwi": NEXT | {CAP_REVIEW: True, "firms.entry_counts_imports": True} | STAFF,
}


def main(argv: list[str]) -> int:
    name, _ = dig.take(argv, "--name")
    arm, _ = dig.take(argv, "--arm")
    extra, argv = dig.take(
        argv, "--set"
    )  # 手元の試しの切り替え（名前=値,名前=値）。測りでは使わない
    if not name or arm not in ARMS:
        raise SystemExit(f"--name と --arm {'|'.join(ARMS)} が要る")
    want = dict(ARMS[arm])
    for part in filter(None, (extra or "").split(",")):
        k, v = part.split("=")
        want[k] = json.loads(v)
    out: dict[str, Any] = {"arm": arm, "trial": {}, "load": {}, "goods": {}}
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
            for f in traders.traders_of(island, self.config, self.turn):
                cap = traders.capacity(self.config, f)
                held = moved = 0
                short = money = 0
                for good, item in traders.goods_of(f).items():
                    key = f"{regime}|{block}|{good}"
                    if item.get("dir") == traders.EXPORT:
                        weight = trade_mod.weight(self.defs, good, stock.total(f.stock, good))
                        held += weight
                        if weight:
                            out["goods"].setdefault(key, [0] * 8)[7] += weight // 1000
                    got = self.alloc.get((i, f.id, good))
                    if got is None:
                        continue
                    unit = traders.unit_weight(self.defs, good)
                    weight = got.qty * unit // traders.QUANTITY_SCALE
                    moved += weight
                    row = out["goods"].setdefault(key, [0] * 8)
                    row[0] += 1
                    if got.why == trade_mod.WHY_CAPACITY:
                        short += 1
                        row[1] += 1
                        row[2] += got.qty <= 0
                    elif got.why == trade_mod.WHY_MONEY:
                        money += 1
                        row[3] += 1
                        row[4] += got.qty <= 0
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
