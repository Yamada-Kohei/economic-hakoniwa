"""設備の世代（FM-90 `equipment.generations.enabled`、台帳 W-534）の切と、入の 2 つの形を、長い世界で 1 本回して数える。

腕は 3 つ:

- off: 切り替えが切
- on1: 入。公定価格の原価は、設備の新しさを見ない（1 回目の下見の入と同じ計算）
- on2: 入。公定価格の原価も、島の施設の年式の係数で割る

数えは、版どうしの比べと同じ w364_dig.py（崩れ・倒産・飢え・停電・失業・買えなかった割合・実質 GDP・人口・物価）と、
gen_watch.py（一人当たりの実質の所得・年式・作り直し・お金の流れ）。

    python gen_run.py --arm on2 --scenario plan --seed 381 --turns 500 --name w534n-on2-full-plan-s381
"""

from __future__ import annotations

import sys

import gen_watch
import w364_dig as dig
from hakoniwa_core import autoplan
from hakoniwa_core.economy import generations

dig.EXPECTED = ()
dig.ARMS = {"now": ("", "")}
dig.set_switch = lambda raw, path, value: None  # ここでは何も替えない（切り替えは gen_watch が置く）
dig.CAP_SWITCH, dig.STEADY_SWITCH = "power.good", "market.inventory_turns"  # 記録の欄に残すだけ

# 無くなった道具（電気料金の上限の見直し、GT-51）。記録の欄を空にするだけで、計算は使わない
for name, value in {
    "POWER_CAP_ROOM": 1.25,
    "POWER_CAP_KEY": "power_cap_seen",
    "_thermal_cost": lambda *args: None,
    "_short_at_cap": lambda *args: False,
    "_power_site": lambda *args: None,
}.items():
    if not hasattr(autoplan, name):
        setattr(autoplan, name, value)


def main(argv: list[str]) -> int:
    name, _ = dig.take(argv, "--name")
    arm, rest = dig.take(argv, "--arm")
    if not name or arm not in ("off", "on1", "on2"):
        raise SystemExit("--name と --arm off|on1|on2 が要る")
    if arm == "on1":  # 公定価格の原価だけ、設備の新しさを見ない形に戻す（ほかは on2 と同じ）
        generations.cost_gains = lambda *args: {}
    out = gen_watch.install(arm != "off")
    code = dig.main([*rest, "--arm", "now"])
    gen_watch.save(out, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
