"""貿易の段の中で、段の本体と契約の荷の船（carriage.py）が一緒に使う物。"""

from __future__ import annotations

from dataclasses import dataclass

from hakoniwa_core import ledger
from hakoniwa_core.economy import Payer

GOV_ITEM = (
    "trade"  # 政府が貿易（契約・運賃・使用料）に払うお金の項目（どの項目にも取り置いていない国庫）
)


def gov_payer() -> Payer:
    return Payer(ledger.GOV, GOV_ITEM)


@dataclass(frozen=True)
class ForeignCarrier:
    """外国の船会社（FX-88）。どの島でもないので id は -1。"""

    id: int = -1


FOREIGN = ForeignCarrier()
