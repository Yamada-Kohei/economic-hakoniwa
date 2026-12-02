"""計算側の言語の置き場。

計算側（hakoniwa_core）は Django を読み込まない決まり（CONTRIBUTING.md）なので、
言語の受け渡しは標準ライブラリの gettext の仕組みでやる。画面側（Django）が
今の言語を ``set_language`` で渡すと、計算側の ``gettext(...)`` はそれに従う。
カタログは画面側と同じ置き場（``server/locale``、ドメイン ``django``）を共有する
ので、訳は1か所で管理する（docs/i18n.md の「訳の土台」）。

言語はプロセス全体で1つ（標準ライブラリの gettext の作り）。画面の要求ごとに
言語が違う場合は、要求の頭で ``set_language`` を呼び直す前提。
"""

from __future__ import annotations

import gettext as _gettext
import os
from pathlib import Path

_DOMAIN = "django"
_LOCALEDIR = Path(__file__).resolve().parent.parent / "server" / "locale"

_language: str | None = None


def set_language(lang: str | None) -> None:
    """計算側の gettext が使う言語を切り替える。None なら文言そのまま（無訳）。"""
    global _language
    _language = lang
    _gettext.bindtextdomain(_DOMAIN, str(_LOCALEDIR))
    _gettext.textdomain(_DOMAIN)
    if lang:
        os.environ["LANGUAGE"] = lang
    else:
        os.environ.pop("LANGUAGE", None)


def get_language() -> str | None:
    """いま計算側に渡っている言語。渡っていなければ None。"""
    return _language


def gettext_noop(message: str) -> str:
    """訳の対象として印だけ付け、その場では訳さない。

    世界の状態に保存する名前（貿易圏の名前など）のように、値そのものが
    識別子を兼ねる文言用。拾い出しの道具はこの関数の引数を文言として拾う。
    """
    return message
