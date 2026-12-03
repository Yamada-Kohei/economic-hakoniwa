"""使った額（spent.<項目>）の系列の名前: 予算の外の支出も言葉の表にあり、英語でも訳される。"""

import pytest
from django.utils import translation

from server.web import reports


@pytest.mark.django_db
def test_spent_names_cover_payers_outside_the_budget():
    """貿易（trade）・契約で売る分の買い足し（contract_supply）・項目のない支出（空）に名前がある。"""
    for item in ("trade", "contract_supply", ""):
        assert reports.budget_name(item) in {str(v) for v in reports.SPENT_NAMES.values()}
    with translation.override("en"):
        for item in ("trade", "contract_supply", ""):
            name = reports.budget_name(item)
            assert name.isascii(), (item, name)
            label, _unit = reports.stat_label(f"spent.{item}")
            assert label.startswith("Amount Used")
