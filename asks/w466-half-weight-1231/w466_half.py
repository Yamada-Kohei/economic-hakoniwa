"""w466-half: 国営の商社の扱える重さを、どの腕でも半分にして、FX-131 の分け方を 3 つ比べる（形を決めるための調べ。入にするかの判定ではない）。

- --form none（FX-131 は切）・share（入。燃料と主食を、見込みの重さの割合で分ける。PR の形）・first（燃料の分を主食より先に空ける形。下書き）
- どの腕も FM-105（発電所の備えの買い足しを国営の商社にも見せる）は入。ほかの商社の重さは変えない
- 世界と数え方は w466_new_probe.py（--kind new）と w466_copy_probe.py（--kind copy）のまま

    python w466_half.py --form none|share|first --kind new --scenario small --seed 81 --turns 500 --name w466h-share-small-s81
"""

from __future__ import annotations

import sys

from hakoniwa_core.modules import trade as stage
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.trade import fx_priority, traders

FUELS = frozenset(("coal", "fuel", "crude_oil"))  # 外貨を使う順の 1 段の財のうち、食べ物でない物


def fuel_first(self, island, f, good, want, left):
    """_Round._weight_share の代わり: 燃料の分を主食より先に空け、燃料どうし・主食どうしは見込みの重さの割合で分ける。"""
    slot = f.id + island.id * 10**6
    queue = self.weight_queue.get(slot)
    if not queue:
        return left
    fuel = sum(w for (_, g), w in queue.items() if g in FUELS)
    food = sum(queue.values()) - fuel
    if fx_priority(self.defs, good) != 1:
        return max(0, left - fuel - food)
    mine = stage.weight(self.defs, good, want)
    if self.weight_now.get(slot, 0) > 0:
        mine = min(mine, self.weight_now[slot])
    room, ahead = (left, fuel) if good in FUELS else (max(0, left - fuel), food)
    if mine + ahead <= room:
        return room - ahead
    return room * mine // (mine + ahead) if mine + ahead > 0 else room


def main(argv: list[str]) -> int:
    form = argv[argv.index("--form") + 1]
    kind = argv[argv.index("--kind") + 1]
    if form not in ("none", "share", "first") or kind not in ("new", "copy"):
        raise SystemExit("--form none|share|first と --kind new|copy が要る")
    rest = [a for n, a in enumerate(argv) if a not in ("--form", "--kind") and (n == 0 or argv[n - 1] not in ("--form", "--kind"))]
    whole = traders.capacity
    assert callable(whole) and hasattr(stage._Round, "_weight_share") and hasattr(stage._Round, "_take_weights")
    traders.capacity = lambda config, f=None: whole(config, f) // (2 if f is not None and f.owner == OWNER_STATE else 1)
    if form == "first":
        stage._Round._weight_share = fuel_first
    if kind == "new":
        import w466_new_probe as probe
    else:
        import w466_copy_probe as probe
    return probe.main(["--arm", "fuel" if form == "none" else "both", *rest])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
