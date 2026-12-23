"""e35-fresh-1223: 鉄くずと都市鉱山（FM-88、recycling.enabled）の入と切を、新しい種で比べる回しの台本。計算は変えない
（数えて書き出すだけ）。

前の 2 つの包みの台本を、中身を変えずに 1 回の回しで両方動かす。

- freight_probe.py（lf1-combo-1223 の物）: 鉄くずの集まり方・実質 GDP・人口・物価・食べられた割合。<名前>.lf1c.json
- wave_probe.py（e35-wave-why-1223 の物）: 自動車部品・自動車・アルミを作る施設、圏の売り、商社の動き。<名前>.wave.json

重さの運賃（freight.weight）はどの回しも入。変えるのは鉄くずと都市鉱山の切り替えだけ。

    python fresh_probe.py --arm off|on --scenario plan --seed 5 --turns 500 --name e35f-on-full-plan-s5
"""

from __future__ import annotations

import sys

import freight_probe
import wave_probe
from hakoniwa_core import simulate


def main(argv: list[str]) -> int:
    arm, rest = freight_probe.take(argv, "--arm")
    name, rest = freight_probe.take(rest, "--name")
    if arm not in ("off", "on") or not name:
        raise SystemExit("--arm off|on と --name が要る")
    run = simulate.main

    def with_freight(_args: list[str]) -> int:
        # wave_probe が最後に simulate を呼ぶ所。freight_probe も重ねてから、元の simulate を呼ぶ
        simulate.main = run
        return freight_probe.main(["--arm", "on", "--name", name, *rest])

    simulate.main = with_freight
    return wave_probe.main(["--scrap", arm, "--weight", "on", "--name", name, *rest])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
