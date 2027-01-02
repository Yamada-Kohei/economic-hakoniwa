"""国営企業の上場と国の持ち株（SM-27・SM-28、`stocks.state_firms`、台帳 W-53 の段 2a）の切と入を、長い世界で 1 本
回して数える。

- off: 切（main の今の形）
- on: 入（財政再建の国が、標準の計画の命令で、取引所を開いて黒字の国営の施設を上場する）

数えは、版どうしの比べと同じ w364_dig.py（崩れ・倒産・飢え・停電・失業・買えなかった割合・実質 GDP・人口・物価）と、
state_watch.py（上場した国営の会社 1 つずつの記録、売った代金、財政再建の月、ほかの会社の公募と参入、取引所）。

    python state_run.py --arm on --scenario plan --seed 391 --turns 500 --name st-on-plan-s391
"""

from __future__ import annotations

import sys

from hakoniwa_core import autoplan

import state_watch
import w364_dig as dig

dig.EXPECTED = ()
dig.ARMS = {"now": ("", "")}
dig.set_switch = lambda raw, path, value: (
    None
)  # ここでは何も替えない（切り替えは state_watch が置く）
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
    out = state_watch.install(arm == "on")
    code = dig.main([*rest, "--arm", "now"])
    state_watch.save(out, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
