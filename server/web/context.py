"""全部の画面で使う値（見出しの「自分の島」のリンク、画面ごとの「この画面の手引き」、
検索エンジンに教える正規の URL、検索に載せない画面の印）。"""

from __future__ import annotations

from urllib.parse import urlencode

from django.urls import reverse

from server.world.models import Island

# 画面（URL の名前）と、その画面を説明する手引きの節。help_start は入門、help は詳しい仕組み、
# help_ai は AI で遊ぶ人向け
SCREEN_HELP = {
    "top": ("help_start", ""),
    "found": ("help_start", "regimes"),
    "island": ("help_start", "first-year"),
    "home": ("help_start", "first-year"),
    "world": ("help", "trade"),
    "rankings": ("help", "statistics"),
    "news": ("help", "country-pages"),
    "turn_log": ("help", "flow"),
    "island_economy": ("help", "statistics"),
    "island_market": ("help", "island"),
    "market_good": ("help", "standing"),
    "island_chain": ("help_chain", ""),
    "island_facilities": ("help_start", "status"),
    "facility_page": ("help_start", "status"),
    "island_fiscal": ("help", "money"),
    "island_finance": ("help", "money"),
    "island_trade": ("help", "trade"),
    "trade_contracts": ("help", "trade"),
    "trade_blocs": ("help", "trade"),
    "trade_fleet": ("help", "trade"),
    "trade_merchant": ("help", "trade"),
    "island_fx": ("help_fx", ""),
    "island_politics": ("help", "politics"),
    "island_plan": ("help", "politics"),
    "island_diplomacy": ("help", "diplomacy"),
    "island_military": ("help", "military"),
    "island_country": ("help", "country-pages"),
    "island_flag": ("help", "country-pages"),
    "diary": ("help", "country-pages"),
    "hall": ("help", "diplomacy"),
    "letters": ("help", "letters"),
    "letters_sent": ("help", "letters"),
    "letter_new": ("help", "letters"),
    "letter": ("help", "letters"),
    "board": ("help", "board"),
    "board_forum": ("help", "board"),
    "board_log": ("help", "board"),
    "board_thread": ("help", "board"),
    "api_keys": ("help_ai", ""),
}


def screen_help(request) -> dict:
    """開いている画面の手引きの節へのリンク（見出しの下の「この画面の手引き」）。"""
    match = getattr(request, "resolver_match", None)
    target = SCREEN_HELP.get(match.url_name if match else "")
    if not target:
        return {}
    page, anchor = target
    return {"screen_help_url": reverse(page) + (f"#{anchor}" if anchor else "")}


def own_island(request) -> dict:
    if not request.user.is_authenticated:
        return {}
    island = Island.objects.filter(owner=request.user).values("id", "name").first()
    return {"own_island": island}


def site_news(request) -> dict:
    """更新のお知らせ（UI-96）: ログインした人が見ていない更新履歴。見出しの下の窓で1度だけ出す。"""
    from server.web.top import unseen_updates

    news = unseen_updates(request.user)
    return {"site_news": news} if news else {}


# 正規の URL（UI-113）に残す問い合わせ。ページ送りの番号だけを残し、地図のマス（x・y）など
# 同じページの見え方を変えるだけのものは外す（外さないと、検索エンジンが同じページの写しを
# 別々の URL として数え、どれを載せるか迷う）。
CANONICAL_QUERY_KEYS = ("page", "p")


def canonical_url(request) -> dict:
    """検索エンジンに教える、このページの正規の URL（<link rel="canonical">、UI-113）。"""
    if request.method != "GET":
        return {}
    query = [
        (key, value)
        for key in CANONICAL_QUERY_KEYS
        for value in request.GET.getlist(key)[:1]
        if value.isdigit()
    ]
    url = request.build_absolute_uri(request.path)
    if query:
        url += "?" + urlencode(query)
    return {"canonical_url": url}


# 島の下の画面のうち、検索に載せるもの（UI-113）。ほかは地図と数字の表で、国が違っても文の 7〜9 割が
# 同じなので載せない。同じような画面が何千枚もあると、検索エンジンに読み物の少ないサイトと見られて、
# トップや手引きまで載りにくくなる（はっきりした決まりは公表されていない）。
ISLAND_PAGES_IN_SEARCH = ("island_country",)


def search_noindex(request) -> dict:
    """検索に載せない画面の印（<meta name="robots" content="noindex">、UI-113）。

    島の下の画面（国の紹介のほか）、世界の近況の 2 ページ目から後ろ、掲示板の検索に付ける。
    島の下に新しく足した画面にも、ISLAND_PAGES_IN_SEARCH に名前を足さない限り付く。
    """
    match = getattr(request, "resolver_match", None)
    if match is None:
        return {}
    hidden = (
        ("island_id" in match.kwargs and match.url_name not in ISLAND_PAGES_IN_SEARCH)
        or (match.url_name == "news" and request.GET.get("page", "1") != "1")
        or match.url_name == "board_search"
    )
    return {"search_noindex": True} if hidden else {}
