"""ブラウザ版の表示言語と、その言語を覚える Cookie を確かめる。"""

import pytest
from django.test import Client
from django.test.utils import override_settings
from django.urls import reverse
from django.utils.html import escape
from pytest_django.asserts import assertContains, assertNotContains, assertRedirects

pytestmark = pytest.mark.django_db

JAPANESE = ("ja", "日本語")
ENGLISH = ("en", "English")


@override_settings(LANGUAGES=[JAPANESE])
def test_default_language_has_no_menu(client: Client) -> None:
    response = client.get(reverse("top"), HTTP_ACCEPT_LANGUAGE="en")

    assertNotContains(response, 'class="language-menu"')
    assertContains(response, '<html lang="ja">')
    assertContains(response, '<a class="brand" href="/">経済版箱庭諸国</a>')
    assertContains(response, ">ログイン</a>")


@override_settings(LANGUAGES=[JAPANESE, ENGLISH])
def test_guest_can_switch_to_english_and_return_to_the_same_page() -> None:
    client = Client(enforce_csrf_checks=True)
    original_url = reverse("help_start") + "?section=trade&source=header"
    language_url = reverse("set_language")

    response = client.get(original_url, HTTP_ACCEPT_LANGUAGE="ja")
    assertContains(response, "<summary>表示言語</summary>")
    assertContains(response, f'method="post" action="{language_url}"')
    assertContains(response, f'name="next" value="{escape(original_url)}"')
    assertContains(response, 'lang="ja" aria-current="true">日本語</button>')
    assertContains(response, 'value="en" lang="en">English</button>')
    assertContains(response, 'name="language"', count=2)

    changed = client.post(
        language_url,
        {
            "language": "en",
            "next": original_url,
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        },
    )
    assertRedirects(changed, original_url, fetch_redirect_response=False)
    assert changed.cookies["django_language"].value == "en"

    response = client.get(changed.url, HTTP_ACCEPT_LANGUAGE="ja")
    assertContains(response, '<html lang="en">')
    assertContains(response, "<summary>Display Language</summary>")
    assertContains(response, 'lang="en" aria-current="true">English</button>')


@override_settings(LANGUAGES=[JAPANESE, ENGLISH])
def test_cookie_takes_precedence_over_accept_language(client: Client) -> None:
    client.cookies["django_language"] = "ja"
    response = client.get(reverse("top"), HTTP_ACCEPT_LANGUAGE="en")

    assert response.headers["Content-Language"] == "ja"
    assertContains(response, '<html lang="ja">')


@override_settings(LANGUAGES=[JAPANESE, ENGLISH])
@pytest.mark.parametrize(("accept_language", "expected"), [("en", "en"), ("fr", "ja")])
def test_html_lang_matches_the_negotiated_language(
    client: Client, accept_language: str, expected: str
) -> None:
    response = client.get(reverse("top"), HTTP_ACCEPT_LANGUAGE=accept_language)

    assert response.headers["Content-Language"] == expected
    assertContains(response, f'<html lang="{expected}">')
