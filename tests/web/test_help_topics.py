"""手引き「詳しい仕組み」の話題ごとのページ（/help/topics/…、UI-123）。"""

import re
from pathlib import Path

import pytest

from server.web import help_topics
from server.web.context import SCREEN_HELP
from tests.server.conftest import world as world  # noqa: F401

pytestmark = pytest.mark.django_db

SECTION_IDS = re.compile(r'<section class="panel" id="([\w-]+)">')
TEMPLATES = Path(__file__).parents[2] / "server" / "templates"


def _page(client, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200, url
    return response.content.decode()


def test_every_section_of_the_guide_is_in_exactly_one_topic(client, world):
    """手引きに節を足したら、どの話題のページに入れるかも決める（決め忘れをここで見つける）。"""
    page = _page(client, "/help/")
    listed = [s for topic in help_topics.TOPICS for s in topic.sections]
    assert len(listed) == len(set(listed))
    assert sorted(listed + list(help_topics.LEFT_OUT)) == sorted(SECTION_IDS.findall(page))
    # 節の中に節があると、切り出しが途中で終わる
    assert page.count("<section") == page.count("</section>")
    assert len(help_topics.SECTION.findall(page)) == page.count("<section")
    assert not any(m.group(0).count("<section") > 1 for m in help_topics.SECTION.finditer(page))


def test_topic_pages_show_their_sections_as_they_are_in_the_guide(client, world):
    whole = {m.group(1): m.group(0) for m in help_topics.SECTION.finditer(_page(client, "/help/"))}
    ids = {}
    for topic in help_topics.TOPICS:
        page = _page(client, f"/help/topics/{topic.slug}/")
        assert SECTION_IDS.findall(page) == list(topic.sections), topic.slug
        assert f"<h1>手引き：{topic.title}</h1>" in page
        ids[topic.slug] = (page, set(re.findall(r'\bid="([\w-]+)"', page)))
        for section in topic.sections:
            if "#" not in whole[section]:  # 節の外へのリンクは向け直すので、ない節で比べる
                assert whole[section] in page, section
    # 話題のページの中のリンクは、行き先の節がある
    for slug, (page, here) in ids.items():
        assert set(re.findall(r'href="#([\w-]+)"', page)) <= here, slug
        for other, section in re.findall(r'href="/help/topics/([\w-]+)/#([\w-]+)"', page):
            assert section in ids[other][1], (slug, other, section)


def test_topic_list_links_every_topic(client, world):
    page = _page(client, "/help/topics/")
    for topic in help_topics.TOPICS:
        assert f'<a href="/help/topics/{topic.slug}/">{topic.title}</a>' in page
        assert str(topic.summary) in page
    assert 'href="/help/"' in page
    assert client.get("/help/topics/nothing/").status_code == 404
    # ほかの手引きの上の一覧からも、話題の一覧へ行ける
    assert 'href="/help/topics/"' in _page(client, "/help/start/")


def test_section_url_opens_the_topic_page():
    assert help_topics.section_url("trade") == "/help/topics/trade/#trade"
    assert help_topics.section_url("nuclear") == "/help/topics/military/#nuclear"
    assert help_topics.section_url("standing") == "/help/topics/overview/#standing"  # 節の中の行
    assert help_topics.section_url("ai") == "/help/#ai"  # どの話題にも入れない節


def test_links_to_a_row_of_another_topic_open_its_page():
    """手引きの文の中から、ほかの話題の節の中の行（ROWS）へ張ったリンクも、その話題のページへ。"""
    page = (
        '<section class="panel" id="flow"><li id="standing"></li></section>'
        '<section class="panel" id="island"><a href="#standing"></a><a href="#here"></a></section>'
    )
    (island,) = help_topics.contents(help_topics.find("work"), page)
    assert re.findall('href="([^"]+)"', island["html"]) == [
        "/help/topics/overview/#standing",
        "#here",
    ]


def test_links_from_the_screens_open_the_topic_pages(client, world):
    """画面とほかの手引きから節へのリンクは、話題のページを開く。全部を 1 ページにした /help/ は
    長く、検索にも載せないので、そこへは「全部を 1 ページで読む」からだけ行く。"""
    asked = {anchor for page, anchor in SCREEN_HELP.values() if page == "help"}
    whole = []
    for path in TEMPLATES.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        asked |= set(re.findall(r"""\{% help_section ['"]([\w-]+)['"] %\}""", text))
        whole += [path.name] * len(re.findall(r"""\{% url ['"]help['"] %\}""", text))
    assert sorted(whole) == ["help_topic.html", "help_topics.html"]
    pages: dict[str, str] = {}
    for section in asked | set(help_topics.ROWS):
        url = help_topics.section_url(section).removesuffix(f"#{section}")
        assert url.startswith("/help/topics/"), section
        if url not in pages:
            pages[url] = _page(client, url)
        assert f'id="{section}"' in pages[url], section


def test_topic_pages_follow_the_display_language(client, world, settings):
    settings.LANGUAGES = [("ja", "日本語"), ("en", "English")]
    response = client.get("/help/topics/trade/", HTTP_ACCEPT_LANGUAGE="en")
    page = response.content.decode()
    assert "<h1>Guide: Trade, Trade Blocs, and Foreign Exchange</h1>" in page
    assert SECTION_IDS.findall(page) == ["trade"]
    assert "<h2>Trade and Foreign Exchange</h2>" in page
