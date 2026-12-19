"""セキュリティ点検（12-04）の注意 3 点: CSP・数字だけのパスワード・DEBUG の既定。"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from server.web import csp
from server.world import models as m
from tests.server.busy_world import build
from tests.server.test_all_screens import ISLAND_PAGES, _clients
from tests.server.test_settings import load_default_settings, load_settings

# 画面を開く試験は DB を読む（順番に頼らず、全部に付ける）
pytestmark = pytest.mark.django_db

REPORT_ONLY = "Content-Security-Policy-Report-Only"
ENFORCE = "Content-Security-Policy"


# --- 1. Content-Security-Policy ---------------------------------------------------------------


def test_html_pages_get_a_report_only_policy_by_default(client, settings):
    assert settings.HAKONIWA_CSP == "report-only"
    res = client.get("/help/")
    assert res.status_code == 200
    assert res[REPORT_ONLY] == csp.POLICY
    assert ENFORCE not in res  # まだ止めない


def test_enforce_mode_sends_the_blocking_header_instead(client, settings):
    settings.HAKONIWA_CSP = "enforce"
    res = client.get("/help/")
    assert res[ENFORCE] == csp.POLICY
    assert REPORT_ONLY not in res


def test_off_mode_sends_nothing(client, settings):
    settings.HAKONIWA_CSP = "off"
    res = client.get("/help/")
    assert ENFORCE not in res and REPORT_ONLY not in res


def test_policy_blocks_inline_scripts_and_foreign_origins():
    directives = {
        part.split()[0]: part.split()[1:] for part in (p.strip() for p in csp.POLICY.split(";"))
    }
    # スクリプトは自分の外のファイルだけ。インライン（'unsafe-inline'）も eval も許さない
    assert directives["script-src"] == ["'self'"]
    assert directives["default-src"] == ["'self'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'self'"]
    assert directives["form-action"] == ["'self'"]
    assert directives["frame-ancestors"] == ["'none'"]
    assert directives["connect-src"] == ["'self'"]
    assert "'unsafe-inline'" not in directives["script-src"]
    assert directives["report-uri"] == [csp.REPORT_PATH]


def test_only_html_responses_get_the_policy(client, settings):
    res = client.get("/manifest.webmanifest")
    assert REPORT_ONLY not in res and ENFORCE not in res
    res = client.get("/jsi18n/")
    assert REPORT_ONLY not in res and ENFORCE not in res


@pytest.mark.django_db
def test_flag_images_keep_their_own_stricter_policy(world, client, settings):
    """国旗の画像は views.py が自分で厳しい CSP を付けている。ここでは上書きも重ねもしない。"""
    for mode in ("report-only", "enforce"):
        settings.HAKONIWA_CSP = mode
        island = m.Island.objects.order_by("id").first()
        res = client.get(reverse("island_flag", args=[island.id]))
        assert res[ENFORCE].startswith("sandbox;")
        assert REPORT_ONLY not in res


SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
HANDLER = re.compile(r"""\son[a-z]+\s*=\s*["']""", re.I)


def _inline_script_problems(page: str) -> list[str]:
    problems = []
    for attrs, body in SCRIPT.findall(page):
        if "src=" in attrs:
            continue
        if re.search(r"""type\s*=\s*["']application/(ld\+)?json["']""", attrs):
            # json_script と検索エンジン向けの構造化データ（JSON-LD、UI-113）:
            # データを渡すだけで、動かすものではない（ブラウザーは実行せず、CSP も掛からない）
            continue
        problems.append(f"インラインのスクリプト: {body.strip()[:60]!r}")
    if HANDLER.search(page):
        problems.append("インラインのイベント属性（onclick= など）")
    if "javascript:" in page.lower():
        problems.append("javascript: の URL")
    return problems


PUBLIC_PAGES = [
    "/",
    "/help/",
    "/help/ai/",
    "/help/chain/",
    "/world/",
    "/board/",
    "/accounts/login/",
    "/accounts/signup/",
]


@pytest.mark.django_db
def test_no_page_needs_an_inline_script_to_work():
    """enforce にしても、画面のスクリプトが止まらない。インラインのスクリプトは置かない。"""
    kinds = build(warm_turns=1, war_turns=1)
    problems: list[str] = []
    anonymous = Client()
    for url in PUBLIC_PAGES:
        res = anonymous.get(url)
        if res.status_code != 200:  # 道の名前が変わったら、ここで気づく
            problems.append(f"{url}: status {res.status_code}")
            continue
        problems += [f"{url}: {p}" for p in _inline_script_problems(res.content.decode())]
    owner_pages = 0
    for kind, island_id in kinds.items():
        owner = _clients({kind: island_id})[kind]["owner"]
        for name in ISLAND_PAGES:
            url = reverse(name, args=[island_id])
            res = owner.get(url)
            if res.status_code != 200:
                continue
            owner_pages += 1
            problems += [f"{url}: {p}" for p in _inline_script_problems(res.content.decode())]
    assert owner_pages > 100
    assert not problems, "\n" + "\n".join(problems)


def test_scripts_do_not_build_inline_handlers_or_eval():
    """JS が文字列で組む HTML にも、インラインのイベント属性・eval を使わない。"""
    pattern = re.compile(
        r"""\bon(?:click|change|submit|input|error|load|keyup|keydown|mouse\w+)\s*=\s*["'\\]"""
        r"|\bjavascript:|\beval\s*\(|\bnew\s+Function\s*\("
    )
    bad = []
    for path in sorted(Path("server/static/js").rglob("*.js")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                bad.append(f"{path}:{number}: {line.strip()[:80]}")
    assert not bad, "\n" + "\n".join(bad)


# --- 違反の報告の受け口 -----------------------------------------------------------------------


@pytest.fixture
def reset_report_limit():
    csp._window.update(minute=0, count=0)
    yield
    csp._window.update(minute=0, count=0)


def _report(client, body, content_type="application/csp-report"):
    data = body if isinstance(body, bytes | str) else json.dumps(body)
    return client.post(csp.REPORT_PATH, data, content_type=content_type)


def test_a_violation_report_is_logged_without_query_strings(client, caplog, reset_report_limit):
    caplog.set_level("WARNING", logger="hakoniwa.csp")
    res = _report(
        client,
        {
            "csp-report": {
                "effective-directive": "script-src-elem",
                "blocked-uri": "https://evil.example/x.js?token=SECRET",
                "document-uri": "https://hakoniwa.example/islands/1/?next=private#frag",
                "source-file": "inline",
                "line-number": 12,
            }
        },
    )
    assert res.status_code == 204
    text = caplog.text
    assert "script-src-elem" in text
    assert "https://evil.example/x.js" in text
    assert "SECRET" not in text and "private" not in text and "frag" not in text


def test_the_report_endpoint_survives_bad_input(client, caplog, reset_report_limit):
    caplog.set_level("WARNING", logger="hakoniwa.csp")
    assert _report(client, "not json").status_code == 204
    assert _report(client, b"\xff\xfe").status_code == 204
    assert _report(client, {"csp-report": "text"}).status_code == 204
    assert _report(client, ["x"]).status_code == 204
    assert client.get(csp.REPORT_PATH).status_code == 405
    assert caplog.text == ""


def test_the_report_endpoint_needs_no_csrf_token_and_caps_logs(caplog, reset_report_limit):
    caplog.set_level("WARNING", logger="hakoniwa.csp")
    strict = Client(enforce_csrf_checks=True)
    body = {"csp-report": {"effective-directive": "img-src", "blocked-uri": "https://x.example/a"}}
    for _ in range(csp._MAX_LOGS_PER_MINUTE + 10):
        assert _report(strict, body).status_code == 204
    assert caplog.text.count("violation img-src") == csp._MAX_LOGS_PER_MINUTE
    # 大きすぎる送信は読まずに捨てる
    csp._window.update(minute=0, count=0)
    caplog.clear()
    huge = {"csp-report": {"effective-directive": "img-src", "blocked-uri": "x" * 20000}}
    assert _report(strict, huge).status_code == 204
    assert caplog.text == ""
    # 1 分たつと数え直す
    csp._window.update(minute=int(time.time() // 60) - 1, count=10**6)
    assert _report(strict, body).status_code == 204
    assert "violation img-src" in caplog.text


# --- 2. パスワード -----------------------------------------------------------------------------


@pytest.mark.parametrize("password", ["1234567890123", "98765432101234", "0" * 20])
def test_digit_only_passwords_are_refused(password):
    with pytest.raises(ValidationError) as caught:
        validate_password(password)
    assert any(e.code == "password_entirely_numeric" for e in caught.value.error_list)


@pytest.mark.parametrize("password", ["a-long-pass-123", "kitchen-table-47", "abcdefghijkl1"])
def test_other_long_passwords_are_still_accepted(password):
    validate_password(password)


@pytest.mark.django_db
def test_signup_refuses_a_digit_only_password(client):
    users = get_user_model().objects
    data = {"username": "numeric-only", "password1": "4815162342108", "password2": "4815162342108"}
    res = client.post("/accounts/signup/", data)
    assert res.status_code == 200  # フォームに戻る（登録されない）
    assert not users.filter(username="numeric-only").exists()
    good = {**data, "password1": "lost-island-4815", "password2": "lost-island-4815"}
    assert client.post("/accounts/signup/", good).status_code == 302
    assert users.filter(username="numeric-only").exists()


# --- 3. DEBUG の既定 ---------------------------------------------------------------------------


def test_debug_is_off_unless_asked_for():
    assert load_default_settings(DJANGO_SECRET_KEY="k")["DEBUG"] is False
    assert load_default_settings(DJANGO_SECRET_KEY="k", DJANGO_DEBUG="0")["DEBUG"] is False
    assert load_default_settings(DJANGO_SECRET_KEY="k", DJANGO_DEBUG="1")["DEBUG"] is True


def test_forgetting_the_environment_does_not_start_a_debug_server_with_a_dev_key():
    """環境変数を付け忘れると、開発モードで立ち上がらず、秘密鍵を求めて止まる。"""
    with pytest.raises(RuntimeError, match="DJANGO_SECRET_KEY"):
        load_default_settings()
    config = load_default_settings(DJANGO_DEBUG="1")  # 開発は明示すれば、鍵なしで立ち上がる
    assert config["DEBUG"] is True and config["SECRET_KEY"] == "dev-only-insecure-key"


def _run_as(main_file: str | None, *args: str):
    """`<main_file> <args>` として動かしている形にする（__main__ のファイルと引数）。"""
    main = sys.modules["__main__"]
    # xdist の worker では __main__ に __file__ が無いので、create=True
    fake = patch.object(main, "__file__", main_file or "", create=True)
    return fake, patch("sys.argv", [main_file or "-c", *args])


@pytest.mark.parametrize("command", ["migrate", "shell", "run_turn", "check_defs", "check"])
@pytest.mark.parametrize("path", ["manage.py", "/srv/app/manage.py"])
def test_offline_management_commands_run_without_a_key(command, path):
    """測りの shell や反映の migrate は、環境変数なしでも動く（DEBUG の既定が 0 でも）。"""
    fake, argv = _run_as(path, command)
    with fake, argv:
        config = load_default_settings()
    assert config["DEBUG"] is False and config["SECRET_KEY"] == "dev-only-insecure-key"


@pytest.mark.parametrize(
    "main_file, args",
    [
        ("manage.py", ("runserver",)),  # 画面を配る
        ("manage.py", ()),  # 命令なし
        ("/usr/bin/gunicorn", ("server.wsgi:application",)),  # 本番の起動
        (None, ("import server.wsgi",)),  # python -c
        ("pytest", ("migrate",)),  # manage.py ではない
    ],
)
def test_serving_processes_still_stop_without_a_key(main_file, args):
    fake, argv = _run_as(main_file, *args)
    with fake, argv, pytest.raises(RuntimeError, match="DJANGO_SECRET_KEY"):
        load_default_settings()


def test_a_real_key_is_used_by_management_commands_too():
    fake, argv = _run_as("manage.py", "migrate")
    with fake, argv:
        assert load_default_settings(DJANGO_SECRET_KEY="real-key")["SECRET_KEY"] == "real-key"


def test_csp_mode_is_checked_at_startup():
    for mode in ("off", "report-only", "enforce", " Enforce "):
        load_settings(DJANGO_DEBUG="1", HAKONIWA_CSP=mode)
    with pytest.raises(RuntimeError, match="HAKONIWA_CSP"):
        load_settings(DJANGO_DEBUG="1", HAKONIWA_CSP="enforced")
