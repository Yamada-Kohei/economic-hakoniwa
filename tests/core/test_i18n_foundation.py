"""訳の土台（docs/i18n.md の「訳の土台」）を確かめる。

- 計算側は Django を読まず、標準ライブラリの gettext で言語を受け取る
  （hakoniwa_core.i18n.set_language）。
- カタログは server/locale に一元化し、画面と計算の両方から拾う
  （tools/i18n/extract_messages.py）。
- 移した文言は、言語を渡さなければ従来どおり日本語のまま出る。
"""

from __future__ import annotations

import gettext
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


pofile = _load("i18n_pofile", REPO / "tools" / "i18n" / "pofile.py")
extract = _load("i18n_extract", REPO / "tools" / "i18n" / "extract_messages.py")

from hakoniwa_core import i18n as core_i18n  # noqa: E402
from hakoniwa_core.autoplan import BLOC_NAMES  # noqa: E402
from hakoniwa_core.trade import currency_labels  # noqa: E402


@pytest.fixture()
def en_locale(tmp_path, monkeypatch):
    """小さな英語カタログを臨時の置き場に作り、計算側の置き場を差し替える。"""
    po = (
        'msgid ""\n'
        'msgstr "Content-Type: text/plain; charset=UTF-8\\n"\n'
        "\n"
        'msgid "(全体)"\n'
        'msgstr "(all)"\n'
        "\n"
        'msgid "{name}の{currency}"\n'
        'msgstr "{currency} of {name}"\n'
    )
    locale_dir = tmp_path / "locale"
    lc = locale_dir / "en" / "LC_MESSAGES"
    lc.mkdir(parents=True)
    entries = pofile.parse_po(po)
    (lc / "django.mo").write_bytes(pofile.compile_mo(entries))
    monkeypatch.setattr(core_i18n, "_LOCALEDIR", locale_dir)
    yield locale_dir
    core_i18n.set_language(None)


def test_core_gettext_follows_set_language(en_locale):
    core_i18n.set_language("en")
    assert core_i18n.get_language() == "en"
    assert core_i18n.gettext("(全体)") == "(all)"
    assert gettext.gettext("(全体)") == "(全体)"  # 標準の全体の状態には触れない
    core_i18n.set_language(None)
    assert core_i18n.gettext("(全体)") == "(全体)"


def test_no_language_ignores_environment_locale(en_locale, monkeypatch):
    """環境変数が英語でも、言語を渡さなければ計算側の文は日本語のまま。

    サーバーの LANG / LANGUAGE に引かれて、日本語の遊び手に英語が出る
    事故（PR #729 の見直し 2）を防ぐ。
    """
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LANGUAGE", "en")
    monkeypatch.setenv("LC_MESSAGES", "en_US.UTF-8")
    core_i18n.set_language(None)
    assert core_i18n.gettext("(全体)") == "(全体)"
    labels = currency_labels({1: ("A国", "クレジット"), 2: ("B国", "クレジット")})
    assert labels == {1: "A国のクレジット", 2: "B国のクレジット"}


def test_migrated_strings_stay_japanese_without_language():
    """言語を渡さなければ、移した文言は従来どおり出る（表示不変）。"""
    core_i18n.set_language(None)
    labels = currency_labels({1: ("A国", "クレジット"), 2: ("B国", "クレジット")})
    assert labels == {1: "A国のクレジット", 2: "B国のクレジット"}
    assert BLOC_NAMES == ("世界の貿易圏",)


def test_extractor_covers_core_visible_strings():
    """拾い出しが、計算側の見える文（第10弾で移した4件）を拾える。"""
    found = extract.collect_python(REPO / "hakoniwa_core")
    msgids = {msgid for _ctx, msgid in found}
    assert {"(全体)", "{name}の{currency}", "世界の貿易圏", "・"} <= msgids


def test_catalog_covers_all_extracted_strings():
    """英語カタログに、拾い出しで集まる文言が全部ある。

    移行した枝を取り込んだあとカタログを作り直し忘れると、移した文が
    カタログに無いまま残り、英語でも日本語で出てしまう（2026-12-02 に
    94 件で実際に起きた）。作り直し忘れをここで落とす。
    """
    found: dict = {}
    for root in (REPO / "server", REPO / "hakoniwa_core"):
        found.update(extract.collect_python(root))
    templates, _blocktranslate = extract.collect_templates(REPO / "server" / "templates")
    found.update(templates)
    po_path = REPO / "server" / "locale" / "en" / "LC_MESSAGES" / "django.po"
    catalog = {
        entry.key()
        for entry in pofile.parse_po(po_path.read_text(encoding="utf-8"))
        if not entry.obsolete
    }
    missing = sorted(msgid for key in found if key not in catalog for msgid in [key[1]])
    assert missing == [], (
        "カタログに無い文言があります（tools/i18n/extract_messages.py で"
        f"作り直してください）: {missing[:10]} ほか {len(missing)} 件"
    )


def test_js_catalog_covers_all_extracted_strings():
    """JS のカタログ（djangojs.po）に、JS から拾える文言が全部ある。

    Python 側と同じ作り直し忘れの歯止め。JS の文言は Django の
    JavaScriptCatalog が djangojs ドメインで配る（docs/i18n.md の JS の節）。
    """
    found = extract.collect_js(REPO / "server" / "static" / "js")
    po_path = REPO / "server" / "locale" / "en" / "LC_MESSAGES" / "djangojs.po"
    catalog = {
        entry.key()
        for entry in pofile.parse_po(po_path.read_text(encoding="utf-8"))
        if not entry.obsolete
    }
    missing = sorted(msgid for key in found if key not in catalog for msgid in [key[1]])
    assert missing == [], (
        "JS カタログに無い文言があります（tools/i18n/extract_messages.py で"
        f"作り直してください）: {missing[:10]} ほか {len(missing)} 件"
    )
