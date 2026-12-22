"""検索エンジンに向けた印（UI-113）: robots.txt・正規の URL・画面ごとの説明・サイトの名前・
検索に載せない画面。"""

import json
import re

import pytest
from django.test import RequestFactory
from django.urls import ResolverMatch

from server.web import urls as web_urls
from server.web.context import canonical_url, search_noindex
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


def test_canonical_keeps_page_number_and_drops_map_query():
    rf = RequestFactory()
    assert canonical_url(rf.get("/islands/3/?x=4&y=5")) == {
        "canonical_url": "http://testserver/islands/3/"
    }
    assert canonical_url(rf.get("/news/?page=2&x=1")) == {
        "canonical_url": "http://testserver/news/?page=2"
    }
    # 数でないページ送り（最後のページへ、など）は外す
    assert canonical_url(rf.get("/board/t/1/?p=last")) == {
        "canonical_url": "http://testserver/board/t/1/"
    }
    assert canonical_url(rf.post("/board/t/1/")) == {}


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


def test_every_island_page_but_the_country_page_is_kept_out_of_search():
    """島の下の画面は、新しく足した物も、国の紹介のほかは検索に載せない。"""
    names = [p.name for p in web_urls.urlpatterns if str(p.pattern).startswith("islands/")]
    assert {"island", "home", "turn_log", "market_good", "facility_page"} <= set(names)
    request = RequestFactory().get("/")
    shown = []
    for name in names:
        request.resolver_match = ResolverMatch(None, (), {"island_id": 1}, name)
        if not search_noindex(request):
            shown.append(name)
    assert shown == ["island_country"]


def test_noindex_mark_is_on_number_pages_only(client, world):
    island = m.Island.objects.order_by("id").first()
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
    ]
    shown = [
        "/",
        "/world/",
        "/rankings/",
        "/news/",
        "/news/?page=1",
        "/help/",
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
