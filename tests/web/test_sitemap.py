"""サイトマップ: 公開ページ・手引きの話題・国の紹介・掲示板のスレッドの URL が XML で返る。"""

import re

import pytest
from django.contrib.auth.models import User

from server.board import services as board_services
from server.board.models import Board, Thread
from server.country import services as country_services
from server.web import help_topics
from tests.server.conftest import world as world  # noqa: F401
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def test_sitemap_lists_public_pages_and_country_pages(client, world):
    island = _own_island(client)
    profile = country_services.set_intro(island, "山と港のある国です。")
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/xml")
    body = response.content.decode()
    assert "<urlset" in body
    assert "http://testserver/" in body
    assert "http://testserver/help/start/" in body
    changed = profile.updated_at.isoformat(timespec="seconds")
    page = f"http://testserver/islands/{island.id}/country/"
    assert f"<loc>{page}</loc><lastmod>{changed}</lastmod>" in body
    for topic in help_topics.TOPICS:
        assert f"<loc>http://testserver/help/topics/{topic.slug}/</loc>" in body
    # ログインの画面へ転送されるページは入れない
    assert "http://testserver/found/" not in body


def test_sitemap_lists_board_threads_with_their_last_post(client, world):
    """掲示板のスレッドは、最後の書き込みの時刻を添えて、新しい順に並べる。隠した物は出さない。"""
    user = User.objects.create_user("writer", password="pass-word-123", is_staff=True)
    board = Board.objects.order_by("id").first()
    made = [board_services.start_thread(user, board, f"題名 {i}", "本文です。") for i in range(3)]
    Thread.objects.filter(pk=made[1].pk).update(hidden=True)
    board_services.add_post(made[0], user, "続きです。")
    body = client.get("/sitemap.xml").content.decode()
    found = re.findall(r"<loc>http://testserver/board/t/(\d+)/</loc><lastmod>(.*?)</lastmod>", body)
    assert [int(i) for i, _ in found] == [made[0].pk, made[2].pk]
    last = Thread.objects.get(pk=made[0].pk).updated_at
    assert found[0][1] == last.isoformat(timespec="seconds")


@pytest.mark.parametrize("path", ["/sitemap.xml", "/robots.txt"])
def test_crawler_files_answer_head_requests(client, world, path):
    assert client.head(path).status_code == 200
    assert client.post(path).status_code == 405


def test_sitemap_has_only_pages_shown_in_search(client, world):
    """検索に載せない画面や、ほかへ転送される画面を並べると、検索エンジンへの頼みが食い違う。"""
    body = client.get("/sitemap.xml").content.decode()
    paths = [url.removeprefix("http://testserver") for url in re.findall(r"<loc>(.*?)</loc>", body)]
    assert len(paths) == len(set(paths)) > 10
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, path
        assert 'content="noindex"' not in response.content.decode(), path
