"""設備の世代（FM-90 `equipment.generations.enabled`、台帳 W-534）の切と入を、長い世界で 1 本回して数える。

計算は変えず、game.yaml の切り替え 1 つを、腕で決める。数えは、版どうしの比べと同じ w364_dig.py（崩れ・倒産・飢え・
停電・失業・買えなかった割合・実質 GDP・人口・物価）と、gen_watch.py（一人当たりの実質の所得・年式・作り直し）。

    python gen_run.py --arm on --scenario plan --seed 366 --turns 500 --name w534l-on-full-plan-s366
"""

from __future__ import annotations

import sys

import gen_watch
import w364_dig as dig
from hakoniwa_core import autoplan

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
    if not name or arm not in ("off", "on"):
        raise SystemExit("--name と --arm off|on が要る")
    out = gen_watch.install(arm == "on")
    code = dig.main([*rest, "--arm", "now"])
    gen_watch.save(out, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
