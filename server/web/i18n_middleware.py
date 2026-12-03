"""画面の言語を計算側（hakoniwa_core）へ渡す橋。

計算側は Django を読み込まない決まりなので、LocaleMiddleware が決めた今の言語を
``hakoniwa_core.i18n.set_language`` で渡す。計算側の gettext はそれに従う
（docs/i18n.md の「訳の土台」）。
"""

from __future__ import annotations

from django.utils import translation

from hakoniwa_core import i18n as core_i18n


class CoreLanguageMiddleware:
    """要求の頭で、今の言語を計算側へ渡す。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        core_i18n.set_language(translation.get_language())
        return self.get_response(request)
