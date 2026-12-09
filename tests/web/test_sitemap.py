"""サイトマップ: 公開ページと島のページの URL が XML で返る。"""

import pytest

from tests.server.conftest import world as world  # noqa: F401
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def test_sitemap_lists_public_pages_and_islands(client, world):
    island = _own_island(client)
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/xml")
    body = response.content.decode()
    assert "<urlset" in body
    assert "http://testserver/" in body
    assert "http://testserver/help/start/" in body
    assert f"http://testserver/islands/{island.id}/" in body
    # ログインの画面へ転送されるページは入れない
    assert "http://testserver/found/" not in body
