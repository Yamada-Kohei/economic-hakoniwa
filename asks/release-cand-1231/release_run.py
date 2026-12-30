"""長い世界を、その版の既定の設定のまま 1 本回して数える台本（記録だけ。合格線は無い）。

今の本番の版と、次に本番へ出す版を、同じ世界（場面と種）で比べるための物。設定は 1 つも替えない。
数え方は w364_dig.py と同じ（崩れ・倒産・飢え・停電・失業・買えなかった割合・実質 GDP・人口・物価）。
w364_dig.py は、測りの版の切り替えを確かめて置く作りなので、ここではその 2 つを働かないようにする。
民営の段階工事（機械化）の着工・完成・倒産も、grade_watch.py で一緒に数える（読むだけ）。

    python release_run.py --scenario plan --seed 1 --turns 500 --name rel-cand-plan-s1
"""

from __future__ import annotations

import sys

import grade_watch
import w364_dig as dig
from hakoniwa_core import autoplan

dig.EXPECTED = ()  # 古い版と新しい版で、ある切り替えが違う
dig.ARMS = {"now": ("", "")}
dig.set_switch = lambda raw, path, value: None  # 何も替えない
# 記録の switches の欄に残すだけの、どの版にもある設定
dig.CAP_SWITCH, dig.STEADY_SWITCH = "power.good", "market.inventory_turns"

# 今の本番の版に無い、電気料金の上限の見直し（GT-51）の道具。記録の欄を空にするだけで、
# 計算は使わない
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
    if not name:
        raise SystemExit("--name が要る")
    counts = grade_watch.install()
    code = dig.main([*argv, "--arm", "now"])
    grade_watch.save(counts, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
