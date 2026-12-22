"""サイトマップ: 公開ページと国の紹介の URL が XML で返る。"""

import re

import pytest

from tests.server.conftest import world as world  # noqa: F401
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def test_sitemap_lists_public_pages_and_country_pages(client, world):
    island = _own_island(client)
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/xml")
    body = response.content.decode()
    assert "<urlset" in body
    assert "http://testserver/" in body
    assert "http://testserver/help/start/" in body
    assert f"<loc>http://testserver/islands/{island.id}/country/</loc>" in body
    # ログインの画面へ転送されるページは入れない
    assert "http://testserver/found/" not in body


def test_sitemap_has_only_pages_shown_in_search(client, world):
    """検索に載せない画面や、ほかへ転送される画面を並べると、検索エンジンへの頼みが食い違う。"""
    body = client.get("/sitemap.xml").content.decode()
    paths = [url.removeprefix("http://testserver") for url in re.findall(r"<loc>(.*?)</loc>", body)]
    assert len(paths) == len(set(paths)) > 10
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, path
        assert 'content="noindex"' not in response.content.decode(), path
