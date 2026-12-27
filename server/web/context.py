"""全部の画面で使う値（見出しの「自分の島」のリンク、画面ごとの「この画面の手引き」、
検索エンジンに教える正規の URL、検索に載せない画面の印）。"""

from __future__ import annotations

from urllib.parse import urlencode

from django.templatetags.static import static
from django.urls import reverse

from server.country import services as country_services
from server.web import help_topics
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
    if page == "help":  # 詳しい仕組みは、話題ごとに分けたページを開く（全部のページより早く開く）
        return {"screen_help_url": help_topics.section_url(anchor)}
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


# 正規の URL（UI-113）に残す問い合わせ。ページ送りのある画面（URL の名前）の番号だけを残し、地図の
# マス（x・y）など同じページの見え方を変えるだけのものは外す（外さないと、検索エンジンが同じページの
# 写しを別々の URL として数え、どれを載せるか迷う）。1 ページ目は番号のない URL と同じなので外す。
PAGE_KEYS = {
    "news": "page",
    "turn_log": "page",
    "hall": "page",
    "board_log": "page",
    "board_search": "page",
    "board_thread": "p",
}


def canonical_url(request) -> dict:
    """検索エンジンに教える、このページの正規の URL（<link rel="canonical">、UI-113）。"""
    if request.method != "GET":
        return {}
    match = getattr(request, "resolver_match", None)
    url = request.build_absolute_uri(request.path)
    key = PAGE_KEYS.get(match.url_name) if match else None
    number = request.GET.get(key, "") if key else ""
    # 「²」のような字は isdigit() が真でも int() で落ちるので、ふつうの数字だけを番号と見る
    if number.isascii() and number.isdigit() and (n := int(number)) > 1:
        url += "?" + urlencode({key: n})
    return {"canonical_url": url}


OG_IMAGE = "img/top/share.jpg"  # リンクを貼ったときに出る絵（1200×630。server/static/）


def og_image(request) -> dict:
    """SNS や Discord にリンクを貼ったときに出る絵の住所（og:image、UI-113）。"""
    return {"og_image_url": request.build_absolute_uri(static(OG_IMAGE))}


# 島の下の画面のうち、検索に載せるもの（UI-113）。ほかは地図と数字の表で、国が違っても文の 7〜9 割が
# 同じなので載せない。同じような画面が何千枚もあると、検索エンジンに読み物の少ないサイトと見られて、
# トップや手引きまで載りにくくなる（はっきりした決まりは公表されていない）。
ISLAND_PAGES_IN_SEARCH = ("island_country",)


def search_noindex(request) -> dict:
    """検索に載せない画面の印（<meta name="robots" content="noindex">、UI-113）。

    島の下の画面（国の紹介のほか）、世界の近況の 2 ページ目から後ろ、掲示板の検索に付ける。
    島の下に新しく足した画面にも、ISLAND_PAGES_IN_SEARCH に名前を足さない限り付く。
    国の紹介も、紹介文がまだ無い国の分には付ける（どの国も同じ文が並ぶだけなので）。
    手引きの全部を 1 ページにした /help/ にも付ける（同じ文が話題ごとのページにあるので）。
    """
    match = getattr(request, "resolver_match", None)
    if match is None:
        return {}
    name, island_id = match.url_name, match.kwargs.get("island_id")
    hidden = (
        (island_id is not None and name not in ISLAND_PAGES_IN_SEARCH)
        or (name == "news" and request.GET.get("page", "1") != "1")
        or name in ("board_search", "help")
        or (
            name == "island_country"
            and not country_services.introduced().filter(island_id=island_id).exists()
        )
    )
    return {"search_noindex": True} if hidden else {}
