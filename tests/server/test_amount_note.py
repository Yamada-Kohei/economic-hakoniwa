"""額を入れた後に通貨が替わったら知らせる注意（UI-131）のために、画面が渡す物。欄の動きは
tests/js/amount-note.test.mjs と tests/js/contract-currency.test.mjs。"""

from __future__ import annotations

import html
import json
import re

import pytest
from django.test import override_settings

from server.web import display
from tests.server.test_trade import _trading_world

pytestmark = pytest.mark.django_db

FORM = re.compile(r'<form [^>]*data-order="(\w+)".*?</form>', re.S)
FIELD = re.compile(r'<(?:input|select) name="(\w+)"')
NOTE = re.compile(  # 額の欄の見出しの中の、額の欄と注意
    r'<label>[^<]*<input name="(\w+)"[^>]*>\s*<span class="warning amount-note"([^>]*)>'
)
TREATY = {  # 条約の提案の、額の欄 → その通貨を決める欄
    "amount": ["partner", "payer", "currency"],
    "contract_price": ["partner", "contract_seller", "contract_currency"],
    "peg_rate": ["partner", "peg_pegger"],
    "aid_amount": ["partner", "aid_payer", "aid_currency"],
}


def test_amounts_in_a_currency_set_by_another_field_have_a_note(client, world):
    own, _, _ = _trading_world(client)
    pages = {
        "/hall/": {"propose_treaty": TREATY},
        f"/islands/{own.id}/diplomacy/": {"propose_treaty": TREATY},
        f"/islands/{own.id}/trade/": {"propose_contract": {"price": ["partner", "currency_of"]}},
        f"/islands/{own.id}/trade/contracts/": {"send_aid": {"amount": ["partner", "currency_of"]}},
        f"/islands/{own.id}/fx/": {
            "set_fx_intervention": {"amount": ["currency"]},
            "set_fx_peg": {"rate": ["currency"]},
            "set_foreign_bonds": {"amount": ["issuer"]},
        },
    }
    names = {str(i): name for i, name in display.currency_names().items()}
    for url, orders in pages.items():
        page = client.get(url).content.decode()
        forms = {m[1]: m[0] for m in FORM.finditer(page) if NOTE.search(m[0])}
        assert forms.keys() == orders.keys(), url
        for kind, amounts in orders.items():
            found = dict(NOTE.findall(forms[kind]))
            assert found.keys() == amounts.keys(), (url, kind)
            assert all("「{was}」から「{now}」に替わりました" in text for text in found.values())
            fields = FIELD.findall(forms[kind])
            for amount, deciders in amounts.items():  # 上から順に入れる間に知らせない
                assert all(fields.index(d) < fields.index(amount) for d in deciders), amount
        [handed] = re.findall(r'<script id="currency-names"[^>]*>(.*?)</script>', page)
        assert json.loads(handed) == names, url
        with override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")]):
            english = NOTE.findall(client.get(url, HTTP_ACCEPT_LANGUAGE="en").content.decode())
        assert len(english) == sum(map(len, orders.values())), url
        for _, text in english:
            assert "changed from {was} to {now}" in html.unescape(text), url
