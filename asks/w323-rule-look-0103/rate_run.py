"""中央銀行が、政府の命令があるまで政策金利を自分で動かす形（BK-69 `central_bank.rule_until_ordered`、台帳 W-323）の
切と入を、長い世界で 1 本回して数える。

- off: 切（main の今の形。命令が無ければ金利は建国の 3% のまま）
- rule: 入（計画経済の国を除き、独立した中央銀行と同じ式で動く）

数えは、版どうしの比べと同じ w364_dig.py（崩れ・倒産・飢え・停電・失業・買えなかった割合・実質 GDP・人口・物価）と、
rate_watch.py（国債の負担・利払い・金利・物価の上がり方・預金・為替）。

    python rate_run.py --arm rule --scenario plan --seed 386 --turns 500 --name rr-rule-plan-s386
"""

from __future__ import annotations

import sys

import rate_watch
import w364_dig as dig
from hakoniwa_core import autoplan

dig.EXPECTED = ()
dig.ARMS = {"now": ("", "")}
dig.set_switch = lambda raw, path, value: None  # ここでは何も替えない（切り替えは rate_watch が置く）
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
    if not name or arm not in ("off", "rule"):
        raise SystemExit("--name と --arm off|rule が要る")
    out = rate_watch.install(arm == "rule")
    code = dig.main([*rest, "--arm", "now"])
    rate_watch.save(out, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
