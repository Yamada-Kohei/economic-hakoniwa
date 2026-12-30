"""英語で開いた画面に、日本語の文が残っていないかを確かめる（W-412・UI-129）。

戦争・占領・計画経済・建国直後の島のいる世界（tests/server/busy_world.py）で、画面と読むだけの API
を英語で開く。残ってよい日本語は、国・通貨・施設・貿易圏の名前や人の書いた文（DB にある文字）と、
下の ALLOWED だけ。新しい画面の文を訳の表に載せ忘れると、ここで外れる。
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.db.models import CharField, JSONField, TextField
from django.test import Client
from django.test.utils import override_settings
from django.urls import NoReverseMatch, get_resolver, reverse
from django.utils import translation

from hakoniwa_core.i18n import get_language, set_language
from hakoniwa_core.naming import facility_name
from server.board.identity import staff_names
from server.board.models import Board
from server.game import get_game
from server.web import display, top
from server.world import models as m
from server.world.repository import WorldRepository
from tests.server.busy_world import build
from tests.server.test_all_screens import ISLAND_APIS, ISLAND_PAGES, _extra_urls

pytestmark = pytest.mark.django_db

BOTH = override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
JAPANESE = re.compile(r"[぀-ヿ㐀-鿿（）【】、。「」『』：；！？／・～〜]")
# 英語の画面にも残してよい日本語
ALLOWED = (
    "箱庭暦",  # 暦の名前は世界のデータ（docs/i18n-glossary.md）
    ">日本語<",  # 表示言語を選ぶ欄
    "新貿易版箱庭諸国",  # リンク先のサイトの名前
    '"運賃"',  # 地図の重ね表示の名前（JavaScript の文はまだ訳していない。W-361）
    "（留守を預かる政府）",  # 記録に残る一言の書き出し（書いた時の言語のまま）
)
# 開かない道: 中身が説明のない日本語の物（命令の中身の形は orders.yaml の説明をそのまま出す）
SKIPPED = {"api_order_defs"}
# 文と文、言葉とかっこがくっついた所（「remained unsold.If」「Farm(state)」。複数の (s) は除く）
STUCK = re.compile(r"[a-z)\d][.!?][A-Z][a-z]|[a-z]\((?!s\)|es\)|ies\)|[a-z_]*=)[a-zA-Z]")


@pytest.fixture(autouse=True)
def _language():
    """計算側の言語は要求が終わっても残るので、試験の前の値に戻す。"""
    before = get_language()
    yield
    set_language(before)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield str(key)
            yield from _strings(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _strings(inner)


def _stored() -> list[str]:
    """DB にある日本語の文字と、施設に自動で付く名前（長い順）。板の名前は英語で出すので除く。"""
    found = set()
    game = get_game()
    state = WorldRepository(m.World.objects.get()).load()
    set_language("en")  # 町の段階（村・町）と庁舎の名前は英語で出すので、日本語の名前に数えない
    for island in state.islands.values():
        for f in island.facilities:
            if JAPANESE.search(name := facility_name(game.defs, game.config, island, f)):
                found.add(name)
    for model in apps.get_models():
        if model is Board or model._meta.app_label in ("auth", "contenttypes", "admin"):
            continue
        fields = [
            f.name
            for f in model._meta.concrete_fields
            if isinstance(f, (CharField, TextField, JSONField))
        ]
        for row in model.objects.values_list(*fields) if fields else []:
            found |= {s.strip() for s in _strings(list(row)) if JAPANESE.search(s)}
    return sorted(found, key=len, reverse=True)


def _shown(page: str) -> list[str]:
    """画面に出る文と、title などの属性の文と、ページに埋めた JSON の文。"""
    out = []
    for block in re.findall(r'(?s)<script[^>]*type="application/json"[^>]*>(.*?)</script>', page):
        out += _strings(json.loads(block))
    page = re.sub(r"(?s)<(script|style)\b.*?</\1>|<!--.*?-->", "", page)
    named = r"title|alt|aria-label|placeholder|content|value|data-[a-z-]+"
    out += re.findall(rf'(?:{named})="(.*?)"', page)
    # 文の中の飾りは文をつないだまま、ほかの札（1 行ずつ出す small も）は区切りとして読む
    page = page.replace(">日本語<", "><")
    page = re.sub(r"</?(a|abbr|b|code|em|i|mark|span|strong|sub|sup)\b[^>]*>", "", page)
    out += re.sub(r"<[^>]+>", "\n", page).split("\n")
    return [html.unescape(text).strip() for text in out]


def _pages_without_arguments() -> list[str]:
    """引数なしで開ける道（管理の画面を除く）。新しい画面も、足すだけで開く。"""
    urls = []

    def walk(patterns, prefix="") -> None:
        for p in patterns:
            if hasattr(p, "url_patterns"):
                if "admin" not in str(p.pattern):
                    walk(p.url_patterns, prefix + str(p.pattern))
            elif p.name and p.name not in SKIPPED:
                try:
                    urls.append(reverse(p.name))
                except NoReverseMatch:
                    continue

    walk(get_resolver().url_patterns)
    return sorted(set(urls))


def _texts(client: Client, url: str) -> list[str]:
    res = client.get(url)
    assert res.status_code < 500, url
    kind = res.headers.get("Content-Type", "")
    if "json" in kind:
        return list(_strings(res.json()))
    return _shown(res.content.decode()) if "html" in kind else []


@BOTH
def test_no_japanese_sentence_is_left_on_the_english_pages():
    kinds = build()
    urls: list[tuple[str, str]] = []
    for kind, island_id in kinds.items():
        island = m.Island.objects.get(pk=island_id)
        user = island.owner.username
        urls += [(user, reverse(n, args=[island_id])) for n in ISLAND_PAGES + ISLAND_APIS]
        urls += [(user, url) for _, url in _extra_urls(island)]
        if kind in ("player", "fresh"):  # 施設のページは、種類ごとに 1 つ
            numbers = {f.kind: f.number for f in island.facilities.order_by("-number")}
            for number in numbers.values():
                urls.append((user, reverse("facility_page", args=[island_id, number])))
    User.objects.create_user("newcomer")  # まだ国を建てていない人（建国の画面が開く）
    everywhere = _pages_without_arguments()
    urls += [(who, url) for who in ("owner-player", "newcomer", "") for url in everywhere]

    clients = {"": Client(HTTP_ACCEPT_LANGUAGE="en")}
    for name in {who for who, _ in urls} - {""}:
        clients[name] = Client(HTTP_ACCEPT_LANGUAGE="en")
        clients[name].force_login(User.objects.get(username=name))
    texts = {(url, text) for who, url in urls for text in _texts(clients[who], url)}
    assert len(texts) > 5000

    # 長い物から消す。短い物（暦の名前など）から消すと、それを含む DB の文と合わなくなる
    known = sorted({*_stored(), *ALLOWED}, key=len, reverse=True)
    left, stuck = {}, {}
    for url, text in sorted(texts):
        plain = text
        for allowed in ALLOWED:
            plain = plain.replace(allowed, "")
        if JAPANESE.search(plain):
            plain = text
            for word in known:
                plain = plain.replace(word, "")
            if JAPANESE.search(plain):
                left.setdefault(text[:120], url)
        elif STUCK.search(plain) and "html" not in url:
            stuck.setdefault(text[:200], url)
    assert not left, "\n" + "\n".join(f"{url}: {text}" for text, url in left.items())
    assert not stuck, "\n" + "\n".join(f"{url}: {text}" for text, url in stuck.items())


def _read(client: Client, url: str, lang: str) -> Any:
    return client.get(url, HTTP_ACCEPT_LANGUAGE=lang).json()


@BOTH
def test_seeded_boards_are_named_in_the_readers_language_and_renamed_boards_are_left_alone(client):
    # 替えた名前が、ほかの画面の訳にある語（「貿易」）でも、英語に化けない
    Board.objects.filter(slug="strategy").update(name="貿易", description="市場")
    shown = {
        lang: {b["slug"]: b for b in _read(client, reverse("api_board_boards"), lang)["boards"]}
        for lang in ("ja", "en")
    }
    assert shown["ja"]["chat"]["name"] == "雑談" and shown["en"]["chat"]["name"] == "Chat"
    assert shown["ja"]["chat"]["description"] == "なんでも話す場所。"
    assert shown["en"]["chat"]["description"] == "A place to talk about anything."
    for lang in ("ja", "en"):  # 管理の画面で書き替えた板は、書いたまま
        assert shown[lang]["strategy"]["name"] == "貿易"
        assert shown[lang]["strategy"]["description"] == "市場"
    assert not any(JAPANESE.search(b["name"]) for s, b in shown["en"].items() if s != "strategy")


@BOTH
def test_nobody_can_pose_as_staff_in_either_language(client):
    assert staff_names() == ["運営", "Operator"]
    client.force_login(User.objects.create_user("poser"))

    def start(name: str, lang: str):
        body = {"title": f"{name} {lang}", "body": f"{name} {lang}", "name": name}
        return client.post(
            reverse("api_board_threads"),
            body,
            content_type="application/json",
            HTTP_ACCEPT_LANGUAGE=lang,
        )

    for lang in ("ja", "en"):
        for name in ("運営の者", "The OPERATORS"):
            res = start(name, lang)
            assert res.status_code == 400, (name, lang)
            assert bool(JAPANESE.search(res.json()["error"].replace("運営", ""))) == (lang == "ja")
    assert start("", "en").status_code == 201
    [thread] = _read(client, reverse("api_board_threads"), "en")["threads"]
    url = reverse("api_board_thread", args=[thread["id"]])
    assert _read(client, url, "en")["posts"][0]["name"] == "Anonymous"
    assert _read(client, url, "ja")["posts"][0]["name"] == "名無し"


@BOTH
def test_the_founding_page_offers_place_name_styles_in_the_readers_language(client):
    styles = {
        lang: _read(client, reverse("api_defs"), lang)["founding"]["place_styles"]
        for lang in ("ja", "en")
    }
    assert list(styles["ja"]) == list(styles["en"])
    assert styles["ja"]["japanese"] == "日本風" and styles["en"]["japanese"] == "Japanese"
    assert not any(JAPANESE.search(label) for label in styles["en"].values())


@BOTH
def test_the_site_owners_words_are_shown_in_the_readers_language(monkeypatch):
    words = {
        "message": "ようこそ",
        "message_en": "Welcome",
        "links": [
            {"title": "箱庭", "title_en": "Islands", "url": "https://example.com/", "note": "元"},
            {"title": "友", "url": "https://example.com/a"},
        ],
    }
    monkeypatch.setattr(top, "_yaml", lambda: words)
    for lang, message, titles in (
        ("ja", "ようこそ", ["箱庭", "友"]),
        ("en", "Welcome", ["Islands", "友"]),
    ):
        with translation.override(lang):
            notes = top.site_notes()
        assert notes["message"] == message
        assert [link["title"] for link in notes["links"]] == titles
        assert notes["links"][0]["note"] == "元" and "note" not in notes["links"][1]


def test_joined_sentences_skip_the_empty_ones():
    assert display.sentences([]) == "" and display.run_on([]) == ""
    assert display.sentences(["", "雨が少ない", "", "水も少ない"]) == "雨が少ない。水も少ない"
