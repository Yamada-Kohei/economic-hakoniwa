"""検索エンジンに向けた印（UI-113）: robots.txt・正規の URL・画面ごとの説明・サイトの名前・
検索に載せない画面。"""

import json
import re
from html import unescape

import pytest
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import RequestFactory
from django.urls import ResolverMatch, resolve, reverse

from server.board import services as board_services
from server.country import services as country_services
from server.web import help_topics
from server.web import urls as web_urls
from server.web.context import PAGE_KEYS, canonical_url, search_noindex
from server.world import models as m
from tests.server.conftest import world as world  # noqa: F401

pytestmark = pytest.mark.django_db

DESCRIPTION = re.compile(r'<meta name="description" content="([^"]*)">')
NOINDEX = '<meta name="robots" content="noindex">'


def _description(client, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200, url
    found = DESCRIPTION.findall(response.content.decode())
    assert len(found) == 1, url
    return found[0]


def test_robots_txt_points_to_sitemap_and_skips_login_pages(client):
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    body = response.content.decode()
    assert body.startswith("User-agent: *\n")
    assert "Sitemap: http://testserver/sitemap.xml\n" in body
    assert "Disallow: /accounts/\n" in body
    assert "Disallow: /mcp\n" in body
    # 全部を閉じる行と、画面の組み立てに要る /api/ を閉じる行は無い
    assert "Disallow: /\n" not in body
    assert "Disallow: /api/" not in body


@pytest.mark.parametrize(
    ("asked", "canonical"),
    [
        ("/islands/3/?x=4&y=5", "/islands/3/"),
        ("/news/?page=2&x=1", "/news/?page=2"),
        ("/board/t/1/?p=2&latest=50", "/board/t/1/?p=2"),
        # 1 ページ目は、番号のない URL と同じ画面
        ("/news/?page=1", "/news/"),
        ("/board/t/1/?p=1", "/board/t/1/"),
        # 数でないページ送り（最後のページへ、など）は外す
        ("/board/t/1/?p=last", "/board/t/1/"),
        # 数に見えて int() で落ちる字と、半角でない数字も外す
        ("/news/?page=²", "/news/"),
        ("/board/t/1/?p=²", "/board/t/1/"),
        ("/news/?page=２", "/news/"),
        # 頭の 0 は落として、同じページの URL を 1 つにそろえる
        ("/news/?page=02", "/news/?page=2"),
        ("/news/?page=01", "/news/"),
        # ページ送りのない画面の番号は、同じ画面の写しを作るだけなので外す
        ("/help/start/?page=2", "/help/start/"),
        ("/?page=3", "/"),
    ],
)
def test_canonical_keeps_only_real_page_numbers(asked, canonical):
    request = RequestFactory().get(asked)
    request.resolver_match = resolve(request.path)
    assert canonical_url(request) == {"canonical_url": f"http://testserver{canonical}"}


def test_strange_page_numbers_do_not_break_the_screen(client, world):
    board = board_services.boards().first()
    user = User.objects.create_user("writer", password="pass-word-123", is_staff=True)
    thread = board_services.start_thread(user, board, "題名", "本文です。")
    island = m.Island.objects.order_by("id").first()
    paged = {
        "news": [],
        "turn_log": [island.id],
        "hall": [],
        "board_log": [board.slug],
        "board_search": [],
        "board_thread": [thread.id],
    }
    assert set(paged) == set(PAGE_KEYS)
    for name, args in paged.items():
        for number in ("²", "２", "-1", "0", "9" * 40, "last"):
            asked = {PAGE_KEYS[name]: number}
            assert client.get(reverse(name, args=args), asked).status_code == 200, (name, number)


def test_canonical_is_for_reading_pages_only():
    assert canonical_url(RequestFactory().post("/board/t/1/")) == {}
    named = {p.name for p in web_urls.urlpatterns} | {"hall", "board_log", "board_search"}
    assert set(PAGE_KEYS) <= named | {"board_thread"}


def test_island_page_has_canonical_without_map_query(client, world):
    island = m.Island.objects.order_by("id").first()
    body = client.get(f"/islands/{island.id}/?x=1&y=2").content.decode()
    assert f'<link rel="canonical" href="http://testserver/islands/{island.id}/">' in body


def test_top_tells_the_site_name(client, world):
    body = client.get("/").content.decode()
    found = re.findall(r'<script type="application/ld\+json">(.*?)</script>', body)
    assert len(found) == 1
    data = json.loads(found[0])
    assert data["@type"] == "WebSite"
    assert data["name"] == "経済版箱庭諸国"
    assert data["url"] == "http://testserver/"


def test_top_title_says_what_the_game_is(client, world):
    """検索結果の見出しになる題名。サイトの名前で始め、何のゲームかを添える。"""
    title = re.search(r"<title>(.*?)</title>", client.get("/").content.decode()).group(1)
    assert title == "経済版箱庭諸国 - 島を育てて国を運営する無料ブラウザゲーム"


def test_top_tells_newcomers_what_the_game_is(client, world):
    """ログインしていない人（検索エンジンも）に、何のゲームかを文で伝え、入門へ案内する。"""
    body = client.get("/").content.decode()
    lead = re.search(r'<p class="retro-lead">(.*?)</p>', body, re.S).group(1)
    assert "経済と政治の仕組みが実際に動きます" in lead
    assert 'href="/help/start/"' in lead


def test_top_shows_newcomers_the_game_with_pictures(client, world):
    """ログインしていない人に、できること・始め方と画面の写真を見せる。写真には文の説明を付ける。"""
    body = client.get("/").content.decode()
    about = re.search(r'<section class="top-about".*?</section>', body, re.S).group(0)
    pictures = re.findall(r'<img src="[^"]*img/top/[a-z]+\.jpg" [^>]*alt="([^"]+)"', about)
    assert len(pictures) == 3 and all(len(text) > 20 for text in pictures)
    for url in ("/accounts/signup/", "/help/start/", "/help/chain/", "/help/topics/trade/"):
        assert f'href="{url}"' in about, url
        assert client.get(url).status_code == 200, url
    user = User.objects.create_user("reader", password="pass-word-123")
    client.force_login(user)
    assert "top-about" not in client.get("/").content.decode()


def test_pages_have_an_icon_and_a_picture_for_shared_links(client, world):
    for url in ("/", "/help/start/", "/news/?page=2"):
        body = client.get(url).content.decode()
        assert body.count('<link rel="icon" ') == 1, url
        picture = re.search(r'<meta property="og:image" content="([^"]+)">', body).group(1)
        assert picture.startswith("http://testserver/static/") and picture.endswith("share.jpg")
        assert f'<meta property="og:url" content="http://testserver{url}">' in body
    assert finders.find("img/top/share.jpg")


def test_shared_links_show_the_title_and_the_description_of_the_page(client, world):
    """リンクを貼ったときに出る題名と説明は、その画面の <title> と説明と同じ。"""
    user = User.objects.create_user("writer", password="pass-word-123", is_staff=True)
    title = """<b>「輸入」と 'A&B' と "C"</b>"""
    thread = board_services.start_thread(user, board_services.boards().first(), title, "本文です。")
    island = m.Island.objects.order_by("id").first()
    for url in ("/", "/help/topics/trade/", f"/islands/{island.id}/", f"/board/t/{thread.id}/"):
        body = client.get(url).content.decode()
        shown = re.findall(r'<meta property="og:(title|description)" content="([^"<]*)">', body)
        page_title = re.search(r"<title>(.*?)</title>", body).group(1)
        assert [(name, unescape(text)) for name, text in shown] == [
            ("title", unescape(page_title)),
            ("description", unescape(DESCRIPTION.search(body).group(1))),
        ], url
    assert unescape(page_title).startswith(title)


def test_public_pages_have_their_own_description(client, world):
    urls = [
        "/",
        "/world/",
        "/rankings/",
        "/news/",
        "/help/",
        "/help/start/",
        "/help/hakoniwa/",
        "/help/ai/",
        "/help/chain/",
        "/help/fx/",
        "/terms/",
        "/board/",
        "/hall/",
        "/help/topics/",
        *(f"/help/topics/{topic.slug}/" for topic in help_topics.TOPICS),
    ]
    descriptions = [_description(client, url) for url in urls]
    assert all(descriptions)
    assert len(set(descriptions)) == len(urls)


def test_island_pages_describe_the_country_and_the_page(client, world):
    island = m.Island.objects.order_by("id").first()
    top = _description(client, "/")
    page = _description(client, f"/islands/{island.id}/")
    home = _description(client, f"/islands/{island.id}/home/")
    fiscal = _description(client, f"/islands/{island.id}/fiscal/")
    assert island.name in page and island.name in home and island.name in fiscal
    assert len({top, page, home, fiscal}) == 4


def test_every_island_page_but_the_country_page_is_kept_out_of_search(world):
    """島の下の画面は、新しく足した物も、国の紹介のほかは検索に載せない。"""
    island = m.Island.objects.order_by("id").first()
    country_services.set_intro(island, "山と港のある国です。")
    names = [p.name for p in web_urls.urlpatterns if str(p.pattern).startswith("islands/")]
    assert {"island", "home", "turn_log", "market_good", "facility_page"} <= set(names)
    request = RequestFactory().get("/")
    shown = []
    for name in names:
        request.resolver_match = ResolverMatch(None, (), {"island_id": island.id}, name)
        if not search_noindex(request):
            shown.append(name)
    assert shown == ["island_country"]


def test_country_page_is_in_search_only_with_its_own_introduction(client, world):
    """紹介文のない国の紹介は、どの国も同じ文が並ぶだけなので、検索にもサイトマップにも出さない。"""
    island = m.Island.objects.order_by("id").first()
    url = f"/islands/{island.id}/country/"

    def shown() -> bool:
        page = client.get(url)
        assert page.status_code == 200
        in_search = NOINDEX not in page.content.decode()
        assert (f"<loc>http://testserver{url}</loc>" in _sitemap(client)) == in_search
        return in_search

    assert not shown()
    profile = country_services.set_intro(island, "山と港のある国です。")
    assert shown()
    profile.intro_hidden = True  # 運営が隠した紹介文
    profile.save(update_fields=["intro_hidden"])
    assert not shown()


def _sitemap(client) -> str:
    return client.get("/sitemap.xml").content.decode()


def test_noindex_mark_is_on_number_pages_only(client, world):
    island = m.Island.objects.order_by("id").first()
    country_services.set_intro(island, "山と港のある国です。")
    base = f"/islands/{island.id}/"
    hidden = [
        base,
        f"{base}home/",
        f"{base}log/",
        f"{base}market/",
        f"{base}facilities/",
        f"{base}trade/contracts/",
        "/news/?page=2",
        "/board/search/?q=a",
        "/help/",  # 同じ文が話題ごとのページにある
    ]
    shown = [
        "/",
        "/world/",
        "/rankings/",
        "/news/",
        "/news/?page=1",
        "/help/topics/",
        "/help/topics/trade/",
        "/help/start/",
        "/board/",
        "/hall/",
        f"{base}country/",
    ]
    for url in hidden:
        assert client.get(url).content.decode().count(NOINDEX) == 1, url
    for url in shown:
        response = client.get(url)
        assert response.status_code == 200, url
        assert NOINDEX not in response.content.decode(), url
