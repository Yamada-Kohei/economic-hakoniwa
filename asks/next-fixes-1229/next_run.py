"""次に入にする直しを、新しい main の上で長い世界に当てて数える台本（next-fixes-1229。記録だけ）。

腕（--arm。どれも main 7856dfcc5 の既定に、下に書いた切り替えだけを替える）:

- now: 何も替えない（small の種 1 の 1 本だけ。release-cand-1229 と同じ計算になる事の確かめ）
- fuel: 停電の直しの形（W-254）。商社が仕入れを続ける決まり（FX-111）は、発電所の燃料だけに当てる
- needs: fuel に、商社の仕入れ（W-364）を足した形（W-430 で選んだ形）。続ける決まりをみなの財に当てる。ただし、島の
  作り手がいつもの買いを作れる財と、島に作り手のいるぜいたく品と耐久財は続けない。圏の指値は、取り分を引いたまま
- grade: 民営の段階工事（機械化など）の採算と融資の審査を、今の売れ行きと市場の余地で見る（FM-99、W-390）だけ

数え方は w364_dig.py（release-cand-1229 と同じ欄）と grade_watch.py（段階工事の着工・完成・倒産）。どちらも読むだけ。

    python next_run.py --scenario plan --seed 1 --turns 500 --name nx-fuel-plan-s1 --arm fuel
"""

from __future__ import annotations

import json
import sys
from typing import Any

import grade_watch
import w364_dig as dig

from hakoniwa_core import simulate

FUEL: dict[str, Any] = {
    "power.staffing.enabled": True,  # MK-57: 発電所が要る人数を雇う
    "power.staffing.engineers": True,  # MK-57 の 4 版: 技術者の席
    "power.fuel_reserve_in_demand": True,  # FM-97: 備えの買い足しを、商社の狙う量に数える
    "power.fuel_reserve_prepay": True,  # FM-97: 2 か月目の燃料の代金を残さない
    "autoplan.power_cap_review": True,  # GT-51: 電気料金の上限の見直し
    "firms.entry_counts_imports": True,  # FM-96: 輸入している燃料には空きがあると見る
    "trade.steady_import": True,  # FX-111: 売れている輸入の仕入れを続ける
    "trade.steady_goods": ["coal", "fuel"],  # FX-111 を当てる財（空ならみなの財）
    "trade.trader_expand": True,  # W-308: 商社の建て増し
    "loans.trade_rollover": True,  # BK-59: 輸入の運転資金の借り換え
}
NEEDS = FUEL | {
    "trade.steady_goods": [],
    "trade.steady_keep_cut": True,
    "trade.steady_home_cover": 1.0,
    "trade.steady_luxury_cover": 0.01,
}
ARMS: dict[str, dict[str, Any]] = {
    "now": {},
    "fuel": FUEL,
    "needs": NEEDS,
    "grade": {"firms.grade_expected_sales": True},
}
# 土台の値。違う版に当てたら止める
BASE: dict[str, Any] = {path: type(value)() for path, value in FUEL.items()} | {
    "trade.steady_keep_cut": False,
    "trade.steady_home_cover": 0.0,
    "trade.steady_luxury_cover": 0.0,
    "trade.steady_gap_only": False,
    "firms.grade_expected_sales": False,
    "power.household_curve": False,
    "market.works_keep_needed": False,
    "market.food_ask_by_demand": True,
}


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm now|fuel|needs|grade が要る")
    on = "power.staffing.enabled" in ARMS[arm]
    dig.ARMS = {arm: (on, on)}  # dig が自分で置くのは、上限の見直しと仕入れの 2 つ
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_, value in BASE.items():
            if game.config.get(path_) != value:
                raise SystemExit(
                    f"土台が違う: {path_} = {game.config.get(path_)!r}（{value!r} のはず）"
                )
        for path_, value in ARMS[arm].items():
            dig.set_switch(game.config.raw, path_, value)
        used.update({path_: game.config.get(path_) for path_ in BASE})
        return game

    simulate.load_game = load_game
    counts = grade_watch.install()
    code = dig.main(argv)
    if code == 0:  # どの切り替えで回したかを、出力に残す
        with open(f"{name}.dig.json", encoding="utf-8") as fh:
            out = json.load(fh)
        out["switches"] = used | out["switches"]
        with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
        grade_watch.save(counts, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
