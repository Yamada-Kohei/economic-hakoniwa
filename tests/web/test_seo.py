"""検索エンジンに向けた印（UI-113）: robots.txt・正規の URL・画面ごとの説明・サイトの名前。"""

import json
import re

import pytest
from django.test import RequestFactory

from server.web.context import canonical_url
from server.world import models as m
from tests.server.conftest import world as world  # noqa: F401

pytestmark = pytest.mark.django_db

DESCRIPTION = re.compile(r'<meta name="description" content="([^"]*)">')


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
