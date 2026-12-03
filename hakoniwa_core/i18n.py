"""計算側の言語の置き場。

計算側（hakoniwa_core）は Django を読み込まない決まり（CONTRIBUTING.md）なので、
言語の受け渡しは標準ライブラリの gettext の仕組みでやる。画面側（Django）が
今の言語を ``set_language`` で渡すと、計算側の ``gettext(...)`` はそれに従う。
カタログは画面側と同じ置き場（``server/locale``、ドメイン ``django``）を共有する
ので、訳は1か所で管理する（docs/i18n.md の「訳の土台」）。

言語はプロセス全体ではなく、今の文脈（contextvars.ContextVar）に持つ。
スレッドで要求が並んでも言語が混ざらない。言語を渡されていない文脈では
訳さず文言そのままを返す。標準ライブラリの gettext の全体の状態
（textdomain や環境変数 LANGUAGE / LANG）には触れないので、サーバーの
環境変数に引かれて勝手に訳が出ることはない。
"""

from __future__ import annotations

import contextvars
import gettext as _gettext
from pathlib import Path

_DOMAIN = "django"
_LOCALEDIR = Path(__file__).resolve().parent.parent / "server" / "locale"

_current_language: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "hakoniwa_core_language", default=None
)
_translations: dict[tuple[str, str], _gettext.NullTranslations] = {}


def set_language(lang: str | None) -> None:
    """計算側の gettext が使う言語を、今の文脈について切り替える。

    None なら文言そのまま（無訳）。
    """
    _current_language.set(lang)


def get_language() -> str | None:
    """いま計算側に渡っている言語。渡っていなければ None。"""
    return _current_language.get()


def _translation(lang: str) -> _gettext.NullTranslations:
    key = (lang, str(_LOCALEDIR))
    cached = _translations.get(key)
    if cached is None:
        cached = _gettext.translation(_DOMAIN, str(_LOCALEDIR), languages=[lang], fallback=True)
        _translations[key] = cached
    return cached


def gettext(message: str) -> str:
    """今の文脈の言語で訳す。言語が渡されていなければ文言そのままを返す。"""
    lang = _current_language.get()
    if not lang:
        return message
    return _translation(lang).gettext(message)


def gettext_noop(message: str) -> str:
    """訳の対象として印だけ付け、その場では訳さない。

    世界の状態に保存する名前（貿易圏の名前など）のように、値そのものが
    識別子を兼ねる文言用。拾い出しの道具はこの関数の引数を文言として拾う。
    """
    return message
