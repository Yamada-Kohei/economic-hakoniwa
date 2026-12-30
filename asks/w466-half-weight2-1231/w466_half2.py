"""w466-half2: FX-131 の分け方を 3 つ比べる（形を決めるための調べ。入にするかの判定ではない）。w466_half.py の、お金の数え方を直した版（ネオン #10347）。

- --form none（FX-131 は切）・share（入。燃料と主食を、見込みの重さの割合で分ける。PR の形）・first（燃料の分と代金を主食より先に空ける形。下書き）
- --weight half（国営の商社の扱える重さを、どの腕でも半分にする）・full（ふつうの重さのまま）。ほかの商社の重さは変えない
- どの腕も FM-105（発電所の備えの買い足しを国営の商社にも見せる）は入
- 世界と数え方は w466_new_probe.py（--kind new）と w466_copy_probe.py（--kind copy）のまま

    python w466_half2.py --form none|share|first --weight half|full --kind new --scenario small --seed 81 --turns 500 --name w466h2-share-small-s81
"""

from __future__ import annotations

import inspect
import sys
import textwrap

from hakoniwa_core.modules import trade as stage
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.trade import fx_priority, traders

# first の形で替えるのは、見込みのお金の縮め方（_plan_weights の終わりの 1 節）と、重さの分け方（_weight_share）だけ。
# 見込みが 0 に縮んだ主食と、見込みの無い財を分ける 1 行（_take_weights）も替える（ネオン #10349）
SAME_RATIO = """        for key, rows in asked.items():
            money, cost = self._import_money(island, *key), sum(row[3] for row in rows)
            for slot, board, load, _ in rows:
                fits = load if cost <= money else load * money // cost
                out.setdefault(slot, {})[board] = fits
"""
FUEL_FIRST = """        for key, rows in asked.items():
            money = self._import_money(island, *key)
            for food in (False, True):
                part = [row for row in rows if ("food" in self.defs.goods[row[1][1]]) == food]
                cost = sum(row[3] for row in part)
                for slot, board, load, _ in part:
                    fits = load if cost <= money else load * money // cost
                    out.setdefault(slot, {})[board] = fits
                money = max(0, money - cost)
"""


def fuel_first(self, island, f, good, want, left):
    """_Round._weight_share の代わり: 燃料の分を主食より先に空け、燃料どうし・主食どうしは見込みの重さの割合で分ける。"""
    slot = f.id + island.id * 10**6
    queue = self.weight_queue.get(slot)
    if not queue:
        return left
    goods = self.defs.goods
    fuel = sum(w for (_, g), w in queue.items() if "food" not in goods[g])
    food = sum(queue.values()) - fuel
    if fx_priority(self.defs, good) != 1:
        return max(0, left - fuel - food)
    mine = stage.weight(self.defs, good, want)
    if (seen := self.weight_now.get(slot)) is not None:
        mine = min(mine, seen)
    room, ahead = (max(0, left - fuel), food) if "food" in goods[good] else (left, fuel)
    if mine + ahead <= room:
        return room - ahead
    return room * mine // (mine + ahead)


def take(argv: list[str], flag: str, choices: tuple[str, ...]) -> tuple[str, list[str]]:
    i = argv.index(flag)
    if argv[i + 1] not in choices:
        raise SystemExit(f"{flag} は {choices} のどれか")
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    form, rest = take(argv, "--form", ("none", "share", "first"))
    load, rest = take(rest, "--weight", ("half", "full"))
    kind, rest = take(rest, "--kind", ("new", "copy"))
    whole = traders.capacity
    assert callable(whole) and hasattr(stage._Round, "_weight_share") and hasattr(stage._Round, "_take_weights")
    if load == "half":
        traders.capacity = lambda config, f=None: whole(config, f) // (2 if f is not None and f.owner == OWNER_STATE else 1)
    if form == "first":
        for name, old, new in (("_plan_weights", SAME_RATIO, FUEL_FIRST), ("_take_weights", "row.pop(key, 0)", "row.pop(key, None)")):
            text = textwrap.dedent(inspect.getsource(getattr(stage._Round, name)))
            assert text.count(old) == 1  # 直しの版が違えば止める
            made: dict = {}
            exec(compile(text.replace(old, new), "fuel_first", "exec"), stage.__dict__, made)
            setattr(stage._Round, name, made[name])
        stage._Round._weight_share = fuel_first
    if kind == "new":
        import w466_new_probe as probe
    else:
        import w466_copy_probe as probe
    return probe.main(["--arm", "fuel" if form == "none" else "both", *rest])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
