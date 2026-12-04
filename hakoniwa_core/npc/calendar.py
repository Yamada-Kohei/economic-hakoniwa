"""NPC ユーザーの暦: いつ何を決めるか（年の方針・3 か月ごと・毎月・割り込み）。

現実の政府は予算と税を年に 1 回決め（計画経済は 5 か年計画で途中はあまり直さない）、月ごとに手を
打つのは飢饉・暴動・戦争のような危機のときだけです（会議の「現実の国」の立場）。ここはその間隔を
1 か所で決めるだけで、何を決めるかは係（ministry）が持ちます。
"""

from __future__ import annotations

from dataclasses import dataclass

from hakoniwa_core.dates import TURNS_PER_YEAR, month_of, year_index

QUARTER = 3  # 3 か月ごとの見直しの間隔（ターン）
PLAN_YEARS = 5  # 計画経済の計画の年数（5 か年計画）


@dataclass(frozen=True)
class Calendar:
    """ターン turn（これから処理する月）の暦。"""

    turn: int

    @property
    def month(self) -> int:
        return month_of(self.turn)

    @property
    def year(self) -> int:
        """暦の最初の年を 0 と数えた年。"""
        return year_index(self.turn)

    @property
    def year_start(self) -> bool:
        """年の方針を決める月（暦の 1 月）。"""
        return self.month == 1

    @property
    def quarter_start(self) -> bool:
        """3 か月ごとの見直しの月（1・4・7・10 月）。"""
        return (self.month - 1) % QUARTER == 0

    @property
    def plan_start(self) -> bool:
        """計画経済の 5 か年計画を立て直す月（5 年ごとの 1 月）。"""
        return self.year_start and self.year % PLAN_YEARS == 0

    def months_until_year_start(self) -> int:
        return (TURNS_PER_YEAR - self.month + 1) % TURNS_PER_YEAR
