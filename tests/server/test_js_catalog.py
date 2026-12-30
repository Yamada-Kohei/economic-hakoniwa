"""JS の文言の訳を渡す仕組み（/jsi18n/、docs/i18n.md の JS の節）を確かめる。

Python 側と同じ server/locale の訳を、Django の JavaScriptCatalog で
JS の gettext / ngettext / interpolate へ渡す。自分たちの訳ファイルが
無い間は、JS 側では文言そのもの（日本語）がそのまま出る。
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext
from django.utils.translation.trans_real import DjangoTranslation

from server.game import get_game


@pytest.mark.django_db
def test_javascript_catalog_serves_gettext_library():
    response = Client().get(reverse("javascript-catalog"))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/javascript")
    body = response.content.decode("utf-8")
    # JS 側の gettext 一式が定義され、グローバルへ出ている。
    assert "django.gettext = function" in body
    assert "django.ngettext = function" in body
    assert "django.interpolate = function" in body
    assert "globals.gettext = django.gettext" in body
    # 自分たちの訳ファイルはまだ無いので、見本の文言はカタログに無い
    # （JS 側では文言そのもの＝日本語がそのまま出る）。カタログに入っている
    # のは Django 本体の djangojs の訳だけ。
    assert "未読の公電 %(count)s" not in body


@pytest.mark.django_db
def test_base_template_loads_catalog_before_scripts():
    response = Client().get("/")
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    catalog_tag = '<script src="/jsi18n/"></script>'
    assert catalog_tag in body
    # gettext を使うスクリプト（module は遅れて実行される）より前に読み込む。
    assert body.index(catalog_tag) < body.index("js/theme.js")


JS_DIR = Path(__file__).resolve().parents[2] / "server/static/js"
LOCALE_DIR = settings.LOCALE_PATHS[0]


@pytest.mark.parametrize("lang", sorted(p.name for p in LOCALE_DIR.iterdir()))
def test_names_the_scripts_compare_match_the_server(lang):
    """JS は、サーバーが訳した数の単位と産業の名前を、自分のカタログの訳と比べて見分ける（W-361）。
    訳がずれると、エラーにならずに外れる（英語で「1 tons」になる・産業の表の並びが崩れる）。"""
    defs = get_game().defs
    js = DjangoTranslation(lang, domain="djangojs", localedirs=[str(LOCALE_DIR)])

    source = (JS_DIR / "reports/common.js").read_text(encoding="utf-8")
    known = re.findall(r'case gettext\("([^"]+)"\)', source)
    assert " トン" in known and "人" in known
    names = defs.locales[lang]["units"]  # 財の単位（units.yaml）
    units = {f" {ja}": f" {names[unit]}" for unit, ja in defs.locales["ja"]["units"].items()}
    # 訳すと変わる財の単位は、どれも JS が見分ける（m³ のように訳しても同じ物は、数で変わらない）
    assert {ja for ja, name in units.items() if name != ja} <= set(known)
    with override_settings(LANGUAGES=[("ja", "日本語"), (lang, lang)]), translation.override(lang):
        for unit in known:
            sent = {units[unit]} if unit in units else set()
            if gettext(unit) != unit or not sent:  # 統計の単位（人・か月分など）は Python 側の訳
                sent.add(gettext(unit))
            assert sent == {js.gettext(unit)}, unit

    source = (JS_DIR / "help-chain.js").read_text(encoding="utf-8")
    order = {
        js.pgettext("産業の分類", n)
        for n in re.findall(r"pgettext\('産業の分類','([^']+)'\)", source)
    }
    assert order == {defs.name("industries", i, lang) for i in defs.industries()}
